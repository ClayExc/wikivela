"""v0.7 企业级生产加固 API 路由（异步多格式入库、OIDC SSO、部门动态 RBAC、真企微/飞书协议、审计链与迁移）。"""

from __future__ import annotations

import base64
import json
import os
import secrets
from time import perf_counter
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from backend.agents.runner import AgentService
from backend.core.deps import AppContainer, get_container, get_current_user
from backend.core.exceptions import AppError, ForbiddenError, NotFoundError, ValidationError
from backend.enterprise.active_reply import ActiveReplyService
from backend.enterprise.async_ingest import AsyncIngestionService, list_enterprise_formats
from backend.enterprise.feishu_protocol import feishu_encrypt_event, parse_feishu_event_v2
from backend.enterprise.migrations import list_migrations
from backend.enterprise.security import (
    append_audit_chain,
    check_db_rate_limit,
    list_audit_chain,
    verify_audit_chain,
)
from backend.enterprise.sso_rbac import EnterpriseIdentityService
from backend.enterprise.wecom_protocol import (
    build_wecom_encrypted_reply_xml,
    parse_wecom_encrypted_xml,
    wecom_decrypt,
    wecom_encrypt,
)
from backend.integrations.web_crawler import crawl_authorized_site
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso

router = APIRouter(prefix="/api/v1/enterprise", tags=["企业级治理与生产协议"])
User = Annotated[UserRecord, Depends(get_current_user)]
Container = Annotated[AppContainer, Depends(get_container)]


class SsoProviderCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    protocol: str = Field(default="oidc")
    issuer_url: str = Field(default="", max_length=300)
    authorization_endpoint: str = Field(min_length=1, max_length=400)
    token_endpoint: str = Field(min_length=1, max_length=400)
    userinfo_endpoint: str = Field(default="", max_length=400)
    client_id: str = Field(min_length=1, max_length=160)
    client_secret_alias: str = Field(default="", max_length=40)
    scopes: str = Field(default="openid profile email", max_length=200)
    default_department: str = Field(default="企业成员", max_length=60)
    auto_provision: bool = True


class SsoToggleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class SsoAuthorizeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    redirect_uri: str = Field(min_length=1, max_length=500)


class SsoCallbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=500)
    state: str = Field(min_length=1, max_length=200)


class DeptBindingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    department: str = Field(min_length=1, max_length=64)
    kb_id: str = Field(min_length=1, max_length=64)
    role: str = Field(default="reader")


class OrgUserRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)
    display_name: str = Field(default="", max_length=64)
    department: str = Field(default="企业成员", max_length=64)
    is_active: bool = True


class OrgSyncBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    users: list[OrgUserRecord] = Field(min_length=1, max_length=500)


# ------------------------------------------------------------------
# Pillar 1: 企业多格式清单与异步批量导入队列
# ------------------------------------------------------------------


@router.get("/formats")
def get_enterprise_formats(_user: User):
    return list_enterprise_formats()


@router.post("/ingestion/async-upload", status_code=202)
async def async_upload_documents(
    user: User,
    c: Container,
    kb_id: str = Form(...),
    tags: str = Form(""),
    sync_mode: bool = Form(False),
    files: list[UploadFile] = File(...),
):
    if not files:
        raise ValidationError("请至少上传一个文件")
    max_bytes = c.settings.max_upload_bytes
    staged_files: list[tuple[str, bytes]] = []
    for f in files[:50]:
        raw = await f.read()
        if len(raw) > max_bytes:
            raise ValidationError(
                f"文件 {f.filename or '未命名'} 超出单文件大小上限（{max_bytes // (1024 * 1024)} MB）"
            )
        staged_files.append((f.filename or "untitled.txt", raw))
    tag_list = [t.strip() for t in tags.replace("，", ",").split(",") if t.strip()]
    return AsyncIngestionService(c).submit_batch(
        actor=user,
        kb_id=kb_id,
        files=staged_files,
        tags=tag_list,
        run_in_background=not sync_mode,
    )


@router.get("/ingestion/batches")
def list_ingestion_batches(
    user: User,
    c: Container,
    kb_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
):
    return {"batches": AsyncIngestionService(c).list_batches(user, kb_id=kb_id, limit=limit)}


