"""身份认证、首次初始化管理员与用户管理路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.core.deps import (
    AppContainer,
    extract_bearer_token,
    get_container,
    get_current_user,
)
from backend.schemas.auth import (
    BootstrapAdminRequest,
    BootstrapStatusResponse,
    CreateUserRequest,
    LoginRequest,
    LoginResponse,
    UserProfile,
)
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


@router.get("/bootstrap-status", response_model=BootstrapStatusResponse)
def bootstrap_status(
    container: AppContainer = Depends(get_container),
) -> BootstrapStatusResponse:
    sso_providers: list[dict] = []
    try:
        from backend.enterprise.sso_rbac import EnterpriseIdentityService

        sso_providers = EnterpriseIdentityService(container).list_public_providers()
    except Exception:
        sso_providers = []
    return BootstrapStatusResponse(
        initialized=container.auth_service.is_initialized(),
        sso_providers=sso_providers,
    )


@router.post("/bootstrap", response_model=LoginResponse, status_code=201)
def bootstrap_admin(
    payload: BootstrapAdminRequest,
    container: AppContainer = Depends(get_container),
) -> LoginResponse:
    token, expires_at, user = container.auth_service.bootstrap_admin(
        username=payload.username,
        password=payload.password,
        display_name=payload.display_name,
        department=payload.department,
    )
    return LoginResponse(
        access_token=token,
        expires_at=expires_at,
        user=_to_profile(user),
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


@router.post("/users", response_model=UserProfile, status_code=201)
def create_user(
    payload: CreateUserRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> UserProfile:
    created = container.auth_service.create_user(
        actor=user,
        username=payload.username,
        password=payload.password,
        display_name=payload.display_name,
        department=payload.department,
        system_role=payload.system_role,
    )
    return _to_profile(created)
