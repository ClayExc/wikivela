"""问答请求、引用来源、结构化核验结论、材料清单与会话视图 Schema。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    document_ids: list[str] | None = Field(default=None, min_length=1, max_length=50)
    query: str = Field(..., min_length=1, max_length=2000)
    kb_ids: list[str] = Field(default_factory=list)
    apply_date: str | None = Field(
        default=None,
        description="可选申请日（YYYY-MM-DD）；也可在问题中直接表述",
    )
    session_id: str | None = None


class CitationItem(BaseModel):
    citation_index: int
    chunk_id: str
    version_id: str
    doc_id: str
    kb_id: str
    doc_title: str
    policy_code: str
    version_label: str
    effective_from: str | None
    effective_to: str | None
    clause_code: str
    section_path: str
    line_start: int
    line_end: int
    excerpt: str


class RuleEvaluationView(BaseModel):
    rule_id: str
    doc_title: str
    policy_code: str
    version_label: str
    clause_code: str
    metric_name: str
    input_value: float
    unit: str
    operator: str
    threshold_value: float
    triggered: bool
    outcome_text: str
    citation_index: int | None = None


class ChecklistItemView(BaseModel):
    text: str
    citation_index: int
    doc_title: str
    policy_code: str
    version_label: str
    clause_code: str
    chunk_id: str


class RetrievalCandidateTrace(BaseModel):
    doc_id: str | None = None
    version_id: str | None = None
    section_path: str | None = None
    excerpt: str | None = None
    chunk_id: str
    doc_title: str
    policy_code: str
    version_label: str
    clause_code: str
    bm25_rank: int | None
    bm25_score: float | None
    dense_rank: int | None
    dense_score: float | None
    rrf_score: float
    final_rank: int | None


class RetrievalTraceView(BaseModel):
    degradation: str | None = None
    token_cache_hits: int = 0
    followup_source: str | None = None
    retrieval_mode: str
    embedding_backend: str
    is_neural_embedding: bool
    scoped_kb_ids: list[str]
    scoped_version_count: int
    scoped_chunk_count: int
    bm25_ms: float
    dense_ms: float
    total_ms: float
    candidates: list[RetrievalCandidateTrace] = Field(default_factory=list)


class ChatResponse(BaseModel):
    session_id: str
    message_id: str
    status: str  # answered | needs_clarification | insufficient_evidence | version_unavailable | conflict | no_access
    response_mode: str  # retrieval_preview | llm_grounded
    llm_verification_status: str  # unverified_no_llm | llm_active | llm_fallback_preview
    answer: str
    apply_date: str | None
    date_source: str
    applicable_versions: list[dict[str, Any]] = Field(default_factory=list)
    unavailable_versions: list[dict[str, Any]] = Field(default_factory=list)
    rule_evaluations: list[RuleEvaluationView] = Field(default_factory=list)
    checklist: list[ChecklistItemView] = Field(default_factory=list)
    citations: list[CitationItem] = Field(default_factory=list)
    clarification_prompt: str | None = None
    missing_topics: list[str] = Field(default_factory=list)
    retrieval_trace: RetrievalTraceView | None = None


class SessionMessageView(BaseModel):
    llm_verification_status: str | None = None
    message_id: str
    role: str
    content: str
    apply_date: str | None = None
    status: str
    response_mode: str
    redacted: bool = False
    redaction_reason: str | None = None
    citations: list[CitationItem] = Field(default_factory=list)
    checklist: list[ChecklistItemView] = Field(default_factory=list)
    rule_evaluations: list[RuleEvaluationView] = Field(default_factory=list)
    applicable_versions: list[dict[str, Any]] = Field(default_factory=list)
    unavailable_versions: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str


class SessionDetailResponse(BaseModel):
    document_ids: list[str] = Field(default_factory=list)
    session_id: str
    title: str
    kb_ids: list[str]
    created_at: str
    updated_at: str
    messages: list[SessionMessageView]
