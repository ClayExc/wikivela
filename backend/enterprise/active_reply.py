"""v0.8 C3：企业微信与飞书主动回复适配器（默认关闭、白名单校验、幂等回执落库）。

严守安全红线：
1. 默认 `WIKIVELA_CHANNEL_ACTIVE_REPLY=0`（关闭），未经显式开启绝不发起任何外部主动推送；
2. 开启后仍强制校验 `WIKIVELA_CHANNEL_ACTIVE_ALLOWLIST` 目标白名单（群 ID / 成员 ID），不在白名单直接阻断并留痕；
3. 按 `(channel_id, idempotency_key)` 持久化幂等回执（`channel_active_deliveries`），防止重试重复刷屏。
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

import httpx

from backend.core.deps import AppContainer
from backend.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from backend.enterprise.connector_resilience import resilient_request
from backend.enterprise.security import append_audit_chain
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso


def _active_reply_enabled(container: AppContainer) -> bool:
    env_flag = os.environ.get("WIKIVELA_CHANNEL_ACTIVE_REPLY", "").strip()
    if env_flag in {"1", "true", "yes"}:
        return True
    if env_flag in {"0", "false", "no"}:
        return False
    return bool(container.settings.channel_active_reply)


def _target_allowlist() -> set[str]:
    raw = os.environ.get("WIKIVELA_CHANNEL_ACTIVE_ALLOWLIST", "")
    return {x.strip() for x in raw.split(",") if x.strip()}


class ActiveReplyService:
    def __init__(self, container: AppContainer):
        self.container = container

    def list_deliveries(self, admin: UserRecord, channel_id: str | None = None) -> list[dict[str, Any]]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可查看主动回复回执")
        with self.container.db.connect() as conn:
            if channel_id:
                rows = conn.execute(
                    "SELECT * FROM channel_active_deliveries WHERE channel_id=? ORDER BY created_at DESC LIMIT 50",
                    (channel_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM channel_active_deliveries ORDER BY created_at DESC LIMIT 50"
                ).fetchall()
        return [
            {
                "delivery_id": r["delivery_id"],
                "channel_id": r["channel_id"],
                "idempotency_key": r["idempotency_key"],
                "target_id": r["target_id"],
                "status": r["status"],
                "http_status": r["http_status"],
                "receipt": json.loads(r["receipt_json"] or "{}"),
                "error_message": r["error_message"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def send_reply(
        self,
        *,
        admin: UserRecord,
        channel_id: str,
        target_id: str,
        text: str,
        idempotency_key: str,
        reply_to_message_id: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可触发主动回复")
        clean_target = target_id.strip()[:120]
        clean_key = idempotency_key.strip()[:120]
        clean_text = text.strip()[:2000]
        if not clean_target or not clean_key or not clean_text:
            raise ValidationError("目标 ID、幂等键与消息正文均不能为空")

        with self.container.db.connect() as conn:
            chn = conn.execute(
                "SELECT * FROM channels WHERE channel_id=?", (channel_id,)
            ).fetchone()
            if not chn or chn["channel_type"] not in {"wecom_bot", "feishu_bot"}:
                raise NotFoundError("渠道不存在或不支持主动回复")
            dup = conn.execute(
                "SELECT * FROM channel_active_deliveries WHERE channel_id=? AND idempotency_key=?",
                (channel_id, clean_key),
            ).fetchone()
        if dup:
            return {
                "delivery_id": dup["delivery_id"],
                "channel_id": channel_id,
                "idempotency_key": clean_key,
                "target_id": dup["target_id"],
                "status": dup["status"],
                "http_status": dup["http_status"],
                "receipt": json.loads(dup["receipt_json"] or "{}"),
                "error_message": dup["error_message"],
                "deduplicated": True,
            }

        delivery_id = f"dlv_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()

        # 1) 默认关闭保护（或 dry_run）：绝不外发网络请求
        if dry_run or not _active_reply_enabled(self.container):
            status = "dry_run" if dry_run else "blocked"
            err = None if dry_run else "主动回复开关默认关闭（需显式配置 WIKIVELA_CHANNEL_ACTIVE_REPLY=1）"
            receipt = {"channel_type": chn["channel_type"], "preview_len": len(clean_text)}
            self._save_delivery(
                delivery_id, channel_id, clean_key, clean_target, status, None, receipt, err, now
            )
            return {
                "delivery_id": delivery_id,
                "channel_id": channel_id,
                "idempotency_key": clean_key,
                "target_id": clean_target,
                "status": status,
                "http_status": None,
                "receipt": receipt,
                "error_message": err,
                "deduplicated": False,
            }

        # 2) 目标白名单强校验
        allowlist = _target_allowlist()
        if clean_target not in allowlist:
            err = f"目标 {clean_target} 不在 WIKIVELA_CHANNEL_ACTIVE_ALLOWLIST 白名单中，已阻断发送"
            self._save_delivery(
                delivery_id, channel_id, clean_key, clean_target, "blocked", None, {}, err, now
            )
            append_audit_chain(
                self.container.db,
                actor_user_id=admin.user_id,
                action="channel.active_reply.blocked",
                resource_type="channel",
                resource_id=channel_id,
                outcome="blocked",
                detail={"target_id": clean_target},
            )
            raise ForbiddenError(err)

        # 3) 构造目标协议请求并发送至管理员配置的受控端点（测试环境仅指向本机模拟服务端）
        alias = (chn["secret_alias"] or "DEFAULT").strip().upper()
        if chn["channel_type"] == "wecom_bot":
            endpoint = os.environ.get(f"WIKIVELA_WECOM_{alias}_SEND_URL", "").strip()
            access_token = os.environ.get(f"WIKIVELA_WECOM_{alias}_ACCESS_TOKEN", "").strip()
            if not endpoint:
                raise ValidationError(f"未配置 WIKIVELA_WECOM_{alias}_SEND_URL")
            payload = {
                "touser": clean_target,
                "msgtype": "text",
                "text": {"content": clean_text},
            }
            headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}
        else:
            base = os.environ.get(f"WIKIVELA_FEISHU_{alias}_API_BASE", "").strip().rstrip("/")
            access_token = os.environ.get(f"WIKIVELA_FEISHU_{alias}_TENANT_TOKEN", "").strip()
            if not base:
                raise ValidationError(f"未配置 WIKIVELA_FEISHU_{alias}_API_BASE")
            if reply_to_message_id.strip():
                endpoint = f"{base}/im/v1/messages/{reply_to_message_id.strip()}/reply"
                payload = {
                    "msg_type": "text",
                    "content": json.dumps({"text": clean_text}, ensure_ascii=False),
                    "uuid": clean_key,
                }
            else:
                endpoint = f"{base}/im/v1/messages?receive_id_type=chat_id"
                payload = {
                    "receive_id": clean_target,
                    "msg_type": "text",
                    "content": json.dumps({"text": clean_text}, ensure_ascii=False),
                    "uuid": clean_key,
                }
            headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}

        try:
            with httpx.Client(timeout=10.0) as client:
                resp = resilient_request(
                    client, "POST", endpoint, json=payload, headers=headers, max_attempts=3
                )
            http_status = resp.status_code
            try:
                body = resp.json()
            except Exception:
                body = {"raw": resp.text[:300]}
            if resp.status_code >= 400:
                self._save_delivery(
                    delivery_id,
                    channel_id,
                    clean_key,
                    clean_target,
                    "failed",
                    http_status,
                    body if isinstance(body, dict) else {},
                    f"下游返回 HTTP {http_status}",
                    now,
                )
                return {
                    "delivery_id": delivery_id,
                    "channel_id": channel_id,
                    "idempotency_key": clean_key,
                    "target_id": clean_target,
                    "status": "failed",
                    "http_status": http_status,
                    "receipt": body if isinstance(body, dict) else {},
                    "error_message": f"下游返回 HTTP {http_status}",
                    "deduplicated": False,
                }
            self._save_delivery(
                delivery_id,
                channel_id,
                clean_key,
                clean_target,
                "sent",
                http_status,
                body if isinstance(body, dict) else {},
                None,
                now,
            )
            append_audit_chain(
                self.container.db,
                actor_user_id=admin.user_id,
                action="channel.active_reply.sent",
                resource_type="channel",
                resource_id=channel_id,
                outcome="success",
                detail={"target_id": clean_target, "http_status": http_status},
            )
            return {
                "delivery_id": delivery_id,
                "channel_id": channel_id,
                "idempotency_key": clean_key,
                "target_id": clean_target,
                "status": "sent",
                "http_status": http_status,
                "receipt": body if isinstance(body, dict) else {},
                "error_message": None,
                "deduplicated": False,
            }
        except Exception as exc:
            self._save_delivery(
                delivery_id, channel_id, clean_key, clean_target, "failed", None, {}, str(exc)[:300], now
            )
            return {
                "delivery_id": delivery_id,
                "channel_id": channel_id,
                "idempotency_key": clean_key,
                "target_id": clean_target,
                "status": "failed",
                "http_status": None,
                "receipt": {},
                "error_message": str(exc)[:300],
                "deduplicated": False,
            }

    def _save_delivery(
        self,
        delivery_id: str,
        channel_id: str,
        idempotency_key: str,
        target_id: str,
        status: str,
        http_status: int | None,
        receipt: dict[str, Any],
        error_message: str | None,
        created_at: str,
    ) -> None:
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO channel_active_deliveries (
                    delivery_id, channel_id, idempotency_key, target_id,
                    status, http_status, receipt_json, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    delivery_id,
                    channel_id,
                    idempotency_key,
                    target_id,
                    status,
                    http_status,
                    json.dumps(receipt, ensure_ascii=False),
                    error_message,
                    created_at,
                ),
            )
