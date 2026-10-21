"""FastAPI：建立專案、執行／續跑 graph（背景執行緒）、查狀態、從 checkpoint 重跑。"""
import json
import sqlite3
import threading
import traceback
import uuid
from types import SimpleNamespace
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
import yaml
from pydantic import BaseModel

from . import config, rules
from . import intent as intent_md
from .deps import real_deps, run_node
from .graph import build_graph, run_validator
from . import intent_check, qdoc, report, round2

config.DATA_DIR.mkdir(exist_ok=True)
PROJECTS_FILE = config.DATA_DIR / "projects.json"
STATIC = Path(__file__).parent / "static"

_saver = SqliteSaver(sqlite3.connect(str(config.CHECKPOINT_DB), check_same_thread=False))
# 每種 LLM 各一個 graph，共用同一個 checkpoint DB；專案用哪個記在 projects.json 的 llm（舊專案沒有就是 codex）
_deps = {name: real_deps(name) for name in config.LLM_LABELS}
graphs = {name: build_graph(_deps[name], _saver) for name in config.LLM_LABELS}
graph = graphs["codex"]  # 只讀狀態用，兩個 graph 結構相同
app = FastAPI(title="SA Agent")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def no_cache(request, call_next):
    # 頁面與 css 改版後瀏覽器會沿用舊 css（新 JS 配舊樣式）；每次都向服務確認，沒變時只回 304
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-cache"
    return resp

_lock = threading.Lock()
_runs: dict[str, dict] = {}  # thread_id → {"running", "node", "error"}
_checks: dict[str, dict] = {}  # thread_id → {"running", "error"}：比對 intent（背景）


def _load_projects() -> list[dict]:
    return json.loads(PROJECTS_FILE.read_text(encoding="utf-8")) if PROJECTS_FILE.exists() else []


def _next(st) -> list[str]:
    # 同一節點內第二次 interrupt 時 st.next 會是空的，改從 tasks 補
    return list(st.next) or [t.name for t in st.tasks if t.interrupts]


def _cfg(tid: str, checkpoint_id: Optional[str] = None) -> dict:
    c = {"thread_id": tid}
    if checkpoint_id:
        c["checkpoint_id"] = checkpoint_id
    return {"configurable": c}


def _start(tid: str, payload: Any, cfg: dict) -> None:
    with _lock:
        if _runs.get(tid, {}).get("running"):
            raise HTTPException(409, "此專案正在執行")
        _runs[tid] = {"running": True, "node": None, "error": None}

    proj = next((p for p in _load_projects() if p["id"] == tid), {})
    g = graphs[proj.get("llm", "codex")]

    def work():
        try:
            for update in g.stream(payload, cfg, stream_mode="updates"):
                _runs[tid]["node"] = next(iter(update), None)
        except Exception as e:
            _runs[tid]["error"] = f"{type(e).__name__}: {e}"
            traceback.print_exc()
        finally:
            _runs[tid]["running"] = False

    threading.Thread(target=work, daemon=True).start()


class NewProject(BaseModel):
    name: str
    workspace: str
    code: str
    files: list[str]
    llm: str = "claude"


class Resume(BaseModel):
    value: dict


class Rerun(BaseModel):
    checkpoint_id: str


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/intent")
def intent_page():
    return FileResponse(STATIC / "intent.html")


@app.get("/api/llms")
def list_llms():
    return [{"id": k, "label": v} for k, v in config.LLM_LABELS.items()]


@app.get("/api/projects")
def list_projects():
    out = []
    for p in _load_projects():
        st = graph.get_state(_cfg(p["id"]))
        out.append({**p, "llm_label": config.LLM_LABELS[p.get("llm", "codex")],
                    "next": _next(st), "running": _runs.get(p["id"], {}).get("running", False)})
    return out


@app.post("/api/projects")
def create_project(req: NewProject):
    files = [f.strip() for f in req.files if f.strip()]
    if not files:
        raise HTTPException(400, "至少一個來源檔")
    ws = Path(req.workspace.strip())
    if not ws.is_absolute() or not ws.is_dir():
        raise HTTPException(400, f"專案目錄必須是已存在的完整路徑：{req.workspace!r}")
    if not req.code.strip():
        raise HTTPException(400, "缺專案代號")
    if req.llm not in config.LLM_LABELS:
        raise HTTPException(400, f"LLM 只能是 {'／'.join(config.LLM_LABELS)}")
    tid = uuid.uuid4().hex[:12]
    projects = _load_projects()
    projects.append({"id": tid, "name": req.name, "workspace": req.workspace, "code": req.code,
                     "files": files, "llm": req.llm, "created": datetime.now().isoformat(timespec="seconds")})
    PROJECTS_FILE.write_text(json.dumps(projects, ensure_ascii=False, indent=1), encoding="utf-8")
    _start(tid, {"workspace": req.workspace, "code": req.code, "project_name": req.name, "files": files}, _cfg(tid))
    return {"id": tid}


