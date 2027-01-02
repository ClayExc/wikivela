"""流式 Chat Completions。只将最终回答交给引用解析器。"""
from __future__ import annotations

import json
from typing import Iterator

import httpx

from backend.core.config import Settings


def _visible(parts: Iterator[str]) -> Iterator[str]:
    # MiniMax 等模型可在 content 内返回跨分片的思考区段。
    hidden = False
    buf = ""
    for part in parts:
        buf += part
        while buf:
            marker = "</think>" if hidden else "<think>"
            if marker in buf:
                prefix, buf = buf.split(marker, 1)
                if prefix and not hidden:
                    yield prefix
                hidden = not hidden
                continue
            pos = buf.rfind("<")
            end = pos if pos >= 0 and marker.startswith(buf[pos:]) else len(buf)
            if end and not hidden:
                yield buf[:end]
            buf = buf[end:]
            break
    if hidden:
        raise ValueError("模型未完成思考区段")
    if buf:
        yield buf


def _content(resp: httpx.Response, usage_sink: dict[str, int] | None = None) -> Iterator[str]:
    finished = False
    for line in resp.iter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        chunk = json.loads(data)
        if chunk.get("error"):
            raise ValueError("模型返回错误")
        if usage_sink is not None and isinstance(chunk.get("usage"), dict):
            u = chunk["usage"]
            if isinstance(u.get("prompt_tokens"), int):
                usage_sink["prompt_tokens"] = u["prompt_tokens"]
            if isinstance(u.get("completion_tokens"), int):
                usage_sink["completion_tokens"] = u["completion_tokens"]
        choices = chunk.get("choices") or []
        if not choices:
            continue
        first = choices[0]
        reason = first.get("finish_reason")
        if reason and reason != "stop":
            raise ValueError("回答被截断或未正常结束")
        finished |= reason == "stop"
        text = (first.get("delta") or {}).get("content")
        if isinstance(text, str) and text:
            yield text
    if not finished:
        raise ValueError("模型连接提前关闭")


class OpenAICompatibleLLMClient:
    def __init__(self, settings: Settings, metrics=None):
        self.settings = settings
        self.metrics = metrics

    @property
    def configured(self) -> bool:
        return self.settings.llm_configured

    def stream_chat(self, *, system_prompt: str, user_prompt: str) -> Iterator[str]:
        cfg = self.settings
        if not cfg.llm_configured:
            raise RuntimeError("未配置大模型接口参数")
        base = cfg.chat_base_url
        url = base if base.endswith("/chat/completions") else base + "/chat/completions"
        headers = {"Accept": "text/event-stream"}
        if cfg.llm_api_key.strip():
            headers["Authorization"] = "Bearer " + cfg.llm_api_key.strip()
        payload = {
            "model": cfg.llm_model.strip(), "stream": True,
            "messages": [{"role": "system", "content": system_prompt},
                         {"role": "user", "content": user_prompt}],
        }
        usage_sink: dict[str, int] = {}
        try:
            with httpx.Client(timeout=cfg.llm_timeout_seconds) as client:
                with client.stream("POST", url, headers=headers, json=payload) as resp:
                    resp.raise_for_status()
                    visible = False
                    for part in _visible(_content(resp, usage_sink=usage_sink)):
                        visible |= bool(part.strip())
                        yield part
                    if not visible:
                        raise ValueError("模型未返回有效正文")
            if self.metrics is not None:
                self.metrics.record_model_call(
                    "llm",
                    "ok",
                    prompt_tokens=usage_sink.get("prompt_tokens"),
                    completion_tokens=usage_sink.get("completion_tokens"),
                )
        except httpx.TimeoutException:
            if self.metrics is not None:
                self.metrics.record_model_call("llm", "timeout")
            raise
        except Exception:
            if self.metrics is not None:
                self.metrics.record_model_call("llm", "error")
            raise
