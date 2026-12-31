"""v0.6 数据源中心与增量同步策略引擎（N61 & N63）。

复用 `backend/ingestion/connectors.py` 既有的 4 个连接器：
- feishu-wiki、feishu-drive、confluence、gitlab

核心策略与安全不变量：
1. 凭据仅按环境变量别名解析（`WIKIVELA_SRC_<ALIAS>_TOKEN` 或默认 `WIKIVELA_<SERVICE>_TOKEN`），永不落库或回显。
2. 预读（preview）只读取清单与大小统计，绝不写入知识库。
3. 增量同步按 SHA-256 摘要追踪 created/updated/unchanged/skipped_local_edit/quarantined/failed。
4. 源端不可达（网络/鉴权/分页失败）时立即中止且绝不把全库判为已删除。
5. 本地人工编辑（`source_origin == 'upload'`）受保护不被自动覆盖；源端删除默认保留副本并标记差异，选用 `quarantine` 时隔离待管理员确认后才删除。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import uuid
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.core.deps import AppContainer
from backend.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from backend.ingestion.connectors import SourceFile, confluence, feishu, gitlab
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso

_SECRET_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._\-]+|Basic\s+[A-Za-z0-9+/=]+|sk-[A-Za-z0-9_\-]{6,}|wv_[A-Za-z0-9_\-]{6,}|PRIVATE-TOKEN:\s*\S+)",
    re.IGNORECASE,
)
_ALIAS_RE = re.compile(r"^[A-Za-z0-9_]{1,40}$")
_VALID_KINDS = {"feishu-wiki", "feishu-drive", "confluence", "gitlab"}


def redact_error(message: str) -> str:
    return _SECRET_RE.sub("[REDACTED]", str(message or ""))[:400]


def validate_source_host(connector_kind: str, raw_host: str) -> str:
    host = raw_host.strip().rstrip("/")
    if not host:
        if connector_kind.startswith("feishu"):
            return "https://open.feishu.cn"
        if connector_kind == "gitlab":
            return "https://gitlab.com"
        raise ValidationError("Confluence Cloud 必须填写 HTTPS 站点根地址")

    parsed = urlsplit(host)
    is_loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise ValidationError("来源站点地址必须为合法 URL")
    if parsed.scheme == "http" and not is_loopback:
        raise ValidationError("非本机回环的外部数据源必须使用 HTTPS 根地址")
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValidationError("来源地址仅填写站点根地址（不含账号、路径或查询参数）")
    return host


def resolve_connector_headers(
    connector_kind: str, credential_alias: str
) -> tuple[dict[str, str], bool]:
    alias = (credential_alias or "DEFAULT").strip().upper()
    service = "FEISHU" if connector_kind.startswith("feishu") else connector_kind.upper()
    token = os.environ.get(f"WIKIVELA_SRC_{alias}_TOKEN", "").strip()
    if not token and alias == "DEFAULT":
        token = os.environ.get(f"WIKIVELA_{service}_TOKEN", "").strip()
    if not token:
        return {}, False

    if connector_kind.startswith("feishu"):
        return {"Authorization": f"Bearer {token}"}, True
    if connector_kind == "gitlab":
        return {"PRIVATE-TOKEN": token}, True

    # Confluence Basic Auth
    email = os.environ.get(f"WIKIVELA_SRC_{alias}_EMAIL", "").strip()
    if not email and alias == "DEFAULT":
        email = os.environ.get("WIKIVELA_CONFLUENCE_EMAIL", "").strip()
    if not email:
        return {}, False
    encoded = base64.b64encode(f"{email}:{token}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {encoded}"}, True


def _fetch_connector_files(source: dict[str, Any], timeout: float = 30.0) -> list[SourceFile]:
    headers, has_cred = resolve_connector_headers(
        source["connector_kind"], source["credential_alias"]
    )
    if not has_cred:
        raise ValidationError(
            f"服务端未检测到凭据别名 `{source['credential_alias']}` 对应的密钥（请在环境变量配置 WIKIVELA_SRC_{source['credential_alias']}_TOKEN）"
        )
    host = validate_source_host(source["connector_kind"], source["host"])
    with httpx.Client(base_url=host, headers=headers, timeout=timeout) as client:
        kind = source["connector_kind"]
        if kind == "gitlab":
            return list(
                gitlab(
                    client,
                    source["root_id"],
                    source["branch_ref"] or "main",
                    source["folder_path"] or "",
                )
            )
        if kind == "confluence":
            return list(confluence(client, source["root_id"]))
        return list(feishu(client, source["root_id"], kind == "feishu-wiki"))


class SyncSourceService:
    def __init__(self, container: AppContainer):
        self.container = container

    def _serialize(self, row: Any) -> dict[str, Any]:
        _, has_cred = resolve_connector_headers(
            row["connector_kind"], row["credential_alias"]
        )
        return {
            "source_id": row["source_id"],
            "kb_id": row["kb_id"],
            "name": row["name"],
            "connector_kind": row["connector_kind"],
            "host": row["host"],
            "root_id": row["root_id"],
            "branch_ref": row["branch_ref"],
            "folder_path": row["folder_path"],
            "credential_alias": row["credential_alias"],
            "has_credential": has_cred,
            "delete_policy": row["delete_policy"],
            "schedule_interval_sec": row["schedule_interval_sec"],
            "enabled": bool(row["enabled"]),
            "sync_generation": row["sync_generation"],
            "owner_user_id": row["owner_user_id"],
            "last_sync_at": row["last_sync_at"],
            "last_success_at": row["last_success_at"],
            "last_status": row["last_status"],
            "last_summary": json.loads(row["last_summary_json"] or "{}"),
            "last_error": row["last_error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_sources(
        self, user: UserRecord, kb_id: str | None = None
    ) -> list[dict[str, Any]]:
        """仅返回调用者具备管理权限的知识库对应数据源；无权限用户看不到任何源端标题和配置。"""

        manageable = {
            s["kb_id"]
            for s in self.container.space_service.list_spaces(user)
            if user.system_role == "admin" or s["user_role"] == "manager"
        }
        if kb_id:
            if kb_id not in manageable:
                raise ForbiddenError("无权查看该知识库的数据源配置")
            target_kbs = {kb_id}
        else:
            target_kbs = manageable

        if not target_kbs:
            return []

        with self.container.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sync_sources ORDER BY updated_at DESC"
            ).fetchall()
        return [self._serialize(r) for r in rows if r["kb_id"] in target_kbs]

    def get_source(self, user: UserRecord, source_id: str) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM sync_sources WHERE source_id=?", (source_id,)
            ).fetchone()
        if not row:
            raise NotFoundError("数据源配置不存在")
        self.container.space_service.require_kb_access(
            user=user, kb_id=row["kb_id"], require_manager=True
        )
        return self._serialize(row)

    def create_source(
        self,
        *,
        user: UserRecord,
        kb_id: str,
        name: str,
        connector_kind: str,
        root_id: str,
        host: str = "",
        branch_ref: str = "main",
        folder_path: str = "",
        credential_alias: str = "DEFAULT",
        delete_policy: str = "retain",
        schedule_interval_sec: int = 0,
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=user, kb_id=kb_id, require_manager=True
        )
        if connector_kind not in _VALID_KINDS:
            raise ValidationError("不支持的连接器类型")
        if delete_policy not in {"retain", "quarantine"}:
            raise ValidationError("删除策略仅支持 retain 或 quarantine")
        alias = (credential_alias or "DEFAULT").strip().upper()
        if not _ALIAS_RE.match(alias):
            raise ValidationError("凭据别名仅支持字母、数字与下划线")
        clean_host = validate_source_host(connector_kind, host)
        clean_name = name.strip()[:80]
        clean_root = root_id.strip()[:200]
        if not clean_name or not clean_root:
            raise ValidationError("请填写数据源名称与读取范围标识")

        source_id = f"src_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_sources (
                    source_id, kb_id, name, connector_kind, host, root_id,
                    branch_ref, folder_path, credential_alias, delete_policy,
                    schedule_interval_sec, enabled, sync_generation, owner_user_id,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?)
                """,
                (
                    source_id,
                    kb_id,
                    clean_name,
                    connector_kind,
                    clean_host,
                    clean_root,
                    branch_ref.strip() or "main",
                    folder_path.strip(),
                    alias,
                    delete_policy,
                    max(0, int(schedule_interval_sec)),
                    user.user_id,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM sync_sources WHERE source_id=?", (source_id,)
            ).fetchone()
        self.container.audit_repo.record(
            actor_user_id=user.user_id,
            action="source.create",
            resource_type="sync_source",
            resource_id=source_id,
            kb_id=kb_id,
            outcome="success",
            detail={"connector_kind": connector_kind, "root_id": clean_root},
        )
        return self._serialize(row)

    def update_source(
        self, user: UserRecord, source_id: str, patch: dict[str, Any]
    ) -> dict[str, Any]:
        current = self.get_source(user, source_id)
        name = str(patch.get("name", current["name"])).strip()[:80]
        host = validate_source_host(
            current["connector_kind"],
            str(patch.get("host", current["host"])),
        )
        root_id = str(patch.get("root_id", current["root_id"])).strip()[:200]
        branch_ref = str(patch.get("branch_ref", current["branch_ref"])).strip() or "main"
        folder_path = str(patch.get("folder_path", current["folder_path"])).strip()
        alias = str(patch.get("credential_alias", current["credential_alias"])).strip().upper()
        if not _ALIAS_RE.match(alias):
            raise ValidationError("凭据别名格式无效")
        delete_policy = str(patch.get("delete_policy", current["delete_policy"]))
        if delete_policy not in {"retain", "quarantine"}:
            raise ValidationError("删除策略仅支持 retain 或 quarantine")
        schedule_interval = max(0, int(patch.get("schedule_interval_sec", current["schedule_interval_sec"])))
        enabled = bool(patch.get("enabled", current["enabled"]))
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                UPDATE sync_sources SET
                    name=?, host=?, root_id=?, branch_ref=?, folder_path=?,
                    credential_alias=?, delete_policy=?, schedule_interval_sec=?,
                    enabled=?, updated_at=?
                WHERE source_id=?
                """,
                (
                    name,
                    host,
                    root_id,
                    branch_ref,
                    folder_path,
                    alias,
                    delete_policy,
                    schedule_interval,
                    1 if enabled else 0,
                    now,
                    source_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM sync_sources WHERE source_id=?", (source_id,)
            ).fetchone()
        return self._serialize(row)

    def delete_source(self, user: UserRecord, source_id: str) -> dict[str, Any]:
        self.get_source(user, source_id)
        with self.container.db.connect() as conn:
            conn.execute("DELETE FROM sync_sources WHERE source_id=?", (source_id,))
        return {"ok": True}

    def list_items(self, user: UserRecord, source_id: str) -> list[dict[str, Any]]:
        self.get_source(user, source_id)
        with self.container.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sync_items WHERE source_id=? ORDER BY updated_at DESC",
                (source_id,),
            ).fetchall()
        return [
            {
                "item_id": r["item_id"],
                "source_id": r["source_id"],
                "kb_id": r["kb_id"],
                "resource_ref": r["resource_ref"],
                "doc_id": r["doc_id"],
                "title": r["title"],
                "state": r["state"],
                "last_error": r["last_error"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def test_connection(self, user: UserRecord, source_id: str) -> dict[str, Any]:
        src = self.get_source(user, source_id)
        try:
            files = _fetch_connector_files(src, timeout=15.0)
            return {
                "ok": True,
                "message": f"连接成功，读取范围内发现 {len(files)} 个支持的文件。",
                "found": len(files),
            }
        except Exception as exc:
            return {
                "ok": False,
                "message": redact_error(f"连接校验失败：{exc}"),
                "found": 0,
            }

    def preview_source(self, user: UserRecord, source_id: str) -> dict[str, Any]:
        """预读：只统计可导入清单，绝不写入知识库。"""
        src = self.get_source(user, source_id)
        files = _fetch_connector_files(src, timeout=25.0)
        return {
            "source_id": source_id,
            "kb_id": src["kb_id"],
            "found": len(files),
            "items": [
                {
                    "key": f.key,
                    "title": f.title,
                    "filename": f.filename,
                    "size_bytes": len(f.content),
                    "sha256": hashlib.sha256(f.content).hexdigest()[:12],
                }
                for f in files[:100]
            ],
        }

    def confirm_quarantined_delete(
        self, user: UserRecord, source_id: str, item_id: str
    ) -> dict[str, Any]:
        """管理员显式确认后，才删除被隔离的源端已删文档。"""
        self.get_source(user, source_id)
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM sync_items WHERE item_id=? AND source_id=?",
                (item_id, source_id),
            ).fetchone()
        if not row:
            raise NotFoundError("同步条目不存在")
        if row["state"] != "quarantined":
            raise ConflictError("仅处于隔离待确认状态的条目可执行删除确认")
        if row["doc_id"]:
            try:
                self.container.document_service.delete_document(
                    actor=user, doc_id=row["doc_id"]
                )
            except NotFoundError:
                pass
        with self.container.db.connect() as conn:
            conn.execute("DELETE FROM sync_items WHERE item_id=?", (item_id,))
        return {"ok": True, "deleted_doc_id": row["doc_id"]}

    def execute_sync(
        self,
        *,
        user: UserRecord,
        source_id: str,
        on_event: Any = None,
    ) -> dict[str, Any]:
        """执行增量同步并应用全部 N63 策略（保护本地人工编辑、源不可达不误删、旧任务不覆写）。"""

        src = self.get_source(user, source_id)
        if not src["enabled"]:
            raise ConflictError("该数据源已暂停，无法执行同步")
        kb_id = src["kb_id"]

        def emit(stage: str, level: str, msg: str, detail: dict | None = None) -> None:
            if on_event:
                on_event(stage, level, redact_error(msg), detail or {})

        # 申请单调递增 sync_generation，防止旧延迟任务覆盖更新结果
        with self.container.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT sync_generation FROM sync_sources WHERE source_id=?",
                (source_id,),
            ).fetchone()
            gen = int(row["sync_generation"]) + 1
            conn.execute(
                "UPDATE sync_sources SET sync_generation=?, last_sync_at=?, last_status='running', updated_at=? WHERE source_id=?",
                (gen, utc_now_iso(), utc_now_iso(), source_id),
            )

        emit("fetch", "info", f"开始连接 {src['connector_kind']} 拉取变更清单")
        try:
            files = _fetch_connector_files(src, timeout=30.0)
        except Exception as exc:
            # 来源不可达：立即记录错误，绝不把现有文档判为已删除！
            err = redact_error(f"来源不可达或鉴权失败：{exc}")
            emit("fetch", "error", err)
            now = utc_now_iso()
            with self.container.db.connect() as conn:
                conn.execute(
                    "UPDATE sync_sources SET last_status='failed', last_error=?, updated_at=? WHERE source_id=? AND sync_generation=?",
                    (err, now, source_id, gen),
                )
            raise AppError(err, code="SOURCE_UNREACHABLE", status_code=502) from exc

        emit("diff", "info", f"拉取完成，共发现 {len(files)} 份支持格式文件")

        # 收集本地人工修改过的文档（活跃就绪版本 source_origin == 'upload'）
        local_edited_docs: set[str] = set()
        for v in self.container.doc_repo.list_versions_for_kb(kb_id, include_superseded=False):
            if v["is_active"] and v["index_status"] == "ready" and v.get("source_origin") == "upload":
                local_edited_docs.add(v["doc_id"])

        with self.container.db.connect() as conn:
            prev_rows = conn.execute(
                "SELECT * FROM sync_items WHERE source_id=?", (source_id,)
            ).fetchall()
        prev_by_key = {r["external_key"]: dict(r) for r in prev_rows}

        counts = {
            "found": len(files),
            "created": 0,
            "updated": 0,
            "unchanged": 0,
            "skipped_local_edit": 0,
            "source_deleted": 0,
            "quarantined": 0,
            "failed": 0,
        }
        seen_keys: set[str] = set()
        source_identity = {
            "kind": src["connector_kind"],
            "host": src["host"],
            "root": src["root_id"],
            "ref": src["branch_ref"] if src["connector_kind"] == "gitlab" else "",
        }

        for item in files:
            ext_key = hashlib.sha256(
                json.dumps([source_identity, item.key], sort_keys=True).encode("utf-8")
            ).hexdigest()
            seen_keys.add(ext_key)
            content_sha = hashlib.sha256(item.content).hexdigest()
            prev = prev_by_key.get(ext_key)

            # 1) 本地人工编辑保护：跳过覆盖并标记 local_modified
            if prev and prev.get("doc_id") in local_edited_docs:
                counts["skipped_local_edit"] += 1
                self._upsert_sync_item(
                    source_id=source_id,
                    kb_id=kb_id,
                    external_key=ext_key,
                    resource_ref=item.key,
                    doc_id=prev["doc_id"],
                    title=item.title,
                    content_sha256=prev["content_sha256"],
                    state="local_modified",
                    gen=gen,
                    last_error="检测到本地人工编辑版本，已跳过覆盖以保护人工修改",
                )
                continue

            # 2) 内容摘要一致且上次已同步 -> 未变（跳过重入库）
            if prev and prev["content_sha256"] == content_sha and prev["state"] == "synced" and prev.get("doc_id"):
                counts["unchanged"] += 1
                self._upsert_sync_item(
                    source_id=source_id,
                    kb_id=kb_id,
                    external_key=ext_key,
                    resource_ref=item.key,
                    doc_id=prev["doc_id"],
                    title=item.title,
                    content_sha256=content_sha,
                    state="synced",
                    gen=gen,
                    last_error=None,
                )
                continue

            # 防外部 Markdown frontmatter 操控文号
            filename = (
                item.filename + ".txt"
                if item.filename.lower().endswith(".md")
                and item.content.decode("utf-8-sig", "replace").lstrip().startswith("---")
                else item.filename
            )
            meta = {
                "external_id": ext_key,
                "source_id": source_id,
                "connector": src["connector_kind"],
                "resource": item.key,
            }
            try:
                if prev and prev.get("doc_id"):
                    res = self.container.document_service.update_document(
                        actor=user,
                        doc_id=prev["doc_id"],
                        filename=filename,
                        raw_bytes=item.content,
                        title=item.title,
                        source_origin=src["connector_kind"],
                        source_meta=meta,
                    )
                    action = "updated"
                else:
                    res = self.container.document_service.upload_document(
                        actor=user,
                        kb_id=kb_id,
                        filename=filename,
                        raw_bytes=item.content,
                        overrides={"title": item.title},
                        source_origin=src["connector_kind"],
                        source_meta=meta,
                    )
                    action = "created"

                if res["index_status"] == "ready":
                    counts[action] += 1
                    state = "synced"
                    item_err = None
                else:
                    counts["failed"] += 1
                    state = "failed"
                    item_err = res.get("error_message") or "解析失败"
                self._upsert_sync_item(
                    source_id=source_id,
                    kb_id=kb_id,
                    external_key=ext_key,
                    resource_ref=item.key,
                    doc_id=res["doc_id"],
                    title=item.title,
                    content_sha256=content_sha,
                    state=state,
                    gen=gen,
                    last_error=item_err,
                )
            except ConflictError as exc:
                if exc.code == "NO_CONTENT_CHANGE":
                    counts["unchanged"] += 1
                    self._upsert_sync_item(
                        source_id=source_id,
                        kb_id=kb_id,
                        external_key=ext_key,
                        resource_ref=item.key,
                        doc_id=prev["doc_id"] if prev else None,
                        title=item.title,
                        content_sha256=content_sha,
                        state="synced",
                        gen=gen,
                        last_error=None,
                    )
                else:
                    counts["failed"] += 1
                    self._upsert_sync_item(
                        source_id=source_id,
                        kb_id=kb_id,
                        external_key=ext_key,
                        resource_ref=item.key,
                        doc_id=prev["doc_id"] if prev else None,
                        title=item.title,
                        content_sha256=content_sha,
                        state="failed",
                        gen=gen,
                        last_error=redact_error(exc.message),
                    )
            except Exception as exc:
                counts["failed"] += 1
                self._upsert_sync_item(
                    source_id=source_id,
                    kb_id=kb_id,
                    external_key=ext_key,
                    resource_ref=item.key,
                    doc_id=prev["doc_id"] if prev else None,
                    title=item.title,
                    content_sha256=content_sha,
                    state="failed",
                    gen=gen,
                    last_error=redact_error(str(exc)),
                )

        # 3) 处理源端消失条目：默认 retain（保留副本并提示差异），quarantine 则隔离待确认
        for ext_key, prev in prev_by_key.items():
            if ext_key in seen_keys:
                continue
            if prev["state"] in {"quarantined", "source_deleted"}:
                continue
            target_state = (
                "quarantined" if src["delete_policy"] == "quarantine" else "source_deleted"
            )
            if target_state == "quarantined":
                counts["quarantined"] += 1
            else:
                counts["source_deleted"] += 1
            self._upsert_sync_item(
                source_id=source_id,
                kb_id=kb_id,
                external_key=ext_key,
                resource_ref=prev["resource_ref"],
                doc_id=prev["doc_id"],
                title=prev["title"],
                content_sha256=prev["content_sha256"],
                state=target_state,
                gen=gen,
                last_error=(
                    "源端已移除或失去访问权限：已隔离，待管理员确认后删除"
                    if target_state == "quarantined"
                    else "源端已移除或失去访问权限：默认保留本地副本并提示差异"
                ),
            )

        now = utc_now_iso()
        final_status = "succeeded" if counts["failed"] == 0 else "partial_failed"
        with self.container.db.connect() as conn:
            # 仅当仍为最新 sync_generation 时回写摘要，防旧任务覆写新结果
            conn.execute(
                """
                UPDATE sync_sources SET
                    last_status=?, last_success_at=?, last_summary_json=?,
                    last_error=?, updated_at=?
                WHERE source_id=? AND sync_generation=?
                """,
                (
                    final_status,
                    now if counts["failed"] == 0 else src["last_success_at"],
                    json.dumps(counts, ensure_ascii=False),
                    None if counts["failed"] == 0 else f"有 {counts['failed']} 份文档同步失败",
                    now,
                    source_id,
                    gen,
                ),
            )

        emit("complete", "info", f"同步结束：{json.dumps(counts, ensure_ascii=False)}", counts)
        self.container.audit_repo.record(
            actor_user_id=user.user_id,
            action="source.sync",
            resource_type="sync_source",
            resource_id=source_id,
            kb_id=kb_id,
            outcome=final_status,
            detail=counts,
        )
        return {"source_id": source_id, "generation": gen, "status": final_status, "counts": counts}

    def _upsert_sync_item(
        self,
        *,
        source_id: str,
        kb_id: str,
        external_key: str,
        resource_ref: str,
        doc_id: str | None,
        title: str,
        content_sha256: str,
        state: str,
        gen: int,
        last_error: str | None,
    ) -> None:
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_items (
                    item_id, source_id, kb_id, external_key, resource_ref,
                    doc_id, title, content_sha256, state, last_seen_gen,
                    last_error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id, external_key) DO UPDATE SET
                    doc_id=excluded.doc_id,
                    title=excluded.title,
                    content_sha256=excluded.content_sha256,
                    state=excluded.state,
                    last_seen_gen=excluded.last_seen_gen,
                    last_error=excluded.last_error,
                    updated_at=excluded.updated_at
                """,
                (
                    f"sit_{uuid.uuid4().hex[:10]}",
                    source_id,
                    kb_id,
                    external_key,
                    resource_ref,
                    doc_id,
                    title,
                    content_sha256,
                    state,
                    gen,
                    last_error,
                    now,
                ),
            )
