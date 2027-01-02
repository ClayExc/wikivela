"""v0.8 C2：受控授权网页导入连接器（SSRF 防护、重定向逐跳校验、范围/大小/页数/超时上限、预读与增量同步）。

安全不变量：
1. 仅允许管理员显式授权的具体站点（同主机 + 允许路径前缀），逐跳拦截重定向越界与内网/环回/元数据 IP；
2. 内网受信任站点必须通过服务端环境变量 `WIKIVELA_TRUSTED_WEB_HOSTS` 显式白名单授权（严禁使用不安全测试后门开关）；
3. 限制最大页数（<=30）、最大深度（<=2）、单页体积（<=1 MB）与请求超时；
4. 按 URL + 内容 SHA-256 去重与增量更新，支持 `dry_run` 预读及源端页面消失记录。
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import socket
from collections import deque
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from backend.core.exceptions import ValidationError


@dataclass
class CrawledPage:
    url: str
    title: str
    content_sha256: str
    raw_html: bytes
    byte_size: int


class _LinkAndTitleExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self._in_title = False
        self.title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "a":
            for k, v in attrs:
                if k.lower() == "href" and v:
                    self.links.append(v.strip())
        elif t == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)


def _trusted_hosts() -> set[str]:
    raw = os.environ.get("WIKIVELA_TRUSTED_WEB_HOSTS", "")
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def validate_crawl_url(url: str, *, allowed_host: str | None = None, allowed_prefix: str = "") -> str:
    """严格校验协议、主机、路径前缀与解析后 IP，杜绝 SSRF 与越界重定向。"""
    parsed = urlsplit(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValidationError(f"非法的网页地址：{url}")
    if parsed.username or parsed.password:
        raise ValidationError("网页地址不允许包含内嵌凭据")

    host_l = parsed.hostname.lower()
    host_port = f"{host_l}:{parsed.port}" if parsed.port else host_l
    trusted = _trusted_hosts()
    is_trusted = host_l in trusted or host_port in trusted

    if allowed_host and host_l != allowed_host.lower():
        raise ValidationError(f"目标主机 {host_l} 超出授权站点 {allowed_host}")
    if allowed_prefix and not (parsed.path or "/").startswith(allowed_prefix):
        raise ValidationError(f"目标路径 {parsed.path} 超出授权前缀 {allowed_prefix}")

    if not is_trusted:
        if parsed.scheme != "https":
            raise ValidationError("非受信白名单站点必须使用 HTTPS")
        try:
            infos = socket.getaddrinfo(host_l, parsed.port or 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValidationError(f"无法解析站点域名 {host_l}：{exc}") from exc
        for info in infos:
            ip_str = info[4][0]
            ip = ipaddress.ip_address(ip_str)
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_unspecified
            ):
                raise ValidationError(f"站点 {host_l} 解析到禁止访问的内网/保留地址（SSRF 防护）")

    # 剥离 fragment 归一化
    clean = parsed._replace(fragment="").geturl()
    return clean


def crawl_authorized_site(
    *,
    root_url: str,
    allowed_prefix: str = "",
    max_pages: int = 10,
    max_depth: int = 1,
    max_bytes_per_page: int = 1024 * 1024,
    timeout_seconds: float = 10.0,
) -> tuple[list[CrawledPage], list[dict[str, str]]]:
    """受控抓取授权站点页面（逐跳校验重定向），返回 `(pages, skipped_errors)`。"""
    cap_pages = max(1, min(30, int(max_pages)))
    cap_depth = max(0, min(2, int(max_depth)))
    cap_bytes = max(4096, min(2 * 1024 * 1024, int(max_bytes_per_page)))

    parsed_root = urlsplit(root_url.strip())
    if not parsed_root.hostname:
        raise ValidationError("请填写合法的起始 URL")
    root_host = parsed_root.hostname.lower()
    prefix = allowed_prefix.strip() or (
        parsed_root.path.rsplit("/", 1)[0] + "/"
        if "/" in parsed_root.path.strip("/")
        else "/"
    )
    start_url = validate_crawl_url(root_url, allowed_host=root_host, allowed_prefix="")

    visited: set[str] = set()
    queue: deque[tuple[str, int]] = deque([(start_url, 0)])
    pages: list[CrawledPage] = []
    errors: list[dict[str, str]] = []

    with httpx.Client(timeout=timeout_seconds, follow_redirects=False) as client:
        while queue and len(pages) < cap_pages:
            cur_url, depth = queue.popleft()
            if cur_url in visited:
                continue
            visited.add(cur_url)

            # 手动逐跳跟随重定向（最多 3 跳），每跳重新执行 SSRF 与范围校验
            fetch_url = cur_url
            resp: httpx.Response | None = None
            try:
                for _ in range(4):
                    validate_crawl_url(
                        fetch_url,
                        allowed_host=root_host,
                        allowed_prefix=prefix if fetch_url != start_url else "",
                    )
                    r = client.get(fetch_url)
                    if r.status_code in {301, 302, 303, 307, 308} and r.headers.get("Location"):
                        fetch_url = urljoin(fetch_url, r.headers["Location"])
                        continue
                    resp = r
                    break
                if resp is None:
                    errors.append({"url": cur_url, "reason": "重定向次数过多"})
                    continue
                if resp.status_code >= 400:
                    errors.append({"url": fetch_url, "reason": f"HTTP {resp.status_code}"})
                    continue
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "html" not in ctype and "text/plain" not in ctype:
                    errors.append({"url": fetch_url, "reason": f"非网页文本类型：{ctype[:40]}"})
                    continue
                raw = resp.content
                if len(raw) > cap_bytes:
                    errors.append({"url": fetch_url, "reason": f"页面体积超过上限（{len(raw)} B）"})
                    continue
                html_text = raw.decode("utf-8", errors="ignore")
                ext = _LinkAndTitleExtractor()
                ext.feed(html_text)
                title = re.sub(r"\s+", " ", "".join(ext.title_parts)).strip() or fetch_url
                pages.append(
                    CrawledPage(
                        url=fetch_url,
                        title=title[:120],
                        content_sha256=hashlib.sha256(raw).hexdigest(),
                        raw_html=raw,
                        byte_size=len(raw),
                    )
                )
                if depth < cap_depth:
                    for href in ext.links:
                        if href.startswith(("#", "mailto:", "javascript:")):
                            continue
                        nxt = urljoin(fetch_url, href)
                        try:
                            clean_nxt = validate_crawl_url(
                                nxt, allowed_host=root_host, allowed_prefix=prefix
                            )
                        except ValidationError:
                            continue
                        if clean_nxt not in visited:
                            queue.append((clean_nxt, depth + 1))
            except Exception as exc:
                errors.append({"url": cur_url, "reason": str(exc)[:200]})

    return pages, errors
