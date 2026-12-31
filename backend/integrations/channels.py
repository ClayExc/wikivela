"""v0.6 作用域 API Key、网页嵌入与企业微信/飞书机器人渠道服务（N64）。

安全不变量：
1. API Key 仅首次创建时返回明文原值，数据库仅存 SHA-256 哈希与前缀；支持作用域、过期时间、撤销与限流。
2. 渠道（网页嵌入 / 企业微信机器人 / 飞书机器人）硬绑定 `agent_id` 与 `kb_ids`，调用方绝不能扩大资料范围或工具集。
3. 回调验签（HMAC-SHA256）、事件去重防重放（`channel_dedup`）与滑动窗口限流。
4. 匿名访客严禁获得原文件下载权限，仅返回受限带出处文本回答。
5. 未经用户授权绝不向外部企业群发送真实网络消息。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.agents.runner import AgentService
from backend.core.deps import AppContainer
from backend.core.exceptions import (
    AppError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from backend.enterprise.security import check_db_rate_limit
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = {}


def check_rate_limit(bucket_key: str, rpm: int) -> None:
    limit = max(1, rpm)
    now = time.monotonic()
    with _RATE_LOCK:
        dq = _RATE_BUCKETS.setdefault(bucket_key, deque())
        while dq and now - dq[0] >= 60.0:
            dq.popleft()
        if len(dq) >= limit:
            raise AppError(
                "请求过于频繁，已触发接口限流，请稍后再试",
                code="RATE_LIMITED",
                status_code=429,
            )
        dq.append(now)


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def verify_hmac_signature(
    secret_alias: str, timestamp: str, raw_body: bytes, signature: str
) -> bool:
    alias = secret_alias.strip().upper()
    if not alias:
        return False
    secret = os.environ.get(f"WIKIVELA_CHANNEL_{alias}_SECRET", "").strip()
    if not secret or not signature:
        return False
    msg = f"{timestamp}.".encode("utf-8") + raw_body
    expected = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


class ChannelAndKeyService:
    def __init__(self, container: AppContainer):
        self.container = container

    # ------------------------------------------------------------------
    # 作用域 API Key
    # ------------------------------------------------------------------

    def list_api_keys(self, user: UserRecord) -> list[dict[str, Any]]:
        with self.container.db.connect() as conn:
            if user.system_role == "admin":
                rows = conn.execute(
                    "SELECT * FROM api_keys ORDER BY created_at DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM api_keys WHERE owner_user_id=? ORDER BY created_at DESC",
                    (user.user_id,),
                ).fetchall()
        return [self._serialize_key(r) for r in rows]

    @staticmethod
    def _serialize_key(r: Any) -> dict[str, Any]:
        return {
            "key_id": r["key_id"],
            "name": r["name"],
            "key_prefix": r["key_prefix"],
            "owner_user_id": r["owner_user_id"],
            "scopes": json.loads(r["scopes_json"] or "[]"),
            "kb_ids": json.loads(r["kb_ids_json"] or "[]"),
            "agent_id": r["agent_id"],
            "rate_limit_rpm": r["rate_limit_rpm"],
            "expires_at": r["expires_at"],
            "revoked_at": r["revoked_at"],
            "last_used_at": r["last_used_at"],
            "created_at": r["created_at"],
        }

    def create_api_key(
        self,
        *,
        user: UserRecord,
        name: str,
        kb_ids: list[str],
        agent_id: str | None = None,
        scopes: list[str] | None = None,
        expires_days: int = 30,
        rate_limit_rpm: int = 30,
    ) -> dict[str, Any]:
        clean_name = name.strip()[:80]
        if not clean_name or not kb_ids:
            raise ValidationError("请填写密钥名称并至少绑定一个知识库")
        for kb in kb_ids:
            self.container.space_service.require_kb_access(
                user=user, kb_id=kb, require_manager=True
            )
        if agent_id:
            AgentService(self.container).get_agent(user, agent_id)

        raw_key = f"wv_{secrets.token_urlsafe(24)}"
        prefix = raw_key[:10]
        key_id = f"key_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        exp = (
            (datetime.now(timezone.utc) + timedelta(days=max(1, min(365, expires_days)))).isoformat()
            if expires_days > 0
            else None
        )
        clean_scopes = [
            s for s in (scopes or ["agent:run"]) if s in {"agent:run", "kb:read"}
        ] or ["agent:run"]

        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO api_keys (
                    key_id, name, key_prefix, key_hash, owner_user_id,
                    scopes_json, kb_ids_json, agent_id, rate_limit_rpm,
                    expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key_id,
                    clean_name,
                    prefix,
                    hash_api_key(raw_key),
                    user.user_id,
                    json.dumps(clean_scopes),
                    json.dumps(list(dict.fromkeys(kb_ids))),
                    agent_id,
                    max(1, min(300, int(rate_limit_rpm))),
                    exp,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM api_keys WHERE key_id=?", (key_id,)).fetchone()
        self.container.audit_repo.record(
            actor_user_id=user.user_id,
            action="api_key.create",
            resource_type="api_key",
            resource_id=key_id,
            kb_id=kb_ids[0],
            outcome="success",
            detail={"name": clean_name, "prefix": prefix},
        )
        data = self._serialize_key(row)
        data["raw_key"] = raw_key  # 仅创建当次返回，后续不再回显
        return data

    def revoke_api_key(self, user: UserRecord, key_id: str) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            row = conn.execute("SELECT * FROM api_keys WHERE key_id=?", (key_id,)).fetchone()
        if not row:
            raise NotFoundError("API Key 不存在")
        if user.system_role != "admin" and row["owner_user_id"] != user.user_id:
            raise ForbiddenError("无权撤销他人的 API Key")
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute("UPDATE api_keys SET revoked_at=? WHERE key_id=?", (now, key_id))
            updated = conn.execute("SELECT * FROM api_keys WHERE key_id=?", (key_id,)).fetchone()
        return self._serialize_key(updated)

    def authenticate_api_key(self, raw_key: str) -> tuple[dict[str, Any], UserRecord]:
        if not raw_key or not raw_key.startswith("wv_"):
            raise AppError("无效的 API Key", code="UNAUTHORIZED", status_code=401)
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM api_keys WHERE key_hash=?", (hash_api_key(raw_key),)
            ).fetchone()
        if not row:
            raise AppError("API Key 不存在或已失效", code="UNAUTHORIZED", status_code=401)
        if row["revoked_at"]:
            raise AppError("该 API Key 已被撤销", code="KEY_REVOKED", status_code=401)
        if row["expires_at"] and row["expires_at"] < utc_now_iso():
            raise AppError("该 API Key 已过期", code="KEY_EXPIRED", status_code=401)
        check_db_rate_limit(self.container.db, f"key:{row['key_id']}", int(row["rate_limit_rpm"]))
        owner = self.container.auth_repo.get_by_id(row["owner_user_id"])
        if not owner or not owner.is_active:
            raise ForbiddenError("API Key 所属账号已停用")
        with self.container.db.connect() as conn:
            conn.execute(
                "UPDATE api_keys SET last_used_at=? WHERE key_id=?",
                (utc_now_iso(), row["key_id"]),
            )
        return self._serialize_key(row), owner

    def open_ask(
        self,
        *,
        raw_key: str,
        query: str,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """使用作用域 API Key 调用绑定助手（调用方无法覆盖 kb_ids 或工具白名单）。"""
        key_meta, owner = self.authenticate_api_key(raw_key)
        if not key_meta["agent_id"]:
            raise ValidationError("该 API Key 未绑定业务助手")
        run = AgentService(self.container).start_run(
            user=owner,
            agent_id=key_meta["agent_id"],
            query=query,
            session_id=session_id,
            channel_type="open_api",
            channel_id=key_meta["key_id"],
            allowed_kb_override=key_meta["kb_ids"],
            allowed_tools_override=["kb_search", "read_source", "search_wiki"],
        )
        return {
            "run_id": run["run_id"],
            "status": run["status"],
            "answer": run["answer"],
            "citations": [
                {
                    "citation_index": c["citation_index"],
                    "doc_title": c["doc_title"],
                    "version_label": c["version_label"],
                    "clause_code": c["clause_code"],
                    "excerpt": c["excerpt"],
                }
                for c in run["citations"]
            ],
            "elapsed_ms": run["elapsed_ms"],
        }

    # ------------------------------------------------------------------
    # 企业渠道（网页嵌入 / 企业微信机器人 / 飞书机器人）
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_channel(r: Any) -> dict[str, Any]:
        alias = (r["secret_alias"] or "").strip().upper()
        has_secret = bool(alias and os.environ.get(f"WIKIVELA_CHANNEL_{alias}_SECRET", "").strip())
        return {
            "channel_id": r["channel_id"],
            "channel_type": r["channel_type"],
            "name": r["name"],
            "agent_id": r["agent_id"],
            "kb_ids": json.loads(r["kb_ids_json"] or "[]"),
            "secret_alias": alias,
            "has_secret": has_secret,
            "rate_limit_rpm": r["rate_limit_rpm"],
            "allow_anonymous": bool(r["allow_anonymous"]),
            "enabled": bool(r["enabled"]),
            "created_by": r["created_by"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def list_channels(self, user: UserRecord) -> list[dict[str, Any]]:
        if user.system_role != "admin":
            raise ForbiddenError("仅系统管理员可查看企业渠道配置")
        with self.container.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM channels ORDER BY updated_at DESC"
            ).fetchall()
        return [self._serialize_channel(r) for r in rows]

    def create_channel(
        self,
        *,
        user: UserRecord,
        channel_type: str,
        name: str,
        agent_id: str,
        kb_ids: list[str],
        secret_alias: str = "",
        rate_limit_rpm: int = 30,
        allow_anonymous: bool = False,
    ) -> dict[str, Any]:
        if user.system_role != "admin":
            raise ForbiddenError("仅系统管理员可配置渠道")
        if channel_type not in {"web_embed", "wecom_bot", "feishu_bot"}:
            raise ValidationError("不支持的渠道类型")
        if not name.strip() or not kb_ids:
            raise ValidationError("请填写渠道名称并绑定知识库")
        AgentService(self.container).get_agent(user, agent_id)
        for kb in kb_ids:
            self.container.space_service.require_kb_access(
                user=user, kb_id=kb, require_manager=True
            )
        channel_id = f"chn_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO channels (
                    channel_id, channel_type, name, agent_id, kb_ids_json,
                    secret_alias, rate_limit_rpm, allow_anonymous, enabled,
                    created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (
                    channel_id,
                    channel_type,
                    name.strip()[:80],
                    agent_id,
                    json.dumps(list(dict.fromkeys(kb_ids))),
                    secret_alias.strip().upper()[:40],
                    max(1, min(300, int(rate_limit_rpm))),
                    1 if (allow_anonymous and channel_type == "web_embed") else 0,
                    user.user_id,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM channels WHERE channel_id=?", (channel_id,)
            ).fetchone()
        return self._serialize_channel(row)

    def toggle_channel(
        self, user: UserRecord, channel_id: str, enabled: bool
    ) -> dict[str, Any]:
        if user.system_role != "admin":
            raise ForbiddenError("仅系统管理员可启停渠道")
        with self.container.db.connect() as conn:
            cur = conn.execute(
                "UPDATE channels SET enabled=?, updated_at=? WHERE channel_id=?",
                (1 if enabled else 0, utc_now_iso(), channel_id),
            )
            if cur.rowcount == 0:
                raise NotFoundError("渠道不存在")
            row = conn.execute(
                "SELECT * FROM channels WHERE channel_id=?", (channel_id,)
            ).fetchone()
        return self._serialize_channel(row)

    def delete_channel(self, user: UserRecord, channel_id: str) -> dict[str, Any]:
        if user.system_role != "admin":
            raise ForbiddenError("仅系统管理员可删除渠道")
        with self.container.db.connect() as conn:
            cur = conn.execute("DELETE FROM channels WHERE channel_id=?", (channel_id,))
        if cur.rowcount == 0:
            raise NotFoundError("渠道不存在")
        return {"ok": True}

    def invoke_channel(
        self,
        *,
        channel_id: str,
        expected_type: str,
        query: str,
        external_session_id: str,
        event_id: str | None = None,
        signature: str | None = None,
        timestamp: str | None = None,
        raw_body: bytes = b"",
    ) -> dict[str, Any]:
        """处理网页嵌入或企微/飞书本地回调沙箱请求（验签、去重、限流、禁止扩权、禁止原文件下载）。"""

        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM channels WHERE channel_id=?", (channel_id,)
            ).fetchone()
        if not row or row["channel_type"] != expected_type:
            raise NotFoundError("渠道不存在或类型不匹配")
        if not row["enabled"]:
            raise ForbiddenError("该渠道已停用")

        check_db_rate_limit(self.container.db, f"chn:{channel_id}", int(row["rate_limit_rpm"]))

        # 机器人回调强制 HMAC 验签；网页嵌入非匿名模式同样验签
        need_sig = expected_type in {"wecom_bot", "feishu_bot"} or not bool(row["allow_anonymous"])
        if need_sig:
            if not verify_hmac_signature(
                row["secret_alias"], timestamp or "", raw_body, signature or ""
            ):
                raise AppError("渠道回调签名校验失败", code="INVALID_SIGNATURE", status_code=401)

        # 事件去重防重放
        if event_id:
            with self.container.db.connect() as conn:
                dup = conn.execute(
                    "SELECT response_json FROM channel_dedup WHERE channel_id=? AND event_key=?",
                    (channel_id, event_id),
                ).fetchone()
            if dup:
                cached = json.loads(dup["response_json"])
                cached["deduplicated"] = True
                return cached

        creator = self.container.auth_repo.get_by_id(row["created_by"])
        if not creator or not creator.is_active:
            raise ForbiddenError("渠道绑定的授权人账号已停用")

        bound_kbs = json.loads(row["kb_ids_json"] or "[]")
        isolated_session = f"{expected_type}:{channel_id}:{external_session_id[:64]}"
        run = AgentService(self.container).start_run(
            user=creator,
            agent_id=row["agent_id"],
            query=query,
            session_id=isolated_session,
            channel_type=expected_type,
            channel_id=channel_id,
            # 硬性锁定渠道绑定知识库与只读工具，调用方绝无法扩大范围或触发写入
            allowed_kb_override=bound_kbs,
            allowed_tools_override=["kb_search", "read_source", "search_wiki"],
        )

        # 匿名访客 / 外部渠道仅返回脱敏出处（不暴露内部原文件下载路径或敏感 ID）
        response = {
            "channel_id": channel_id,
            "channel_type": expected_type,
            "session_id": isolated_session,
            "run_id": run["run_id"],
            "status": run["status"],
            "answer": run["answer"],
            "citations": [
                {
                    "citation_index": c["citation_index"],
                    "doc_title": c["doc_title"],
                    "version_label": c["version_label"],
                    "clause_code": c["clause_code"],
                    "excerpt": c["excerpt"][:200],
                    "download_allowed": False,
                }
                for c in run["citations"]
            ],
            "deduplicated": False,
        }

        if event_id:
            with self.container.db.connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO channel_dedup (channel_id, event_key, response_json, created_at) VALUES (?, ?, ?, ?)",
                    (channel_id, event_id, json.dumps(response, ensure_ascii=False), utc_now_iso()),
                )
        return response
