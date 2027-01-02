"""v0.10 C1/C3/C4 路由：Agent 只读回放/中断恢复、跨会话长期记忆 CRUD、MCP Server 令牌与标准 JSON-RPC 端点。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.agents.mcp_server import McpServerService
from backend.agents.memory_service import AgentMemoryService
from backend.agents.runner import AgentService
from backend.core.deps import (
    AppContainer,
    extract_bearer_token,
    get_container,
    get_current_user,
)
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1", tags=["agent-v010-mcp"])
User = Annotated[UserRecord, Depends(get_current_user)]
Container = Annotated[AppContainer, Depends(get_container)]


class MemoryCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=500)
    memory_type: str = Field(default="preference")
    kb_id: str | None = Field(default=None, max_length=64)
    source_session_id: str | None = Field(default=None, max_length=64)
    source_doc_id: str | None = Field(default=None, max_length=64)
    source_chunk_id: str | None = Field(default=None, max_length=64)
    source_note: str = Field(default="", max_length=200)
    confirmed: bool = True
    enabled: bool = True


class MemoryPatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str | None = Field(default=None, min_length=1, max_length=500)
    enabled: bool | None = None
    confirmed: bool | None = None


class McpTokenCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    kb_ids: list[str] = Field(min_length=1, max_length=30)
    allowed_tools: list[str] = Field(
        default_factory=lambda: [
            "search_knowledge",
            "read_source",
            "query_wiki",
            "ask_faq",
        ],
        max_length=10,
    )
    expires_days: int = Field(default=30, ge=0, le=365)


# ------------------------------------------------------------------
# C1: 只读回放与重启中断任务回收
# ------------------------------------------------------------------


@router.get("/agent-runs/{run_id}/replay")
def replay_agent_run(run_id: str, user: User, c: Container):
    return AgentService(c).replay_run(user, run_id)


@router.post("/agent-runs/recover-interrupted")
def recover_interrupted_agent_runs(user: User, c: Container):
    return AgentService(c).recover_interrupted_runs(user)


# ------------------------------------------------------------------
# C3: 跨会话长期记忆管理（查看、保存、编辑、启停、遗忘）
# ------------------------------------------------------------------


@router.get("/memories")
def list_memories(
    user: User,
    c: Container,
    kb_id: str | None = Query(default=None),
):
    return {"memories": AgentMemoryService(c).list_memories(user, kb_id=kb_id)}


@router.post("/memories", status_code=201)
def create_memory(body: MemoryCreateBody, user: User, c: Container):
    return AgentMemoryService(c).create_memory(user=user, **body.model_dump())


@router.patch("/memories/{memory_id}")
def patch_memory(memory_id: str, body: MemoryPatchBody, user: User, c: Container):
    return AgentMemoryService(c).update_memory(
        user=user, memory_id=memory_id, **body.model_dump()
    )


@router.delete("/memories/{memory_id}")
def delete_memory(memory_id: str, user: User, c: Container):
    return AgentMemoryService(c).forget_memory(user=user, memory_id=memory_id)


# ------------------------------------------------------------------
# C4: 标准 Streamable HTTP MCP Server 令牌管理与 JSON-RPC 2.0 端点
# ------------------------------------------------------------------


@router.get("/mcp/tokens")
def list_mcp_tokens(user: User, c: Container):
    return {"tokens": McpServerService(c).list_tokens(user)}


@router.post("/mcp/tokens", status_code=201)
def create_mcp_token(body: McpTokenCreateBody, user: User, c: Container):
    return McpServerService(c).create_token(user=user, **body.model_dump())


@router.post("/mcp/tokens/{token_id}/revoke")
def revoke_mcp_token(token_id: str, user: User, c: Container):
    return McpServerService(c).revoke_token(user, token_id)


@router.post("/mcp")
async def mcp_server_jsonrpc(
    request: Request,
    c: Container,
    authorization: str | None = Header(default=None),
    x_mcp_token: str | None = Header(default=None, alias="X-MCP-Token"),
) -> dict[str, Any]:
    """标准 Streamable HTTP MCP Server 入口（JSON-RPC 2.0）。"""
    raw_token = (x_mcp_token or extract_bearer_token(authorization) or "").strip()
    try:
        body = await request.json()
        if not isinstance(body, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid JSON-RPC request"}}
    except Exception:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
    return McpServerService(c).handle_jsonrpc(raw_token=raw_token, body=body)
