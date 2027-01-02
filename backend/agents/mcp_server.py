"""v0.10 C4 标准 Streamable HTTP MCP Server（JSON-RPC 2.0，只读工具 + 作用域令牌 + 实时交集鉴权）。

协议与安全不变量：
1. 实现标准 MCP JSON-RPC 2.0 方法：`initialize`、`notifications/initialized`、`ping`、`tools/list`、`tools/call`；
2. 暴露 4 个只读工具并直接复用现有业务服务（零重复实现、零绕过权限）：
   - `search_knowledge` -> `QAService._prepare_plan`
   - `read_source` -> `DocumentService.get_chunk_detail`
   - `query_wiki` -> `Wiki.directory` + `Wiki.detail`（仅已发布页）
   - `ask_faq` -> `FaqService.match_query`
3. 令牌支持作用域、知识库限定、工具白名单、到期与吊销；有效权限严格取「令牌范围」与「所属用户当前实时权限」交集；
4. 所有调用与拒绝事件写入防篡改审计哈希链，绝不泄露密钥明文。
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.core.deps import AppContainer
from backend.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from backend.enterprise.security import append_audit_chain
from backend.services.faq_service import FaqService
from backend.services.wiki import Wiki
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_TOOLS: dict[str, dict[str, Any]] = {
    "search_knowledge": {
        "name": "search_knowledge",
        "description": "在当前令牌与用户实时授权交集的知识库范围内检索文档段落，返回带来源位置与摘录的授权结果。",
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "查询问题或关键词"},
                "kb_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选进一步收窄的目标知识库 ID 列表",
                },
                "apply_date": {"type": "string", "description": "可选业务日期 YYYY-MM-DD"},
                "top_k": {"type": "integer", "description": "返回引用条数（1-8）"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    "read_source": {
        "name": "read_source",
        "description": "读取授权知识库内指定 chunk_id 的原文段落详情。",
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
        "inputSchema": {
            "type": "object",
            "properties": {
                "chunk_id": {"type": "string", "description": "段落 ID"},
            },
            "required": ["chunk_id"],
            "additionalProperties": False,
        },
    },
    "query_wiki": {
        "name": "query_wiki",
        "description": "查询授权知识库中已发布的团队 Wiki 主题页摘要与正文。",
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "主题关键词（可为空）"},
                "kb_id": {"type": "string", "description": "可选指定单个授权知识库 ID"},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    "ask_faq": {
        "name": "ask_faq",
        "description": "在授权知识库中查询已审核启用的 FAQ 标准问答（遵循唯一精确匹配与反例拦截）。",
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "用户提问"},
                "kb_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选收窄的知识库 ID 列表",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class McpServerService:
    def __init__(self, container: AppContainer):
        self.container = container

    # ------------------------------------------------------------------
    # MCP Server 令牌管理
    # ------------------------------------------------------------------

    def create_token(
        self,
        *,
        user: UserRecord,
        name: str,
        kb_ids: list[str],
        allowed_tools: list[str] | None = None,
        expires_days: int = 30,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 80:
            raise ValidationError("令牌名称须为 1–80 个字符")
        if not kb_ids:
            raise ValidationError("请至少为 MCP 令牌限定一个授权知识库")
        auth_kbs = self.container.space_repo.get_authorized_kb_ids(
            user_id=user.user_id, is_admin=(user.system_role == "admin")
        )
        for kid in kb_ids:
            if kid not in auth_kbs:
                raise ForbiddenError(f"无权为知识库 {kid} 签发 MCP 令牌")
        tools = [t for t in (allowed_tools or list(MCP_SERVER_TOOLS.keys())) if t in MCP_SERVER_TOOLS]
        if not tools:
            raise ValidationError("请至少启用一个合法只读 MCP 工具")

        raw_token = f"wvmcp_{secrets.token_urlsafe(28)}"
        token_id = f"mcpt_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        exp = (
            (datetime.now(timezone.utc) + timedelta(days=max(1, min(365, int(expires_days))))).isoformat()
            if expires_days > 0
            else None
        )
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO mcp_server_tokens (
                    token_id, name, token_prefix, token_hash, owner_user_id,
                    scopes_json, kb_ids_json, allowed_tools_json,
                    expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, '["mcp:read"]', ?, ?, ?, ?)
                """,
                (
                    token_id,
                    clean_name,
                    raw_token[:14],
                    _hash_token(raw_token),
                    user.user_id,
                    json.dumps(list(dict.fromkeys(kb_ids)), ensure_ascii=False),
                    json.dumps(tools, ensure_ascii=False),
                    exp,
                    now,
                ),
            )
        append_audit_chain(
            self.container.db,
            actor_user_id=user.user_id,
            action="mcp_server.token.create",
            resource_type="mcp_server_token",
            resource_id=token_id,
            detail={"kb_count": len(kb_ids), "tools": tools},
        )
        return {
            "token_id": token_id,
            "name": clean_name,
            "token_prefix": raw_token[:14],
            "raw_token": raw_token,
            "kb_ids": list(dict.fromkeys(kb_ids)),
            "allowed_tools": tools,
            "expires_at": exp,
            "created_at": now,
        }

    def list_tokens(self, user: UserRecord) -> list[dict[str, Any]]:
        with self.container.db.connect() as conn:
            if user.system_role == "admin":
                rows = conn.execute(
                    "SELECT * FROM mcp_server_tokens ORDER BY created_at DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM mcp_server_tokens WHERE owner_user_id = ? ORDER BY created_at DESC",
                    (user.user_id,),
                ).fetchall()
        return [
            {
                "token_id": r["token_id"],
                "name": r["name"],
                "token_prefix": r["token_prefix"],
                "owner_user_id": r["owner_user_id"],
                "kb_ids": json.loads(r["kb_ids_json"] or "[]"),
                "allowed_tools": json.loads(r["allowed_tools_json"] or "[]"),
                "expires_at": r["expires_at"],
                "revoked_at": r["revoked_at"],
                "last_used_at": r["last_used_at"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def revoke_token(self, user: UserRecord, token_id: str) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM mcp_server_tokens WHERE token_id = ?", (token_id,)
            ).fetchone()
            if not row:
                raise NotFoundError("MCP 令牌不存在")
            if user.system_role != "admin" and row["owner_user_id"] != user.user_id:
                raise ForbiddenError("无权吊销他人的 MCP 令牌")
            now = utc_now_iso()
            conn.execute(
                "UPDATE mcp_server_tokens SET revoked_at = ? WHERE token_id = ?",
                (now, token_id),
            )
        append_audit_chain(
            self.container.db,
            actor_user_id=user.user_id,
            action="mcp_server.token.revoke",
            resource_type="mcp_server_token",
            resource_id=token_id,
        )
        return {"ok": True, "token_id": token_id, "revoked_at": now}

    def authenticate_token(self, raw_token: str | None) -> tuple[UserRecord, dict[str, Any], set[str]]:
        """校验 MCP 令牌有效性并返回 (owner_user, token_meta, effective_kb_ids_intersection)。"""
        if not raw_token or not raw_token.strip():
            raise ForbiddenError("缺少 MCP 访问令牌")
        thash = _hash_token(raw_token.strip())
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM mcp_server_tokens WHERE token_hash = ?", (thash,)
            ).fetchone()
            if not row:
                raise ForbiddenError("MCP 令牌无效")
            if row["revoked_at"]:
                raise ForbiddenError("MCP 令牌已被吊销")
            if row["expires_at"] and row["expires_at"] < utc_now_iso():
                raise ForbiddenError("MCP 令牌已过期")
            conn.execute(
                "UPDATE mcp_server_tokens SET last_used_at = ? WHERE token_id = ?",
                (utc_now_iso(), row["token_id"]),
            )

        owner = self.container.auth_repo.get_by_id(row["owner_user_id"])
        if not owner or not owner.is_active:
            raise ForbiddenError("MCP 令牌所属用户账号已停用")

        user_kbs = self.container.space_repo.get_authorized_kb_ids(
            user_id=owner.user_id, is_admin=(owner.system_role == "admin")
        )
        token_kbs = set(json.loads(row["kb_ids_json"] or "[]"))
        # 核心安全边界：有效权限严格取令牌范围与用户当前实时权限交集
        effective_kbs = token_kbs & user_kbs
        meta = {
            "token_id": row["token_id"],
            "allowed_tools": json.loads(row["allowed_tools_json"] or "[]"),
            "token_kb_ids": sorted(token_kbs),
        }
        return owner, meta, effective_kbs

    # ------------------------------------------------------------------
    # JSON-RPC 2.0 分发器
    # ------------------------------------------------------------------

    @staticmethod
    def _rpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _rpc_err(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def handle_jsonrpc(
        self, *, raw_token: str | None, body: dict[str, Any]
    ) -> dict[str, Any]:
        req_id = body.get("id")
        method = str(body.get("method") or "").strip()
        params = body.get("params") if isinstance(body.get("params"), dict) else {}

        try:
            owner, token_meta, effective_kbs = self.authenticate_token(raw_token)
        except ForbiddenError as exc:
            return self._rpc_err(req_id, -32001, exc.message)

        if method == "initialize":
            return self._rpc_ok(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "WikiVela-MCP-Server",
                        "version": self.container.settings.app_version,
                    },
                },
            )
        if method in {"notifications/initialized", "ping"}:
            return self._rpc_ok(req_id, {})

        allowed_tools = [t for t in token_meta["allowed_tools"] if t in MCP_SERVER_TOOLS]
        if method == "tools/list":
            return self._rpc_ok(
                req_id,
                {"tools": [MCP_SERVER_TOOLS[t] for t in allowed_tools]},
            )

        if method == "tools/call":
            tname = str(params.get("name") or "").strip()
            args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if tname not in MCP_SERVER_TOOLS:
                return self._rpc_err(req_id, -32601, f"未知工具：{tname}")
            if tname not in allowed_tools:
                append_audit_chain(
                    self.container.db,
                    actor_user_id=owner.user_id,
                    action="mcp_server.tool.denied",
                    resource_type="mcp_tool",
                    resource_id=tname,
                    outcome="forbidden",
                    detail={"token_id": token_meta["token_id"]},
                )
                return self._rpc_err(req_id, -32003, f"当前 MCP 令牌未授权调用工具：{tname}")
            try:
                text_out, meta_out = self._dispatch_tool(
                    owner=owner,
                    effective_kbs=effective_kbs,
                    tool_name=tname,
                    arguments=args,
                )
                append_audit_chain(
                    self.container.db,
                    actor_user_id=owner.user_id,
                    action="mcp_server.tool.call",
                    resource_type="mcp_tool",
                    resource_id=tname,
                    outcome="success",
                    detail={"token_id": token_meta["token_id"], "kb_count": len(effective_kbs)},
                )
                return self._rpc_ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": text_out}],
                        "structuredContent": meta_out,
                        "isError": False,
                    },
                )
            except (ForbiddenError, ValidationError, NotFoundError) as exc:
                append_audit_chain(
                    self.container.db,
                    actor_user_id=owner.user_id,
                    action="mcp_server.tool.call",
                    resource_type="mcp_tool",
                    resource_id=tname,
                    outcome="denied",
                    detail={"token_id": token_meta["token_id"], "reason": exc.message[:160]},
                )
                return self._rpc_ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": exc.message}],
                        "isError": True,
                    },
                )

        return self._rpc_err(req_id, -32601, f"不支持的 MCP 方法：{method}")

    def _dispatch_tool(
        self,
        *,
        owner: UserRecord,
        effective_kbs: set[str],
        tool_name: str,
        arguments: dict[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        if not effective_kbs:
            raise ForbiddenError("当前令牌与用户的有效知识库权限交集为空（可能已被撤权）")

        if tool_name == "search_knowledge":
            query = str(arguments.get("query") or "").strip()[:300]
            if not query:
                raise ValidationError("缺少必填参数 query")
            req_kbs = arguments.get("kb_ids")
            if req_kbs:
                bad = [k for k in req_kbs if k not in effective_kbs]
                if bad:
                    raise ForbiddenError("请求的知识库超出令牌与当前用户授权交集")
                target_kbs = list(dict.fromkeys(req_kbs))
            else:
                target_kbs = sorted(effective_kbs)
            top_k = max(1, min(8, int(arguments.get("top_k") or 5)))
            plan = self.container.qa_service._prepare_plan(
                user=owner,
                query=query,
                kb_ids=target_kbs,
                apply_date=arguments.get("apply_date"),
                session_id=None,
                inspect_only=True,
            )
            cites = plan.citations[:top_k]
            lines = [f"状态：{plan.status}"]
            for c in cites:
                lines.append(
                    f"[{c['citation_index']}] chunk_id={c['chunk_id']} | 《{c['doc_title']}》({c['version_label']} · {c['clause_code']}): {c['excerpt'][:220]}"
                )
            if not cites:
                lines.append(plan.preview_answer[:400])
            return "\n".join(lines), {"status": plan.status, "citations": cites}

        if tool_name == "read_source":
            chunk_id = str(arguments.get("chunk_id") or "").strip()
            if not chunk_id:
                raise ValidationError("缺少必填参数 chunk_id")
            detail = self.container.document_service.get_chunk_detail(
                actor=owner, chunk_id=chunk_id
            )
            if detail["kb_id"] not in effective_kbs:
                raise ForbiddenError("该段落所属知识库不在当前 MCP 令牌授权范围内")
            text = (
                f"文档：《{detail['doc_title']}》（{detail['version_label']} · {detail['location_label']}）\n"
                f"章节：{detail['section_path']}\n\n{detail['content']}"
            )
            return text, detail

        if tool_name == "query_wiki":
            q = str(arguments.get("query") or "").strip()[:200]
            kb_filter = arguments.get("kb_id")
            if kb_filter:
                if kb_filter not in effective_kbs:
                    raise ForbiddenError("目标知识库不在当前 MCP 令牌授权范围内")
                kbs = [kb_filter]
            else:
                kbs = sorted(effective_kbs)
            pages_out: list[dict[str, Any]] = []
            with self.container.db.connect() as conn:
                wiki = Wiki(conn, owner)
                for kid in kbs:
                    for p in wiki.directory(kid, q, "published")[:6]:
                        if p.get("status") != "published":
                            continue
                        det = wiki.detail(p["page_id"])
                        if det.get("status") != "published":
                            continue
                        pages_out.append(
                            {
                                "page_id": det["page_id"],
                                "kb_id": kid,
                                "title": det["title"],
                                "summary": det["summary"],
                                "content": (det.get("content") or "")[:1200],
                            }
                        )
            text = (
                "\n\n".join(f"## {p['title']}\n{p['summary']}\n{p['content'][:300]}" for p in pages_out)
                if pages_out
                else "未找到匹配的已发布 Wiki 主题页。"
            )
            return text, {"pages": pages_out}

        if tool_name == "ask_faq":
            query = str(arguments.get("query") or "").strip()[:300]
            if not query:
                raise ValidationError("缺少必填参数 query")
            req_kbs = arguments.get("kb_ids")
            if req_kbs:
                bad = [k for k in req_kbs if k not in effective_kbs]
                if bad:
                    raise ForbiddenError("请求的知识库超出当前 MCP 令牌授权交集")
                target_kbs = list(dict.fromkeys(req_kbs))
            else:
                target_kbs = sorted(effective_kbs)
            outcome = FaqService(self.container).match_query(
                query=query, kb_ids=target_kbs
            )
            if outcome.direct_entry:
                ent = outcome.direct_entry
                return (
                    f"{ent['answer']}\n> 来源：FAQ「{ent['standard_question']}」（{ent['kb_name']} · v{ent['revision']}）",
                    {"match_type": outcome.match_type, "entry": ent},
                )
            if outcome.match_type == "conflict_blocked":
                return (
                    "存在多个冲突的已授权 FAQ 答案，未直接采用单一结论。",
                    {"match_type": "conflict_blocked", "conflicts": outcome.conflict_entries},
                )
            return (
                "未命中唯一精确 FAQ 标准问答。",
                {"match_type": outcome.match_type, "candidates": outcome.candidates},
            )

        raise ValidationError(f"不支持的工具：{tool_name}")
