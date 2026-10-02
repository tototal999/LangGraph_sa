"""外部依賴集中在這裡；測試以假物件替換整個 Deps。"""
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from . import config


@dataclass
class ScriptResult:
    code: int
    output: str


def run_sql(env: str, sql: str) -> dict:
    """透過 query.py 查 SQLite 快照。回傳 {"columns","rows"} 或 {"error"}。"""
    try:
        p = subprocess.run(
            [config.PYTHON_FOR_QUERY, str(config.QUERY_PY), env, sql],
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"error": f"query.py 無法執行：{e}"}
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"error": (p.stderr or p.stdout).strip()[:500]}


def run_node(script: str, args: list[str]) -> ScriptResult:
    path = config.SKILL_DIR / "scripts" / script
    p = subprocess.run(
        [config.NODE, str(path), *args],
        capture_output=True, text=True, encoding="utf-8", timeout=300,
    )
    return ScriptResult(p.returncode, (p.stdout + p.stderr).strip())


@dataclass
class Deps:
    llm: object                                   # 需有 ask(step, user, schema)
    run_sql: Callable[[str, str], dict]
    run_node: Callable[[str, list[str]], ScriptResult]
    render_png: Optional[Callable[[Path, Path], list[Path]]]


def real_deps(llm: str = "codex") -> Deps:
    from .ingest import render_pptx_png
    from .llm import ClaudeLLM, CodexLLM

    impl = {"codex": CodexLLM, "claude": ClaudeLLM}[llm]()
    return Deps(llm=impl, run_sql=run_sql, run_node=run_node, render_png=render_pptx_png)
