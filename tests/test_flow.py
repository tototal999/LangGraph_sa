"""唯一接縫：build_graph(deps, checkpointer)。假 LLM、假 SQL，Node 腳本實際執行。"""
from pathlib import Path

import pytest
import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pptx import Presentation

from app import rules
from app.deps import Deps, run_node
from app.graph import build_graph
from app.schemas import (ClassifyOut, ConflictOut, DbJudgeOut, DbVerdict, DraftQuestion, FactOut, GapOut,
                         InferenceOut, IntentDraftOut, Option, PageGist, QuestionOut, QuestionsOut, Quote, Routing,
                         RoutingOut, SkimOut, UnknownOut)

SLIDES = 12  # 兩批：1-10、11-12


def make_pptx(path: Path, n: int) -> None:
    prs = Presentation()
    for i in range(1, n + 1):
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = f"第 {i} 頁"
        s.placeholders[1].text = "WMS 檢驗結果回寫 ERP" if i in (3, 11) else f"內容 {i}"
    prs.save(str(path))


def ref(i: int) -> str:
    return f"SRC-PPT#slide-{i:03d}"


class FakeLLM:
    def __init__(self, run_discovery=True, leak_once=False):
        self.calls: list[str] = []
        self.run_discovery = run_discovery
        self.leak_once = leak_once
        self.seen_related: list[str] = []

    def ask(self, step, user, schema):
        self.calls.append(step)
        if schema is IntentDraftOut:
            return IntentDraftOut(
                title="WMS 檢驗結果回寫", problem=[Quote(text="WMS 檢驗結果回寫 ERP", ref=ref(3))],
                affected=[], expected=[Quote(text="這句來源沒有", ref=ref(3))], constraints=[],
                questions=[DraftQuestion(priority="P0", question="回寫失敗要不要擋出貨？"),
                           DraftQuestion(priority="P1", question="報表要不要分頁？")])
        if schema is SkimOut:
            return SkimOut(
                pages=[PageGist(ref=ref(i), gist=f"g{i}", entities=["WMS"] if i in (3, 11) else [],
                                group="G1" if i in (3, 11) else f"G{i + 1}") for i in range(1, SLIDES + 1)],
                run_discovery=self.run_discovery, hit_rules=["跨系統整合"], need_ebs_context=False,
                material_problem=None)
        if schema is ClassifyOut:
            text = user[0]["text"]
            self.seen_related.append(text)
            if step == "classify_batch_1":
                return ClassifyOut(
                    facts=[FactOut(kind="requirement", statement="系統需接收 WMS 檢驗結果", source_refs=[ref(3)],
                                   claim_category=None),
                           FactOut(kind="current_state_claim", statement="檢驗結果目前由人工匯入",
                                   source_refs=[ref(2)], claim_category="data_ownership"),
                           FactOut(kind="requirement", statement="無效來源", source_refs=["SRC-PPT#slide-999"],
                                   claim_category=None)],
                    inferences=[InferenceOut(statement="ERP 可能是最終資料擁有者", source_refs=[ref(3)],
                                             rationale="箭頭最後回寫 ERP", impact_if_wrong="high")],
                    unknowns=[UnknownOut(question="重送時應更新、忽略還是報錯？", category="idempotency",
                                         priority="P0", reversibility="hard", source_refs=[ref(3)]),
                              UnknownOut(question="畫面欄位顯示名稱？", category="ui", priority="P3",
                                         reversibility="soft", source_refs=[]),
                              UnknownOut(question="是否已有 SUNON_QA_RESULT_T？", category="data_ownership",
                                         priority="P1", reversibility="soft", source_refs=[])],
                    conflicts=[], as_is_gaps=[GapOut(requirement="即時回寫", current_state="每日批次",
                                                     source_refs=[ref(4)])])
            return ClassifyOut(
                facts=[FactOut(kind="requirement", statement="ERP 排程拉取 WMS", source_refs=[ref(11)],
                               claim_category=None)],
                inferences=[], unknowns=[],
                conflicts=[ConflictOut(description="p3 推送、p11 拉取", source_refs=[ref(3), ref(11)],
                                       category="integration_mode")],
                as_is_gaps=[])
        if schema is RoutingOut:
            return RoutingOut(items=[
                Routing(unknown_id="UNK-001", resolve_by="db", sql="SELECT owner FROM all_tables WHERE table_name='X'"),
                Routing(unknown_id="UNK-002", resolve_by="human", sql=None),
                Routing(unknown_id="UNK-003", resolve_by="defer", sql=None),
                Routing(unknown_id="UNK-004", resolve_by="db",
                        sql="SELECT table_name FROM all_tables WHERE table_name='SUNON_QA_RESULT_T'"),
            ])
        if schema is DbJudgeOut:
            return DbJudgeOut(items=[
                DbVerdict(unknown_id="UNK-001", answered=False, resolution=None, fact_statement=None, db_ref=None),
                DbVerdict(unknown_id="UNK-004", answered=True, resolution="表存在", db_ref="ALL_TABLES:SUNON_QA_RESULT_T",
                          fact_statement="檢驗結果表已存在"),
            ])
        if schema is QuestionsOut:
            if "技術物件名" in user:
                self.leak_once = False
            items = []
            for uid in ["UNK-001", "UNK-002"]:
                if f'"unknown_id": "{uid}"' not in user:
                    continue
                leak = self.leak_once and uid == "UNK-002"
                items.append(QuestionOut(
                    unknown_id=uid,
                    question="是否更新 PO_HEADERS_ALL？" if leak else f"{uid} 業務問題？",
                    why_it_matters_business="是否重複入帳", why_it_matters_tech="影響唯一鍵",
                    options=[Option(key="A", text="忽略"), Option(key="B", text="更新")],
                    recommended_default="A", default_reason="較安全", owner="業務單位"))
            return QuestionsOut(items=items)
        raise AssertionError(step)


