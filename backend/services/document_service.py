"""文档版本生命周期服务：上传、校验、同库去重、状态追踪、失败重试与原文权限核验。"""

from __future__ import annotations

import hashlib
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import yaml

from backend.core.config import SUPPORTED_UPLOAD_FORMATS, Settings
from backend.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from backend.ingestion.embeddings import EmbeddingProvider
from backend.ingestion.markdown_parser import (
    MarkdownParseError,
    parse_iso_date,
    parse_markdown_document,
)
from backend.ingestion.rule_extractor import extract_rules_from_document
from backend.services.space_service import SpaceService
from backend.storage.audit_repo import AuditRepository
from backend.storage.auth_repo import UserRecord
from backend.storage.document_repo import DocumentRepository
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
    ):
        self.settings = settings
        self.doc_repo = doc_repo
        self.space_repo = space_repo
        self.space_service = space_service
        self.audit_repo = audit_repo
        self.embedder = embedder

    @staticmethod
    def _sanitize_filename(filename: str) -> str:
        if not filename:
            raise ValidationError("文件名不能为空")
        normalized = filename.replace("\\", "/").rsplit("/", 1)[-1].replace("\x00", "").strip()
        if normalized in {"", ".", ".."}:
            raise ValidationError("文件名不合法")
        if len(normalized) > 160:
            p = Path(normalized)
            normalized = f"{p.stem[:135]}{p.suffix[:20]}"
        return normalized

    @staticmethod
    def _peek_loose_frontmatter(raw_bytes: bytes) -> dict[str, Any]:
        """在正式校验前温和读取 policy_code/title/version_label，便于失败版本也归属正确制度。"""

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
        self, filename: str, raw_bytes: bytes
    ) -> tuple[str, str]:
        safe_name = self._sanitize_filename(filename)
        ext = Path(safe_name).suffix.lower().lstrip(".")
        if ext not in self.settings.allowed_extensions:
            fmt_info = SUPPORTED_UPLOAD_FORMATS.get(ext)
            hint = (
                fmt_info["note"]
                if fmt_info
                else "首版仅支持可按章节精确定位条款的 Markdown (.md) 格式"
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

    def _execute_ingestion(
        self,
        *,
        version_id: str,
        doc_id: str,
        kb_id: str,
        job_id: str,
        filename: str,
        raw_bytes: bytes,
        overrides: dict[str, Any] | None = None,
    ) -> dict:
        """执行解析 -> 规则提取 -> 向量编码 -> 原子切换为 ready，失败则保留错误现场。"""

        overrides = overrides or {}
        try:
            self.doc_repo.update_job_stage(
                job_id=job_id,
                version_id=version_id,
                stage="parsing",
                index_status="parsing",
            )
            parsed = parse_markdown_document(
                raw_bytes, filename=filename, overrides=overrides
            )

            self.doc_repo.update_job_stage(
                job_id=job_id,
                version_id=version_id,
                stage="extracting_rules",
                index_status="parsing",
            )
            rules = extract_rules_from_document(parsed)

            self.doc_repo.update_job_stage(
                job_id=job_id,
                version_id=version_id,
                stage="indexing",
                index_status="indexing",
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
                    "vector": vec,
                    "embedding_backend": self.embedder.backend_name,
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
            )
        except sqlite3.IntegrityError as exc:
            self.doc_repo.fail_version(
                version_id=version_id,
                job_id=job_id,
                error_message="同知识库内已存在相同内容的就绪版本，已中止重复生效",
            )
            raise ConflictError(
                "当前知识库已存在相同内容的就绪版本，已阻止重复导入以保持唯一有效索引",
                code="DUPLICATE_DOCUMENT",
            ) from exc
        except (MarkdownParseError, Exception) as exc:
            # 尽力保留合法的 effective_from，便于版本解析器准确阻断失效旧版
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
            )

        stored = self.doc_repo.get_version(version_id)
        assert stored is not None
        return stored

    def upload_document(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        filename: str,
        raw_bytes: bytes,
        overrides: dict[str, Any] | None = None,
    ) -> dict:
        self.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        safe_name, ext = self._validate_upload_file(filename, raw_bytes)
        overrides = overrides or {}
        content_sha = hashlib.sha256(raw_bytes).hexdigest()

        # 仅在目标知识库内查重：同库阻止重复索引，跨空间互不探测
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
                f"当前知识库已存在相同内容的就绪版本（{duplicate['policy_code']} {duplicate['version_label']}），"
                "已阻止重复导入以保持唯一有效索引",
                code="DUPLICATE_DOCUMENT",
                details={"existing_version_id": duplicate["version_id"]},
            )

        self.settings.ensure_directories()
        version_id = f"ver_{uuid.uuid4().hex[:12]}"
        save_path = self.settings.upload_path / f"{version_id}_{safe_name}"
        save_path.write_bytes(raw_bytes)

        peeked = self._peek_loose_frontmatter(raw_bytes)
        stem = Path(safe_name).stem
        policy_code = str(
            overrides.get("policy_code") or peeked.get("policy_code") or stem.upper()
        ).strip()
        title = str(
            overrides.get("title") or peeked.get("title") or stem
        ).strip()
        version_label = str(
            overrides.get("version_label") or peeked.get("version_label") or "v1.0"
        ).strip()
        category = str(
            overrides.get("category") or peeked.get("category") or "通用制度"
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

        doc_id = self.doc_repo.upsert_document(
            kb_id=kb_id,
            policy_code=policy_code,
            title=title,
            category=category,
            date_basis=date_basis,
        )
        job_id = self.doc_repo.create_version_and_job(
            version_id=version_id,
            doc_id=doc_id,
            kb_id=kb_id,
            version_label=version_label,
            filename=safe_name,
            file_format=ext,
            file_size=len(raw_bytes),
            content_sha256=content_sha,
            save_path=str(save_path),
            effective_from=initial_eff_from,
            effective_to=initial_eff_to,
            uploaded_by=actor.user_id,
        )

        result = self._execute_ingestion(
            version_id=version_id,
            doc_id=doc_id,
            kb_id=kb_id,
            job_id=job_id,
            filename=safe_name,
            raw_bytes=raw_bytes,
            overrides=overrides,
        )
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="document.upload",
            resource_type="document_version",
            resource_id=version_id,
            kb_id=kb_id,
            outcome=result["index_status"],
            detail={
                "policy_code": result["policy_code"],
                "version_label": result["version_label"],
                "chunk_count": result["chunk_count"],
                "rule_count": result["rule_count"],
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
        save_path = Path(existing["save_path"])
        new_save_path: str | None = None
        new_sha: str | None = None
        new_size: int | None = None
        new_filename: str | None = None

        if replacement_bytes is not None:
            safe_name, _ = self._validate_upload_file(
                replacement_filename or filename, replacement_bytes
            )
            content_sha = hashlib.sha256(replacement_bytes).hexdigest()
            duplicate = self.doc_repo.find_ready_version_by_sha(
                kb_id=kb_id, content_sha256=content_sha
            )
            if duplicate and duplicate["version_id"] != version_id:
                raise ConflictError(
                    f"替换内容与本库已就绪版本（{duplicate['policy_code']} {duplicate['version_label']}）重复",
                    code="DUPLICATE_DOCUMENT",
                    details={"existing_version_id": duplicate["version_id"]},
                )
            self.settings.ensure_directories()
            target_path = self.settings.upload_path / f"{version_id}_{safe_name}"
            target_path.write_bytes(replacement_bytes)
            raw_bytes = replacement_bytes
            filename = safe_name
            new_save_path = str(target_path)
            new_sha = content_sha
            new_size = len(replacement_bytes)
            new_filename = safe_name
        else:
            if not save_path.exists():
                raise ValidationError("原始归档文件缺失，请重新上传替换文件后再试")
            raw_bytes = save_path.read_bytes()
            duplicate = self.doc_repo.find_ready_version_by_sha(
                kb_id=kb_id, content_sha256=existing["content_sha256"]
            )
            if duplicate and duplicate["version_id"] != version_id:
                raise ConflictError(
                    f"当前知识库已存在相同内容的就绪版本（{duplicate['policy_code']} {duplicate['version_label']}）",
                    code="DUPLICATE_DOCUMENT",
                    details={"existing_version_id": duplicate["version_id"]},
                )

        job_id, attempt = self.doc_repo.start_retry_job(
            version_id=version_id,
            kb_id=kb_id,
            triggered_by=actor.user_id,
            new_save_path=new_save_path,
            new_sha256=new_sha,
            new_file_size=new_size,
            new_filename=new_filename,
            effective_from=overrides.get("effective_from"),
            effective_to=overrides.get("effective_to"),
            version_label=overrides.get("version_label"),
        )
        result = self._execute_ingestion(
            version_id=version_id,
            doc_id=existing["doc_id"],
            kb_id=kb_id,
            job_id=job_id,
            filename=filename,
            raw_bytes=raw_bytes,
            overrides=overrides,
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

    def list_versions(self, *, actor: UserRecord, kb_id: str) -> list[dict]:
        self.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=False
        )
        versions = self.doc_repo.list_versions_for_kb(kb_id)
        role = self.space_repo.get_user_kb_role(
            kb_id=kb_id,
            user_id=actor.user_id,
            is_admin=(actor.system_role == "admin"),
        )
        if role != "manager" and actor.system_role != "admin":
            # 普通只读成员默认只看到已就绪版本，失败/草稿状态仅维护者处理
            return [v for v in versions if v["index_status"] == "ready"]
        return versions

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
            try:
                Path(deleted["save_path"]).unlink(missing_ok=True)
            except OSError:
                pass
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

    def get_chunk_detail(self, *, actor: UserRecord, chunk_id: str) -> dict:
        """引用直达原文接口：每次访问实时复核知识库成员权限与版本就绪态（P2 关键防线）。"""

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
            "content": chunk["content"],
            "parent_content": chunk["parent_content"],
            "filename": chunk["filename"],
        }

    def get_version_source(self, *, actor: UserRecord, version_id: str) -> dict:
        """返回整篇授权文档原文（带行号定位辅助），同样实时复核权限。"""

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
        save_path = Path(ver["save_path"])
        raw_text = save_path.read_text(encoding="utf-8") if save_path.exists() else ""
        return {
            "version_id": ver["version_id"],
            "doc_title": ver["title"],
            "policy_code": ver["policy_code"],
            "version_label": ver["version_label"],
            "effective_from": ver["effective_from"],
            "effective_to": ver["effective_to"],
            "filename": ver["filename"],
            "content": raw_text,
        }
