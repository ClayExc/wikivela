"""v0.6 数据源中心、持久任务队列、开放 API Key、企业渠道与观测接口（N61–N65）。"""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.core.deps import AppContainer, get_container, get_current_user
from backend.core.exceptions import ForbiddenError, ValidationError
from backend.integrations.channels import ChannelAndKeyService
from backend.integrations.sync_engine import SyncSourceService
from backend.jobs.queue import JobQueueService
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1", tags=["数据源、任务与企业渠道"])
User = Annotated[UserRecord, Depends(get_current_user)]
Container = Annotated[AppContainer, Depends(get_container)]


class SourceCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kb_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    connector_kind: str
    root_id: str = Field(min_length=1, max_length=200)
    host: str = Field(default="", max_length=300)
    branch_ref: str = Field(default="main", max_length=80)
    folder_path: str = Field(default="", max_length=200)
    credential_alias: str = Field(default="DEFAULT", max_length=40)
    delete_policy: str = Field(default="retain")
    schedule_interval_sec: int = Field(default=0, ge=0, le=86400 * 30)


class SourcePatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    host: str | None = Field(default=None, max_length=300)
    root_id: str | None = Field(default=None, min_length=1, max_length=200)
    branch_ref: str | None = Field(default=None, max_length=80)
    folder_path: str | None = Field(default=None, max_length=200)
    credential_alias: str | None = Field(default=None, max_length=40)
    delete_policy: str | None = None
    schedule_interval_sec: int | None = Field(default=None, ge=0, le=86400 * 30)
    enabled: bool | None = None


class SourceSyncTriggerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str | None = Field(default=None, max_length=120)
    execute_now: bool = True


class ScheduledAgentJobBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str = Field(min_length=1, max_length=64)
    kb_id: str = Field(min_length=1, max_length=64)
    query: str = Field(min_length=1, max_length=1000)
    trigger_mode: str = Field(default="once")
    schedule_interval_sec: int = Field(default=0, ge=0, le=86400 * 30)
    idempotency_key: str | None = Field(default=None, max_length=120)
    execute_now: bool = False


class ApiKeyCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    kb_ids: list[str] = Field(min_length=1, max_length=20)
    agent_id: str | None = Field(default=None, max_length=64)
    scopes: list[str] = Field(default_factory=lambda: ["agent:run"])
    expires_days: int = Field(default=30, ge=0, le=365)
    rate_limit_rpm: int = Field(default=30, ge=1, le=300)


class OpenAskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=80)


class ChannelCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel_type: str
    name: str = Field(min_length=1, max_length=80)
    agent_id: str = Field(min_length=1, max_length=64)
    kb_ids: list[str] = Field(min_length=1, max_length=20)
    secret_alias: str = Field(default="", max_length=40)
    rate_limit_rpm: int = Field(default=30, ge=1, le=300)
    allow_anonymous: bool = False


class ChannelToggleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class ChannelAskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(default="default", max_length=80)
    event_id: str | None = Field(default=None, max_length=120)


# ------------------------------------------------------------------
# N61 & N63: 数据源中心与增量同步
# ------------------------------------------------------------------


@router.get("/sources")
def list_sources(
    user: User,
    c: Container,
    kb_id: str | None = Query(default=None),
):
    return SyncSourceService(c).list_sources(user, kb_id=kb_id)


@router.post("/sources")
def create_source(body: SourceCreateBody, user: User, c: Container):
    created = SyncSourceService(c).create_source(user=user, **body.model_dump())
    JobQueueService(c).sync_source_recurring_schedule(user=user, source=created)
    return created


@router.get("/sources/{source_id}")
def get_source(source_id: str, user: User, c: Container):
    return SyncSourceService(c).get_source(user, source_id)


@router.patch("/sources/{source_id}")
def update_source(source_id: str, body: SourcePatchBody, user: User, c: Container):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    updated = SyncSourceService(c).update_source(user, source_id, patch)
    JobQueueService(c).sync_source_recurring_schedule(user=user, source=updated)
    return updated


@router.delete("/sources/{source_id}")
def delete_source(source_id: str, user: User, c: Container):
    src = SyncSourceService(c).get_source(user, source_id)
    JobQueueService(c).sync_source_recurring_schedule(
        user=user, source={**src, "enabled": False, "schedule_interval_sec": 0}
    )
    return SyncSourceService(c).delete_source(user, source_id)


@router.get("/sources/{source_id}/items")
def list_source_items(source_id: str, user: User, c: Container):
    return SyncSourceService(c).list_items(user, source_id)


@router.post("/sources/{source_id}/test")
def test_source(source_id: str, user: User, c: Container):
    return SyncSourceService(c).test_connection(user, source_id)


@router.post("/sources/{source_id}/preview")
def preview_source(source_id: str, user: User, c: Container):
    return SyncSourceService(c).preview_source(user, source_id)


