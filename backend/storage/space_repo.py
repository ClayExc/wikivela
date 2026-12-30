"""知识库空间与成员授权仓储（RBAC 真源）。"""

from __future__ import annotations

from dataclasses import dataclass

from backend.storage.db import Database, utc_now_iso


@dataclass(frozen=True)
class KnowledgeBaseRecord:
    kb_id: str
    name: str
    description: str
    visibility: str
    created_by: str
    created_at: str


@dataclass(frozen=True)
class MembershipRecord:
    kb_id: str
    user_id: str
    username: str
    display_name: str
    department: str
    role: str
    granted_by: str
    granted_at: str


class SpaceRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row_to_kb(row) -> KnowledgeBaseRecord:
        return KnowledgeBaseRecord(
            kb_id=row["kb_id"],
            name=row["name"],
            description=row["description"],
            visibility=row["visibility"],
            created_by=row["created_by"],
            created_at=row["created_at"],
        )

    def create_kb(
        self,
        *,
        kb_id: str,
        name: str,
        description: str,
        visibility: str,
        created_by: str,
    ) -> KnowledgeBaseRecord:
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO knowledge_bases (
                    kb_id, name, description, visibility, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (kb_id, name, description, visibility, created_by, now),
            )
            # 创建者默认成为该知识库管理员
            conn.execute(
                """
                INSERT OR REPLACE INTO kb_memberships (
                    kb_id, user_id, role, granted_by, granted_at
                ) VALUES (?, ?, 'manager', ?, ?)
                """,
                (kb_id, created_by, created_by, now),
            )
        kb = self.get_kb(kb_id)
        assert kb is not None
        return kb

    def get_kb(self, kb_id: str) -> KnowledgeBaseRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM knowledge_bases WHERE kb_id = ?",
                (kb_id,),
            ).fetchone()
        return self._row_to_kb(row) if row else None

    def get_kb_by_name(self, name: str) -> KnowledgeBaseRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM knowledge_bases WHERE name = ?",
                (name,),
            ).fetchone()
        return self._row_to_kb(row) if row else None

    def list_kbs_for_user(
        self, *, user_id: str, is_admin: bool
    ) -> list[dict]:
        """返回用户有权访问的知识库及文档统计。"""

        with self.db.connect() as conn:
            if is_admin:
                rows = conn.execute(
                    """
                    SELECT
                        kb.*,
                        COALESCE(m.role, 'manager') AS user_role,
                        (SELECT COUNT(*) FROM document_versions dv
                         WHERE dv.kb_id = kb.kb_id AND dv.index_status = 'ready') AS ready_versions,
                        (SELECT COUNT(*) FROM document_versions dv
                         WHERE dv.kb_id = kb.kb_id AND dv.index_status = 'failed') AS failed_versions,
                        (SELECT COUNT(*) FROM kb_memberships km
                         WHERE km.kb_id = kb.kb_id) AS member_count
                    FROM knowledge_bases kb
                    LEFT JOIN kb_memberships m
                        ON m.kb_id = kb.kb_id AND m.user_id = ?
                    ORDER BY kb.created_at ASC
                    """,
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT
                        kb.*,
                        m.role AS user_role,
                        (SELECT COUNT(*) FROM document_versions dv
                         WHERE dv.kb_id = kb.kb_id AND dv.index_status = 'ready') AS ready_versions,
                        (SELECT COUNT(*) FROM document_versions dv
                         WHERE dv.kb_id = kb.kb_id AND dv.index_status = 'failed') AS failed_versions,
                        (SELECT COUNT(*) FROM kb_memberships km
                         WHERE km.kb_id = kb.kb_id) AS member_count
                    FROM knowledge_bases kb
                    JOIN kb_memberships m
                        ON m.kb_id = kb.kb_id AND m.user_id = ?
                    ORDER BY kb.created_at ASC
                    """,
                    (user_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def get_authorized_kb_ids(
        self, *, user_id: str, is_admin: bool
    ) -> set[str]:
        """实时查询当前用户有读权限的 kb_id 集合（不缓存，撤权即时生效）。"""

        with self.db.connect() as conn:
            if is_admin:
                rows = conn.execute(
                    "SELECT kb_id FROM knowledge_bases"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT kb_id FROM kb_memberships WHERE user_id = ?",
                    (user_id,),
                ).fetchall()
        return {row["kb_id"] for row in rows}

    def get_user_kb_role(
        self, *, kb_id: str, user_id: str, is_admin: bool
    ) -> str | None:
        if is_admin:
            return "manager" if self.get_kb(kb_id) else None
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT role FROM kb_memberships WHERE kb_id = ? AND user_id = ?",
                (kb_id, user_id),
            ).fetchone()
        return row["role"] if row else None

    def grant_membership(
        self,
        *,
        kb_id: str,
        user_id: str,
        role: str,
        granted_by: str,
    ) -> None:
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO kb_memberships (kb_id, user_id, role, granted_by, granted_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(kb_id, user_id) DO UPDATE SET
                    role = excluded.role,
                    granted_by = excluded.granted_by,
                    granted_at = excluded.granted_at
                """,
                (kb_id, user_id, role, granted_by, now),
            )

    def revoke_membership(self, *, kb_id: str, user_id: str) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute(
                "DELETE FROM kb_memberships WHERE kb_id = ? AND user_id = ?",
                (kb_id, user_id),
            )
        return cur.rowcount > 0

    def list_members(self, kb_id: str) -> list[MembershipRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    m.kb_id, m.user_id, m.role, m.granted_by, m.granted_at,
                    u.username, u.display_name, u.department
                FROM kb_memberships m
                JOIN users u ON u.user_id = m.user_id
                WHERE m.kb_id = ?
                ORDER BY m.role DESC, u.username ASC
                """,
                (kb_id,),
            ).fetchall()
        return [
            MembershipRecord(
                kb_id=r["kb_id"],
                user_id=r["user_id"],
                username=r["username"],
                display_name=r["display_name"],
                department=r["department"],
                role=r["role"],
                granted_by=r["granted_by"],
                granted_at=r["granted_at"],
            )
            for r in rows
        ]
