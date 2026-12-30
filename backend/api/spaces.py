"""知识库空间与成员授权路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.core.deps import AppContainer, get_container, get_current_user
from backend.core.exceptions import ForbiddenError
from backend.schemas.space import (
    CreateSpaceRequest,
    GrantMemberRequest,
    SpaceMember,
    SpaceSummary,
)
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1/spaces", tags=["spaces"])


@router.get("", response_model=list[SpaceSummary])
def list_spaces(
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[SpaceSummary]:
    return [
        SpaceSummary(**item)
        for item in container.space_service.list_spaces(user)
    ]


@router.post("", response_model=SpaceSummary, status_code=201)
def create_space(
    payload: CreateSpaceRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> SpaceSummary:
    created = container.space_service.create_space(
        actor=user,
        name=payload.name,
        description=payload.description,
        visibility=payload.visibility,
    )
    return SpaceSummary(**created)


@router.get("/{kb_id}/members", response_model=list[SpaceMember])
def list_members(
    kb_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[SpaceMember]:
    members = container.space_service.list_members(actor=user, kb_id=kb_id)
    return [SpaceMember(**m.__dict__) for m in members]


@router.post("/{kb_id}/members", response_model=list[SpaceMember])
def grant_member(
    kb_id: str,
    payload: GrantMemberRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[SpaceMember]:
    members = container.space_service.grant_member(
        actor=user,
        kb_id=kb_id,
        target_user_id=payload.user_id,
        role=payload.role,
    )
    return [SpaceMember(**m.__dict__) for m in members]


@router.delete("/{kb_id}/members/{target_user_id}", response_model=list[SpaceMember])
def revoke_member(
    kb_id: str,
    target_user_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[SpaceMember]:
    members = container.space_service.revoke_member(
        actor=user, kb_id=kb_id, target_user_id=target_user_id
    )
    return [SpaceMember(**m.__dict__) for m in members]


@router.get("/audit/recent")
def recent_audit(
    limit: int = 40,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[dict]:
    if user.system_role != "admin":
        raise ForbiddenError("仅系统管理员可查看治理审计记录")
    return container.audit_repo.list_recent(limit=max(1, min(limit, 100)))
