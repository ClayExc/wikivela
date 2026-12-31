"""v0.6 数据源、增量条目追踪、API Key 与渠道幂等表初始化。"""

from __future__ import annotations

from backend.storage.db import Database


def init_integrations_schema(db: Database) -> None:
    """幂等创建 v0.6 数据源、开放接口与渠道表，不修改既有表结构。"""

    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sync_sources (
                source_id TEXT PRIMARY KEY,
                kb_id TEXT NOT NULL,
                name TEXT NOT NULL,
                connector_kind TEXT NOT NULL
                    CHECK(connector_kind IN ('feishu-wiki', 'feishu-drive', 'confluence', 'gitlab')),
                host TEXT NOT NULL DEFAULT '',
                root_id TEXT NOT NULL,
                branch_ref TEXT NOT NULL DEFAULT 'main',
                folder_path TEXT NOT NULL DEFAULT '',
                credential_alias TEXT NOT NULL DEFAULT 'DEFAULT',
                delete_policy TEXT NOT NULL DEFAULT 'retain'
                    CHECK(delete_policy IN ('retain', 'quarantine')),
                schedule_interval_sec INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                sync_generation INTEGER NOT NULL DEFAULT 0,
                owner_user_id TEXT NOT NULL,
                last_sync_at TEXT,
                last_success_at TEXT,
                last_status TEXT NOT NULL DEFAULT 'idle',
                last_summary_json TEXT NOT NULL DEFAULT '{}',
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                    ON DELETE CASCADE,
                FOREIGN KEY(owner_user_id) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_sync_sources_kb ON sync_sources(kb_id);

            CREATE TABLE IF NOT EXISTS sync_items (
                item_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                kb_id TEXT NOT NULL,
                external_key TEXT NOT NULL,
                resource_ref TEXT NOT NULL,
                doc_id TEXT,
                title TEXT NOT NULL,
                content_sha256 TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'synced'
                    CHECK(state IN ('synced', 'local_modified', 'quarantined', 'source_deleted', 'failed')),
                last_seen_gen INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                updated_at TEXT NOT NULL,
                UNIQUE(source_id, external_key),
                FOREIGN KEY(source_id) REFERENCES sync_sources(source_id)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_sync_items_source ON sync_items(source_id, state);

            CREATE TABLE IF NOT EXISTS api_keys (
                key_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                key_prefix TEXT NOT NULL,
                key_hash TEXT NOT NULL UNIQUE,
                owner_user_id TEXT NOT NULL,
                scopes_json TEXT NOT NULL DEFAULT '["agent:run"]',
                kb_ids_json TEXT NOT NULL DEFAULT '[]',
                agent_id TEXT,
                rate_limit_rpm INTEGER NOT NULL DEFAULT 30,
                expires_at TEXT,
                revoked_at TEXT,
                last_used_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(owner_user_id) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_api_keys_owner ON api_keys(owner_user_id);

            CREATE TABLE IF NOT EXISTS channels (
                channel_id TEXT PRIMARY KEY,
                channel_type TEXT NOT NULL
                    CHECK(channel_type IN ('web_embed', 'wecom_bot', 'feishu_bot')),
                name TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                kb_ids_json TEXT NOT NULL DEFAULT '[]',
                secret_alias TEXT NOT NULL DEFAULT '',
                rate_limit_rpm INTEGER NOT NULL DEFAULT 30,
                allow_anonymous INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(created_by) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS channel_dedup (
                channel_id TEXT NOT NULL,
                event_key TEXT NOT NULL,
                response_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(channel_id, event_key)
            );
            """
        )
