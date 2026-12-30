"""用户与登录会话仓储。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from backend.storage.db import Database, utc_now_iso


@dataclass(frozen=True)
class UserRecord:
    user_id: str
    username: str
    display_name: str
    department: str
    system_role: str
    password_hash: str
    is_active: bool
    created_at: str


class AuthRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _row_to_user(row) -> UserRecord:
        return UserRecord(
            user_id=row["user_id"],
            username=row["username"],
            display_name=row["display_name"],
            department=row["department"],
            system_role=row["system_role"],
            password_hash=row["password_hash"],
            is_active=bool(row["is_active"]),
            created_at=row["created_at"],
        )

    def create_user(
        self,
        *,
        user_id: str,
        username: str,
        display_name: str,
        department: str,
        system_role: str,
        password_hash: str,
    ) -> UserRecord:
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO users (
                    user_id, username, display_name, department,
                    system_role, password_hash, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    user_id,
                    username,
                    display_name,
                    department,
                    system_role,
                    password_hash,
                    now,
                ),
            )
        user = self.get_by_id(user_id)
        assert user is not None
        return user

    def get_by_username(self, username: str) -> UserRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE username = ?",
                (username,),
            ).fetchone()
        return self._row_to_user(row) if row else None

    def get_by_id(self, user_id: str) -> UserRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return self._row_to_user(row) if row else None

    def list_users(self) -> list[UserRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM users ORDER BY system_role ASC, username ASC"
            ).fetchall()
        return [self._row_to_user(r) for r in rows]

    def count_users(self) -> int:
        with self.db.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        return int(row["c"]) if row else 0

    def create_session(
        self, *, token_hash: str, user_id: str, expires_at: str
    ) -> None:
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO auth_sessions (token_hash, user_id, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (token_hash, user_id, expires_at, now),
            )

    def get_user_by_token_hash(self, token_hash: str) -> UserRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT u.*, s.expires_at
                FROM auth_sessions s
                JOIN users u ON u.user_id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            expires_at = datetime.fromisoformat(row["expires_at"])
            if expires_at <= datetime.now(timezone.utc):
                conn.execute(
                    "DELETE FROM auth_sessions WHERE token_hash = ?",
                    (token_hash,),
                )
                return None
            if not row["is_active"]:
                return None
            return self._row_to_user(row)

    def delete_session(self, token_hash: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "DELETE FROM auth_sessions WHERE token_hash = ?",
                (token_hash,),
            )
