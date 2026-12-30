"""身份认证与会话校验服务。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.config import Settings
from backend.core.exceptions import AuthError, ForbiddenError
from backend.core.security import (
    generate_session_token,
    hash_token,
    verify_password,
)
from backend.storage.audit_repo import AuditRepository
from backend.storage.auth_repo import AuthRepository, UserRecord


class AuthService:
    def __init__(
        self,
        *,
        settings: Settings,
        auth_repo: AuthRepository,
        audit_repo: AuditRepository,
    ):
        self.settings = settings
        self.auth_repo = auth_repo
        self.audit_repo = audit_repo

    def login(self, *, username: str, password: str) -> tuple[str, str, UserRecord]:
        user = self.auth_repo.get_by_username(username.strip())
        if not user or not user.is_active or not verify_password(password, user.password_hash):
            self.audit_repo.record(
                actor_user_id=user.user_id if user else f"unknown:{username.strip()}",
                action="auth.login",
                resource_type="user",
                resource_id=username.strip(),
                outcome="failed",
            )
            raise AuthError("用户名或密码错误")

        raw_token = generate_session_token()
        token_hash = hash_token(raw_token, self.settings.session_secret)
        expires_at = (
            datetime.now(timezone.utc)
            + timedelta(hours=self.settings.session_ttl_hours)
        ).isoformat()
        self.auth_repo.create_session(
            token_hash=token_hash, user_id=user.user_id, expires_at=expires_at
        )
        self.audit_repo.record(
            actor_user_id=user.user_id,
            action="auth.login",
            resource_type="user",
            resource_id=user.user_id,
            outcome="success",
            detail={"username": user.username, "role": user.system_role},
        )
        return raw_token, expires_at, user

    def authenticate(self, raw_token: str | None) -> UserRecord:
        if not raw_token:
            raise AuthError("请先登录 WikiVela")
        token_hash = hash_token(raw_token, self.settings.session_secret)
        user = self.auth_repo.get_user_by_token_hash(token_hash)
        if user is None:
            raise AuthError("登录会话不存在或已过期，请重新登录")
        return user

    def logout(self, raw_token: str, user: UserRecord) -> None:
        token_hash = hash_token(raw_token, self.settings.session_secret)
        self.auth_repo.delete_session(token_hash)
        self.audit_repo.record(
            actor_user_id=user.user_id,
            action="auth.logout",
            resource_type="user",
            resource_id=user.user_id,
            outcome="success",
        )

    def list_users(self, actor: UserRecord) -> list[UserRecord]:
        if actor.system_role != "admin":
            raise ForbiddenError("仅系统管理员可查看用户目录")
        return self.auth_repo.list_users()
