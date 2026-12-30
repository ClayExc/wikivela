"""轻量治理审计仓储（只记录操作元信息，严禁写入受限原文）。"""

from __future__ import annotations

import json
from typing import Any

from backend.storage.db import Database, utc_now_iso


class AuditRepository:
    def __init__(self, db: Database):
        self.db = db

    def record(
        self,
        *,
        actor_user_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        outcome: str,
        kb_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    actor_user_id, action, resource_type, resource_id,
                    kb_id, outcome, detail_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    actor_user_id,
                    action,
                    resource_type,
                    resource_id,
                    kb_id,
                    outcome,
                    json.dumps(detail or {}, ensure_ascii=False),
                    now,
                ),
            )

    def list_recent(self, *, limit: int = 50) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT a.*, u.username AS actor_username, u.display_name AS actor_name
                FROM audit_logs a
                LEFT JOIN users u ON u.user_id = a.actor_user_id
                ORDER BY a.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        items = []
        for r in rows:
            item = dict(r)
            item["detail"] = json.loads(item.pop("detail_json") or "{}")
            items.append(item)
        return items
