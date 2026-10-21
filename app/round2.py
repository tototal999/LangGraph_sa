"""第二輪：把問題單的答案回填進 SA-evidence.yaml，重跑 validator，產出只含未解題目的 v2 問題單。
規則來自 system-analysis references/gate-and-handoff.md 與 evidence-schema.md：
- 已回答：unknown 填 resolution、status=resolved、source_refs 加 SRC-ANS#Q-NNN
- 延後：status=deferred（P0 不可延後）
- 仍待問：維持 open；先前已回答過又改回待問＝推翻答案，material_change_count +1
- 輪次上限 2，沒有 v3；Q-id 不重編
- 會擋 GATE 的衝突（must_resolve_before 非空）也在這裡釐清：已釐清→resolved＋SRC-ANS#CON-NNN；不可延後
"""
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

from . import qdoc

Action = Literal["answered", "deferred", "pending"]


class Answer(BaseModel):
    action: Action
    answer: str = ""


def _load_yaml_block(md: str):
    return yaml.safe_load(md.split("```yaml", 1)[1].split("```", 1)[0]) or []


def load_questions(attempt_dir: Path) -> list[dict]:
    return _load_yaml_block((attempt_dir / "SA-questions.md").read_text(encoding="utf-8"))


def answers_path(attempt_dir: Path) -> Path:
    return attempt_dir / "SA-answers.yaml"


def load_answers(attempt_dir: Path) -> dict[str, dict]:
    p = answers_path(attempt_dir)
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def load_conflicts(evidence: dict) -> list[dict]:
    """回填頁處理的衝突：must_resolve_before 非空（會擋 GATE）的；已釐清的也列，才能改回待問。
    intent 比對產生的衝突即使不擋 GATE 也列，否則沒有地方釐清。"""
    return [c for c in evidence.get("conflicts", []) if c.get("must_resolve_before") or from_intent(c)]


def from_intent(conflict: dict) -> bool:
    """intent 比對（intent_check）產生的衝突：來源含 SRC-INTENT#。"""
    return any(r.startswith("SRC-INTENT#") for r in conflict.get("source_refs") or [])


def validate_answers(questions: list[dict], conflicts: list[dict], answers: dict[str, Answer]) -> list[str]:
    by_id = {q["id"]: q for q in questions}
    con_ids = {c["id"] for c in conflicts}
    errors = []
    for qid, a in answers.items():
        q = by_id.get(qid)
        if qid in con_ids:
            if a.action == "deferred":
                errors.append(f"{qid}：衝突不可延後")
            elif a.action == "answered" and not a.answer.strip():
                errors.append(f"{qid}：已釐清要填以哪邊為準與理由")
        elif not q:
            errors.append(f"{qid}：問題單上沒有這題")
        elif a.action == "deferred" and q.get("priority") == "P0":
            errors.append(f"{qid}：P0 不可延後")
        elif a.action in ("answered", "deferred") and not a.answer.strip():
            errors.append(f"{qid}：{'已回答' if a.action == 'answered' else '延後'}要填{'答案' if a.action == 'answered' else '延後原因或里程碑'}")
    return errors


