"""v0.6 SQLite 持久任务队列与执行事件幂等表初始化（N62/N65）。"""

from __future__ import annotations

from backend.storage.db import Database


def init_jobs_schema(db: Database) -> None:
    """幂等创建任务队列与脱敏事件表。"""

    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                job_type TEXT NOT NULL
                    CHECK(job_type IN ('source_sync', 'agent_scheduled')),
                resource_key TEXT NOT NULL,
                kb_id TEXT,
                owner_user_id TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK(status IN (
                        'queued', 'running', 'succeeded', 'failed',
                        'cancelled', 'paused_revoked'
                    )),
                trigger_mode TEXT NOT NULL DEFAULT 'immediate'
                    CHECK(trigger_mode IN ('immediate', 'once', 'recurring')),
                schedule_interval_sec INTEGER NOT NULL DEFAULT 0,
                next_run_at TEXT NOT NULL,
                idempotency_key TEXT,
                attempt INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 3,
                lease_owner TEXT,
                lease_expires_at TEXT,
                heartbeat_at TEXT,
                timeout_seconds INTEGER NOT NULL DEFAULT 120,
                progress_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT NOT NULL DEFAULT '{}',
                error_message TEXT,
                elapsed_ms REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(owner_user_id) REFERENCES users(user_id)
                    ON DELETE CASCADE
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_idem
                ON jobs(idempotency_key)
                WHERE idempotency_key IS NOT NULL;
            CREATE INDEX IF NOT EXISTS idx_jobs_status_next
                ON jobs(status, next_run_at);
            CREATE INDEX IF NOT EXISTS idx_jobs_resource
                ON jobs(resource_key, status);

            CREATE TABLE IF NOT EXISTS job_events (
                event_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                stage TEXT NOT NULL,
                level TEXT NOT NULL DEFAULT 'info'
                    CHECK(level IN ('info', 'warn', 'error')),
                message TEXT NOT NULL,
                detail_json TEXT NOT NULL DEFAULT '{}',
                elapsed_ms REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(job_id) REFERENCES jobs(job_id)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_job_events_job
                ON job_events(job_id, created_at ASC);
            """
        )
