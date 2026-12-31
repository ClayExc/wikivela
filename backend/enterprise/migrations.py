"""v0.7 版本化数据库迁移引擎（schema_migrations，含校验和与幂等升级验证）。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from backend.storage.db import Database, utc_now_iso


@dataclass(frozen=True)
class MigrationSpec:
    version: str
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.strip().encode("utf-8")).hexdigest()[:16]


ENTERPRISE_MIGRATIONS: tuple[MigrationSpec, ...] = (
    MigrationSpec(
        version="0001",
        name="enterprise_sso_and_department_rbac",
        sql="""
        CREATE TABLE IF NOT EXISTS sso_providers (
            provider_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            protocol TEXT NOT NULL DEFAULT 'oidc'
                CHECK(protocol IN ('oidc', 'oauth2')),
            issuer_url TEXT NOT NULL DEFAULT '',
            authorization_endpoint TEXT NOT NULL,
            token_endpoint TEXT NOT NULL,
            userinfo_endpoint TEXT NOT NULL,
            client_id TEXT NOT NULL,
            client_secret_alias TEXT NOT NULL DEFAULT '',
            scopes TEXT NOT NULL DEFAULT 'openid profile email',
            default_department TEXT NOT NULL DEFAULT '企业成员',
            auto_provision INTEGER NOT NULL DEFAULT 1,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sso_states (
            state TEXT PRIMARY KEY,
            provider_id TEXT NOT NULL,
            nonce TEXT NOT NULL,
            code_verifier TEXT NOT NULL,
            redirect_uri TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            consumed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY(provider_id) REFERENCES sso_providers(provider_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_sso_states_exp ON sso_states(expires_at);

        CREATE TABLE IF NOT EXISTS department_kb_bindings (
            binding_id TEXT PRIMARY KEY,
            department TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('reader', 'manager')),
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(department, kb_id),
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_dept_kb_dept ON department_kb_bindings(department);
        """,
    ),
    MigrationSpec(
        version="0002",
        name="persistent_rate_limit_and_audit_chain",
        sql="""
        CREATE TABLE IF NOT EXISTS rate_limit_buckets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bucket_key TEXT NOT NULL,
            hit_ts REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ratelimit_bucket_ts
            ON rate_limit_buckets(bucket_key, hit_ts);

        CREATE TABLE IF NOT EXISTS enterprise_audit_chain (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_user_id TEXT,
            action TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            kb_id TEXT,
            outcome TEXT NOT NULL,
            detail_json TEXT NOT NULL DEFAULT '{}',
            prev_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_audit_chain_action
            ON enterprise_audit_chain(action, created_at DESC);
        """,
    ),
    MigrationSpec(
        version="0003",
        name="async_ingestion_batches",
        sql="""
        CREATE TABLE IF NOT EXISTS ingestion_batches (
            batch_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            actor_user_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued', 'running', 'completed', 'partial_failed', 'failed')),
            total_files INTEGER NOT NULL DEFAULT 0,
            succeeded_files INTEGER NOT NULL DEFAULT 0,
            failed_files INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_ingest_batches_kb
            ON ingestion_batches(kb_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS ingestion_batch_items (
            item_id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_format TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            staged_path TEXT NOT NULL,
            title_override TEXT,
            tags_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued', 'running', 'ready', 'failed')),
            doc_id TEXT,
            version_id TEXT,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            error_message TEXT,
            elapsed_ms REAL NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(batch_id) REFERENCES ingestion_batches(batch_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_ingest_items_batch
            ON ingestion_batch_items(batch_id);
        """,
    ),
)


def apply_enterprise_migrations(db: Database) -> list[str]:
    """按版本号顺序幂等执行企业级迁移，并记录校验和。"""
    applied_now: list[str] = []
    with db.connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        existing = {
            r["version"]: r["checksum"]
            for r in conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
        }
        for mig in ENTERPRISE_MIGRATIONS:
            if mig.version in existing:
                if existing[mig.version] != mig.checksum:
                    raise RuntimeError(
                        f"迁移脚本 {mig.version} ({mig.name}) 校验和不匹配，拒绝继续升级"
                    )
                continue
            conn.executescript(mig.sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                (mig.version, mig.name, mig.checksum, utc_now_iso()),
            )
            applied_now.append(mig.version)
    return applied_now


def list_migrations(db: Database) -> list[dict[str, str]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version ASC"
        ).fetchall()
    return [dict(r) for r in rows]
