"""文档版本、批量导入、标签、库内搜索、问答沉淀与原文预览 Schema。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class WorkspaceDocument(BaseModel):
    kb_id: str
    kb_name: str
    doc_id: str
    version_id: str
    title: str
    updated_at: str
    chunk_id: str | None = None
    excerpt: str | None = None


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
    is_active: bool = True
    location_unit: str = "line"
    source_origin: str = "upload"
    source_meta: dict[str, Any] = Field(default_factory=dict)
    superseded_by: str | None = None
    tags: list[str] = Field(default_factory=list)
    has_explicit_policy_code: bool = False
    summary: str = ""
    revision_count: int | None = None
    active_ready_version_id: str | None = None
    active_ready_version_label: str | None = None
    created_at: str
    updated_at: str


class BatchUploadItemResult(BaseModel):
    filename: str
    outcome: str  # ready | failed | duplicate | rejected
    version_id: str | None = None
    doc_id: str | None = None
    chunk_count: int = 0
    error_message: str | None = None
    existing_version_id: str | None = None
    version: DocumentVersionSummary | None = None


class BatchUploadResponse(BaseModel):
    total: int
    ready_count: int
    failed_count: int
    duplicate_count: int
    rejected_count: int
    items: list[BatchUploadItemResult]


class UpdateTagsRequest(BaseModel):
    tags: list[str] = Field(default_factory=list)


class TagCountItem(BaseModel):
    tag: str
    count: int


class InSpaceSearchHit(BaseModel):
    chunk_id: str
    version_id: str
    doc_id: str
    kb_id: str
    doc_title: str
    filename: str
    file_format: str
    version_label: str
    tags: list[str] = Field(default_factory=list)
    section_path: str
    clause_code: str
    location_unit: str
    location_label: str
    line_start: int
    line_end: int
    page_number: int | None = None
    snippet: str
    score: float


class SaveAnswerAsDocumentRequest(BaseModel):
    target_kb_id: str = Field(..., min_length=1)
    session_id: str = Field(..., min_length=1)
    message_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1, max_length=120)
    content: str = Field(..., min_length=1, max_length=30000)
    tags: list[str] = Field(default_factory=list)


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
    page_number: int | None = None
    paragraph_start: int | None = None
    paragraph_end: int | None = None
    location_unit: str = "line"
    location_label: str = ""
    file_format: str = "md"
    is_active: bool = True
    content: str
    parent_content: str
    filename: str


class SupportedFormatItem(BaseModel):
    extension: str
    status: str
    label: str
    note: str