def fake_sql(env, sql):
    if "sqlite_master" in sql:
        return {"columns": ["name", "sql"], "rows": [["all_tables", "CREATE TABLE all_tables(owner, table_name)"]]}
    return {"columns": ["table_name"], "rows": [["SUNON_QA_RESULT_T"]]}


INTENT_OK = """# Intent: x

## 問題
檢驗結果要人工抄

## 期望結果
自動回寫

## 待答問題
1. [P0] 擋出貨？
   答：要
"""


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "intent").mkdir()
    (tmp_path / "intent" / "QA01.md").write_text(INTENT_OK, encoding="utf-8")
    make_pptx(tmp_path / "簡報.pptx", SLIDES)
    return tmp_path


def start(ws, llm, saver=None):
    deps = Deps(llm=llm, run_sql=fake_sql, run_node=run_node, render_png=None)
    graph = build_graph(deps, saver or InMemorySaver())
    cfg = {"configurable": {"thread_id": "t1"}}
    graph.invoke({"workspace": str(ws), "code": "QA01", "project_name": "QA 測試",
                  "files": [str(ws / "簡報.pptx")]}, cfg)
    return graph, cfg


GATE_OK = {"confirmer": "王小明", "date": "2026-09-28", "env": "test"}


def pending(graph, cfg):
    st = graph.get_state(cfg)
    return st.tasks[0].interrupts[0].value if st.tasks and st.tasks[0].interrupts else None


