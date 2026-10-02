import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CHECKPOINT_DB = DATA_DIR / "checkpoints.db"

SKILL_DIR = Path(os.environ.get("SA_SKILL_DIR", Path.home() / ".claude" / "skills" / "system-analysis"))
QUERY_PY = Path(os.environ.get("SA_QUERY_PY", Path.home() / "claude" / "get_all_object" / "query.py"))
PYTHON_FOR_QUERY = os.environ.get("SA_QUERY_PYTHON", "python")
NODE = os.environ.get("SA_NODE", "node")

CODEX_BIN = os.environ.get("SA_CODEX", str(Path.home() / "AppData" / "Roaming" / "npm" / "codex.cmd"))
MODEL = os.environ.get("SA_MODEL", "gpt-6.1-luna")
EFFORT = os.environ.get("SA_EFFORT", "max")
CODEX_TIMEOUT = 3600

# Claude 走 claude CLI（Claude Code 訂閱登入）；直接呼叫 claude.exe，避開 .cmd 經 cmd.exe 轉參數時弄壞 JSON 引號
CLAUDE_BIN = os.environ.get("SA_CLAUDE", str(Path.home() / "AppData" / "Roaming" / "npm" / "node_modules"
                                              / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"))
CLAUDE_MODEL = os.environ.get("SA_CLAUDE_MODEL", "claude-sonnet-5-5")
LLM_LABELS = {"claude": f"Claude · {CLAUDE_MODEL}", "codex": f"codex · {MODEL}"}  # 第一個是 UI 預設

BATCH_SIZE = 10
SQL_ROW_LIMIT = 50
PORT = 8770
