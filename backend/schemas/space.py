"""知识库空间与成员权限 Schema。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class CreateSpaceRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    visibility: Literal["public_org", "restricted"] = "restricted"


class GrantMemberRequest(BaseModel):
    user_id: str = Field(..., min_length=1)
    role: Literal["reader", "manager"] = "reader"


class SpaceSummary(BaseModel):
    document_count: int
    last_document_at: str | None
    kb_id: str
    name: str
    description: str
    visibility: str
    user_role: str
    ready_versions: int
    failed_versions: int
    member_count: int
    created_at: str


class SpaceMember(BaseModel):
    kb_id: str
    user_id: str
    username: str
    display_name: str
    department: str
    role: str
    granted_by: str
    granted_at: str