# run 目錄下的產出：(相對路徑, 名稱, 作用)
OUTPUTS = [
    ("source", "來源快照", "分析當下複製的來源檔；原檔之後被改，分析仍以這份為準"),
    ("attempt-1/SA-page-index.md", "頁面索引", "每頁一句摘要與實體，加上 skim 的跑／不跑 Discovery 判定與命中規則"),
    ("attempt-1/SA-evidence.yaml", "分析證據", "事實、推論、未知、衝突、現況落差，每條附來源頁；之後寫規格的依據"),
    ("attempt-1/SA-questions.md", "問題單資料", "問題單的結構化資料（YAML），供畫面預覽與第二輪回填"),
    ("SA-questions_v1.html", "問題單 v1（網頁）", "核可後產生，用瀏覽器開啟或列印，拿去問需求方"),
    ("SA-questions_v1.md", "問題單 v1（Markdown）", "內容同網頁版，方便貼到郵件或文件"),
    ("attempt-1/SA-answers.yaml", "回填的答案", "第二輪在「回填答案」頁填的每題處理方式與答案"),
    ("SA-questions_v2.html", "問題單 v2（網頁）", "第二輪後仍未解的題目，Q-id 沿用 v1；沒有 v3"),
    ("SA-questions_v2.md", "問題單 v2（Markdown）", "內容同 v2 網頁版"),
    ("SA-report.html", "SA 文件（網頁）", "給人讀的系統分析文件：需求、已定案事項、衝突裁決、現況落差、未決事項；每次驗證後重產"),
    ("SA-report.md", "SA 文件（Markdown）", "內容同 SA 文件網頁版"),
]


def _outputs(run_dir: Optional[str]) -> list[dict]:
    if not run_dir:
        return []
    base = Path(run_dir)
    return [{"name": name, "purpose": purpose, "path": str(base / rel), "exists": (base / rel).exists()}
            for rel, name, purpose in OUTPUTS]


def _evidence(v: dict) -> dict:
    """第二輪會直接改檔案，所以優先讀檔；還沒寫檔時用 graph state。"""
    p = Path(v["attempt_dir"], "SA-evidence.yaml") if v.get("attempt_dir") else None
    if p and p.exists():
        return yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return v.get("evidence") or {}


@app.get("/api/projects/{tid}")
def get_project(tid: str):
    st = graph.get_state(_cfg(tid))
    v = st.values or {}
    interrupt_value = None
    for t in st.tasks:
        if t.interrupts:
            interrupt_value = t.interrupts[0].value
    proj = next((p for p in _load_projects() if p["id"] == tid), {})
    return {
        # 建專案時填的設定（唯讀顯示；舊專案沒有 llm 欄位一律是 codex）
        "project": {**proj, "llm_label": config.LLM_LABELS[proj.get("llm", "codex")],
                    "intent_path": str(Path(proj["workspace"]) / "intent" / f"{proj['code']}.md") if proj else None},
        "run": _runs.get(tid, {"running": False, "node": None, "error": None}),
        "next": _next(st),
        "interrupt": interrupt_value,
        "batch": [v.get("batch_idx"), len(v.get("batches") or [])],
        "run_dir": v.get("run_dir"),
        "outputs": _outputs(v.get("run_dir")),
        "open_p0": [{"id": u["id"], "question": u.get("question", "")}
                    for u in _evidence(v).get("unknowns", [])
                    if u.get("priority") == "P0" and u.get("status") == "open"],
        "open_conflicts": [{"id": c["id"], "description": c.get("description", "")}
                           for c in _evidence(v).get("conflicts", [])
                           if c.get("status") == "open" and c.get("must_resolve_before")],
        "round2": round2.load_result(Path(v["attempt_dir"])) if v.get("attempt_dir") else None,
        "issued": [n for n in (1, 2) if v.get("run_dir") and qdoc.is_issued(v["run_dir"], n)],
        "warnings": v.get("warnings", []),
        "db_log": v.get("db_log", []),
        "result": v.get("result"),
        "ended_without_discovery": v.get("proceed") is False and not _next(st),
    }


@app.post("/api/projects/{tid}/resume")
def resume(tid: str, req: Resume):
    _start(tid, Command(resume=req.value), _cfg(tid))
    return {"ok": True}


