"""显式依赖装配容器与认证提取依赖。

借鉴 WeKnora 的组件分层思路，但在首版采用直接构造注入，不引入动态注册器或全局单例黑箱。
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, Request

from backend.core.config import Settings
from backend.ingestion.embeddings import EmbeddingProvider, build_embedder
from backend.qa.llm_client import OpenAICompatibleLLMClient
from backend.retrieval.hybrid_retriever import HybridRetriever
from backend.services.auth_service import AuthService
from backend.services.document_service import DocumentService
from backend.services.qa_service import QAService
from backend.services.space_service import SpaceService
from backend.services.model_settings import ModelSettingsService
from backend.storage.audit_repo import AuditRepository
from backend.storage.auth_repo import AuthRepository, UserRecord
from backend.storage.db import Database
from backend.storage.document_repo import DocumentRepository
from backend.storage.session_repo import SessionRepository
from backend.storage.space_repo import SpaceRepository


@dataclass
class AppContainer:
    settings: Settings
    db: Database
    auth_repo: AuthRepository
    space_repo: SpaceRepository
    doc_repo: DocumentRepository
    session_repo: SessionRepository
    audit_repo: AuditRepository
    embedder: EmbeddingProvider
    retriever: HybridRetriever
    llm_client: OpenAICompatibleLLMClient
    model_settings: ModelSettingsService
    auth_service: AuthService
    space_service: SpaceService
    document_service: DocumentService
    qa_service: QAService


def build_container(settings: Settings | None = None) -> AppContainer:
    cfg = settings or Settings()
    cfg.ensure_directories()
    db = Database(cfg.db_path)
    db.initialize()

    auth_repo = AuthRepository(db)
    space_repo = SpaceRepository(db)
    doc_repo = DocumentRepository(db)
    session_repo = SessionRepository(db)
    audit_repo = AuditRepository(db)

    embedder = build_embedder(cfg)
    retriever = HybridRetriever(cfg, embedder)
    llm_client = OpenAICompatibleLLMClient(cfg)
    model_settings = ModelSettingsService(cfg, db, llm_client, embedder)

    auth_service = AuthService(
        settings=cfg, auth_repo=auth_repo, audit_repo=audit_repo
    )
    space_service = SpaceService(
        space_repo=space_repo, auth_repo=auth_repo, audit_repo=audit_repo
    )
    document_service = DocumentService(
        settings=cfg,
        doc_repo=doc_repo,
        space_repo=space_repo,
        space_service=space_service,
        session_repo=session_repo,
        audit_repo=audit_repo,
        embedder=embedder,
    )
    qa_service = QAService(
        settings=cfg,
        space_repo=space_repo,
        doc_repo=doc_repo,
        session_repo=session_repo,
        audit_repo=audit_repo,
        retriever=retriever,
        llm_client=llm_client,
    )
    return AppContainer(
        model_settings=model_settings,
        settings=cfg,
        db=db,
        auth_repo=auth_repo,
        space_repo=space_repo,
        doc_repo=doc_repo,
        session_repo=session_repo,
        audit_repo=audit_repo,
        embedder=embedder,
        retriever=retriever,
        llm_client=llm_client,
        auth_service=auth_service,
        space_service=space_service,
        document_service=document_service,
        qa_service=qa_service,
    )


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def extract_bearer_token(
    authorization: str | None = Header(default=None),
) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def get_current_user(
    container: AppContainer = Depends(get_container),
    token: str | None = Depends(extract_bearer_token),
) -> UserRecord:
    return container.auth_service.authenticate(token)
