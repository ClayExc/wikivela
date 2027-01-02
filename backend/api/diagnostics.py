"""模型配置、分块与检索检查。"""
from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.core.deps import AppContainer, get_container, get_current_user
from backend.core.exceptions import ForbiddenError, NotFoundError
from backend.core.providers import Provider
from backend.storage.auth_repo import UserRecord
from backend.storage.document_repo import format_location_label

router = APIRouter(prefix="/api/v1", tags=["模型与检索"])
User = Annotated[UserRecord, Depends(get_current_user)]
Container = Annotated[AppContainer, Depends(get_container)]


def require_admin(user: User):
    if user.system_role != "admin":
        raise ForbiddenError("仅系统管理员可管理模型")
    return user


Admin = Annotated[UserRecord, Depends(require_admin)]


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)


class Draft(Revision):
    provider: Provider
    model: str = Field(min_length=1, max_length=200)

    @field_validator("model")
    @classmethod
    def normalize(cls, name):
        if not name.strip() or not name.isprintable():
            raise ValueError("请输入模型 ID")
        return name.strip()


class Activation(Draft):
    test_id: str = Field(min_length=1, max_length=128)


class Inspection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=2000)
    kb_ids: list[str] = Field(min_length=1, max_length=50)
    document_ids: list[str] | None = Field(default=None, min_length=1, max_length=50)
    apply_date: str | None = None


class RerankConfigBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    enabled: bool = False
    provider: str = Field(default="openai_compatible", max_length=40)
    base_url: str = Field(default="", max_length=300)
    model: str = Field(default="", max_length=120)
    top_n: int = Field(default=12, ge=2, le=30)
    enable_query_rewrite: bool = False


class RerankTestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(min_length=1, max_length=300)
    model: str = Field(min_length=1, max_length=120)


@router.get("/models/providers")
def providers(admin: Admin, c: Container):
    return c.model_settings.providers()


@router.get("/models/settings")
def settings(admin: Admin, c: Container):
    return c.model_settings.settings()


@router.post("/models/test")
def test_model(body: Draft, admin: Admin, c: Container):
    return c.model_settings.probe(admin.user_id, body)


@router.post("/models/activate")
def activate(body: Activation, admin: Admin, c: Container):
    return c.model_settings.publish(admin.user_id, body.revision, body)


@router.post("/models/restore")
def restore(body: Revision, admin: Admin, c: Container):
    return c.model_settings.publish(admin.user_id, body.revision)


@router.get("/models/rerank")
def get_rerank_settings(admin: Admin, c: Container):
    return c.reranker.get_effective_config()


@router.post("/models/rerank/test")
def test_rerank_connection(body: RerankTestBody, admin: Admin, c: Container):
    return c.reranker.test_connection(
        admin=admin, base_url=body.base_url, model=body.model
    )


@router.put("/models/rerank")
def update_rerank_settings(body: RerankConfigBody, admin: Admin, c: Container):
    return c.reranker.update_config(admin=admin, **body.model_dump())


@router.get("/versions/{version_id}/chunks")
def chunks(version_id: str, user: User, c: Container, cursor: int = Query(0, ge=0, le=100000000)):
    version = c.doc_repo.get_version(version_id)
    if not version:
        raise NotFoundError("没有找到可访问的资料")
    c.space_service.require_kb_access(user=user, kb_id=version["kb_id"], require_manager=False)
    size = 20
    items = []
    with c.db.connect() as conn:
        rows = conn.execute("""
            SELECT chunk_id,chunk_index,section_path,clause_code,line_start,line_end,
                   page_number,paragraph_start,paragraph_end,substr(content,1,320) AS excerpt
            FROM chunks WHERE version_id=? AND ?='ready' ORDER BY chunk_index LIMIT ? OFFSET ?
        """, (version_id, version["index_status"], size+1, cursor)).fetchall()
    for row in rows[:size]:
        fields = {key: row[key] for key in ("clause_code", "line_start", "line_end",
                                              "page_number", "paragraph_start", "paragraph_end")}
        items.append(dict(chunk_id=row["chunk_id"], chunk_index=row["chunk_index"],
                          section_path=row["section_path"], excerpt=row["excerpt"],
                          location_label=format_location_label(location_unit=version["location_unit"], **fields)))
    return dict(version_id=version_id, index_status=version["index_status"], total=version["chunk_count"],
                next_cursor=cursor+size if len(rows)>size else None, items=items)


@router.post("/retrieval/inspect")
def inspect(body: Inspection, user: User, c: Container):
    start = perf_counter()
    for kb_id in set(body.kb_ids):
        c.space_service.require_kb_access(user=user, kb_id=kb_id, require_manager=True)
    plan = c.qa_service._prepare_plan(user=user, session_id=None, inspect_only=True, **body.model_dump())
    return dict(status=plan.status, query=body.query, effective_query=plan.features.effective_query,
                retrieval_trace=plan.retrieval_trace, citations=plan.citations,
                faq_match=plan.faq_match,
                missing_topics=plan.missing_topics, elapsed_ms=round((perf_counter()-start)*1000,2))