@app.post("/api/projects/{tid}/retry")
def retry(tid: str):
    """節點失敗後，從最後一個 checkpoint 重跑失敗的節點。"""
    _start(tid, None, _cfg(tid))
    return {"ok": True}


def _intent_path(tid: str) -> Path:
    """路徑只從專案登記組，不收前端路徑。"""
    proj = next((p for p in _load_projects() if p["id"] == tid), None)
    if not proj:
        raise HTTPException(404, "找不到此專案")
    return Path(proj["workspace"]) / "intent" / f"{proj['code']}.md"


@app.get("/api/projects/{tid}/intent")
def get_intent(tid: str):
    path = _intent_path(tid)
    if not path.exists():
        raise HTTPException(404, f"intent 檔不存在：{path}")
    md = path.read_text(encoding="utf-8-sig")
    return {"form": intent_md.parse(md).model_dump(), "errors": rules.check_intent(md),
            "hints": dict(intent_md.SECTIONS)}


@app.put("/api/projects/{tid}/intent")
def put_intent(tid: str, form: intent_md.IntentForm):
    path = _intent_path(tid)
    md = intent_md.render(form)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(md, encoding="utf-8")
    return {"errors": rules.check_intent(md)}


@app.delete("/api/projects/{tid}")
def delete_project(tid: str):
    """移除專案登記與 checkpoint；專案目錄下已產出的 docs/sa/ 檔案不動。"""
    with _lock:  # 與 _start 同一把鎖，刪除途中不會有人啟動這個專案
        if _runs.get(tid, {}).get("running"):
            raise HTTPException(409, "此專案正在執行，不能刪除")
        projects = _load_projects()
        if not any(p["id"] == tid for p in projects):
            raise HTTPException(404, "找不到此專案")
        PROJECTS_FILE.write_text(json.dumps([p for p in projects if p["id"] != tid], ensure_ascii=False, indent=1),
                                 encoding="utf-8")
        _saver.delete_thread(tid)
        _runs.pop(tid, None)
    return {"ok": True}


@app.get("/api/projects/{tid}/history")
def history(tid: str):
    out = []
    for h in graph.get_state_history(_cfg(tid)):
        v = h.values or {}
        out.append({
            "checkpoint_id": h.config["configurable"]["checkpoint_id"],
            "created_at": h.created_at,
            "step": h.metadata.get("step") if h.metadata else None,
            "next": list(h.next),
            "batch_idx": v.get("batch_idx"),
        })
    return out


@app.post("/api/projects/{tid}/rerun")
def rerun(tid: str, req: Rerun):
    _start(tid, None, _cfg(tid, req.checkpoint_id))
    return {"ok": True}


# ---------- 第二輪：回填答案 ----------
def _finished_state(tid: str) -> dict:
    if not any(p["id"] == tid for p in _load_projects()):
        raise HTTPException(404, "找不到此專案")
    st = graph.get_state(_cfg(tid))
    v = st.values or {}
    if _runs.get(tid, {}).get("running") or _next(st) or not v.get("result") or not v.get("questions"):
        raise HTTPException(409, "流程跑完、產出問題單後才能回填答案")
    return v


@app.get("/api/projects/{tid}/answers")
def get_answers(tid: str):
    v = _finished_state(tid)
    attempt = Path(v["attempt_dir"])
    ev = _evidence(v)
    units = {u["id"]: u for u in ev.get("unknowns", [])}

    qs = []
    for q in round2.load_questions(attempt):
        u = units.get(q.get("unknown_id"), {})
        qs.append({**q, "resolve_by": u.get("resolve_by"), "status": u.get("status"),
                   "overturnable": round2.overturnable(u, q["id"])})
    cons = [{"id": c["id"], "description": c.get("description", ""), "category": c.get("category"),
             "source_refs": [r for r in c.get("source_refs", []) if not r.startswith("SRC-ANS#")],
             "status": c.get("status"), "overturnable": round2.overturnable(c, c["id"])}
            for c in round2.load_conflicts(ev)]
    return {"project": v.get("project_name") or v.get("code"), "questions": qs, "conflicts": cons,
            "answers": round2.load_answers(attempt), "result": round2.load_result(attempt),
            "v2_issued": qdoc.is_issued(v["run_dir"], 2), "intent_check": _check_status(tid, attempt)}


class Answers(BaseModel):
    answers: dict[str, round2.Answer]


