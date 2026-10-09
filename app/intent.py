"""intent/<代號>.md 與表單欄位互轉。檔案由 render() 依固定格式產生，Gate 的 rules.check_intent 照常檢查。"""
import re
from typing import Literal

from pydantic import BaseModel

from .rules import INTENT_PENDING

# (段名, 寫在該段開頭的填寫說明)
SECTIONS = [
    ("問題", "現在做不到什麼、或什麼事很痛。用提出者自己的話，不要改寫成規格。可直接貼需求單或 email 原文。"),
    ("誰受影響", "使用者單位 / 模組 / 相關 SUNON_ 物件（已知的話）。"),
    ("期望結果", "做成之後看得到的差別。不寫實作方式，不寫資料表或欄位名。"),
    ("約束", "不可動的東西、資料範圍（ORG_ID／帳別）、明確不做的事。"),
]
Q_SECTION, Q_HINT = "待答問題", "格式：「1. [P0] 問題」，下一行「   答：答案」。P0＝不答就不能動工且答錯不可逆，其餘標 P1。"
D_SECTION = "決議紀錄"
# 已確認但是按「全部已確認」帶入的段落：Gate 照常放行，SA 文件標出來，和逐段勾選分開
BULK_MARK = "<!-- 全選帶入，未逐段勾選 -->"

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_KEEP_COMMENT = "<!-- 已移除"  # 起草時比對不到原文的引用，留給人看，不當填寫說明丟掉
_TITLE = re.compile(r"^#\s*Intent\s*[:：]\s*(.*)$", re.M)
_META = re.compile(r"提出者\s*[:：]\s*(.*?)\s+日期\s*[:：]\s*(.*?)\s+狀態\s*[:：]\s*(\S*)")
_ITEM = re.compile(r"^\s*\d+\.\s*(?:\[(P0|P1)\])?\s*(.*)$")
_ANSWER = re.compile(r"^\s*答\s*[:：]\s*(.*)$")


class Section(BaseModel):
    text: str
    confirmed: bool
    bulk: bool = False


class Question(BaseModel):
    priority: Literal["P0", "P1"]
    question: str
    answer: str


class IntentForm(BaseModel):
    title: str
    proposer: str
    date: str
    status: str
    sections: dict[str, Section]
    questions: list[Question]
    questions_confirmed: bool
    questions_bulk: bool = False
    decisions: str


def _split(md: str) -> dict[str, str]:
    secs, cur = {}, None
    for line in md.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
            secs[cur] = []
        elif cur is not None:
            secs[cur].append(line)
    return {k: "\n".join(v) for k, v in secs.items()}


def _strip_comments(text: str) -> str:
    """去掉填寫說明與待確認標記，保留「已移除」註解。"""
    return _COMMENT.sub(lambda m: m.group(0) if m.group(0).startswith(_KEEP_COMMENT) else "", text).strip()


def _one_line(s: str) -> str:
    return " ".join(s.split())


def parse(md: str) -> IntentForm:
    secs = _split(md)
    title = _TITLE.search(md)
    meta = _META.search(md)
    def confirmed(name):
        return INTENT_PENDING not in secs.get(name, "")

    def bulk(name):
        return confirmed(name) and BULK_MARK in secs.get(name, "")

    sections = {name: Section(text=_strip_comments(secs.get(name, "")), confirmed=confirmed(name), bulk=bulk(name))
                for name, _ in SECTIONS}
    questions: list[Question] = []
    for line in _COMMENT.sub("", secs.get(Q_SECTION, "")).splitlines():
        if (m := _ITEM.match(line)):
            questions.append(Question(priority=m.group(1) or "P1", question=m.group(2).strip(), answer=""))
        elif questions and (a := _ANSWER.match(line)):
            questions[-1].answer = a.group(1).strip()
        elif questions and line.strip():  # 題目折行
            questions[-1].question = _one_line(questions[-1].question + " " + line)
    return IntentForm(
        title=title.group(1).strip() if title else "",
        proposer=meta.group(1).strip() if meta else "",
        date=meta.group(2).strip() if meta else "",
        status=meta.group(3).strip() if meta else "draft",
        sections=sections,
        questions=questions,
        questions_confirmed=confirmed(Q_SECTION),
        questions_bulk=bulk(Q_SECTION),
        decisions=_strip_comments(secs.get(D_SECTION, "")),
    )


def render(f: IntentForm) -> str:
    def block(name: str, hint: str, body: str, confirmed: bool, bulk: bool = False) -> str:
        lines = [f"## {name}", ""]
        if not confirmed:
            lines.append(INTENT_PENDING)
        elif bulk:
            lines.append(BULK_MARK)
        lines.append(f"<!-- {hint} -->")
        if body.strip():
            lines.append(body.strip())
        return "\n".join(lines) + "\n"

    qs = "\n".join(f"{i}. [{q.priority}] {_one_line(q.question)}\n   答：{_one_line(q.answer)}"
                   for i, q in enumerate(f.questions, 1))
    parts = [
        f"# Intent: {_one_line(f.title)}\n",
        f"提出者: {_one_line(f.proposer) or '<姓名／單位>'}   日期: {_one_line(f.date) or '<YYYY-MM-DD>'}   "
        f"狀態: {_one_line(f.status) or 'draft'}\n",
        "<!-- 本檔可在 SA Agent 入口 Gate 用表單維護。每段看過後勾「已確認」（等於刪掉該段的待確認標記）；"
        "P0 每題都要填答案。全部完成入口 Gate 才放行。 -->\n",
    ]
    for name, hint in SECTIONS:
        s = f.sections.get(name) or Section(text="", confirmed=False)
        parts.append(block(name, hint, s.text, s.confirmed, s.bulk))
    parts.append(block(Q_SECTION, Q_HINT, qs, f.questions_confirmed, f.questions_bulk))
    parts.append(f"## {D_SECTION}\n\n<!-- - YYYY-MM-DD 由 <誰> 決定 <什麼> -->\n" + (f.decisions.strip() + "\n" if f.decisions.strip() else ""))
    return "\n".join(parts)
