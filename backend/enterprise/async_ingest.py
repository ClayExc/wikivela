"""v0.7 异步多格式批量入库管道（.md/.txt/.pdf+OCR/.docx/.xlsx/.pptx/.csv/.html）。

解决 HTTP 同步上传大文件阻塞问题：
1. 上传端点校验权限与文件大小后立即暂存落盘并写入 `ingestion_batches` / `ingestion_batch_items`，202 立即返回 `batch_id`；
2. 后台工作线程逐文件解析（调用统一 `parse_document_by_format` + 规则提取 + 向量编码 + `complete_version_atomic`），单文件失败互不拖垮；
3. 完成后新文档与常规上传完全同表同索引，立即可被检索、问答、Wiki 与业务助手引用。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from pathlib import Path
from time import perf_counter
from typing import Any

from backend.core.deps import AppContainer
from backend.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from backend.core.observability import emit_structured_log, request_id_var
from backend.enterprise.security import append_audit_chain
from backend.ingestion.document_parser import parse_document_by_format
from backend.ingestion.embeddings import encoder_id
from backend.ingestion.multimodal_parser import is_local_ocr_enabled
from backend.ingestion.rule_extractor import extract_rules_from_document
from backend.services.wiki_organizer import after_document
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso

ENTERPRISE_FORMATS: dict[str, dict[str, str]] = {
    "md": {"label": "Markdown (.md)", "note": "标题层级、精确行号与表格保真"},
    "txt": {"label": "纯文本 (.txt)", "note": "UTF-8 段落与行号定位"},
    "pdf": {
        "label": "PDF (.pdf)",
        "note": "文字型 PDF 逐页定位；配置 WIKIVELA_OCR_ENDPOINT 后支持扫描件 PDF OCR",
    },
    "docx": {"label": "Word (.docx)", "note": "正文、标题与表格提取"},
    "xlsx": {"label": "Excel (.xlsx)", "note": "多工作表表头保真 Markdown 表格与行范围定位"},
    "pptx": {"label": "PowerPoint (.pptx)", "note": "逐页幻灯片正文、嵌入表格与演讲者备注"},
    "csv": {"label": "CSV (.csv)", "note": "自动探测 UTF-8/GBK 编码并转表格分块"},
    "html": {"label": "HTML (.html/.htm)", "note": "剔除脚本样式，按语义标题与段落提取"},
    "image": {
        "label": "图片 (.png/.jpg/.webp)",
        "note": "需配置 WIKIVELA_OCR_ENDPOINT 或 WIKIVELA_VLM_BASE_URL+_MODEL，区分 OCR 与视觉描述",
    },
}
ALLOWED_ENTERPRISE_EXTS = (set(ENTERPRISE_FORMATS.keys()) - {"image"}) | {"htm", "png", "jpg", "jpeg", "webp"}


def list_enterprise_formats() -> dict[str, Any]:
    ocr_url = os.environ.get("WIKIVELA_OCR_ENDPOINT", "").strip()
    local_ocr = is_local_ocr_enabled()
    ocr_fmt = (
        os.environ.get("WIKIVELA_OCR_FORMAT", "auto").strip()
        or ("rapidocr" if local_ocr else "auto")
    )
    vlm_ok = bool(
        os.environ.get("WIKIVELA_VLM_BASE_URL", "").strip()
        and os.environ.get("WIKIVELA_VLM_MODEL", "").strip()
    )
    return {
        "ocr_configured": bool(ocr_url) or local_ocr,
        "local_ocr_enabled": local_ocr,
        "ocr_format": ocr_fmt,
        "vlm_configured": vlm_ok,
        "sync_vs_async_note": "普通知识库上传支持 .md/.txt/.pdf/.docx；企业异步导入额外支持 .xlsx/.pptx/.csv/.html 及图片（含 OCR/VLM），并同样触发 Wiki 更新与支持单条失败重试。",
        "ocr_note": (
            f"已配置外部 OCR 服务（{ocr_url}，格式：{ocr_fmt}），扫描 PDF 与内嵌图将自动识别"
            if ocr_url
            else (
                "已启用本机 RapidOCR ONNX 实例，扫描件、纯图片与内嵌图将在本机离线识别"
                if local_ocr
                else "未配置 WIKIVELA_OCR_ENDPOINT 或本机 OCR，扫描 PDF 与纯图片保持安全拒收（不入空索引）"
            )
        ),
        "formats": [
            {"extension": ext, "status": "supported", **info}
            for ext, info in ENTERPRISE_FORMATS.items()
        ],
    }


class AsyncIngestionService:
    def __init__(self, container: AppContainer):
        self.container = container

    def submit_batch(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        files: list[tuple[str, bytes]],
        tags: list[str] | None = None,
        run_in_background: bool = True,
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        if not files:
            raise ValidationError("请至少选择一个待导入文件")

        batch_id = f"bat_{uuid.uuid4().hex[:12]}"
        req_id = request_id_var.get("-")
        now = utc_now_iso()
        clean_tags = [t.strip()[:40] for t in (tags or []) if t.strip()][:10]

        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO ingestion_batches (
                    batch_id, kb_id, actor_user_id, status, total_files,
                    succeeded_files, failed_files, created_at, updated_at
                ) VALUES (?, ?, ?, 'queued', ?, 0, 0, ?, ?)
                """,
                (batch_id, kb_id, actor.user_id, len(files), now, now),
            )
            for orig_name, raw_bytes in files:
                safe_name = orig_name.replace("\\", "/").rsplit("/", 1)[-1].strip() or "untitled.txt"
                ext = Path(safe_name).suffix.lower().lstrip(".")
                item_id = f"bit_{uuid.uuid4().hex[:10]}"
                staged_ref = self.container.blob_store.put_bytes(
                    f"async_staging/{batch_id}/{item_id}_{safe_name}", raw_bytes
                )
                conn.execute(
                    """
                    INSERT INTO ingestion_batch_items (
                        item_id, batch_id, filename, file_format, file_size,
                        staged_path, tags_json, status, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?)
                    """,
                    (
                        item_id,
                        batch_id,
                        safe_name,
                        ext,
                        len(raw_bytes),
                        staged_ref,
                        json.dumps(clean_tags, ensure_ascii=False),
                        now,
                    ),
                )

        self.container.metrics.record_job("async_ingest", "queued")
        emit_structured_log(
            "async_ingest.submit",
            batch_id=batch_id,
            kb_id=kb_id,
            total_files=len(files),
            origin_request_id=req_id,
        )
        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="ingestion.batch.submit",
            resource_type="ingestion_batch",
            resource_id=batch_id,
            kb_id=kb_id,
            detail={"total_files": len(files), "request_id": req_id},
        )

        if run_in_background:
            def _bg():
                tok = request_id_var.set(req_id)
                try:
                    self.process_batch(batch_id)
                finally:
                    request_id_var.reset(tok)

            threading.Thread(target=_bg, daemon=True).start()
        else:
            self.process_batch(batch_id)

        return self.get_batch(actor, batch_id)

    def process_batch(self, batch_id: str) -> None:
        with self.container.db.connect() as conn:
            batch = conn.execute(
                "SELECT * FROM ingestion_batches WHERE batch_id=?", (batch_id,)
            ).fetchone()
            if not batch:
                return
            items = conn.execute(
                "SELECT * FROM ingestion_batch_items WHERE batch_id=? ORDER BY item_id ASC",
                (batch_id,),
            ).fetchall()
            conn.execute(
                "UPDATE ingestion_batches SET status='running', updated_at=? WHERE batch_id=?",
                (utc_now_iso(), batch_id),
            )

        actor = self.container.auth_repo.get_by_id(batch["actor_user_id"])
        if not actor:
            with self.container.db.connect() as conn:
                conn.execute(
                    "UPDATE ingestion_batches SET status='failed', updated_at=? WHERE batch_id=?",
                    (utc_now_iso(), batch_id),
                )
            return

        kb_id = batch["kb_id"]
        succeeded = 0
        failed = 0

        for it in items:
            t0 = perf_counter()
            item_id = it["item_id"]
            with self.container.db.connect() as conn:
                conn.execute(
                    "UPDATE ingestion_batch_items SET status='running', updated_at=? WHERE item_id=?",
                    (utc_now_iso(), item_id),
                )
            try:
                ext = it["file_format"].lower()
                if ext not in ALLOWED_ENTERPRISE_EXTS:
                    raise ValidationError(f"暂不支持的文件格式：.{ext}")
                staged_ref = it["staged_path"]
                raw_bytes = self.container.blob_store.read_ref(staged_ref)
                if not raw_bytes:
                    raise ValidationError("上传文件为空")
                content_sha = hashlib.sha256(raw_bytes).hexdigest()
                dup = self.container.doc_repo.find_ready_version_by_sha(
                    kb_id=kb_id, content_sha256=content_sha
                )
                if dup is not None:
                    raise ValidationError("当前知识库已存在相同内容的就绪版本，已跳过重复导入")

                parsed = parse_document_by_format(
                    raw_bytes,
                    filename=it["filename"],
                    file_format=ext,
                    overrides={},
                    fallback_policy_code=None,
                )
                rules = extract_rules_from_document(parsed)
                vectors = self.container.embedder.embed_texts(
                    [c.content for c in parsed.chunks]
                )

                version_id = f"ver_{uuid.uuid4().hex[:12]}"
                save_ref = self.container.blob_store.put_bytes(
                    f"{kb_id}/{version_id}_{it['filename']}", raw_bytes
                )

                doc_id = self.container.doc_repo.upsert_document(
                    kb_id=kb_id,
                    policy_code=parsed.metadata.policy_code,
                    title=parsed.metadata.title,
                    category=parsed.metadata.category,
                    date_basis=parsed.metadata.date_basis,
                    tags=json.loads(it["tags_json"] or "[]"),
                    has_explicit_policy_code=parsed.metadata.has_explicit_policy_code,
                    summary=parsed.metadata.summary,
                )
                job_id, attempt_token = self.container.doc_repo.create_version_and_job(
                    version_id=version_id,
                    doc_id=doc_id,
                    kb_id=kb_id,
                    version_label=parsed.metadata.version_label,
                    filename=it["filename"],
                    file_format=ext,
                    file_size=len(raw_bytes),
                    content_sha256=content_sha,
                    save_path=save_ref,
                    effective_from=parsed.metadata.effective_from,
                    effective_to=parsed.metadata.effective_to,
                    uploaded_by=actor.user_id,
                    is_active=True,
                    location_unit=parsed.metadata.location_unit,
                    source_origin="async_upload",
                    source_meta={"batch_id": batch_id},
                )
                chunk_payloads = [
                    {
                        "chunk_id": c.chunk_id,
                        "chunk_index": c.chunk_index,
                        "clause_code": c.clause_code,
                        "section_path": c.section_path,
                        "heading": c.heading,
                        "content": c.content,
                        "parent_content": c.parent_content,
                        "line_start": c.line_start,
                        "line_end": c.line_end,
                        "page_number": c.page_number,
                        "paragraph_start": c.paragraph_start,
                        "paragraph_end": c.paragraph_end,
                        "vector": vec,
                        "embedding_backend": encoder_id(self.container.embedder),
                    }
                    for c, vec in zip(parsed.chunks, vectors, strict=True)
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
                self.container.doc_repo.complete_version_atomic(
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
                    supersede_previous=False,
                )
                try:
                    after_document(self.container.db, actor, kb_id, doc_id)
                except Exception:
                    pass
                succeeded += 1
                elapsed = round((perf_counter() - t0) * 1000, 2)
                with self.container.db.connect() as conn:
                    conn.execute(
                        """
                        UPDATE ingestion_batch_items SET
                            status='ready', doc_id=?, version_id=?, chunk_count=?,
                            error_message=NULL, elapsed_ms=?, updated_at=?
                        WHERE item_id=?
                        """,
                        (doc_id, version_id, len(chunk_payloads), elapsed, utc_now_iso(), item_id),
                    )
                try:
                    self.container.blob_store.delete_ref(staged_ref)
                except Exception:
                    pass
                self.container.metrics.record_job("async_ingest", "succeeded")
            except Exception as exc:
                failed += 1
                self.container.metrics.record_job("async_ingest", "failed")
                elapsed = round((perf_counter() - t0) * 1000, 2)
                with self.container.db.connect() as conn:
                    conn.execute(
                        """
                        UPDATE ingestion_batch_items SET
                            status='failed', error_message=?, elapsed_ms=?, updated_at=?
                        WHERE item_id=?
                        """,
                        (str(exc)[:400], elapsed, utc_now_iso(), item_id),
                    )

        final_status = (
            "completed"
            if failed == 0
            else ("failed" if succeeded == 0 else "partial_failed")
        )
        with self.container.db.connect() as conn:
            conn.execute(
                """
                UPDATE ingestion_batches SET
                    status=?, succeeded_files=?, failed_files=?, updated_at=?
                WHERE batch_id=?
                """,
                (final_status, succeeded, failed, utc_now_iso(), batch_id),
            )

    def get_batch(self, user: UserRecord, batch_id: str) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            batch = conn.execute(
                "SELECT * FROM ingestion_batches WHERE batch_id=?", (batch_id,)
            ).fetchone()
            if not batch:
                raise NotFoundError("异步导入批次不存在")
            self.container.space_service.require_kb_access(
                user=user, kb_id=batch["kb_id"], require_manager=True
            )
            items = conn.execute(
                "SELECT * FROM ingestion_batch_items WHERE batch_id=? ORDER BY item_id ASC",
                (batch_id,),
            ).fetchall()
        out = dict(batch)
        out["items"] = [
            {
                "item_id": i["item_id"],
                "filename": i["filename"],
                "file_format": i["file_format"],
                "file_size": i["file_size"],
                "status": i["status"],
                "doc_id": i["doc_id"],
                "version_id": i["version_id"],
                "chunk_count": i["chunk_count"],
                "error_message": i["error_message"],
                "elapsed_ms": i["elapsed_ms"],
            }
            for i in items
        ]
        return out

    def list_batches(
        self, user: UserRecord, kb_id: str | None = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        manageable = {
            s["kb_id"]
            for s in self.container.space_service.list_spaces(user)
            if user.system_role == "admin" or s["user_role"] == "manager"
        }
        if kb_id:
            if kb_id not in manageable:
                raise ForbiddenError("无权查看该知识库的导入批次")
            target = {kb_id}
        else:
            target = manageable
        if not target:
            return []
        with self.container.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ingestion_batches ORDER BY created_at DESC LIMIT ?",
                (max(1, min(100, limit)),),
            ).fetchall()
        return [dict(r) for r in rows if r["kb_id"] in target]

    def retry_failed_item(
        self, actor: UserRecord, batch_id: str, item_id: str
    ) -> dict[str, Any]:
        """对异步批次中的单条失败文件重新执行解析入库（复用暂存文件）。"""
        with self.container.db.connect() as conn:
            batch = conn.execute(
                "SELECT * FROM ingestion_batches WHERE batch_id=?", (batch_id,)
            ).fetchone()
            if not batch:
                raise NotFoundError("异步导入批次不存在")
            self.container.space_service.require_kb_access(
                user=actor, kb_id=batch["kb_id"], require_manager=True
            )
            item = conn.execute(
                "SELECT * FROM ingestion_batch_items WHERE batch_id=? AND item_id=?",
                (batch_id, item_id),
            ).fetchone()
            if not item:
                raise NotFoundError("批次明细项不存在")
            if item["status"] != "failed":
                raise ValidationError("仅失败状态的条目支持原地重试")
            if not self.container.blob_store.exists_ref(item["staged_path"]):
                raise ValidationError("暂存源文件已清理，请重新上传")
            conn.execute(
                "UPDATE ingestion_batch_items SET status='queued', error_message=NULL, updated_at=? WHERE item_id=?",
                (utc_now_iso(), item_id),
            )

        # 仅重跑该单条失败项并刷新批次汇总
        t0 = perf_counter()
        kb_id = batch["kb_id"]
        try:
            ext = item["file_format"].lower()
            if ext not in ALLOWED_ENTERPRISE_EXTS:
                raise ValidationError(f"暂不支持的文件格式：.{ext}")
            staged_ref = item["staged_path"]
            raw_bytes = self.container.blob_store.read_ref(staged_ref)
            content_sha = hashlib.sha256(raw_bytes).hexdigest()
            parsed = parse_document_by_format(
                raw_bytes,
                filename=item["filename"],
                file_format=ext,
                overrides={},
                fallback_policy_code=None,
            )
            rules = extract_rules_from_document(parsed)
            vectors = self.container.embedder.embed_texts(
                [c.content for c in parsed.chunks]
            )
            version_id = f"ver_{uuid.uuid4().hex[:12]}"
            save_ref = self.container.blob_store.put_bytes(
                f"{kb_id}/{version_id}_{item['filename']}", raw_bytes
            )
            doc_id = self.container.doc_repo.upsert_document(
                kb_id=kb_id,
                policy_code=parsed.metadata.policy_code,
                title=parsed.metadata.title,
                category=parsed.metadata.category,
                date_basis=parsed.metadata.date_basis,
                tags=json.loads(item["tags_json"] or "[]"),
                has_explicit_policy_code=parsed.metadata.has_explicit_policy_code,
                summary=parsed.metadata.summary,
            )
            job_id, attempt_token = self.container.doc_repo.create_version_and_job(
                version_id=version_id,
                doc_id=doc_id,
                kb_id=kb_id,
                version_label=parsed.metadata.version_label,
                filename=item["filename"],
                file_format=ext,
                file_size=len(raw_bytes),
                content_sha256=content_sha,
                save_path=save_ref,
                effective_from=parsed.metadata.effective_from,
                effective_to=parsed.metadata.effective_to,
                uploaded_by=actor.user_id,
                is_active=True,
                location_unit=parsed.metadata.location_unit,
                source_origin="async_upload",
                source_meta={"batch_id": batch_id, "retried": True},
            )
            chunk_payloads = [
                {
                    "chunk_id": c.chunk_id,
                    "chunk_index": c.chunk_index,
                    "clause_code": c.clause_code,
                    "section_path": c.section_path,
                    "heading": c.heading,
                    "content": c.content,
                    "parent_content": c.parent_content,
                    "line_start": c.line_start,
                    "line_end": c.line_end,
                    "page_number": c.page_number,
                    "paragraph_start": c.paragraph_start,
                    "paragraph_end": c.paragraph_end,
                    "vector": vec,
                    "embedding_backend": encoder_id(self.container.embedder),
                }
                for c, vec in zip(parsed.chunks, vectors, strict=True)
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
            self.container.doc_repo.complete_version_atomic(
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
                supersede_previous=False,
            )
            try:
                after_document(self.container.db, actor, kb_id, doc_id)
                self.container.blob_store.delete_ref(staged_ref)
            except Exception:
                pass
            self.container.metrics.record_job("async_ingest", "succeeded")
            elapsed = round((perf_counter() - t0) * 1000, 2)
            with self.container.db.connect() as conn:
                conn.execute(
                    """
                    UPDATE ingestion_batch_items SET
                        status='ready', doc_id=?, version_id=?, chunk_count=?,
                        error_message=NULL, elapsed_ms=?, updated_at=?
                    WHERE item_id=?
                    """,
                    (doc_id, version_id, len(chunk_payloads), elapsed, utc_now_iso(), item_id),
                )
        except Exception as exc:
            elapsed = round((perf_counter() - t0) * 1000, 2)
            with self.container.db.connect() as conn:
                conn.execute(
                    "UPDATE ingestion_batch_items SET status='failed', error_message=?, elapsed_ms=?, updated_at=? WHERE item_id=?",
                    (str(exc)[:400], elapsed, utc_now_iso(), item_id),
                )

        # 重算批次汇总状态
        with self.container.db.connect() as conn:
            counts = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM ingestion_batch_items WHERE batch_id=? GROUP BY status",
                (batch_id,),
            ).fetchall()
            cmap = {r["status"]: int(r["cnt"]) for r in counts}
            succ = cmap.get("ready", 0)
            fail = cmap.get("failed", 0)
            st = "completed" if fail == 0 else ("failed" if succ == 0 else "partial_failed")
            conn.execute(
                "UPDATE ingestion_batches SET status=?, succeeded_files=?, failed_files=?, updated_at=? WHERE batch_id=?",
                (st, succ, fail, utc_now_iso(), batch_id),
            )
        return self.get_batch(actor, batch_id)
