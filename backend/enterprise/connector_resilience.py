"""连接器抗压封装：处理 HTTP 429 Retry-After 与瞬态 5xx 指数退避重试。"""

from __future__ import annotations

import time
from typing import Any

import httpx


def resilient_request(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    max_attempts: int = 3,
    base_delay: float = 0.25,
    **kwargs: Any,
) -> httpx.Response:
    """对 429 (遵守 Retry-After) 与 502/503/504 执行有界指数退避重试。"""
    last_resp: httpx.Response | None = None
    for attempt in range(1, max(1, max_attempts) + 1):
        resp = client.request(method, url, **kwargs)
        if resp.status_code not in {429, 502, 503, 504}:
            return resp
        last_resp = resp
        if attempt >= max_attempts:
            return resp
        retry_after = resp.headers.get("Retry-After")
        if retry_after and retry_after.isdigit():
            delay = min(5.0, float(retry_after))
        else:
            delay = min(5.0, base_delay * (2 ** (attempt - 1)))
        time.sleep(delay)
    assert last_resp is not None
    return last_resp
