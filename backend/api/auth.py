"""身份认证与用户目录路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.core.deps import (
    AppContainer,
    extract_bearer_token,
    get_container,
    get_current_user,
)
from backend.schemas.auth import LoginRequest, LoginResponse, UserProfile
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _to_profile(user: UserRecord) -> UserProfile:
    return UserProfile(
        user_id=user.user_id,
        username=user.username,
        display_name=user.display_name,
        department=user.department,
        system_role=user.system_role,
    )


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    container: AppContainer = Depends(get_container),
) -> LoginResponse:
    token, expires_at, user = container.auth_service.login(
        username=payload.username, password=payload.password
    )
    return LoginResponse(
        access_token=token,
        expires_at=expires_at,
        user=_to_profile(user),
    )


@router.post("/logout")
def logout(
    user: UserRecord = Depends(get_current_user),
    token: str | None = Depends(extract_bearer_token),
    container: AppContainer = Depends(get_container),
) -> dict:
    if token:
        container.auth_service.logout(token, user)
    return {"ok": True}


@router.get("/me", response_model=UserProfile)
def me(user: UserRecord = Depends(get_current_user)) -> UserProfile:
    return _to_profile(user)


@router.get("/users", response_model=list[UserProfile])
def list_users(
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[UserProfile]:
    return [_to_profile(u) for u in container.auth_service.list_users(user)]
