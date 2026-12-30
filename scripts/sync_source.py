"""本地手动同步：python -m scripts.sync_source --help。"""
import argparse
import base64
import hashlib
import json
import os
import getpass
from urllib.parse import urlsplit

import httpx

from backend.core.deps import build_container
from backend.core.exceptions import ConflictError, AppError
from backend.ingestion.connectors import feishu, confluence, gitlab


def connection(args):
    service = "FEISHU" if args.kind.startswith("feishu") else args.kind.upper()
    token = os.environ.get(f"WIKIVELA_{service}_TOKEN", "").strip()
    if not token:
        raise ValueError("未提供来源凭据")
    if args.kind.startswith("feishu"):
        return "https://open.feishu.cn", {"Authorization": "Bearer " + token}
    host = args.host or ("https://gitlab.com" if args.kind == "gitlab" else "")
    url = urlsplit(host)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.query or url.fragment or url.path not in ("", "/")):
        raise ValueError("需要 HTTPS 站点根地址")
    if args.kind == "gitlab":
        return host.rstrip("/"), {"PRIVATE-TOKEN": token}
    email = os.environ.get("WIKIVELA_CONFLUENCE_EMAIL", "").strip()
    if not email:
        raise ValueError("未提供 Confluence 邮箱")
    return host.rstrip("/"), {"Authorization": "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()}


def sync(container, actor, kb_id, source, files, dry_run=False):
    container.space_service.require_kb_access(user=actor, kb_id=kb_id, require_manager=True)
    existing = {}
    local_edits = set()
    for row in container.doc_repo.list_versions_for_kb(kb_id, include_superseded=True):
        key = row["source_meta"].get("external_id")
        if key:
            existing[key] = row["doc_id"]
        elif row["is_active"] and row["index_status"] == "ready":
            local_edits.add(row["doc_id"])
    counts = dict(found=0, created=0, updated=0, unchanged=0, failed=0)
    for item in files:
        counts["found"] += 1
        if dry_run:
            continue
        key = hashlib.sha256(json.dumps([source, item.key], sort_keys=True).encode()).hexdigest()
        meta = {"external_id": key, "connector": source["kind"], "resource": item.key}
        if existing.get(key) in local_edits:
            counts["failed"] += 1
            continue
        if item.filename.lower().endswith(".md") and item.content.decode("utf-8-sig", "replace").lstrip().startswith("---"):
            # 外部 Markdown 的元数据不可控制库内文号或版本归属。
            filename = item.filename + ".txt"
        else:
            filename = item.filename
        params = dict(actor=actor, filename=filename, raw_bytes=item.content,
                      source_origin=source["kind"], source_meta=meta)
        try:
            if key in existing:
                result = container.document_service.update_document(
                    doc_id=existing[key], title=item.title, **params)
                action = "updated"
            else:
                result = container.document_service.upload_document(
                    kb_id=kb_id, overrides={"title": item.title}, **params)
                action = "created"
            existing[key] = result["doc_id"]
            counts[action if result["index_status"] == "ready" else "failed"] += 1
        except ConflictError as exc:
            counts["unchanged" if exc.code == "NO_CONTENT_CHANGE" else "failed"] += 1
        except AppError:
            counts["failed"] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description="将外部资料导入指定的维拉知识库。不会删除本地文档。")
    parser.add_argument("kind", choices=["feishu-wiki", "feishu-drive", "gitlab", "confluence"])
    parser.add_argument("--kb", required=True, help="维拉知识库 ID")
    parser.add_argument("--user", required=True, help="有管理权限的维拉账号")
    parser.add_argument("--root", required=True, help="空间 ID、文件夹 token 或 GitLab 项目 ID")
    parser.add_argument("--host", help="Confluence Cloud 或 GitLab 的 HTTPS 根地址")
    parser.add_argument("--ref", default="main", help="GitLab 分支或提交")
    parser.add_argument("--folder", default="", help="GitLab 仓库子目录")
    parser.add_argument("--dry-run", action="store_true", help="读取并统计可导入内容，不写入知识库")
    args = parser.parse_args()
    try:
        host, headers = connection(args)
        container = build_container()
        password = os.environ.get("WIKIVELA_SYNC_PASSWORD") or getpass.getpass("维拉登录密码：")
        token, _, user = container.auth_service.login(username=args.user, password=password)
        try:
            with httpx.Client(base_url=host, headers=headers, timeout=30) as client:
                source = dict(kind=args.kind, host=host, root=args.root)
                if args.kind == "gitlab":
                    source["ref"] = args.ref
                    files = gitlab(client, args.root, args.ref, args.folder)
                elif args.kind == "confluence":
                    files = confluence(client, args.root)
                else:
                    files = feishu(client, args.root, args.kind == "feishu-wiki")
                report = sync(container, user, args.kb, source, files, args.dry_run)
        finally:
            container.auth_service.logout(token, user)
    except (AppError, ValueError, KeyError, TypeError, httpx.HTTPError) as exc:
        code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
        parser.exit(1, f"同步中止（{code}），请核对地址、范围和凭据。已完成的文档保留。\n")
    print(json.dumps(report, ensure_ascii=False))
    if report["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
