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
from app.schemas import (ClassifyOut, ConflictOut, DbJudgeOut, DbVerdict, FactOut, GapOut, InferenceOut,
                         Option, PageGist, QuestionOut, QuestionsOut, Routing, RoutingOut, SkimOut, UnknownOut)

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


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "intent").mkdir()
    (tmp_path / "intent" / "QA01.md").write_text("# intent", encoding="utf-8")
    make_pptx(tmp_path / "簡報.pptx", SLIDES)
    return tmp_path


def start(ws, llm, saver=None):
    deps = Deps(llm=llm, run_sql=fake_sql, run_node=run_node, render_png=None)
    graph = build_graph(deps, saver or InMemorySaver())
    cfg = {"configurable": {"thread_id": "t1"}}
    graph.invoke({"workspace": str(ws), "code": "QA01", "project_name": "QA 測試",
                  "files": [str(ws / "簡報.pptx")]}, cfg)
    return graph, cfg


GATE_OK = {"confirmer": "王小明", "date": "2026-09-28", "env": "test", "intent_p0_answered": True}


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
    assert res["docx"]["code"] == 0, res["docx"]["output"]
    assert (run_dir / "SA-questions_v1.docx").exists()
    # P0 仍 open → 結構正確但 GATE BLOCKED
    assert res["validator"]["code"] == 2, res["validator"]["output"]


def test_gate_rejects_missing_intent(ws):
    (ws / "intent" / "QA01.md").unlink()
    graph, cfg = start(ws, FakeLLM())
    graph.invoke(Command(resume=GATE_OK), cfg)
    p = pending(graph, cfg)
    assert p["step"] == "entry_gate" and any("intent" in e for e in p["error"])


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


def test_guard_sql():
    assert rules.guard_sql("select 1", 50) == "select 1 LIMIT 50"
    for bad in ["delete from x", "select 1; drop table x", "pragma table_info(x)"]:
        with pytest.raises(ValueError):
            rules.guard_sql(bad, 50)