@router.get("/ingestion/batches/{batch_id}")
def get_ingestion_batch(batch_id: str, user: User, c: Container):
    return AsyncIngestionService(c).get_batch(user, batch_id)


@router.post("/ingestion/batches/{batch_id}/items/{item_id}/retry")
def retry_ingestion_batch_item(batch_id: str, item_id: str, user: User, c: Container):
    return AsyncIngestionService(c).retry_failed_item(user, batch_id, item_id)


# ------------------------------------------------------------------
# Pillar 3: OIDC/OAuth2 PKCE SSO、部门动态 RBAC 与组织同步
# ------------------------------------------------------------------


@router.get("/sso/public-providers")
def list_public_sso_providers(c: Container):
    return {"providers": EnterpriseIdentityService(c).list_public_providers()}


@router.get("/sso/providers")
def list_sso_providers(user: User, c: Container):
    return {"providers": EnterpriseIdentityService(c).list_providers(user)}


@router.post("/sso/providers")
def create_sso_provider(body: SsoProviderCreateBody, user: User, c: Container):
    return EnterpriseIdentityService(c).create_provider(
        admin=user,
        name=body.name,
        protocol=body.protocol,
        issuer_url=body.issuer_url,
        authorization_endpoint=body.authorization_endpoint,
        token_endpoint=body.token_endpoint,
        userinfo_endpoint=body.userinfo_endpoint,
        client_id=body.client_id,
        client_secret_alias=body.client_secret_alias,
        scopes=body.scopes,
        default_department=body.default_department,
        auto_provision=body.auto_provision,
    )


@router.post("/sso/providers/{provider_id}/toggle")
def toggle_sso_provider(provider_id: str, body: SsoToggleBody, user: User, c: Container):
    return EnterpriseIdentityService(c).toggle_provider(user, provider_id, body.enabled)


@router.delete("/sso/providers/{provider_id}")
def delete_sso_provider(provider_id: str, user: User, c: Container):
    return EnterpriseIdentityService(c).delete_provider(user, provider_id)


@router.post("/sso/{provider_id}/authorize")
def start_sso_authorize(provider_id: str, body: SsoAuthorizeBody, c: Container):
    return EnterpriseIdentityService(c).start_authorize(provider_id, body.redirect_uri)


@router.post("/sso/{provider_id}/callback")
def complete_sso_callback(provider_id: str, body: SsoCallbackBody, c: Container):
    return EnterpriseIdentityService(c).complete_callback(
        provider_id=provider_id, code=body.code, state=body.state
    )


@router.get("/rbac/department-bindings")
def list_department_bindings(user: User, c: Container):
    return {"bindings": EnterpriseIdentityService(c).list_department_bindings(user)}


@router.post("/rbac/department-bindings")
def upsert_department_binding(body: DeptBindingBody, user: User, c: Container):
    return EnterpriseIdentityService(c).upsert_department_binding(
        admin=user, department=body.department, kb_id=body.kb_id, role=body.role
    )


@router.delete("/rbac/department-bindings/{binding_id}")
def delete_department_binding(binding_id: str, user: User, c: Container):
    return EnterpriseIdentityService(c).delete_department_binding(user, binding_id)


@router.post("/org/sync-users")
def sync_organization_users(body: OrgSyncBody, user: User, c: Container):
    return EnterpriseIdentityService(c).sync_org_users(
        admin=user, records=[u.model_dump() for u in body.users]
    )


# ------------------------------------------------------------------
# Pillar 2: 真实企业微信（WXBizMsgCrypt）与飞书事件订阅 2.0 协议
# ------------------------------------------------------------------


def _load_active_channel(c: AppContainer, channel_id: str, expected_type: str) -> Any:
    with c.db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM channels WHERE channel_id=?", (channel_id,)
        ).fetchone()
    if not row or row["channel_type"] != expected_type:
        raise NotFoundError("渠道不存在或类型不匹配")
    if not row["enabled"]:
        raise ForbiddenError("该渠道已停用")
    check_db_rate_limit(c.db, f"chn:{channel_id}", int(row["rate_limit_rpm"]))
    return row


