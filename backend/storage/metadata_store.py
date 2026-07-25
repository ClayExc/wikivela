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
from models.chat import ChatMessage
from models.document import DocumentMeta, KnowledgeBaseStats


@dataclass(frozen=True)
class StoredDocument:
    """文档元数据与内部文件路径的组合。"""

    meta: DocumentMeta
    save_path: str


class MetadataStore:
    """负责知识库元数据和会话历史的 SQLite 仓储。"""

    SCHEMA_VERSION = 1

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
                        updated_at TEXT NOT NULL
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
                    """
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
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO sessions(session_id, created_at, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(session_id)
                    DO UPDATE SET updated_at = excluded.updated_at
                    """,
                    (session_id, now, now),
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
