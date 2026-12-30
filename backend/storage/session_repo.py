"""对话会话、消息与引用关联仓储。"""

from __future__ import annotations

import json
import uuid
from typing import Any

from backend.storage.db import Database, utc_now_iso


class SessionRepository:
    def __init__(self, db: Database):
        self.db = db

    def get_session(self, session_id: str) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM chat_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["kb_ids"] = json.loads(data.pop("kb_ids_json") or "[]")
        return data

    def ensure_session(
        self,
        *,
        session_id: str | None,
        user_id: str,
        title: str,
        kb_ids: list[str],
    ) -> dict:
        now = utc_now_iso()
        if session_id:
            existing = self.get_session(session_id)
            if existing:
                with self.db.connect() as conn:
                    conn.execute(
                        """
                        UPDATE chat_sessions
                        SET kb_ids_json = ?, updated_at = ?
                        WHERE session_id = ?
                        """,
                        (json.dumps(kb_ids, ensure_ascii=False), now, session_id),
                    )
                updated = self.get_session(session_id)
                assert updated is not None
                return updated

        new_id = session_id or f"sess_{uuid.uuid4().hex[:12]}"
        clean_title = title.strip()[:48] or "新对话"
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_sessions (
                    session_id, user_id, title, kb_ids_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id,
                    user_id,
                    clean_title,
                    json.dumps(kb_ids, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        created = self.get_session(new_id)
        assert created is not None
        return created

    def list_sessions_for_user(self, user_id: str) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    s.*,
                    (SELECT COUNT(*) FROM chat_messages m WHERE m.session_id = s.session_id) AS message_count
                FROM chat_sessions s
                WHERE s.user_id = ?
                ORDER BY s.updated_at DESC
                """,
                (user_id,),
            ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["kb_ids"] = json.loads(item.pop("kb_ids_json") or "[]")
            result.append(item)
        return result

    def delete_session(self, *, session_id: str, user_id: str) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute(
                "DELETE FROM chat_sessions WHERE session_id = ? AND user_id = ?",
                (session_id, user_id),
            )
        return cur.rowcount > 0

    def append_exchange(
        self,
        *,
        session_id: str,
        user_query: str,
        apply_date: str | None,
        assistant_content: str,
        status: str,
        response_mode: str,
        metadata: dict[str, Any],
        citations: list[dict[str, Any]],
    ) -> tuple[str, str]:
        """在同一事务中原子写入用户提问、助手回答与引用来源映射。"""

        now = utc_now_iso()
        user_msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        asst_msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (
                    message_id, session_id, role, content, apply_date,
                    status, response_mode, metadata_json, created_at
                ) VALUES (?, ?, 'user', ?, ?, 'submitted', 'user', '{}', ?)
                """,
                (user_msg_id, session_id, user_query, apply_date, now),
            )
            conn.execute(
                """
                INSERT INTO chat_messages (
                    message_id, session_id, role, content, apply_date,
                    status, response_mode, metadata_json, created_at
                ) VALUES (?, ?, 'assistant', ?, ?, ?, ?, ?, ?)
                """,
                (
                    asst_msg_id,
                    session_id,
                    assistant_content,
                    apply_date,
                    status,
                    response_mode,
                    json.dumps(metadata, ensure_ascii=False),
                    now,
                ),
            )
            for cit in citations:
                conn.execute(
                    """
                    INSERT INTO message_citations (
                        message_id, citation_index, chunk_id, version_id, doc_id,
                        kb_id, doc_title, policy_code, version_label,
                        effective_from, effective_to, clause_code, section_path,
                        line_start, line_end, excerpt
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        asst_msg_id,
                        cit["citation_index"],
                        cit["chunk_id"],
                        cit["version_id"],
                        cit["doc_id"],
                        cit["kb_id"],
                        cit["doc_title"],
                        cit["policy_code"],
                        cit["version_label"],
                        cit.get("effective_from"),
                        cit.get("effective_to"),
                        cit["clause_code"],
                        cit["section_path"],
                        cit["line_start"],
                        cit["line_end"],
                        cit["excerpt"],
                    ),
                )
            conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?",
                (now, session_id),
            )
        return user_msg_id, asst_msg_id

    def get_messages_with_citations(self, session_id: str) -> list[dict]:
        """读取会话全部消息及关联引用（由服务层复查实时权限后再对外返回）。"""

        with self.db.connect() as conn:
            msg_rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE session_id = ?
                ORDER BY rowid ASC
                """,
                (session_id,),
            ).fetchall()
            if not msg_rows:
                return []
            msg_ids = [r["message_id"] for r in msg_rows]
            placeholders = ",".join("?" for _ in msg_ids)
            cit_rows = conn.execute(
                f"""
                SELECT
                    mc.*,
                    dv.index_status AS current_version_status
                FROM message_citations mc
                LEFT JOIN document_versions dv ON dv.version_id = mc.version_id
                WHERE mc.message_id IN ({placeholders})
                ORDER BY mc.citation_index ASC
                """,
                msg_ids,
            ).fetchall()

        citations_by_msg: dict[str, list[dict]] = {}
        for c in cit_rows:
            citations_by_msg.setdefault(c["message_id"], []).append(dict(c))

        result = []
        for m in msg_rows:
            item = dict(m)
            item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
            item["citations"] = citations_by_msg.get(m["message_id"], [])
            result.append(item)
        return result
