"""v0.7 企业身份 SSO（OIDC/OAuth2 + PKCE S256）与部门动态 RBAC / 组织同步服务。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from backend.core.deps import AppContainer
from backend.core.exceptions import (
    AppError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from backend.core.security import hash_password
from backend.enterprise.security import append_audit_chain
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _validate_endpoint(raw_url: str, field_name: str) -> str:
    url = raw_url.strip()
    parsed = urlsplit(url)
    is_loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise ValidationError(f"{field_name} 必须为合法 URL")
    if parsed.scheme == "http" and not is_loopback:
        raise ValidationError(f"非本机回环的 {field_name} 必须使用 HTTPS")
    return url


def _decode_jwt_payload_unverified(jwt_token: str) -> dict[str, Any]:
    """解析经由 TLS 令牌端点直接换取的 OIDC id_token 载荷（服务端直连受信任 token_endpoint）。"""
    parts = jwt_token.split(".")
    if len(parts) != 3:
        return {}
    padded = parts[1] + "=" * ((4 - len(parts[1]) % 4) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except Exception:
        return {}


class EnterpriseIdentityService:
    def __init__(self, container: AppContainer):
        self.container = container

    # ------------------------------------------------------------------
    # OIDC / OAuth2 SSO 配置与授权码 + PKCE S256 流程
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_provider(r: Any, *, public_only: bool = False) -> dict[str, Any]:
        if public_only:
            return {
                "provider_id": r["provider_id"],
                "name": r["name"],
                "protocol": r["protocol"],
            }
        alias = (r["client_secret_alias"] or "").strip().upper()
        has_secret = bool(alias and os.environ.get(f"WIKIVELA_SSO_{alias}_SECRET", "").strip())
        return {
            "provider_id": r["provider_id"],
            "name": r["name"],
            "protocol": r["protocol"],
            "issuer_url": r["issuer_url"],
            "authorization_endpoint": r["authorization_endpoint"],
            "token_endpoint": r["token_endpoint"],
            "userinfo_endpoint": r["userinfo_endpoint"],
            "client_id": r["client_id"],
            "client_secret_alias": alias,
            "has_secret": has_secret,
            "scopes": r["scopes"],
            "default_department": r["default_department"],
            "auto_provision": bool(r["auto_provision"]),
            "enabled": bool(r["enabled"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def list_public_providers(self) -> list[dict[str, Any]]:
        with self.container.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sso_providers WHERE enabled=1 ORDER BY name ASC"
            ).fetchall()
        return [self._serialize_provider(r, public_only=True) for r in rows]

    def list_providers(self, admin: UserRecord) -> list[dict[str, Any]]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可查看 SSO 配置")
        with self.container.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sso_providers ORDER BY updated_at DESC"
            ).fetchall()
        return [self._serialize_provider(r, public_only=False) for r in rows]

    def create_provider(
        self,
        *,
        admin: UserRecord,
        name: str,
        protocol: str = "oidc",
        issuer_url: str = "",
        authorization_endpoint: str,
        token_endpoint: str,
        userinfo_endpoint: str,
        client_id: str,
        client_secret_alias: str = "",
        scopes: str = "openid profile email",
        default_department: str = "企业成员",
        auto_provision: bool = True,
    ) -> dict[str, Any]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可配置 SSO")
        if protocol not in {"oidc", "oauth2"}:
            raise ValidationError("协议仅支持 oidc 或 oauth2")
        auth_ep = _validate_endpoint(authorization_endpoint, "authorization_endpoint")
        tok_ep = _validate_endpoint(token_endpoint, "token_endpoint")
        ui_ep = _validate_endpoint(userinfo_endpoint, "userinfo_endpoint")

        pid = f"sso_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO sso_providers (
                    provider_id, name, protocol, issuer_url,
                    authorization_endpoint, token_endpoint, userinfo_endpoint,
                    client_id, client_secret_alias, scopes, default_department,
                    auto_provision, enabled, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (
                    pid,
                    name.strip()[:80],
                    protocol,
                    issuer_url.strip()[:300],
                    auth_ep,
                    tok_ep,
                    ui_ep,
                    client_id.strip()[:160],
                    client_secret_alias.strip().upper()[:40],
                    scopes.strip()[:200] or "openid profile email",
                    default_department.strip()[:60] or "企业成员",
                    1 if auto_provision else 0,
                    admin.user_id,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM sso_providers WHERE provider_id=?", (pid,)
            ).fetchone()
        append_audit_chain(
            self.container.db,
            actor_user_id=admin.user_id,
            action="sso.provider.create",
            resource_type="sso_provider",
            resource_id=pid,
            detail={"name": name.strip(), "protocol": protocol},
        )
        return self._serialize_provider(row)

    def toggle_provider(
        self, admin: UserRecord, provider_id: str, enabled: bool
    ) -> dict[str, Any]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可启停 SSO")
        with self.container.db.connect() as conn:
            cur = conn.execute(
                "UPDATE sso_providers SET enabled=?, updated_at=? WHERE provider_id=?",
                (1 if enabled else 0, utc_now_iso(), provider_id),
            )
            if cur.rowcount == 0:
                raise NotFoundError("SSO 提供商不存在")
            row = conn.execute(
                "SELECT * FROM sso_providers WHERE provider_id=?", (provider_id,)
            ).fetchone()
        return self._serialize_provider(row)

    def delete_provider(self, admin: UserRecord, provider_id: str) -> dict[str, Any]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可删除 SSO")
        with self.container.db.connect() as conn:
            cur = conn.execute(
                "DELETE FROM sso_providers WHERE provider_id=?", (provider_id,)
            )
        if cur.rowcount == 0:
            raise NotFoundError("SSO 提供商不存在")
        return {"ok": True}

    def start_authorize(self, provider_id: str, redirect_uri: str) -> dict[str, str]:
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM sso_providers WHERE provider_id=? AND enabled=1",
                (provider_id,),
            ).fetchone()
        if not row:
            raise NotFoundError("未找到已启用的 SSO 登录源")
        clean_redirect = _validate_endpoint(redirect_uri, "redirect_uri")

        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(16)
        verifier = secrets.token_urlsafe(32)
        challenge = _pkce_s256(verifier)
        now = utc_now_iso()
        exp = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()

        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO sso_states (
                    state, provider_id, nonce, code_verifier, redirect_uri,
                    expires_at, consumed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (state, provider_id, nonce, verifier, clean_redirect, exp, now),
            )

        params = {
            "response_type": "code",
            "client_id": row["client_id"],
            "redirect_uri": clean_redirect,
            "scope": row["scopes"],
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        sep = "&" if "?" in row["authorization_endpoint"] else "?"
        return {
            "provider_id": provider_id,
            "state": state,
            "authorize_url": f"{row['authorization_endpoint']}{sep}{urlencode(params)}",
        }

    def complete_callback(
        self, *, provider_id: str, code: str, state: str
    ) -> dict[str, Any]:
        """原子消费一次性 state -> PKCE 换取令牌 -> 拉取 UserInfo -> JIT 建号/同步部门权限 -> 签发会话。"""
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            st = conn.execute(
                "SELECT * FROM sso_states WHERE state=? AND provider_id=?",
                (state, provider_id),
            ).fetchone()
            if not st or st["consumed"] or st["expires_at"] < now:
                raise AppError("SSO 登录状态无效、已使用或已过期，请重新发起登录", code="INVALID_SSO_STATE", status_code=401)
            conn.execute("UPDATE sso_states SET consumed=1 WHERE state=?", (state,))
            prov = conn.execute(
                "SELECT * FROM sso_providers WHERE provider_id=? AND enabled=1",
                (provider_id,),
            ).fetchone()
        if not prov:
            raise NotFoundError("SSO 登录源已停用")

        form: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": st["redirect_uri"],
            "client_id": prov["client_id"],
            "code_verifier": st["code_verifier"],
        }
        alias = (prov["client_secret_alias"] or "").strip().upper()
        if alias:
            secret = os.environ.get(f"WIKIVELA_SSO_{alias}_SECRET", "").strip()
            if secret:
                form["client_secret"] = secret

        with httpx.Client(timeout=15.0) as client:
            tok_resp = client.post(prov["token_endpoint"], data=form)
            if tok_resp.status_code >= 400:
                raise AppError("OIDC 令牌换取失败，请核对客户端配置", code="SSO_TOKEN_FAILED", status_code=401)
            tok_data = tok_resp.json()
            access_token = str(tok_data.get("access_token") or "")
            id_claims = _decode_jwt_payload_unverified(str(tok_data.get("id_token") or ""))
            if id_claims.get("nonce") and id_claims["nonce"] != st["nonce"]:
                raise AppError("OIDC Nonce 校验不匹配", code="SSO_NONCE_MISMATCH", status_code=401)

            userinfo: dict[str, Any] = {}
            if access_token and prov["userinfo_endpoint"]:
                ui_resp = client.get(
                    prov["userinfo_endpoint"],
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if ui_resp.status_code == 200:
                    userinfo = ui_resp.json()

        claims = {**id_claims, **userinfo}
        raw_sub = str(claims.get("preferred_username") or claims.get("email") or claims.get("sub") or "").strip()
        if not raw_sub:
            raise AppError("OIDC 返回缺少用户唯一标识（sub/email/preferred_username）", code="SSO_NO_SUB", status_code=400)
        username = raw_sub.split("@")[0][:64]
        display_name = str(claims.get("name") or username).strip()[:64]
        department = str(claims.get("department") or prov["default_department"] or "企业成员").strip()[:64]
        is_active = bool(claims.get("active", True))

        existing = self.container.auth_repo.get_by_username(username)
        if existing is None:
            if not bool(prov["auto_provision"]):
                raise ForbiddenError("该企业账号未预置且已关闭自动开通，请联系管理员")
            if not is_active:
                raise ForbiddenError("该企业账号已停用")
            user = self.container.auth_repo.create_user(
                user_id=f"usr_{uuid.uuid4().hex[:10]}",
                username=username,
                display_name=display_name,
                department=department,
                system_role="member",
                password_hash=hash_password(secrets.token_urlsafe(24)),
            )
            self._apply_department_bindings(user.user_id, None, department, actor_id=user.user_id)
        else:
            old_dept = existing.department
            if not is_active:
                self._deactivate_user(existing.user_id)
                raise ForbiddenError("该企业账号已在身份源停用，所有会话已吊销")
            if old_dept != department or existing.display_name != display_name:
                with self.container.db.connect() as conn:
                    conn.execute(
                        "UPDATE users SET display_name=?, department=? WHERE user_id=?",
                        (display_name, department, existing.user_id),
                    )
                self._apply_department_bindings(
                    existing.user_id, old_dept, department, actor_id=existing.user_id
                )
            user = self.container.auth_repo.get_by_id(existing.user_id)
            assert user is not None

        raw_token, expires_at = self.container.auth_service._issue_session(user)
        append_audit_chain(
            self.container.db,
            actor_user_id=user.user_id,
            action="sso.login",
            resource_type="user",
            resource_id=user.user_id,
            detail={"provider_id": provider_id, "department": user.department},
        )
        return {
            "access_token": raw_token,
            "expires_at": expires_at,
            "user": {
                "user_id": user.user_id,
                "username": user.username,
                "display_name": user.display_name,
                "department": user.department,
                "system_role": user.system_role,
            },
        }

    # ------------------------------------------------------------------
    # 部门动态 RBAC 与组织架构同步（转岗撤旧权 + 离职踢出会话）
    # ------------------------------------------------------------------

    def list_department_bindings(self, admin: UserRecord) -> list[dict[str, Any]]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可查看部门权限映射")
        with self.container.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT b.*, k.name AS kb_name
                FROM department_kb_bindings b
                JOIN knowledge_bases k ON k.kb_id = b.kb_id
                ORDER BY b.department ASC, k.name ASC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_department_binding(
        self, *, admin: UserRecord, department: str, kb_id: str, role: str
    ) -> dict[str, Any]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可配置部门权限映射")
        clean_dept = department.strip()[:64]
        if not clean_dept or role not in {"reader", "manager"}:
            raise ValidationError("请填写部门名称与合法角色（reader/manager）")
        self.container.space_service.require_kb_access(
            user=admin, kb_id=kb_id, require_manager=True
        )
        bid = f"dep_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO department_kb_bindings (binding_id, department, kb_id, role, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(department, kb_id) DO UPDATE SET role=excluded.role
                """,
                (bid, clean_dept, kb_id, role, admin.user_id, now),
            )
            row = conn.execute(
                "SELECT * FROM department_kb_bindings WHERE department=? AND kb_id=?",
                (clean_dept, kb_id),
            ).fetchone()
            # 立即为该部门现有活跃成员授予对应权限
            members = conn.execute(
                "SELECT user_id FROM users WHERE department=? AND is_active=1 AND system_role='member'",
                (clean_dept,),
            ).fetchall()
        for m in members:
            self.container.space_repo.grant_membership(
                kb_id=kb_id, user_id=m["user_id"], role=role, granted_by=admin.user_id
            )
        append_audit_chain(
            self.container.db,
            actor_user_id=admin.user_id,
            action="rbac.department_binding.upsert",
            resource_type="department_binding",
            resource_id=row["binding_id"],
            kb_id=kb_id,
            detail={"department": clean_dept, "role": role, "affected_users": len(members)},
        )
        return dict(row)

    def delete_department_binding(
        self, admin: UserRecord, binding_id: str
    ) -> dict[str, Any]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可删除部门映射")
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM department_kb_bindings WHERE binding_id=?", (binding_id,)
            ).fetchone()
            if not row:
                raise NotFoundError("部门映射不存在")
            conn.execute(
                "DELETE FROM department_kb_bindings WHERE binding_id=?", (binding_id,)
            )
        append_audit_chain(
            self.container.db,
            actor_user_id=admin.user_id,
            action="rbac.department_binding.delete",
            resource_type="department_binding",
            resource_id=binding_id,
            kb_id=row["kb_id"],
            detail={"department": row["department"]},
        )
        return {"ok": True}

    def _apply_department_bindings(
        self, user_id: str, old_dept: str | None, new_dept: str, *, actor_id: str
    ) -> None:
        with self.container.db.connect() as conn:
            old_rows = (
                conn.execute(
                    "SELECT kb_id FROM department_kb_bindings WHERE department=?",
                    (old_dept,),
                ).fetchall()
                if old_dept and old_dept != new_dept
                else []
            )
            new_rows = conn.execute(
                "SELECT kb_id, role FROM department_kb_bindings WHERE department=?",
                (new_dept,),
            ).fetchall()

        new_kbs = {r["kb_id"] for r in new_rows}
        # 转岗撤回旧部门独占的知识库权限
        for r in old_rows:
            if r["kb_id"] not in new_kbs:
                self.container.space_repo.revoke_membership(
                    kb_id=r["kb_id"], user_id=user_id
                )
        for r in new_rows:
            self.container.space_repo.grant_membership(
                kb_id=r["kb_id"], user_id=user_id, role=r["role"], granted_by=actor_id
            )

    def _deactivate_user(self, user_id: str) -> None:
        with self.container.db.connect() as conn:
            conn.execute("UPDATE users SET is_active=0 WHERE user_id=?", (user_id,))
            conn.execute("DELETE FROM auth_sessions WHERE user_id=?", (user_id,))
            conn.execute("DELETE FROM kb_memberships WHERE user_id=?", (user_id,))

    def sync_org_users(
        self, *, admin: UserRecord, records: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """批量同步企业组织架构：自动开通新人、转岗切换部门知识库权限、离职立刻吊销全部会话与权限。"""
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可执行组织架构同步")
        stats = {"created": 0, "transferred": 0, "deactivated": 0, "unchanged": 0}
        for rec in records:
            username = str(rec.get("username") or "").strip()[:64]
            if not username:
                continue
            display_name = str(rec.get("display_name") or username).strip()[:64]
            department = str(rec.get("department") or "企业成员").strip()[:64]
            is_active = bool(rec.get("is_active", True))

            existing = self.container.auth_repo.get_by_username(username)
            if existing is None:
                if not is_active:
                    continue
                created = self.container.auth_repo.create_user(
                    user_id=f"usr_{uuid.uuid4().hex[:10]}",
                    username=username,
                    display_name=display_name,
                    department=department,
                    system_role="member",
                    password_hash=hash_password(secrets.token_urlsafe(24)),
                )
                self._apply_department_bindings(
                    created.user_id, None, department, actor_id=admin.user_id
                )
                stats["created"] += 1
            elif not is_active:
                self._deactivate_user(existing.user_id)
                stats["deactivated"] += 1
            elif existing.department != department or existing.display_name != display_name or not existing.is_active:
                old_dept = existing.department
                with self.container.db.connect() as conn:
                    conn.execute(
                        "UPDATE users SET display_name=?, department=?, is_active=1 WHERE user_id=?",
                        (display_name, department, existing.user_id),
                    )
                self._apply_department_bindings(
                    existing.user_id, old_dept, department, actor_id=admin.user_id
                )
                stats["transferred"] += 1
            else:
                stats["unchanged"] += 1

        append_audit_chain(
            self.container.db,
            actor_user_id=admin.user_id,
            action="org.sync_users",
            resource_type="organization",
            resource_id="org_directory",
            detail=stats,
        )
        return stats
