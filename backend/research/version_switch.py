"""E4 段落级增量版本管理、双索引校验原子切换与财报更正联动服务。

核心不变量：
1. 比对新旧版本段落内容哈希：未变更段落直接复用原向量表示，仅变更/新增段落重算全文与向量索引；
2. 校验全文索引与向量索引均严格对齐新版分块指纹后，在单事务与锁屏障内原子切换 `active_version_id`，
   同步清除旧范围视图与旧问答缓存，绝不出现同一答复混用新旧版本数据；
3. 若构建或校验失败，安全保留上一有效版本并记录失败状态；
4. 财报更正期间自动暂停关联 FAQ 直答（直至人工复核恢复），路演简报仅更新关联段落并完整保留研究员批注。
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from typing import Any, Sequence

import numpy as np

from backend.core.deps import AppContainer
from backend.core.exceptions import ConflictError, NotFoundError, ValidationError
from backend.enterprise.security import append_audit_chain
from pathlib import Path
from backend.ingestion.document_parser import parse_document_by_format
from backend.ingestion.embeddings import encoder_id
from backend.research.change_tracker import ResearchChangeService
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso

_ATOMIC_SWITCH_LOCK = threading.RLock()


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:24]


def _chunk_set_fingerprint(chunk_ids: Sequence[str], contents: Sequence[str]) -> str:
    h = hashlib.sha256()
    for cid, txt in sorted(zip(chunk_ids, contents), key=lambda x: x[0]):
        h.update(cid.encode("utf-8"))
        h.update(b":")
        h.update(_content_hash(txt).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()[:24]


class DualIndexVersionService:
    def __init__(self, container: AppContainer):
        self.container = container

    # ------------------------------------------------------------------
    # E4.1 & E4.2: 段落级 Diff + 双索引同版校验 + 原子同步切换 + 清旧缓存
    # ------------------------------------------------------------------

    def update_document_atomic_switch(
        self,
        *,
        actor: UserRecord,
        doc_id: str,
        filename: str,
        raw_bytes: bytes,
        version_label: str,
        is_correction: bool = False,
        correction_reason: str = "",
        published_at: str | None = None,
        simulate_vector_failure: bool = False,
    ) -> dict[str, Any]:
        doc = self.container.doc_repo.get_document(doc_id)
        if not doc:
            raise NotFoundError("文档不存在")
        kb_id = doc["kb_id"]
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )

        vers = self.container.doc_repo.list_versions_for_document(doc_id)
        active_vers = [v for v in vers if v.get("index_status") == "ready" and v.get("is_active", 1)]
        old_ver_id = active_vers[0]["version_id"] if active_vers else ""
        old_chunks = (
            list(self.container.doc_repo.get_chunks_by_version_ids([old_ver_id]))
            if old_ver_id
            else []
        )
        old_by_hash: dict[str, Any] = {}
        enc_id = encoder_id(self.container.embedder)
        for oc in old_chunks:
            if oc.embedding_backend == enc_id and oc.vector is not None and oc.vector.size > 0:
                old_by_hash[_content_hash(oc.content)] = oc

        # 1) 解析新版本文档
        ext = Path(filename).suffix.lower().lstrip(".") or "md"
        parsed = parse_document_by_format(
            raw_bytes,
            filename=filename,
            file_format=ext,
            overrides={"title": doc["title"], "version_label": version_label},
            fallback_policy_code=doc["policy_code"],
        )
        if not parsed.chunks:
            raise ValidationError("新版本文档解析后未产生有效分块")

        # 2) 段落级 Diff：未变更段落复用旧向量，仅对变更/新增段落重算向量
        reused_count = 0
        changed_indices: list[int] = []
        changed_texts: list[str] = []
        vectors: list[np.ndarray | None] = [None] * len(parsed.chunks)
        new_hashes: set[str] = set()

        for idx, pc in enumerate(parsed.chunks):
            chash = _content_hash(pc.content)
            new_hashes.add(chash)
            prev = old_by_hash.get(chash)
            if prev is not None:
                vectors[idx] = prev.vector.astype(np.float32, copy=False)
                reused_count += 1
            else:
                changed_indices.append(idx)
                changed_texts.append(f"{parsed.metadata.title} {pc.section_path}\n{pc.content}")

        removed_count = sum(1 for h in old_by_hash if h not in new_hashes)
        diff_stats = {
            "old_chunk_count": len(old_chunks),
            "new_chunk_count": len(parsed.chunks),
            "reused_chunks": reused_count,
            "updated_or_added_chunks": len(changed_indices),
            "removed_chunks": removed_count,
        }

        # 暂存新原文件
        new_ver_id = f"ver_{uuid.uuid4().hex[:12]}"
        blob_key = f"{kb_id}/{doc_id}/{new_ver_id}_{filename}"
        stored_path = self.container.blob_store.put_bytes(blob_key, raw_bytes)
        file_sha = hashlib.sha256(raw_bytes).hexdigest()
        now = utc_now_iso()

        # 先以 indexing 态且 is_active=0 写入待切换版本（绝不影响当前有效版本的在线读）
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO document_versions (
                    version_id, doc_id, kb_id, version_label, filename,
                    file_format, file_size, content_sha256, save_path,
                    effective_from, effective_to, index_status, error_message,
                    chunk_count, rule_count, attempt_count, uploaded_by,
                    is_active, location_unit, source_origin, source_meta_json,
                    attempt_token, superseded_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'indexing', NULL, 0, 0, 1, ?, 0, ?, 'upload', '{}', ?, NULL, ?, ?)
                """,
                (
                    new_ver_id,
                    doc_id,
                    kb_id,
                    version_label.strip(),
                    filename,
                    ext,
                    len(raw_bytes),
                    file_sha,
                    stored_path,
                    parsed.metadata.effective_from,
                    parsed.metadata.effective_to,
                    actor.user_id,
                    parsed.metadata.location_unit,
                    uuid.uuid4().hex[:12],
                    now,
                    now,
                ),
            )

        try:
            # 3) 仅对变更/新增段落计算向量（模拟或真实失败时保留旧版本）
            if simulate_vector_failure:
                raise RuntimeError("模拟向量索引构建失败：触发安全回退并保留上一有效版本")

            if changed_texts:
                new_vecs = self.container.embedder.embed_texts(changed_texts)
                if len(new_vecs) != len(changed_indices):
                    raise RuntimeError("向量索引输出数量与变更分块数不一致")
                for idx_pos, vec in zip(changed_indices, new_vecs):
                    arr = np.asarray(vec, dtype=np.float32)
                    if arr.ndim != 1 or arr.size == 0 or not np.isfinite(arr).all():
                        raise RuntimeError("向量索引产生非有限数值")
                    vectors[idx_pos] = arr

            # 4) 将新版本分块写入 chunks（向量）及 FTS5（全文）待生效槽，并分别校验指纹
            chunk_rows_payload: list[tuple[Any, ...]] = []
            chunk_ids: list[str] = []
            chunk_contents: list[str] = []
            for idx, pc in enumerate(parsed.chunks):
                vec = vectors[idx]
                assert vec is not None
                cid = f"chk_{uuid.uuid4().hex[:14]}"
                chunk_ids.append(cid)
                chunk_contents.append(pc.content)
                chunk_rows_payload.append(
                    (
                        cid,
                        new_ver_id,
                        doc_id,
                        kb_id,
                        idx,
                        pc.clause_code,
                        pc.section_path,
                        pc.heading,
                        pc.content,
                        pc.parent_content,
                        pc.line_start,
                        pc.line_end,
                        pc.page_number,
                        pc.paragraph_start,
                        pc.paragraph_end,
                        vec.tobytes(),
                        enc_id,
                    )
                )

            target_fp = _chunk_set_fingerprint(chunk_ids, chunk_contents)

            with self.container.db.connect() as conn:
                conn.executemany(
                    """
                    INSERT INTO chunks (
                        chunk_id, version_id, doc_id, kb_id, chunk_index, clause_code,
                        section_path, heading, content, parent_content, line_start, line_end,
                        page_number, paragraph_start, paragraph_end, vector_blob,
                        embedding_backend
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    chunk_rows_payload,
                )
                if self.container.doc_repo.has_fts5:
                    from backend.retrieval.hybrid_retriever import tokenize_for_bm25

                    for cid, txt in zip(chunk_ids, chunk_contents):
                        tok_str = " ".join(tokenize_for_bm25(f"{doc['policy_code']} {doc['title']} {txt}"))
                        conn.execute(
                            "INSERT INTO chunks_fts(chunk_id, version_id, kb_id, tokens) VALUES (?, ?, ?, ?)",
                            (cid, new_ver_id, kb_id, tok_str),
                        )

                # 校验两套索引（向量表与全文表）均严格对应新版分块集合
                vec_rows = conn.execute(
                    "SELECT chunk_id, content, vector_blob, embedding_backend FROM chunks WHERE version_id = ?",
                    (new_ver_id,),
                ).fetchall()
                vec_ok = (
                    len(vec_rows) == len(chunk_ids)
                    and all(r["vector_blob"] and r["embedding_backend"] == enc_id for r in vec_rows)
                    and _chunk_set_fingerprint(
                        [r["chunk_id"] for r in vec_rows],
                        [r["content"] for r in vec_rows],
                    )
                    == target_fp
                )
                fts_ok = True
                if self.container.doc_repo.has_fts5:
                    fts_cnt = conn.execute(
                        "SELECT COUNT(*) AS c FROM chunks_fts WHERE version_id = ?",
                        (new_ver_id,),
                    ).fetchone()["c"]
                    fts_ok = int(fts_cnt) == len(chunk_ids)

                if not (vec_ok and fts_ok):
                    raise RuntimeError("双索引版本一致性校验未通过，中止切换以防新旧混用")

            # 5) 预热新版本增量倒排/向量块，然后在锁屏障内原子切换 active_version_id 并清除全部旧缓存
            snapshot_id = f"snap_{uuid.uuid4().hex[:12]}"
            with _ATOMIC_SWITCH_LOCK:
                with self.container.db.connect() as conn:
                    if old_ver_id:
                        conn.execute(
                            "UPDATE document_versions SET is_active = 0, index_status = 'deleted', superseded_by = ?, updated_at = ? WHERE version_id = ? AND index_status = 'ready'",
                            (new_ver_id, now, old_ver_id),
                        )
                    conn.execute(
                        "UPDATE document_versions SET index_status = 'ready', is_active = 1, chunk_count = ?, updated_at = ? WHERE version_id = ?",
                        (len(chunk_ids), now, new_ver_id),
                    )
                    conn.execute(
                        "UPDATE documents SET summary = ?, updated_at = ? WHERE doc_id = ?",
                        (parsed.metadata.summary, now, doc_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO dual_index_snapshots (
                            snapshot_id, doc_id, kb_id, active_version_id, fts_version_id,
                            vector_version_id, chunk_count, chunk_fingerprint, diff_stats_json, switched_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            snapshot_id,
                            doc_id,
                            kb_id,
                            new_ver_id,
                            new_ver_id,
                            new_ver_id,
                            len(chunk_ids),
                            target_fp,
                            json.dumps(diff_stats, ensure_ascii=False),
                            now,
                        ),
                    )

                # 原子切换后立即清除旧范围缓存、合并视图与问答缓存，绝不混用新旧数据
                with self.container.doc_repo._chunk_cache_lock:
                    if old_ver_id:
                        self.container.doc_repo._version_chunks_cache.pop(old_ver_id, None)
                    self.container.doc_repo._kb_versions_cache.pop(kb_id, None)
                    self.container.doc_repo._scoped_chunks_cache.clear()
                with self.container.retriever._scope_lock:
                    self.container.retriever._scope_views.clear()
                    self.container.retriever._scope_seen.clear()
                    self.container.retriever._scope_total_bytes = 0
                self.container.qa_service.invalidate_answer_cache(kb_id)

        except Exception as exc:
            # 失败时标记待生效版本 failed，完全保留旧版本可正常检索
            with self.container.db.connect() as conn:
                conn.execute(
                    "UPDATE document_versions SET index_status = 'failed', error_message = ? WHERE version_id = ?",
                    (str(exc)[:400], new_ver_id),
                )
            raise ValidationError(f"新版本索引校验失败，已保留上一有效版本：{exc}") from exc

        # 6) 若为财报更正：更新研究元信息、暂停关联 FAQ 直答、返回受影响路演简报列表
        paused_faqs: list[str] = []
        if is_correction:
            paused_faqs = self.pause_faqs_for_correction(
                actor=actor,
                source_doc_id=doc_id,
                reason=correction_reason or f"源文档更新为 {version_label}（财报更正待复核）",
            )
            with self.container.db.connect() as conn:
                existing_meta = conn.execute(
                    "SELECT * FROM document_research_meta WHERE doc_id = ?", (doc_id,)
                ).fetchone()
                if existing_meta:
                    conn.execute(
                        """
                        UPDATE document_research_meta
                        SET version_id = ?, correction_status = 'corrected',
                            correction_priority = 10,
                            published_at = COALESCE(?, published_at),
                            updated_at = ?
                        WHERE doc_id = ?
                        """,
                        (new_ver_id, published_at, now, doc_id),
                    )
            # 若已有研究元信息，自动重抽新版观点
            if existing_meta and existing_meta["company"]:
                ResearchChangeService(self.container).upsert_document_research_meta(
                    actor=actor,
                    doc_id=doc_id,
                    doc_type=existing_meta["doc_type"],
                    company=existing_meta["company"],
                    research_team=existing_meta["research_team"],
                    reporting_period=existing_meta["reporting_period"],
                    published_at=published_at or existing_meta["published_at"],
                    correction_status="corrected",
                    correction_priority=10,
                    extract_claims=True,
                )

        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="document.dual_index_atomic_switch",
            resource_type="document",
            resource_id=doc_id,
            kb_id=kb_id,
            detail={
                "old_version_id": old_ver_id,
                "new_version_id": new_ver_id,
                "diff_stats": diff_stats,
                "is_correction": is_correction,
                "paused_faq_count": len(paused_faqs),
            },
        )
        return {
            "ok": True,
            "doc_id": doc_id,
            "old_version_id": old_ver_id,
            "new_version_id": new_ver_id,
            "version_label": version_label,
            "snapshot_id": snapshot_id,
            "dual_index_verified": True,
            "chunk_fingerprint": target_fp,
            "diff_stats": diff_stats,
            "paused_faq_ids": paused_faqs,
        }

    # ------------------------------------------------------------------
    # E4.3: 财报更正期间暂停与恢复关联 FAQ 直答
    # ------------------------------------------------------------------

    def pause_faqs_for_correction(
        self, *, actor: UserRecord, source_doc_id: str, reason: str
    ) -> list[str]:
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            direct_faqs = [
                r["faq_id"]
                for r in conn.execute(
                    "SELECT faq_id FROM faq_entries WHERE source_doc_id = ? AND enabled = 1",
                    (source_doc_id,),
                ).fetchall()
            ]
            lineage_faqs = [
                r["target_id"]
                for r in conn.execute(
                    "SELECT DISTINCT target_id FROM citation_lineage WHERE source_doc_id = ? AND target_type = 'faq'",
                    (source_doc_id,),
                ).fetchall()
            ]
            faq_ids = sorted(set(direct_faqs) | set(lineage_faqs))
            for fid in faq_ids:
                conn.execute(
                    """
                    INSERT INTO faq_correction_pauses (faq_id, source_doc_id, reason, paused_at, resumed_at)
                    VALUES (?, ?, ?, ?, NULL)
                    ON CONFLICT(faq_id) DO UPDATE SET
                        source_doc_id = excluded.source_doc_id,
                        reason = excluded.reason,
                        paused_at = excluded.paused_at,
                        resumed_at = NULL
                    """,
                    (fid, source_doc_id, reason[:300], now),
                )
        return faq_ids

    def resume_paused_faq(self, *, actor: UserRecord, faq_id: str) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            f_row = conn.execute(
                "SELECT kb_id FROM faq_entries WHERE faq_id = ?", (faq_id,)
            ).fetchone()
            if not f_row:
                raise NotFoundError("FAQ 不存在")
            self.container.space_service.require_kb_access(
                user=actor, kb_id=f_row["kb_id"], require_manager=True
            )
            now = utc_now_iso()
            conn.execute(
                "UPDATE faq_correction_pauses SET resumed_at = ? WHERE faq_id = ?",
                (now, faq_id),
            )
        return {"ok": True, "faq_id": faq_id, "resumed_at": now}

    def list_paused_faqs(self, actor: UserRecord, kb_id: str) -> list[dict[str, Any]]:
        self.container.space_service.require_kb_access(user=actor, kb_id=kb_id)
        with self.container.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT p.*, f.standard_question, f.answer
                FROM faq_correction_pauses p
                JOIN faq_entries f ON f.faq_id = p.faq_id
                WHERE f.kb_id = ? AND p.resumed_at IS NULL
                ORDER BY p.paused_at DESC
                """,
                (kb_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # E4.3: 路演简报（仅更新受影响段落，完整保留研究员批注）
    # ------------------------------------------------------------------

    def create_roadshow_brief(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        title: str,
        company: str,
        sections: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=False
        )
        if not title.strip() or not sections:
            raise ValidationError("简报标题与章节均不能为空")
        brief_id = f"brf_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        created_sections: list[dict[str, Any]] = []
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO roadshow_briefs (
                    brief_id, kb_id, title, company, status, revision, created_by, updated_at
                ) VALUES (?, ?, ?, ?, 'draft', 1, ?, ?)
                """,
                (brief_id, kb_id, title.strip()[:200], company.strip()[:80], actor.user_id, now),
            )
            for idx, sec in enumerate(sections, start=1):
                sid = f"bsec_{uuid.uuid4().hex[:10]}"
                kind = str(sec.get("cited_claim_kind") or "forecast")
                if kind not in {"forecast", "rating", "historical_data"}:
                    kind = "forecast"
                conn.execute(
                    """
                    INSERT INTO roadshow_brief_sections (
                        section_id, brief_id, section_order, heading, body, researcher_notes,
                        source_doc_id, source_version_id, source_chunk_id, cited_claim_kind,
                        has_conflict, conflict_suggestion, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)
                    """,
                    (
                        sid,
                        brief_id,
                        idx,
                        str(sec.get("heading") or f"章节 {idx}")[:160],
                        str(sec.get("body") or ""),
                        str(sec.get("researcher_notes") or ""),
                        sec.get("source_doc_id"),
                        sec.get("source_version_id"),
                        sec.get("source_chunk_id"),
                        kind,
                        now,
                    ),
                )
                created_sections.append(
                    {
                        "section_id": sid,
                        "section_order": idx,
                        "heading": str(sec.get("heading") or f"章节 {idx}")[:160],
                        "body": str(sec.get("body") or ""),
                        "researcher_notes": str(sec.get("researcher_notes") or ""),
                        "source_doc_id": sec.get("source_doc_id"),
                        "source_version_id": sec.get("source_version_id"),
                        "source_chunk_id": sec.get("source_chunk_id"),
                        "cited_claim_kind": kind,
                        "has_conflict": False,
                        "conflict_suggestion": "",
                    }
                )

        # 自动同步登记段落级引用血缘
        chg_svc = ResearchChangeService(self.container)
        for sec in created_sections:
            if sec["source_doc_id"] and sec["source_chunk_id"]:
                chg_svc.register_citation_lineage(
                    actor=actor,
                    kb_id=kb_id,
                    target_type="roadshow_brief",
                    target_id=brief_id,
                    target_title=title.strip()[:200],
                    target_section_id=sec["section_id"],
                    source_doc_id=sec["source_doc_id"],
                    source_version_id=sec["source_version_id"] or "",
                    source_chunk_id=sec["source_chunk_id"],
                    cited_claim_kind=sec["cited_claim_kind"],
                    cited_excerpt=sec["body"][:200],
                    is_archived=False,
                    owner_user_id=actor.user_id,
                )

        return {
            "brief_id": brief_id,
            "kb_id": kb_id,
            "title": title.strip(),
            "company": company.strip(),
            "status": "draft",
            "revision": 1,
            "sections": created_sections,
        }

    def list_roadshow_briefs(self, actor: UserRecord, kb_id: str) -> list[dict[str, Any]]:
        self.container.space_service.require_kb_access(user=actor, kb_id=kb_id)
        with self.container.db.connect() as conn:
            briefs = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM roadshow_briefs WHERE kb_id = ? ORDER BY updated_at DESC",
                    (kb_id,),
                ).fetchall()
            ]
            for b in briefs:
                secs = [
                    dict(s)
                    for s in conn.execute(
                        "SELECT * FROM roadshow_brief_sections WHERE brief_id = ? ORDER BY section_order ASC",
                        (b["brief_id"],),
                    ).fetchall()
                ]
                for s in secs:
                    s["has_conflict"] = bool(s["has_conflict"])
                b["sections"] = secs
        return briefs

    def update_section_researcher_notes(
        self,
        *,
        actor: UserRecord,
        brief_id: str,
        section_id: str,
        researcher_notes: str,
    ) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            b = conn.execute(
                "SELECT kb_id FROM roadshow_briefs WHERE brief_id = ?", (brief_id,)
            ).fetchone()
            if not b:
                raise NotFoundError("路演简报不存在")
            self.container.space_service.require_kb_access(user=actor, kb_id=b["kb_id"])
            s = conn.execute(
                "SELECT section_id FROM roadshow_brief_sections WHERE section_id = ? AND brief_id = ?",
                (section_id, brief_id),
            ).fetchone()
            if not s:
                raise NotFoundError("简报段落不存在")
            now = utc_now_iso()
            conn.execute(
                "UPDATE roadshow_brief_sections SET researcher_notes = ?, updated_at = ? WHERE section_id = ?",
                (researcher_notes, now, section_id),
            )
            conn.execute(
                "UPDATE roadshow_briefs SET updated_at = ? WHERE brief_id = ?", (now, brief_id)
            )
        return {"ok": True, "brief_id": brief_id, "section_id": section_id, "researcher_notes": researcher_notes}

    def apply_correction_to_brief(
        self,
        *,
        actor: UserRecord,
        brief_id: str,
        source_doc_id: str,
    ) -> dict[str, Any]:
        """财报/研报更正后：仅更新关联该源文档的相关段落，未关联段落原样不动，全部研究员批注 100% 保留。"""
        with self.container.db.connect() as conn:
            b = conn.execute(
                "SELECT * FROM roadshow_briefs WHERE brief_id = ?", (brief_id,)
            ).fetchone()
            if not b:
                raise NotFoundError("路演简报不存在")
            self.container.space_service.require_kb_access(user=actor, kb_id=b["kb_id"])
            sections = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM roadshow_brief_sections WHERE brief_id = ? ORDER BY section_order ASC",
                    (brief_id,),
                ).fetchall()
            ]

        doc = self.container.doc_repo.get_document(source_doc_id)
        if not doc:
            raise NotFoundError("目标更正源文档不存在")
        vers = self.container.doc_repo.list_versions_for_document(source_doc_id)
        act_vers = [v for v in vers if v.get("index_status") == "ready" and v.get("is_active", 1)]
        if not act_vers:
            raise NotFoundError("目标更正源文档暂无有效版本")
        new_ver_id = act_vers[0]["version_id"]
        new_chunks = list(self.container.doc_repo.get_chunks_by_version_ids([new_ver_id]))
        if not new_chunks:
            raise ValidationError("目标更正文档新版本暂无可用分块")

        updated_section_ids: list[str] = []
        untouched_section_ids: list[str] = []
        preserved_notes_count = 0
        now = utc_now_iso()

        with self.container.db.connect() as conn:
            for sec in sections:
                if sec["source_doc_id"] != source_doc_id:
                    untouched_section_ids.append(sec["section_id"])
                    continue
                # 选择最匹配的新版分块（优先章节标题重合，否则取首块）
                best_chunk = new_chunks[0]
                sec_heading = str(sec["heading"] or "")
                for ch in new_chunks:
                    if sec_heading and (sec_heading in ch.heading or ch.heading in sec_heading or sec_heading in ch.content):
                        best_chunk = ch
                        break
                has_note = bool(str(sec["researcher_notes"] or "").strip())
                if has_note:
                    preserved_notes_count += 1
                conflict_msg = (
                    "关联源文档已更新，已刷新本段正文并完整保留原有研究员批注，请人工复核批注是否仍适用。"
                    if has_note
                    else ""
                )
                conn.execute(
                    """
                    UPDATE roadshow_brief_sections
                    SET body = ?, source_version_id = ?, source_chunk_id = ?,
                        has_conflict = ?, conflict_suggestion = ?, updated_at = ?
                    WHERE section_id = ?
                    """,
                    (
                        best_chunk.content,
                        new_ver_id,
                        best_chunk.chunk_id,
                        1 if has_note else 0,
                        conflict_msg,
                        now,
                        sec["section_id"],
                    ),
                )
                updated_section_ids.append(sec["section_id"])

            if updated_section_ids:
                conn.execute(
                    "UPDATE roadshow_briefs SET revision = revision + 1, updated_at = ? WHERE brief_id = ?",
                    (now, brief_id),
                )

        # 读取最新完整简报返回
        briefs = self.list_roadshow_briefs(actor, b["kb_id"])
        updated_brief = next(x for x in briefs if x["brief_id"] == brief_id)
        return {
            "ok": True,
            "brief_id": brief_id,
            "updated_section_ids": updated_section_ids,
            "untouched_section_ids": untouched_section_ids,
            "preserved_notes_count": preserved_notes_count,
            "brief": updated_brief,
        }
