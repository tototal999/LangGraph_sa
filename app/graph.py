"""SA Discovery 流程（M1）：entry_gate → ingest → skim → skim_review → classify_batch⟲ →
gap_routing → gen_questions → questions_review → finalize。"""
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Optional, TypedDict

import yaml
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import config, ingest, qdoc, report, rules
from . import intent as intent_md
from .deps import Deps
from .schemas import ClassifyOut, DbJudgeOut, IntentDraftOut, QuestionsOut, RoutingOut, SkimOut

SUPPORTED = (".pptx", ".docx", ".xlsx", ".md", ".txt")


class SAState(TypedDict, total=False):
    # 建立專案時給定
    workspace: str
    code: str
    project_name: str
    files: list[str]
    # 入口 Gate
    gate: dict
    # ingest
    run: int
    run_dir: str
    attempt_dir: str
    pages: list[dict]
    batches: list[list[str]]
    batch_idx: int
    evidence: dict
    # skim
    skim: dict
    proceed: bool
    # 出題
    questions: list[dict]
    feedback: Optional[str]
    approved: bool
    db_log: list[dict]
    result: dict
    warnings: list[str]


# ---------- 共用 ----------
def _dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000)


def _write_evidence(state: SAState, evidence: dict) -> None:
    Path(state["attempt_dir"], "SA-evidence.yaml").write_text(_dump_yaml(evidence), encoding="utf-8")


def _page_block(page: dict) -> str:
    body = page["text"] or ("（無文字，含圖片）" if page["has_picture"] else "（空白頁）")
    return f"=== {page['ref']} ===\n{body}"


def _image_block(png: str) -> dict:
    return {"type": "image_path", "path": png}


def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _render_intent(draft: IntentDraftOut, pages: dict[str, str]) -> str:
    """模型給的引用逐字比對來源頁，找不到原文的不寫入正文，只留註解。"""

    def quotes(items) -> str:
        out = []
        for q in items:
            if q.ref in pages and _squash(q.text) and _squash(q.text) in _squash(pages[q.ref]):
                out.append(f"> {q.text.strip()}（{q.ref}）")
            else:
                out.append(f"<!-- 已移除，在 {q.ref} 找不到原文：{q.text.strip()} -->")
        return "\n".join(out)

    texts = {"問題": draft.problem, "誰受影響": draft.affected, "期望結果": draft.expected, "約束": draft.constraints}
    return intent_md.render(intent_md.IntentForm(
        title=draft.title, proposer="", date=date.today().isoformat(), status="draft",
        sections={k: intent_md.Section(text=quotes(v), confirmed=False) for k, v in texts.items()},
        questions=[intent_md.Question(priority=q.priority, question=q.question, answer="") for q in draft.questions],
        questions_confirmed=False, decisions="",
    ))


GATE_MEANING = {0: "PASS", 1: "結構錯誤", 2: "GATE BLOCKED"}


def run_validator(deps: Deps, evidence_path: str) -> dict:
    v = deps.run_node("validate-evidence.js", [evidence_path])
    return {"code": v.code, "meaning": GATE_MEANING.get(v.code, f"未知 exit {v.code}"), "output": v.output}


