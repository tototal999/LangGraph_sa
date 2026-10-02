"""FastAPI：建立專案、執行／續跑 graph（背景執行緒）、查狀態、從 checkpoint 重跑。"""
import json
import sqlite3
import threading
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel

from . import config, rules
from . import intent as intent_md
from .deps import real_deps
from .graph import build_graph

config.DATA_DIR.mkdir(exist_ok=True)
PROJECTS_FILE = config.DATA_DIR / "projects.json"
STATIC = Path(__file__).parent / "static"

_saver = SqliteSaver(sqlite3.connect(str(config.CHECKPOINT_DB), check_same_thread=False))
# 每種 LLM 各一個 graph，共用同一個 checkpoint DB；專案用哪個記在 projects.json 的 llm（舊專案沒有就是 codex）
graphs = {name: build_graph(real_deps(name), _saver) for name in config.LLM_LABELS}
graph = graphs["codex"]  # 只讀狀態用，兩個 graph 結構相同
app = FastAPI(title="SA Agent")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

_lock = threading.Lock()
_runs: dict[str, dict] = {}  # thread_id → {"running", "node", "error"}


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
    ("attempt-1/SA-questions.md", "問題單（文字）", "要問需求方的問題，供畫面預覽與修改"),
    ("SA-questions_v1.docx", "問題單（Word）", "核可後產生，拿去問需求方的正式版"),
]


def _outputs(run_dir: Optional[str]) -> list[dict]:
    if not run_dir:
        return []
    base = Path(run_dir)
    return [{"name": name, "purpose": purpose, "path": str(base / rel), "exists": (base / rel).exists()}
            for rel, name, purpose in OUTPUTS]


@app.get("/api/projects/{tid}")
def get_project(tid: str):
    st = graph.get_state(_cfg(tid))
    v = st.values or {}
    interrupt_value = None
    for t in st.tasks:
        if t.interrupts:
            interrupt_value = t.interrupts[0].value
    return {
        "run": _runs.get(tid, {"running": False, "node": None, "error": None}),
        "next": _next(st),
        "interrupt": interrupt_value,
        "batch": [v.get("batch_idx"), len(v.get("batches") or [])],
        "run_dir": v.get("run_dir"),
        "outputs": _outputs(v.get("run_dir")),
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