def test_full_flow(ws):
    llm = FakeLLM()
    graph, cfg = start(ws, llm)
    assert pending(graph, cfg)["step"] == "entry_gate"
    assert pending(graph, cfg)["source_change_check"] == "SOURCE_CHANGE_CHECK: MANUAL_REQUIRED"

    graph.invoke(Command(resume=GATE_OK), cfg)
    assert pending(graph, cfg)["step"] == "skim_review"
    graph.invoke(Command(resume={"proceed": True}), cfg)
    assert pending(graph, cfg)["step"] == "questions_review"
    assert llm.calls.count("classify_batch_1") == 1 and llm.calls.count("classify_batch_2") == 1

    # 第二批看得到第一批同 group（G1）的條目
    assert "系統需接收 WMS 檢驗結果" in llm.seen_related[1]

    graph.invoke(Command(resume={"approve": True}), cfg)
    st = graph.get_state(cfg).values
    run_dir = ws / "docs" / "sa" / "run-1"
    ev = yaml.safe_load((run_dir / "attempt-1" / "SA-evidence.yaml").read_text(encoding="utf-8"))

    assert (run_dir / "source" / "簡報.pptx").exists()
    assert (run_dir / "attempt-1" / "SA-page-index.md").exists()
    # ID 連號、跨批不撞號
    assert [f["id"] for f in ev["facts"]] == ["FACT-001", "FACT-002", "FACT-003", "FACT-004"]
    # 無效 ref 的 fact 被丟棄
    assert all(f["statement"] != "無效來源" for f in ev["facts"])
    # current_state_claim 自動產生 db unknown
    claim = next(f for f in ev["facts"] if f["kind"] == "current_state_claim")
    assert claim["verify_by"] == "UNK-001"
    u1 = next(u for u in ev["unknowns"] if u["id"] == "UNK-001")
    assert u1["resolve_by"] == "db" and u1["status"] == "open"
    # DB 查到的 unknown：resolved 且留 SRC-DB 痕跡，並新增 current_state fact
    u4 = next(u for u in ev["unknowns"] if u["id"] == "UNK-004")
    assert u4["status"] == "resolved" and "SRC-DB#ALL_TABLES:SUNON_QA_RESULT_T" in u4["source_refs"]
    assert any(f["kind"] == "current_state" for f in ev["facts"])
    # defer
    assert next(u for u in ev["unknowns"] if u["id"] == "UNK-003")["status"] == "deferred"
    # conflict 的 must_resolve_before 由表推導
    assert ev["conflicts"][0]["must_resolve_before"] == rules.MUST_RESOLVE_BEFORE["integration_mode"]
    assert ev["as_is_gaps"][0]["carry_to"] == ["impact"]

    qs = st["questions"]
    assert [q["id"] for q in qs] == ["Q-001", "Q-002"]
    hard = next(q for q in qs if q["unknown_id"] == "UNK-002")
    assert hard["recommended_default"] is None and hard["default_reason"] is None
    assert hard["blocked_artifacts"] == ["data_model", "retry_mechanism"]

    res = st["result"]
    assert res["doc"]["code"] == 0, res["doc"]["output"]
    html = (run_dir / "SA-questions_v1.html").read_text(encoding="utf-8")
    assert "Q-001" in html and "Q-002" in html and (run_dir / "SA-questions_v1.md").exists()
    # P0 仍 open → 結構正確但 GATE BLOCKED
    assert res["validator"]["code"] == 2, res["validator"]["output"]
    # 最後一步產 SA 文件
    assert res["report"]["code"] == 0
    rep_md = (run_dir / "SA-report.md").read_text(encoding="utf-8")
    assert "GATE BLOCKED" in rep_md and "CON-001" in rep_md and "FACT-001" in rep_md and "檢驗結果要人工抄" in rep_md
    assert (run_dir / "SA-report.html").exists()

    # ---------- 第二輪：回填答案 ----------
    from app import round2
    from app.graph import run_validator
    attempt = run_dir / "attempt-1"
    validate = lambda p: run_validator(Deps(llm=None, run_sql=None, run_node=run_node, render_png=None), p)
    A = round2.Answer
    q_of = {q["unknown_id"]: q["id"] for q in qs}
    assert round2.validate_answers(qs, [], {q_of["UNK-002"]: A(action="deferred", answer="下期")}) == [f"{q_of['UNK-002']}：P0 不可延後"]

    answers = {qid: A(action="answered", answer="要擋出貨") for qid in q_of.values()}
    r2 = round2.run(attempt, run_dir, "QA 測試", answers, validate)
    ev2 = yaml.safe_load((attempt / "SA-evidence.yaml").read_text(encoding="utf-8"))
    units = {u["id"]: u for u in ev2["unknowns"]}
    assert ev2["provenance"]["round"] == 2
    for uid, qid in q_of.items():
        u = units[uid]
        assert f"SRC-ANS#{qid}" in u["source_refs"]
        if u["resolve_by"] == "db":  # 現況查證題：人工答案只記錄，維持 open
            assert u["status"] == "open" and u["resolution"].startswith("人工回覆")
        else:
            assert u["status"] == "resolved" and u["resolution"] == "要擋出貨"
    # validator 以檔案為準：P0 仍 open，或 conflict 仍 open 且有 must_resolve_before → BLOCKED
    blocked = any(u.get("priority") == "P0" and u["status"] == "open" for u in ev2["unknowns"]) or \
        any(c["status"] == "open" and c.get("must_resolve_before") for c in ev2.get("conflicts", []))
    assert blocked  # fixture 有一筆 open conflict（CON-001），回填答案不會解掉它
    assert r2["validator"]["code"] == 2, r2["validator"]["output"]
    # v2 只列仍 open 的題，Q-id 不重編
    left = [q_of[u] for u in q_of if units[u]["status"] == "open"]
    assert r2["remaining"] == len(left)
    if left:
        v2 = (run_dir / "SA-questions_v2.html").read_text(encoding="utf-8")
        assert all(q in v2 for q in left) and all(q not in v2 for q in q_of.values() if q not in left)
    # 已回答改回待問＝推翻答案，material_change_count +1；同一份答案重複套用結果不變
    hard_q = q_of["UNK-002"]
    round2.run(attempt, run_dir, "QA 測試", {**answers, hard_q: A(action="pending")}, validate)
    ev3 = yaml.safe_load((attempt / "SA-evidence.yaml").read_text(encoding="utf-8"))
    u2 = next(u for u in ev3["unknowns"] if u["id"] == "UNK-002")
    assert u2["status"] == "open" and u2["resolution"] is None and f"SRC-ANS#{hard_q}" not in u2["source_refs"]
    assert ev3["provenance"]["material_change_count"] == 1
    round2.run(attempt, run_dir, "QA 測試", {**answers, hard_q: A(action="pending")}, validate)
    ev4 = yaml.safe_load((attempt / "SA-evidence.yaml").read_text(encoding="utf-8"))
    assert ev4["provenance"]["material_change_count"] == 1

    # ---------- 衝突：在回填頁釐清 ----------
    con = round2.load_conflicts(ev4)
    assert [c["id"] for c in con] == ["CON-001"]
    assert round2.validate_answers(qs, con, {"CON-001": A(action="deferred", answer="下期")}) == ["CON-001：衝突不可延後"]
    assert round2.validate_answers(qs, con, {"CON-001": A(action="answered", answer=" ")}) == ["CON-001：已釐清要填以哪邊為準與理由"]
    r5 = round2.run(attempt, run_dir, "QA 測試", {**answers, "CON-001": A(action="answered", answer="以 p11 拉取為準")}, validate)
    ev5 = yaml.safe_load((attempt / "SA-evidence.yaml").read_text(encoding="utf-8"))
    c1 = ev5["conflicts"][0]
    assert c1["status"] == "resolved" and c1["resolution"] == "以 p11 拉取為準" and "SRC-ANS#CON-001" in c1["source_refs"]
    p0_open = any(u.get("priority") == "P0" and u["status"] == "open" for u in ev5["unknowns"])
    assert r5["validator"]["code"] == (2 if p0_open else 0), r5["validator"]["output"]
    # 釐清後改回待問＝推翻，計數 +1，來源仍保留原本兩頁
    round2.run(attempt, run_dir, "QA 測試", answers, validate)
    ev6 = yaml.safe_load((attempt / "SA-evidence.yaml").read_text(encoding="utf-8"))
    c1 = ev6["conflicts"][0]
    assert c1["status"] == "open" and c1["resolution"] is None and c1["source_refs"] == [ref(3), ref(11)]
    assert ev6["provenance"]["material_change_count"] == 2

    # ---------- 已發出：issued/ 有存檔就不得重產 ----------
    from app import qdoc
    assert qdoc.write(qs, 1, "QA 測試", run_dir)["code"] == 0  # 未發出可重產覆蓋
    qdoc.issue(run_dir, 1)
    assert (run_dir / "issued" / "SA-questions_v1.html").exists()
    blocked_doc = qdoc.write(qs, 1, "QA 測試", run_dir)
    assert blocked_doc["code"] == 1 and "已發出" in blocked_doc["output"]
    with pytest.raises(ValueError):
        qdoc.issue(run_dir, 1)
    if left:  # v2 發出後回填頁不能再存檔，evidence 不變
        qdoc.issue(run_dir, 2)
        before = (attempt / "SA-evidence.yaml").read_text(encoding="utf-8")
        r7 = round2.run(attempt, run_dir, "QA 測試", {**answers, "CON-001": A(action="answered", answer="x")}, validate)
        assert r7["ok"] is False and "已發出" in r7["errors"][0]
        assert (attempt / "SA-evidence.yaml").read_text(encoding="utf-8") == before


