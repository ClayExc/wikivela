"""轻量 OpenAI 兼容大模型客户端（基于 httpx，零重型框架依赖）。

未配置 ``WIKIVELA_LLM_API_KEY / BASE_URL / MODEL`` 时不触发任何外网请求，
系统自动以诚实的「检索预览」模式运行。
"""

from __future__ import annotations

import json
from typing import Iterator

import httpx

from backend.core.config import Settings


class OpenAICompatibleLLMClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def configured(self) -> bool:
        return self.settings.llm_configured

    def stream_chat(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> Iterator[str]:
        """以 SSE 流式读取 OpenAI 兼容接口的增量文本。"""

        if not self.configured:
            raise RuntimeError("未配置大模型接口参数")

        url = f"{self.settings.llm_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.settings.llm_model,
            "temperature": 0.1,
            "stream": True,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=self.settings.llm_timeout_seconds) as client:
            with client.stream("POST", url, headers=headers, json=payload) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    text = delta.get("content")
                    if text:
                        yield str(text)
