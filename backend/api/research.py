"""金融研究助手、研报变更追踪、段落级双索引原子切换与精排恢复探测 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field

from backend.core.deps import AppContainer, get_container, get_current_user
from backend.core.providers import get_model_presets
from backend.research.change_tracker import ResearchChangeService
from backend.research.version_switch import DualIndexVersionService
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1/research", tags=["research"])


class ResearchMetaUpsertRequest(BaseModel):
    doc_type: str = Field(default="research_commentary")
    company: str = Field(..., min_length=1, max_length=80)
    research_team: str = Field(default="", max_length=80)
    reporting_period: str = Field(default="", max_length=40)
    published_at: str = Field(default="", max_length=40)
    correction_status: str = Field(default="normal")
    correction_priority: int = Field(default=0, ge=0, le=100)
    extract_claims: bool = True


class RegisterLineageRequest(BaseModel):
    kb_id: str
    target_type: str
    target_id: str
    target_title: str = ""
    target_section_id: str = ""
    source_doc_id: str
    source_version_id: str = ""
    source_chunk_id: str
    cited_claim_kind: str = "forecast"
    cited_metric: str = ""
    cited_excerpt: str = ""
    is_archived: bool = False


class CompareReportsRequest(BaseModel):
    old_doc_id: str
    new_doc_id: str
    old_version_id: str | None = None
    new_version_id: str | None = None


class ResolveReviewTaskRequest(BaseModel):
    status: str = Field(..., pattern="^(reviewed|updated|dismissed)$")
    resolution_note: str = Field(default="", max_length=500)


class BriefSectionInput(BaseModel):
    heading: str
    body: str
    researcher_notes: str = ""
    source_doc_id: str | None = None
    source_version_id: str | None = None
    source_chunk_id: str | None = None
    cited_claim_kind: str = "forecast"


class CreateBriefRequest(BaseModel):
    kb_id: str
    title: str = Field(..., min_length=1, max_length=200)
    company: str = Field(default="", max_length=80)
    sections: list[BriefSectionInput] = Field(..., min_length=1, max_length=20)


class UpdateSectionNotesRequest(BaseModel):
    researcher_notes: str = Field(default="", max_length=4000)


class ApplyBriefCorrectionRequest(BaseModel):
    source_doc_id: str


class ArchiveClientReplyRequest(BaseModel):
    kb_id: str
    company: str = ""
    title: str = Field(..., min_length=1, max_length=200)
    query_text: str
    answer_text: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    claim_verifications: list[dict[str, Any]] = Field(default_factory=list)
    recipient_user_id: str | None = None
    recipient_scope: str = ""
    cited_claim_kind: str = "forecast"


class RerankerProbeRequest(BaseModel):
    kb_ids: list[str] = Field(default_factory=list)
    queries: list[str] = Field(..., min_length=1, max_length=10)


@router.get("/presets")
def research_model_presets(
    user: UserRecord = Depends(get_current_user),
) -> dict[str, Any]:
    return get_model_presets()


@router.put("/documents/{doc_id}/meta")
def upsert_research_meta(
    doc_id: str,
    payload: ResearchMetaUpsertRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return ResearchChangeService(container).upsert_document_research_meta(
        actor=user,
        doc_id=doc_id,
        doc_type=payload.doc_type,
        company=payload.company,
        research_team=payload.research_team,
        reporting_period=payload.reporting_period,
        published_at=payload.published_at,
        correction_status=payload.correction_status,
        correction_priority=payload.correction_priority,
        extract_claims=payload.extract_claims,
    )


@router.post("/lineage")
def register_lineage(
    payload: RegisterLineageRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return ResearchChangeService(container).register_citation_lineage(
        actor=user,
        kb_id=payload.kb_id,
        target_type=payload.target_type,
        target_id=payload.target_id,
        target_title=payload.target_title,
        target_section_id=payload.target_section_id,
        source_doc_id=payload.source_doc_id,
        source_version_id=payload.source_version_id,
        source_chunk_id=payload.source_chunk_id,
        cited_claim_kind=payload.cited_claim_kind,
        cited_metric=payload.cited_metric,
        cited_excerpt=payload.cited_excerpt,
        is_archived=payload.is_archived,
    )


@router.post("/changes/compare")
def compare_reports(
    payload: CompareReportsRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return ResearchChangeService(container).compare_reports_and_generate_review_queue(
        actor=user,
        old_doc_id=payload.old_doc_id,
        new_doc_id=payload.new_doc_id,
        old_version_id=payload.old_version_id,
        new_version_id=payload.new_version_id,
    )


@router.get("/spaces/{kb_id}/overview")
def space_research_overview(
    kb_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    container.space_service.require_kb_access(user=user, kb_id=kb_id)
    chg = ResearchChangeService(container)
    ver = DualIndexVersionService(container)
    with container.db.connect() as conn:
        docs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT m.*, d.title, d.policy_code
                FROM document_research_meta m
                JOIN documents d ON d.doc_id = m.doc_id
                WHERE m.kb_id = ?
                ORDER BY m.published_at DESC
                """,
                (kb_id,),
            ).fetchall()
        ]
        snaps = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM dual_index_snapshots WHERE kb_id = ? ORDER BY switched_at DESC LIMIT 20",
                (kb_id,),
            ).fetchall()
        ]
    return {
        "kb_id": kb_id,
        "documents": docs,
        "review_tasks": chg.list_review_tasks(user, kb_id),
        "paused_faqs": ver.list_paused_faqs(user, kb_id),
        "briefs": ver.list_roadshow_briefs(user, kb_id),
        "dual_index_snapshots": snaps,
        "presets": get_model_presets(),
    }