def test_intent_check(ws):
    """第二輪答案比對 intent：候選經人確認才變 CON；不算衝突要理由；釐清後回寫 intent 決議紀錄；未比對擋 v2。"""
    from app import intent as im, intent_check as ic, qdoc, round2
    from app.graph import run_validator
    from app.schemas import IntentCandidate, IntentCheckOut
    graph, cfg = start(ws, FakeLLM())
    for resume in (GATE_OK, {"proceed": True}, {"approve": True}):
        graph.invoke(Command(resume=resume), cfg)
    st = graph.get_state(cfg).values
    run_dir, attempt, intent = Path(st["run_dir"]), Path(st["attempt_dir"]), ws / "intent" / "QA01.md"
    validate = lambda p: run_validator(Deps(llm=None, run_sql=None, run_node=run_node, render_png=None), p)
    ev_path = attempt / "SA-evidence.yaml"
    load_ev = lambda: yaml.safe_load(ev_path.read_text(encoding="utf-8"))
    A = round2.Answer
    q1, q2 = [q["id"] for q in st["questions"]]
    answers = {q1: A(action="answered", answer="人工抄寫維持不變"), q2: A(action="answered", answer="不擋")}
    round2.run(attempt, run_dir, "QA 測試", answers, validate)

    # 存了答案還沒比對 → 不能發 v2
    assert "比對" in ic.v2_blocker(attempt)

    class CheckLLM:
        def __init__(self):
            self.users = []

        def ask(self, step, user, schema):
            self.users.append((step, user))
            return IntentCheckOut(items=[
                IntentCandidate(intent_section="期望結果", intent_quote="自動回寫", answer_id=q1,
                                description="intent 要自動回寫，答案說維持人工抄寫", category="integration_mode"),
                IntentCandidate(intent_section="問題", intent_quote="檢驗結果要人工抄", answer_id=q2,
                                description="措辭不同但不矛盾", category="ui"),
                IntentCandidate(intent_section="問題", intent_quote="x", answer_id="Q-999", description="不存在的題", category="ui"),
                IntentCandidate(intent_section="不存在的段", intent_quote="x", answer_id=q1, description="x", category="ui"),
            ])

    llm = CheckLLM()
    res = ic.run(attempt, run_dir, ws, intent, llm)
    # 無效 answer_id、無效段落丟掉；送給 LLM 的內容含 intent 原文與答案
    assert [c["id"] for c in res["candidates"]] == ["IC-001", "IC-002"]
    step, user = llm.users[0]
    assert step == "intent_check" and "自動回寫" in user and "人工抄寫維持不變" in user
    # intent 快照放在本 run 的 source/，以 SRC-INTENT 宣告
    src = next(s for s in load_ev()["sources"] if s["id"] == "SRC-INTENT")
    assert "run-1/source/" in src["snapshot"] and (ws / src["snapshot"]).read_text(encoding="utf-8") == intent.read_text(encoding="utf-8")
    assert validate(str(ev_path))["code"] != 1
    # 候選還沒決定 → 仍擋 v2
    assert "未決定" in ic.v2_blocker(attempt)

    # 不算衝突要寫理由；有錯時什麼都不寫
    before = ev_path.read_text(encoding="utf-8")
    D = ic.Decision
    r = ic.decide(attempt, run_dir, {"IC-001": D(decision="confirmed"), "IC-002": D(decision="dismissed", reason=" ")})
    assert r["ok"] is False and "IC-002" in r["errors"][0] and ev_path.read_text(encoding="utf-8") == before

    r = ic.decide(attempt, run_dir, {"IC-001": D(decision="confirmed"), "IC-002": D(decision="dismissed", reason="只是措辭")})
    assert r["ok"] is True and r["added"] == ["CON-002"]
    con = next(c for c in load_ev()["conflicts"] if c["id"] == "CON-002")
    assert con["status"] == "open" and con["category"] == "integration_mode"
    assert con["must_resolve_before"] == rules.MUST_RESOLVE_BEFORE["integration_mode"]
    assert con["source_refs"] == ["SRC-INTENT#期望結果", f"SRC-ANS#{q1}"]
    assert "自動回寫" in con["description"] and "人工抄寫維持不變" in con["description"]
    assert load_ev()["provenance"]["material_change_count"] == 0  # 新增 CON 不加計數
    assert validate(str(ev_path))["code"] == 2  # 新 CON 擋 GATE
    assert ic.v2_blocker(attempt) is None
    # 已決定的不能再改
    assert ic.decide(attempt, run_dir, {"IC-002": D(decision="confirmed")})["ok"] is False

    # 再比對一次：同段落＋同答案的候選不重複出現
    res2 = ic.run(attempt, run_dir, ws, intent, CheckLLM())
    assert [c["id"] for c in res2["candidates"]] == ["IC-001", "IC-002"]

    # 新 CON 在回填頁釐清 → 回寫 intent 決議紀錄；改回待問 → 那一行移除
    assert "CON-002" in [c["id"] for c in round2.load_conflicts(load_ev())]
    answers2 = {**answers, "CON-002": A(action="answered", answer="以答案為準，維持人工抄寫")}
    round2.run(attempt, run_dir, "QA 測試", answers2, validate)
    ic.sync_decisions(ev_path, intent)
    dec = im.parse(intent.read_text(encoding="utf-8")).decisions
    assert "CON-002 裁決（intent 比對）：以答案為準，維持人工抄寫" in dec
    ic.sync_decisions(ev_path, intent)  # 重跑不會多一行
    assert im.parse(intent.read_text(encoding="utf-8")).decisions.count("CON-002") == 1
    # 答案改過 → 要重新比對才能發 v2
    assert "比對" in ic.v2_blocker(attempt)
    round2.run(attempt, run_dir, "QA 測試", answers, validate)
    ic.sync_decisions(ev_path, intent)
    assert "CON-002" not in im.parse(intent.read_text(encoding="utf-8")).decisions

    # v2 已發出 → 不能再比對（現況查證題維持 open，一定有 v2）
    qdoc.issue(run_dir, 2)
    with pytest.raises(ValueError):
        ic.run(attempt, run_dir, ws, intent, CheckLLM())


