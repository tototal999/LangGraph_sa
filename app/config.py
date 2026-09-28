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
MODEL = os.environ.get("SA_MODEL", "gpt-6-luna")
EFFORT = os.environ.get("SA_EFFORT", "max")
CODEX_TIMEOUT = 3600

BATCH_SIZE = 10
SQL_ROW_LIMIT = 50
PORT = 8770
