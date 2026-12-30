"""身份认证、首次管理员初始化与成员创建服务。"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from backend.core.config import Settings
from backend.core.exceptions import (
    AuthError,
    ConflictError,
    ForbiddenError,
    ValidationError,
)
from backend.core.security import (
    generate_session_token,
    hash_password,
    hash_token,
    verify_password,
)
from backend.storage.audit_repo import AuditRepository
from backend.storage.auth_repo import AuthRepository, UserRecord


_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{2,64}$")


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

    def is_initialized(self) -> bool:
        return self.auth_repo.count_users() > 0

    def _issue_session(self, user: UserRecord) -> tuple[str, str]:
        raw_token = generate_session_token()
        token_hash = hash_token(raw_token, self.settings.session_secret)
        expires_at = (
            datetime.now(timezone.utc)
            + timedelta(hours=self.settings.session_ttl_hours)
        ).isoformat()
        self.auth_repo.create_session(
            token_hash=token_hash, user_id=user.user_id, expires_at=expires_at
        )
        return raw_token, expires_at

    def bootstrap_admin(
        self,
        *,
        username: str,
        password: str,
        display_name: str,
        department: str,
    ) -> tuple[str, str, UserRecord]:
        """仅在空数据库（零用户）时允许初始化首个系统管理员。"""

        if self.auth_repo.count_users() > 0:
            raise ForbiddenError("系统已完成初始化，请直接登录或由管理员添加成员")

        clean_user = username.strip()
        if not _USERNAME_RE.match(clean_user):
            raise ValidationError("账号仅支持 2-64 位字母、数字、点、下划线或短横线")

        user_id = f"usr_{uuid.uuid4().hex[:10]}"
        user = self.auth_repo.create_user(
            user_id=user_id,
            username=clean_user,
            display_name=display_name.strip(),
            department=department.strip() or "知识管理",
            system_role="admin",
            password_hash=hash_password(password),
        )
        token, expires_at = self._issue_session(user)
        self.audit_repo.record(
            actor_user_id=user.user_id,
            action="auth.bootstrap_admin",
            resource_type="user",
            resource_id=user.user_id,
            outcome="success",
            detail={"username": user.username},
        )
        return token, expires_at, user

    def create_user(
        self,
        *,
        actor: UserRecord,
        username: str,
        password: str,
        display_name: str,
        department: str,
        system_role: str = "member",
    ) -> UserRecord:
        """管理员创建新成员账号，支持不依赖演示脚本的多人协作。"""

        if actor.system_role != "admin":
            raise ForbiddenError("仅系统管理员可创建成员账号")
        clean_user = username.strip()
        if not _USERNAME_RE.match(clean_user):
            raise ValidationError("账号仅支持 2-64 位字母、数字、点、下划线或短横线")
        if self.auth_repo.get_by_username(clean_user):
            raise ConflictError(f"账号已存在: {clean_user}")

        user_id = f"usr_{uuid.uuid4().hex[:10]}"
        created = self.auth_repo.create_user(
            user_id=user_id,
            username=clean_user,
            display_name=display_name.strip(),
            department=department.strip() or "业务部门",
            system_role=system_role,
            password_hash=hash_password(password),
        )
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="auth.create_user",
            resource_type="user",
            resource_id=created.user_id,
            outcome="success",
            detail={"username": created.username, "system_role": system_role},
        )
        return created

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

        raw_token, expires_at = self._issue_session(user)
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