def test_round2_edge_cases(tmp_path):
    from app import round2
    A = round2.Answer
    # 現況查證題先延後再改已回答 → 回到 open，留在 v2
    ev = {"unknowns": [{"id": "UNK-009", "resolve_by": "db", "status": "deferred", "resolution": "延後：下期",
                        "source_refs": ["SRC-ANS#Q-009"]}], "conflicts": []}
    q9 = [{"id": "Q-009", "unknown_id": "UNK-009", "priority": "P1"}]
    assert round2.overturnable(ev["unknowns"][0], "Q-009")  # 延後過的改回待問算推翻
    round2.apply(ev, q9, {"Q-009": A(action="answered", answer="有")})
    assert ev["unknowns"][0]["status"] == "open" and round2.remaining(q9, ev) == q9
    assert not round2.overturnable(ev["unknowns"][0], "Q-009")  # 現況查證題的人工答案維持 open，不算

    # 有未解題目產了 v2 → 之後全部處理完 → 過時的 v2 要刪掉，不能被發出
    run_dir, attempt = tmp_path / "run-1", tmp_path / "run-1" / "attempt-1"
    attempt.mkdir(parents=True)
    q = {"id": "Q-001", "unknown_id": "UNK-001", "priority": "P1", "question": "要不要擋出貨？",
         "why_it_matters_business": "影響出貨", "reversibility": "soft"}
    (attempt / "SA-questions.md").write_text("```yaml\n" + yaml.safe_dump([q], allow_unicode=True) + "```\n", encoding="utf-8")
    (attempt / "SA-evidence.yaml").write_text(yaml.safe_dump(
        {"unknowns": [{"id": "UNK-001", "resolve_by": "human", "status": "open", "resolution": None}], "conflicts": []},
        allow_unicode=True), encoding="utf-8")
    ok = lambda p: {"code": 0}
    assert round2.run(attempt, run_dir, "P", {"Q-001": A(action="pending")}, ok)["remaining"] == 1
    assert (run_dir / "SA-questions_v2.html").exists()
    r = round2.run(attempt, run_dir, "P", {"Q-001": A(action="answered", answer="要")}, ok)
    assert r["remaining"] == 0 and not (run_dir / "SA-questions_v2.html").exists() and not (run_dir / "SA-questions_v2.md").exists()
    from app import qdoc
    with pytest.raises(ValueError):
        qdoc.issue(run_dir, 2)


