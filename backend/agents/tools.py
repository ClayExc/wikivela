"""v0.5 结构化工具注册表、参数校验、权限重验与受控执行（N52/N54/N55）。

核心安全不变量：
1. 未知工具、非法参数、未列入助手白名单的工具一律拒绝执行。
2. 每次工具执行都基于调用者实时权限与助手授权知识库交集重新核验（文档文本绝不能赋予工具权限）。
3. 只读工具受结果大小与超时上限约束；写工具（`create_draft_note`）必须先产出审批提案，仅在用户确认并二次验权后才写入。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from backend.agents.mcp_client import call_mcp_tool
from backend.core.deps import AppContainer
from backend.core.exceptions import ForbiddenError, ValidationError
from backend.services.wiki import Wiki
from backend.storage.auth_repo import UserRecord
from backend.storage.document_repo import format_location_label

MAX_TOOL_RESULT_CHARS = 6000

BUILTIN_TOOLS: dict[str, dict[str, Any]] = {
    "kb_search": {
        "name": "kb_search",
        "label": "库内检索",
        "description": "在当前助手授权的知识库范围内按问题检索相关文档段落，返回带来源位置与摘要的候选列表。",
        "access": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词或问题（1-300 字）"},
                "top_k": {"type": "integer", "description": "返回条数（1-6，默认 4）"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    "read_source": {
        "name": "read_source",
        "label": "读取原文段落",
        "description": "读取授权知识库内指定 chunk_id 的原文段落及上下文，用于精准核对细节。",
        "access": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "chunk_id": {"type": "string", "description": "由检索或 Wiki 返回的段落 ID"},
            },
            "required": ["chunk_id"],
            "additionalProperties": False,
        },
    },
    "search_wiki": {
        "name": "search_wiki",
        "label": "查找已发布 Wiki",
        "description": "在授权知识库中搜索已发布且可读的团队 Wiki 主题页标题与正文摘录。",
        "access": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "主题关键词（可选，留空返回全部已发布主题）"},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    "create_draft_note": {
        "name": "create_draft_note",
        "label": "生成待确认草稿（需审批）",
        "description": "将整理好的结论生成为目标知识库内的一篇待人工审核的 Wiki 草稿（写操作，必须由用户审批确认后才会落库）。",
        "access": "write",
        "parameters": {
            "type": "object",
            "properties": {
                "kb_id": {"type": "string", "description": "目标知识库 ID（必须在助手授权范围内且调用者具管理权限）"},
                "title": {"type": "string", "description": "草稿标题（1-120 字）"},
                "summary": {"type": "string", "description": "一句话摘要（可选）"},
                "content": {"type": "string", "description": "Markdown 正文内容"},
                "chunk_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "关联的同库来源 chunk_id 列表（可选）",
                },
            },
            "required": ["kb_id", "title", "content"],
            "additionalProperties": False,
        },
    },
}


@dataclass
class ToolExecOutcome:
    ok: bool
    tool_name: str
    access: str
    summary: str
    output_text: str
    elapsed_ms: float
    citations: list[dict[str, Any]] = field(default_factory=list)
    needs_approval: bool = False
    approval_target_kb_id: str | None = None
    approval_target_summary: str = ""
    approval_payload: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


def list_builtin_tool_catalog() -> list[dict[str, Any]]:
    return [
        {
            "name": t["name"],
            "label": t["label"],
            "description": t["description"],
            "access": t["access"],
            "parameters": t["parameters"],
        }
        for t in BUILTIN_TOOLS.values()
    ]


def _truncate(text: str, limit: int = MAX_TOOL_RESULT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…（结果已按上限截断）"


def resolve_authorized_kb_ids(
    container: AppContainer,
    user: UserRecord,
    agent_kb_ids: list[str],
) -> list[str]:
    """实时求取『助手配置知识库』与『调用者当前可读知识库』的交集。"""

    accessible = {
        row["kb_id"] for row in container.space_service.list_spaces(user)
    }
    if not agent_kb_ids:
        return []
    return [kb for kb in agent_kb_ids if kb in accessible]


def load_enabled_mcp_tools(
    container: AppContainer,
    mcp_server_ids: list[str],
    allowed_tools: list[str],
) -> dict[str, dict[str, Any]]:
    """加载该助手允许且服务端启用并列入白名单的受信任 MCP 只读工具。"""

    if not mcp_server_ids:
        return {}
    allowed_set = set(allowed_tools)
    out: dict[str, dict[str, Any]] = {}
    with container.db.connect() as conn:
        for sid in mcp_server_ids:
            row = conn.execute(
                "SELECT * FROM mcp_servers WHERE server_id=? AND enabled=1",
                (sid,),
            ).fetchone()
            if not row:
                continue
            server_allowed = set(json.loads(row["allowed_tools_json"] or "[]"))
            discovered = json.loads(row["discovered_tools_json"] or "[]")
            for item in discovered:
                tname = str(item.get("name") or "")
                if not tname or tname not in server_allowed:
                    continue
                if not item.get("read_only", True):
                    continue
                full_name = f"mcp:{sid}:{tname}"
                if full_name not in allowed_set:
                    continue
                out[full_name] = {
                    "name": full_name,
                    "mcp_server_id": sid,
                    "mcp_tool_name": tname,
                    "endpoint_url": row["endpoint_url"],
                    "credential_alias": row["credential_alias"],
                    "description": item.get("description") or f"MCP 工具 {tname}",
                    "parameters": item.get("inputSchema")
                    if isinstance(item.get("inputSchema"), dict)
                    else {"type": "object", "properties": {}},
                    "access": "read",
                }
    return out


def build_openai_tool_schemas(
    allowed_tools: list[str],
    mcp_tools: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    for name in allowed_tools:
        if name in BUILTIN_TOOLS:
            t = BUILTIN_TOOLS[name]
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                }
            )
        elif name in mcp_tools:
            t = mcp_tools[name]
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                }
            )
    return schemas


def _validate_args(tool_name: str, args: dict[str, Any], schema: dict[str, Any]) -> None:
    if not isinstance(args, dict):
        raise ValidationError(f"工具 {tool_name} 的参数必须为 JSON 对象")
    required = schema.get("required") or []
    for key in required:
        val = args.get(key)
        if val is None or (isinstance(val, str) and not val.strip()):
            raise ValidationError(f"工具 {tool_name} 缺少必填参数：{key}")
    if schema.get("additionalProperties") is False:
        allowed_props = set((schema.get("properties") or {}).keys())
        extra = set(args.keys()) - allowed_props
        if extra:
            raise ValidationError(f"工具 {tool_name} 包含未声明的参数：{', '.join(sorted(extra))}")


def execute_tool(
    *,
    container: AppContainer,
    user: UserRecord,
    agent: dict[str, Any],
    authorized_kb_ids: list[str],
    allowed_tools: list[str],
    mcp_tools: dict[str, dict[str, Any]],
    tool_name: str,
    arguments: dict[str, Any],
    timeout_seconds: float = 15.0,
) -> ToolExecOutcome:
    """严格校验并执行一次工具调用；写工具仅产出审批提案。"""

    start = perf_counter()
    if tool_name not in allowed_tools:
        return ToolExecOutcome(
            ok=False,
            tool_name=tool_name,
            access="unknown",
            summary=f"拒绝未授权或未知工具：{tool_name}",
            output_text="",
            elapsed_ms=round((perf_counter() - start) * 1000, 2),
            error=f"工具 `{tool_name}` 不在当前助手白名单中，禁止执行。",
        )

    # 1) 内置只读工具：kb_search
    if tool_name == "kb_search":
        try:
            _validate_args(tool_name, arguments, BUILTIN_TOOLS[tool_name]["parameters"])
            query = str(arguments["query"]).strip()[:300]
            top_k = int(arguments.get("top_k", 4))
            top_k = max(1, min(6, top_k))
            if not authorized_kb_ids:
                raise ForbiddenError("当前账号无权访问该助手绑定的任何知识库")
            for kb in authorized_kb_ids:
                container.space_service.require_kb_access(
                    user=user, kb_id=kb, require_manager=False
                )
            doc_ids = agent.get("document_ids") or None
            plan = container.qa_service._prepare_plan(
                user=user,
                session_id=None,
                query=query,
                kb_ids=authorized_kb_ids,
                document_ids=doc_ids if doc_ids else None,
                apply_date=None,
                inspect_only=True,
            )
            hits = plan.citations[:top_k]
            lines = []
            cites: list[dict[str, Any]] = []
            if plan.faq_match and plan.faq_match.get("faq_id"):
                fm = plan.faq_match
                lines.append(
                    f"[FAQ] faq_id={fm['faq_id']} | {fm.get('kb_name', '')} | "
                    f"标准问：{fm.get('standard_question', '')} | 修订 v{fm.get('revision', 1)} | "
                    f"标准答案：{plan.preview_answer[:320]}"
                )
            elif plan.faq_match and plan.faq_match.get("entries"):
                for fm in plan.faq_match["entries"][:4]:
                    lines.append(
                        f"[FAQ] faq_id={fm.get('faq_id', '')} | {fm.get('kb_name', '')} | "
                        f"标准问：{fm.get('standard_question', '')} | 修订 v{fm.get('revision', 1)} | "
                        f"标准答案：{str(fm.get('answer') or '')[:260]}"
                    )
            for idx, c in enumerate(hits, start=1):
                cdict = c.model_dump() if hasattr(c, "model_dump") else dict(c)
                cites.append(cdict)
                lines.append(
                    f"[{idx}] chunk_id={cdict['chunk_id']} | {cdict['doc_title']} "
                    f"({cdict['version_label']} · {cdict['clause_code']}): {cdict['excerpt'][:260]}"
                )
            text = _truncate("\n".join(lines) if lines else "未在授权知识库中检索到相关段落。")
            return ToolExecOutcome(
                ok=True,
                tool_name=tool_name,
                access="read",
                summary=f"检索「{query[:30]}」命中 {len(hits)} 条段落"
                + ("（含 FAQ 精确匹配）" if plan.faq_match and plan.faq_match.get("faq_id") else ""),
                output_text=text,
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
                citations=cites,
            )
        except Exception as exc:
            return ToolExecOutcome(
                ok=False,
                tool_name=tool_name,
                access="read",
                summary=f"库内检索失败：{exc}",
                output_text="",
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
                error=str(exc),
            )

    # 2) 内置只读工具：read_source
    if tool_name == "read_source":
        try:
            _validate_args(tool_name, arguments, BUILTIN_TOOLS[tool_name]["parameters"])
            chunk_id = str(arguments["chunk_id"]).strip()
            detail = container.doc_repo.get_chunk_with_meta(chunk_id)
            if not detail or detail["kb_id"] not in authorized_kb_ids:
                raise ForbiddenError("无权读取该来源段落（不在助手授权知识库范围内或已失效）")
            container.space_service.require_kb_access(
                user=user, kb_id=detail["kb_id"], require_manager=False
            )
            doc_ids = agent.get("document_ids") or []
            if doc_ids and detail["doc_id"] not in doc_ids:
                raise ForbiddenError("该文档不在助手限定的资料范围内")
            loc = format_location_label(
                location_unit=detail.get("location_unit") or "line",
                clause_code=detail.get("clause_code") or "",
                line_start=detail.get("line_start") or 1,
                line_end=detail.get("line_end") or 1,
                page_number=detail.get("page_number"),
                paragraph_start=detail.get("paragraph_start"),
                paragraph_end=detail.get("paragraph_end"),
            )
            content = _truncate(
                f"文档：{detail['doc_title']}（{detail['version_label']} · {loc}）\n"
                f"章节：{detail.get('section_path') or ''}\n"
                f"原文：\n{detail.get('content') or ''}"
            )
            cite = {
                "citation_index": 1,
                "chunk_id": detail["chunk_id"],
                "version_id": detail["version_id"],
                "doc_id": detail["doc_id"],
                "kb_id": detail["kb_id"],
                "doc_title": detail["doc_title"],
                "policy_code": detail.get("policy_code") or "",
                "version_label": detail["version_label"],
                "effective_from": detail.get("effective_from"),
                "effective_to": detail.get("effective_to"),
                "clause_code": loc,
                "section_path": detail.get("section_path") or "",
                "line_start": detail.get("line_start") or 1,
                "line_end": detail.get("line_end") or 1,
                "excerpt": (detail.get("content") or "")[:280],
            }
            return ToolExecOutcome(
                ok=True,
                tool_name=tool_name,
                access="read",
                summary=f"读取原文：{detail['doc_title']}（{loc}）",
                output_text=content,
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
                citations=[cite],
            )
        except Exception as exc:
            return ToolExecOutcome(
                ok=False,
                tool_name=tool_name,
                access="read",
                summary=f"读取原文失败：{exc}",
                output_text="",
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
                error=str(exc),
            )

    # 3) 内置只读工具：search_wiki（仅已发布且可读主题页，绝不泄漏草稿或 blocked 页）
    if tool_name == "search_wiki":
        try:
            _validate_args(tool_name, arguments, BUILTIN_TOOLS[tool_name]["parameters"])
            query = str(arguments.get("query") or "").strip()[:200]
            if not authorized_kb_ids:
                raise ForbiddenError("无权访问任何知识库")
            entries: list[str] = []
            with container.db.connect() as conn:
                wiki = Wiki(conn, user)
                for kb in authorized_kb_ids:
                    pages = wiki.directory(kb, query, "published")
                    for p in pages[:5]:
                        if p.get("status") != "published":
                            continue
                        detail = wiki.detail(p["page_id"])
                        if detail.get("status") != "published":
                            continue
                        entries.append(
                            f"- [{detail['title']}]（{detail['source_count']} 处来源）："
                            f"{(detail.get('summary') or detail.get('content') or '')[:240]}"
                        )
            text = _truncate(
                "\n".join(entries) if entries else "授权知识库中未找到匹配的已发布 Wiki 主题页。"
            )
            return ToolExecOutcome(
                ok=True,
                tool_name=tool_name,
                access="read",
                summary=f"查询已发布 Wiki 命中 {len(entries)} 篇",
                output_text=text,
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
            )
        except Exception as exc:
            return ToolExecOutcome(
                ok=False,
                tool_name=tool_name,
                access="read",
                summary=f"查询 Wiki 失败：{exc}",
                output_text="",
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
                error=str(exc),
            )

    # 4) 写工具：create_draft_note（不直接写入！先核验范围并生成审批提案）
    if tool_name == "create_draft_note":
        try:
            _validate_args(tool_name, arguments, BUILTIN_TOOLS[tool_name]["parameters"])
            target_kb_id = str(arguments["kb_id"]).strip()
            title = str(arguments["title"]).strip()[:120]
            summary = str(arguments.get("summary") or "").strip()[:300]
            content = str(arguments["content"]).strip()[:40000]
            chunk_ids = [
                str(c).strip()
                for c in (arguments.get("chunk_ids") or [])
                if str(c).strip()
            ][:16]
            if target_kb_id not in authorized_kb_ids:
                raise ForbiddenError("目标知识库不在助手授权范围内")
            # 提案阶段先验证管理权限，正式审批确认时会再次重验
            container.space_service.require_kb_access(
                user=user, kb_id=target_kb_id, require_manager=True
            )
            return ToolExecOutcome(
                ok=True,
                tool_name=tool_name,
                access="write",
                summary=f"待确认写入草稿「{title}」至知识库 {target_kb_id}",
                output_text="已生成写入草稿审批提案，等待用户确认后执行。",
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
                needs_approval=True,
                approval_target_kb_id=target_kb_id,
                approval_target_summary=f"在知识库 {target_kb_id} 中新建待确认 Wiki 草稿「{title}」（{len(content)} 字，引用 {len(chunk_ids)} 条来源）",
                approval_payload={
                    "kb_id": target_kb_id,
                    "title": title,
                    "summary": summary,
                    "content": content,
                    "chunk_ids": chunk_ids,
                },
            )
        except Exception as exc:
            return ToolExecOutcome(
                ok=False,
                tool_name=tool_name,
                access="write",
                summary=f"草稿写入校验未通过：{exc}",
                output_text="",
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
                error=str(exc),
            )

    # 5) 受信任 MCP 只读工具
    if tool_name in mcp_tools:
        spec = mcp_tools[tool_name]
        try:
            if not isinstance(arguments, dict):
                raise ValidationError("MCP 工具参数必须为 JSON 对象")
            res = call_mcp_tool(
                endpoint_url=spec["endpoint_url"],
                credential_alias=spec["credential_alias"],
                tool_name=spec["mcp_tool_name"],
                arguments=arguments,
                timeout_seconds=min(12.0, timeout_seconds),
            )
            if res["is_error"]:
                return ToolExecOutcome(
                    ok=False,
                    tool_name=tool_name,
                    access="read",
                    summary=f"MCP 工具 {spec['mcp_tool_name']} 返回错误",
                    output_text=res["text"],
                    elapsed_ms=round((perf_counter() - start) * 1000, 2),
                    error=res["text"][:300],
                )
            return ToolExecOutcome(
                ok=True,
                tool_name=tool_name,
                access="read",
                summary=f"执行外接 MCP 工具 {spec['mcp_tool_name']}",
                output_text=_truncate(res["text"]),
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
            )
        except Exception as exc:
            return ToolExecOutcome(
                ok=False,
                tool_name=tool_name,
                access="read",
                summary=f"MCP 工具执行失败：{exc}",
                output_text="",
                elapsed_ms=round((perf_counter() - start) * 1000, 2),
                error=str(exc),
            )

    return ToolExecOutcome(
        ok=False,
        tool_name=tool_name,
        access="unknown",
        summary=f"未知工具：{tool_name}",
        output_text="",
        elapsed_ms=round((perf_counter() - start) * 1000, 2),
        error=f"未知工具：{tool_name}",
    )


def commit_approved_write(
    *,
    container: AppContainer,
    user: UserRecord,
    tool_name: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """用户确认审批后，二次核验管理权限并执行幂等写入（落库为 Wiki 草稿）。"""

    if tool_name != "create_draft_note":
        raise ValidationError(f"不支持的审批写工具：{tool_name}")

    kb_id = str(payload["kb_id"])
    title = str(payload["title"]).strip()
    summary = str(payload.get("summary") or "").strip()
    content = str(payload["content"]).strip()
    chunk_ids = list(payload.get("chunk_ids") or [])

    # 二次强制核验实时管理权限
    container.space_service.require_kb_access(
        user=user, kb_id=kb_id, require_manager=True
    )

    source_refs: list[dict[str, Any]] = []
    for idx, cid in enumerate(chunk_ids, start=1):
        detail = container.doc_repo.get_chunk_with_meta(cid)
        if detail and detail["kb_id"] == kb_id:
            source_refs.append(
                {
                    "ref_index": idx,
                    "doc_id": detail["doc_id"],
                    "version_id": detail["version_id"],
                    "chunk_id": detail["chunk_id"],
                }
            )

    with container.db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        wiki = Wiki(conn, user)
        saved = wiki.save(
            kb_id,
            None,
            0,
            {
                "title": title,
                "summary": summary,
                "content": content,
                "source_refs": source_refs,
                "related_page_ids": [],
                "generated_by_model": False,
            },
        )
    container.audit_repo.record(
        actor_user_id=user.user_id,
        action="agent.approval.write_draft",
        resource_type="wiki_page",
        resource_id=saved["page_id"],
        kb_id=kb_id,
        outcome="success",
        detail={"title": title, "source_count": len(source_refs)},
    )
    return {
        "resource_type": "wiki_draft",
        "page_id": saved["page_id"],
        "kb_id": kb_id,
        "title": saved["title"],
        "revision": saved["revision"],
    }
