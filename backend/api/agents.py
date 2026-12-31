"""v0.5 业务助手、运行与审批、个人偏好与受信任 MCP 服务端点（N51–N55）。"""

from __future__ import annotations

import json
import queue
import threading
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.agents.mcp_client import (
    discover_mcp_tools,
    resolve_mcp_headers,
    validate_credential_alias,
    validate_mcp_url,
)
from backend.agents.runner import AgentService
from backend.agents.tools import list_builtin_tool_catalog
from backend.core.deps import AppContainer, get_container, get_current_user
from backend.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso

router = APIRouter(prefix="/api/v1", tags=["业务助手与 MCP"])
User = Annotated[UserRecord, Depends(get_current_user)]
Container = Annotated[AppContainer, Depends(get_container)]


def require_admin(user: User) -> UserRecord:
    if user.system_role != "admin":
        raise ForbiddenError("仅系统管理员可配置外接 MCP 服务")
    return user


Admin = Annotated[UserRecord, Depends(require_admin)]


class AgentCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    instructions: str = Field(default="", max_length=4000)
    starter_prompts: list[str] = Field(default_factory=list, max_length=5)
    scope_type: str = Field(default="personal")
    kb_ids: list[str] = Field(min_length=1, max_length=20)
    document_ids: list[str] = Field(default_factory=list, max_length=50)
    allowed_tools: list[str] = Field(default_factory=lambda: ["kb_search", "read_source"])
    mcp_server_ids: list[str] = Field(default_factory=list, max_length=10)
    max_steps: int = Field(default=4, ge=1, le=8)
    timeout_seconds: int = Field(default=30, ge=5, le=60)


class AgentPatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    instructions: str | None = Field(default=None, max_length=4000)
    starter_prompts: list[str] | None = Field(default=None, max_length=5)
    scope_type: str | None = None
    kb_ids: list[str] | None = Field(default=None, min_length=1, max_length=20)
    document_ids: list[str] | None = Field(default=None, max_length=50)
    allowed_tools: list[str] | None = None
    mcp_server_ids: list[str] | None = Field(default=None, max_length=10)
    max_steps: int | None = Field(default=None, ge=1, le=8)
    timeout_seconds: int | None = Field(default=None, ge=5, le=60)


class AgentToggleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str


class AgentRunCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str = Field(min_length=1, max_length=64)
    query: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=80)
    idempotency_key: str | None = Field(default=None, max_length=120)
    propose_draft_title: str | None = Field(default=None, max_length=120)


class ApprovalDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str


class PreferenceUpsertBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=60)
    value: str = Field(min_length=1, max_length=300)
    enabled: bool = True


class McpServerCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    endpoint_url: str = Field(min_length=8, max_length=500)
    credential_alias: str = Field(default="", max_length=40)
    allowed_tools: list[str] = Field(default_factory=list, max_length=50)


class McpServerPatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    endpoint_url: str | None = Field(default=None, min_length=8, max_length=500)
    credential_alias: str | None = Field(default=None, max_length=40)
    allowed_tools: list[str] | None = Field(default=None, max_length=50)


class McpToggleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


def _serialize_mcp(row) -> dict:
    _, has_token = resolve_mcp_headers(row["credential_alias"])
    return {
        "server_id": row["server_id"],
        "name": row["name"],
        "endpoint_url": row["endpoint_url"],
        "credential_alias": row["credential_alias"],
        "has_credential": has_token,
        "transport": row["transport"],
        "enabled": bool(row["enabled"]),
        "allowed_tools": json.loads(row["allowed_tools_json"] or "[]"),
        "discovered_tools": json.loads(row["discovered_tools_json"] or "[]"),
        "last_tested_at": row["last_tested_at"],
        "last_error": row["last_error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


# ------------------------------------------------------------------
# N51 & N52: 工具目录与助手 CRUD
# ------------------------------------------------------------------


@router.get("/agent-tools")
def list_tools(user: User, c: Container):
    mcp_items = []
    with c.db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM mcp_servers WHERE enabled=1 ORDER BY name ASC"
        ).fetchall()
    for row in rows:
        allowed = set(json.loads(row["allowed_tools_json"] or "[]"))
        for item in json.loads(row["discovered_tools_json"] or "[]"):
            if item.get("name") in allowed and item.get("read_only", True):
                mcp_items.append(
                    {
                        "name": f"mcp:{row['server_id']}:{item['name']}",
                        "label": f"{row['name']} · {item['name']}",
                        "description": item.get("description") or "外接只读 MCP 工具",
                        "access": "read",
                        "mcp_server_id": row["server_id"],
                    }
                )
    return {
        "builtin": list_builtin_tool_catalog(),
        "mcp": mcp_items,
        "llm_configured": c.llm_client.configured,
    }


@router.get("/agents")
def list_agents(user: User, c: Container):
    return AgentService(c).list_agents(user)


@router.post("/agents")
def create_agent(body: AgentCreateBody, user: User, c: Container):
    return AgentService(c).create_agent(user=user, **body.model_dump())


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str, user: User, c: Container):
    return AgentService(c).get_agent(user, agent_id)