@router.get("/spaces/{kb_id}/review-tasks")
def list_review_tasks(
    kb_id: str,
    status: str | None = None,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[dict[str, Any]]:
    return ResearchChangeService(container).list_review_tasks(user, kb_id, status=status)


@router.post("/review-tasks/{task_id}/resolve")
def resolve_review_task(
    task_id: str,
    payload: ResolveReviewTaskRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return ResearchChangeService(container).resolve_review_task(
        actor=user,
        task_id=task_id,
        status=payload.status,
        resolution_note=payload.resolution_note,
    )


@router.post("/documents/{doc_id}/correction-update")
async def correction_update_document(
    doc_id: str,
    file: UploadFile = File(...),
    version_label: str = Form("v2.0"),
    is_correction: bool = Form(True),
    correction_reason: str = Form(""),
    published_at: str | None = Form(None),
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    raw_bytes = await file.read()
    return DualIndexVersionService(container).update_document_atomic_switch(
        actor=user,
        doc_id=doc_id,
        filename=file.filename or "correction.md",
        raw_bytes=raw_bytes,
        version_label=version_label,
        is_correction=is_correction,
        correction_reason=correction_reason,
        published_at=published_at,
    )


@router.post("/faqs/{faq_id}/resume")
def resume_faq(
    faq_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return DualIndexVersionService(container).resume_paused_faq(actor=user, faq_id=faq_id)


@router.post("/briefs")
def create_brief(
    payload: CreateBriefRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return DualIndexVersionService(container).create_roadshow_brief(
        actor=user,
        kb_id=payload.kb_id,
        title=payload.title,
        company=payload.company,
        sections=[s.model_dump() for s in payload.sections],
    )


@router.get("/spaces/{kb_id}/briefs")
def list_briefs(
    kb_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[dict[str, Any]]:
    return DualIndexVersionService(container).list_roadshow_briefs(user, kb_id)


@router.put("/briefs/{brief_id}/sections/{section_id}/notes")
def update_brief_section_notes(
    brief_id: str,
    section_id: str,
    payload: UpdateSectionNotesRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return DualIndexVersionService(container).update_section_researcher_notes(
        actor=user,
        brief_id=brief_id,
        section_id=section_id,
        researcher_notes=payload.researcher_notes,
    )


@router.post("/briefs/{brief_id}/apply-correction")
def apply_correction_to_brief(
    brief_id: str,
    payload: ApplyBriefCorrectionRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return DualIndexVersionService(container).apply_correction_to_brief(
        actor=user, brief_id=brief_id, source_doc_id=payload.source_doc_id
    )


@router.post("/client-replies")
def archive_client_reply(
    payload: ArchiveClientReplyRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return ResearchChangeService(container).archive_client_reply(
        actor=user,
        kb_id=payload.kb_id,
        company=payload.company,
        title=payload.title,
        query_text=payload.query_text,
        answer_text=payload.answer_text,
        citations=payload.citations,
        claim_verifications=payload.claim_verifications,
        recipient_user_id=payload.recipient_user_id,
        recipient_scope=payload.recipient_scope,
        cited_claim_kind=payload.cited_claim_kind,
    )


@router.get("/client-replies/{reply_id}")
def get_archived_client_reply(
    reply_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return ResearchChangeService(container).get_archived_client_reply(
        actor=user, reply_id=reply_id
    )


@router.post("/reranker/probe-recovery")
def probe_reranker_recovery(
    payload: RerankerProbeRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """E5.3 精排恢复后固定查询回放核对：验证实际调用记录与最终排序来源。"""
    results: list[dict[str, Any]] = []
    for q in payload.queries:
        res = container.qa_service.chat(
            user=user,
            query=q,
            kb_ids=payload.kb_ids,
            enable_faq=False,
            enable_rerank=True,
        )
        tr = res.get("retrieval_trace") or {}
        results.append(
            {
                "query": q,
                "status": res["status"],
                "rerank_called": bool(tr.get("rerank_called", False)),
                "rerank_applied": bool(tr.get("rerank_applied", False)),
                "ranking_source": tr.get("ranking_source", "rrf"),
                "rerank_model": tr.get("rerank_model"),
                "fallback_reason": tr.get("rerank_fallback_reason"),
                "recall_top_ids": tr.get("recall_top_ids", [])[:5],
                "rerank_top_ids": tr.get("rerank_top_ids", [])[:5],
            }
        )
    all_recovered = bool(results) and all(
        r["rerank_called"] and r["rerank_applied"] and r["ranking_source"] != "rrf_fallback"
        for r in results
    )
    return {
        "recovered": all_recovered,
        "checked_count": len(results),
        "results": results,
    }
