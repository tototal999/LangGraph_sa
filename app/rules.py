"""確定性規則：值域、推導表、檢查。全部由程式碼處理，不交給模型。"""
import re

CATEGORIES = [
    "data_ownership", "transaction_boundary", "multi_org", "integration_mode",
    "idempotency", "compensation", "data_migration", "security", "audit", "ui",
]

# 與 validate-evidence.js 的 MRB 表逐字一致
MUST_RESOLVE_BEFORE = {
    "data_ownership": ["data_model", "integration_design"],
    "transaction_boundary": ["transaction_design"],
    "multi_org": ["data_model", "security_design"],
    "integration_mode": ["integration_design"],
    "idempotency": ["data_model", "retry_mechanism"],
    "compensation": ["transaction_design", "retry_mechanism"],
    "data_migration": ["migration_plan"],
    "security": ["security_design"],
    "audit": ["data_model"],
    "ui": [],
}

ID_PREFIX = {
    "facts": "FACT",
    "inferences": "INF",
    "unknowns": "UNK",
    "conflicts": "CON",
    "as_is_gaps": "GAP",
}

# 與 gen-questions-docx.js 的 TECH_TOKEN 相同
TECH_TOKEN = re.compile(r"\b(?:[A-Z][A-Z0-9]*_)+[A-Z0-9]+\b")

_FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum)\b", re.I
)


def next_id(items: list, kind: str) -> str:
    prefix = ID_PREFIX[kind]
    nums = [int(i["id"].split("-")[1]) for i in items if i.get("id", "").startswith(prefix + "-")]
    return f"{prefix}-{(max(nums) if nums else 0) + 1:03d}"


def next_qid(questions: list) -> str:
    nums = [int(q["id"].split("-")[1]) for q in questions]
    return f"Q-{(max(nums) if nums else 0) + 1:03d}"


def tech_leaks(question: dict) -> list[str]:
    """回傳對外欄位中命中的技術物件名。"""
    fields = [question.get("question"), question.get("why_it_matters_business"), question.get("default_reason")]
    fields += list((question.get("options") or {}).values())
    return [m.group(0) for f in fields if f for m in [TECH_TOKEN.search(str(f))] if m]


def guard_sql(sql: str, limit: int) -> str:
    """只允許單一 SELECT；沒有 LIMIT 就補上。不合格丟 ValueError。"""
    s = sql.strip().rstrip(";").strip()
    if ";" in s:
        raise ValueError("只允許單一敘述")
    if not re.match(r"^(select|with)\b", s, re.I) or _FORBIDDEN_SQL.search(s):
        raise ValueError("只允許 SELECT")
    if not re.search(r"\blimit\s+\d+\s*$", s, re.I):
        s = f"{s} LIMIT {limit}"
    return s