def apply(evidence: dict, questions: list[dict], answers: dict[str, Answer]) -> dict:
    """回傳更新後的 evidence（就地修改）。同一份答案重複套用結果相同。"""
    units = {u["id"]: u for u in evidence.get("unknowns", [])}
    prov = evidence.setdefault("provenance", {})
    for q in questions:
        u = units.get(q.get("unknown_id"))
        if not u:
            continue
        ref = f"SRC-ANS#{q['id']}"
        refs = u.setdefault("source_refs", []) or []
        u["source_refs"] = refs
        a = answers.get(q["id"]) or Answer(action="pending")
        if a.action == "answered" and u.get("resolve_by") == "db":
            # 現況查證題：validator 規定 resolve_by=db 只能靠 SRC-DB# 結案，人工答案只記錄、維持 open
            u["resolution"] = f"人工回覆（待 DB 查證）：{a.answer.strip()}"
            if u.get("status") == "deferred":  # 先選延後再改已回答：回到 open，才會留在 v2
                u["status"] = "open"
            if ref not in refs:
                refs.append(ref)
        elif a.action == "answered":
            u["status"], u["resolution"] = "resolved", a.answer.strip()
            if ref not in refs:
                refs.append(ref)
        elif a.action == "deferred":
            u["status"], u["resolution"] = "deferred", f"延後：{a.answer.strip()}"
            if ref not in refs:
                refs.append(ref)
        elif ref in refs:  # 之前由答案處理過，現在改回待問＝答案失效
            if overturnable(u, q["id"]):
                prov["material_change_count"] = prov.get("material_change_count", 0) + 1
            refs.remove(ref)
            u["status"], u["resolution"] = "open", None
    for c in load_conflicts(evidence):
        ref = f"SRC-ANS#{c['id']}"
        refs = c.setdefault("source_refs", [])
        a = answers.get(c["id"]) or Answer(action="pending")
        if a.action == "answered":
            c["status"], c["resolution"] = "resolved", a.answer.strip()
            if ref not in refs:
                refs.append(ref)
        elif ref in refs:  # 之前釐清過，現在改回待問＝推翻
            if overturnable(c, c["id"]):
                prov["material_change_count"] = prov.get("material_change_count", 0) + 1
            refs.remove(ref)
            c["status"], c["resolution"] = "open", None
    prov["round"] = 2
    return evidence


def overturnable(item: dict, item_id: str) -> bool:
    """這筆 unknown／衝突現在改回仍待問，會不會算推翻答案（material_change_count +1）。
    回填頁存檔前的確認也用這個判定，前端不另外實作。"""
    return f"SRC-ANS#{item_id}" in (item.get("source_refs") or []) and item.get("status") != "open"         and item.get("resolution") is not None


def remaining(questions: list[dict], evidence: dict) -> list[dict]:
    """v2 問題單：對應 unknown 仍 open 的題目，保留原 Q-id。"""
    open_ids = {u["id"] for u in evidence.get("unknowns", []) if u.get("status") == "open"}
    return [q for q in questions if q.get("unknown_id") in open_ids]


def run(attempt_dir: Path, run_dir: Path, project: str, answers: dict[str, Answer], validate) -> dict:
    """存答案 → 回填 evidence → validator → v2 問題單。validate(evidence_path) 回傳 validator 結果 dict。"""
    if qdoc.is_issued(run_dir, 2):
        # 存檔會改 evidence，但 v2 已不能重產，兩邊會對不上
        return {"ok": False, "errors": ["v2 問題單已發出，第二輪已結束，不能再改答案"]}
    questions = load_questions(attempt_dir)
    ev_path = attempt_dir / "SA-evidence.yaml"
    evidence = yaml.safe_load(ev_path.read_text(encoding="utf-8"))
    errors = validate_answers(questions, load_conflicts(evidence), answers)
    if errors:
        return {"ok": False, "errors": errors}
    answers_path(attempt_dir).write_text(
        yaml.safe_dump({k: v.model_dump() for k, v in answers.items()}, allow_unicode=True, sort_keys=True),
        encoding="utf-8")
    evidence = apply(evidence, questions, answers)
    ev_path.write_text(yaml.safe_dump(evidence, allow_unicode=True, sort_keys=False, width=1000), encoding="utf-8")
    left = remaining(questions, evidence)
    if left:
        doc = qdoc.write(left, 2, project, run_dir)
    else:
        # 前一次存檔留下的 v2 已過時，刪掉才不會被誤發出（走到這裡代表 v2 尚未發出）
        for ext in (".md", ".html"):
            (Path(run_dir) / f"SA-questions_v2{ext}").unlink(missing_ok=True)
        doc = {"code": 0, "output": "全部題目已處理，不需要 v2", "md": None, "html": None}
    result = {"ok": True, "validator": validate(str(ev_path)), "doc": doc, "remaining": len(left)}
    (attempt_dir / "SA-round2.yaml").write_text(yaml.safe_dump(result, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return result


def load_result(attempt_dir: Path):
    p = attempt_dir / "SA-round2.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None
