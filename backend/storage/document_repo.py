"""文档、版本、处理任务、分块向量与提取规则仓储。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from backend.storage.db import Database, utc_now_iso


@dataclass(frozen=True)
class ChunkRow:
    chunk_id: str
    version_id: str
    doc_id: str
    kb_id: str
    chunk_index: int
    clause_code: str
    section_path: str
    heading: str
    content: str
    parent_content: str
    line_start: int
    line_end: int
    vector: np.ndarray
    embedding_backend: str
    doc_title: str
    policy_code: str
    version_label: str
    effective_from: str | None
    effective_to: str | None
    date_basis: str


@dataclass(frozen=True)
class PolicyRuleRow:
    rule_id: str
    version_id: str
    doc_id: str
    kb_id: str
    chunk_id: str
    rule_type: str
    clause_code: str
    section_path: str
    subject: str
    metric_name: str
    unit: str
    operator: str
    threshold_value: float | None
    true_outcome: str
    false_outcome: str
    checklist_items: list[str]
    topic_keywords: list[str]
    source_excerpt: str
    confirmed: bool
    doc_title: str
    policy_code: str
    version_label: str
    effective_from: str | None
    effective_to: str | None
    date_basis: str


class DocumentRepository:
    def __init__(self, db: Database):
        self.db = db

    def upsert_document(
        self,
        *,
        kb_id: str,
        policy_code: str,
        title: str,
        category: str,
        date_basis: str,
    ) -> str:
        """在同一知识库内按 policy_code 获取或创建逻辑文档。"""

        now = utc_now_iso()
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT doc_id FROM documents WHERE kb_id = ? AND policy_code = ?",
                (kb_id, policy_code),
            ).fetchone()
            if row:
                conn.execute(
                    """
                    UPDATE documents
                    SET title = ?, category = ?, date_basis = ?, updated_at = ?
                    WHERE doc_id = ?
                    """,
                    (title, category, date_basis, now, row["doc_id"]),
                )
                return row["doc_id"]
            doc_id = f"doc_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO documents (
                    doc_id, kb_id, policy_code, title, category,
                    date_basis, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc_id,
                    kb_id,
                    policy_code,
                    title,
                    category,
                    date_basis,
                    now,
                    now,
                ),
            )
            return doc_id

    def find_ready_version_by_sha(
        self, *, kb_id: str, content_sha256: str
    ) -> dict | None:
        """仅在目标知识库内检查重复内容，防止跨空间探测泄露。"""

        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT v.*, d.policy_code, d.title, d.category, d.date_basis
                FROM document_versions v
                JOIN documents d ON d.doc_id = v.doc_id
                WHERE v.kb_id = ? AND v.content_sha256 = ? AND v.index_status = 'ready'
                """,
                (kb_id, content_sha256),
            ).fetchone()
        return dict(row) if row else None

    def create_version_and_job(
        self,
        *,
        version_id: str,
        doc_id: str,
        kb_id: str,
        version_label: str,
        filename: str,
        file_format: str,
        file_size: int,
        content_sha256: str,
        save_path: str,
        effective_from: str | None,
        effective_to: str | None,
        uploaded_by: str,
    ) -> str:
        now = utc_now_iso()
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO document_versions (
                    version_id, doc_id, kb_id, version_label, filename,
                    file_format, file_size, content_sha256, save_path,
                    effective_from, effective_to, index_status, error_message,
                    chunk_count, rule_count, attempt_count, uploaded_by,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', NULL, 0, 0, 1, ?, ?, ?)
                """,
                (
                    version_id,
                    doc_id,
                    kb_id,
                    version_label,
                    filename,
                    file_format,
                    file_size,
                    content_sha256,
                    save_path,
                    effective_from,
                    effective_to,
                    uploaded_by,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO ingestion_jobs (
                    job_id, version_id, kb_id, attempt, stage, status,
                    error_message, triggered_by, started_at, finished_at
                ) VALUES (?, ?, ?, 1, 'queued', 'running', NULL, ?, ?, NULL)
                """,
                (job_id, version_id, kb_id, uploaded_by, now),
            )
        return job_id

    def start_retry_job(
        self,
        *,
        version_id: str,
        kb_id: str,
        triggered_by: str,
        new_save_path: str | None = None,
        new_sha256: str | None = None,
        new_file_size: int | None = None,
        new_filename: str | None = None,
        effective_from: str | None = None,
        effective_to: str | None = None,
        version_label: str | None = None,
    ) -> tuple[str, int]:
        """开启一次新的重试任务，递增 attempt_count 并重置处理状态。"""

        now = utc_now_iso()
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT attempt_count FROM document_versions WHERE version_id = ?",
                (version_id,),
            ).fetchone()
            attempt = int(row["attempt_count"]) + 1 if row else 1
            updates = [
                "index_status = 'parsing'",
                "error_message = NULL",
                "attempt_count = ?",
                "updated_at = ?",
            ]
            params: list = [attempt, now]
            if new_save_path is not None:
                updates.append("save_path = ?")
                params.append(new_save_path)
            if new_sha256 is not None:
                updates.append("content_sha256 = ?")
                params.append(new_sha256)
            if new_file_size is not None:
                updates.append("file_size = ?")
                params.append(new_file_size)
            if new_filename is not None:
                updates.append("filename = ?")
                params.append(new_filename)
            if effective_from is not None:
                updates.append("effective_from = ?")
                params.append(effective_from or None)
            if effective_to is not None:
                updates.append("effective_to = ?")
                params.append(effective_to or None)
            if version_label is not None:
                updates.append("version_label = ?")
                params.append(version_label)
            params.append(version_id)
            conn.execute(
                f"UPDATE document_versions SET {', '.join(updates)} WHERE version_id = ?",
                params,
            )
            conn.execute(
                """
                INSERT INTO ingestion_jobs (
                    job_id, version_id, kb_id, attempt, stage, status,
                    error_message, triggered_by, started_at, finished_at
                ) VALUES (?, ?, ?, ?, 'parsing', 'running', NULL, ?, ?, NULL)
                """,
                (job_id, version_id, kb_id, attempt, triggered_by, now),
            )
        return job_id, attempt

    def update_job_stage(
        self, *, job_id: str, version_id: str, stage: str, index_status: str
    ) -> None:
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE ingestion_jobs SET stage = ? WHERE job_id = ?",
                (stage, job_id),
            )
            conn.execute(
                """
                UPDATE document_versions
                SET index_status = ?, updated_at = ?
                WHERE version_id = ?
                """,
                (index_status, now, version_id),
            )

    def complete_version_atomic(
        self,
        *,
        version_id: str,
        doc_id: str,
        kb_id: str,
        job_id: str,
        policy_code: str,
        title: str,
        category: str,
        date_basis: str,
        version_label: str,
        effective_from: str | None,
        effective_to: str | None,
        chunks: list[dict],
        rules: list[dict],
    ) -> None:
        """在单个 SQLite 事务中原子替换分块、向量与规则，并切换为 ready。

        若触发同库重复 SHA 约束或任何写入异常，事务自动回滚，绝不残留半成品索引。
        """

        now = utc_now_iso()
        with self.db.connect() as conn:
            # 更新逻辑文档标题/文号（若不同文档已占同 policy_code，重新挂接到目标 doc_id）
            existing_doc = conn.execute(
                "SELECT doc_id FROM documents WHERE kb_id = ? AND policy_code = ?",
                (kb_id, policy_code),
            ).fetchone()
            target_doc_id = doc_id
            if existing_doc and existing_doc["doc_id"] != doc_id:
                target_doc_id = existing_doc["doc_id"]
                conn.execute(
                    "UPDATE document_versions SET doc_id = ? WHERE version_id = ?",
                    (target_doc_id, version_id),
                )
                # 若原先占位 doc_id 无任何版本引用则顺带清理
                remaining = conn.execute(
                    "SELECT COUNT(*) AS c FROM document_versions WHERE doc_id = ?",
                    (doc_id,),
                ).fetchone()["c"]
                if remaining == 0:
                    conn.execute(
                        "DELETE FROM documents WHERE doc_id = ?", (doc_id,)
                    )
            conn.execute(
                """
                UPDATE documents
                SET policy_code = ?, title = ?, category = ?, date_basis = ?, updated_at = ?
                WHERE doc_id = ?
                """,
                (policy_code, title, category, date_basis, now, target_doc_id),
            )

            # 清理该版本历史遗留分块与规则（保障重试幂等）
            conn.execute(
                "DELETE FROM policy_rules WHERE version_id = ?", (version_id,)
            )
            conn.execute(
                "DELETE FROM chunks WHERE version_id = ?", (version_id,)
            )

            for chunk in chunks:
                vector_bytes = np.asarray(
                    chunk["vector"], dtype=np.float32
                ).tobytes()
                conn.execute(
                    """
                    INSERT INTO chunks (
                        chunk_id, version_id, doc_id, kb_id, chunk_index,
                        clause_code, section_path, heading, content,
                        parent_content, line_start, line_end,
                        vector_blob, embedding_backend
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk["chunk_id"],
                        version_id,
                        target_doc_id,
                        kb_id,
                        chunk["chunk_index"],
                        chunk["clause_code"],
                        chunk["section_path"],
                        chunk["heading"],
                        chunk["content"],
                        chunk["parent_content"],
                        chunk["line_start"],
                        chunk["line_end"],
                        sqlite3.Binary(vector_bytes),
                        chunk["embedding_backend"],
                    ),
                )

            for rule in rules:
                conn.execute(
                    """
                    INSERT INTO policy_rules (
                        rule_id, version_id, doc_id, kb_id, chunk_id,
                        rule_type, clause_code, section_path, subject,
                        metric_name, unit, operator, threshold_value,
                        true_outcome, false_outcome, checklist_items_json,
                        topic_keywords_json, source_excerpt, confirmed
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rule["rule_id"],
                        version_id,
                        target_doc_id,
                        kb_id,
                        rule["chunk_id"],
                        rule["rule_type"],
                        rule["clause_code"],
                        rule["section_path"],
                        rule["subject"],
                        rule["metric_name"],
                        rule["unit"],
                        rule["operator"],
                        rule["threshold_value"],
                        rule["true_outcome"],
                        rule["false_outcome"],
                        json.dumps(
                            rule["checklist_items"], ensure_ascii=False
                        ),
                        json.dumps(rule["topic_keywords"], ensure_ascii=False),
                        rule["source_excerpt"],
                        1 if rule.get("confirmed", True) else 0,
                    ),
                )

            conn.execute(
                """
                UPDATE document_versions
                SET version_label = ?,
                    effective_from = ?,
                    effective_to = ?,
                    index_status = 'ready',
                    error_message = NULL,
                    chunk_count = ?,
                    rule_count = ?,
                    updated_at = ?
                WHERE version_id = ?
                """,
                (
                    version_label,
                    effective_from,
                    effective_to,
                    len(chunks),
                    len(rules),
                    now,
                    version_id,
                ),
            )
            conn.execute(
                """
                UPDATE ingestion_jobs
                SET stage = 'completed', status = 'completed',
                    error_message = NULL, finished_at = ?
                WHERE job_id = ?
                """,
                (now, job_id),
            )

    def fail_version(
        self,
        *,
        version_id: str,
        job_id: str,
        error_message: str,
        effective_from: str | None = None,
        effective_to: str | None = None,
    ) -> None:
        """记录解析或索引失败状态并清除半成品分块，不将失败版本标为可用。"""

        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "DELETE FROM policy_rules WHERE version_id = ?", (version_id,)
            )
            conn.execute(
                "DELETE FROM chunks WHERE version_id = ?", (version_id,)
            )
            conn.execute(
                """
                UPDATE document_versions
                SET index_status = 'failed',
                    error_message = ?,
                    chunk_count = 0,
                    rule_count = 0,
                    effective_from = COALESCE(?, effective_from),
                    effective_to = COALESCE(?, effective_to),
                    updated_at = ?
                WHERE version_id = ?
                """,
                (
                    error_message,
                    effective_from,
                    effective_to,
                    now,
                    version_id,
                ),
            )
            conn.execute(
                """
                UPDATE ingestion_jobs
                SET stage = 'failed', status = 'failed',
                    error_message = ?, finished_at = ?
                WHERE job_id = ?
                """,
                (error_message, now, job_id),
            )

    def get_version(self, version_id: str) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT v.*, d.policy_code, d.title, d.category, d.date_basis
                FROM document_versions v
                JOIN documents d ON d.doc_id = v.doc_id
                WHERE v.version_id = ? AND v.index_status != 'deleted'
                """,
                (version_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_versions_for_kb(self, kb_id: str) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT v.*, d.policy_code, d.title, d.category, d.date_basis
                FROM document_versions v
                JOIN documents d ON d.doc_id = v.doc_id
                WHERE v.kb_id = ? AND v.index_status != 'deleted'
                ORDER BY d.policy_code ASC, v.effective_from DESC, v.created_at DESC
                """,
                (kb_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_versions_for_kbs(self, kb_ids: Sequence[str]) -> list[dict]:
        if not kb_ids:
            return []
        placeholders = ",".join("?" for _ in kb_ids)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT v.*, d.policy_code, d.title, d.category, d.date_basis
                FROM document_versions v
                JOIN documents d ON d.doc_id = v.doc_id
                WHERE v.kb_id IN ({placeholders}) AND v.index_status != 'deleted'
                ORDER BY d.policy_code ASC, v.effective_from ASC, v.created_at ASC
                """,
                list(kb_ids),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_jobs_for_version(self, version_id: str) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT j.*, u.display_name AS triggered_by_name
                FROM ingestion_jobs j
                LEFT JOIN users u ON u.user_id = j.triggered_by
                WHERE j.version_id = ?
                ORDER BY j.attempt DESC
                """,
                (version_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_version(self, version_id: str) -> dict | None:
        """删除版本及其分块与规则（CASCADE 自动清理），返回原记录以清理磁盘文件。"""

        existing = self.get_version(version_id)
        if not existing:
            return None
        with self.db.connect() as conn:
            conn.execute(
                "DELETE FROM document_versions WHERE version_id = ?",
                (version_id,),
            )
            remaining = conn.execute(
                "SELECT COUNT(*) AS c FROM document_versions WHERE doc_id = ?",
                (existing["doc_id"],),
            ).fetchone()["c"]
            if remaining == 0:
                conn.execute(
                    "DELETE FROM documents WHERE doc_id = ?",
                    (existing["doc_id"],),
                )
        return existing

    def get_chunks_by_version_ids(
        self, version_ids: Sequence[str]
    ) -> list[ChunkRow]:
        """仅加载授权且生效版本的分块，从查询源头隔绝越权内容。"""

        if not version_ids:
            return []
        placeholders = ",".join("?" for _ in version_ids)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    c.*,
                    d.title AS doc_title,
                    d.policy_code,
                    d.date_basis,
                    v.version_label,
                    v.effective_from,
                    v.effective_to
                FROM chunks c
                JOIN document_versions v ON v.version_id = c.version_id
                JOIN documents d ON d.doc_id = c.doc_id
                WHERE c.version_id IN ({placeholders})
                  AND v.index_status = 'ready'
                ORDER BY c.version_id ASC, c.chunk_index ASC
                """,
                list(version_ids),
            ).fetchall()
        return [
            ChunkRow(
                chunk_id=r["chunk_id"],
                version_id=r["version_id"],
                doc_id=r["doc_id"],
                kb_id=r["kb_id"],
                chunk_index=r["chunk_index"],
                clause_code=r["clause_code"],
                section_path=r["section_path"],
                heading=r["heading"],
                content=r["content"],
                parent_content=r["parent_content"],
                line_start=r["line_start"],
                line_end=r["line_end"],
                vector=np.frombuffer(r["vector_blob"], dtype=np.float32).copy(),
                embedding_backend=r["embedding_backend"],
                doc_title=r["doc_title"],
                policy_code=r["policy_code"],
                version_label=r["version_label"],
                effective_from=r["effective_from"],
                effective_to=r["effective_to"],
                date_basis=r["date_basis"],
            )
            for r in rows
        ]

    def get_chunk_with_meta(self, chunk_id: str) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    c.chunk_id, c.version_id, c.doc_id, c.kb_id, c.chunk_index,
                    c.clause_code, c.section_path, c.heading, c.content,
                    c.parent_content, c.line_start, c.line_end,
                    d.title AS doc_title, d.policy_code, d.date_basis,
                    v.version_label, v.effective_from, v.effective_to,
                    v.index_status, v.filename, v.save_path,
                    kb.name AS kb_name
                FROM chunks c
                JOIN document_versions v ON v.version_id = c.version_id
                JOIN documents d ON d.doc_id = c.doc_id
                JOIN knowledge_bases kb ON kb.kb_id = c.kb_id
                WHERE c.chunk_id = ?
                """,
                (chunk_id,),
            ).fetchone()
        return dict(row) if row else None

    def get_rules_by_version_ids(
        self, version_ids: Sequence[str], *, confirmed_only: bool = True
    ) -> list[PolicyRuleRow]:
        if not version_ids:
            return []
        placeholders = ",".join("?" for _ in version_ids)
        confirmed_clause = "AND r.confirmed = 1" if confirmed_only else ""
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    r.*,
                    d.title AS doc_title,
                    d.policy_code,
                    d.date_basis,
                    v.version_label,
                    v.effective_from,
                    v.effective_to
                FROM policy_rules r
                JOIN document_versions v ON v.version_id = r.version_id
                JOIN documents d ON d.doc_id = r.doc_id
                WHERE r.version_id IN ({placeholders})
                  AND v.index_status = 'ready'
                  {confirmed_clause}
                ORDER BY r.version_id ASC, r.rule_id ASC
                """,
                list(version_ids),
            ).fetchall()
        return [
            PolicyRuleRow(
                rule_id=r["rule_id"],
                version_id=r["version_id"],
                doc_id=r["doc_id"],
                kb_id=r["kb_id"],
                chunk_id=r["chunk_id"],
                rule_type=r["rule_type"],
                clause_code=r["clause_code"],
                section_path=r["section_path"],
                subject=r["subject"],
                metric_name=r["metric_name"],
                unit=r["unit"],
                operator=r["operator"],
                threshold_value=r["threshold_value"],
                true_outcome=r["true_outcome"],
                false_outcome=r["false_outcome"],
                checklist_items=json.loads(r["checklist_items_json"] or "[]"),
                topic_keywords=json.loads(r["topic_keywords_json"] or "[]"),
                source_excerpt=r["source_excerpt"],
                confirmed=bool(r["confirmed"]),
                doc_title=r["doc_title"],
                policy_code=r["policy_code"],
                version_label=r["version_label"],
                effective_from=r["effective_from"],
                effective_to=r["effective_to"],
                date_basis=r["date_basis"],
            )
            for r in rows
        ]

    def set_rule_confirmed(self, *, rule_id: str, confirmed: bool) -> dict | None:
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE policy_rules SET confirmed = ? WHERE rule_id = ?",
                (1 if confirmed else 0, rule_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM policy_rules WHERE rule_id = ?", (rule_id,)
            ).fetchone()
        return dict(row) if row else None
