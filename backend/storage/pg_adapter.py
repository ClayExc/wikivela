"""v1.0 D1 可选 PostgreSQL + pgvector 双后端适配层（保留 SQLite WAL 为默认零依赖路径）。

职责与覆盖边界说明：
- 默认路径（`WIKIVELA_DB_BACKEND=sqlite`）：SQLite WAL + 按版本增量倒排/延迟合并 BLAS 向量矩阵 + 本地/S3 对象存储；
- 扩展路径（`WIKIVELA_DB_BACKEND=postgres`）：PostgreSQL 16 + `pgvector`（HNSW 向量索引）+ `tsvector` 全文索引 + S3/MinIO 对象存储；
- 通过抽取确有差异的数据库方言/连接/向量检索操作，避免复制上层业务服务代码。
"""

from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, Sequence

import numpy as np

PGVECTOR_SCHEMA_DDL = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS pg_schema_migrations (
    version TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pg_chunk_vectors (
    chunk_id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    kb_id TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    content_tsv tsvector NOT NULL,
    embedding vector(256) NOT NULL,
    embedding_backend TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pg_dual_index_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    active_version_id TEXT NOT NULL,
    chunk_count INTEGER NOT NULL,
    chunk_fingerprint TEXT NOT NULL,
    switched_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_pg_chunk_vec_kb_ver
    ON pg_chunk_vectors (kb_id, version_id, is_active);
CREATE INDEX IF NOT EXISTS idx_pg_chunk_vec_tsv
    ON pg_chunk_vectors USING GIN (content_tsv);
CREATE INDEX IF NOT EXISTS idx_pg_chunk_vec_hnsw
    ON pg_chunk_vectors USING hnsw (embedding vector_cosine_ops);
"""


def translate_qmark_to_pyformat(sql: str) -> str:
    """将 SQLite `?` 占位符安全转换为 PostgreSQL `%s`（跳过单引号字符串字面量内的问号）。"""
    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def format_pgvector_literal(vec: np.ndarray | Sequence[float]) -> str:
    arr = np.asarray(vec, dtype=np.float32).ravel()
    return "[" + ",".join(f"{float(x):.6f}" for x in arr) + "]"


def pgvector_ddl_checksum() -> str:
    return hashlib.sha256(PGVECTOR_SCHEMA_DDL.strip().encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class DualBackendCapabilities:
    db_backend: str
    vector_backend: str
    blob_backend: str
    driver_installed: bool
    ddl_checksum: str


def inspect_backend_capabilities(
    *, db_backend: str = "sqlite", blob_backend: str = "local"
) -> DualBackendCapabilities:
    try:
        import psycopg  # type: ignore[import-not-found]  # noqa: F401

        has_pg = True
    except ImportError:
        has_pg = False
    return DualBackendCapabilities(
        db_backend=db_backend,
        vector_backend="pgvector_hnsw" if db_backend == "postgres" else "local_incremental_blas",
        blob_backend=blob_backend,
        driver_installed=True if db_backend == "sqlite" else has_pg,
        ddl_checksum=pgvector_ddl_checksum(),
    )


class PostgresAdapter:
    """PostgreSQL + pgvector 轻量适配器（支持参数转换、迁移校验、向量与全文授权检索）。"""

    def __init__(self, dsn: str):
        self.dsn = dsn.strip()
        if not self.dsn:
            raise ValueError("启用 PostgreSQL 后端必须提供 WIKIVELA_PG_DSN")

    @contextmanager
    def connect(self) -> Iterator[Any]:
        try:
            import psycopg  # type: ignore[import-not-found]
            from psycopg.rows import dict_row  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "未安装 psycopg 驱动，请执行 `uv pip install psycopg[binary]` 后启用 PostgreSQL 后端"
            ) from exc

        conn = psycopg.connect(self.dsn, row_factory=dict_row)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize_pgvector_index(self) -> dict[str, Any]:
        """幂等初始化 pgvector 扩展、向量/全文索引表并登记校验和。"""
        csum = pgvector_ddl_checksum()
        with self.connect() as conn:
            conn.execute(PGVECTOR_SCHEMA_DDL)
            existing = conn.execute(
                "SELECT checksum FROM pg_schema_migrations WHERE version = %s",
                ("pg_0001",),
            ).fetchone()
            if existing and existing["checksum"] != csum:
                raise RuntimeError("PostgreSQL pgvector 迁移校验和不匹配，拒绝继续")
            if not existing:
                conn.execute(
                    "INSERT INTO pg_schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                    ("pg_0001", "pgvector_hnsw_and_fts", csum),
                )
        return {"ok": True, "version": "pg_0001", "checksum": csum}

    def upsert_chunk_vector(
        self,
        *,
        chunk_id: str,
        version_id: str,
        doc_id: str,
        kb_id: str,
        content_text: str,
        vector: np.ndarray,
        embedding_backend: str,
    ) -> None:
        vec_lit = format_pgvector_literal(vector)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO pg_chunk_vectors (
                    chunk_id, version_id, doc_id, kb_id, content_tsv, embedding, embedding_backend
                ) VALUES (%s, %s, %s, %s, to_tsvector('simple', %s), %s::vector, %s)
                ON CONFLICT (chunk_id) DO UPDATE SET
                    version_id = excluded.version_id,
                    content_tsv = excluded.content_tsv,
                    embedding = excluded.embedding,
                    embedding_backend = excluded.embedding_backend,
                    updated_at = NOW()
                """,
                (chunk_id, version_id, doc_id, kb_id, content_text, vec_lit, embedding_backend),
            )

    def search_authorized_hybrid(
        self,
        *,
        query_text: str,
        query_vector: np.ndarray,
        authorized_version_ids: Sequence[str],
        top_k: int = 12,
    ) -> list[dict[str, Any]]:
        """先按授权 version_id 白名单过滤，再执行 pgvector 余弦相似度与全文检索融合。"""
        vids = list(dict.fromkeys(authorized_version_ids))
        if not vids:
            return []
        vec_lit = format_pgvector_literal(query_vector)
        safe_q = re.sub(r"[^\w\u4e00-\u9fff]+", " ", query_text).strip()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT chunk_id, version_id, doc_id, kb_id,
                       1 - (embedding <=> %s::vector) AS dense_score,
                       ts_rank(content_tsv, plainto_tsquery('simple', %s)) AS sparse_score
                FROM pg_chunk_vectors
                WHERE version_id = ANY(%s) AND is_active = TRUE
                ORDER BY (1 - (embedding <=> %s::vector)) + ts_rank(content_tsv, plainto_tsquery('simple', %s)) DESC
                LIMIT %s
                """,
                (vec_lit, safe_q, vids, vec_lit, safe_q, max(1, min(50, int(top_k)))),
            ).fetchall()
        return [dict(r) for r in rows]

    def atomic_switch_doc_version(
        self,
        *,
        snapshot_id: str,
        doc_id: str,
        old_version_id: str | None,
        new_version_id: str,
        expected_chunk_count: int,
        chunk_fingerprint: str,
    ) -> dict[str, Any]:
        """PostgreSQL 单事务校验新版本 tsvector 与 pgvector 行数对齐后原子切换 is_active，杜绝新旧混用。"""
        with self.connect() as conn:
            cnt_row = conn.execute(
                """
                SELECT COUNT(*) AS c FROM pg_chunk_vectors
                WHERE doc_id = %s AND version_id = %s
                  AND content_tsv IS NOT NULL AND embedding IS NOT NULL
                """,
                (doc_id, new_version_id),
            ).fetchone()
            actual = int(cnt_row["c"]) if cnt_row else 0
            if actual != expected_chunk_count:
                raise RuntimeError(
                    f"PostgreSQL 双索引行数校验失败（期望 {expected_chunk_count}，实际 {actual}），已中止切换"
                )
            if old_version_id:
                conn.execute(
                    "UPDATE pg_chunk_vectors SET is_active = FALSE, updated_at = NOW() WHERE doc_id = %s AND version_id = %s",
                    (doc_id, old_version_id),
                )
            conn.execute(
                "UPDATE pg_chunk_vectors SET is_active = TRUE, updated_at = NOW() WHERE doc_id = %s AND version_id = %s",
                (doc_id, new_version_id),
            )
            conn.execute(
                """
                INSERT INTO pg_dual_index_snapshots (
                    snapshot_id, doc_id, active_version_id, chunk_count, chunk_fingerprint
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (snapshot_id, doc_id, new_version_id, actual, chunk_fingerprint),
            )
        return {
            "ok": True,
            "snapshot_id": snapshot_id,
            "doc_id": doc_id,
            "active_version_id": new_version_id,
            "verified_chunks": actual,
        }