@router.patch("/agents/{agent_id}")
def update_agent(agent_id: str, body: AgentPatchBody, user: User, c: Container):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    return AgentService(c).update_agent(user=user, agent_id=agent_id, patch=patch)


@router.post("/agents/{agent_id}/duplicate")
def duplicate_agent(agent_id: str, user: User, c: Container):
    return AgentService(c).duplicate_agent(user, agent_id)


@router.post("/agents/{agent_id}/toggle")
def toggle_agent(agent_id: str, body: AgentToggleBody, user: User, c: Container):
    return AgentService(c).toggle_agent(user, agent_id, body.status)


# ------------------------------------------------------------------
# N53 & N54: 助手运行、取消、重试、审批与显式个人偏好
# ------------------------------------------------------------------


@router.post("/agent-runs")
def start_run(body: AgentRunCreateBody, user: User, c: Container):
    return AgentService(c).start_run(
        user=user,
        agent_id=body.agent_id,
        query=body.query,
        session_id=body.session_id,
        idempotency_key=body.idempotency_key,
        propose_draft_title=body.propose_draft_title,
    )


@router.post("/agent-runs/stream")
def stream_run(body: AgentRunCreateBody, user: User, c: Container):
    """SSE 实时推送业务助手步骤、耗时与最终结果，便于长链路实时反馈与中途取消。"""
    q: queue.Queue[tuple[str, dict] | None] = queue.Queue()

    def _emit(ev_type: str, data: dict) -> None:
        q.put((ev_type, data))

    def _worker() -> None:
        try:
            AgentService(c).start_run(
                user=user,
                agent_id=body.agent_id,
                query=body.query,
                session_id=body.session_id,
                idempotency_key=body.idempotency_key,
                propose_draft_title=body.propose_draft_title,
                on_event=_emit,
            )
        except Exception as exc:
            q.put(("error", {"message": str(exc)[:300]}))
        finally:
            q.put(None)

    threading.Thread(target=_worker, daemon=True).start()

    def _gen():
        while True:
            item = q.get()
            if item is None:
                break
            ev_type, data = item
            yield f"event: {ev_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/agent-runs")
def list_runs(
    user: User,
    c: Container,
    agent_id: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
):
    return AgentService(c).list_runs(user, agent_id=agent_id, limit=limit)


@router.get("/agent-runs/{run_id}")
def get_run(run_id: str, user: User, c: Container):
    return AgentService(c).get_run(user, run_id)


@router.post("/agent-runs/{run_id}/cancel")
def cancel_run(run_id: str, user: User, c: Container):
    return AgentService(c).cancel_run(user, run_id)


@router.post("/agent-runs/{run_id}/retry")
def retry_run(run_id: str, user: User, c: Container):
    return AgentService(c).retry_run(user, run_id)


@router.post("/agent-runs/{run_id}/approvals/{approval_id}")
def decide_approval(
    run_id: str,
    approval_id: str,
    body: ApprovalDecisionBody,
    user: User,
    c: Container,
):
    return AgentService(c).decide_approval(
        user=user,
        run_id=run_id,
        approval_id=approval_id,
        decision=body.decision,
    )


@router.get("/agent-preferences")
def list_preferences(user: User, c: Container):
    return AgentService(c).list_preferences(user)


@router.put("/agent-preferences")
def upsert_preference(body: PreferenceUpsertBody, user: User, c: Container):
    return AgentService(c).upsert_preference(
        user=user, key=body.key, value=body.value, enabled=body.enabled
    )


@router.delete("/agent-preferences/{pref_id}")
def delete_preference(pref_id: str, user: User, c: Container):
    return AgentService(c).delete_preference(user, pref_id)


# ------------------------------------------------------------------
# N55: 受信任 MCP 客户端管理（仅管理员；默认关闭）
# ------------------------------------------------------------------


@router.get("/mcp-servers")
def list_mcp_servers(admin: Admin, c: Container):
    with c.db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM mcp_servers ORDER BY updated_at DESC"
        ).fetchall()
    return [_serialize_mcp(r) for r in rows]


