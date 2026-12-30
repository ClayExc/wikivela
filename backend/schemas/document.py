"""文档版本、处理任务、结构化规则与原文预览 Schema。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class DocumentVersionSummary(BaseModel):
    version_id: str
    doc_id: str
    kb_id: str
    policy_code: str
    title: str
    category: str
    date_basis: str
    version_label: str
    filename: str
    file_format: str
    file_size: int
    effective_from: str | None
    effective_to: str | None
    index_status: str
    error_message: str | None
    chunk_count: int
    rule_count: int
    attempt_count: int
    created_at: str
    updated_at: str


class IngestionJobSummary(BaseModel):
    job_id: str
    version_id: str
    attempt: int
    stage: str
    status: str
    error_message: str | None
    triggered_by: str
    triggered_by_name: str | None = None
    started_at: str
    finished_at: str | None


class PolicyRuleView(BaseModel):
    rule_id: str
    version_id: str
    chunk_id: str
    rule_type: str
    clause_code: str
    section_path: str
    subject: str
    metric_name: str
    unit: str
    operator: str
    threshold_value: float | None
    true_outcome: str
    false_outcome: str
    checklist_items: list[str]
    source_excerpt: str
    confirmed: bool


class RuleConfirmRequest(BaseModel):
    confirmed: bool


class ChunkDetailResponse(BaseModel):
    chunk_id: str
    version_id: str
    doc_id: str
    kb_id: str
    kb_name: str
    doc_title: str
    policy_code: str
    version_label: str
    effective_from: str | None
    effective_to: str | None
    date_basis: str
    clause_code: str
    section_path: str
    heading: str
    line_start: int
    line_end: int
    content: str
    parent_content: str
    filename: str


class SupportedFormatItem(BaseModel):
    extension: str
    status: str
    label: str
    note: str