def test_report_marks_overruled_facts():
    from app import report
    ev = {"provenance": {"run": 1, "attempt": 1, "round": 2},
          "sources": [{"id": "SRC-DOC", "file": r"C:\x\需求.md"}, {"id": "SRC-ANS"}],
          "facts": [{"id": "FACT-001", "kind": "requirement", "statement": "審核者確認後才發布", "source_refs": ["SRC-DOC#需求.md#p-004"]},
                    {"id": "FACT-002", "kind": "requirement", "statement": "首期 PO／RCV", "source_refs": ["SRC-DOC#需求.md#p-001"]}],
          "unknowns": [{"id": "UNK-001", "priority": "P1", "status": "resolved", "question": "要不要審核？",
                        "resolution": "不需人員確認", "source_refs": ["SRC-ANS#Q-001"]}],
          "conflicts": [{"id": "CON-001", "description": "來源要求審核（FACT-001）；Q-001 答不需", "status": "resolved",
                         "resolution": "以 Q-001 為準", "must_resolve_before": ["data_model"], "source_refs": ["SRC-ANS#Q-001"]}],
          "as_is_gaps": [], "inferences": []}
    secs = report.build(ev, [{"id": "Q-001", "unknown_id": "UNK-001", "question": "Wiki 要不要人工確認？"}], None, {"code": 0}, "P")
    facts = {i["id"]: i for i in next(s for s in secs if s["title"] == "需求與現況")["items"]}
    assert facts["FACT-001"]["flag"] and not facts["FACT-002"]["flag"]
    md = report.render_md(secs, "P SA")
    assert "⚠ **FACT-001**" in md and "出現在已裁決的 CON-001" in md
    assert "（Q-001） Wiki 要不要人工確認？" in md and "GATE PASS" in md and "需求.md p-004" in md
    assert "<html" in report.render_html(secs, "P SA")
    # 已確認的推論列在已定案事項，未確認的列在未決
    ev["inferences"] = [{"id": "INF-001", "statement": "ERP 是資料擁有者", "confirmed": True, "rationale": "Q-001 確認", "source_refs": []},
                        {"id": "INF-002", "statement": "可能不限 PO", "confirmed": False, "source_refs": []}]
    secs = report.build(ev, [], None, {"code": 0}, "P")
    ids = lambda title: [i["id"] for i in next(s for s in secs if s["title"] == title)["items"]]
    assert "INF-001" in ids("已定案事項") and "INF-002" in ids("未決與延後") and "INF-001" not in ids("未決與延後")


def test_missing_intent_is_drafted_and_gated(ws):
    intent = ws / "intent" / "QA01.md"
    intent.unlink()
    llm = FakeLLM()
    graph, cfg = start(ws, llm)
    assert pending(graph, cfg)["intent_drafted"] is True
    md = intent.read_text(encoding="utf-8")
    # 原文比對得到的引用寫進正文，比對不到的只留註解
    assert "> WMS 檢驗結果回寫 ERP（SRC-PPT#slide-003）" in md
    assert "> 這句來源沒有" not in md and "找不到原文：這句來源沒有" in md
    assert "1. [P0] 回寫失敗要不要擋出貨？\n   答：" in md

    graph.invoke(Command(resume=GATE_OK), cfg)
    p = pending(graph, cfg)
    assert p["step"] == "entry_gate" and p["intent_drafted"] is False
    assert any("待確認" in e for e in p["error"])
    assert any(e.startswith("P0 未答：1. [P0]") for e in p["error"])
    assert any("期望結果" in e for e in p["error"])
    assert llm.calls.count("intent_draft") == 1  # 續跑不會重新起草、不會蓋掉使用者改的內容

    # 使用者改完：刪標記、補期望結果、答 P0
    md = md.replace(rules.INTENT_PENDING, "").replace("## 期望結果\n", "## 期望結果\n自動回寫\n")
    intent.write_text(md.replace("   答：\n2.", "   答：要擋\n2."), encoding="utf-8")
    graph.invoke(Command(resume=GATE_OK), cfg)
    assert pending(graph, cfg)["step"] == "skim_review"


