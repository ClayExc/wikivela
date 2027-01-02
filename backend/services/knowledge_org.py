"""v0.9 B1 知识组织服务：知识库内文件夹树、文档归类/移动、分块在线编辑/比对/回滚与局部增量重索引。

核心不变量：
1. 删除文件夹绝不删除用户文档（仅将文档解除目录归属回到根目录）；
2. 分块编辑采用乐观锁（expected_revision -> 409），保留初始原文 `original_content` 与完整修订链；
3. 局部重索引仅重新向量化被修改的单条分块并更新 `chunks` 表，由 SQLite epoch 触发器自动失效单版本缓存，
   立即可查且重启后持久生效。
"""

from __future__ import annotations

import difflib
import uuid
from typing import Any

import numpy as np

from backend.core.deps import AppContainer
from backend.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from backend.enterprise.security import append_audit_chain
from backend.ingestion.embeddings import encoder_id
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso


class KnowledgeOrgService:
    def __init__(self, container: AppContainer):
        self.container = container

    # ------------------------------------------------------------------
    # 文件夹树 CRUD 与文档移动
    # ------------------------------------------------------------------

    def list_folders(self, user: UserRecord, kb_id: str) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=user, kb_id=kb_id, require_manager=False
        )
        with self.container.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT f.*,
                       (SELECT COUNT(*) FROM document_folder_links l
                        JOIN documents d ON d.doc_id = l.doc_id
                        WHERE l.folder_id = f.folder_id AND d.kb_id = f.kb_id) AS doc_count
                FROM kb_folders f
                WHERE f.kb_id = ?
                ORDER BY f.name ASC
                """,
                (kb_id,),
            ).fetchall()
            links = conn.execute(
                "SELECT doc_id, folder_id FROM document_folder_links WHERE kb_id = ?",
                (kb_id,),
            ).fetchall()
        return {
            "kb_id": kb_id,
            "folders": [
                {
                    "folder_id": r["folder_id"],
                    "kb_id": r["kb_id"],
                    "parent_id": r["parent_id"],
                    "name": r["name"],
                    "doc_count": int(r["doc_count"]),
                    "created_by": r["created_by"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ],
            "doc_folder_map": {l["doc_id"]: l["folder_id"] for l in links},
        }

    def create_folder(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        name: str,
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 80:
            raise ValidationError("文件夹名称须为 1–80 个字符")
        clean_parent = parent_id.strip() if parent_id else None
        with self.container.db.connect() as conn:
            if clean_parent:
                p_row = conn.execute(
                    "SELECT kb_id FROM kb_folders WHERE folder_id = ?", (clean_parent,)
                ).fetchone()
                if not p_row or p_row["kb_id"] != kb_id:
                    raise ValidationError("父文件夹不存在或不属于当前知识库")
            dup = conn.execute(
                "SELECT 1 FROM kb_folders WHERE kb_id = ? AND COALESCE(parent_id, '') = COALESCE(?, '') AND lower(name) = lower(?)",
                (kb_id, clean_parent, clean_name),
            ).fetchone()
            if dup:
                raise ConflictError(f"同级目录下已存在名为「{clean_name}」的文件夹")
            folder_id = f"fld_{uuid.uuid4().hex[:10]}"
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO kb_folders (folder_id, kb_id, parent_id, name, created_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (folder_id, kb_id, clean_parent, clean_name, actor.user_id, now, now),
            )
        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="folder.create",
            resource_type="kb_folder",
            resource_id=folder_id,
            kb_id=kb_id,
            detail={"name": clean_name, "parent_id": clean_parent},
        )
        return {
            "folder_id": folder_id,
            "kb_id": kb_id,
            "parent_id": clean_parent,
            "name": clean_name,
            "doc_count": 0,
            "created_by": actor.user_id,
            "created_at": now,
            "updated_at": now,
        }

    def rename_folder(
        self, *, actor: UserRecord, folder_id: str, name: str
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 80:
            raise ValidationError("文件夹名称须为 1–80 个字符")
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM kb_folders WHERE folder_id = ?", (folder_id,)
            ).fetchone()
            if not row:
                raise NotFoundError("文件夹不存在")
            self.container.space_service.require_kb_access(
                user=actor, kb_id=row["kb_id"], require_manager=True
            )
            dup = conn.execute(
                "SELECT 1 FROM kb_folders WHERE kb_id = ? AND COALESCE(parent_id, '') = COALESCE(?, '') AND lower(name) = lower(?) AND folder_id != ?",
                (row["kb_id"], row["parent_id"], clean_name, folder_id),
            ).fetchone()
            if dup:
                raise ConflictError(f"同级目录下已存在名为「{clean_name}」的文件夹")
            now = utc_now_iso()
            conn.execute(
                "UPDATE kb_folders SET name = ?, updated_at = ? WHERE folder_id = ?",
                (clean_name, now, folder_id),
            )
            updated = conn.execute(
                "SELECT * FROM kb_folders WHERE folder_id = ?", (folder_id,)
            ).fetchone()
        return dict(updated)

    def delete_folder(self, *, actor: UserRecord, folder_id: str) -> dict[str, Any]:
        """删除文件夹及其空子目录记录，文档安全保留并退回知识库根目录。"""
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM kb_folders WHERE folder_id = ?", (folder_id,)
            ).fetchone()
            if not row:
                raise NotFoundError("文件夹不存在")
            self.container.space_service.require_kb_access(
                user=actor, kb_id=row["kb_id"], require_manager=True
            )
            # ON DELETE CASCADE 仅清理 document_folder_links 映射，不删 documents 表
            conn.execute("DELETE FROM kb_folders WHERE folder_id = ?", (folder_id,))
        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="folder.delete",
            resource_type="kb_folder",
            resource_id=folder_id,
            kb_id=row["kb_id"],
            detail={"name": row["name"]},
        )
        return {"ok": True, "folder_id": folder_id}

    def move_document(
        self, *, actor: UserRecord, doc_id: str, folder_id: str | None
    ) -> dict[str, Any]:
        doc = self.container.doc_repo.get_document(doc_id)
        if not doc:
            raise NotFoundError("资料不存在")
        kb_id = doc["kb_id"]
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        clean_fid = folder_id.strip() if folder_id else None
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            if clean_fid is None:
                conn.execute("DELETE FROM document_folder_links WHERE doc_id = ?", (doc_id,))
            else:
                f_row = conn.execute(
                    "SELECT kb_id FROM kb_folders WHERE folder_id = ?", (clean_fid,)
                ).fetchone()
                if not f_row or f_row["kb_id"] != kb_id:
                    raise ValidationError("目标文件夹不存在或不属于当前知识库")
                conn.execute(
                    """
                    INSERT INTO document_folder_links (doc_id, kb_id, folder_id, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(doc_id) DO UPDATE SET folder_id = excluded.folder_id, updated_at = excluded.updated_at
                    """,
                    (doc_id, kb_id, clean_fid, now),
                )
        return {"doc_id": doc_id, "kb_id": kb_id, "folder_id": clean_fid}

    def get_doc_ids_in_folder(
        self, kb_id: str, folder_id: str, *, include_subfolders: bool = True
    ) -> list[str]:
        """返回指定文件夹（及可选子目录）内的 doc_id 列表，用于文档列表筛选与检索范围收窄。"""
        with self.container.db.connect() as conn:
            all_folders = conn.execute(
                "SELECT folder_id, parent_id FROM kb_folders WHERE kb_id = ?", (kb_id,)
            ).fetchall()
            target_fids = {folder_id}
            if include_subfolders:
                changed = True
                while changed:
                    changed = False
                    for r in all_folders:
                        if r["parent_id"] in target_fids and r["folder_id"] not in target_fids:
                            target_fids.add(r["folder_id"])
                            changed = True
            ph = ",".join("?" for _ in target_fids)
            rows = conn.execute(
                f"SELECT doc_id FROM document_folder_links WHERE kb_id = ? AND folder_id IN ({ph})",
                [kb_id, *target_fids],
            ).fetchall()
        return [r["doc_id"] for r in rows]

    # ------------------------------------------------------------------
    # 分块在线查看、编辑、比对、回滚与局部增量重索引
    # ------------------------------------------------------------------

    def list_chunk_revisions(self, user: UserRecord, chunk_id: str) -> dict[str, Any]:
        chunk = self.container.doc_repo.get_chunk_with_meta(chunk_id)
        if not chunk:
            raise NotFoundError("分块不存在")
        self.container.space_service.require_kb_access(
            user=user, kb_id=chunk["kb_id"], require_manager=False
        )
        with self.container.db.connect() as conn:
            revs = conn.execute(
                "SELECT * FROM chunk_revisions WHERE chunk_id = ? ORDER BY revision DESC",
                (chunk_id,),
            ).fetchall()
        current_rev = int(revs[0]["revision"]) if revs else 0
        orig = revs[-1]["original_content"] if revs else chunk["content"]
        diff_lines = list(
            difflib.unified_diff(
                orig.splitlines(),
                chunk["content"].splitlines(),
                fromfile="原文",
                tofile=f"当前修订 v{current_rev}",
                lineterm="",
            )
        )
        return {
            "chunk_id": chunk_id,
            "version_id": chunk["version_id"],
            "doc_id": chunk["doc_id"],
            "kb_id": chunk["kb_id"],
            "current_revision": current_rev,
            "current_content": chunk["content"],
            "original_content": orig,
            "diff_vs_original": "\n".join(diff_lines),
            "revisions": [
                {
                    "rev_id": r["rev_id"],
                    "revision": int(r["revision"]),
                    "content": r["content"],
                    "editor_user_id": r["editor_user_id"],
                    "change_note": r["change_note"],
                    "created_at": r["created_at"],
                }
                for r in revs
            ],
        }

    def edit_chunk(
        self,
        *,
        actor: UserRecord,
        chunk_id: str,
        new_content: str,
        expected_revision: int | None = None,
        change_note: str = "人工微调分块",
    ) -> dict[str, Any]:
        chunk = self.container.doc_repo.get_chunk_with_meta(chunk_id)
        if not chunk:
            raise NotFoundError("分块不存在")
        self.container.space_service.require_kb_access(
            user=actor, kb_id=chunk["kb_id"], require_manager=True
        )
        if chunk["index_status"] != "ready":
            raise ValidationError("仅已就绪版本的分块支持在线编辑")

        cleaned = new_content.strip()
        if not cleaned or len(cleaned) > 12000:
            raise ValidationError("分块内容不能为空且不得超过 12000 字符")

        # 局部向量重建：仅重新编码这一条分块
        embed_text = (
            f"{chunk['policy_code']} {chunk['doc_title']} "
            f"{chunk['section_path']} {chunk['clause_code']}\n{cleaned}"
        )
        vec = np.asarray(
            self.container.embedder.embed_texts([embed_text])[0], dtype=np.float32
        )
        enc = encoder_id(self.container.embedder)
        now = utc_now_iso()

        with self.container.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            latest = conn.execute(
                "SELECT revision, original_content FROM chunk_revisions WHERE chunk_id = ? ORDER BY revision DESC LIMIT 1",
                (chunk_id,),
            ).fetchone()
            cur_rev = int(latest["revision"]) if latest else 0
            orig_content = latest["original_content"] if latest else chunk["content"]
            if expected_revision is not None and int(expected_revision) != cur_rev:
                raise ConflictError("该分块已被其他管理员修改，请刷新比对后再提交")
            next_rev = cur_rev + 1
            conn.execute(
                """
                UPDATE chunks
                SET content = ?, parent_content = ?, vector_blob = ?, embedding_backend = ?
                WHERE chunk_id = ?
                """,
                (cleaned, cleaned, vec.tobytes(), enc, chunk_id),
            )
            conn.execute(
                """
                INSERT INTO chunk_revisions (
                    rev_id, chunk_id, version_id, doc_id, kb_id,
                    revision, content, original_content, editor_user_id, change_note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"crev_{uuid.uuid4().hex[:10]}",
                    chunk_id,
                    chunk["version_id"],
                    chunk["doc_id"],
                    chunk["kb_id"],
                    next_rev,
                    cleaned,
                    orig_content,
                    actor.user_id,
                    change_note.strip()[:200],
                    now,
                ),
            )

        if self.container.doc_repo.has_fts5:
            try:
                self.container.doc_repo.sync_fts5_for_versions([chunk["version_id"]])
            except Exception:
                pass

        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="chunk.edit",
            resource_type="chunk",
            resource_id=chunk_id,
            kb_id=chunk["kb_id"],
            detail={"version_id": chunk["version_id"], "revision": next_rev},
        )
        return self.list_chunk_revisions(actor, chunk_id)

    def rollback_chunk(
        self,
        *,
        actor: UserRecord,
        chunk_id: str,
        target_revision: int = 0,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """回滚分块至原文（target_revision=0）或指定历史修订并局部重建索引。"""
        info = self.list_chunk_revisions(actor, chunk_id)
        self.container.space_service.require_kb_access(
            user=actor, kb_id=info["kb_id"], require_manager=True
        )
        if target_revision == 0:
            target_text = info["original_content"]
            note = "回滚至导入原文"
        else:
            match = next(
                (r for r in info["revisions"] if r["revision"] == target_revision), None
            )
            if not match:
                raise NotFoundError(f"分块修订 v{target_revision} 不存在")
            target_text = match["content"]
            note = f"回滚至修订 v{target_revision}"
        return self.edit_chunk(
            actor=actor,
            chunk_id=chunk_id,
            new_content=target_text,
            expected_revision=expected_revision,
            change_note=note,
        )
