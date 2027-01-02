"""v0.8 FAQ 标准问答库 REST 接口（CRUD、审核、启停、修订历史、CSV/XLSX 导入导出）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.core.deps import AppContainer, get_container, get_current_user
from backend.core.exceptions import ValidationError
from backend.services.faq_service import FaqService
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1", tags=["FAQ 标准问答库"])
User = Annotated[UserRecord, Depends(get_current_user)]
Container = Annotated[AppContainer, Depends(get_container)]


class FaqCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    standard_question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=4000)
    similar_questions: list[str] = Field(default_factory=list, max_length=30)
    negative_examples: list[str] = Field(default_factory=list, max_length=30)
    source_doc_id: str | None = Field(default=None, max_length=64)
    source_note: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=10)
    review_status: str = Field(default="draft")
    enabled: bool = True


class FaqUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int | None = None
    standard_question: str | None = Field(default=None, min_length=1, max_length=300)
    answer: str | None = Field(default=None, min_length=1, max_length=4000)
    similar_questions: list[str] | None = Field(default=None, max_length=30)
    negative_examples: list[str] | None = Field(default=None, max_length=30)
    source_doc_id: str | None = Field(default=None, max_length=64)
    source_note: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = Field(default=None, max_length=10)
    review_status: str | None = None
    enabled: bool | None = None
    change_note: str = Field(default="更新 FAQ", max_length=200)


@router.get("/spaces/{kb_id}/faqs")
def list_space_faqs(
    kb_id: str,
    user: User,
    c: Container,
    q: str = Query(default=""),
    review_status: str = Query(default=""),
    enabled: bool | None = Query(default=None),
):
    return {
        "items": FaqService(c).list_faqs(
            user, kb_id=kb_id, query=q, review_status=review_status, enabled=enabled
        )
    }


@router.post("/spaces/{kb_id}/faqs", status_code=201)
def create_space_faq(kb_id: str, body: FaqCreateBody, user: User, c: Container):
    return FaqService(c).create_faq(actor=user, kb_id=kb_id, **body.model_dump())


@router.get("/faqs/{faq_id}")
def get_faq(faq_id: str, user: User, c: Container):
    return FaqService(c).get_faq(user, faq_id)


@router.patch("/faqs/{faq_id}")
def update_faq(faq_id: str, body: FaqUpdateBody, user: User, c: Container):
    return FaqService(c).update_faq(actor=user, faq_id=faq_id, **body.model_dump())


@router.delete("/faqs/{faq_id}")
def delete_faq(faq_id: str, user: User, c: Container):
    return FaqService(c).delete_faq(user, faq_id)


@router.get("/faqs/{faq_id}/revisions")
def list_faq_revisions(faq_id: str, user: User, c: Container):
    return {"revisions": FaqService(c).list_revisions(user, faq_id)}


@router.post("/spaces/{kb_id}/faqs/import")
async def import_space_faqs(
    kb_id: str,
    user: User,
    c: Container,
    file: UploadFile = File(...),
):
    raw = await file.read()
    if not raw:
        raise ValidationError("上传文件为空")
    if len(raw) > c.settings.max_upload_bytes:
        raise ValidationError("文件体积超出限制")
    return FaqService(c).import_table(
        actor=user,
        kb_id=kb_id,
        filename=file.filename or "faqs.csv",
        raw_bytes=raw,
    )


@router.get("/spaces/{kb_id}/faqs/export")
def export_space_faqs(kb_id: str, user: User, c: Container):
    csv_text = FaqService(c).export_csv(user, kb_id=kb_id)
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="faqs_{kb_id}.csv"'},
    )
