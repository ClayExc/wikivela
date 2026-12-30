"""只读外部资料。凭据仅传给部署者指定的服务，不跟随外部重定向。"""
from __future__ import annotations

import json
import posixpath
from collections import deque
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, urlsplit

import httpx


@dataclass(frozen=True)
class SourceFile:
    key: str
    title: str
    filename: str
    content: bytes


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "li", "br", "tr", "h1", "h2", "h3", "h4", "div", "pre"}:
            self.parts.append("\n")
        if tag in {"td", "th"}:
            self.parts.append("\t")

    def handle_data(self, data):
        self.parts.append(data)


FORMATS = {".txt", ".md", ".docx", ".pdf"}


def segment(value: str) -> str:
    if not value or value in {".", ".."}:
        raise ValueError("资源标识无效")
    return quote(value, safe="")


def fetch(client, path, params=None, *, binary=False, limit=10*1024*1024):
    with client.stream("GET", path, params=params, follow_redirects=False) as response:
        response.raise_for_status()
        data = bytearray()
        for part in response.iter_bytes():
            if len(data) + len(part) > limit:
                raise ValueError("来源内容超出大小限制")
            data.extend(part)
        if binary:
            return bytes(data)
        return json.loads(data)


def feishu(client: httpx.Client, root: str, wiki: bool):
    """知识空间或云盘目录，广度优先遍历，跳过不支持的原生表格等类型。"""
    queue = deque([None if wiki else root])
    visited, files = set(), set()
    while queue:
        parent = queue.popleft()
        if parent in visited:
            continue
        visited.add(parent)
        if wiki:
            route = f"/open-apis/wiki/v2/spaces/{segment(root)}/nodes"
            params = {"parent_node_token": parent} if parent else {}
        else:
            route = "/open-apis/drive/v1/files"
            params = {"folder_token": parent}
        seen = set()
        while True:
            res = fetch(client, route, params)
            if res.get("code") != 0:
                raise ValueError("飞书请求未成功，请检查授权范围")
            page = res["data"]
            for entry in page["items" if wiki else "files"]:
                kind = entry["obj_type" if wiki else "type"]
                token = entry["obj_token" if wiki else "token"]
                title = entry["title" if wiki else "name"]
                if wiki and entry.get("has_child"):
                    queue.append(entry["node_token"])
                if kind == "folder" and not wiki:
                    queue.append(token)
                if token in files:
                    continue
                files.add(token)
                if kind == "docx":
                    raw = fetch(client, f"/open-apis/docx/v1/documents/{segment(token)}/raw_content")
                    if raw.get("code") != 0:
                        raise ValueError("飞书文档正文不可读")
                    yield SourceFile(token, title, "document.txt", raw["data"]["content"].encode())
                elif kind == "file" and posixpath.splitext(title)[1].lower() in FORMATS:
                    body = fetch(client, f"/open-apis/drive/v1/files/{segment(token)}/download", binary=True)
                    yield SourceFile(token, title, posixpath.basename(title), body)
            if not page.get("has_more"):
                break
            cursor = page.get("page_token")
            if not cursor or cursor in seen:
                raise ValueError("飞书分页游标异常")
            seen.add(cursor)
            params["page_token"] = cursor


def confluence(client: httpx.Client, space: str):
    path = f"/wiki/api/v2/spaces/{segment(space)}/pages"
    params = {"body-format": "storage", "limit": 25}
    seen = set()
    while True:
        page = fetch(client, path, params)
        for row in page["results"]:
            parser = PageText()
            parser.feed(row["body"]["storage"]["value"])
            parser.close()
            yield SourceFile(str(row["id"]), row["title"], "page.txt", "".join(parser.parts).strip().encode())
        link = page.get("_links", {}).get("next")
        if not link:
            break
        cursor = parse_qs(urlsplit(link).query).get("cursor", [None])[0]
        if not cursor or cursor in seen:
            raise ValueError("Confluence 分页游标异常")
        seen.add(cursor)
        params["cursor"] = cursor


def gitlab(client: httpx.Client, project: str, ref: str, folder: str):
    base = f"/api/v4/projects/{segment(project)}/repository"
    revision = fetch(client, base + "/commits/" + segment(ref))["id"]
    page = 1
    while True:
        params = {"recursive": "true", "ref": revision, "page": page, "per_page": 100}
        if folder:
            params["path"] = folder
        rows = fetch(client, base + "/tree", params)
        for item in rows:
            path = item["path"]
            if item["type"] != "blob" or posixpath.splitext(path)[1].lower() not in FORMATS:
                continue
            body = fetch(client, base + "/files/" + segment(path) + "/raw", {"ref": revision}, binary=True)
            yield SourceFile(path, path, posixpath.basename(path), body)
        if len(rows) < 100:
            break
        page += 1
