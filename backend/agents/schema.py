"""v0.5 业务助手、运行记录、审批、个人偏好与 MCP 服务幂等表初始化。"""

from __future__ import annotations

from backend.storage.db import Database


def init_agents_schema(db: Database) -> None:
    """幂等创建 v0.5 所需表结构，不修改或删除任何既有表。"""

    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS agents (
                agent_id TEXT PRIMARY KEY,
                revision INTEGER NOT NULL DEFAULT 1,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                instructions TEXT NOT NULL DEFAULT '',
                starter_prompts_json TEXT NOT NULL DEFAULT '[]',
                scope_type TEXT NOT NULL DEFAULT 'personal'
                    CHECK(scope_type IN ('personal', 'kb_shared')),
                owner_user_id TEXT NOT NULL,
                kb_ids_json TEXT NOT NULL DEFAULT '[]',
                document_ids_json TEXT NOT NULL DEFAULT '[]',
                allowed_tools_json TEXT NOT NULL DEFAULT '[]',
                mcp_server_ids_json TEXT NOT NULL DEFAULT '[]',
                max_steps INTEGER NOT NULL DEFAULT 4,
                timeout_seconds INTEGER NOT NULL DEFAULT 30,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'disabled')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(owner_user_id) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_agents_owner ON agents(owner_user_id);
            CREATE INDEX IF NOT EXISTS idx_agents_status ON agents(status);

            CREATE TABLE IF NOT EXISTS agent_runs (
                run_id TEXT PRIMARY KEY,
                idempotency_key TEXT,
                agent_id TEXT NOT NULL,
                agent_revision INTEGER NOT NULL,
                user_id TEXT NOT NULL,
                session_id TEXT,
                channel_type TEXT NOT NULL DEFAULT 'web',
                channel_id TEXT,
                query TEXT NOT NULL,
                authorized_kb_ids_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL
                    CHECK(status IN (
                        'running', 'awaiting_approval', 'completed',
                        'failed', 'cancelled', 'stopped_limit'
                    )),
                stop_reason TEXT,
                answer TEXT NOT NULL DEFAULT '',
                citations_json TEXT NOT NULL DEFAULT '[]',
                steps_json TEXT NOT NULL DEFAULT '[]',
                usage_json TEXT NOT NULL DEFAULT '{}',
                error_message TEXT,
                elapsed_ms REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(agent_id) REFERENCES agents(agent_id)
                    ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_runs_idem
                ON agent_runs(user_id, idempotency_key)
                WHERE idempotency_key IS NOT NULL;
            CREATE INDEX IF NOT EXISTS idx_agent_runs_user
                ON agent_runs(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_agent_runs_agent
                ON agent_runs(agent_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS agent_approvals (
                approval_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                target_kb_id TEXT,
                target_summary TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'approved', 'rejected', 'executed')),
                result_json TEXT,
                created_at TEXT NOT NULL,
                decided_at TEXT,
                FOREIGN KEY(run_id) REFERENCES agent_runs(run_id)
                    ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_agent_approvals_run
                ON agent_approvals(run_id);

            CREATE TABLE IF NOT EXISTS agent_session_summaries (
                summary_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                summary_text TEXT NOT NULL,
                source_kb_ids_json TEXT NOT NULL DEFAULT '[]',
                citations_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL,
                UNIQUE(session_id, agent_id, user_id),
                FOREIGN KEY(agent_id) REFERENCES agents(agent_id)
                    ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS user_preferences (
                pref_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                pref_key TEXT NOT NULL,
                pref_value TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, pref_key),
                FOREIGN KEY(user_id) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS mcp_servers (
                server_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                endpoint_url TEXT NOT NULL,
                credential_alias TEXT NOT NULL DEFAULT '',
                transport TEXT NOT NULL DEFAULT 'streamable_http',
                enabled INTEGER NOT NULL DEFAULT 0,
                allowed_tools_json TEXT NOT NULL DEFAULT '[]',
                discovered_tools_json TEXT NOT NULL DEFAULT '[]',
                last_tested_at TEXT,
                last_error TEXT,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(created_by) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );
            """
        )
