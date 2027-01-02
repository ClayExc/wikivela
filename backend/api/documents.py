"""文档上传、批量导入、更新、标签、库内搜索、问答沉淀、原文预览与下载路由。"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response

from backend.core.config import SUPPORTED_UPLOAD_FORMATS
from backend.core.deps import AppContainer, get_container, get_current_user
from backend.schemas.document import (
    BatchUploadResponse,
    ChunkDetailResponse,
    DocumentVersionSummary,
    InSpaceSearchHit,
    IngestionJobSummary,
    PolicyRuleView,
    RuleConfirmRequest,
    SaveAnswerAsDocumentRequest,
    SupportedFormatItem,
    TagCountItem,
    UpdateTagsRequest,
    WorkspaceDocument,
)
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1", tags=["documents"])


@router.get("/workspace/recent", response_model=list[WorkspaceDocument])
def recent_documents(
    limit: int = Query(5, ge=1, le=50),
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
):
    return container.doc_repo.recent_documents(
        user_id=user.user_id, is_admin=user.system_role == "admin", limit=limit
    )


@router.get("/workspace/search", response_model=list[WorkspaceDocument])
def search_documents(
    q: str = Query(..., min_length=1, max_length=200),
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
):
    return container.doc_repo.search_chunks_in_kb(
        query=q, user_id=user.user_id, is_admin=user.system_role == "admin"
    )


def _parse_tags_csv(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.replace("，", ",").split(",") if part.strip()]


@router.get("/formats", response_model=list[SupportedFormatItem])
def list_supported_formats(
    _user: UserRecord = Depends(get_current_user),
) -> list[SupportedFormatItem]:
    return [
        SupportedFormatItem(
            extension=ext,
            status=info["status"],
            label=info["label"],
            note=info["note"],
        )
        for ext, info in SUPPORTED_UPLOAD_FORMATS.items()
    ]


@router.get("/spaces/{kb_id}/documents", response_model=list[DocumentVersionSummary])
def list_documents(
    kb_id: str,
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    folder_id: str | None = Query(default=None),
    sort: str = Query(default="updated_desc"),
    include_superseded: bool = Query(default=False),
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[DocumentVersionSummary]:
    rows = container.document_service.list_versions(
        actor=user,
        kb_id=kb_id,
        q=q,
        status=status,
        tag=tag,
        folder_id=folder_id,
        sort=sort,
        include_superseded=include_superseded,
    )
    return [DocumentVersionSummary(**r) for r in rows]


@router.get("/spaces/{kb_id}/tags", response_model=list[TagCountItem])
def list_space_tags(
    kb_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[TagCountItem]:
    rows = container.document_service.list_tags(actor=user, kb_id=kb_id)
    return [TagCountItem(**r) for r in rows]


@router.get("/spaces/{kb_id}/search", response_model=list[InSpaceSearchHit])
def search_in_space(
    kb_id: str,
    q: str = Query(..., min_length=1, max_length=200),
    tag: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=50),
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[InSpaceSearchHit]:
    hits = container.document_service.search_in_space(
        actor=user, kb_id=kb_id, query=q, tag=tag, limit=limit
    )
    return [InSpaceSearchHit(**h) for h in hits]


@router.post(
    "/spaces/{kb_id}/documents/upload",
    response_model=DocumentVersionSummary,
    status_code=201,
)
async def upload_document(
    kb_id: str,
    file: UploadFile = File(...),
    policy_code: str | None = Form(default=None),
    title: str | None = Form(default=None),
    version_label: str | None = Form(default=None),
    effective_from: str | None = Form(default=None),
    effective_to: str | None = Form(default=None),
    date_basis: str | None = Form(default=None),
    category: str | None = Form(default=None),
    tags: str | None = Form(default=None),
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> DocumentVersionSummary:
    raw_bytes = await file.read()
    overrides = {
        "policy_code": policy_code,
        "title": title,
        "version_label": version_label,
        "effective_from": effective_from,
        "effective_to": effective_to,
        "date_basis": date_basis,
        "category": category,
    }
    created = container.document_service.upload_document(
        actor=user,
        kb_id=kb_id,
        filename=file.filename or "untitled.md",
        raw_bytes=raw_bytes,
        overrides={k: v for k, v in overrides.items() if v is not None},
        tags=_parse_tags_csv(tags),
    )
    return DocumentVersionSummary(**created)


@router.post(
    "/spaces/{kb_id}/documents/batch-upload",
    response_model=BatchUploadResponse,
    status_code=201,
)
async def batch_upload_documents(
    kb_id: str,
    files: list[UploadFile] = File(...),
    tags: str | None = Form(default=None),
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> BatchUploadResponse:
    file_pairs: list[tuple[str, bytes]] = []
    for upload in files:
        file_pairs.append((upload.filename or "untitled", await upload.read()))
    summary = container.document_service.upload_documents_batch(
        actor=user,
        kb_id=kb_id,
        files=file_pairs,
        tags=_parse_tags_csv(tags),
    )
    return BatchUploadResponse(**summary)


@router.post(
    "/documents/from-answer",
    response_model=DocumentVersionSummary,
    status_code=201,
)
def save_answer_as_document(
    payload: SaveAnswerAsDocumentRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> DocumentVersionSummary:
    created = container.document_service.save_answer_as_document(
        actor=user,
        target_kb_id=payload.target_kb_id,
        session_id=payload.session_id,
        message_id=payload.message_id,
        title=payload.title,
        content=payload.content,
        tags=payload.tags,
    )
    return DocumentVersionSummary(**created)


@router.post(
    "/documents/{doc_id}/update",
    response_model=DocumentVersionSummary,
    status_code=201,
)
async def update_document(
    doc_id: str,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    tags: str | None = Form(default=None),
    version_label: str | None = Form(default=None),
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> DocumentVersionSummary:
    raw_bytes = await file.read()
    updated = container.document_service.update_document(
        actor=user,
        doc_id=doc_id,
        filename=file.filename or "updated.md",
        raw_bytes=raw_bytes,
        title=title,
        tags=_parse_tags_csv(tags) if tags is not None else None,
        version_label=version_label,
    )
    return DocumentVersionSummary(**updated)


@router.get(
    "/documents/{doc_id}/versions",
    response_model=list[DocumentVersionSummary],
)
def list_document_versions(
    doc_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[DocumentVersionSummary]:
    rows = container.document_service.list_document_versions(
        actor=user, doc_id=doc_id
    )
    return [DocumentVersionSummary(**r) for r in rows]


@router.patch("/documents/{doc_id}/tags")
def update_document_tags(
    doc_id: str,
    payload: UpdateTagsRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict:
    updated = container.document_service.update_document_tags(
        actor=user, doc_id=doc_id, tags=payload.tags
    )
    return {"doc_id": doc_id, "tags": updated}


@router.delete("/documents/{doc_id}")
def delete_document(
    doc_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict:
    container.document_service.delete_document(actor=user, doc_id=doc_id)
    return {"ok": True}


@router.post(
    "/versions/{version_id}/retry",
    response_model=DocumentVersionSummary,
)
async def retry_version(
    version_id: str,
    file: UploadFile | None = File(default=None),
    effective_from: str | None = Form(default=None),
    effective_to: str | None = Form(default=None),
    version_label: str | None = Form(default=None),
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> DocumentVersionSummary:
    replacement_bytes = await file.read() if file is not None else None
    replacement_name = file.filename if file is not None else None
    overrides = {
        "effective_from": effective_from,
        "effective_to": effective_to,
        "version_label": version_label,
    }
    updated = container.document_service.retry_version(
        actor=user,
        version_id=version_id,
        replacement_filename=replacement_name,
        replacement_bytes=replacement_bytes,
        overrides={k: v for k, v in overrides.items() if v is not None},
    )
    return DocumentVersionSummary(**updated)


@router.get("/versions/{version_id}/jobs", response_model=list[IngestionJobSummary])
def list_version_jobs(
    version_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[IngestionJobSummary]:
    rows = container.document_service.list_jobs(actor=user, version_id=version_id)
    return [IngestionJobSummary(**r) for r in rows]


@router.get("/versions/{version_id}/rules", response_model=list[PolicyRuleView])
def list_version_rules(
    version_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[PolicyRuleView]:
    rows = container.document_service.list_rules(actor=user, version_id=version_id)
    return [PolicyRuleView(**r) for r in rows]


@router.patch("/versions/{version_id}/rules/{rule_id}")
def confirm_version_rule(
    version_id: str,
    rule_id: str,
    payload: RuleConfirmRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict:
    updated = container.document_service.set_rule_confirmed(
        actor=user,
        version_id=version_id,
        rule_id=rule_id,
        confirmed=payload.confirmed,
    )
    return {"rule_id": updated["rule_id"], "confirmed": bool(updated["confirmed"])}


@router.delete("/versions/{version_id}")
def delete_version(
    version_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict:
    container.document_service.delete_version(actor=user, version_id=version_id)
    return {"ok": True}


@router.get("/chunks/{chunk_id}", response_model=ChunkDetailResponse)
def get_chunk_detail(
    chunk_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> ChunkDetailResponse:
    detail = container.document_service.get_chunk_detail(
        actor=user, chunk_id=chunk_id
    )
    return ChunkDetailResponse(**detail)


@router.get("/versions/{version_id}/source")
def get_version_source(
    version_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.document_service.get_version_source(
        actor=user, version_id=version_id
    )


@router.get("/versions/{version_id}/download")
def download_version_file(
    version_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> Response:
    raw_bytes, filename, media_type = container.document_service.get_version_download(
        actor=user, version_id=version_id
    )
    encoded_name = quote(filename)
    return Response(
        content=raw_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"
        },
    )