@app.put("/api/projects/{tid}/answers")
def put_answers(tid: str, req: Answers):
    with _lock:  # 與 _start 同一把鎖：回填途中不會有人重跑這個專案
        v = _finished_state(tid)
        result = round2.run(Path(v["attempt_dir"]), Path(v["run_dir"]), v.get("project_name") or v["code"],
                            req.answers, lambda path: run_validator(SimpleNamespace(run_node=run_node), path))
        if result["ok"]:
            intent_check.sync_decisions(Path(v["attempt_dir"], "SA-evidence.yaml"), _intent_path(tid))
            result["report"] = _write_report(tid, v, result["validator"])
    if not result["ok"]:
        raise HTTPException(400, "；".join(result["errors"]))
    return result


@app.post("/api/projects/{tid}/report")
def regen_report(tid: str):
    """重產 SA 文件：evidence 被直接修改後用；validator 重跑，以檔案現況為準。"""
    with _lock:
        v = _finished_state(tid)
        return _write_report(tid, v)


def _write_report(tid: str, v: dict, validator: Optional[dict] = None) -> dict:
    """重產 SA 文件；沒給 validator 結果就以 evidence 檔現況重跑。呼叫端要持有 _lock。"""
    if validator is None:
        validator = run_validator(SimpleNamespace(run_node=run_node), str(Path(v["attempt_dir"], "SA-evidence.yaml")))
    return report.write(v["run_dir"], v["attempt_dir"], v.get("project_name") or v["code"], _intent_path(tid), validator)


@app.post("/api/projects/{tid}/issue/{round_}")
def issue(tid: str, round_: int):
    """標記問題單已發出：複製到 run 目錄的 issued/，之後這一版不能重產。"""
    if round_ not in (1, 2):
        raise HTTPException(400, "只有 v1、v2")
    with _lock:
        v = _finished_state(tid)
        if round_ == 2 and (why := intent_check.v2_blocker(Path(v["attempt_dir"]))):
            raise HTTPException(409, why)
        try:
            return {"paths": qdoc.issue(v["run_dir"], round_)}
        except ValueError as e:
            raise HTTPException(409, str(e))


# ---------- 第二輪：答案比對 intent ----------
def _check_status(tid: str, attempt: Path) -> dict:
    data = intent_check.load(attempt)
    return {**(data or {"candidates": []}),
            "run": _checks.get(tid, {"running": False, "error": None}),
            "v2_blocker": intent_check.v2_blocker(attempt, data),
            "categories": rules.CATEGORIES}


@app.get("/api/projects/{tid}/intent-check")
def get_intent_check(tid: str):
    v = _finished_state(tid)
    return _check_status(tid, Path(v["attempt_dir"]))


@app.post("/api/projects/{tid}/intent-check")
def start_intent_check(tid: str):
    """背景跑 LLM 比對（要幾十秒到幾分鐘）；鎖只包讀輸入與寫結果，LLM 執行期間不擋其他專案。"""
    intent = _intent_path(tid)
    llm = _deps[next(p for p in _load_projects() if p["id"] == tid).get("llm", "codex")].llm
    with _lock:
        v = _finished_state(tid)
        if _checks.get(tid, {}).get("running"):
            raise HTTPException(409, "正在比對 intent")
        attempt, run_dir, ws = Path(v["attempt_dir"]), Path(v["run_dir"]), Path(v["workspace"])
        try:
            ctx = intent_check.prepare(attempt, run_dir, intent)
        except ValueError as e:
            raise HTTPException(409, str(e))
        _checks[tid] = {"running": True, "error": None}

    def work():
        try:
            out = llm.ask("intent_check", ctx["user"], intent_check.IntentCheckOut)
            with _lock:
                intent_check.save(attempt, run_dir, ws, intent, ctx, out)
        except Exception as e:
            _checks[tid]["error"] = f"{type(e).__name__}: {e}"
            traceback.print_exc()
        finally:
            _checks[tid]["running"] = False

    threading.Thread(target=work, daemon=True).start()
    return _check_status(tid, attempt)


class Decisions(BaseModel):
    decisions: dict[str, intent_check.Decision]


@app.put("/api/projects/{tid}/intent-check")
def decide_intent_check(tid: str, req: Decisions):
    """逐筆決定候選；確認的寫成 CON，重跑 validator、重產 SA 文件。"""
    with _lock:
        v = _finished_state(tid)
        r = intent_check.decide(Path(v["attempt_dir"]), v["run_dir"], req.decisions)
        if not r["ok"]:
            raise HTTPException(400, "；".join(r["errors"]))
        if r["added"]:  # 全部「不算衝突」時 evidence 沒變，不必重跑 validator、重產 SA 文件
            r["report"] = _write_report(tid, v)
    return r


@app.get("/answers")
def answers_page():
    return FileResponse(STATIC / "answers.html")
