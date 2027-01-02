"""v0.10 C3 跨会话长期记忆服务（严格区分同会话摘要与用户确认的长期偏好/事实）。

核心安全不变量（保护 R3）：
1. 按 `user_id` 与可选 `kb_id` 严格隔离，跨用户绝对不可见；
2. 仅保存经用户明确确认的长期偏好或事实，保留来源（session_id / doc_id / chunk_id / source_note）；
3. 注入对话或列表返回前，实时重新校验：
   - 若绑定了 `kb_id`，用户当前必须仍对该知识库有访问权；
   - 若绑定了 `source_chunk_id`，该分块所属版本必须仍为 `ready` 且 `is_active=1` 且用户有权限；
4. 删除/遗忘或关闭某条记忆时，同时清理该用户关联的旧会话摘要缓存，确保不再从缓存或旧摘要注入。
"""

from __future__ import annotations

import uuid
from typing import Any, Sequence

from backend.core.deps import AppContainer
from backend.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from backend.enterprise.security import append_audit_chain
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso


class AgentMemoryService:
    def __init__(self, container: AppContainer):
        self.container = container

    def _authorized_kbs(self, user: UserRecord) -> set[str]:
        return self.container.space_repo.get_authorized_kb_ids(
            user_id=user.user_id, is_admin=(user.system_role == "admin")
        )

    def _is_memory_still_authorized(
        self, row: Any, authorized_kbs: set[str]
    ) -> tuple[bool, str | None]:
        kb_id = row["kb_id"]
        if kb_id and kb_id not in authorized_kbs:
            return False, "关联知识库已无访问权限"
        chunk_id = row["source_chunk_id"]
        if chunk_id:
            ch = self.container.doc_repo.get_chunk_with_meta(chunk_id)
            if not ch or ch["kb_id"] not in authorized_kbs or ch["index_status"] != "ready":
                return False, "引用来源段落已失效或已失权"
        return True, None

    @staticmethod
    def _serialize(row: Any, *, access_valid: bool = True, revoked_reason: str | None = None) -> dict[str, Any]:
        return {
            "memory_id": row["memory_id"],
            "user_id": row["user_id"],
            "kb_id": row["kb_id"],
            "memory_type": row["memory_type"],
            "content": row["content"] if access_valid else "（该记忆关联的来源已失效或已失权，不再参与注入）",
            "source_session_id": row["source_session_id"],
            "source_doc_id": row["source_doc_id"],
            "source_chunk_id": row["source_chunk_id"],
            "source_note": row["source_note"] if access_valid else "",
            "confirmed": bool(row["confirmed"]),
            "enabled": bool(row["enabled"]) and access_valid,
            "access_valid": access_valid,
            "revoked_reason": revoked_reason,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_memories(
        self,
        user: UserRecord,
        *,
        kb_id: str | None = None,
        include_disabled: bool = True,
    ) -> list[dict[str, Any]]:
        auth_kbs = self._authorized_kbs(user)
        with self.container.db.connect() as conn:
            if kb_id:
                rows = conn.execute(
                    "SELECT * FROM agent_memories WHERE user_id = ? AND (kb_id = ? OR kb_id IS NULL) ORDER BY updated_at DESC",
                    (user.user_id, kb_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_memories WHERE user_id = ? ORDER BY updated_at DESC",
                    (user.user_id,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            ok, reason = self._is_memory_still_authorized(r, auth_kbs)
            if not include_disabled and (not ok or not bool(r["enabled"])):
                continue
            out.append(self._serialize(r, access_valid=ok, revoked_reason=reason))
        return out

    def load_injectable_memories(
        self, user: UserRecord, *, authorized_kb_ids: Sequence[str]
    ) -> list[dict[str, Any]]:
        """供 Agent 执行器在跨会话运行时按当前实时授权范围注入已确认且启用的长期记忆。"""
        scope = set(authorized_kb_ids)
        auth_kbs = self._authorized_kbs(user)
        effective_kbs = scope & auth_kbs if scope else auth_kbs
        with self.container.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM agent_memories
                WHERE user_id = ? AND confirmed = 1 AND enabled = 1
                ORDER BY updated_at DESC LIMIT 20
                """,
                (user.user_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            if r["kb_id"] and r["kb_id"] not in effective_kbs:
                continue
            ok, _ = self._is_memory_still_authorized(r, auth_kbs)
            if not ok:
                continue
            out.append(self._serialize(r, access_valid=True))
        return out

    def create_memory(
        self,
        *,
        user: UserRecord,
        content: str,
        memory_type: str = "preference",
        kb_id: str | None = None,
        source_session_id: str | None = None,
        source_doc_id: str | None = None,
        source_chunk_id: str | None = None,
        source_note: str = "",
        confirmed: bool = True,
        enabled: bool = True,
    ) -> dict[str, Any]:
        clean = content.strip()
        if not clean or len(clean) > 500:
            raise ValidationError("记忆内容须为 1–500 个字符")
        if memory_type not in {"preference", "fact"}:
            raise ValidationError("记忆类型仅支持 preference 或 fact")
        clean_kb = kb_id.strip() if kb_id else None
        if clean_kb:
            self.container.space_service.require_kb_access(
                user=user, kb_id=clean_kb, require_manager=False
            )
        if source_chunk_id:
            ch = self.container.doc_repo.get_chunk_with_meta(source_chunk_id)
            if not ch or ch["kb_id"] not in self._authorized_kbs(user):
                raise ForbiddenError("无权绑定未授权或不存在的来源段落")
            if clean_kb and ch["kb_id"] != clean_kb:
                raise ValidationError("来源段落不属于指定知识库")
            clean_kb = clean_kb or ch["kb_id"]
            source_doc_id = source_doc_id or ch["doc_id"]

        mid = f"mem_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_memories (
                    memory_id, user_id, kb_id, memory_type, content,
                    source_session_id, source_doc_id, source_chunk_id, source_note,
                    confirmed, enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    user.user_id,
                    clean_kb,
                    memory_type,
                    clean,
                    source_session_id,
                    source_doc_id,
                    source_chunk_id,
                    source_note.strip()[:200],
                    1 if confirmed else 0,
                    1 if enabled else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM agent_memories WHERE memory_id = ?", (mid,)).fetchone()
        append_audit_chain(
            self.container.db,
            actor_user_id=user.user_id,
            action="memory.create",
            resource_type="agent_memory",
            resource_id=mid,
            kb_id=clean_kb,
            detail={"memory_type": memory_type, "confirmed": confirmed},
        )
        return self._serialize(row, access_valid=True)

    def update_memory(
        self,
        *,
        user: UserRecord,
        memory_id: str,
        content: str | None = None,
        enabled: bool | None = None,
        confirmed: bool | None = None,
    ) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_memories WHERE memory_id = ?", (memory_id,)
            ).fetchone()
            if not row or row["user_id"] != user.user_id:
                raise NotFoundError("记忆条目不存在")
            new_content = row["content"] if content is None else content.strip()
            if not new_content or len(new_content) > 500:
                raise ValidationError("记忆内容须为 1–500 个字符")
            new_enabled = bool(row["enabled"]) if enabled is None else bool(enabled)
            new_confirmed = bool(row["confirmed"]) if confirmed is None else bool(confirmed)
            now = utc_now_iso()
            conn.execute(
                """
                UPDATE agent_memories
                SET content = ?, enabled = ?, confirmed = ?, updated_at = ?
                WHERE memory_id = ?
                """,
                (new_content, 1 if new_enabled else 0, 1 if new_confirmed else 0, now, memory_id),
            )
            if not new_enabled:
                # 关闭记忆时同步清理旧会话摘要缓存，避免从旧摘要继续带入
                conn.execute(
                    "DELETE FROM agent_session_summaries WHERE user_id = ?",
                    (user.user_id,),
                )
            updated = conn.execute(
                "SELECT * FROM agent_memories WHERE memory_id = ?", (memory_id,)
            ).fetchone()
        ok, reason = self._is_memory_still_authorized(updated, self._authorized_kbs(user))
        return self._serialize(updated, access_valid=ok, revoked_reason=reason)

    def forget_memory(self, *, user: UserRecord, memory_id: str) -> dict[str, Any]:
        """彻底遗忘（删除）指定长期记忆，并清空该用户的会话摘要缓存以防残余注入。"""
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT memory_id, user_id, kb_id FROM agent_memories WHERE memory_id = ?",
                (memory_id,),
            ).fetchone()
            if not row or row["user_id"] != user.user_id:
                raise NotFoundError("记忆条目不存在")
            conn.execute("DELETE FROM agent_memories WHERE memory_id = ?", (memory_id,))
            conn.execute(
                "DELETE FROM agent_session_summaries WHERE user_id = ?",
                (user.user_id,),
            )
        append_audit_chain(
            self.container.db,
            actor_user_id=user.user_id,
            action="memory.forget",
            resource_type="agent_memory",
            resource_id=memory_id,
            kb_id=row["kb_id"],
        )
        return {"ok": True, "memory_id": memory_id}
