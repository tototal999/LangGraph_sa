"""第二輪：拿答案比對 intent，找出答案和需求提出者原始說法不一致的地方。
- LLM 只產候選（SA-intent-check.yaml）；人逐筆確認才寫成 CON，must_resolve_before 由 category 查表
- 不算衝突要寫理由；已決定的候選不能再改（要推翻就到回填頁把 CON 改回待問）
- 新增 CON 不加 material_change_count：evidence-schema 只算新增 UNK 與推翻既有 resolution
- intent 比對當下複製到 run-N/source/intent/，以 SRC-INTENT 宣告（有 file 就要 snapshot）
- 這類 CON 釐清後回寫 intent 的決議紀錄
- v2 發出前，必須對目前的答案比對過，且候選都已決定
"""
import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel

from . import intent as intent_md
from . import qdoc, round2, rules
from .graph import _dump_yaml
from .schemas import Category, IntentCheckOut

SECTIONS = [n for n, _ in intent_md.SECTIONS] + [intent_md.Q_SECTION, intent_md.D_SECTION]
DECISION_TAG = "裁決（intent 比對）"
_DECISION_LINE = re.compile(rf"(CON-\d+) {re.escape(DECISION_TAG)}：(.*)$")


class Decision(BaseModel):
    decision: Literal["confirmed", "dismissed"]
    reason: str = ""
    category: Optional[Category] = None  # 確認時可改掉 LLM 建議的 category


def _path(attempt) -> Path:
    return Path(attempt) / "SA-intent-check.yaml"


def load(attempt) -> Optional[dict]:
    p = _path(attempt)
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None


def _save(attempt, data: dict) -> None:
    _path(attempt).write_text(_dump_yaml(data), encoding="utf-8")


def _load_ev(attempt) -> dict:
    return yaml.safe_load((Path(attempt) / "SA-evidence.yaml").read_text(encoding="utf-8"))


def _write_ev(attempt, ev: dict) -> None:
    (Path(attempt) / "SA-evidence.yaml").write_text(_dump_yaml(ev), encoding="utf-8")


def _answers_sha(attempt) -> Optional[str]:
    p = round2.answers_path(Path(attempt))
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def _answered(attempt, ev: dict) -> dict[str, dict]:
    """要拿去比對的回覆：已回答、延後的題目，與已釐清的衝突（intent 比對產生的衝突除外，否則會拿 intent 比 intent）。"""
    qs = {q["id"]: q for q in round2.load_questions(Path(attempt))}
    cons = {c["id"]: c for c in ev.get("conflicts", []) if not round2.from_intent(c)}
    out = {}
    for aid, a in round2.load_answers(Path(attempt)).items():
        if a.get("action") not in ("answered", "deferred") or not (a.get("answer") or "").strip():
            continue
        if aid in qs:
            act = "已回答" if a["action"] == "answered" else "延後"
            out[aid] = {"question": qs[aid].get("question", ""), "action": act, "answer": a["answer"].strip()}
        elif aid in cons:
            out[aid] = {"question": cons[aid].get("description", ""), "action": "已釐清", "answer": a["answer"].strip()}
    return out


