"""知识库空间与成员权限管理服务（服务端 RBAC 强制入口）。"""

from __future__ import annotations

import uuid

from backend.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from backend.storage.audit_repo import AuditRepository
from backend.storage.auth_repo import AuthRepository, UserRecord
from backend.storage.space_repo import (
    KnowledgeBaseRecord,
    MembershipRecord,
    SpaceRepository,
)


class SpaceService:
    def __init__(
        self,
        *,
        space_repo: SpaceRepository,
        auth_repo: AuthRepository,
        audit_repo: AuditRepository,
    ):
        self.space_repo = space_repo
        self.auth_repo = auth_repo
        self.audit_repo = audit_repo

    @staticmethod
    def _is_admin(user: UserRecord) -> bool:
        return user.system_role == "admin"

    def require_kb_access(
        self, *, user: UserRecord, kb_id: str, require_manager: bool = False
    ) -> KnowledgeBaseRecord:
        kb = self.space_repo.get_kb(kb_id)
        if kb is None:
            # 对无权用户不区分不存在与无权，降低探测面；管理员可明确看到不存在
            if self._is_admin(user):
                raise NotFoundError(f"知识库不存在: {kb_id}")
            raise ForbiddenError("无权访问该知识库")
        role = self.space_repo.get_user_kb_role(
            kb_id=kb_id, user_id=user.user_id, is_admin=self._is_admin(user)
        )
        if role is None:
            raise ForbiddenError("无权访问该知识库")
        if require_manager and role != "manager" and not self._is_admin(user):
            raise ForbiddenError("需要知识库管理员权限才能执行该操作")
        return kb

    def create_space(
        self,
        *,
        actor: UserRecord,
        name: str,
        description: str,
        visibility: str,
    ) -> dict:
        if not self._is_admin(actor):
            raise ForbiddenError("仅系统管理员可新建知识库空间")
        clean_name = name.strip()
        if self.space_repo.get_kb_by_name(clean_name):
            raise ConflictError(f"知识库名称已存在: {clean_name}")
        kb_id = f"kb_{uuid.uuid4().hex[:10]}"
        self.space_repo.create_kb(
            kb_id=kb_id,
            name=clean_name,
            description=description.strip(),
            visibility=visibility,
            created_by=actor.user_id,
        )
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="space.create",
            resource_type="knowledge_base",
            resource_id=kb_id,
            kb_id=kb_id,
            outcome="success",
            detail={"name": clean_name, "visibility": visibility},
        )
        spaces = self.space_repo.list_kbs_for_user(
            user_id=actor.user_id, is_admin=True
        )
        for item in spaces:
            if item["kb_id"] == kb_id:
                return item
        raise RuntimeError("创建知识库后无法读取记录")

    def list_spaces(self, actor: UserRecord) -> list[dict]:
        return self.space_repo.list_kbs_for_user(
            user_id=actor.user_id, is_admin=self._is_admin(actor)
        )

    def list_members(
        self, *, actor: UserRecord, kb_id: str
    ) -> list[MembershipRecord]:
        self.require_kb_access(user=actor, kb_id=kb_id, require_manager=True)
        return self.space_repo.list_members(kb_id)

    def grant_member(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        target_user_id: str,
        role: str,
    ) -> list[MembershipRecord]:
        self.require_kb_access(user=actor, kb_id=kb_id, require_manager=True)
        target = self.auth_repo.get_by_id(target_user_id)
        if target is None:
            raise NotFoundError(f"目标用户不存在: {target_user_id}")
        self.space_repo.grant_membership(
            kb_id=kb_id,
            user_id=target_user_id,
            role=role,
            granted_by=actor.user_id,
        )
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="space.grant_member",
            resource_type="kb_membership",
            resource_id=f"{kb_id}:{target_user_id}",
            kb_id=kb_id,
            outcome="success",
            detail={"target_username": target.username, "role": role},
        )
        return self.space_repo.list_members(kb_id)

    def revoke_member(
        self, *, actor: UserRecord, kb_id: str, target_user_id: str
    ) -> list[MembershipRecord]:
        self.require_kb_access(user=actor, kb_id=kb_id, require_manager=True)
        target = self.auth_repo.get_by_id(target_user_id)
        removed = self.space_repo.revoke_membership(
            kb_id=kb_id, user_id=target_user_id
        )
        if not removed:
            raise NotFoundError("该成员当前未持有此知识库权限")
        self.audit_repo.record(
            actor_user_id=actor.user_id,
            action="space.revoke_member",
            resource_type="kb_membership",
            resource_id=f"{kb_id}:{target_user_id}",
            kb_id=kb_id,
            outcome="success",
            detail={
                "target_username": target.username if target else target_user_id
            },
        )
        return self.space_repo.list_members(kb_id)