def _run_bound_channel_agent(
    c: AppContainer,
    row: Any,
    *,
    query: str,
    external_session_id: str,
    event_id: str,
) -> dict[str, Any]:
    channel_id = row["channel_id"]
    if event_id:
        with c.db.connect() as conn:
            dup = conn.execute(
                "SELECT response_json FROM channel_dedup WHERE channel_id=? AND event_key=?",
                (channel_id, event_id),
            ).fetchone()
        if dup:
            cached = json.loads(dup["response_json"])
            cached["deduplicated"] = True
            return cached

    creator = c.auth_repo.get_by_id(row["created_by"])
    if not creator or not creator.is_active:
        raise ForbiddenError("渠道绑定的授权人账号已停用")

    bound_kbs = json.loads(row["kb_ids_json"] or "[]")
    isolated_session = f"{row['channel_type']}:{channel_id}:{external_session_id[:64]}"
    run = AgentService(c).start_run(
        user=creator,
        agent_id=row["agent_id"],
        query=query,
        session_id=isolated_session,
        channel_type=row["channel_type"],
        channel_id=channel_id,
        allowed_kb_override=bound_kbs,
        allowed_tools_override=["kb_search", "read_source", "search_wiki"],
    )
    response = {
        "channel_id": channel_id,
        "channel_type": row["channel_type"],
        "run_id": run["run_id"],
        "answer": run["answer"],
        "citations": [
            {
                "citation_index": ci["citation_index"],
                "doc_title": ci["doc_title"],
                "version_label": ci["version_label"],
                "clause_code": ci["clause_code"],
                "excerpt": ci["excerpt"][:180],
                "download_allowed": False,
            }
            for ci in run["citations"]
        ],
        "deduplicated": False,
    }
    if event_id:
        with c.db.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO channel_dedup (channel_id, event_key, response_json, created_at) VALUES (?, ?, ?, ?)",
                (channel_id, event_id, json.dumps(response, ensure_ascii=False), utc_now_iso()),
            )
    return response


@router.post("/protocols/wecom/self-test")
def wecom_protocol_self_test(user: User, c: Container):
    """管理员本机协议自检：完整执行 WXBizMsgCrypt AES-256-CBC + SHA1 验签 + XML 加解密往返（不连外网）。"""
    if user.system_role != "admin":
        raise ForbiddenError("仅系统管理员可执行协议自检")
    t0 = perf_counter()
    aes_key = base64.b64encode(os.urandom(32)).decode("ascii").rstrip("=")
    token = secrets.token_hex(12)
    corp_id = "ww_self_test_corp"

    # 1. URL 验证 echostr 往返
    enc_echo, sig, ts, nonce = wecom_encrypt(
        token=token, encoding_aes_key=aes_key, receive_id=corp_id, plaintext="wikivela_echo_ok"
    )
    echo_back = wecom_decrypt(
        token=token,
        encoding_aes_key=aes_key,
        receive_id=corp_id,
        msg_signature=sig,
        timestamp=ts,
        nonce=nonce,
        encrypt_b64=enc_echo,
    )
    # 2. 加密 XML 消息往返 + 篡改签名拦截验证
    sample_xml = (
        "<xml><ToUserName><![CDATA[ww_bot]]></ToUserName>"
        "<FromUserName><![CDATA[emp_001]]></FromUserName>"
        "<MsgId>msg_self_001</MsgId><MsgType><![CDATA[text]]></MsgType>"
        "<Content><![CDATA[报销制度上限是多少？]]></Content></xml>"
    )
    enc_msg, sig2, ts2, nonce2 = wecom_encrypt(
        token=token, encoding_aes_key=aes_key, receive_id=corp_id, plaintext=sample_xml
    )
    outer_xml = f"<xml><Encrypt><![CDATA[{enc_msg}]]></Encrypt></xml>".encode("utf-8")
    parsed = parse_wecom_encrypted_xml(
        token=token,
        encoding_aes_key=aes_key,
        receive_id=corp_id,
        msg_signature=sig2,
        timestamp=ts2,
        nonce=nonce2,
        raw_xml=outer_xml,
    )
    tamper_blocked = False
    try:
        wecom_decrypt(
            token=token,
            encoding_aes_key=aes_key,
            receive_id=corp_id,
            msg_signature="0" * 40,
            timestamp=ts2,
            nonce=nonce2,
            encrypt_b64=enc_msg,
        )
    except AppError as exc:
        tamper_blocked = exc.code == "WECOM_INVALID_SIGNATURE"

    ok = (
        echo_back == "wikivela_echo_ok"
        and parsed.content == "报销制度上限是多少？"
        and tamper_blocked
    )
    elapsed_ms = round((perf_counter() - t0) * 1000, 2)
    append_audit_chain(
        c.db,
        actor_user_id=user.user_id,
        action="protocol.wecom.self_test",
        resource_type="protocol",
        resource_id="wecom_wxbizmsgcrypt",
        outcome="success" if ok else "failed",
        detail={"elapsed_ms": elapsed_ms, "tamper_blocked": tamper_blocked},
    )
    return {
        "ok": ok,
        "protocol": "WeCom WXBizMsgCrypt (SHA1 + AES-256-CBC PKCS#7-32B + XML)",
        "checks": {
            "url_verification_roundtrip": echo_back == "wikivela_echo_ok",
            "encrypted_xml_roundtrip": parsed.content == "报销制度上限是多少？",
            "invalid_signature_rejected": tamper_blocked,
        },
        "elapsed_ms": elapsed_ms,
    }