@router.post("/sources/{source_id}/sync")
def trigger_source_sync(
    source_id: str,
    user: User,
    c: Container,
    body: SourceSyncTriggerBody | None = None,
):
    req = body or SourceSyncTriggerBody()
    src = SyncSourceService(c).get_source(user, source_id)
    queue = JobQueueService(c)
    job = queue.enqueue(
        user=user,
        job_type="source_sync",
        resource_key=f"source:{source_id}",
        kb_id=src["kb_id"],
        payload={"source_id": source_id, "source_name": src["name"]},
        trigger_mode="immediate",
        idempotency_key=req.idempotency_key,
    )
    if req.execute_now and job["status"] == "queued":
        claimed = queue.claim_next(worker_id="api-inline")
        if claimed and claimed["job_id"] == job["job_id"]:
            job = queue.run_claimed_job(claimed, worker_id="api-inline")
    return queue.get_job_with_events(user, job["job_id"])


@router.post("/sources/{source_id}/items/{item_id}/confirm-delete")
def confirm_quarantined_delete(
    source_id: str, item_id: str, user: User, c: Container
):
    return SyncSourceService(c).confirm_quarantined_delete(user, source_id, item_id)


# ------------------------------------------------------------------
# N62 & N65: 任务队列、自动化调度与可观测概览
# ------------------------------------------------------------------


@router.get("/jobs")
def list_jobs(
    user: User,
    c: Container,
    status: str | None = Query(default=None),
    job_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    return JobQueueService(c).list_jobs(
        user, status=status, job_type=job_type, limit=limit
    )


@router.get("/jobs/{job_id}")
def get_job(job_id: str, user: User, c: Container):
    return JobQueueService(c).get_job_with_events(user, job_id)


@router.post("/jobs/agent-scheduled")
def schedule_agent_job(body: ScheduledAgentJobBody, user: User, c: Container):
    queue = JobQueueService(c)
    job = queue.enqueue(
        user=user,
        job_type="agent_scheduled",
        resource_key=f"agent:{body.agent_id}",
        kb_id=body.kb_id,
        payload={"agent_id": body.agent_id, "query": body.query},
        trigger_mode=body.trigger_mode,
        schedule_interval_sec=body.schedule_interval_sec,
        idempotency_key=body.idempotency_key,
    )
    if body.execute_now and job["status"] == "queued":
        claimed = queue.claim_next(worker_id="api-inline")
        if claimed and claimed["job_id"] == job["job_id"]:
            job = queue.run_claimed_job(claimed, worker_id="api-inline")
    return queue.get_job_with_events(user, job["job_id"])


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, user: User, c: Container):
    return JobQueueService(c).cancel_job(user, job_id)


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, user: User, c: Container):
    return JobQueueService(c).retry_job(user, job_id, execute_now=True)


@router.get("/ops/overview")
def ops_overview(user: User, c: Container):
    """观测概览：汇总任务、助手运行、用量与审计（未知费用如实返回 null / 未知）。"""
    manageable = {
        s["kb_id"]
        for s in c.space_service.list_spaces(user)
        if user.system_role == "admin" or s["user_role"] == "manager"
    }
    if user.system_role != "admin" and not manageable:
        raise ForbiddenError("无权查看运行与观测概览")

    jobs = JobQueueService(c).list_jobs(user, limit=100)
    with c.db.connect() as conn:
        if user.system_role == "admin":
            runs = conn.execute(
                "SELECT run_id, agent_id, status, elapsed_ms, usage_json, error_message, created_at FROM agent_runs ORDER BY created_at DESC LIMIT 50"
            ).fetchall()
            audits = conn.execute(
                "SELECT id, action, resource_type, resource_id, kb_id, outcome, created_at FROM audit_logs ORDER BY id DESC LIMIT 30"
            ).fetchall()
        else:
            runs = conn.execute(
                "SELECT run_id, agent_id, status, elapsed_ms, usage_json, error_message, created_at FROM agent_runs WHERE user_id=? ORDER BY created_at DESC LIMIT 50",
                (user.user_id,),
            ).fetchall()
            audits = conn.execute(
                "SELECT id, action, resource_type, resource_id, kb_id, outcome, created_at FROM audit_logs WHERE actor_user_id=? ORDER BY id DESC LIMIT 30",
                (user.user_id,),
            ).fetchall()

    total_tokens = 0
    total_tool_calls = 0
    failed_runs = 0
    for r in runs:
        u = json.loads(r["usage_json"] or "{}")
        total_tokens += int(u.get("total_tokens") or 0)
        total_tool_calls += int(u.get("tool_calls") or 0)
        if r["status"] == "failed":
            failed_runs += 1

    active_jobs = sum(1 for j in jobs if j["status"] in {"queued", "running"})
    failed_jobs = sum(1 for j in jobs if j["status"] in {"failed", "paused_revoked"})

    return {
        "has_active_jobs": active_jobs > 0,
        "summary": {
            "total_jobs": len(jobs),
            "active_jobs": active_jobs,
            "failed_jobs": failed_jobs,
            "total_agent_runs": len(runs),
            "failed_agent_runs": failed_runs,
            "total_tool_calls": total_tool_calls,
            "total_tokens": total_tokens,
            "estimated_cost": None,
            "cost_note": "未知（未配置服务商单价计费表）",
        },
        "recent_runs": [
            {
                "run_id": r["run_id"],
                "agent_id": r["agent_id"],
                "status": r["status"],
                "elapsed_ms": r["elapsed_ms"],
                "error_message": r["error_message"],
                "created_at": r["created_at"],
            }
            for r in runs[:15]
        ],
        "recent_audits": [dict(a) for a in audits[:20]],
    }


