"""SQLite 元数据存储。

ChromaDB 只负责向量检索；文档生命周期、分块映射和会话历史由 SQLite 管理。每次操作
创建一个短连接，配合 WAL 模式可安全服务 FastAPI 线程池中的并发请求，也避免共享
``sqlite3.Connection`` 带来的线程限制。
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional, Sequence

from langchain_core.documents import Document

from core.exceptions import PersistenceError
from models.chat import ChatMessage, SessionSummary
from models.document import DocumentMeta, KnowledgeBaseStats
from models.quality import QAQualityAudit, QAQualityStats
from models.retrieval import ResolvedRetrievalFilter, RetrievalFilter


@dataclass(frozen=True)
class StoredDocument:
    """文档元数据与内部文件路径的组合。"""

    meta: DocumentMeta
    save_path: str


class MetadataStore:
    """负责知识库元数据和会话历史的 SQLite 仓储。"""

    SCHEMA_VERSION = 3

    def __init__(self, db_path: str):
        self.db_path = Path(db_path)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """创建启用外键约束的短连接，并统一提交或回滚事务。"""

        connection = sqlite3.connect(
            self.db_path,
            timeout=30,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        """创建数据库目录、表和索引；可重复调用。"""

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._connection() as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS documents (
                        doc_id TEXT PRIMARY KEY,
                        filename TEXT NOT NULL,
                        file_type TEXT NOT NULL,
                        file_size INTEGER NOT NULL CHECK(file_size >= 0),
                        upload_time TEXT NOT NULL,
                        chunk_count INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL
                            CHECK(status IN ('processing', 'ready', 'failed')),
                        md5 TEXT,
                        save_path TEXT NOT NULL
                    );

                    CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_md5
                        ON documents(md5)
                        WHERE md5 IS NOT NULL;

                    CREATE TABLE IF NOT EXISTS chunks (
                        chunk_id TEXT PRIMARY KEY,
                        doc_id TEXT NOT NULL,
                        vector_id TEXT NOT NULL UNIQUE,
                        content TEXT NOT NULL,
                        page INTEGER,
                        chunk_index INTEGER NOT NULL,
                        metadata_json TEXT NOT NULL DEFAULT '{}',
                        FOREIGN KEY(doc_id) REFERENCES documents(doc_id)
                            ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_chunks_doc_id
                        ON chunks(doc_id);

                    CREATE TABLE IF NOT EXISTS sessions (
                        session_id TEXT PRIMARY KEY,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        title TEXT
                    );

                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY(session_id) REFERENCES sessions(session_id)
                            ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_messages_session_id
                        ON messages(session_id, id);

                    CREATE TABLE IF NOT EXISTS qa_audits (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        source_count INTEGER NOT NULL,
                        citations_total INTEGER NOT NULL,
                        citations_valid INTEGER NOT NULL,
                        citations_invalid INTEGER NOT NULL,
                        answer_char_count INTEGER NOT NULL,
                        prompt_tokens INTEGER NOT NULL,
                        completion_tokens INTEGER NOT NULL,
                        total_tokens INTEGER NOT NULL,
                        retrieval_ms REAL NOT NULL,
                        elapsed_ms REAL NOT NULL,
                        cache_hit INTEGER NOT NULL,
                        retrieval_mode TEXT NOT NULL,
                        context_candidates INTEGER NOT NULL,
                        context_selected INTEGER NOT NULL,
                        FOREIGN KEY(session_id) REFERENCES sessions(session_id)
                            ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_qa_audits_created_at
                        ON qa_audits(created_at);

                    CREATE INDEX IF NOT EXISTS idx_qa_audits_session_id
                        ON qa_audits(session_id);
                    """
                )
                # 旧数据库原地增加标题列，不重建 sessions/messages，也不影响历史
                # 会话外键。重复启动时通过 table_info 保持迁移幂等。
                session_columns = {
                    str(row["name"])
                    for row in connection.execute(
                        "PRAGMA table_info(sessions)"
                    ).fetchall()
                }
                if "title" not in session_columns:
                    connection.execute(
                        "ALTER TABLE sessions ADD COLUMN title TEXT"
                    )
                connection.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"初始化 SQLite 失败: {exc}") from exc

    def ping(self) -> bool:
        """执行轻量查询，用于健康检查。"""

        try:
            with self._connection() as connection:
                return connection.execute("SELECT 1").fetchone()[0] == 1
        except sqlite3.DatabaseError:
            return False

    @staticmethod
    def _row_to_document(row: sqlite3.Row) -> StoredDocument:
        meta = DocumentMeta(
            doc_id=row["doc_id"],
            filename=row["filename"],
            file_type=row["file_type"],
            file_size=row["file_size"],
            upload_time=datetime.fromisoformat(row["upload_time"]),
            chunk_count=row["chunk_count"],
            status=row["status"],
            md5=row["md5"],
        )
        return StoredDocument(meta=meta, save_path=row["save_path"])

    def create_document(self, meta: DocumentMeta, save_path: str) -> bool:
        """创建 processing 状态的文档。

        返回 ``False`` 表示相同 MD5 已存在。数据库唯一索引同时防止并发上传绕过
        Service 层的预检查。
        """

        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO documents (
                        doc_id, filename, file_type, file_size, upload_time,
                        chunk_count, status, md5, save_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        meta.doc_id,
                        meta.filename,
                        meta.file_type,
                        meta.file_size,
                        meta.upload_time.isoformat(),
                        meta.chunk_count,
                        meta.status,
                        meta.md5,
                        save_path,
                    ),
                )
            return True
        except sqlite3.IntegrityError:
            return False
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"创建文档元数据失败: {exc}") from exc

    def mark_document_ready(
        self,
        doc_id: str,
        documents: Sequence[Document],
        vector_ids: Sequence[str],
    ) -> None:
        """在一个事务中保存分块映射并把文档状态更新为 ready。"""

        if len(documents) != len(vector_ids):
            raise ValueError("documents 与 vector_ids 数量必须一致")

        rows = []
        for index, (document, vector_id) in enumerate(
            zip(documents, vector_ids, strict=True)
        ):
            metadata = dict(document.metadata)
            chunk_id = str(metadata.get("chunk_id") or vector_id)
            rows.append(
                (
                    chunk_id,
                    doc_id,
                    vector_id,
                    document.page_content,
                    metadata.get("page"),
                    int(metadata.get("chunk_index", index)),
                    json.dumps(metadata, ensure_ascii=False, default=str),
                )
            )

        try:
            with self._connection() as connection:
                connection.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
                connection.executemany(
                    """
                    INSERT INTO chunks (
                        chunk_id, doc_id, vector_id, content, page,
                        chunk_index, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                cursor = connection.execute(
                    """
                    UPDATE documents
                    SET status = 'ready', chunk_count = ?
                    WHERE doc_id = ?
                    """,
                    (len(rows), doc_id),
                )
                if cursor.rowcount != 1:
                    raise PersistenceError(f"待更新的文档不存在: {doc_id}")
        except PersistenceError:
            raise
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"保存文档分块失败: {exc}") from exc

    def mark_document_failed(self, doc_id: str) -> None:
        """记录处理失败状态；若文档已被清理则保持幂等。"""

        try:
            with self._connection() as connection:
                connection.execute(
                    "UPDATE documents SET status = 'failed' WHERE doc_id = ?",
                    (doc_id,),
                )
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"更新文档状态失败: {exc}") from exc

    def get_document(self, doc_id: str) -> Optional[StoredDocument]:
        try:
            with self._connection() as connection:
                row = connection.execute(
                    "SELECT * FROM documents WHERE doc_id = ?",
                    (doc_id,),
                ).fetchone()
            return self._row_to_document(row) if row else None
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"查询文档失败: {exc}") from exc

    def find_document_by_md5(self, md5: str) -> Optional[StoredDocument]:
        try:
            with self._connection() as connection:
                row = connection.execute(
                    "SELECT * FROM documents WHERE md5 = ?",
                    (md5,),
                ).fetchone()
            return self._row_to_document(row) if row else None
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"按 MD5 查询文档失败: {exc}") from exc

    def list_documents(self) -> list[DocumentMeta]:
        """按上传时间倒序返回全部文档。"""

        try:
            with self._connection() as connection:
                rows = connection.execute(
                    "SELECT * FROM documents ORDER BY upload_time DESC"
                ).fetchall()
            return [self._row_to_document(row).meta for row in rows]
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"查询文档列表失败: {exc}") from exc

    def resolve_document_ids(
        self,
        doc_ids: Optional[Sequence[str]] = None,
        file_types: Optional[Sequence[str]] = None,
    ) -> list[str]:
        """把文档/类型过滤条件解析为 ready 文档的 ID 白名单。

        同一字段使用 SQL ``IN``（OR 语义），不同字段通过 ``AND`` 组合。
        使用 documents 表解析文件类型后，旧 Chroma 向量无需补写 file_type。
        """

        clauses = ["status = 'ready'"]
        parameters: list[str] = []

        normalized_doc_ids = list(dict.fromkeys(doc_ids or []))
        if normalized_doc_ids:
            placeholders = ",".join("?" for _ in normalized_doc_ids)
            clauses.append(f"doc_id IN ({placeholders})")
            parameters.extend(normalized_doc_ids)

        normalized_file_types = list(dict.fromkeys(file_types or []))
        if normalized_file_types:
            placeholders = ",".join("?" for _ in normalized_file_types)
            clauses.append(f"file_type IN ({placeholders})")
            parameters.extend(normalized_file_types)

        query = (
            "SELECT doc_id FROM documents "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY upload_time DESC, doc_id"
        )
        try:
            with self._connection() as connection:
                rows = connection.execute(query, parameters).fetchall()
            return [str(row["doc_id"]) for row in rows]
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"解析文档过滤条件失败: {exc}") from exc

    def resolve_retrieval_filter(
        self,
        retrieval_filter: Optional[RetrievalFilter],
    ) -> ResolvedRetrievalFilter:
        """解析 ready 文档范围，并保留无效 ID 与有效条件的区别。

        旧的 ``resolve_document_ids`` 仍供离线评估等调用方使用。在线问答需要知道
        哪些 ID 被忽略，才能在保留有效文件类型的同时避免误搜整个知识库。
        """

        if retrieval_filter is None or retrieval_filter.is_empty:
            return ResolvedRetrievalFilter(
                requested=retrieval_filter,
                effective=None,
                allowed_doc_ids=None,
            )

        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT doc_id, file_type
                    FROM documents
                    WHERE status = 'ready'
                    ORDER BY upload_time DESC, doc_id
                    """
                ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"解析检索过滤条件失败: {exc}") from exc

        ready_types = {
            str(row["doc_id"]): str(row["file_type"]).lower()
            for row in rows
        }
        valid_doc_ids = [
            doc_id
            for doc_id in retrieval_filter.doc_ids
            if doc_id in ready_types
        ]
        ignored_doc_ids = [
            doc_id
            for doc_id in retrieval_filter.doc_ids
            if doc_id not in ready_types
        ]

        # 只允许丢弃“不存在”的 ID。只要还有显式有效 ID，文件类型就必须继续
        # 与它们做 AND，交集为空时由 Service 明确报错。
        if valid_doc_ids:
            candidate_doc_ids = valid_doc_ids
        elif retrieval_filter.file_types:
            # 所有 ID 都失效时，只允许退回到用户仍明确选择的文件类型。
            candidate_doc_ids = list(ready_types)
        else:
            # 仅有无效 ID 时保留显式空范围，由 Service 返回参数错误。
            candidate_doc_ids = []
        if retrieval_filter.file_types:
            allowed_types = set(retrieval_filter.file_types)
            candidate_doc_ids = [
                doc_id
                for doc_id in candidate_doc_ids
                if ready_types[doc_id] in allowed_types
            ]

        effective = RetrievalFilter(
            doc_ids=valid_doc_ids,
            file_types=retrieval_filter.file_types,
        )
        return ResolvedRetrievalFilter(
            requested=retrieval_filter,
            effective=effective,
            allowed_doc_ids=candidate_doc_ids,
            ignored_doc_ids=ignored_doc_ids,
        )

    def list_chunks(self, doc_id: Optional[str] = None) -> list[Document]:
        """读取分块并还原为 LangChain Document，用于重建 BM25。"""

        try:
            with self._connection() as connection:
                if doc_id:
                    rows = connection.execute(
                        """
                        SELECT * FROM chunks
                        WHERE doc_id = ?
                        ORDER BY chunk_index
                        """,
                        (doc_id,),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        """
                        SELECT * FROM chunks
                        ORDER BY doc_id, chunk_index
                        """
                    ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"查询分块失败: {exc}") from exc

        documents: list[Document] = []
        for row in rows:
            metadata = json.loads(row["metadata_json"] or "{}")
            metadata.update(
                {
                    "chunk_id": row["chunk_id"],
                    "doc_id": row["doc_id"],
                    "chunk_index": row["chunk_index"],
                }
            )
            if row["page"] is not None:
                metadata["page"] = row["page"]
            documents.append(
                Document(
                    page_content=row["content"],
                    metadata=metadata,
                )
            )
        return documents

    def get_vector_ids(self, doc_id: str) -> list[str]:
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT vector_id FROM chunks
                    WHERE doc_id = ?
                    ORDER BY chunk_index
                    """,
                    (doc_id,),
                ).fetchall()
            return [row["vector_id"] for row in rows]
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"查询向量 ID 失败: {exc}") from exc

    def delete_document(self, doc_id: str) -> bool:
        """删除文档及其分块映射，外键负责级联清理。"""

        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    "DELETE FROM documents WHERE doc_id = ?",
                    (doc_id,),
                )
            return cursor.rowcount == 1
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"删除文档元数据失败: {exc}") from exc

    def append_exchange(
        self,
        session_id: str,
        user_content: str,
        assistant_content: str,
    ) -> None:
        """原子写入一轮用户问题和助手回答。"""

        now = datetime.now(timezone.utc).isoformat()
        auto_title = " ".join(user_content.split())
        if len(auto_title) > 40:
            auto_title = f"{auto_title[:40]}…"
        auto_title = auto_title or "新对话"
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO sessions(
                        session_id, created_at, updated_at, title
                    )
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(session_id)
                    DO UPDATE SET updated_at = excluded.updated_at
                    """,
                    (session_id, now, now, auto_title),
                )
                connection.executemany(
                    """
                    INSERT INTO messages(session_id, role, content, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        (session_id, "user", user_content, now),
                        (session_id, "assistant", assistant_content, now),
                    ),
                )
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"保存会话历史失败: {exc}") from exc

    def record_qa_audit(self, audit: QAQualityAudit) -> None:
        """保存不包含问答正文的质量特征。"""

        now = datetime.now(timezone.utc).isoformat()
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO qa_audits (
                        session_id, created_at, source_count,
                        citations_total, citations_valid, citations_invalid,
                        answer_char_count, prompt_tokens, completion_tokens,
                        total_tokens, retrieval_ms, elapsed_ms, cache_hit,
                        retrieval_mode, context_candidates, context_selected
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        audit.session_id,
                        now,
                        audit.source_count,
                        audit.citations_total,
                        audit.citations_valid,
                        audit.citations_invalid,
                        audit.answer_char_count,
                        audit.prompt_tokens,
                        audit.completion_tokens,
                        audit.total_tokens,
                        audit.retrieval_ms,
                        audit.elapsed_ms,
                        int(audit.cache_hit),
                        audit.retrieval_mode,
                        audit.context_candidates,
                        audit.context_selected,
                    ),
                )
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"保存问答质量审计失败: {exc}") from exc

    def get_quality_stats(self) -> QAQualityStats:
        """聚合质量审计；没有记录时返回稳定的零值结构。"""

        try:
            with self._connection() as connection:
                row = connection.execute(
                    """
                    SELECT
                        COUNT(*) AS answers_total,
                        COALESCE(SUM(CASE WHEN source_count > 0 THEN 1 ELSE 0 END), 0)
                            AS answers_with_sources,
                        COALESCE(SUM(CASE WHEN citations_valid > 0 THEN 1 ELSE 0 END), 0)
                            AS answers_with_valid_citations,
                        COALESCE(SUM(
                            CASE WHEN source_count > 0 AND citations_valid = 0
                                 THEN 1 ELSE 0 END
                        ), 0) AS answers_without_citations,
                        COALESCE(SUM(citations_total), 0) AS citations_total,
                        COALESCE(SUM(citations_valid), 0) AS citations_valid,
                        COALESCE(SUM(citations_invalid), 0) AS citations_invalid,
                        COALESCE(AVG(source_count), 0) AS average_source_count,
                        COALESCE(AVG(retrieval_ms), 0) AS average_retrieval_ms,
                        COALESCE(AVG(total_tokens), 0) AS average_total_tokens,
                        MAX(created_at) AS latest_audit_at
                    FROM qa_audits
                    """
                ).fetchone()
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"读取问答质量统计失败: {exc}") from exc

        citations_total = int(row["citations_total"])
        citations_valid = int(row["citations_valid"])
        answers_with_sources = int(row["answers_with_sources"])
        answers_with_valid = int(row["answers_with_valid_citations"])
        latest = row["latest_audit_at"]
        return QAQualityStats(
            answers_total=int(row["answers_total"]),
            answers_with_sources=answers_with_sources,
            answers_with_valid_citations=answers_with_valid,
            answers_without_citations=int(row["answers_without_citations"]),
            citations_total=citations_total,
            citations_valid=citations_valid,
            citations_invalid=int(row["citations_invalid"]),
            citation_validity_rate=(
                citations_valid / citations_total if citations_total else 1.0
            ),
            citation_coverage_rate=(
                answers_with_valid / answers_with_sources
                if answers_with_sources
                else 0.0
            ),
            average_source_count=float(row["average_source_count"]),
            average_retrieval_ms=float(row["average_retrieval_ms"]),
            average_total_tokens=float(row["average_total_tokens"]),
            latest_audit_at=(
                datetime.fromisoformat(latest) if latest is not None else None
            ),
        )

    def get_integrity_counts(self) -> dict[str, int]:
        """读取 SQLite 状态并检查原始文件，供只读一致性接口使用。"""

        try:
            with self._connection() as connection:
                status_rows = connection.execute(
                    """
                    SELECT status, COUNT(*) AS count
                    FROM documents
                    GROUP BY status
                    """
                ).fetchall()
                sqlite_chunks = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM chunks"
                    ).fetchone()[0]
                )
                orphan_chunks = int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM chunks c
                        LEFT JOIN documents d ON d.doc_id = c.doc_id
                        WHERE d.doc_id IS NULL
                        """
                    ).fetchone()[0]
                )
                file_rows = connection.execute(
                    "SELECT save_path FROM documents"
                ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"读取知识库一致性状态失败: {exc}") from exc

        statuses = {str(row["status"]): int(row["count"]) for row in status_rows}
        missing_files = sum(
            1 for row in file_rows if not Path(str(row["save_path"])).exists()
        )
        return {
            "ready_documents": statuses.get("ready", 0),
            "processing_documents": statuses.get("processing", 0),
            "failed_documents": statuses.get("failed", 0),
            "sqlite_chunks": sqlite_chunks,
            "orphan_chunks": orphan_chunks,
            "missing_source_files": missing_files,
        }

    def list_sessions(
        self,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[int, list[SessionSummary]]:
        """按更新时间倒序返回分页会话摘要。"""

        offset = (page - 1) * page_size
        try:
            with self._connection() as connection:
                total = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM sessions"
                    ).fetchone()[0]
                )
                rows = connection.execute(
                    """
                    SELECT
                        s.session_id,
                        COALESCE(
                            NULLIF(s.title, ''),
                            (
                                SELECT substr(m0.content, 1, 40)
                                FROM messages m0
                                WHERE m0.session_id = s.session_id
                                  AND m0.role = 'user'
                                ORDER BY m0.id
                                LIMIT 1
                            ),
                            '新对话'
                        ) AS title,
                        s.created_at,
                        s.updated_at,
                        COUNT(m.id) AS message_count,
                        (
                            SELECT m1.content
                            FROM messages m1
                            WHERE m1.session_id = s.session_id
                            ORDER BY m1.id DESC
                            LIMIT 1
                        ) AS last_message
                    FROM sessions s
                    LEFT JOIN messages m ON m.session_id = s.session_id
                    GROUP BY s.session_id
                    ORDER BY s.updated_at DESC, s.session_id
                    LIMIT ? OFFSET ?
                    """,
                    (page_size, offset),
                ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"查询会话列表失败: {exc}") from exc

        sessions = [
            SessionSummary(
                session_id=str(row["session_id"]),
                title=str(row["title"]),
                created_at=datetime.fromisoformat(row["created_at"]),
                updated_at=datetime.fromisoformat(row["updated_at"]),
                message_count=int(row["message_count"]),
                last_message=(
                    str(row["last_message"])
                    if row["last_message"] is not None
                    else None
                ),
            )
            for row in rows
        ]
        return total, sessions

    def rename_session(self, session_id: str, title: str) -> bool:
        """修改会话标题并刷新更新时间。"""

        now = datetime.now(timezone.utc).isoformat()
        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    UPDATE sessions
                    SET title = ?, updated_at = ?
                    WHERE session_id = ?
                    """,
                    (title, now, session_id),
                )
            return cursor.rowcount == 1
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"修改会话标题失败: {exc}") from exc

    def get_chat_history(
        self,
        session_id: str,
        limit_messages: Optional[int] = None,
    ) -> list[ChatMessage]:
        """读取最近的消息，并按正常对话顺序返回。"""

        try:
            with self._connection() as connection:
                if limit_messages is None:
                    rows = connection.execute(
                        """
                        SELECT role, content, created_at
                        FROM messages
                        WHERE session_id = ?
                        ORDER BY id
                        """,
                        (session_id,),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        """
                        SELECT role, content, created_at
                        FROM (
                            SELECT id, role, content, created_at
                            FROM messages
                            WHERE session_id = ?
                            ORDER BY id DESC
                            LIMIT ?
                        )
                        ORDER BY id
                        """,
                        (session_id, limit_messages),
                    ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"读取会话历史失败: {exc}") from exc

        return [
            ChatMessage(
                role=row["role"],
                content=row["content"],
                created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in rows
        ]

    def session_exists(self, session_id: str) -> bool:
        try:
            with self._connection() as connection:
                row = connection.execute(
                    "SELECT 1 FROM sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
            return row is not None
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"查询会话失败: {exc}") from exc

    def delete_session(self, session_id: str) -> bool:
        """删除会话及其消息。"""

        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    "DELETE FROM sessions WHERE session_id = ?",
                    (session_id,),
                )
            return cursor.rowcount == 1
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"删除会话失败: {exc}") from exc

    def get_stats(self) -> KnowledgeBaseStats:
        """返回轻量统计信息，不触发 Chroma 或模型加载。"""

        try:
            with self._connection() as connection:
                document_count = connection.execute(
                    "SELECT COUNT(*) FROM documents WHERE status = 'ready'"
                ).fetchone()[0]
                chunk_count = connection.execute(
                    "SELECT COUNT(*) FROM chunks"
                ).fetchone()[0]
                session_count = connection.execute(
                    "SELECT COUNT(*) FROM sessions"
                ).fetchone()[0]
        except sqlite3.DatabaseError as exc:
            raise PersistenceError(f"查询知识库统计失败: {exc}") from exc

        return KnowledgeBaseStats(
            document_count=document_count,
            chunk_count=chunk_count,
            session_count=session_count,
        )