@router.post("/protocols/feishu/self-test")
def feishu_protocol_self_test(user: User, c: Container):
    """管理员本机协议自检：完整执行飞书事件订阅 2.0 AES-256-CBC 加解密、url_verification 与消息提取。"""
    if user.system_role != "admin":
        raise ForbiddenError("仅系统管理员可执行协议自检")
    t0 = perf_counter()
    enc_key = secrets.token_hex(16)
    vtok = secrets.token_hex(10)

    # 1. url_verification 加密往返
    enc_uv = feishu_encrypt_event(
        enc_key,
        {"type": "url_verification", "token": vtok, "challenge": "feishu_challenge_99"},
    )
    uv = parse_feishu_event_v2(enc_uv, encrypt_key=enc_key, verification_token=vtok)

    # 2. im.message.receive_v1 加密往返
    enc_msg = feishu_encrypt_event(
        enc_key,
        {
            "schema": "2.0",
            "header": {
                "event_id": "evt_self_001",
                "event_type": "im.message.receive_v1",
                "token": vtok,
            },
            "event": {
                "sender": {"sender_id": {"open_id": "ou_test_001"}},
                "message": {
                    "chat_id": "oc_test_001",
                    "content": json.dumps({"text": "研发上线前需要哪些检查？"}, ensure_ascii=False),
                },
            },
        },
    )
    parsed = parse_feishu_event_v2(enc_msg, encrypt_key=enc_key, verification_token=vtok)

    # 3. 错误 Verification Token 拦截
    bad_tok_blocked = False
    try:
        parse_feishu_event_v2(enc_msg, encrypt_key=enc_key, verification_token="wrong_tok")
    except AppError as exc:
        bad_tok_blocked = exc.code == "FEISHU_INVALID_TOKEN"

    ok = (
        uv.kind == "url_verification"
        and uv.challenge == "feishu_challenge_99"
        and parsed.kind == "message"
        and parsed.text == "研发上线前需要哪些检查？"
        and bad_tok_blocked
    )
    elapsed_ms = round((perf_counter() - t0) * 1000, 2)
    append_audit_chain(
        c.db,
        actor_user_id=user.user_id,
        action="protocol.feishu.self_test",
        resource_type="protocol",
        resource_id="feishu_event_v2",
        outcome="success" if ok else "failed",
        detail={"elapsed_ms": elapsed_ms, "bad_token_blocked": bad_tok_blocked},
    )
    return {
        "ok": ok,
        "protocol": "Feishu Event Subscription v2 (SHA256-AES-256-CBC + url_verification)",
        "checks": {
            "url_verification_challenge": uv.challenge == "feishu_challenge_99",
            "encrypted_message_roundtrip": parsed.text == "研发上线前需要哪些检查？",
            "invalid_token_rejected": bad_tok_blocked,
        },
        "elapsed_ms": elapsed_ms,
    }