@router.post("/mcp-servers")
def create_mcp_server(body: McpServerCreateBody, admin: Admin, c: Container):
    url = validate_mcp_url(body.endpoint_url)
    alias = validate_credential_alias(body.credential_alias)
    server_id = f"mcp_{uuid.uuid4().hex[:10]}"
    now = utc_now_iso()
    with c.db.connect() as conn:
        conn.execute(
            """
            INSERT INTO mcp_servers (
                server_id, name, endpoint_url, credential_alias,
                transport, enabled, allowed_tools_json, discovered_tools_json,
                created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'streamable_http', 0, ?, '[]', ?, ?, ?)
            """,
            (
                server_id,
                body.name.strip(),
                url,
                alias,
                json.dumps(list(dict.fromkeys(body.allowed_tools)), ensure_ascii=False),
                admin.user_id,
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM mcp_servers WHERE server_id=?", (server_id,)
        ).fetchone()
    c.audit_repo.record(
        actor_user_id=admin.user_id,
        action="mcp.create",
        resource_type="mcp_server",
        resource_id=server_id,
        kb_id=None,
        outcome="success",
        detail={"name": body.name.strip(), "endpoint_url": url},
    )
    return _serialize_mcp(row)


@router.patch("/mcp-servers/{server_id}")
def update_mcp_server(
    server_id: str, body: McpServerPatchBody, admin: Admin, c: Container
):
    with c.db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM mcp_servers WHERE server_id=?", (server_id,)
        ).fetchone()
    if not row:
        raise NotFoundError("MCP 服务不存在")
    name = body.name.strip() if body.name is not None else row["name"]
    url = (
        validate_mcp_url(body.endpoint_url)
        if body.endpoint_url is not None
        else row["endpoint_url"]
    )
    alias = (
        validate_credential_alias(body.credential_alias)
        if body.credential_alias is not None
        else row["credential_alias"]
    )
    allowed = (
        list(dict.fromkeys(body.allowed_tools))
        if body.allowed_tools is not None
        else json.loads(row["allowed_tools_json"] or "[]")
    )
    now = utc_now_iso()
    with c.db.connect() as conn:
        conn.execute(
            """
            UPDATE mcp_servers SET
                name=?, endpoint_url=?, credential_alias=?,
                allowed_tools_json=?, updated_at=?
            WHERE server_id=?
            """,
            (name, url, alias, json.dumps(allowed, ensure_ascii=False), now, server_id),
        )
        updated = conn.execute(
            "SELECT * FROM mcp_servers WHERE server_id=?", (server_id,)
        ).fetchone()
    return _serialize_mcp(updated)


@router.post("/mcp-servers/{server_id}/discover")
def discover_server_tools(server_id: str, admin: Admin, c: Container):
    with c.db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM mcp_servers WHERE server_id=?", (server_id,)
        ).fetchone()
    if not row:
        raise NotFoundError("MCP 服务不存在")
    now = utc_now_iso()
    try:
        tools = discover_mcp_tools(row["endpoint_url"], row["credential_alias"])
        with c.db.connect() as conn:
            conn.execute(
                """
                UPDATE mcp_servers SET
                    discovered_tools_json=?, last_tested_at=?, last_error=NULL, updated_at=?
                WHERE server_id=?
                """,
                (json.dumps(tools, ensure_ascii=False), now, now, server_id),
            )
            updated = conn.execute(
                "SELECT * FROM mcp_servers WHERE server_id=?", (server_id,)
            ).fetchone()
        return {"ok": True, "server": _serialize_mcp(updated), "tools": tools}
    except Exception as exc:
        err = str(exc)[:300]
        with c.db.connect() as conn:
            conn.execute(
                "UPDATE mcp_servers SET last_tested_at=?, last_error=?, updated_at=? WHERE server_id=?",
                (now, err, now, server_id),
            )
            updated = conn.execute(
                "SELECT * FROM mcp_servers WHERE server_id=?", (server_id,)
            ).fetchone()
        return {"ok": False, "error": err, "server": _serialize_mcp(updated), "tools": []}


@router.post("/mcp-servers/{server_id}/toggle")
def toggle_mcp_server(
    server_id: str, body: McpToggleBody, admin: Admin, c: Container
):
    with c.db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM mcp_servers WHERE server_id=?", (server_id,)
        ).fetchone()
    if not row:
        raise NotFoundError("MCP 服务不存在")
    now = utc_now_iso()
    with c.db.connect() as conn:
        conn.execute(
            "UPDATE mcp_servers SET enabled=?, updated_at=? WHERE server_id=?",
            (1 if body.enabled else 0, now, server_id),
        )
        updated = conn.execute(
            "SELECT * FROM mcp_servers WHERE server_id=?", (server_id,)
        ).fetchone()
    return _serialize_mcp(updated)


@router.delete("/mcp-servers/{server_id}")
def delete_mcp_server(server_id: str, admin: Admin, c: Container):
    with c.db.connect() as conn:
        cur = conn.execute("DELETE FROM mcp_servers WHERE server_id=?", (server_id,))
    if cur.rowcount == 0:
        raise NotFoundError("MCP 服务不存在")
    return {"ok": True}