def prepare(attempt, run_dir, intent_path: Path) -> dict:
    """組比對輸入。v2 已發出或還沒回填答案就拒絕（ValueError）。"""
    if qdoc.is_issued(run_dir, 2):
        raise ValueError("v2 問題單已發出，第二輪已結束，不能再比對 intent")
    if not intent_path.exists():
        raise ValueError(f"intent 檔不存在：{intent_path}")
    answered = _answered(attempt, _load_ev(attempt))
    if not answered:
        raise ValueError("還沒有已回答、延後或已釐清的項目，沒有東西可比對")
    raw = intent_path.read_bytes()
    form = intent_md.parse(raw.decode("utf-8-sig"))
    secs = [f"## {n}\n{form.sections[n].text or '（空白）'}" for n, _ in intent_md.SECTIONS]
    secs.append(f"## {intent_md.Q_SECTION}\n" + ("\n".join(f"[{q.priority}] {q.question}　答：{q.answer or '（未答）'}"
                                                         for q in form.questions) or "（無）"))
    secs.append(f"## {intent_md.D_SECTION}\n{form.decisions or '（無）'}")
    done = load(attempt) or {"candidates": []}
    judged = [{"intent_section": c["intent_section"], "answer_id": c["answer_id"], "description": c["description"],
               "判定": "確認是衝突" if c["decision"] == "confirmed" else f"不算衝突：{c['reason']}"}
              for c in done["candidates"] if c["decision"]]
    user = (
        "本次任務：第二輪答案比對 intent。intent 是需求提出者的原始說法；回覆是需求方對問題單與衝突的答覆。\n"
        "找出回覆和 intent 說法不一致的地方：範圍、使用對象、執行環境、要做或不做的功能互相矛盾，"
        "或 intent 要的功能被回覆延後。措辭不同但意思相同、回覆只是補充細節，都不算。\n"
        f"每筆：intent_section 只能是下列段名之一（原樣照抄）：{'、'.join(SECTIONS)}；"
        "intent_quote 逐字摘 intent 原文；answer_id 原樣照抄回覆的 id；description 用一句話說哪裡不一致；"
        "category 從 evidence-schema 的 category 值域選最接近的。沒有不一致就回空的 items。\n"
        "「已判定過」列出的同一段落＋同一回覆不要再列。\n\n"
        "# intent\n\n" + "\n\n".join(secs) + "\n\n"
        "# 回覆\n\n" + json.dumps([{"answer_id": k, **v} for k, v in answered.items()], ensure_ascii=False, indent=1)
        + "\n\n# 已判定過\n\n" + (json.dumps(judged, ensure_ascii=False, indent=1) if judged else "（無）")
    )
    return {"user": user, "answered": answered, "sha": _answers_sha(attempt), "intent_raw": raw}


def save(attempt, run_dir, ws, intent_path: Path, ctx: dict, out: IntentCheckOut) -> dict:
    """候選加進 SA-intent-check.yaml（同段落＋同回覆不重複），intent 快照寫進 evidence 的 SRC-INTENT。"""
    if qdoc.is_issued(run_dir, 2):
        raise ValueError("v2 問題單已發出，第二輪已結束，不能再比對 intent")
    data = load(attempt) or {"candidates": []}
    cands = data["candidates"]
    seen = {(c["intent_section"], c["answer_id"]) for c in cands}
    for it in out.items:
        key = (it.intent_section, it.answer_id)
        if it.intent_section not in SECTIONS or it.answer_id not in ctx["answered"] or key in seen:
            continue
        seen.add(key)
        cands.append({"id": f"IC-{len(cands) + 1:03d}", "intent_section": it.intent_section,
                      "intent_quote": it.intent_quote, "answer_id": it.answer_id,
                      "answer": ctx["answered"][it.answer_id]["answer"], "description": it.description,
                      "category": it.category, "decision": None, "reason": "", "con_id": None})
    snap = Path(run_dir) / "source" / "intent" / intent_path.name
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_bytes(ctx["intent_raw"])
    ev = _load_ev(attempt)
    src = {"id": "SRC-INTENT", "file": str(intent_path), "snapshot": snap.relative_to(ws).as_posix()}
    if src not in ev.get("sources", []):
        ev["sources"] = [s for s in ev.get("sources", []) if s.get("id") != "SRC-INTENT"] + [src]
        _write_ev(attempt, ev)
    data.update(answers_sha=ctx["sha"], checked_at=datetime.now().isoformat(timespec="seconds"))
    _save(attempt, data)
    return data


def run(attempt, run_dir, ws, intent_path: Path, llm) -> dict:
    ctx = prepare(attempt, run_dir, intent_path)
    return save(attempt, run_dir, ws, intent_path, ctx, llm.ask("intent_check", ctx["user"], IntentCheckOut))


