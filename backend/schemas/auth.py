"""认证与用户相关 Schema。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class BootstrapAdminRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(..., min_length=1, max_length=80)
    department: str = Field(default="知识管理", max_length=80)


class CreateUserRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(..., min_length=1, max_length=80)
    department: str = Field(default="业务部门", max_length=80)
    system_role: Literal["admin", "member"] = "member"


class BootstrapStatusResponse(BaseModel):
    initialized: bool
    sso_providers: list[dict] = Field(default_factory=list)


class UserProfile(BaseModel):
    user_id: str
    username: str
    display_name: str
    department: str
    system_role: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: str
    user: UserProfile