@router.get("/protocols/wecom/{channel_id}")
def wecom_url_verify(
    channel_id: str,
    c: Container,
    msg_signature: str = Query(...),
    timestamp: str = Query(...),
    nonce: str = Query(...),
    echostr: str = Query(...),
):
    row = _load_active_channel(c, channel_id, "wecom_bot")
    alias = (row["secret_alias"] or "DEFAULT").strip().upper()
    token = os.environ.get(f"WIKIVELA_WECOM_{alias}_TOKEN", "").strip()
    aes_key = os.environ.get(f"WIKIVELA_WECOM_{alias}_AES_KEY", "").strip()
    corp_id = os.environ.get(f"WIKIVELA_WECOM_{alias}_CORP_ID", "").strip()
    if not token or not aes_key:
        raise AppError(
            f"未配置企业微信环境变量 WIKIVELA_WECOM_{alias}_TOKEN / _AES_KEY",
            code="WECOM_NOT_CONFIGURED",
            status_code=503,
        )
    plain = wecom_decrypt(
        token=token,
        encoding_aes_key=aes_key,
        receive_id=corp_id,
        msg_signature=msg_signature,
        timestamp=timestamp,
        nonce=nonce,
        encrypt_b64=echostr,
    )
    return PlainTextResponse(content=plain)


@router.post("/protocols/wecom/{channel_id}")
async def wecom_encrypted_callback(
    channel_id: str,
    request: Request,
    c: Container,
    msg_signature: str = Query(...),
    timestamp: str = Query(...),
    nonce: str = Query(...),
):
    row = _load_active_channel(c, channel_id, "wecom_bot")
    alias = (row["secret_alias"] or "DEFAULT").strip().upper()
    token = os.environ.get(f"WIKIVELA_WECOM_{alias}_TOKEN", "").strip()
    aes_key = os.environ.get(f"WIKIVELA_WECOM_{alias}_AES_KEY", "").strip()
    corp_id = os.environ.get(f"WIKIVELA_WECOM_{alias}_CORP_ID", "").strip()
    if not token or not aes_key:
        raise AppError(
            f"未配置企业微信环境变量 WIKIVELA_WECOM_{alias}_TOKEN / _AES_KEY",
            code="WECOM_NOT_CONFIGURED",
            status_code=503,
        )
    raw_xml = await request.body()
    msg = parse_wecom_encrypted_xml(
        token=token,
        encoding_aes_key=aes_key,
        receive_id=corp_id,
        msg_signature=msg_signature,
        timestamp=timestamp,
        nonce=nonce,
        raw_xml=raw_xml,
    )
    query = msg.content or "你好"
    result = _run_bound_channel_agent(
        c,
        row,
        query=query,
        external_session_id=msg.from_user or "wecom_user",
        event_id=msg.msg_id,
    )
    cite_titles = [
        f"[{ci['citation_index']}] {ci['doc_title']}" for ci in result["citations"][:3]
    ]
    reply_text = result["answer"]
    if cite_titles:
        reply_text = f"{reply_text}\n\n参考来源：" + "；".join(cite_titles)

    reply_xml = build_wecom_encrypted_reply_xml(
        token=token,
        encoding_aes_key=aes_key,
        receive_id=corp_id,
        to_user=msg.from_user,
        from_user=msg.to_user,
        reply_text=reply_text[:1800],
    )
    return Response(content=reply_xml, media_type="application/xml")


