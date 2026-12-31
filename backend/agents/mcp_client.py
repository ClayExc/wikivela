"""受信任 Streamable HTTP MCP 客户端（N55）。

安全原则：
1. 仅允许管理员配置受信任 HTTPS 或本地回环（测试沙箱）端点，禁止任意用户指定 URL 或执行本机命令。
2. 凭据仅通过服务端环境变量别名 `WIKIVELA_MCP_<ALIAS>_TOKEN` 读取，绝不透传主模型/应用密钥或回显明文。
3. 严格执行超时、响应体大小上限与工具白名单校验；外接服务默认关闭。
"""

from __future__ import annotations

import json
import os
import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.core.exceptions import ValidationError

_ALIAS_RE = re.compile(r"^[A-Za-z0-9_]{0,40}$")
_MAX_RESPONSE_BYTES = 128 * 1024
_MAX_TOOL_TEXT_CHARS = 8000


def validate_mcp_url(raw_url: str) -> str:
    url = raw_url.strip()
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValidationError("MCP 服务地址必须为合法的 HTTP/HTTPS URL")
    if parsed.username or parsed.password:
        raise ValidationError("MCP 地址中不得包含内嵌账号或密码")
    is_loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme == "http" and not is_loopback:
        raise ValidationError("非本机回环的 MCP 服务必须使用 HTTPS")
    return url


def validate_credential_alias(alias: str) -> str:
    clean = alias.strip().upper()
    if not _ALIAS_RE.match(clean):
        raise ValidationError("凭据别名仅支持字母、数字与下划线（不超过 40 字符）")
    return clean


def resolve_mcp_headers(credential_alias: str) -> tuple[dict[str, str], bool]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    alias = credential_alias.strip().upper()
    if not alias:
        return headers, False
    token = os.environ.get(f"WIKIVELA_MCP_{alias}_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
        return headers, True
    return headers, False


def _parse_jsonrpc_response(resp: httpx.Response) -> dict[str, Any]:
    raw = bytearray()
    for chunk in resp.iter_bytes():
        if len(raw) + len(chunk) > _MAX_RESPONSE_BYTES:
            raise ValueError("MCP 服务响应超出大小上限")
        raw.extend(chunk)
    content_type = (resp.headers.get("content-type") or "").lower()
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        raise ValueError("MCP 服务返回空响应")

    if "text/event-stream" in content_type or text.startswith("data:") or "\ndata:" in text:
        last_obj: dict[str, Any] | None = None
        for line in text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload and payload != "[DONE]":
                    parsed = json.loads(payload)
                    if isinstance(parsed, dict):
                        last_obj = parsed
        if last_obj is None:
            raise ValueError("MCP SSE 流未包含有效 JSON-RPC 消息")
        return last_obj

    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("MCP 响应格式必须为 JSON 对象")
    return parsed


def _rpc_call(
    endpoint_url: str,
    credential_alias: str,
    method: str,
    params: dict[str, Any] | None = None,
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    headers, _ = resolve_mcp_headers(credential_alias)
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params or {},
    }
    with httpx.Client(timeout=timeout_seconds, follow_redirects=False) as client:
        with client.stream("POST", endpoint_url, headers=headers, json=body) as resp:
            resp.raise_for_status()
            msg = _parse_jsonrpc_response(resp)
    if "error" in msg and msg["error"]:
        err = msg["error"]
        detail = err.get("message") if isinstance(err, dict) else str(err)
        raise ValueError(f"MCP 服务返回错误：{str(detail)[:200]}")
    result = msg.get("result")
    if not isinstance(result, dict):
        raise ValueError("MCP 响应缺少合法的 result 字段")
    return result


def discover_mcp_tools(
    endpoint_url: str,
    credential_alias: str,
    timeout_seconds: float = 10.0,
) -> list[dict[str, Any]]:
    """发现受信任 MCP 服务端暴露的工具元数据（默认只接受结构化只读工具描述）。"""

    try:
        _rpc_call(
            endpoint_url,
            credential_alias,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "WikiVela", "version": "0.5"},
            },
            timeout_seconds=timeout_seconds,
        )
    except Exception:
        # 部分极简本地 Streamable HTTP 服务端直接响应 tools/list
        pass

    result = _rpc_call(
        endpoint_url,
        credential_alias,
        "tools/list",
        {},
        timeout_seconds=timeout_seconds,
    )
    raw_tools = result.get("tools")
    if not isinstance(raw_tools, list):
        raise ValueError("MCP tools/list 未返回工具列表")

    cleaned: list[dict[str, Any]] = []
    for item in raw_tools[:64]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or len(name) > 80:
            continue
        annotations = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
        read_only = bool(annotations.get("readOnlyHint", True))
        if annotations.get("destructiveHint") is True:
            read_only = False
        cleaned.append(
            {
                "name": name,
                "description": str(item.get("description") or "")[:300],
                "inputSchema": item.get("inputSchema")
                if isinstance(item.get("inputSchema"), dict)
                else {"type": "object", "properties": {}},
                "read_only": read_only,
            }
        )
    return cleaned


def call_mcp_tool(
    endpoint_url: str,
    credential_alias: str,
    tool_name: str,
    arguments: dict[str, Any],
    timeout_seconds: float = 12.0,
) -> dict[str, Any]:
    """调用受信任 MCP 工具并严格截断返回大小。"""

    result = _rpc_call(
        endpoint_url,
        credential_alias,
        "tools/call",
        {"name": tool_name, "arguments": arguments},
        timeout_seconds=timeout_seconds,
    )
    content = result.get("content")
    text_parts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text_parts.append(str(block.get("text") or ""))
    elif isinstance(content, str):
        text_parts.append(content)
    elif "text" in result:
        text_parts.append(str(result["text"]))
    else:
        text_parts.append(json.dumps(result, ensure_ascii=False))

    combined = "\n".join(p for p in text_parts if p).strip()
    truncated = len(combined) > _MAX_TOOL_TEXT_CHARS
    if truncated:
        combined = combined[:_MAX_TOOL_TEXT_CHARS] + "\n…（结果已按上限截断）"
    return {
        "is_error": bool(result.get("isError", False)),
        "text": combined,
        "truncated": truncated,
    }