def decide(attempt, run_dir, decisions: dict[str, Decision]) -> dict:
    """逐筆決定候選；確認的寫成 CON。有任何錯誤就什麼都不寫。"""
    if qdoc.is_issued(run_dir, 2):
        return {"ok": False, "errors": ["v2 問題單已發出，第二輪已結束"]}
    data = load(attempt)
    if not data:
        return {"ok": False, "errors": ["還沒比對 intent"]}
    by_id = {c["id"]: c for c in data["candidates"]}
    errors = []
    for cid, d in decisions.items():
        c = by_id.get(cid)
        if not c:
            errors.append(f"{cid}：沒有這筆候選")
        elif c["decision"]:
            errors.append(f"{cid}：已決定過，不能再改；要推翻請到衝突區把對應的 CON 改回仍待問")
        elif d.decision == "dismissed" and not d.reason.strip():
            errors.append(f"{cid}：不算衝突要寫理由")
    if errors:
        return {"ok": False, "errors": errors}
    ev, added = _load_ev(attempt), []
    for cid, d in decisions.items():
        c = by_id[cid]
        c["decision"], c["reason"] = d.decision, d.reason.strip()
        if d.decision == "confirmed":
            c["category"] = d.category or c["category"]
            con_id = rules.next_id(ev["conflicts"], "conflicts")
            ev["conflicts"].append({
                "id": con_id,
                "description": f"intent「{c['intent_section']}」寫「{c['intent_quote']}」，{c['answer_id']} 的回覆是"
                               f"「{c['answer']}」：{c['description']}",
                "source_refs": [f"SRC-INTENT#{c['intent_section']}", f"SRC-ANS#{c['answer_id']}"],
                "category": c["category"], "must_resolve_before": rules.MUST_RESOLVE_BEFORE[c["category"]],
                "status": "open"})
            c["con_id"] = con_id
            added.append(con_id)
    if added:
        _write_ev(attempt, ev)
    _save(attempt, data)
    return {"ok": True, "added": added}


def sync_decisions(evidence_path, intent_path: Path) -> bool:
    """intent 比對產生的 CON：已釐清的在決議紀錄留一行，改回待問或裁決改了就換掉舊行。回傳有沒有改檔。"""
    ev = yaml.safe_load(Path(evidence_path).read_text(encoding="utf-8")) or {}
    want = {c["id"]: intent_md._one_line(c.get("resolution") or "") for c in ev.get("conflicts", [])
            if round2.from_intent(c) and c.get("status") == "resolved"}
    if not intent_path.exists():
        return False
    form = intent_md.parse(intent_path.read_text(encoding="utf-8-sig"))
    kept, have = [], set()
    for ln in form.decisions.splitlines():
        m = _DECISION_LINE.search(ln)
        if m:
            cid = m.group(1)
            if want.get(cid) != m.group(2).strip() or cid in have:
                continue
            have.add(cid)
        kept.append(ln)
    kept += [f"- {date.today().isoformat()} {cid} {DECISION_TAG}：{res}" for cid, res in want.items() if cid not in have]
    if "\n".join(kept) == form.decisions:
        return False
    form.decisions = "\n".join(kept)
    intent_path.write_text(intent_md.render(form), encoding="utf-8")
    return True


def v2_blocker(attempt, data: Optional[dict] = None) -> Optional[str]:
    """不能發 v2 的原因；可以發就回 None。data 是呼叫端已載入的 SA-intent-check.yaml，沒給就自己讀。"""
    sha = _answers_sha(attempt)
    if sha is None:
        return None
    data = data if data is not None else load(attempt)
    if not data or data.get("answers_sha") != sha:
        return "答案存檔後還沒比對 intent，先按「比對 intent」"
    n = sum(1 for c in data["candidates"] if not c["decision"])
    return f"還有 {n} 筆 intent 比對候選未決定" if n else None
