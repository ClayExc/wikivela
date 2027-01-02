"""文档版本生命周期服务（v0.2 通用知识库版）。

核心职责：
- 支持 MD / UTF-8 TXT / 可提取文字 PDF / DOCX 多格式单文件与批量导入；
- 稳定文档身份：普通文档不以文件名或标题作唯一标识，支持同名不同内容、重复拦截、原地更新与删除；
- 原子切换与防迟到任务覆盖：原地更新失败时保留先前就绪版本可查，成功时经 attempt_token 校验原子切换；
- 无需模型的库内内容查找、原文预览/原文件下载，统一遵守实时服务端 RBAC；
- 问答沉淀：用户编辑并确认后将同库已核验回答带出处保存为普通可搜索文档。
"""

from __future__ import annotations

import hashlib
import mimetypes
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Sequence

import yaml

from backend.core.config import SUPPORTED_UPLOAD_FORMATS, Settings
from backend.services.wiki_organizer import after_document
from backend.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from backend.ingestion.document_parser import parse_document_by_format
from backend.ingestion.embeddings import EmbeddingProvider, encoder_id
from backend.ingestion.markdown_parser import (
    MarkdownParseError,
    parse_iso_date,
    parse_markdown_document,
)
from backend.ingestion.rule_extractor import extract_rules_from_document
from backend.services.space_service import SpaceService
from backend.storage.audit_repo import AuditRepository
from backend.storage.auth_repo import UserRecord
from backend.storage.blob_store import BlobStorage, LocalBlobStorage
from backend.storage.document_repo import (
    DocumentRepository,
    StaleTaskError,
    format_location_label,
    normalize_tags,
)
from backend.storage.session_repo import SessionRepository
from backend.storage.space_repo import SpaceRepository


