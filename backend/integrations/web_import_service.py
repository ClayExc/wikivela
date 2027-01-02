"""v0.8.1 A4 授权网页导入服务：按规范 URL 身份增量版本化、去重、防同名串档、不静默删档与失败重试。

核心不变量：
1. 每条页面以规范化 URL 的 SHA-256 生成稳定 `policy_code`（`WEB-<10位哈希>`），同名不同 URL 绝不串档；
2. 同一 URL 内容未变时自动跳过（不重复入库），内容变化时原地产生新版本并保留历史版本；
3. 抓取异常、范围收窄或远端页面消失时仅记录提示，绝不静默删除任何已有用户资料；
4. 完整保留 `source_url`、`root_url`、`allowed_prefix` 与 `content_sha256` 到版本元数据中。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Sequence

from backend.core.deps import AppContainer
from backend.core.exceptions import ConflictError
from backend.enterprise.security import append_audit_chain
from backend.integrations.web_crawler import CrawledPage, crawl_authorized_site
from backend.storage.auth_repo import UserRecord


def url_policy_code(url: str) -> str:
    digest = hashlib.sha256(url.strip().encode("utf-8")).hexdigest()[:10].upper()
    return f"WEB-{digest}"


def _safe_html_filename(title: str, code: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", title.strip())[:48].strip("_") or "webpage"
    return f"{cleaned}_{code[-4:].lower()}.html"


class WebImportService:
    def __init__(self, container: AppContainer):
        self.container = container

    def _find_existing_web_doc(self, kb_id: str, policy_code: str) -> dict[str, Any] | None:
        with self.container.db.connect() as conn:
            row = conn.execute(
                """
                SELECT d.doc_id, d.title, d.policy_code,
                       v.version_id, v.version_label, v.content_sha256, v.source_meta_json
                FROM documents d
                LEFT JOIN document_versions v
                  ON v.doc_id = d.doc_id AND v.is_active = 1 AND v.index_status = 'ready'
                WHERE d.kb_id = ? AND d.policy_code = ?
                ORDER BY v.created_at DESC LIMIT 1
                """,
                (kb_id, policy_code),
            ).fetchone()
        return dict(row) if row else None

    def _find_existing_urls_for_root(self, kb_id: str, root_url: str) -> list[dict[str, str]]:
        with self.container.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT d.doc_id, d.title, v.source_meta_json
                FROM document_versions v
                JOIN documents d ON d.doc_id = v.doc_id
                WHERE v.kb_id = ? AND v.source_origin = 'web_import'
                  AND v.is_active = 1 AND v.index_status = 'ready'
                """,
                (kb_id,),
            ).fetchall()
        out: list[dict[str, str]] = []
        for r in rows:
            meta = json.loads(r["source_meta_json"] or "{}")
            if meta.get("root_url") == root_url and meta.get("source_url"):
                out.append({"doc_id": r["doc_id"], "title": r["title"], "url": str(meta["source_url"])})
        return out

    def preview(
        self,
        *,
        user: UserRecord,
        kb_id: str,
        root_url: str,
        allowed_prefix: str = "",
        max_pages: int = 10,
        max_depth: int = 1,
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=user, kb_id=kb_id, require_manager=True
        )
        pages, errors = crawl_authorized_site(
            root_url=root_url,
            allowed_prefix=allowed_prefix,
            max_pages=max_pages,
            max_depth=max_depth,
        )
        preview_pages: list[dict[str, Any]] = []
        for p in pages:
            code = url_policy_code(p.url)
            existing = self._find_existing_web_doc(kb_id, code)
            if existing is None:
                p_status = "new"
            elif existing.get("content_sha256") == p.content_sha256:
                p_status = "unchanged"
            else:
                p_status = "updated"
            preview_pages.append(
                {
                    "url": p.url,
                    "title": p.title,
                    "byte_size": p.byte_size,
                    "content_sha256": p.content_sha256[:16],
                    "policy_code": code,
                    "page_status": p_status,
                }
            )
        return {"pages": preview_pages, "errors": errors}

    def sync(
        self,
        *,
        user: UserRecord,
        kb_id: str,
        root_url: str,
        allowed_prefix: str = "",
        max_pages: int = 10,
        max_depth: int = 1,
        tags: Sequence[str] | None = None,
        selected_urls: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=user, kb_id=kb_id, require_manager=True
        )
        pages, crawl_errors = crawl_authorized_site(
            root_url=root_url,
            allowed_prefix=allowed_prefix,
            max_pages=max_pages,
            max_depth=max_depth,
        )
        selected_set = {u.strip() for u in (selected_urls or []) if u.strip()}
        target_pages: list[CrawledPage] = (
            [p for p in pages if p.url in selected_set] if selected_set else pages
        )

        imported = 0
        updated = 0
        skipped = 0
        failed = 0
        items: list[dict[str, Any]] = []
        merged_tags = [*(tags or []), "web_import"]

        for p in target_pages:
            code = url_policy_code(p.url)
            fname = _safe_html_filename(p.title, code)
            source_meta = {
                "source_url": p.url,
                "root_url": root_url.strip(),
                "allowed_prefix": allowed_prefix.strip(),
                "content_sha256": p.content_sha256,
            }
            existing = self._find_existing_web_doc(kb_id, code)
            try:
                if existing and existing.get("content_sha256") == p.content_sha256:
                    skipped += 1
                    items.append(
                        {
                            "url": p.url,
                            "title": p.title,
                            "status": "skipped",
                            "doc_id": existing["doc_id"],
                            "version_id": existing["version_id"],
                            "version_label": existing["version_label"],
                            "content_sha256": p.content_sha256[:16],
                            "error": None,
                        }
                    )
                    continue

                if existing:
                    ver = self.container.document_service.update_document(
                        actor=user,
                        doc_id=existing["doc_id"],
                        filename=fname,
                        raw_bytes=p.raw_html,
                        title=p.title,
                        tags=merged_tags,
                        source_origin="web_import",
                        source_meta=source_meta,
                    )
                    if ver["index_status"] == "ready":
                        updated += 1
                        st = "updated"
                    else:
                        failed += 1
                        st = "failed"
                    items.append(
                        {
                            "url": p.url,
                            "title": p.title,
                            "status": st,
                            "doc_id": ver["doc_id"],
                            "version_id": ver["version_id"],
                            "version_label": ver["version_label"],
                            "content_sha256": p.content_sha256[:16],
                            "error": ver.get("error_message"),
                        }
                    )
                else:
                    ver = self.container.document_service.upload_document(
                        actor=user,
                        kb_id=kb_id,
                        filename=fname,
                        raw_bytes=p.raw_html,
                        overrides={"policy_code": code, "title": p.title, "category": "授权网页"},
                        tags=merged_tags,
                        source_origin="web_import",
                        source_meta=source_meta,
                    )
                    if ver["index_status"] == "ready":
                        imported += 1
                        st = "imported"
                    else:
                        failed += 1
                        st = "failed"
                    items.append(
                        {
                            "url": p.url,
                            "title": p.title,
                            "status": st,
                            "doc_id": ver["doc_id"],
                            "version_id": ver["version_id"],
                            "version_label": ver["version_label"],
                            "content_sha256": p.content_sha256[:16],
                            "error": ver.get("error_message"),
                        }
                    )
            except ConflictError:
                skipped += 1
                items.append(
                    {
                        "url": p.url,
                        "title": p.title,
                        "status": "skipped",
                        "doc_id": existing["doc_id"] if existing else None,
                        "version_id": existing["version_id"] if existing else None,
                        "version_label": existing["version_label"] if existing else None,
                        "content_sha256": p.content_sha256[:16],
                        "error": None,
                    }
                )
            except Exception as exc:
                failed += 1
                items.append(
                    {
                        "url": p.url,
                        "title": p.title,
                        "status": "failed",
                        "doc_id": existing["doc_id"] if existing else None,
                        "version_id": None,
                        "version_label": None,
                        "content_sha256": p.content_sha256[:16],
                        "error": str(exc)[:240],
                    }
                )

        # 仅提示未在本次抓取出现的历史页面，绝不静默删除任何已有用户资料
        seen_urls = {p.url for p in pages}
        prev_urls = self._find_existing_urls_for_root(kb_id, root_url.strip())
        missing_urls = [
            entry for entry in prev_urls if entry["url"] not in seen_urls
        ]

        append_audit_chain(
            self.container.db,
            actor_user_id=user.user_id,
            action="web_import.sync",
            resource_type="knowledge_base",
            resource_id=kb_id,
            kb_id=kb_id,
            detail={
                "imported": imported,
                "updated": updated,
                "skipped": skipped,
                "failed": failed,
                "crawl_errors": len(crawl_errors),
                "missing_retained": len(missing_urls),
            },
        )
        return {
            "imported": imported,
            "updated": updated,
            "skipped": skipped,
            "failed": failed,
            "items": items,
            "errors": crawl_errors,
            "missing_urls": missing_urls,
        }
