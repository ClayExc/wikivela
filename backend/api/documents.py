"""文档上传、版本列表、失败重试、规则复核、原文段落直达与支持格式声明路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile

from backend.core.config import SUPPORTED_UPLOAD_FORMATS
from backend.core.deps import AppContainer, get_container, get_current_user
from backend.schemas.document import (
    ChunkDetailResponse,
    DocumentVersionSummary,
    IngestionJobSummary,
    PolicyRuleView,
    RuleConfirmRequest,
    SupportedFormatItem,
)
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1", tags=["documents"])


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
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[DocumentVersionSummary]:
    rows = container.document_service.list_versions(actor=user, kb_id=kb_id)
    return [DocumentVersionSummary(**r) for r in rows]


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
    )
    return DocumentVersionSummary(**created)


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