class DocumentService:
    def __init__(
        self,
        *,
        settings: Settings,
        doc_repo: DocumentRepository,
        space_repo: SpaceRepository,
        space_service: SpaceService,
        audit_repo: AuditRepository,
        embedder: EmbeddingProvider,
        session_repo: SessionRepository | None = None,
        blob_store: BlobStorage | None = None,
    ):
        self.settings = settings
        self.doc_repo = doc_repo
        self.space_repo = space_repo
        self.space_service = space_service
        self.session_repo = session_repo
        self.audit_repo = audit_repo
        self.embedder = embedder
        self.blob_store: BlobStorage = blob_store or LocalBlobStorage(
            settings.upload_path
        )
        self._container: Any | None = None

    def bind_container(self, container: Any) -> None:
        self._container = container

    def _safe_delete_blob_if_unreferenced(self, save_path: str) -> None:
        """仅当数据库中无其他文档版本引用同一 save_path 时才删除底层对象（保护共享文件引用）。"""
        if not save_path:
            return
        try:
            with self.doc_repo.db.connect() as conn:
                cnt = conn.execute(
                    "SELECT COUNT(*) AS c FROM document_versions WHERE save_path = ?",
                    (save_path,),
                ).fetchone()["c"]
            if int(cnt) == 0:
                self.blob_store.delete_ref(save_path)
        except Exception:
            pass

    @staticmethod
    def _sanitize_filename(filename: str) -> str:
        if not filename:
            raise ValidationError("文件名不能为空")
        normalized = (
            filename.replace("\\", "/")
            .rsplit("/", 1)[-1]
            .replace("\x00", "")
            .strip()
        )
        if normalized in {"", ".", ".."}:
            raise ValidationError("文件名不合法")
        if len(normalized) > 160:
            p = Path(normalized)
            normalized = f"{p.stem[:135]}{p.suffix[:20]}"
        return normalized

    @staticmethod
    def _peek_loose_frontmatter(raw_bytes: bytes) -> dict[str, Any]:
        """仅对 Markdown 温和预读 Frontmatter，便于失败版本也归属正确制度文号。"""

        try:
            text = raw_bytes.decode("utf-8", errors="ignore").replace("\r\n", "\n")
            lines = text.split("\n")
            if not lines or lines[0].strip() != "---":
                return {}
            for idx in range(1, len(lines)):
                if lines[idx].strip() == "---":
                    loaded = yaml.load(
                        "\n".join(lines[1:idx]), Loader=yaml.BaseLoader
                    )
                    return loaded if isinstance(loaded, dict) else {}
        except Exception:
            return {}
        return {}

    def _validate_upload_file(
        self, filename: str, raw_bytes: bytes, *, source_origin: str = "upload"
    ) -> tuple[str, str]:
        safe_name = self._sanitize_filename(filename)
        ext = Path(safe_name).suffix.lower().lstrip(".")
        allowed = set(self.settings.allowed_extensions)
        if source_origin == "web_import":
            allowed |= {"html", "htm"}
        if ext not in allowed:
            fmt_info = SUPPORTED_UPLOAD_FORMATS.get(ext)
            hint = (
                fmt_info["note"]
                if fmt_info
                else f"当前仅支持 {', '.join('.' + e for e in self.settings.allowed_extensions)} 格式"
            )
            raise ValidationError(
                f"暂不支持 .{ext or '未知'} 格式：{hint}",
                code="UNSUPPORTED_FORMAT",
                details={"supported_formats": list(self.settings.allowed_extensions)},
            )
        if len(raw_bytes) > self.settings.max_upload_bytes:
            raise ValidationError(
                f"文件体积超过上限（{self.settings.max_upload_bytes // (1024 * 1024)} MB）"
            )
        return safe_name, ext

    def _parse_file(
        self,
        *,
        raw_bytes: bytes,
        filename: str,
        file_format: str,
        overrides: dict[str, Any],
        fallback_policy_code: str,
    ):
        # 保留 parse_markdown_document 直接调用路径，确保既有单测 monkeypatch 兼容
        if file_format == "md":
            return parse_markdown_document(
                raw_bytes,
                filename=filename,
                overrides=overrides,
                fallback_policy_code=fallback_policy_code,
            )
        return parse_document_by_format(
            raw_bytes,
            filename=filename,
            file_format=file_format,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )

    def _execute_ingestion(
        self,
        *,
        actor: UserRecord,
        version_id: str,
        doc_id: str,
        kb_id: str,
        job_id: str,
        attempt_token: str,
        filename: str,
        file_format: str,
        raw_bytes: bytes,
        fallback_policy_code: str,
        overrides: dict[str, Any] | None = None,
        supersede_previous: bool = False,
        keep_inactive_on_fail: bool = False,
    ) -> dict:
        """执行解析 -> 规则提取 -> 向量编码 -> 令牌校验原子切换为 ready。"""

        overrides = overrides or {}
        try:
            self.doc_repo.update_job_stage(
                job_id=job_id,
                version_id=version_id,
                stage="parsing",
                index_status="parsing",
                attempt_token=attempt_token,
            )
            parsed = self._parse_file(
                raw_bytes=raw_bytes,
                filename=filename,
                file_format=file_format,
                overrides=overrides,
                fallback_policy_code=fallback_policy_code,
            )

            self.doc_repo.update_job_stage(
                job_id=job_id,
                version_id=version_id,
                stage="extracting_rules",
                index_status="parsing",
                attempt_token=attempt_token,
            )
            rules = extract_rules_from_document(parsed)

            self.doc_repo.update_job_stage(
                job_id=job_id,
                version_id=version_id,
                stage="indexing",
                index_status="indexing",
                attempt_token=attempt_token,
            )
            chunk_texts = [
                f"{parsed.metadata.policy_code} {parsed.metadata.title} "
                f"{c.section_path} {c.clause_code}\n{c.content}"
                for c in parsed.chunks
            ]
            vectors = self.embedder.embed_texts(chunk_texts)

            chunk_payloads = [
                {
                    "chunk_id": chunk.chunk_id,
                    "chunk_index": chunk.chunk_index,
                    "clause_code": chunk.clause_code,
                    "section_path": chunk.section_path,
                    "heading": chunk.heading,
                    "content": chunk.content,
                    "parent_content": chunk.parent_content,
                    "line_start": chunk.line_start,
                    "line_end": chunk.line_end,
                    "page_number": chunk.page_number,
                    "paragraph_start": chunk.paragraph_start,
                    "paragraph_end": chunk.paragraph_end,
                    "vector": vec,
                    "embedding_backend": encoder_id(self.embedder),
                }
                for chunk, vec in zip(parsed.chunks, vectors, strict=True)
            ]
            rule_payloads = [
                {
                    "rule_id": r.rule_id,
                    "chunk_id": r.chunk_id,
                    "rule_type": r.rule_type,
                    "clause_code": r.clause_code,
                    "section_path": r.section_path,
                    "subject": r.subject,
                    "metric_name": r.metric_name,
                    "unit": r.unit,
                    "operator": r.operator,
                    "threshold_value": r.threshold_value,
                    "true_outcome": r.true_outcome,
                    "false_outcome": r.false_outcome,
                    "checklist_items": r.checklist_items,
                    "topic_keywords": r.topic_keywords,
                    "source_excerpt": r.source_excerpt,
                    "confirmed": r.confirmed,
                }
                for r in rules
            ]

            self.doc_repo.complete_version_atomic(
                version_id=version_id,
                doc_id=doc_id,
                kb_id=kb_id,
                job_id=job_id,
                policy_code=parsed.metadata.policy_code,
                title=parsed.metadata.title,
                category=parsed.metadata.category,
                date_basis=parsed.metadata.date_basis,
                version_label=parsed.metadata.version_label,
                effective_from=parsed.metadata.effective_from,
                effective_to=parsed.metadata.effective_to,
                chunks=chunk_payloads,
                rules=rule_payloads,
                attempt_token=attempt_token,
                location_unit=parsed.metadata.location_unit,
                summary=parsed.metadata.summary,
                has_explicit_policy_code=parsed.metadata.has_explicit_policy_code,
                supersede_previous=supersede_previous,
            )
        except StaleTaskError:
            # 已被新任务取代：静默放弃旧任务写入，返回当前最新记录
            stored = self.doc_repo.get_version(version_id)
            assert stored is not None
            return stored
        except sqlite3.IntegrityError as exc:
            self.doc_repo.fail_version(
                version_id=version_id,
                job_id=job_id,
                error_message="同知识库内已存在相同内容的活跃就绪版本，已中止重复生效",
                attempt_token=attempt_token,
                keep_inactive=keep_inactive_on_fail,
            )
            raise ConflictError(
                "当前知识库已存在相同内容的就绪版本，已阻止重复导入以保持唯一有效索引",
                code="DUPLICATE_DOCUMENT",
            ) from exc
        except (MarkdownParseError, Exception) as exc:
            safe_eff_from: str | None = None
            safe_eff_to: str | None = None
            try:
                if overrides.get("effective_from"):
                    safe_eff_from = parse_iso_date(
                        overrides.get("effective_from"),
                        field_name="effective_from",
                    )
                if overrides.get("effective_to"):
                    safe_eff_to = parse_iso_date(
                        overrides.get("effective_to"),
                        field_name="effective_to",
                    )
            except MarkdownParseError:
                pass
            self.doc_repo.fail_version(
                version_id=version_id,
                job_id=job_id,
                error_message=str(exc),
                effective_from=safe_eff_from,
                effective_to=safe_eff_to,
                attempt_token=attempt_token,
                keep_inactive=keep_inactive_on_fail,
            )

        stored = self.doc_repo.get_version(version_id)
        assert stored is not None
        if stored["index_status"] == "ready":
            after_document(self.doc_repo.db, actor, kb_id, stored["doc_id"])
            if self._container is not None:
                try:
                    from backend.services.knowledge_graph import KnowledgeGraphService

                    KnowledgeGraphService(self._container).extract_for_version(version_id)
                except Exception:
                    pass
        doc = self.doc_repo.get_document(stored["doc_id"])
        if doc and doc.get("active_ready_version"):
            stored["active_ready_version_id"] = doc["active_ready_version"][
                "version_id"
            ]
            stored["active_ready_version_label"] = doc["active_ready_version"][
                "version_label"
            ]
        return stored

    def upload_document(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        filename: str,
        raw_bytes: bytes,
        overrides: dict[str, Any] | None = None,
        tags: Sequence[str] | None = None,
        source_origin: str = "upload",
        source_meta: dict[str, Any] | None = None,
    ) -> dict:
        self.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        safe_name, ext = self._validate_upload_file(
            filename, raw_bytes, source_origin=source_origin
        )
        overrides = overrides or {}
        content_sha = hashlib.sha256(raw_bytes).hexdigest()

        # 仅在目标知识库的活跃就绪版本内查重：同库阻止重复，跨空间互不探测
        duplicate = self.doc_repo.find_ready_version_by_sha(
            kb_id=kb_id, content_sha256=content_sha
        )
        if duplicate is not None:
            self.audit_repo.record(
                actor_user_id=actor.user_id,
                action="document.upload_duplicate",
                resource_type="document_version",
                resource_id=duplicate["version_id"],
                kb_id=kb_id,
                outcome="rejected",
                detail={"policy_code": duplicate["policy_code"]},
            )
            raise ConflictError(
                f"当前知识库已存在相同内容的就绪版本（{duplicate['title']} {duplicate['version_label']}），"
                "已阻止重复导入以保持唯一有效索引",
                code="DUPLICATE_DOCUMENT",
                details={"existing_version_id": duplicate["version_id"]},
            )

        self.settings.ensure_directories()
        version_id = f"ver_{uuid.uuid4().hex[:12]}"
        blob_ref = self.blob_store.put_bytes(f"{kb_id}/{version_id}_{safe_name}", raw_bytes)

        peeked = self._peek_loose_frontmatter(raw_bytes) if ext == "md" else {}
        stem = Path(safe_name).stem

        # 核心改造：仅在显式提供 policy_code（Frontmatter 或表单）时按制度文号归组；
        # 普通资料分配唯一稳定标识 DOC-XXXXXXXX，绝不用文件名或标题做跨文件唯一键！
        explicit_code = str(
            overrides.get("policy_code") or peeked.get("policy_code") or ""
        ).strip()
        has_explicit_code = bool(explicit_code)
        policy_code = explicit_code or f"DOC-{uuid.uuid4().hex[:8].upper()}"

        title = str(overrides.get("title") or peeked.get("title") or stem).strip()
        version_label = str(
            overrides.get("version_label") or peeked.get("version_label") or "v1.0"
        ).strip()
        category = str(
            overrides.get("category") or peeked.get("category") or "通用资料"
        ).strip()
        date_basis = str(
            overrides.get("date_basis") or peeked.get("date_basis") or "申请日"
        ).strip()

        initial_eff_from: str | None = None
        initial_eff_to: str | None = None
        try:
            initial_eff_from = parse_iso_date(
                overrides.get("effective_from") or peeked.get("effective_from"),
                field_name="effective_from",
            )
        except MarkdownParseError:
            initial_eff_from = None
        try:
            initial_eff_to = parse_iso_date(
                overrides.get("effective_to") or peeked.get("effective_to"),
                field_name="effective_to",
            )
        except MarkdownParseError:
            initial_eff_to = None

        try:
            doc_id = self.doc_repo.upsert_document(
                kb_id=kb_id,
                policy_code=policy_code,
                title=title,
                category=category,
                date_basis=date_basis,
                tags=tags,
                has_explicit_policy_code=has_explicit_code,
            )
            default_loc_unit = (
                "page" if ext == "pdf" else ("paragraph" if ext in {"txt", "docx"} else "line")
            )
            job_id, attempt_token = self.doc_repo.create_version_and_job(
                version_id=version_id,
                doc_id=doc_id,
                kb_id=kb_id,
                version_label=version_label,
                filename=safe_name,
                file_format=ext,
                file_size=len(raw_bytes),
                content_sha256=content_sha,
                save_path=blob_ref,
                effective_from=initial_eff_from,
                effective_to=initial_eff_to,
                uploaded_by=actor.user_id,
                is_active=True,
                location_unit=default_loc_unit,
                source_origin=source_origin,
                source_meta=source_meta,
            )
        except Exception:
            self._safe_delete_blob_if_unreferenced(blob_ref)
            raise

        result = self._execute_ingestion(
            actor=actor,
            version_id=version_id,
            doc_id=doc_id,
            kb_id=kb_id,
            job_id=job_id,
            attempt_token=attempt_token,
            filename=safe_name,
            file_format=ext,
            raw_bytes=raw_bytes,
            fallback_policy_code=policy_code,
            overrides=overrides,
            supersede_previous=False,
            keep_inactive_on_fail=False,
        )
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="document.upload",
            resource_type="document_version",
            resource_id=version_id,
            kb_id=kb_id,
            outcome=result["index_status"],
            detail={
                "doc_id": doc_id,
                "file_format": ext,
                "source_origin": source_origin,
                "chunk_count": result["chunk_count"],
            },
        )
        return result

    def upload_documents_batch(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        files: Sequence[tuple[str, bytes]],
        tags: Sequence[str] | None = None,
    ) -> dict:
        """多文件批量导入：逐文件隔离，单项失败/重复/格式不支持绝不阻断其余文件入库。"""

        self.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        if not files:
            raise ValidationError("请至少选择一个文件上传")

        items: list[dict] = []
        ready_count = 0
        failed_count = 0
        duplicate_count = 0
        rejected_count = 0

        for fname, raw_bytes in files:
            try:
                ver = self.upload_document(
                    actor=actor,
                    kb_id=kb_id,
                    filename=fname,
                    raw_bytes=raw_bytes,
                    tags=tags,
                )
                if ver["index_status"] == "ready":
                    ready_count += 1
                    items.append(
                        {
                            "filename": fname,
                            "outcome": "ready",
                            "version_id": ver["version_id"],
                            "doc_id": ver["doc_id"],
                            "chunk_count": ver["chunk_count"],
                            "error_message": None,
                            "existing_version_id": None,
                            "version": ver,
                        }
                    )
                else:
                    failed_count += 1
                    items.append(
                        {
                            "filename": fname,
                            "outcome": "failed",
                            "version_id": ver["version_id"],
                            "doc_id": ver["doc_id"],
                            "chunk_count": 0,
                            "error_message": ver.get("error_message"),
                            "existing_version_id": None,
                            "version": ver,
                        }
                    )
            except ConflictError as exc:
                duplicate_count += 1
                items.append(
                    {
                        "filename": fname,
                        "outcome": "duplicate",
                        "version_id": None,
                        "doc_id": None,
                        "chunk_count": 0,
                        "error_message": exc.message,
                        "existing_version_id": exc.details.get("existing_version_id"),
                        "version": None,
                    }
                )
            except AppError as exc:
                rejected_count += 1
                items.append(
                    {
                        "filename": fname,
                        "outcome": "rejected",
                        "version_id": None,
                        "doc_id": None,
                        "chunk_count": 0,
                        "error_message": exc.message,
                        "existing_version_id": None,
                        "version": None,
                    }
                )

        return {
            "total": len(files),
            "ready_count": ready_count,
            "failed_count": failed_count,
            "duplicate_count": duplicate_count,
            "rejected_count": rejected_count,
            "items": items,
        }

    def update_document(
        self,
        *,
        actor: UserRecord,
        doc_id: str,
        filename: str,
        raw_bytes: bytes,
        title: str | None = None,
        tags: Sequence[str] | None = None,
        version_label: str | None = None,
        source_origin: str = "upload",
        source_meta: dict[str, Any] | None = None,
    ) -> dict:
        """按稳定 doc_id 更新已有资料：新版本成功才原子切换，失败时旧就绪版本仍可查。"""

        doc = self.doc_repo.get_document(doc_id)
        if doc is None:
            raise NotFoundError(f"资料不存在: {doc_id}")
        kb_id = doc["kb_id"]
        self.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        safe_name, ext = self._validate_upload_file(
            filename, raw_bytes, source_origin=source_origin
        )
        content_sha = hashlib.sha256(raw_bytes).hexdigest()

        # 检查是否与本库其他资料内容重复，或与本文档当前活跃版本字节完全一致
        dup_other = self.doc_repo.find_ready_version_by_sha(
            kb_id=kb_id, content_sha256=content_sha, exclude_doc_id=doc_id
        )
        if dup_other is not None:
            raise ConflictError(
                f"更新内容与本库另一份资料（{dup_other['title']}）完全重复",
                code="DUPLICATE_DOCUMENT",
                details={"existing_version_id": dup_other["version_id"]},
            )
        dup_same = self.doc_repo.find_ready_version_by_sha(
            kb_id=kb_id, content_sha256=content_sha
        )
        if dup_same is not None and dup_same["doc_id"] == doc_id:
            raise ConflictError(
                "上传的文件内容与当前生效版本完全一致，无需重复更新",
                code="NO_CONTENT_CHANGE",
                details={"existing_version_id": dup_same["version_id"]},
            )

        if tags is not None:
            self.doc_repo.update_document_tags(doc_id=doc_id, tags=tags)

        self.settings.ensure_directories()
        version_id = f"ver_{uuid.uuid4().hex[:12]}"
        blob_ref = self.blob_store.put_bytes(f"{kb_id}/{version_id}_{safe_name}", raw_bytes)

        next_label = (version_label or "").strip() or self.doc_repo.next_revision_label(
            doc_id
        )
        has_active_prior = doc.get("active_ready_version") is not None
        default_loc_unit = (
            "page" if ext == "pdf" else ("paragraph" if ext in {"txt", "docx"} else "line")
        )

        # 原地更新：初始 is_active=False，成功才原子切 active 并替代旧版；失败保持旧版可查
        try:
            job_id, attempt_token = self.doc_repo.create_version_and_job(
                version_id=version_id,
                doc_id=doc_id,
                kb_id=kb_id,
                version_label=next_label,
                filename=safe_name,
                file_format=ext,
                file_size=len(raw_bytes),
                content_sha256=content_sha,
                save_path=blob_ref,
                effective_from=None,
                effective_to=None,
                uploaded_by=actor.user_id,
                is_active=not has_active_prior,
                location_unit=default_loc_unit,
                source_origin=source_origin,
                source_meta=source_meta,
            )
        except Exception:
            self._safe_delete_blob_if_unreferenced(blob_ref)
            raise
        overrides: dict[str, Any] = {
            "version_label": next_label,
            "title": (title or doc["title"]).strip(),
        }
        if doc["has_explicit_policy_code"]:
            overrides["policy_code"] = doc["policy_code"]

        result = self._execute_ingestion(
            actor=actor,
            version_id=version_id,
            doc_id=doc_id,
            kb_id=kb_id,
            job_id=job_id,
            attempt_token=attempt_token,
            filename=safe_name,
            file_format=ext,
            raw_bytes=raw_bytes,
            fallback_policy_code=doc["policy_code"],
            overrides=overrides,
            supersede_previous=True,
            keep_inactive_on_fail=has_active_prior,
        )
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="document.update",
            resource_type="document",
            resource_id=doc_id,
            kb_id=kb_id,
            outcome=result["index_status"],
            detail={
                "new_version_id": version_id,
                "version_label": next_label,
                "active_ready_version_id": result.get("active_ready_version_id"),
            },
        )
        return result

    def retry_version(
        self,
        *,
        actor: UserRecord,
        version_id: str,
        replacement_filename: str | None = None,
        replacement_bytes: bytes | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> dict:
        existing = self.doc_repo.get_version(version_id)
        if existing is None:
            raise NotFoundError(f"文档版本不存在: {version_id}")
        kb_id = existing["kb_id"]
        self.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        overrides = overrides or {}

        filename = existing["filename"]
        file_format = existing["file_format"]
        existing_ref = existing["save_path"]
        new_save_path: str | None = None
        new_sha: str | None = None
        new_size: int | None = None
        new_filename: str | None = None
        new_file_format: str | None = None

        if replacement_bytes is not None:
            safe_name, ext = self._validate_upload_file(
                replacement_filename or filename,
                replacement_bytes,
                source_origin=existing.get("source_origin") or "upload",
            )
            content_sha = hashlib.sha256(replacement_bytes).hexdigest()
            duplicate = self.doc_repo.find_ready_version_by_sha(
                kb_id=kb_id, content_sha256=content_sha
            )
            if duplicate and duplicate["version_id"] != version_id:
                raise ConflictError(
                    f"替换内容与本库已就绪版本（{duplicate['title']} {duplicate['version_label']}）重复",
                    code="DUPLICATE_DOCUMENT",
                    details={"existing_version_id": duplicate["version_id"]},
                )
            self.settings.ensure_directories()
            target_ref = self.blob_store.put_bytes(
                f"{kb_id}/{version_id}_{safe_name}", replacement_bytes
            )
            raw_bytes = replacement_bytes
            filename = safe_name
            file_format = ext
            new_save_path = target_ref
            new_sha = content_sha
            new_size = len(replacement_bytes)
            new_filename = safe_name
            new_file_format = ext
        else:
            if not self.blob_store.exists_ref(existing_ref):
                raise ValidationError("原始归档文件缺失，请重新上传替换文件后再试")
            raw_bytes = self.blob_store.read_ref(existing_ref)
            duplicate = self.doc_repo.find_ready_version_by_sha(
                kb_id=kb_id, content_sha256=existing["content_sha256"]
            )
            if duplicate and duplicate["version_id"] != version_id:
                raise ConflictError(
                    f"当前知识库已存在相同内容的就绪版本（{duplicate['title']} {duplicate['version_label']}）",
                    code="DUPLICATE_DOCUMENT",
                    details={"existing_version_id": duplicate["version_id"]},
                )

        doc = self.doc_repo.get_document(existing["doc_id"])
        has_other_active_ready = bool(
            doc
            and doc.get("active_ready_version")
            and doc["active_ready_version"]["version_id"] != version_id
        )
        # 仅当该失败版本属于普通资料的原地更新重试时，成功后替代先前活跃版本
        should_supersede = (
            has_other_active_ready and not existing.get("has_explicit_policy_code")
        )

        job_id, attempt, attempt_token = self.doc_repo.start_retry_job(
            version_id=version_id,
            kb_id=kb_id,
            triggered_by=actor.user_id,
            new_save_path=new_save_path,
            new_sha256=new_sha,
            new_file_size=new_size,
            new_filename=new_filename,
            new_file_format=new_file_format,
            effective_from=overrides.get("effective_from"),
            effective_to=overrides.get("effective_to"),
            version_label=overrides.get("version_label"),
        )
        result = self._execute_ingestion(
            actor=actor,
            version_id=version_id,
            doc_id=existing["doc_id"],
            kb_id=kb_id,
            job_id=job_id,
            attempt_token=attempt_token,
            filename=filename,
            file_format=file_format,
            raw_bytes=raw_bytes,
            fallback_policy_code=existing["policy_code"],
            overrides=overrides,
            supersede_previous=should_supersede,
            keep_inactive_on_fail=should_supersede,
        )
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="document.retry",
            resource_type="document_version",
            resource_id=version_id,
            kb_id=kb_id,
            outcome=result["index_status"],
            detail={"attempt": attempt, "chunk_count": result["chunk_count"]},
        )
        return result

    def save_answer_as_document(
        self,
        *,
        actor: UserRecord,
        target_kb_id: str,
        session_id: str,
        message_id: str,
        title: str,
        content: str,
        tags: Sequence[str] | None = None,
    ) -> dict:
        """将有价值的问答编辑后带出处沉淀为同库普通 Markdown 文档。

        安全边界：
        1. 目标库必须具备写入（manager/admin）权限；
        2. 必须校验源消息归属当前用户、未失权且具备可确认的引用来源；
        3. 严禁跨库沉淀（来源引用必须全部属于 target_kb_id），杜绝受限库内容外泄到全员库。
        """

        self.space_service.require_kb_access(
            user=actor, kb_id=target_kb_id, require_manager=True
        )
        if self.session_repo is None:
            raise RuntimeError("SessionRepository 未装配")

        session = self.session_repo.get_session(session_id)
        if session is None:
            raise NotFoundError("源对话会话不存在")
        if session["user_id"] != actor.user_id:
            raise ForbiddenError("无权将他人的对话回答沉淀入库")

        messages = self.session_repo.get_messages_with_citations(session_id)
        target_msg = next(
            (
                m
                for m in messages
                if m["message_id"] == message_id and m["role"] == "assistant"
            ),
            None,
        )
        if target_msg is None:
            raise NotFoundError("源回答消息不存在")

        authorized_kbs = self.space_repo.get_authorized_kb_ids(
            user_id=actor.user_id, is_admin=(actor.system_role == "admin")
        )
        citations = target_msg.get("citations") or []
        if not citations:
            raise ValidationError(
                "该回答缺少可核验的引用来源，无法确认知识边界，暂不允许保存为知识库文档",
                code="CANNOT_VERIFY_SOURCE_SCOPE",
            )

        # 实时复核所有来源引用是否仍有效且有权限
        for cit in citations:
            if (
                cit["kb_id"] not in authorized_kbs
                or cit.get("current_version_status") != "ready"
            ):
                raise ForbiddenError("该回答引用的部分来源已失权或失效，禁止沉淀入库")

        source_kb_ids = {cit["kb_id"] for cit in citations}
        if source_kb_ids != {target_kb_id}:
            raise ForbiddenError(
                "为防止跨空间资料外泄，首版仅支持将回答保存回原引用所属的同一有写入权知识库"
            )

        clean_title = title.strip()
        clean_body = content.strip()
        if not clean_title or not clean_body:
            raise ValidationError("标题与正文内容均不能为空")

        # 若编辑正文中尚未包含参考来源小节，自动附加可追溯出处清单
        if "## 参考来源" not in clean_body:
            ref_lines = ["", "## 参考来源", ""]
            for cit in citations:
                ref_lines.append(
                    f"- [{cit['citation_index']}] 《{cit['doc_title']}》"
                    f"（{cit['version_label']} · {cit['section_path']}）"
                )
            final_md = f"# {clean_title}\n\n{clean_body}\n" + "\n".join(ref_lines) + "\n"
        else:
            final_md = (
                clean_body
                if clean_body.lstrip().startswith("# ")
                else f"# {clean_title}\n\n{clean_body}\n"
            )

        safe_slug = re.sub(r'[\\/:*?"<>|\s]+', "_", clean_title)[:60].strip("_") or "saved_note"
        filename = f"{safe_slug}.md"
        merged_tags = normalize_tags([*(tags or []), "问答沉淀"])

        created = self.upload_document(
            actor=actor,
            kb_id=target_kb_id,
            filename=filename,
            raw_bytes=final_md.encode("utf-8"),
            overrides={"title": clean_title, "category": "问答沉淀"},
            tags=merged_tags,
            source_origin="saved_answer",
            source_meta={
                "session_id": session_id,
                "message_id": message_id,
                "source_kb_id": target_kb_id,
                "source_citations": [
                    {
                        "citation_index": c["citation_index"],
                        "doc_id": c["doc_id"],
                        "version_id": c["version_id"],
                        "chunk_id": c["chunk_id"],
                        "doc_title": c["doc_title"],
                        "clause_code": c["clause_code"],
                    }
                    for c in citations
                ],
            },
        )
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="document.save_from_answer",
            resource_type="document",
            resource_id=created["doc_id"],
            kb_id=target_kb_id,
            outcome="success",
            detail={"session_id": session_id, "message_id": message_id},
        )
        return created

    def list_versions(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        q: str | None = None,
        status: str | None = None,
        tag: str | None = None,
        folder_id: str | None = None,
        sort: str = "updated_desc",
        include_superseded: bool = False,
    ) -> list[dict]:
        self.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=False
        )
        versions = self.doc_repo.list_versions_for_kb(
            kb_id,
            q=q,
            status=status,
            tag=tag,
            sort=sort,
            include_superseded=include_superseded,
        )
        if folder_id and self._container is not None:
            from backend.services.knowledge_org import KnowledgeOrgService

            folder_docs = set(
                KnowledgeOrgService(self._container).get_doc_ids_in_folder(
                    kb_id, folder_id, include_subfolders=True
                )
            )
            versions = [v for v in versions if v["doc_id"] in folder_docs]
        role = self.space_repo.get_user_kb_role(
            kb_id=kb_id,
            user_id=actor.user_id,
            is_admin=(actor.system_role == "admin"),
        )
        if role != "manager" and actor.system_role != "admin":
            return [
                v
                for v in versions
                if v["index_status"] == "ready" and v["is_active"]
            ]
        return versions

    def list_document_versions(
        self, *, actor: UserRecord, doc_id: str
    ) -> list[dict]:
        doc = self.doc_repo.get_document(doc_id)
        if doc is None:
            raise NotFoundError("资料不存在")
        self.space_service.require_kb_access(
            user=actor, kb_id=doc["kb_id"], require_manager=False
        )
        versions = self.doc_repo.list_versions_for_document(doc_id)
        role = self.space_repo.get_user_kb_role(
            kb_id=doc["kb_id"],
            user_id=actor.user_id,
            is_admin=(actor.system_role == "admin"),
        )
        if role != "manager" and actor.system_role != "admin":
            return [v for v in versions if v["index_status"] == "ready"]
        return versions

    def update_document_tags(
        self, *, actor: UserRecord, doc_id: str, tags: Sequence[str]
    ) -> list[str]:
        doc = self.doc_repo.get_document(doc_id)
        if doc is None:
            raise NotFoundError("资料不存在")
        self.space_service.require_kb_access(
            user=actor, kb_id=doc["kb_id"], require_manager=True
        )
        updated = self.doc_repo.update_document_tags(doc_id=doc_id, tags=tags)
        after_document(self.doc_repo.db, actor, doc["kb_id"], doc_id)
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="document.update_tags",
            resource_type="document",
            resource_id=doc_id,
            kb_id=doc["kb_id"],
            outcome="success",
            detail={"tags": updated},
        )
        return updated

    def list_tags(self, *, actor: UserRecord, kb_id: str) -> list[dict]:
        self.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=False
        )
        return self.doc_repo.list_tags_for_kb(kb_id)

    def search_in_space(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        query: str,
        tag: str | None = None,
        limit: int = 30,
    ) -> list[dict]:
        """无需大模型的库内全文查找，实时校验空间访问权限。"""

        self.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=False
        )
        return self.doc_repo.search_chunks_in_kb(
            kb_id=kb_id, query=query, tag=tag, limit=max(1, min(limit, 50))
        )

    def list_jobs(self, *, actor: UserRecord, version_id: str) -> list[dict]:
        ver = self.doc_repo.get_version(version_id)
        if ver is None:
            raise NotFoundError("文档版本不存在")
        self.space_service.require_kb_access(
            user=actor, kb_id=ver["kb_id"], require_manager=True
        )
        return self.doc_repo.list_jobs_for_version(version_id)

    def list_rules(self, *, actor: UserRecord, version_id: str) -> list[dict]:
        ver = self.doc_repo.get_version(version_id)
        if ver is None:
            raise NotFoundError("文档版本不存在")
        self.space_service.require_kb_access(
            user=actor, kb_id=ver["kb_id"], require_manager=False
        )
        rows = self.doc_repo.get_rules_by_version_ids(
            [version_id], confirmed_only=False
        )
        return [
            {
                "rule_id": r.rule_id,
                "version_id": r.version_id,
                "chunk_id": r.chunk_id,
                "rule_type": r.rule_type,
                "clause_code": r.clause_code,
                "section_path": r.section_path,
                "subject": r.subject,
                "metric_name": r.metric_name,
                "unit": r.unit,
                "operator": r.operator,
                "threshold_value": r.threshold_value,
                "true_outcome": r.true_outcome,
                "false_outcome": r.false_outcome,
                "checklist_items": r.checklist_items,
                "source_excerpt": r.source_excerpt,
                "confirmed": r.confirmed,
            }
            for r in rows
        ]

    def set_rule_confirmed(
        self, *, actor: UserRecord, version_id: str, rule_id: str, confirmed: bool
    ) -> dict:
        ver = self.doc_repo.get_version(version_id)
        if ver is None:
            raise NotFoundError("文档版本不存在")
        self.space_service.require_kb_access(
            user=actor, kb_id=ver["kb_id"], require_manager=True
        )
        updated = self.doc_repo.set_rule_confirmed(
            rule_id=rule_id, confirmed=confirmed
        )
        if updated is None:
            raise NotFoundError("规则不存在")
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="document.confirm_rule",
            resource_type="policy_rule",
            resource_id=rule_id,
            kb_id=ver["kb_id"],
            outcome="success",
            detail={"confirmed": confirmed},
        )
        return updated

    def delete_version(self, *, actor: UserRecord, version_id: str) -> None:
        existing = self.doc_repo.get_version(version_id)
        if existing is None:
            raise NotFoundError("文档版本不存在")
        self.space_service.require_kb_access(
            user=actor, kb_id=existing["kb_id"], require_manager=True
        )
        deleted = self.doc_repo.delete_version(version_id)
        if deleted:
            self._safe_delete_blob_if_unreferenced(deleted["save_path"])
            self.audit_repo.record(
                actor_user_id=actor.user_id,
                action="document.delete",
                resource_type="document_version",
                resource_id=version_id,
                kb_id=existing["kb_id"],
                outcome="success",
                detail={
                    "policy_code": existing["policy_code"],
                    "version_label": existing["version_label"],
                },
            )

    def delete_document(self, *, actor: UserRecord, doc_id: str) -> None:
        doc = self.doc_repo.get_document(doc_id)
        if doc is None:
            raise NotFoundError("资料不存在")
        self.space_service.require_kb_access(
            user=actor, kb_id=doc["kb_id"], require_manager=True
        )
        deleted, paths = self.doc_repo.delete_document(doc_id)
        if deleted:
            for p in paths:
                self._safe_delete_blob_if_unreferenced(p)
            self.audit_repo.record(
                actor_user_id=actor.user_id,
                action="document.delete_all",
                resource_type="document",
                resource_id=doc_id,
                kb_id=doc["kb_id"],
                outcome="success",
                detail={"title": doc["title"]},
            )

    def get_chunk_detail(self, *, actor: UserRecord, chunk_id: str) -> dict:
        """引用直达原文接口：每次访问实时复核知识库成员权限与版本就绪态。"""

        chunk = self.doc_repo.get_chunk_with_meta(chunk_id)
        if chunk is None:
            raise ForbiddenError("无权查看该资料段落或该段落已不存在")
        authorized_kbs = self.space_repo.get_authorized_kb_ids(
            user_id=actor.user_id, is_admin=(actor.system_role == "admin")
        )
        if chunk["kb_id"] not in authorized_kbs:
            self.audit_repo.record(
                actor_user_id=actor.user_id,
                action="chunk.preview_denied",
                resource_type="chunk",
                resource_id=chunk_id,
                kb_id=chunk["kb_id"],
                outcome="forbidden",
            )
            raise ForbiddenError("无权查看该资料段落")
        if chunk["index_status"] != "ready" and actor.system_role != "admin":
            raise ForbiddenError("该资料版本当前不可用")
        return {
            "chunk_id": chunk["chunk_id"],
            "version_id": chunk["version_id"],
            "doc_id": chunk["doc_id"],
            "kb_id": chunk["kb_id"],
            "kb_name": chunk["kb_name"],
            "doc_title": chunk["doc_title"],
            "policy_code": chunk["policy_code"],
            "version_label": chunk["version_label"],
            "effective_from": chunk["effective_from"],
            "effective_to": chunk["effective_to"],
            "date_basis": chunk["date_basis"],
            "clause_code": chunk["clause_code"],
            "section_path": chunk["section_path"],
            "heading": chunk["heading"],
            "line_start": chunk["line_start"],
            "line_end": chunk["line_end"],
            "page_number": chunk.get("page_number"),
            "paragraph_start": chunk.get("paragraph_start"),
            "paragraph_end": chunk.get("paragraph_end"),
            "location_unit": chunk.get("location_unit") or "line",
            "location_label": chunk.get("location_label") or "",
            "file_format": chunk.get("file_format") or "md",
            "is_active": chunk.get("is_active", True),
            "content": chunk["content"],
            "parent_content": chunk["parent_content"],
            "filename": chunk["filename"],
        }

    def _require_version_read(
        self, *, actor: UserRecord, version_id: str
    ) -> dict:
        ver = self.doc_repo.get_version(version_id)
        if ver is None:
            raise ForbiddenError("无权查看该文档原文或文档已不存在")
        authorized_kbs = self.space_repo.get_authorized_kb_ids(
            user_id=actor.user_id, is_admin=(actor.system_role == "admin")
        )
        if ver["kb_id"] not in authorized_kbs:
            raise ForbiddenError("无权查看该文档原文")
        if ver["index_status"] != "ready" and actor.system_role != "admin":
            raise ForbiddenError("该文档版本当前不可用")
        return ver

    def get_version_source(self, *, actor: UserRecord, version_id: str) -> dict:
        """返回授权文档原文预览（MD/TXT 返回带行号文本，PDF/DOCX 返回按页/段组织的可读正文）。"""

        ver = self._require_version_read(actor=actor, version_id=version_id)
        blob_ref = ver["save_path"]
        fmt = (ver.get("file_format") or "md").lower()
        chunks = self.doc_repo.list_chunks_for_version(version_id)
        blob_exists = self.blob_store.exists_ref(blob_ref)

        sections = [
            {
                "chunk_id": c["chunk_id"],
                "clause_code": c["clause_code"],
                "section_path": c["section_path"],
                "location_label": format_location_label(
                    location_unit=ver.get("location_unit") or "line",
                    clause_code=c["clause_code"],
                    line_start=c["line_start"],
                    line_end=c["line_end"],
                    page_number=c.get("page_number"),
                    paragraph_start=c.get("paragraph_start"),
                    paragraph_end=c.get("paragraph_end"),
                ),
                "line_start": c["line_start"],
                "line_end": c["line_end"],
                "page_number": c.get("page_number"),
                "text": c["content"],
            }
            for c in chunks
        ]

        if fmt in {"md", "txt"} and blob_exists:
            raw_text = self.blob_store.read_ref(blob_ref).decode("utf-8", errors="replace")
        else:
            raw_text = "\n\n".join(
                f"[{sec['location_label']}]\n{sec['text']}" for sec in sections
            )

        return {
            "version_id": ver["version_id"],
            "doc_id": ver["doc_id"],
            "kb_id": ver["kb_id"],
            "doc_title": ver["title"],
            "policy_code": ver["policy_code"],
            "version_label": ver["version_label"],
            "effective_from": ver["effective_from"],
            "effective_to": ver["effective_to"],
            "filename": ver["filename"],
            "file_format": fmt,
            "location_unit": ver.get("location_unit") or "line",
            "is_active": ver.get("is_active", True),
            "tags": ver.get("tags", []),
            "source_origin": ver.get("source_origin", "upload"),
            "source_meta": ver.get("source_meta", {}),
            "download_available": blob_exists,
            "content": raw_text,
            "sections": sections,
        }

    def get_version_download(
        self, *, actor: UserRecord, version_id: str
    ) -> tuple[bytes, str, str]:
        """下载原始上传文件（与加工分块使用同一实时服务端权限边界）。"""

        ver = self._require_version_read(actor=actor, version_id=version_id)
        blob_ref = ver["save_path"]
        if not self.blob_store.exists_ref(blob_ref):
            raise NotFoundError("原始文件不存在")
        media_type, _ = mimetypes.guess_type(ver["filename"])
        return (
            self.blob_store.read_ref(blob_ref),
            ver["filename"],
            media_type or "application/octet-stream",
        )