@router.post("/protocols/feishu/{channel_id}")
async def feishu_event_v2_callback(
    channel_id: str,
    request: Request,
    c: Container,
):
    row = _load_active_channel(c, channel_id, "feishu_bot")
    alias = (row["secret_alias"] or "DEFAULT").strip().upper()
    encrypt_key = os.environ.get(f"WIKIVELA_FEISHU_{alias}_ENCRYPT_KEY", "").strip()
    verify_token = os.environ.get(f"WIKIVELA_FEISHU_{alias}_VERIFY_TOKEN", "").strip()

    try:
        body = await request.json()
    except Exception as exc:
        raise ValidationError(f"飞书事件 JSON 无效：{exc}") from exc

    ev = parse_feishu_event_v2(
        body, encrypt_key=encrypt_key, verification_token=verify_token
    )
    if ev.kind == "url_verification":
        return {"challenge": ev.challenge}
    if ev.kind == "ignored":
        return {"ok": True, "ignored": True, "event_id": ev.event_id}

    result = _run_bound_channel_agent(
        c,
        row,
        query=ev.text or "你好",
        external_session_id=ev.chat_id or ev.sender_open_id or "feishu_chat",
        event_id=ev.event_id,
    )
    return {
        **result,
        "event_id": ev.event_id,
        "chat_id": ev.chat_id,
        "reply_payload": {
            "msg_type": "text",
            "content": json.dumps({"text": result["answer"]}, ensure_ascii=False),
        },
    }


# ------------------------------------------------------------------
# Pillar 4: 版本化迁移清单与防篡改审计哈希链
# ------------------------------------------------------------------


@router.get("/migrations")
def get_schema_migrations(user: User, c: Container):
    if user.system_role != "admin":
        raise ForbiddenError("仅系统管理员可查看数据库迁移记录")
    return {"migrations": list_migrations(c.db)}


@router.get("/audit")
def get_enterprise_audit(
    user: User,
    c: Container,
    limit: int = Query(default=50, ge=1, le=200),
):
    if user.system_role != "admin":
        raise ForbiddenError("仅系统管理员可查看防篡改审计日志")
    return {"entries": list_audit_chain(c.db, limit=limit)}


@router.get("/audit/verify")
def verify_enterprise_audit(user: User, c: Container):
    if user.system_role != "admin":
        raise ForbiddenError("仅系统管理员可执行审计哈希链校验")
    return verify_audit_chain(c.db)


# ------------------------------------------------------------------
# v0.8 C2: 授权网页站点预读与增量导入
# ------------------------------------------------------------------


class WebImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kb_id: str = Field(min_length=1, max_length=64)
    root_url: str = Field(min_length=1, max_length=500)
    allowed_prefix: str = Field(default="", max_length=200)
    max_pages: int = Field(default=10, ge=1, le=30)
    max_depth: int = Field(default=1, ge=0, le=2)
    tags: list[str] = Field(default_factory=list, max_length=10)
    selected_urls: list[str] = Field(default_factory=list, max_length=30)


@router.post("/web-import/preview")
def preview_web_import(body: WebImportBody, user: User, c: Container):
    from backend.integrations.web_import_service import WebImportService

    return WebImportService(c).preview(
        user=user,
        kb_id=body.kb_id,
        root_url=body.root_url,
        allowed_prefix=body.allowed_prefix,
        max_pages=body.max_pages,
        max_depth=body.max_depth,
    )


@router.post("/web-import/sync")
def sync_web_import(body: WebImportBody, user: User, c: Container):
    from backend.integrations.web_import_service import WebImportService

    return WebImportService(c).sync(
        user=user,
        kb_id=body.kb_id,
        root_url=body.root_url,
        allowed_prefix=body.allowed_prefix,
        max_pages=body.max_pages,
        max_depth=body.max_depth,
        tags=body.tags,
        selected_urls=body.selected_urls,
    )


# ------------------------------------------------------------------
# v0.8 C3: 企微与飞书受控主动回复（默认关闭 + 白名单 + 幂等回执）
# ------------------------------------------------------------------


class ActiveReplyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_id: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(min_length=1, max_length=120)
    reply_to_message_id: str = Field(default="", max_length=120)
    dry_run: bool = False


@router.post("/channels/{channel_id}/active-reply")
def trigger_channel_active_reply(
    channel_id: str, body: ActiveReplyBody, user: User, c: Container
):
    return ActiveReplyService(c).send_reply(
        admin=user,
        channel_id=channel_id,
        **body.model_dump(),
    )


@router.get("/channels/active-deliveries")
def list_channel_active_deliveries(
    user: User,
    c: Container,
    channel_id: str | None = Query(default=None),
):
    return {"deliveries": ActiveReplyService(c).list_deliveries(user, channel_id=channel_id)}