def test_check_intent_rules():
    assert rules.check_intent(INTENT_OK) == []
    assert rules.check_intent(INTENT_OK.replace("答：要", "答: 要")) == []  # 半形冒號也算
    errs = rules.check_intent(INTENT_OK.replace("   答：要\n", "").replace("檢驗結果要人工抄", "<!-- 提示 -->"))
    assert errs == ["intent 的「問題」是空的", "P0 未答：1. [P0] 擋出貨？"]


def test_skim_says_skip_ends(ws):
    llm = FakeLLM(run_discovery=False)
    graph, cfg = start(ws, llm)
    graph.invoke(Command(resume=GATE_OK), cfg)
    graph.invoke(Command(resume={"proceed": False}), cfg)
    assert graph.get_state(cfg).next == ()
    assert "classify_batch_1" not in llm.calls


def test_tech_token_rewritten_once(ws):
    llm = FakeLLM(leak_once=True)
    graph, cfg = start(ws, llm)
    graph.invoke(Command(resume=GATE_OK), cfg)
    graph.invoke(Command(resume={"proceed": True}), cfg)
    assert llm.calls.count("gen_questions") == 2
    qs = graph.get_state(cfg).values["questions"]
    assert not any(rules.tech_leaks(q) for q in qs)


def test_reject_questions_regenerates_with_feedback(ws):
    llm = FakeLLM()
    graph, cfg = start(ws, llm)
    graph.invoke(Command(resume=GATE_OK), cfg)
    graph.invoke(Command(resume={"proceed": True}), cfg)
    graph.invoke(Command(resume={"approve": False, "feedback": "選項太少"}), cfg)
    assert llm.calls.count("gen_questions") == 2
    assert pending(graph, cfg)["step"] == "questions_review"


def test_time_travel_reruns_only_from_checkpoint(ws):
    llm = FakeLLM()
    graph, cfg = start(ws, llm)
    graph.invoke(Command(resume=GATE_OK), cfg)
    graph.invoke(Command(resume={"proceed": True}), cfg)
    # 找「第 2 批要執行前」的 checkpoint
    target = next(h for h in graph.get_state_history(cfg)
                  if h.next == ("classify_batch",) and h.values.get("batch_idx") == 1)
    before = list(llm.calls)
    graph.invoke(None, target.config)
    rerun = llm.calls[len(before):]
    assert rerun[0] == "classify_batch_2"
    assert "skim" not in rerun and "classify_batch_1" not in rerun


def test_xlsx_source_pages(ws):
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.title = "專案管理"
    wb.active.append(["專案名稱", "條碼圖檔整合助手"])
    big = wb.create_sheet("每日工作報告")
    for i in range(45):
        big.append([f"工作 {i}", i])
    wb.save(ws / "報告.xlsx")

    deps = Deps(llm=FakeLLM(), run_sql=fake_sql, run_node=run_node, render_png=None)
    graph = build_graph(deps, InMemorySaver())
    cfg = {"configurable": {"thread_id": "x1"}}
    graph.invoke({"workspace": str(ws), "code": "QA01", "project_name": "x", "files": [str(ws / "報告.xlsx")]}, cfg)
    graph.invoke(Command(resume=GATE_OK), cfg)
    st = graph.get_state(cfg).values
    assert [p["ref"] for p in st["pages"]] == [
        "SRC-XLS#報告.xlsx#sheet-專案管理",
        "SRC-XLS#報告.xlsx#sheet-每日工作報告-1",
        "SRC-XLS#報告.xlsx#sheet-每日工作報告-2",
    ]
    assert "條碼圖檔整合助手" in st["pages"][0]["text"]
    assert st["evidence"]["sources"][0]["snapshot"] == "docs/sa/run-1/source/報告.xlsx"


def test_md_txt_source_pages(ws):
    (ws / "架構.md").write_text("# 標題\n\n" + "\n".join(f"- 第 {i} 行" for i in range(35)), encoding="utf-8")
    (ws / "備忘.txt").write_bytes("條碼圖檔整合\n".encode("cp950"))

    deps = Deps(llm=FakeLLM(), run_sql=fake_sql, run_node=run_node, render_png=None)
    graph = build_graph(deps, InMemorySaver())
    cfg = {"configurable": {"thread_id": "x2"}}
    files = [str(ws / "架構.md"), str(ws / "備忘.txt")]
    graph.invoke({"workspace": str(ws), "code": "QA01", "project_name": "x", "files": files}, cfg)
    graph.invoke(Command(resume=GATE_OK), cfg)
    st = graph.get_state(cfg).values
    assert [p["ref"] for p in st["pages"]] == [
        "SRC-DOC#架構.md#p-001",
        "SRC-DOC#架構.md#p-002",
        "SRC-DOC2#備忘.txt#p-001",
    ]
    assert st["pages"][0]["text"].startswith("# 標題")
    assert st["pages"][2]["text"] == "條碼圖檔整合"


