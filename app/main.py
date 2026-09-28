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
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel

from . import config
from .deps import real_deps
from .graph import build_graph

config.DATA_DIR.mkdir(exist_ok=True)
PROJECTS_FILE = config.DATA_DIR / "projects.json"
STATIC = Path(__file__).parent / "static"

_saver = SqliteSaver(sqlite3.connect(str(config.CHECKPOINT_DB), check_same_thread=False))
graph = build_graph(real_deps(), _saver)
app = FastAPI(title="SA Assistant")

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

    def work():
        try:
            for update in graph.stream(payload, cfg, stream_mode="updates"):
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


class Resume(BaseModel):
    value: dict


class Rerun(BaseModel):
    checkpoint_id: str


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/projects")
def list_projects():
    out = []
    for p in _load_projects():
        st = graph.get_state(_cfg(p["id"]))
        out.append({**p, "next": _next(st), "running": _runs.get(p["id"], {}).get("running", False)})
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
    tid = uuid.uuid4().hex[:12]
    projects = _load_projects()
    projects.append({"id": tid, "name": req.name, "workspace": req.workspace, "code": req.code,
                     "files": files, "created": datetime.now().isoformat(timespec="seconds")})
    PROJECTS_FILE.write_text(json.dumps(projects, ensure_ascii=False, indent=1), encoding="utf-8")
    _start(tid, {"workspace": req.workspace, "code": req.code, "project_name": req.name, "files": files}, _cfg(tid))
    return {"id": tid}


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
