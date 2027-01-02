"""文档、版本、处理任务、分块向量、标签与提取规则仓储。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections import OrderedDict
from dataclasses import dataclass
import threading
from typing import Sequence

import jieba
import numpy as np

from backend.storage.db import Database, utc_now_iso


class StaleTaskError(RuntimeError):
    """当前处理任务已被更新的重试或替换任务取代，拒绝回写覆盖新版本。"""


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


def normalize_tags(tags: Sequence[str] | None) -> list[str]:
    if not tags:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        t = str(raw).strip()
        if not t or len(t) > 32:
            continue
        key = t.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(t)
    return cleaned[:20]


def format_location_label(
    *,
    location_unit: str,
    clause_code: str,
    line_start: int,
    line_end: int,
    page_number: int | None,
    paragraph_start: int | None,
    paragraph_end: int | None,
) -> str:
    if location_unit == "page" and page_number is not None:
        return f"第 {page_number} 页"
    if location_unit == "paragraph" and paragraph_start is not None:
        if paragraph_end and paragraph_end != paragraph_start:
            return f"第 {paragraph_start}-{paragraph_end} 段"
        return f"第 {paragraph_start} 段"
    if clause_code:
        return f"{clause_code}（第 {line_start}-{line_end} 行）"
    return f"第 {line_start}-{line_end} 行"


class _ScopedChunkList(list):
    """兼容 list[ChunkRow] 的授权分块列表，附带按 version_id 预分组视图；若被原地修改则自动撤销预分组标记。"""

    def __init__(
        self,
        chunks: Sequence[ChunkRow],
        version_groups: tuple[tuple[str, tuple[ChunkRow, ...]], ...] | None = None,
    ):
        super().__init__(chunks)
        self.version_groups = version_groups

    def sort(self, *args: Any, **kwargs: Any) -> None:  # type: ignore[override]
        self.version_groups = None
        super().sort(*args, **kwargs)

    def reverse(self) -> None:
        self.version_groups = None
        super().reverse()

    def append(self, item: Any) -> None:
        self.version_groups = None
        super().append(item)

    def extend(self, items: Any) -> None:
        self.version_groups = None
        super().extend(items)

    def clear(self) -> None:
        self.version_groups = None
        super().clear()


class DocumentRepository:
    def __init__(self, db: Database):
        self.db = db
        self._chunk_cache_lock = threading.RLock()
        # 按 version_id 与 kb_id 独立跟踪 epoch，写入单份文档不失效未变版本与其他知识库
        self._version_chunks_cache: OrderedDict[str, tuple[int, tuple[ChunkRow, ...]]] = OrderedDict()
        self._kb_versions_cache: OrderedDict[str, tuple[int, tuple[dict, ...]]] = OrderedDict()
        self._scoped_chunks_cache: OrderedDict[
            tuple[tuple[str, int], ...],
            tuple[tuple[ChunkRow, ...], tuple[tuple[str, tuple[ChunkRow, ...]], ...]],
        ] = OrderedDict()
        self.has_fts5: bool = False
        self._ensure_cache_epoch_triggers()
        self._ensure_fts5_support()

    @staticmethod
    def _chunked(items: Sequence[str], size: int = 900) -> list[list[str]]:
        return [list(items[i : i + size]) for i in range(0, len(items), size)]

    def _read_version_epochs(self, version_ids: Sequence[str]) -> dict[str, int]:
        if not version_ids:
            return {}
        epochs: dict[str, int] = {vid: 0 for vid in version_ids}
        with self.db.connect() as conn:
            for batch in self._chunked(version_ids):
                placeholders = ",".join("?" for _ in batch)
                rows = conn.execute(
                    f"SELECT version_id, epoch FROM version_cache_epochs WHERE version_id IN ({placeholders})",
                    batch,
                ).fetchall()
                for r in rows:
                    epochs[r["version_id"]] = int(r["epoch"])
        return epochs

    def _read_kb_epochs(self, kb_ids: Sequence[str]) -> dict[str, int]:
        if not kb_ids:
            return {}
        epochs: dict[str, int] = {kid: 0 for kid in kb_ids}
        with self.db.connect() as conn:
            for batch in self._chunked(kb_ids):
                placeholders = ",".join("?" for _ in batch)
                rows = conn.execute(
                    f"SELECT kb_id, epoch FROM kb_cache_epochs WHERE kb_id IN ({placeholders})",
                    batch,
                ).fetchall()
                for r in rows:
                    epochs[r["kb_id"]] = int(r["epoch"])
        return epochs

    def _ensure_cache_epoch_triggers(self) -> None:
        """建立按 version_id 与 kb_id 细粒度失效的触发器（兼容 ORM 与直接 SQL 写入）。"""
        with self.db.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS version_cache_epochs (
                    version_id TEXT PRIMARY KEY,
                    epoch INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS kb_cache_epochs (
                    kb_id TEXT PRIMARY KEY,
                    epoch INTEGER NOT NULL DEFAULT 1
                );

                CREATE TRIGGER IF NOT EXISTS trg_v_chunks_ins
                AFTER INSERT ON chunks BEGIN
                    UPDATE version_cache_epochs SET epoch = epoch + 1 WHERE version_id = NEW.version_id;
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch) VALUES (NEW.version_id, 2);
                END;
                CREATE TRIGGER IF NOT EXISTS trg_v_chunks_upd
                AFTER UPDATE ON chunks BEGIN
                    UPDATE version_cache_epochs SET epoch = epoch + 1 WHERE version_id IN (OLD.version_id, NEW.version_id);
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch) VALUES (OLD.version_id, 2);
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch) VALUES (NEW.version_id, 2);
                END;
                CREATE TRIGGER IF NOT EXISTS trg_v_chunks_del
                AFTER DELETE ON chunks BEGIN
                    UPDATE version_cache_epochs SET epoch = epoch + 1 WHERE version_id = OLD.version_id;
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch) VALUES (OLD.version_id, 2);
                END;

                CREATE TRIGGER IF NOT EXISTS trg_v_docver_ins
                AFTER INSERT ON document_versions BEGIN
                    UPDATE version_cache_epochs SET epoch = epoch + 1 WHERE version_id = NEW.version_id;
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch) VALUES (NEW.version_id, 2);
                    UPDATE kb_cache_epochs SET epoch = epoch + 1 WHERE kb_id = NEW.kb_id;
                    INSERT OR IGNORE INTO kb_cache_epochs (kb_id, epoch) VALUES (NEW.kb_id, 2);
                END;
                CREATE TRIGGER IF NOT EXISTS trg_v_docver_upd
                AFTER UPDATE ON document_versions BEGIN
                    UPDATE version_cache_epochs SET epoch = epoch + 1 WHERE version_id IN (OLD.version_id, NEW.version_id);
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch) VALUES (OLD.version_id, 2);
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch) VALUES (NEW.version_id, 2);
                    UPDATE kb_cache_epochs SET epoch = epoch + 1 WHERE kb_id IN (OLD.kb_id, NEW.kb_id);
                    INSERT OR IGNORE INTO kb_cache_epochs (kb_id, epoch) VALUES (OLD.kb_id, 2);
                    INSERT OR IGNORE INTO kb_cache_epochs (kb_id, epoch) VALUES (NEW.kb_id, 2);
                END;
                CREATE TRIGGER IF NOT EXISTS trg_v_docver_del
                AFTER DELETE ON document_versions BEGIN
                    UPDATE version_cache_epochs SET epoch = epoch + 1 WHERE version_id = OLD.version_id;
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch) VALUES (OLD.version_id, 2);
                    UPDATE kb_cache_epochs SET epoch = epoch + 1 WHERE kb_id = OLD.kb_id;
                    INSERT OR IGNORE INTO kb_cache_epochs (kb_id, epoch) VALUES (OLD.kb_id, 2);
                END;

                CREATE TRIGGER IF NOT EXISTS trg_v_docs_ins
                AFTER INSERT ON documents BEGIN
                    UPDATE kb_cache_epochs SET epoch = epoch + 1 WHERE kb_id = NEW.kb_id;
                    INSERT OR IGNORE INTO kb_cache_epochs (kb_id, epoch) VALUES (NEW.kb_id, 2);
                END;
                CREATE TRIGGER IF NOT EXISTS trg_v_docs_upd
                AFTER UPDATE ON documents BEGIN
                    UPDATE kb_cache_epochs SET epoch = epoch + 1 WHERE kb_id IN (OLD.kb_id, NEW.kb_id);
                    INSERT OR IGNORE INTO kb_cache_epochs (kb_id, epoch) VALUES (OLD.kb_id, 2);
                    INSERT OR IGNORE INTO kb_cache_epochs (kb_id, epoch) VALUES (NEW.kb_id, 2);
                    UPDATE version_cache_epochs SET epoch = epoch + 1
                    WHERE version_id IN (SELECT version_id FROM document_versions WHERE doc_id = NEW.doc_id);
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch)
                    SELECT version_id, 2 FROM document_versions WHERE doc_id = NEW.doc_id;
                END;
                CREATE TRIGGER IF NOT EXISTS trg_v_docs_del
                AFTER DELETE ON documents BEGIN
                    UPDATE kb_cache_epochs SET epoch = epoch + 1 WHERE kb_id = OLD.kb_id;
                    INSERT OR IGNORE INTO kb_cache_epochs (kb_id, epoch) VALUES (OLD.kb_id, 2);
                    UPDATE version_cache_epochs SET epoch = epoch + 1
                    WHERE version_id IN (SELECT version_id FROM document_versions WHERE doc_id = OLD.doc_id);
                    INSERT OR IGNORE INTO version_cache_epochs (version_id, epoch)
                    SELECT version_id, 2 FROM document_versions WHERE doc_id = OLD.doc_id;
                END;
                """
            )

    def _ensure_fts5_support(self) -> None:
        """探测并按需初始化 FTS5 旁路对照表；环境不支持 FTS5 时自动回退，不阻断启动。"""
        try:
            with self.db.connect() as conn:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                        chunk_id UNINDEXED,
                        version_id UNINDEXED,
                        kb_id UNINDEXED,
                        tokens,
                        tokenize='unicode61'
                    )
                    """
                )
            self.has_fts5 = True
        except sqlite3.OperationalError:
            self.has_fts5 = False

    def sync_fts5_for_versions(self, version_ids: Sequence[str] | None = None) -> int:
        """同步或回填指定版本（或全部就绪版本）的 FTS5 旁路分词表，保留精确编码与中文分词。"""
        if not self.has_fts5:
            return 0
        from backend.retrieval.hybrid_retriever import tokenize_for_bm25

        with self.db.connect() as conn:
            if version_ids is None:
                conn.execute("DELETE FROM chunks_fts")
                rows = conn.execute(
                    """
                    SELECT c.chunk_id, c.version_id, c.kb_id, c.section_path, c.clause_code, c.content,
                           d.policy_code, d.title AS doc_title
                    FROM chunks c
                    JOIN document_versions v ON v.version_id = c.version_id
                    JOIN documents d ON d.doc_id = c.doc_id
                    WHERE v.index_status = 'ready' AND v.is_active = 1
                    """
                ).fetchall()
            else:
                vids = list(dict.fromkeys(version_ids))
                if not vids:
                    return 0
                rows = []
                for batch in self._chunked(vids):
                    ph = ",".join("?" for _ in batch)
                    conn.execute(f"DELETE FROM chunks_fts WHERE version_id IN ({ph})", batch)
                    rows.extend(
                        conn.execute(
                            f"""
                            SELECT c.chunk_id, c.version_id, c.kb_id, c.section_path, c.clause_code, c.content,
                                   d.policy_code, d.title AS doc_title
                            FROM chunks c
                            JOIN document_versions v ON v.version_id = c.version_id
                            JOIN documents d ON d.doc_id = c.doc_id
                            WHERE c.version_id IN ({ph}) AND v.index_status = 'ready'
                            """,
                            batch,
                        ).fetchall()
                    )
            if rows:
                payload = []
                for r in rows:
                    raw = f"{r['policy_code']} {r['doc_title']} {r['section_path']} {r['clause_code']} {r['content']}"
                    tok_str = " ".join(tokenize_for_bm25(raw))
                    payload.append((r["chunk_id"], r["version_id"], r["kb_id"], tok_str))
                conn.executemany(
                    "INSERT INTO chunks_fts (chunk_id, version_id, kb_id, tokens) VALUES (?, ?, ?, ?)",
                    payload,
                )
            return len(rows)

    def search_fts5_chunk_ids(
        self, query_tokens: Sequence[str], version_ids: Sequence[str], limit: int = 80
    ) -> set[str]:
        """在严格授权 version_id 白名单内执行 FTS5 候选召回（先过滤后截断，绝不越权）。"""
        if not self.has_fts5 or not query_tokens or not version_ids:
            return set()
        safe_terms = [
            '"' + t.replace('"', "") + '"'
            for t in dict.fromkeys(query_tokens)
            if t.strip()
        ][:24]
        if not safe_terms:
            return set()
        match_expr = " OR ".join(safe_terms)
        out: set[str] = set()
        with self.db.connect() as conn:
            for batch in self._chunked(list(dict.fromkeys(version_ids))):
                ph = ",".join("?" for _ in batch)
                try:
                    rows = conn.execute(
                        f"""
                        SELECT chunk_id FROM chunks_fts
                        WHERE chunks_fts MATCH ? AND version_id IN ({ph})
                        ORDER BY bm25(chunks_fts) ASC
                        LIMIT ?
                        """,
                        [match_expr, *batch, max(10, int(limit))],
                    ).fetchall()
                    for r in rows:
                        out.add(r["chunk_id"])
                except sqlite3.OperationalError:
                    continue
        return out

    @staticmethod
    def _enrich_version_dict(row: sqlite3.Row) -> dict:
        data = dict(row)
        raw_tags = data.pop("tags_json", "[]")
        data["tags"] = [] if not raw_tags or raw_tags == "[]" else json.loads(raw_tags)
        raw_meta = data.pop("source_meta_json", "{}")
        data["source_meta"] = (
            {} if not raw_meta or raw_meta == "{}" else json.loads(raw_meta)
        )
        data["is_active"] = bool(data.get("is_active", 1))
        data["has_explicit_policy_code"] = bool(
            data.get("has_explicit_policy_code", 0)
        )
        return data

    def upsert_document(
        self,
        *,
        kb_id: str,
        policy_code: str,
        title: str,
        category: str,
        date_basis: str,
        tags: Sequence[str] | None = None,
        has_explicit_policy_code: bool = False,
        summary: str = "",
    ) -> str:
        """在同一知识库内按稳定身份（policy_code）获取或创建逻辑文档。"""

        now = utc_now_iso()
        norm_tags = normalize_tags(tags)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT doc_id, tags_json FROM documents WHERE kb_id = ? AND policy_code = ?",
                (kb_id, policy_code),
            ).fetchone()
            if row:
                existing_tags = json.loads(row["tags_json"] or "[]")
                merged_tags = (
                    normalize_tags([*existing_tags, *norm_tags])
                    if norm_tags
                    else existing_tags
                )
                conn.execute(
                    """
                    UPDATE documents
                    SET title = ?, category = ?, date_basis = ?,
                        tags_json = ?,
                        has_explicit_policy_code = CASE WHEN ? = 1 THEN 1 ELSE has_explicit_policy_code END,
                        summary = CASE WHEN ? != '' THEN ? ELSE summary END,
                        updated_at = ?
                    WHERE doc_id = ?
                    """,
                    (
                        title,
                        category,
                        date_basis,
                        json.dumps(merged_tags, ensure_ascii=False),
                        1 if has_explicit_policy_code else 0,
                        summary,
                        summary,
                        now,
                        row["doc_id"],
                    ),
                )
                return row["doc_id"]
            doc_id = f"doc_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO documents (
                    doc_id, kb_id, policy_code, title, category,
                    date_basis, tags_json, has_explicit_policy_code, summary,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc_id,
                    kb_id,
                    policy_code,
                    title,
                    category,
                    date_basis,
                    json.dumps(norm_tags, ensure_ascii=False),
                    1 if has_explicit_policy_code else 0,
                    summary,
                    now,
                    now,
                ),
            )
            return doc_id

    def get_document(self, doc_id: str) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
            if not row:
                return None
            doc = dict(row)
            doc["tags"] = json.loads(doc.pop("tags_json", "[]") or "[]")
            doc["has_explicit_policy_code"] = bool(
                doc.get("has_explicit_policy_code", 0)
            )
            active_ver = conn.execute(
                """
                SELECT version_id, version_label, filename, index_status, updated_at
                FROM document_versions
                WHERE doc_id = ? AND index_status = 'ready' AND is_active = 1
                ORDER BY created_at DESC LIMIT 1
                """,
                (doc_id,),
            ).fetchone()
            doc["active_ready_version"] = dict(active_ver) if active_ver else None
        return doc

    def update_document_tags(
        self, *, doc_id: str, tags: Sequence[str]
    ) -> list[str]:
        norm = normalize_tags(tags)
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE documents SET tags_json = ?, updated_at = ? WHERE doc_id = ?",
                (json.dumps(norm, ensure_ascii=False), now, doc_id),
            )
        return norm

    def list_tags_for_kb(self, kb_id: str) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT d.tags_json
                FROM documents d
                WHERE d.kb_id = ?
                  AND EXISTS (
                      SELECT 1 FROM document_versions dv
                      WHERE dv.doc_id = d.doc_id AND dv.index_status != 'deleted'
                  )
                """,
                (kb_id,),
            ).fetchall()
        counts: dict[str, int] = {}
        for r in rows:
            for tag in json.loads(r["tags_json"] or "[]"):
                counts[tag] = counts.get(tag, 0) + 1
        return [
            {"tag": tag, "count": cnt}
            for tag, cnt in sorted(counts.items(), key=lambda x: (-x[1], x[0]))
        ]

    def find_ready_version_by_sha(
        self,
        *,
        kb_id: str,
        content_sha256: str,
        exclude_doc_id: str | None = None,
    ) -> dict | None:
        """仅在目标知识库的活跃就绪版本内检查重复内容，防止跨空间探测泄露。"""

        with self.db.connect() as conn:
            if exclude_doc_id:
                row = conn.execute(
                    """
                    SELECT v.*, d.policy_code, d.title, d.category, d.date_basis,
                           d.tags_json, d.has_explicit_policy_code, d.summary
                    FROM document_versions v
                    JOIN documents d ON d.doc_id = v.doc_id
                    WHERE v.kb_id = ?
                      AND v.content_sha256 = ?
                      AND v.index_status = 'ready'
                      AND v.is_active = 1
                      AND v.doc_id != ?
                    """,
                    (kb_id, content_sha256, exclude_doc_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT v.*, d.policy_code, d.title, d.category, d.date_basis,
                           d.tags_json, d.has_explicit_policy_code, d.summary
                    FROM document_versions v
                    JOIN documents d ON d.doc_id = v.doc_id
                    WHERE v.kb_id = ?
                      AND v.content_sha256 = ?
                      AND v.index_status = 'ready'
                      AND v.is_active = 1
                    """,
                    (kb_id, content_sha256),
                ).fetchone()
        return self._enrich_version_dict(row) if row else None

    def next_revision_label(self, doc_id: str) -> str:
        with self.db.connect() as conn:
            cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM document_versions WHERE doc_id = ?",
                (doc_id,),
            ).fetchone()["c"]
        return f"v{int(cnt) + 1}.0"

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
        is_active: bool = True,
        location_unit: str = "line",
        source_origin: str = "upload",
        source_meta: dict | None = None,
    ) -> tuple[str, str]:
        """创建版本与首个处理任务，返回 ``(job_id, attempt_token)``。"""

        now = utc_now_iso()
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        attempt_token = f"att_{uuid.uuid4().hex[:12]}"
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO document_versions (
                    version_id, doc_id, kb_id, version_label, filename,
                    file_format, file_size, content_sha256, save_path,
                    effective_from, effective_to, index_status, error_message,
                    chunk_count, rule_count, attempt_count, uploaded_by,
                    is_active, location_unit, source_origin, source_meta_json,
                    attempt_token, superseded_by,
                    created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', NULL,
                    0, 0, 1, ?, ?, ?, ?, ?, ?, NULL, ?, ?
                )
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
                    1 if is_active else 0,
                    location_unit,
                    source_origin,
                    json.dumps(source_meta or {}, ensure_ascii=False),
                    attempt_token,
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
        return job_id, attempt_token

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
        new_file_format: str | None = None,
        effective_from: str | None = None,
        effective_to: str | None = None,
        version_label: str | None = None,
    ) -> tuple[str, int, str]:
        """开启新重试任务，刷新 attempt_token 以阻断任何迟到旧任务回写。"""

        now = utc_now_iso()
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        attempt_token = f"att_{uuid.uuid4().hex[:12]}"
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
                "attempt_token = ?",
                "updated_at = ?",
            ]
            params: list = [attempt, attempt_token, now]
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
            if new_file_format is not None:
                updates.append("file_format = ?")
                params.append(new_file_format)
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
        return job_id, attempt, attempt_token

    def update_job_stage(
        self,
        *,
        job_id: str,
        version_id: str,
        stage: str,
        index_status: str,
        attempt_token: str | None = None,
    ) -> None:
        now = utc_now_iso()
        with self.db.connect() as conn:
            if attempt_token is not None:
                cur = conn.execute(
                    """
                    UPDATE document_versions
                    SET index_status = ?, updated_at = ?
                    WHERE version_id = ? AND attempt_token = ?
                    """,
                    (index_status, now, version_id, attempt_token),
                )
                if cur.rowcount == 0:
                    raise StaleTaskError("该处理任务已被更新的重试任务取代")
            else:
                conn.execute(
                    """
                    UPDATE document_versions
                    SET index_status = ?, updated_at = ?
                    WHERE version_id = ?
                    """,
                    (index_status, now, version_id),
                )
            conn.execute(
                "UPDATE ingestion_jobs SET stage = ? WHERE job_id = ?",
                (stage, job_id),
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
        attempt_token: str | None = None,
        location_unit: str = "line",
        summary: str = "",
        has_explicit_policy_code: bool = False,
        supersede_previous: bool = False,
    ) -> None:
        """在单个 SQLite 事务中验证令牌、原子替换分块/向量/规则并按需替代旧版。"""

        now = utc_now_iso()
        with self.db.connect() as conn:
            if attempt_token is not None:
                ver_row = conn.execute(
                    "SELECT attempt_token FROM document_versions WHERE version_id = ?",
                    (version_id,),
                ).fetchone()
                if ver_row is None or ver_row["attempt_token"] != attempt_token:
                    raise StaleTaskError("任务已过时，已放弃回写以保护新版本")

            # 更新逻辑文档归属（仅对显式 policy_code 合并到目标逻辑文档）
            target_doc_id = doc_id
            if has_explicit_policy_code:
                existing_doc = conn.execute(
                    "SELECT doc_id FROM documents WHERE kb_id = ? AND policy_code = ?",
                    (kb_id, policy_code),
                ).fetchone()
                if existing_doc and existing_doc["doc_id"] != doc_id:
                    target_doc_id = existing_doc["doc_id"]
                    conn.execute(
                        "UPDATE document_versions SET doc_id = ? WHERE version_id = ?",
                        (target_doc_id, version_id),
                    )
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
                SET policy_code = ?, title = ?, category = ?, date_basis = ?,
                    has_explicit_policy_code = CASE WHEN ? = 1 THEN 1 ELSE has_explicit_policy_code END,
                    summary = CASE WHEN ? != '' THEN ? ELSE summary END,
                    updated_at = ?
                WHERE doc_id = ?
                """,
                (
                    policy_code,
                    title,
                    category,
                    date_basis,
                    1 if has_explicit_policy_code else 0,
                    summary,
                    summary,
                    now,
                    target_doc_id,
                ),
            )

            # 文档原地更新成功时，在同一事务内将同文档先前活跃版本标为历史已替代（保留可溯源）
            if supersede_previous:
                conn.execute(
                    """
                    UPDATE document_versions
                    SET is_active = 0, superseded_by = ?, updated_at = ?
                    WHERE doc_id = ? AND version_id != ? AND is_active = 1
                    """,
                    (version_id, now, target_doc_id, version_id),
                )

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
                        page_number, paragraph_start, paragraph_end,
                        vector_blob, embedding_backend
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        chunk.get("page_number"),
                        chunk.get("paragraph_start"),
                        chunk.get("paragraph_end"),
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

            where_clause = "WHERE version_id = ?"
            params: list = [
                version_label,
                effective_from,
                effective_to,
                location_unit,
                len(chunks),
                len(rules),
                now,
                version_id,
            ]
            if attempt_token is not None:
                where_clause += " AND attempt_token = ?"
                params.append(attempt_token)
            cur = conn.execute(
                f"""
                UPDATE document_versions
                SET version_label = ?,
                    effective_from = ?,
                    effective_to = ?,
                    location_unit = ?,
                    is_active = 1,
                    index_status = 'ready',
                    error_message = NULL,
                    chunk_count = ?,
                    rule_count = ?,
                    updated_at = ?
                {where_clause}
                """,
                params,
            )
            if cur.rowcount == 0:
                raise StaleTaskError("任务已过时，条件更新未命中")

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
        attempt_token: str | None = None,
        keep_inactive: bool = False,
    ) -> None:
        """记录失败状态并清除半成品分块；若已被新任务取代则不覆盖新状态。"""

        now = utc_now_iso()
        with self.db.connect() as conn:
            if attempt_token is not None:
                row = conn.execute(
                    "SELECT attempt_token FROM document_versions WHERE version_id = ?",
                    (version_id,),
                ).fetchone()
                if row is None or row["attempt_token"] != attempt_token:
                    conn.execute(
                        """
                        UPDATE ingestion_jobs
                        SET stage = 'failed', status = 'failed',
                            error_message = ?, finished_at = ?
                        WHERE job_id = ?
                        """,
                        (f"已忽略迟到失败：{error_message}", now, job_id),
                    )
                    return

            conn.execute(
                "DELETE FROM policy_rules WHERE version_id = ?", (version_id,)
            )
            conn.execute(
                "DELETE FROM chunks WHERE version_id = ?", (version_id,)
            )
            active_sql = ", is_active = 0" if keep_inactive else ""
            conn.execute(
                f"""
                UPDATE document_versions
                SET index_status = 'failed',
                    error_message = ?,
                    chunk_count = 0,
                    rule_count = 0,
                    effective_from = COALESCE(?, effective_from),
                    effective_to = COALESCE(?, effective_to),
                    updated_at = ?
                    {active_sql}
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
                SELECT v.*, d.policy_code, d.title, d.category, d.date_basis,
                       d.tags_json, d.has_explicit_policy_code, d.summary
                FROM document_versions v
                JOIN documents d ON d.doc_id = v.doc_id
                WHERE v.version_id = ? AND v.index_status != 'deleted'
                """,
                (version_id,),
            ).fetchone()
        return self._enrich_version_dict(row) if row else None

    def list_versions_for_document(self, doc_id: str) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT v.*, d.policy_code, d.title, d.category, d.date_basis,
                       d.tags_json, d.has_explicit_policy_code, d.summary
                FROM document_versions v
                JOIN documents d ON d.doc_id = v.doc_id
                WHERE v.doc_id = ? AND v.index_status != 'deleted'
                ORDER BY v.created_at DESC, v.rowid DESC
                """,
                (doc_id,),
            ).fetchall()
        return [self._enrich_version_dict(r) for r in rows]

    def list_versions_for_kb(
        self,
        kb_id: str,
        *,
        q: str | None = None,
        status: str | None = None,
        tag: str | None = None,
        sort: str = "updated_desc",
        include_superseded: bool = False,
    ) -> list[dict]:
        """支持按文件名/标题搜索、状态过滤、标签过滤与排序的知识库文档列表。"""

        active_filter = (
            ""
            if include_superseded
            else "AND (v.is_active = 1 OR v.index_status IN ('failed', 'queued', 'parsing', 'indexing'))"
        )
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT v.*, d.policy_code, d.title, d.category, d.date_basis,
                       d.tags_json, d.has_explicit_policy_code, d.summary,
                       (SELECT COUNT(*) FROM document_versions dv2
                        WHERE dv2.doc_id = v.doc_id AND dv2.index_status != 'deleted') AS revision_count,
                       (SELECT dv3.version_id FROM document_versions dv3
                        WHERE dv3.doc_id = v.doc_id AND dv3.index_status = 'ready' AND dv3.is_active = 1
                        ORDER BY dv3.created_at DESC LIMIT 1) AS active_ready_version_id,
                       (SELECT dv4.version_label FROM document_versions dv4
                        WHERE dv4.doc_id = v.doc_id AND dv4.index_status = 'ready' AND dv4.is_active = 1
                        ORDER BY dv4.created_at DESC LIMIT 1) AS active_ready_version_label
                FROM document_versions v
                JOIN documents d ON d.doc_id = v.doc_id
                WHERE v.kb_id = ? AND v.index_status != 'deleted' {active_filter}
                """,
                (kb_id,),
            ).fetchall()

        items = [self._enrich_version_dict(r) for r in rows]

        if status and status != "all":
            if status == "processing":
                items = [
                    it
                    for it in items
                    if it["index_status"] in {"queued", "parsing", "indexing"}
                ]
            else:
                items = [it for it in items if it["index_status"] == status]

        if tag and tag.strip():
            target_tag = tag.strip().casefold()
            items = [
                it
                for it in items
                if any(t.casefold() == target_tag for t in it["tags"])
            ]

        if q and q.strip():
            needle = q.strip().casefold()
            items = [
                it
                for it in items
                if needle in it["filename"].casefold()
                or needle in it["title"].casefold()
                or needle in it["policy_code"].casefold()
                or needle in (it.get("summary") or "").casefold()
                or any(needle in t.casefold() for t in it["tags"])
            ]

        if sort == "updated_asc":
            items.sort(key=lambda x: x["updated_at"])
        elif sort == "name_asc":
            items.sort(key=lambda x: (x["title"].casefold(), x["filename"].casefold()))
        elif sort == "name_desc":
            items.sort(
                key=lambda x: (x["title"].casefold(), x["filename"].casefold()),
                reverse=True,
            )
        elif sort == "size_desc":
            items.sort(key=lambda x: x["file_size"], reverse=True)
        else:
            items.sort(key=lambda x: (x["updated_at"], x["created_at"]), reverse=True)

        return items

    def list_versions_for_kbs(self, kb_ids: Sequence[str]) -> list[dict]:
        """仅返回当前活跃版本供检索与版本解析（屏蔽历史被替代版本与失败的非阻断原地更新）。"""

        if not kb_ids:
            return []
        unique_kbs = sorted(set(kb_ids))
        kb_epochs = self._read_kb_epochs(unique_kbs)

        missing_kbs: list[str] = []
        with self._chunk_cache_lock:
            for kid in unique_kbs:
                entry = self._kb_versions_cache.get(kid)
                if entry is None or entry[0] != kb_epochs[kid]:
                    missing_kbs.append(kid)

        if missing_kbs:
            fetched_by_kb: dict[str, list[dict]] = {kid: [] for kid in missing_kbs}
            with self.db.connect() as conn:
                for batch in self._chunked(missing_kbs):
                    placeholders = ",".join("?" for _ in batch)
                    rows = conn.execute(
                        f"""
                        SELECT v.*, d.policy_code, d.title, d.category, d.date_basis,
                               d.tags_json, d.has_explicit_policy_code, d.summary
                        FROM document_versions v
                        JOIN documents d ON d.doc_id = v.doc_id
                        WHERE v.kb_id IN ({placeholders})
                          AND v.index_status != 'deleted'
                          AND v.is_active = 1
                        ORDER BY d.policy_code ASC, v.effective_from ASC, v.created_at ASC
                        """,
                        batch,
                    ).fetchall()
                    for r in rows:
                        fetched_by_kb[r["kb_id"]].append(self._enrich_version_dict(r))
            with self._chunk_cache_lock:
                for kid, items in fetched_by_kb.items():
                    self._kb_versions_cache[kid] = (kb_epochs[kid], tuple(items))
                    self._kb_versions_cache.move_to_end(kid)
                while len(self._kb_versions_cache) > 256:
                    self._kb_versions_cache.popitem(last=False)

        merged: list[dict] = []
        with self._chunk_cache_lock:
            for kid in unique_kbs:
                entry = self._kb_versions_cache.get(kid)
                if entry is not None:
                    self._kb_versions_cache.move_to_end(kid)
                    merged.extend(entry[1])
        if len(unique_kbs) > 1:
            merged.sort(
                key=lambda x: (
                    x["policy_code"],
                    x.get("effective_from") or "",
                    x["created_at"],
                )
            )
        return merged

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

    def delete_document(self, doc_id: str) -> tuple[dict | None, list[str]]:
        """删除逻辑文档及全部版本，返回原文档与待清理的磁盘文件路径列表。"""

        doc = self.get_document(doc_id)
        if not doc:
            return None, []
        with self.db.connect() as conn:
            paths = [
                r["save_path"]
                for r in conn.execute(
                    "SELECT save_path FROM document_versions WHERE doc_id = ?",
                    (doc_id,),
                ).fetchall()
            ]
            conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
        return doc, paths

    def get_chunks_by_version_ids(
        self, version_ids: Sequence[str]
    ) -> list[ChunkRow]:
        """仅加载授权且生效版本的分块，从查询源头隔绝越权内容；按 version_id 做 epoch 一致性缓存。"""

        if not version_ids:
            return []
        unique_vids = sorted(set(version_ids))
        ver_epochs = self._read_version_epochs(unique_vids)
        scope_key = tuple((vid, ver_epochs[vid]) for vid in unique_vids)

        missing: list[str] = []
        with self._chunk_cache_lock:
            cached_scope = self._scoped_chunks_cache.get(scope_key)
            if cached_scope is not None:
                self._scoped_chunks_cache.move_to_end(scope_key)
                return _ScopedChunkList(cached_scope[0], cached_scope[1])
            for vid in unique_vids:
                entry = self._version_chunks_cache.get(vid)
                if entry is None or entry[0] != ver_epochs[vid]:
                    missing.append(vid)
            if not missing:
                groups: list[tuple[str, tuple[ChunkRow, ...]]] = []
                flat: list[ChunkRow] = []
                for vid in unique_vids:
                    v_tuple = self._version_chunks_cache[vid][1]
                    if v_tuple:
                        groups.append((vid, v_tuple))
                        flat.extend(v_tuple)
                flat_t = tuple(flat)
                groups_t = tuple(groups)
                self._scoped_chunks_cache[scope_key] = (flat_t, groups_t)
                self._scoped_chunks_cache.move_to_end(scope_key)
                while len(self._scoped_chunks_cache) > 16:
                    self._scoped_chunks_cache.popitem(last=False)
                return _ScopedChunkList(flat_t, groups_t)

        # 仅对新增或 epoch 发生变更的版本查库，未变版本零 BLOB 读取
        grouped: dict[str, list[ChunkRow]] = {vid: [] for vid in missing}
        with self.db.connect() as conn:
            for batch in self._chunked(missing):
                placeholders = ",".join("?" for _ in batch)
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
                    batch,
                ).fetchall()
                for r in rows:
                    grouped[r["version_id"]].append(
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
                            vector=np.frombuffer(
                                r["vector_blob"], dtype=np.float32
                            ).copy(),
                            embedding_backend=r["embedding_backend"],
                            doc_title=r["doc_title"],
                            policy_code=r["policy_code"],
                            version_label=r["version_label"],
                            effective_from=r["effective_from"],
                            effective_to=r["effective_to"],
                            date_basis=r["date_basis"],
                        )
                    )
        with self._chunk_cache_lock:
            for vid, items in grouped.items():
                self._version_chunks_cache[vid] = (ver_epochs[vid], tuple(items))
                self._version_chunks_cache.move_to_end(vid)
            while len(self._version_chunks_cache) > 8192:
                self._version_chunks_cache.popitem(last=False)
            groups = []
            flat = []
            for vid in unique_vids:
                entry = self._version_chunks_cache.get(vid)
                v_tuple = entry[1] if entry is not None else tuple(grouped.get(vid, ()))
                if v_tuple:
                    groups.append((vid, v_tuple))
                    flat.extend(v_tuple)
            flat_t = tuple(flat)
            groups_t = tuple(groups)
            self._scoped_chunks_cache[scope_key] = (flat_t, groups_t)
            self._scoped_chunks_cache.move_to_end(scope_key)
            while len(self._scoped_chunks_cache) > 16:
                self._scoped_chunks_cache.popitem(last=False)
            return _ScopedChunkList(flat_t, groups_t)

    def list_chunks_for_version(self, version_id: str) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT chunk_id, chunk_index, clause_code, section_path, heading,
                       content, parent_content, line_start, line_end,
                       page_number, paragraph_start, paragraph_end
                FROM chunks
                WHERE version_id = ?
                ORDER BY chunk_index ASC
                """,
                (version_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_chunk_with_meta(self, chunk_id: str) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    c.chunk_id, c.version_id, c.doc_id, c.kb_id, c.chunk_index,
                    c.clause_code, c.section_path, c.heading, c.content,
                    c.parent_content, c.line_start, c.line_end,
                    c.page_number, c.paragraph_start, c.paragraph_end,
                    d.title AS doc_title, d.policy_code, d.date_basis, d.tags_json,
                    v.version_label, v.effective_from, v.effective_to,
                    v.index_status, v.is_active, v.filename, v.file_format,
                    v.location_unit, v.source_origin, v.save_path,
                    kb.name AS kb_name
                FROM chunks c
                JOIN document_versions v ON v.version_id = c.version_id
                JOIN documents d ON d.doc_id = c.doc_id
                JOIN knowledge_bases kb ON kb.kb_id = c.kb_id
                WHERE c.chunk_id = ?
                """,
                (chunk_id,),
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["tags"] = json.loads(data.pop("tags_json", "[]") or "[]")
        data["is_active"] = bool(data.get("is_active", 1))
        data["location_label"] = format_location_label(
            location_unit=data.get("location_unit") or "line",
            clause_code=data.get("clause_code") or "",
            line_start=data["line_start"],
            line_end=data["line_end"],
            page_number=data.get("page_number"),
            paragraph_start=data.get("paragraph_start"),
            paragraph_end=data.get("paragraph_end"),
        )
        return data

    def recent_documents(self, *, user_id: str, is_admin: bool, limit: int) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                WITH ranked AS (
                    SELECT d.doc_id, d.title, kb.kb_id, kb.name AS kb_name, v.version_id, v.updated_at,
                           ROW_NUMBER() OVER (PARTITION BY d.doc_id ORDER BY v.updated_at DESC, v.rowid DESC) AS rn
                    FROM document_versions v
                    JOIN documents d ON d.doc_id=v.doc_id
                    JOIN knowledge_bases kb ON kb.kb_id=v.kb_id
                    WHERE v.is_active=1 AND v.index_status='ready'
                      AND (? OR EXISTS (SELECT 1 FROM kb_memberships m WHERE m.user_id=? AND m.kb_id=v.kb_id))
                )
                SELECT * FROM ranked WHERE rn=1 ORDER BY updated_at DESC, doc_id LIMIT ?
                """, (is_admin, user_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def search_chunks_in_kb(
        self,
        *,
        kb_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = False,
        query: str,
        tag: str | None = None,
        limit: int = 30,
    ) -> list[dict]:
        """无需大模型的库内全文检索：仅检索本库活跃且已就绪分块，按精确命中与词元覆盖排序。"""

        cleaned_q = query.strip()
        if not cleaned_q or (kb_id is None and not user_id):
            return []

        q_lower = cleaned_q.casefold()
        tokens = [
            t.strip().casefold()
            for t in jieba.cut(cleaned_q)
            if t.strip() and len(t.strip()) >= 2
        ]
        if not tokens:
            tokens = [q_lower]

        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    c.chunk_id, c.version_id, c.doc_id, c.kb_id,
                    c.clause_code, c.section_path, c.heading, c.content,
                    c.line_start, c.line_end,
                    c.page_number, c.paragraph_start, c.paragraph_end,
                    d.title AS doc_title, d.policy_code, d.tags_json,
                    v.version_label, v.filename, v.file_format, v.location_unit,
                    kb.name AS kb_name, v.updated_at
                FROM chunks c
                JOIN document_versions v ON v.version_id = c.version_id
                JOIN documents d ON d.doc_id = c.doc_id
                JOIN knowledge_bases kb ON kb.kb_id = c.kb_id
                WHERE ((:kb IS NOT NULL AND c.kb_id = :kb)
                       OR (:kb IS NULL AND (:admin OR EXISTS (
                           SELECT 1 FROM kb_memberships m WHERE m.user_id=:actor AND m.kb_id=c.kb_id
                       ))))
                  AND v.index_status = 'ready'
                  AND v.is_active = 1
                """,
                {"kb": kb_id, "actor": user_id, "admin": is_admin},
            )
            return self._rank_matches(rows, q_lower, tokens, tag, limit, kb_id is None)

    @staticmethod
    def _rank_matches(rows, q_lower, tokens, tag, limit, workspace) -> list[dict]:

        target_tag = tag.strip().casefold() if tag and tag.strip() else None
        scored: list[tuple[float, dict]] = []
        best = {}
        for r in rows:
            doc_tags = json.loads(r["tags_json"] or "[]")
            if target_tag and not any(t.casefold() == target_tag for t in doc_tags):
                continue

            haystack = f"{r['doc_title']} {r['filename']} {r['section_path']} {r['content']}".casefold()
            exact_hit = q_lower in haystack
            token_hits = sum(1 for tok in tokens if tok in haystack)
            if not exact_hit and token_hits == 0:
                continue

            score = (5.0 if exact_hit else 0.0) + (token_hits / len(tokens)) * 3.0
            if q_lower in r["doc_title"].casefold() or q_lower in r["filename"].casefold():
                score += 1.5

            # 截取围绕首个命中词的干净摘要
            content = r["content"]
            content_low = content.casefold()
            pos = content_low.find(q_lower)
            if pos < 0:
                for tok in tokens:
                    pos = content_low.find(tok)
                    if pos >= 0:
                        break
            if pos >= 0:
                start = max(0, pos - 60)
                end = min(len(content), pos + 180)
                snippet = (
                    ("..." if start > 0 else "")
                    + content[start:end].strip()
                    + ("..." if end < len(content) else "")
                )
            else:
                snippet = content[:200].strip() + ("..." if len(content) > 200 else "")

            if workspace:
                key = (score, pos >= 0, r["updated_at"], -r["line_start"], r["chunk_id"])
                if r["doc_id"] not in best or key > best[r["doc_id"]][0]:
                    best[r["doc_id"]] = key, {
                        "kb_id": r["kb_id"], "kb_name": r["kb_name"], "title": r["doc_title"],
                        "doc_id": r["doc_id"], "version_id": r["version_id"],
                        "chunk_id": r["chunk_id"], "excerpt": snippet, "updated_at": r["updated_at"],
                    }
                continue

            scored.append(
                (
                    score,
                    {
                        "chunk_id": r["chunk_id"],
                        "version_id": r["version_id"],
                        "doc_id": r["doc_id"],
                        "kb_id": r["kb_id"],
                        "doc_title": r["doc_title"],
                        "filename": r["filename"],
                        "file_format": r["file_format"],
                        "version_label": r["version_label"],
                        "tags": doc_tags,
                        "section_path": r["section_path"],
                        "clause_code": r["clause_code"],
                        "location_unit": r["location_unit"] or "line",
                        "location_label": format_location_label(
                            location_unit=r["location_unit"] or "line",
                            clause_code=r["clause_code"] or "",
                            line_start=r["line_start"],
                            line_end=r["line_end"],
                            page_number=r["page_number"],
                            paragraph_start=r["paragraph_start"],
                            paragraph_end=r["paragraph_end"],
                        ),
                        "line_start": r["line_start"],
                        "line_end": r["line_end"],
                        "page_number": r["page_number"],
                        "snippet": snippet,
                        "score": round(score, 3),
                    },
                )
            )

        if workspace:
            return [doc for _, doc in sorted(best.values(), key=lambda x: x[0], reverse=True)[:limit]]
        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored[:limit]]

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
