"""SQLite WAL 短连接与 Schema 初始化。

沿用旧项目经验证的短连接 + WAL 并发模式，同时将原先混杂在一个文件中的
文档、会话、权限、审计查询拆分为独立仓储，便于维护和排障。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


def utc_now_iso() -> str:
    """返回统一 UTC ISO-8601 时间戳。"""

    return datetime.now(timezone.utc).isoformat()


class Database:
    """SQLite 数据库连接与 Schema 管理。"""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """创建启用外键约束的短连接，并统一提交或回滚事务。"""

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            self.db_path,
            timeout=30.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        """幂等创建全部表结构与关键约束索引。"""

        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    department TEXT NOT NULL,
                    system_role TEXT NOT NULL
                        CHECK(system_role IN ('admin', 'member')),
                    password_hash TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(user_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_auth_sessions_user
                    ON auth_sessions(user_id);

                CREATE TABLE IF NOT EXISTS knowledge_bases (
                    kb_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL DEFAULT '',
                    visibility TEXT NOT NULL DEFAULT 'restricted'
                        CHECK(visibility IN ('public_org', 'restricted')),
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(created_by) REFERENCES users(user_id)
                );

                CREATE TABLE IF NOT EXISTS kb_memberships (
                    kb_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('reader', 'manager')),
                    granted_by TEXT NOT NULL,
                    granted_at TEXT NOT NULL,
                    PRIMARY KEY (kb_id, user_id),
                    FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(user_id) REFERENCES users(user_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(granted_by) REFERENCES users(user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_kb_memberships_user
                    ON kb_memberships(user_id);

                CREATE TABLE IF NOT EXISTS documents (
                    doc_id TEXT PRIMARY KEY,
                    kb_id TEXT NOT NULL,
                    policy_code TEXT NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT '通用制度',
                    date_basis TEXT NOT NULL DEFAULT '申请日',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (kb_id, policy_code),
                    FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_documents_kb
                    ON documents(kb_id);

                CREATE TABLE IF NOT EXISTS document_versions (
                    version_id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    kb_id TEXT NOT NULL,
                    version_label TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    file_format TEXT NOT NULL,
                    file_size INTEGER NOT NULL CHECK(file_size >= 0),
                    content_sha256 TEXT NOT NULL,
                    save_path TEXT NOT NULL,
                    effective_from TEXT,
                    effective_to TEXT,
                    index_status TEXT NOT NULL
                        CHECK(index_status IN (
                            'queued', 'parsing', 'indexing',
                            'ready', 'failed', 'deleted'
                        )),
                    error_message TEXT,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    rule_count INTEGER NOT NULL DEFAULT 0,
                    attempt_count INTEGER NOT NULL DEFAULT 1,
                    uploaded_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(doc_id) REFERENCES documents(doc_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(uploaded_by) REFERENCES users(user_id)
                );
                -- 按知识库维度限制已就绪版本内容去重：同库不可重复，跨库互不泄露
                CREATE UNIQUE INDEX IF NOT EXISTS idx_versions_kb_sha_ready
                    ON document_versions(kb_id, content_sha256)
                    WHERE index_status = 'ready';
                CREATE INDEX IF NOT EXISTS idx_versions_kb_status
                    ON document_versions(kb_id, index_status);
                CREATE INDEX IF NOT EXISTS idx_versions_doc
                    ON document_versions(doc_id);

                CREATE TABLE IF NOT EXISTS ingestion_jobs (
                    job_id TEXT PRIMARY KEY,
                    version_id TEXT NOT NULL,
                    kb_id TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    stage TEXT NOT NULL
                        CHECK(stage IN (
                            'queued', 'parsing', 'extracting_rules',
                            'indexing', 'completed', 'failed'
                        )),
                    status TEXT NOT NULL
                        CHECK(status IN ('running', 'completed', 'failed')),
                    error_message TEXT,
                    triggered_by TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    FOREIGN KEY(version_id) REFERENCES document_versions(version_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(triggered_by) REFERENCES users(user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_version
                    ON ingestion_jobs(version_id, attempt DESC);

                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id TEXT PRIMARY KEY,
                    version_id TEXT NOT NULL,
                    doc_id TEXT NOT NULL,
                    kb_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    clause_code TEXT NOT NULL DEFAULT '',
                    section_path TEXT NOT NULL DEFAULT '',
                    heading TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    parent_content TEXT NOT NULL,
                    line_start INTEGER NOT NULL,
                    line_end INTEGER NOT NULL,
                    vector_blob BLOB NOT NULL,
                    embedding_backend TEXT NOT NULL DEFAULT 'ngram_cosine',
                    FOREIGN KEY(version_id) REFERENCES document_versions(version_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(doc_id) REFERENCES documents(doc_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_chunks_version
                    ON chunks(version_id, chunk_index);
                CREATE INDEX IF NOT EXISTS idx_chunks_kb
                    ON chunks(kb_id);

                CREATE TABLE IF NOT EXISTS policy_rules (
                    rule_id TEXT PRIMARY KEY,
                    version_id TEXT NOT NULL,
                    doc_id TEXT NOT NULL,
                    kb_id TEXT NOT NULL,
                    chunk_id TEXT NOT NULL,
                    rule_type TEXT NOT NULL
                        CHECK(rule_type IN ('threshold', 'checklist')),
                    clause_code TEXT NOT NULL DEFAULT '',
                    section_path TEXT NOT NULL DEFAULT '',
                    subject TEXT NOT NULL,
                    metric_name TEXT NOT NULL DEFAULT '',
                    unit TEXT NOT NULL DEFAULT '',
                    operator TEXT NOT NULL DEFAULT '',
                    threshold_value REAL,
                    true_outcome TEXT NOT NULL DEFAULT '',
                    false_outcome TEXT NOT NULL DEFAULT '',
                    checklist_items_json TEXT NOT NULL DEFAULT '[]',
                    topic_keywords_json TEXT NOT NULL DEFAULT '[]',
                    source_excerpt TEXT NOT NULL,
                    confirmed INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY(version_id) REFERENCES document_versions(version_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(doc_id) REFERENCES documents(doc_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY(chunk_id) REFERENCES chunks(chunk_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_rules_version
                    ON policy_rules(version_id);

                CREATE TABLE IF NOT EXISTS chat_sessions (
                    session_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    kb_ids_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(user_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user
                    ON chat_sessions(user_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS chat_messages (
                    message_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    apply_date TEXT,
                    status TEXT NOT NULL DEFAULT 'answered',
                    response_mode TEXT NOT NULL DEFAULT 'retrieval_preview',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES chat_sessions(session_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session
                    ON chat_messages(session_id, created_at ASC);

                CREATE TABLE IF NOT EXISTS message_citations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT NOT NULL,
                    citation_index INTEGER NOT NULL,
                    chunk_id TEXT NOT NULL,
                    version_id TEXT NOT NULL,
                    doc_id TEXT NOT NULL,
                    kb_id TEXT NOT NULL,
                    doc_title TEXT NOT NULL,
                    policy_code TEXT NOT NULL,
                    version_label TEXT NOT NULL,
                    effective_from TEXT,
                    effective_to TEXT,
                    clause_code TEXT NOT NULL,
                    section_path TEXT NOT NULL,
                    line_start INTEGER NOT NULL,
                    line_end INTEGER NOT NULL,
                    excerpt TEXT NOT NULL,
                    FOREIGN KEY(message_id) REFERENCES chat_messages(message_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_citations_message
                    ON message_citations(message_id, citation_index ASC);

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_user_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    resource_type TEXT NOT NULL,
                    resource_id TEXT NOT NULL,
                    kb_id TEXT,
                    outcome TEXT NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_created
                    ON audit_logs(created_at DESC);
                """
            )