def build_graph(deps: Deps, checkpointer=None):
    def validate(evidence_path: str) -> dict:
        return run_validator(deps, evidence_path)

    def draft_intent(state: SAState, intent: Path) -> None:
        ids = ingest.source_ids(state["files"])
        pages = []
        for f, sid in zip(state["files"], ids):
            if Path(f).exists() and f.lower().endswith(SUPPORTED):
                pages += ingest.extract_pages(Path(f), sid)
        if pages:
            draft = deps.llm.ask("intent_draft", (
                "本次任務：起草 intent 初稿（給需求提出者確認用，不是 SA 產出）。依下列來源頁填欄位：\n"
                "1. problem／affected／expected／constraints 每條的 text 必須從來源逐字複製（可截片段，不可改寫、合併或翻譯），"
                "ref 填該句所在頁 === 後面的 ref。\n"
                "2. problem：現在做不到什麼或什麼事很痛；expected：做成之後看得到的差別，不放資料表、欄位名或實作方式；"
                "affected：受影響的單位、模組或物件；constraints：不可動的東西、資料範圍、明確不做的事。\n"
                "3. 來源沒有就給空陣列，不要湊。\n"
                "4. questions：來源沒講清楚、動工前必須問提出者的問題。只有「不答就不能動工且答錯不可逆」才標 P0，其餘 P1。\n"
                "5. title：一句話標題。\n\n" + "\n\n".join(_page_block(p) for p in pages)
            ), IntentDraftOut)
        else:
            draft = IntentDraftOut(title="<一句話標題>", problem=[], affected=[], expected=[], constraints=[], questions=[])
        intent.parent.mkdir(parents=True, exist_ok=True)
        intent.write_text(_render_intent(draft, {p["ref"]: p["text"] for p in pages}), encoding="utf-8")

    # ---------- 1. 入口 Gate ----------
    def entry_gate(state: SAState) -> dict:
        ws = Path(state["workspace"])
        intent = ws / "intent" / f"{state['code']}.md"
        # interrupt 續跑時本節點會從頭重跑；檔案已存在就不再起草，不會蓋掉使用者改過的內容
        drafted = not intent.exists()
        if drafted:
            draft_intent(state, intent)
        payload = {
            "step": "entry_gate",
            "source_change_check": "SOURCE_CHANGE_CHECK: MANUAL_REQUIRED",
            "sources": [
                {"file": f, "reason": "slide-hash.js 未實作" if f.lower().endswith(".pptx") else "本類型無自動偵測"}
                for f in state["files"]
            ],
            "intent_path": str(intent),
            "intent_drafted": drafted,
            "error": None,
        }
        while True:
            ans = interrupt(payload)
            errors = []
            if not intent.exists():
                errors.append(f"intent 檔不存在：{intent}")
            else:
                errors += rules.check_intent(intent.read_text(encoding="utf-8-sig"))
            if not str(ans.get("confirmer", "")).strip():
                errors.append("缺確認人")
            if not str(ans.get("date", "")).strip():
                errors.append("缺確認日期")
            if ans.get("env") not in ("prod", "test"):
                errors.append("env 必須是 prod 或 test")
            for f in state["files"]:
                if not Path(f).exists():
                    errors.append(f"來源檔不存在：{f}")
                elif not f.lower().endswith(SUPPORTED):
                    errors.append(f"只支援 pptx／docx／xlsx／md／txt：{f}")
            if not errors:
                return {"gate": {k: ans[k] for k in ("confirmer", "date", "env")}}
            payload = {**payload, "error": errors}

    # ---------- 2. ingest ----------
    def ingest_node(state: SAState) -> dict:
        ws = Path(state["workspace"])
        sa_dir = ws / "docs" / "sa"
        run = ingest.next_run(sa_dir)
        run_dir = sa_dir / f"run-{run}"
        attempt_dir = run_dir / "attempt-1"
        attempt_dir.mkdir(parents=True, exist_ok=True)

        snaps = ingest.snapshot(state["files"], run_dir)
        ids = ingest.source_ids(state["files"])
        pages, sources, warnings = [], [], []
        for f, snap, sid in zip(state["files"], snaps, ids):
            src = {"id": sid, "file": f, "snapshot": snap.relative_to(ws).as_posix()}
            if snap.suffix.lower() == ".pptx":
                pp = ingest.pptx_pages(snap, sid)
                src["slides"] = len(pp)
                if deps.render_png:
                    try:
                        pngs = deps.render_png(snap, run_dir / "source" / "png" / sid)
                        for page, png in zip(pp, pngs):
                            page["png"] = str(png)
                    except Exception as e:  # PNG 失敗只影響看圖，不擋文字分析
                        warnings.append(f"{sid} 轉 PNG 失敗，只用文字：{e}")
            elif snap.suffix.lower() == ".xlsx":
                pp = ingest.xlsx_pages(snap, sid)
            elif snap.suffix.lower() in (".md", ".txt"):
                pp = ingest.text_pages(snap, sid)
            else:
                pp = ingest.docx_pages(snap, sid)
            pages += pp
            sources.append(src)

        if not any(p["text"].strip() for p in pages):
            raise ValueError("材料問題：整份沒有可引用的文字（可能全是截圖），Discovery 停止。")

        sources.append({"id": "SRC-DB", "schema": "APPS", "env": state["gate"]["env"]})
        sources.append({"id": "SRC-ANS", "note": "使用者回饋，第二輪填入"})
        evidence = {
            "provenance": {"run": run, "attempt": 1, "round": 1, "material_change_count": 0},
            "sources": sources,
            "facts": [], "inferences": [], "unknowns": [], "conflicts": [], "as_is_gaps": [],
        }
        refs = [p["ref"] for p in pages]
        batches = [refs[i:i + config.BATCH_SIZE] for i in range(0, len(refs), config.BATCH_SIZE)]
        st = {**state, "attempt_dir": str(attempt_dir)}
        _write_evidence(st, evidence)
        return {
            "run": run, "run_dir": str(run_dir), "attempt_dir": str(attempt_dir),
            "pages": pages, "batches": batches, "batch_idx": 0,
            "evidence": evidence, "warnings": warnings, "db_log": [],
        }

    # ---------- 3. 第零輪 skim ----------
    def skim(state: SAState) -> dict:
        pages = state["pages"]
        user = (
            "執行第零輪 skim（單次全篇，不做五分類、不查 DB）。\n"
            "對下列每一頁各回一筆 pages（ref 必須原樣照抄），gist 只描述該頁內容；"
            "談同一流程、同一張表或同一介面的頁給相同 group（G1、G2…）。\n"
            "依 SKILL.md「入口 Gate 與跳過判斷」決定 run_discovery，hit_rules 列出命中的規則原文。"
            "跨模組時 need_ebs_context 為 true。缺頁、整份截圖、明顯半套時填 material_problem，否則 null。\n\n"
            + "\n\n".join(_page_block(p) for p in pages)
        )
        out = deps.llm.ask("skim", user, SkimOut)
        known = {p["ref"] for p in pages}
        got = {g.ref: g for g in out.pages if g.ref in known}
        warnings = list(state.get("warnings", []))
        index = []
        for p in pages:
            g = got.get(p["ref"])
            if g is None:
                warnings.append(f"skim 未涵蓋 {p['ref']}")
                index.append({"p": p["ref"], "gist": "（skim 未涵蓋）", "entities": [], "group": "UNGROUPED"})
            else:
                index.append({"p": p["ref"], "gist": g.gist, "entities": g.entities, "group": g.group})
        skim_result = {
            "index": index,
            "run_discovery": out.run_discovery,
            "hit_rules": out.hit_rules,
            "need_ebs_context": out.need_ebs_context,
            "material_problem": out.material_problem,
            "total_pages": len(pages),
            "batches": [[b[0], b[-1]] for b in state["batches"]],
        }
        header = (
            f"# SA-page-index\n\n- 總頁數：{len(pages)}\n- 跑 Discovery：{'是' if out.run_discovery else '否'}\n"
            f"- 命中規則：{'；'.join(out.hit_rules) or '無'}\n- 需讀 ebs-context：{'是' if out.need_ebs_context else '否'}\n"
            f"- 分批：{'、'.join(f'{a} ~ {b}' for a, b in skim_result['batches'])}\n"
        )
        if out.material_problem:
            header += f"- 材料問題：{out.material_problem}\n"
        Path(state["attempt_dir"], "SA-page-index.md").write_text(
            header + "\n```yaml\n" + _dump_yaml(index) + "```\n", encoding="utf-8"
        )
        return {"skim": skim_result, "warnings": warnings}

    def skim_review(state: SAState) -> dict:
        s = state["skim"]
        ans = interrupt({
            "step": "skim_review",
            "run_discovery": s["run_discovery"],
            "hit_rules": s["hit_rules"],
            "material_problem": s["material_problem"],
            "need_ebs_context": s["need_ebs_context"],
            "page_index": str(Path(state["attempt_dir"], "SA-page-index.md")),
            "warnings": state.get("warnings", []),
        })
        return {"proceed": bool(ans.get("proceed"))}

    # ---------- 4. 第一輪五分類 ----------
    def classify_batch(state: SAState) -> dict:
        idx = state["batch_idx"]
        batch_refs = state["batches"][idx]
        page_by_ref = {p["ref"]: p for p in state["pages"]}
        group_of = {e["p"]: e["group"] for e in state["skim"]["index"]}
        done_refs = {r for b in state["batches"][:idx] for r in b}

        groups = {group_of.get(r) for r in batch_refs} - {"UNGROUPED", None}
        related_refs = sorted(r for r in done_refs if group_of.get(r) in groups)
        ev = json.loads(json.dumps(state["evidence"]))
        related_items = [
            {"id": it["id"], "text": it.get("statement") or it.get("question") or it.get("description")
             or it.get("requirement"), "source_refs": it.get("source_refs", [])}
            for key in rules.ID_PREFIX
            for it in ev[key]
            if set(it.get("source_refs") or []) & set(related_refs)
        ]

        content: list[dict] = [{
            "type": "text",
            "text": (
                f"執行第一輪五分類，第 {idx + 1}/{len(state['batches'])} 批。\n"
                "只回傳本批新增的條目，不要重複既有條目，不要給 id。\n"
                "source_refs 只能用下列頁面標題中的 ref（原樣照抄），或下方「前批相關條目」引用過的 ref。\n"
                "facts.kind 只能是 requirement 或 current_state_claim（簡報聲稱的現況）；"
                "current_state_claim 需填 claim_category，其餘填 null。\n"
                "本批內容若與前批相關條目矛盾，建一筆 conflicts，source_refs 同時引用兩邊的 ref；"
                "目標需求與現況不同是 as_is_gaps，不是 conflict。\n\n"
                "前批相關條目（同 group）：\n" + (_json(related_items) if related_items else "（無）")
            ),
        }]
        for r in batch_refs:
            page = page_by_ref[r]
            content.append({"type": "text", "text": _page_block(page)})
            if page.get("png") and page["has_picture"]:
                content.append(_image_block(page["png"]))

        out = deps.llm.ask(f"classify_batch_{idx + 1}", content, ClassifyOut)
        allowed = set(batch_refs) | set(related_refs)
        warnings = list(state.get("warnings", []))

        def refs_ok(refs: list[str], label: str) -> list[str]:
            kept = [r for r in refs if r in allowed]
            dropped = [r for r in refs if r not in allowed]
            if dropped:
                warnings.append(f"{label} 丟棄無效 source_refs：{dropped}")
            return kept

        for f in out.facts:
            refs = refs_ok(f.source_refs, "fact")
            if not refs:
                warnings.append(f"fact 無有效來源，已丟棄：{f.statement}")
                continue
            fact = {"id": rules.next_id(ev["facts"], "facts"), "kind": f.kind, "statement": f.statement,
                    "source_refs": refs}
            if f.kind == "current_state_claim":
                uid = rules.next_id(ev["unknowns"], "unknowns")
                ev["unknowns"].append({
                    "id": uid, "question": f"驗證簡報現況陳述：{f.statement}",
                    "category": f.claim_category or "data_ownership", "resolve_by": "db",
                    "priority": "P1", "reversibility": "soft", "status": "open",
                    "resolution": None, "risk_owner": None, "source_refs": refs,
                })
                fact["verify_by"] = uid
            ev["facts"].append(fact)
        for i in out.inferences:
            refs = refs_ok(i.source_refs, "inference")
            if not refs:
                warnings.append(f"inference 無有效來源，已丟棄：{i.statement}")
                continue
            ev["inferences"].append({"id": rules.next_id(ev["inferences"], "inferences"), "statement": i.statement,
                                     "source_refs": refs, "rationale": i.rationale,
                                     "impact_if_wrong": i.impact_if_wrong, "confirmed": False})
        for u in out.unknowns:
            item = {"id": rules.next_id(ev["unknowns"], "unknowns"), "question": u.question,
                    "category": u.category, "resolve_by": None, "priority": u.priority,
                    "reversibility": u.reversibility, "status": "open", "resolution": None, "risk_owner": None}
            refs = refs_ok(u.source_refs, "unknown")
            if refs:
                item["source_refs"] = refs
            ev["unknowns"].append(item)
        for c in out.conflicts:
            refs = refs_ok(c.source_refs, "conflict")
            if not refs:
                warnings.append(f"conflict 無有效來源，已丟棄：{c.description}")
                continue
            ev["conflicts"].append({"id": rules.next_id(ev["conflicts"], "conflicts"), "description": c.description,
                                    "source_refs": refs, "category": c.category,
                                    "must_resolve_before": rules.MUST_RESOLVE_BEFORE[c.category], "status": "open"})
        for g in out.as_is_gaps:
            refs = refs_ok(g.source_refs, "as_is_gap")
            if not refs:
                warnings.append(f"as_is_gap 無有效來源，已丟棄：{g.requirement}")
                continue
            ev["as_is_gaps"].append({"id": rules.next_id(ev["as_is_gaps"], "as_is_gaps"),
                                     "requirement": g.requirement, "current_state": g.current_state,
                                     "source_refs": refs, "status": "open", "carry_to": ["impact"]})

        _write_evidence(state, ev)
        return {"evidence": ev, "batch_idx": idx + 1, "warnings": warnings}

    # ---------- 5. Gap 分流 + DB 查證 ----------
    def gap_routing(state: SAState) -> dict:
        ev = json.loads(json.dumps(state["evidence"]))
        env = state["gate"]["env"]
        pending = [u for u in ev["unknowns"] if u["status"] == "open" and u["resolve_by"] in (None, "db")]
        db_log = list(state.get("db_log", []))
        if not pending:
            return {}

        schema = deps.run_sql(env, "SELECT name, sql FROM sqlite_master WHERE type='table' "
                                   "AND name LIKE 'all_%' AND name NOT LIKE 'all_source_fts%'")
        snapshot_ok = "error" not in schema
        schema_text = ("\n".join(r[1] for r in schema["rows"]) if snapshot_ok
                       else f"（快照無法使用：{schema['error']}，不得標 db）")

        user = (
            "依 references/gap-routing.md 為下列每個 unknown 決定 resolve_by（db / human / defer）。\n"
            "標 db 的必須在 sql 給一條查 SQLite 結構快照的 SELECT（SQLite 語法，只能查下列表，欄位名照抄），"
            "其餘 sql 填 null。快照只有 ALL_* 結構，查不到資料值；資料值問題標 human。\n"
            "resolve_by 已是 db 的（簡報現況陳述驗證）仍請給 SQL；快照查不了就標 human。\n\n"
            f"快照結構：\n{schema_text}\n\nunknowns：\n"
            + _json([{"unknown_id": u["id"], "question": u["question"], "category": u["category"],
                      "current_resolve_by": u["resolve_by"]} for u in pending])
        )
        routing = deps.llm.ask("gap_routing", user, RoutingOut)
        by_id = {u["id"]: u for u in ev["unknowns"]}
        results = []
        for r in routing.items:
            u = by_id.get(r.unknown_id)
            if u is None or u not in pending:
                continue
            decision = r.resolve_by
            if decision == "db" and (not snapshot_ok or not r.sql):
                decision = "human"
            if decision == "defer":
                u["resolve_by"], u["status"] = "defer", "deferred"
                continue
            if decision == "human":
                u["resolve_by"] = "human"
                continue
            u["resolve_by"] = "db"
            try:
                sql = rules.guard_sql(r.sql, config.SQL_ROW_LIMIT)
            except ValueError as e:
                db_log.append({"unknown_id": u["id"], "sql": r.sql, "error": f"SQL 被拒：{e}"})
                u["resolve_by"] = "human"
                continue
            res = deps.run_sql(env, sql)
            db_log.append({"unknown_id": u["id"], "sql": sql, "error": res.get("error"),
                           "row_count": len(res.get("rows", []))})
            if "error" in res:
                u["resolve_by"] = "human"
                continue
            results.append({"unknown_id": u["id"], "question": u["question"], "sql": sql,
                            "columns": res["columns"], "rows": res["rows"][:config.SQL_ROW_LIMIT]})
        # 模型漏回的 pending unknown 一律進問題單
        for u in pending:
            if u["resolve_by"] is None:
                u["resolve_by"] = "human"

        if results:
            judge = deps.llm.ask("db_judge", (
                "依查詢結果判斷每個 unknown 是否已被 DB 結構回答。已回答：answered=true，resolution 寫結論，"
                "fact_statement 寫可引用的現況事實，db_ref 寫查證物件（例如 ALL_INDEXES:SUNON_QA_RESULT_T）。"
                "結果不足以回答：answered=false，其餘 null。不得把資料列原樣寫進文字。\n\n" + _json(results)
            ), DbJudgeOut)
            for v in judge.items:
                u = by_id.get(v.unknown_id)
                if u is None or u["resolve_by"] != "db" or u["status"] != "open":
                    continue
                if v.answered and v.resolution and v.fact_statement:
                    db_ref = f"SRC-DB#{v.db_ref or 'ALL_OBJECTS'}"
                    u["status"], u["resolution"] = "resolved", v.resolution
                    u["source_refs"] = list(dict.fromkeys((u.get("source_refs") or []) + [db_ref]))
                    ev["facts"].append({"id": rules.next_id(ev["facts"], "facts"), "kind": "current_state",
                                        "statement": v.fact_statement, "source_refs": [db_ref]})
                else:
                    u["resolve_by"] = "human"
        # 查了沒回的 db unknown 進問題單
        for u in pending:
            if u["resolve_by"] == "db" and u["status"] == "open":
                u["resolve_by"] = "human"
        # validator 規定 verify_by 指向的 unknown 必須是 resolve_by=db；
        # 簡報現況陳述查不到時維持 db + open，由 gen_questions 另外出題問人
        for f in ev["facts"]:
            if f.get("verify_by"):
                u = by_id[f["verify_by"]]
                if u["resolve_by"] != "db":
                    u["resolve_by"] = "db"
                    u["status"] = "open"

        _write_evidence(state, ev)
        return {"evidence": ev, "db_log": db_log}

    # ---------- 6. 出題 ----------
    def gen_questions(state: SAState) -> dict:
        ev = state["evidence"]
        targets = [u for u in ev["unknowns"] if u["status"] == "open"
                   and (u["resolve_by"] == "human" or (u["resolve_by"] == "db" and _is_claim_check(ev, u)))]
        if not targets:
            Path(state["attempt_dir"], "SA-questions.md").write_text("```yaml\n[]\n```\n", encoding="utf-8")
            return {"questions": []}

        def ask(items: list[dict], extra: str) -> dict:
            out = deps.llm.ask("gen_questions", (
                "依 references/evidence-schema.md 的 SA-questions.md 規則，為下列每個 unknown 出一題（unknown_id 照抄）。\n"
                "options 只能用業務語意，不得含實作手段；question、why_it_matters_business、default_reason、options "
                "不得出現 table／欄位／package／view 名稱或任何含底線的全大寫識別字。\n"
                "reversibility 為 hard 的題目 recommended_default 與 default_reason 必須為 null。\n"
                + extra + "\n\nunknowns：\n" + _json(items)
            ), QuestionsOut)
            return {q.unknown_id: q for q in out.items}

        items = [{"unknown_id": u["id"], "question": u["question"], "category": u["category"],
                  "priority": u["priority"], "reversibility": u["reversibility"]} for u in targets]
        extra = f"使用者對上一版的修改意見：{state['feedback']}" if state.get("feedback") else ""
        got = ask(items, extra)

        def build(u: dict, q) -> dict:
            hard = u["reversibility"] == "hard"
            return {
                "priority": u["priority"],
                "reversibility": u["reversibility"],
                "question": q.question,
                "why_it_matters_business": q.why_it_matters_business,
                "why_it_matters_tech": q.why_it_matters_tech,
                "options": {o.key: o.text for o in q.options},
                "recommended_default": None if hard else q.recommended_default,
                "default_reason": None if hard else q.default_reason,
                "owner": q.owner,
                "blocked_artifacts": rules.MUST_RESOLVE_BEFORE[u["category"]],
            }

        missing = [u["id"] for u in targets if u["id"] not in got]
        if missing:
            raise ValueError(f"模型漏出題：{missing}")
        built = {u["id"]: build(u, got[u["id"]]) for u in targets}

        leaking = [u for u in targets if rules.tech_leaks(built[u["id"]])]
        if leaking:
            retry = ask([i for i in items if i["unknown_id"] in {u["id"] for u in leaking}],
                        "上一版對外欄位含技術物件名，改用業務語言重寫，例如「更新 PO_HEADERS_ALL」→「修改採購單主檔」。")
            for u in leaking:
                if u["id"] in retry:
                    built[u["id"]] = build(u, retry[u["id"]])
            still = {u["id"]: rules.tech_leaks(built[u["id"]]) for u in leaking if rules.tech_leaks(built[u["id"]])}
            if still:
                raise ValueError(f"對外欄位仍含技術物件名：{still}")

        questions = []
        for u in targets:
            q = {"id": rules.next_qid(questions), **built[u["id"]], "unknown_id": u["id"]}
            questions.append(q)
        md = "# SA-questions\n\n```yaml\n" + _dump_yaml(questions) + "```\n"
        Path(state["attempt_dir"], "SA-questions.md").write_text(md, encoding="utf-8")
        return {"questions": questions}

    def questions_review(state: SAState) -> dict:
        ans = interrupt({
            "step": "questions_review",
            "questions_md": Path(state["attempt_dir"], "SA-questions.md").read_text(encoding="utf-8"),
            "count": len(state.get("questions", [])),
        })
        if ans.get("approve"):
            return {"approved": True, "feedback": None}
        return {"approved": False, "feedback": str(ans.get("feedback") or "").strip() or None}

    # ---------- 產 docx + validator ----------
    def finalize(state: SAState) -> dict:
        result: dict = {}
        evidence_path = str(Path(state["attempt_dir"], "SA-evidence.yaml"))
        if state.get("questions"):
            result["doc"] = qdoc.write(state["questions"], 1, state.get("project_name") or state["code"],
                                       Path(state["run_dir"]))
        result["validator"] = validate(evidence_path)
        return {"result": result}

    # ---------- SA 文件 ----------
    def report_node(state: SAState) -> dict:
        intent = Path(state["workspace"]) / "intent" / f"{state['code']}.md"
        doc = report.write(state["run_dir"], state["attempt_dir"], state.get("project_name") or state["code"],
                           intent, state["result"]["validator"])
        return {"result": {**state["result"], "report": doc}}

    # ---------- 組圖 ----------
    g = StateGraph(SAState)
    for name, fn in [("entry_gate", entry_gate), ("ingest", ingest_node), ("skim", skim),
                     ("skim_review", skim_review), ("classify_batch", classify_batch),
                     ("gap_routing", gap_routing), ("gen_questions", gen_questions),
                     ("questions_review", questions_review), ("finalize", finalize), ("report", report_node)]:
        g.add_node(name, fn)
    g.add_edge(START, "entry_gate")
    g.add_edge("entry_gate", "ingest")
    g.add_edge("ingest", "skim")
    g.add_edge("skim", "skim_review")
    g.add_conditional_edges("skim_review", lambda s: "classify_batch" if s["proceed"] else END,
                            ["classify_batch", END])
    g.add_conditional_edges("classify_batch",
                            lambda s: "classify_batch" if s["batch_idx"] < len(s["batches"]) else "gap_routing",
                            ["classify_batch", "gap_routing"])
    g.add_edge("gap_routing", "gen_questions")
    g.add_edge("gen_questions", "questions_review")
    g.add_conditional_edges("questions_review", lambda s: "finalize" if s["approved"] else "gen_questions",
                            ["finalize", "gen_questions"])
    g.add_edge("finalize", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)


def _is_claim_check(ev: dict, u: dict) -> bool:
    """此 unknown 是否為某筆 current_state_claim 的驗證項。"""
    return any(f.get("verify_by") == u["id"] for f in ev["facts"])
