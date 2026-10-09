"""模型回傳格式。模型只回內容，不回 ID；ID、推導欄位由程式補。"""
from typing import Literal, Optional

from pydantic import BaseModel

Category = Literal[
    "data_ownership", "transaction_boundary", "multi_org", "integration_mode",
    "idempotency", "compensation", "data_migration", "security", "audit", "ui",
]
Priority = Literal["P0", "P1", "P2", "P3"]


# ---------- skim ----------
class PageGist(BaseModel):
    ref: str
    gist: str
    entities: list[str]
    group: str


class SkimOut(BaseModel):
    pages: list[PageGist]
    run_discovery: bool
    hit_rules: list[str]
    need_ebs_context: bool
    material_problem: Optional[str]


# ---------- 五分類 ----------
class FactOut(BaseModel):
    kind: Literal["requirement", "current_state_claim"]
    statement: str
    source_refs: list[str]
    claim_category: Optional[Category]


class InferenceOut(BaseModel):
    statement: str
    source_refs: list[str]
    rationale: str
    impact_if_wrong: Literal["high", "medium", "low"]


class UnknownOut(BaseModel):
    question: str
    category: Category
    priority: Priority
    reversibility: Literal["hard", "soft"]
    source_refs: list[str]


class ConflictOut(BaseModel):
    description: str
    source_refs: list[str]
    category: Category


class GapOut(BaseModel):
    requirement: str
    current_state: str
    source_refs: list[str]


class ClassifyOut(BaseModel):
    facts: list[FactOut]
    inferences: list[InferenceOut]
    unknowns: list[UnknownOut]
    conflicts: list[ConflictOut]
    as_is_gaps: list[GapOut]


# ---------- gap 分流 ----------
class Routing(BaseModel):
    unknown_id: str
    resolve_by: Literal["db", "human", "defer"]
    sql: Optional[str]


class RoutingOut(BaseModel):
    items: list[Routing]


class DbVerdict(BaseModel):
    unknown_id: str
    answered: bool
    resolution: Optional[str]
    fact_statement: Optional[str]
    db_ref: Optional[str]


class DbJudgeOut(BaseModel):
    items: list[DbVerdict]


# ---------- 出題 ----------
class Option(BaseModel):
    key: Literal["A", "B", "C", "D", "E"]
    text: str


class QuestionOut(BaseModel):
    unknown_id: str
    question: str
    why_it_matters_business: str
    why_it_matters_tech: str
    options: list[Option]
    recommended_default: Optional[str]
    default_reason: Optional[str]
    owner: str


class QuestionsOut(BaseModel):
    items: list[QuestionOut]


# ---------- intent 初稿 ----------
class Quote(BaseModel):
    text: str
    ref: str


class DraftQuestion(BaseModel):
    priority: Literal["P0", "P1"]
    question: str


class IntentDraftOut(BaseModel):
    title: str
    problem: list[Quote]
    affected: list[Quote]
    expected: list[Quote]
    constraints: list[Quote]
    questions: list[DraftQuestion]


# ---------- 第二輪：答案比對 intent ----------
class IntentCandidate(BaseModel):
    intent_section: str
    intent_quote: str
    answer_id: str
    description: str
    category: Category


class IntentCheckOut(BaseModel):
    items: list[IntentCandidate]
