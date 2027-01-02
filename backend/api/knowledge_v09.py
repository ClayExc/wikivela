"""v0.9 知识组织（文件夹树、分块在线编辑）、自维护 Wiki 差异合并/巡检与轻量知识图谱路由（B1–B3）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.core.deps import AppContainer, get_container, get_current_user
from backend.services.knowledge_graph import KnowledgeGraphService
from backend.services.knowledge_org import KnowledgeOrgService
from backend.services.wiki_patrol import (
    apply_source_update_preserve_manual,
    build_impact_with_diffs,
    patrol_knowledge_base,
    resolve_patrol_issue,
)
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1", tags=["knowledge-v09"])
User = Annotated[UserRecord, Depends(get_current_user)]
Container = Annotated[AppContainer, Depends(get_container)]


class FolderCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    parent_id: str | None = Field(default=None, max_length=64)


class FolderRenameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)


class MoveDocFolderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder_id: str | None = Field(default=None, max_length=64)


class ChunkEditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=12000)
    expected_revision: int | None = Field(default=None, ge=0)
    change_note: str = Field(default="人工微调分块", max_length=200)


class ChunkRollbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_revision: int = Field(default=0, ge=0)
    expected_revision: int | None = Field(default=None, ge=0)


class WikiMergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)


class PatrolResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issue_id: str = Field(min_length=1, max_length=160)
    issue_type: str = Field(min_length=1, max_length=40)
    target_id: str = Field(min_length=1, max_length=120)
    resolution_note: str = Field(default="", max_length=300)


class GraphRelationCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_name: str = Field(min_length=1, max_length=80)
    target_name: str = Field(min_length=1, max_length=80)
    relation_type: str = Field(min_length=1, max_length=40)
    source_chunk_id: str = Field(min_length=1, max_length=64)
    source_type: str = Field(default="concept", max_length=32)
    target_type: str = Field(default="concept", max_length=32)
    source_disambiguator: str = Field(default="", max_length=60)
    target_disambiguator: str = Field(default="", max_length=60)
    source_aliases: list[str] = Field(default_factory=list, max_length=10)
    target_aliases: list[str] = Field(default_factory=list, max_length=10)


# ------------------------------------------------------------------
# B1: 知识库文件夹树与分块在线编辑/比对/回滚
# ------------------------------------------------------------------


@router.get("/spaces/{kb_id}/folders")
def list_folders(kb_id: str, user: User, c: Container):
    return KnowledgeOrgService(c).list_folders(user, kb_id)


@router.post("/spaces/{kb_id}/folders", status_code=201)
def create_folder(kb_id: str, body: FolderCreateBody, user: User, c: Container):
    return KnowledgeOrgService(c).create_folder(
        actor=user, kb_id=kb_id, name=body.name, parent_id=body.parent_id
    )


@router.patch("/folders/{folder_id}")
def rename_folder(folder_id: str, body: FolderRenameBody, user: User, c: Container):
    return KnowledgeOrgService(c).rename_folder(
        actor=user, folder_id=folder_id, name=body.name
    )


@router.delete("/folders/{folder_id}")
def delete_folder(folder_id: str, user: User, c: Container):
    return KnowledgeOrgService(c).delete_folder(actor=user, folder_id=folder_id)


@router.post("/documents/{doc_id}/move-folder")
def move_doc_folder(doc_id: str, body: MoveDocFolderBody, user: User, c: Container):
    return KnowledgeOrgService(c).move_document(
        actor=user, doc_id=doc_id, folder_id=body.folder_id
    )


@router.get("/chunks/{chunk_id}/revisions")
def get_chunk_revisions(chunk_id: str, user: User, c: Container):
    return KnowledgeOrgService(c).list_chunk_revisions(user, chunk_id)


@router.patch("/chunks/{chunk_id}")
def edit_chunk(chunk_id: str, body: ChunkEditBody, user: User, c: Container):
    return KnowledgeOrgService(c).edit_chunk(
        actor=user,
        chunk_id=chunk_id,
        new_content=body.content,
        expected_revision=body.expected_revision,
        change_note=body.change_note,
    )


@router.post("/chunks/{chunk_id}/rollback")
def rollback_chunk(chunk_id: str, body: ChunkRollbackBody, user: User, c: Container):
    return KnowledgeOrgService(c).rollback_chunk(
        actor=user,
        chunk_id=chunk_id,
        target_revision=body.target_revision,
        expected_revision=body.expected_revision,
    )


# ------------------------------------------------------------------
# B2: 自维护 Wiki 差异合并与知识巡检
# ------------------------------------------------------------------


@router.get("/wiki/spaces/{kb_id}/impact-diffs")
def wiki_impact_diffs(kb_id: str, user: User, c: Container):
    with c.db.connect() as conn:
        return build_impact_with_diffs(conn, user, kb_id)


@router.post("/wiki/pages/{page_id}/apply-source-update")
def wiki_apply_source_update(page_id: str, body: WikiMergeBody, user: User, c: Container):
    with c.db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return apply_source_update_preserve_manual(
            conn, user, page_id, body.expected_revision
        )


@router.get("/wiki/spaces/{kb_id}/patrol")
def wiki_patrol(kb_id: str, user: User, c: Container):
    with c.db.connect() as conn:
        return patrol_knowledge_base(conn, user, kb_id)


@router.post("/wiki/spaces/{kb_id}/patrol/resolve")
def wiki_patrol_resolve(kb_id: str, body: PatrolResolveBody, user: User, c: Container):
    with c.db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return resolve_patrol_issue(
            conn,
            user,
            kb_id=kb_id,
            issue_id=body.issue_id,
            issue_type=body.issue_type,
            target_id=body.target_id,
            resolution_note=body.resolution_note,
        )


# ------------------------------------------------------------------
# B3: 轻量实体关系图谱（严格授权可见性）
# ------------------------------------------------------------------


@router.get("/spaces/{kb_id}/graph")
def get_space_graph(
    kb_id: str,
    user: User,
    c: Container,
    doc_id: str | None = Query(default=None),
    q: str = Query(default="", max_length=100),
    relation_type: str = Query(default="", max_length=40),
    limit: int = Query(default=120, ge=1, le=300),
):
    return KnowledgeGraphService(c).query_graph(
        user=user,
        kb_id=kb_id,
        doc_id=doc_id,
        entity_q=q,
        relation_type=relation_type,
        limit=limit,
    )


@router.post("/spaces/{kb_id}/graph/rebuild")
def rebuild_space_graph(kb_id: str, user: User, c: Container):
    return KnowledgeGraphService(c).rebuild_space_graph(user, kb_id)


@router.post("/spaces/{kb_id}/graph/relations", status_code=201)
def create_graph_relation(
    kb_id: str, body: GraphRelationCreateBody, user: User, c: Container
):
    return KnowledgeGraphService(c).add_manual_relation(
        actor=user, kb_id=kb_id, **body.model_dump()
    )


@router.post("/graph/relations/{relation_id}/revoke")
def revoke_graph_relation(relation_id: str, user: User, c: Container):
    return KnowledgeGraphService(c).revoke_relation(
        actor=user, relation_id=relation_id
    )
