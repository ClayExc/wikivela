"""非侵入式原生工具调用模型适配器（N52/N53）。

不改动 Codex 维护的 `backend/qa/llm_client.py` 既有 `stream_chat` 行为，
通过读取 `container.llm_client.settings` 调用 OpenAI-Compatible `tools` 参数，
并剥离 `<think>...</think>` 隐式推理，只返回动作决策、正文与用量统计。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.core.config import Settings

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def strip_reasoning_tags(text: str) -> str:
    cleaned = _THINK_BLOCK_RE.sub("", text or "")
    if "<think>" in cleaned:
        cleaned = cleaned.split("<think>", 1)[0]
    return cleaned.strip()


@dataclass
class ToolCallRequest:
    call_id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""
    parse_error: str | None = None


@dataclass
class AgentModelTurn:
    content: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    finish_reason: str = "stop"
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    unsupported_tools: bool = False
    unsupported_reason: str | None = None


class ToolCallingLLMAdapter:
    """复用现有部署级模型配置的原生 Function/Tool Calling 适配器。"""

    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def configured(self) -> bool:
        return self.settings.llm_configured

    def complete_with_tools(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        timeout_seconds: float | None = None,
    ) -> AgentModelTurn:
        cfg = self.settings
        if not cfg.llm_configured:
            raise RuntimeError("当前未启用对话模型")

        base = cfg.chat_base_url
        url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if cfg.llm_api_key.strip():
            headers["Authorization"] = f"Bearer {cfg.llm_api_key.strip()}"

        payload: dict[str, Any] = {
            "model": cfg.llm_model.strip(),
            "stream": False,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        timeout = timeout_seconds or cfg.llm_timeout_seconds
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, headers=headers, json=payload)

        if resp.status_code in {400, 404, 422}:
            body_text = resp.text[:400].lower()
            if any(
                kw in body_text
                for kw in ("tool", "function", "unsupported", "not support", "does not support")
            ):
                return AgentModelTurn(
                    unsupported_tools=True,
                    unsupported_reason="当前配置的模型或服务商不支持原生工具调用，可继续使用原有知识库问答入口。",
                )
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise ValueError("模型未返回有效选项")
        first = choices[0]
        msg = first.get("message") or {}
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}

        parsed_calls: list[ToolCallRequest] = []
        raw_calls = msg.get("tool_calls") or []
        for idx, tc in enumerate(raw_calls):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            name = str(fn.get("name") or "").strip()
            raw_args = fn.get("arguments")
            call_id = str(tc.get("id") or f"call_{idx + 1}")
            if isinstance(raw_args, dict):
                parsed_calls.append(
                    ToolCallRequest(
                        call_id=call_id,
                        name=name,
                        arguments=raw_args,
                        raw_arguments=json.dumps(raw_args, ensure_ascii=False),
                    )
                )
            else:
                raw_str = str(raw_args or "{}")
                try:
                    loaded = json.loads(raw_str) if raw_str.strip() else {}
                    if not isinstance(loaded, dict):
                        raise ValueError("工具参数必须为 JSON 对象")
                    parsed_calls.append(
                        ToolCallRequest(
                            call_id=call_id,
                            name=name,
                            arguments=loaded,
                            raw_arguments=raw_str,
                        )
                    )
                except Exception as exc:
                    parsed_calls.append(
                        ToolCallRequest(
                            call_id=call_id,
                            name=name,
                            arguments={},
                            raw_arguments=raw_str,
                            parse_error=f"参数 JSON 无效：{exc}",
                        )
                    )

        return AgentModelTurn(
            content=strip_reasoning_tags(str(msg.get("content") or "")),
            tool_calls=parsed_calls,
            finish_reason=str(first.get("finish_reason") or "stop"),
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            total_tokens=usage.get("total_tokens"),
        )