# ------------------------------------------------------------------
# N64: 作用域 API Key 与企业渠道
# ------------------------------------------------------------------


@router.get("/api-keys")
def list_api_keys(user: User, c: Container):
    return ChannelAndKeyService(c).list_api_keys(user)


@router.post("/api-keys")
def create_api_key(body: ApiKeyCreateBody, user: User, c: Container):
    return ChannelAndKeyService(c).create_api_key(user=user, **body.model_dump())


@router.post("/api-keys/{key_id}/revoke")
def revoke_api_key(key_id: str, user: User, c: Container):
    return ChannelAndKeyService(c).revoke_api_key(user, key_id)


@router.post("/open/ask")
def open_ask(
    body: OpenAskBody,
    c: Container,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    return ChannelAndKeyService(c).open_ask(
        raw_key=x_api_key or "",
        query=body.query,
        session_id=body.session_id,
    )


@router.get("/channels")
def list_channels(user: User, c: Container):
    return ChannelAndKeyService(c).list_channels(user)


@router.post("/channels")
def create_channel(body: ChannelCreateBody, user: User, c: Container):
    return ChannelAndKeyService(c).create_channel(user=user, **body.model_dump())


@router.post("/channels/{channel_id}/toggle")
def toggle_channel(
    channel_id: str, body: ChannelToggleBody, user: User, c: Container
):
    return ChannelAndKeyService(c).toggle_channel(user, channel_id, body.enabled)


@router.delete("/channels/{channel_id}")
def delete_channel(channel_id: str, user: User, c: Container):
    return ChannelAndKeyService(c).delete_channel(user, channel_id)


async def _handle_channel_post(
    *,
    request: Request,
    channel_id: str,
    expected_type: str,
    c: Container,
    x_signature: str | None,
    x_timestamp: str | None,
) -> dict:
    raw_body = await request.body()
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise ValidationError("请求体必须为合法 JSON") from exc
    body = ChannelAskBody.model_validate(parsed)
    return ChannelAndKeyService(c).invoke_channel(
        channel_id=channel_id,
        expected_type=expected_type,
        query=body.query,
        external_session_id=body.session_id,
        event_id=body.event_id,
        signature=x_signature,
        timestamp=x_timestamp,
        raw_body=raw_body,
    )


@router.post("/channels/{channel_id}/embed/ask")
async def web_embed_ask(
    channel_id: str,
    request: Request,
    c: Container,
    x_signature: str | None = Header(default=None, alias="X-WikiVela-Signature"),
    x_timestamp: str | None = Header(default=None, alias="X-WikiVela-Timestamp"),
):
    return await _handle_channel_post(
        request=request,
        channel_id=channel_id,
        expected_type="web_embed",
        c=c,
        x_signature=x_signature,
        x_timestamp=x_timestamp,
    )


@router.post("/channels/{channel_id}/webhook/wecom")
async def wecom_webhook(
    channel_id: str,
    request: Request,
    c: Container,
    x_signature: str | None = Header(default=None, alias="X-WikiVela-Signature"),
    x_timestamp: str | None = Header(default=None, alias="X-WikiVela-Timestamp"),
):
    return await _handle_channel_post(
        request=request,
        channel_id=channel_id,
        expected_type="wecom_bot",
        c=c,
        x_signature=x_signature,
        x_timestamp=x_timestamp,
    )


@router.post("/channels/{channel_id}/webhook/feishu")
async def feishu_webhook(
    channel_id: str,
    request: Request,
    c: Container,
    x_signature: str | None = Header(default=None, alias="X-WikiVela-Signature"),
    x_timestamp: str | None = Header(default=None, alias="X-WikiVela-Timestamp"),
):
    return await _handle_channel_post(
        request=request,
        channel_id=channel_id,
        expected_type="feishu_bot",
        c=c,
        x_signature=x_signature,
        x_timestamp=x_timestamp,
    )