def test_guard_sql():
    assert rules.guard_sql("select 1", 50) == "select 1 LIMIT 50"
    for bad in ["delete from x", "select 1; drop table x", "pragma table_info(x)"]:
        with pytest.raises(ValueError):
            rules.guard_sql(bad, 50)


def test_intent_form_roundtrip():
    from app import intent as im
    hand = (
        "# Intent: 知識庫\n\n提出者: 王小明   日期: 2026-10-02   狀態: draft\n\n"
        "## 問題\n\n<!-- 待確認 -->\n<!-- 填寫說明 -->\n> 原文一句（SRC-DOC#a.md#p-001）\n"
        "<!-- 已移除，在 SRC-DOC#a.md#p-001 找不到原文：亂寫 -->\n\n"
        "## 誰受影響\n\n同事\n\n## 期望結果\n\n<!-- 說明 -->\n\n## 約束\n\n\n"
        "## 待答問題\n\n<!-- 格式說明 -->\n1. [P0] 管理員可否查看\n   私人案例？\n   答：yes\n2. [P1] 保存多久？\n   答：\n3. 沒標優先序\n\n"
        "## 決議紀錄\n\n<!-- - YYYY-MM-DD 由 <誰> 決定 <什麼> -->\n- 2026-10-02 由 王小明 決定 先做 PO\n"
    )
    f = im.parse(hand)
    assert (f.title, f.proposer, f.date, f.status) == ("知識庫", "王小明", "2026-10-02", "draft")
    assert f.sections["問題"].confirmed is False and f.sections["誰受影響"].confirmed is True
    # 填寫說明丟掉，「已移除」註解保留
    assert f.sections["問題"].text.startswith("> 原文一句") and "已移除" in f.sections["問題"].text
    assert f.sections["期望結果"].text == ""
    assert [(q.priority, q.question, q.answer) for q in f.questions] == [
        ("P0", "管理員可否查看 私人案例？", "yes"), ("P1", "保存多久？", ""), ("P1", "沒標優先序", "")]
    assert f.decisions == "- 2026-10-02 由 王小明 決定 先做 PO"
    # render 後再 parse 不變
    assert im.parse(im.render(f)) == f

    # 表單全部勾已確認、補上期望結果 → Gate 放行；P0 答案清空 → 擋下
    for s in f.sections.values():
        s.confirmed = True
    f.questions_confirmed = True
    f.sections["期望結果"].text = "同事查得到答案"
    assert rules.check_intent(im.render(f)) == []
    f.questions[0].answer = ""
    assert rules.check_intent(im.render(f)) == ["P0 未答：1. [P0] 管理員可否查看 私人案例？"]


def test_intent_bulk_confirm():
    """「全部已確認」帶入的段落要和逐段勾選分開記錄：存檔後還在、Gate 照常放行、SA 文件摘要列出來。"""
    from app import intent as im, report
    f = im.IntentForm(
        title="知識庫", proposer="王小明", date="2026-10-09", status="draft",
        sections={"問題": im.Section(text="查不到案例", confirmed=True, bulk=True),
                  "誰受影響": im.Section(text="同事", confirmed=True),
                  "期望結果": im.Section(text="查得到", confirmed=True),
                  "約束": im.Section(text="", confirmed=False, bulk=True)},  # 沒勾已確認，bulk 不成立
        questions=[], questions_confirmed=True, questions_bulk=True, decisions="")
    md = im.render(f)
    g = im.parse(md)
    assert g.sections["問題"].bulk is True and g.sections["誰受影響"].bulk is False
    assert g.sections["約束"].bulk is False and g.questions_bulk is True
    assert im.parse(im.render(g)) == g
    # 全選帶入仍算已確認，Gate 只擋約束未勾
    assert rules.check_intent(md) == rules.check_intent(md.replace(im.BULK_MARK + "\n", ""))
    # SA 文件摘要列出全選帶入的段落
    rows = dict(report.build({}, [], g, {"code": 0}, "知識庫")[0]["rows"])
    assert rows["intent 確認方式"] == "以「全部已確認」帶入、未逐段勾選：問題、待答問題"
    g.sections["問題"].bulk = g.questions_bulk = False
    rows = dict(report.build({}, [], g, {"code": 0}, "知識庫")[0]["rows"])
    assert rows["intent 確認方式"] == "已確認的段落都逐段勾選"


def test_qdoc_check():
    from app import qdoc
    ok = {"id": "Q-001", "priority": "P0", "reversibility": "hard", "question": "要不要擋出貨？",
          "why_it_matters_business": "影響出貨", "options": {"A": "要"}, "recommended_default": None, "default_reason": None}
    assert qdoc.check([ok]) == []
    bad = [ok, {**ok, "recommended_default": "A", "question": "要不要改 PO_HEADERS_ALL？"}]
    errs = qdoc.check(bad)
    assert "Q-id 重複：Q-001" in errs
    assert any("不可逆題不得有建議預設" in e for e in errs)
    assert any("PO_HEADERS_ALL" in e for e in errs)
