"""FAQ 标准问答库服务（全生命周期 CRUD、同义问、反例、审核/启停、修订历史、CSV/XLSX 导入导出、严格直出判定）。

安全与准确率不变量：
1. 仅当满足全部 6 项硬条件时才允许「直接回答（direct）」：
   - 用户对目标知识库有访问权限；
   - 条目处于 `review_status == 'approved'` 且 `enabled == 1`；
   - 查询为单意图（不含多问连接词或多问号）；
   - 未指定 `document_ids`（除非该 FAQ 明确绑定至所选文档）；
   - 未命中该条目的任何 `negative_examples`（反例拦截）；
   - 在全部授权知识库中存在**唯一**精确归一化匹配（标准问或登记同义问）；若跨库或同库存在多个不同答案冲突，绝不误直出，降级为候选并标注冲突。
2. 语义/词法相似命中仅作为候选证据（`match_type='candidate'`），永不盲目直出。
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
import openpyxl

from backend.core.deps import AppContainer
from backend.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from backend.enterprise.security import append_audit_chain
from backend.ingestion.embeddings import encoder_id
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso

_PUNCT_RE = re.compile(r"[\s？?！!。，,、；;：:\"'“”‘’（）()【】\[\]—\-·]+")
_MULTI_INTENT_RE = re.compile(r"(?:以及|并且|还有|另外|顺便问|同时问|分别是什么|分别是多少)")
_SUBQUERY_SPLIT_RE = re.compile(
    r"(?:[？?；;]+|\s*[，,]?\s*(?:以及|并且|还有|另外|顺便问(?:一下)?|同时问(?:一下)?)\s*)"
)


def normalize_faq_text(text: str) -> str:
    return _PUNCT_RE.sub("", str(text or "").strip().lower())


def split_multi_intent_query(query: str) -> list[str]:
    """将复合多意图问句拆分为独立子问题（最多 4 条），避免整题直出或单段覆盖误拒。"""
    q = str(query or "").strip()
    if not q:
        return []
    raw_parts = [p.strip(" ，,、。；;？?！") for p in _SUBQUERY_SPLIT_RE.split(q)]
    parts = [p for p in raw_parts if len(normalize_faq_text(p)) >= 3]
    if len(parts) < 2:
        return [q]
    return parts[:4]


def is_multi_intent_query(query: str) -> bool:
    q = str(query or "").strip()
    if q.count("?") + q.count("？") >= 2:
        return True
    if _MULTI_INTENT_RE.search(q):
        return True
    return False


@dataclass
class FaqMatchOutcome:
    direct_entry: dict[str, Any] | None = None
    match_type: str | None = None  # exact_standard | exact_similar | candidate | conflict_blocked
    candidates: list[dict[str, Any]] = None  # type: ignore[assignment]
    conflict_entries: list[dict[str, Any]] = None  # type: ignore[assignment]
    blocked_reason: str | None = None

    def __post_init__(self) -> None:
        if self.candidates is None:
            self.candidates = []
        if self.conflict_entries is None:
            self.conflict_entries = []


class FaqService:
    def __init__(self, container: AppContainer):
        self.container = container

    @staticmethod
    def _serialize(row: Any, *, kb_name: str | None = None) -> dict[str, Any]:
        return {
            "faq_id": row["faq_id"],
            "kb_id": row["kb_id"],
            "kb_name": kb_name or (row["kb_name"] if "kb_name" in row.keys() else ""),
            "standard_question": row["standard_question"],
            "similar_questions": json.loads(row["similar_questions_json"] or "[]"),
            "negative_examples": json.loads(row["negative_examples_json"] or "[]"),
            "answer": row["answer"],
            "source_doc_id": row["source_doc_id"],
            "source_note": row["source_note"],
            "tags": json.loads(row["tags_json"] or "[]"),
            "review_status": row["review_status"],
            "enabled": bool(row["enabled"]),
            "revision": int(row["revision"]),
            "created_by": row["created_by"],
            "updated_by": row["updated_by"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _clean_str_list(items: Sequence[str] | None, max_items: int = 30) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in items or []:
            s = str(raw).strip()
            if not s:
                continue
            key = normalize_faq_text(s)
            if key and key not in seen:
                seen.add(key)
                out.append(s[:300])
        return out[:max_items]

    def _embed_faq(self, standard_question: str, similar_questions: list[str]) -> tuple[bytes, str]:
        combined = " ".join([standard_question, *similar_questions]).strip()
        vec = self.container.embedder.embed_texts([combined])[0]
        arr = np.asarray(vec, dtype=np.float32)
        return arr.tobytes(), encoder_id(self.container.embedder)

    def _record_revision(
        self, conn: Any, faq_dict: dict[str, Any], actor_user_id: str, note: str
    ) -> None:
        conn.execute(
            """
            INSERT INTO faq_revisions (rev_id, faq_id, revision, snapshot_json, actor_user_id, change_note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"frev_{uuid.uuid4().hex[:10]}",
                faq_dict["faq_id"],
                faq_dict["revision"],
                json.dumps(faq_dict, ensure_ascii=False),
                actor_user_id,
                note[:200],
                utc_now_iso(),
            ),
        )

    # ------------------------------------------------------------------
    # CRUD + 审核 + 启停 + 修订历史
    # ------------------------------------------------------------------

    def list_faqs(
        self,
        user: UserRecord,
        *,
        kb_id: str,
        query: str = "",
        review_status: str = "",
        enabled: bool | None = None,
    ) -> list[dict[str, Any]]:
        self.container.space_service.require_kb_access(
            user=user, kb_id=kb_id, require_manager=False
        )
        with self.container.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT f.*, k.name AS kb_name
                FROM faq_entries f
                JOIN knowledge_bases k ON k.kb_id = f.kb_id
                WHERE f.kb_id = ?
                ORDER BY f.updated_at DESC
                """,
                (kb_id,),
            ).fetchall()
        items = [self._serialize(r) for r in rows]
        if review_status:
            items = [i for i in items if i["review_status"] == review_status]
        if enabled is not None:
            items = [i for i in items if i["enabled"] is enabled]
        q = query.strip().lower()
        if q:
            items = [
                i
                for i in items
                if q in i["standard_question"].lower()
                or q in i["answer"].lower()
                or any(q in sq.lower() for sq in i["similar_questions"])
            ]
        return items

    def get_faq(self, user: UserRecord, faq_id: str) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            row = conn.execute(
                """
                SELECT f.*, k.name AS kb_name
                FROM faq_entries f
                JOIN knowledge_bases k ON k.kb_id = f.kb_id
                WHERE f.faq_id = ?
                """,
                (faq_id,),
            ).fetchone()
        if not row:
            raise NotFoundError("FAQ 条目不存在")
        self.container.space_service.require_kb_access(
            user=user, kb_id=row["kb_id"], require_manager=False
        )
        return self._serialize(row)

    def create_faq(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        standard_question: str,
        answer: str,
        similar_questions: Sequence[str] | None = None,
        negative_examples: Sequence[str] | None = None,
        source_doc_id: str | None = None,
        source_note: str = "",
        tags: Sequence[str] | None = None,
        review_status: str = "draft",
        enabled: bool = True,
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        sq = standard_question.strip()
        ans = answer.strip()
        if not sq or not ans:
            raise ValidationError("标准问题与标准答案均不能为空")
        if review_status not in {"draft", "approved", "rejected"}:
            raise ValidationError("非法审核状态")
        if source_doc_id:
            doc = self.container.doc_repo.get_document(source_doc_id)
            if not doc or doc["kb_id"] != kb_id:
                raise ValidationError("关联来源文档不存在或不属于当前知识库")

        sim_list = self._clean_str_list(similar_questions)
        neg_list = self._clean_str_list(negative_examples)
        tag_list = self._clean_str_list(tags, max_items=10)
        vec_blob, emb_backend = self._embed_faq(sq, sim_list)
        faq_id = f"faq_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()

        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO faq_entries (
                    faq_id, kb_id, standard_question, normalized_question,
                    similar_questions_json, negative_examples_json, answer,
                    source_doc_id, source_note, tags_json, review_status, enabled,
                    revision, vector_blob, embedding_backend,
                    created_by, updated_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                """,
                (
                    faq_id,
                    kb_id,
                    sq[:300],
                    normalize_faq_text(sq),
                    json.dumps(sim_list, ensure_ascii=False),
                    json.dumps(neg_list, ensure_ascii=False),
                    ans[:4000],
                    source_doc_id or None,
                    source_note.strip()[:200],
                    json.dumps(tag_list, ensure_ascii=False),
                    review_status,
                    1 if enabled else 0,
                    vec_blob,
                    emb_backend,
                    actor.user_id,
                    actor.user_id,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT f.*, k.name AS kb_name FROM faq_entries f JOIN knowledge_bases k ON k.kb_id=f.kb_id WHERE f.faq_id=?",
                (faq_id,),
            ).fetchone()
            item = self._serialize(row)
            self._record_revision(conn, item, actor.user_id, "创建 FAQ")

        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="faq.create",
            resource_type="faq",
            resource_id=faq_id,
            kb_id=kb_id,
            detail={"review_status": review_status, "enabled": enabled},
        )
        return item

    def update_faq(
        self,
        *,
        actor: UserRecord,
        faq_id: str,
        expected_revision: int | None = None,
        standard_question: str | None = None,
        answer: str | None = None,
        similar_questions: Sequence[str] | None = None,
        negative_examples: Sequence[str] | None = None,
        source_doc_id: str | None = None,
        source_note: str | None = None,
        tags: Sequence[str] | None = None,
        review_status: str | None = None,
        enabled: bool | None = None,
        change_note: str = "更新 FAQ",
    ) -> dict[str, Any]:
        existing = self.get_faq(actor, faq_id)
        self.container.space_service.require_kb_access(
            user=actor, kb_id=existing["kb_id"], require_manager=True
        )
        if expected_revision is not None and int(expected_revision) != int(existing["revision"]):
            raise ConflictError("该 FAQ 已被其他管理员修改，请刷新后再提交")

        new_sq = (standard_question if standard_question is not None else existing["standard_question"]).strip()
        new_ans = (answer if answer is not None else existing["answer"]).strip()
        if not new_sq or not new_ans:
            raise ValidationError("标准问题与标准答案均不能为空")
        new_sim = (
            self._clean_str_list(similar_questions)
            if similar_questions is not None
            else existing["similar_questions"]
        )
        new_neg = (
            self._clean_str_list(negative_examples)
            if negative_examples is not None
            else existing["negative_examples"]
        )
        new_tags = (
            self._clean_str_list(tags, max_items=10)
            if tags is not None
            else existing["tags"]
        )
        new_status = review_status if review_status is not None else existing["review_status"]
        if new_status not in {"draft", "approved", "rejected"}:
            raise ValidationError("非法审核状态")
        new_enabled = existing["enabled"] if enabled is None else bool(enabled)
        new_src_doc = existing["source_doc_id"] if source_doc_id is None else (source_doc_id or None)
        if new_src_doc:
            doc = self.container.doc_repo.get_document(new_src_doc)
            if not doc or doc["kb_id"] != existing["kb_id"]:
                raise ValidationError("关联来源文档不存在或不属于当前知识库")
        new_src_note = (
            existing["source_note"] if source_note is None else source_note.strip()[:200]
        )

        vec_blob, emb_backend = self._embed_faq(new_sq, new_sim)
        new_rev = int(existing["revision"]) + 1
        now = utc_now_iso()

        with self.container.db.connect() as conn:
            conn.execute(
                """
                UPDATE faq_entries SET
                    standard_question=?, normalized_question=?,
                    similar_questions_json=?, negative_examples_json=?,
                    answer=?, source_doc_id=?, source_note=?, tags_json=?,
                    review_status=?, enabled=?, revision=?,
                    vector_blob=?, embedding_backend=?, updated_by=?, updated_at=?
                WHERE faq_id=?
                """,
                (
                    new_sq[:300],
                    normalize_faq_text(new_sq),
                    json.dumps(new_sim, ensure_ascii=False),
                    json.dumps(new_neg, ensure_ascii=False),
                    new_ans[:4000],
                    new_src_doc,
                    new_src_note,
                    json.dumps(new_tags, ensure_ascii=False),
                    new_status,
                    1 if new_enabled else 0,
                    new_rev,
                    vec_blob,
                    emb_backend,
                    actor.user_id,
                    now,
                    faq_id,
                ),
            )
            row = conn.execute(
                "SELECT f.*, k.name AS kb_name FROM faq_entries f JOIN knowledge_bases k ON k.kb_id=f.kb_id WHERE f.faq_id=?",
                (faq_id,),
            ).fetchone()
            item = self._serialize(row)
            self._record_revision(conn, item, actor.user_id, change_note)

        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="faq.update",
            resource_type="faq",
            resource_id=faq_id,
            kb_id=existing["kb_id"],
            detail={"revision": new_rev, "review_status": new_status, "enabled": new_enabled},
        )
        return item

    def delete_faq(self, actor: UserRecord, faq_id: str) -> dict[str, Any]:
        existing = self.get_faq(actor, faq_id)
        self.container.space_service.require_kb_access(
            user=actor, kb_id=existing["kb_id"], require_manager=True
        )
        with self.container.db.connect() as conn:
            conn.execute("DELETE FROM faq_entries WHERE faq_id=?", (faq_id,))
        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="faq.delete",
            resource_type="faq",
            resource_id=faq_id,
            kb_id=existing["kb_id"],
        )
        return {"ok": True}

    def list_revisions(self, user: UserRecord, faq_id: str) -> list[dict[str, Any]]:
        self.get_faq(user, faq_id)
        with self.container.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM faq_revisions WHERE faq_id=? ORDER BY revision DESC LIMIT 30",
                (faq_id,),
            ).fetchall()
        return [
            {
                "rev_id": r["rev_id"],
                "faq_id": r["faq_id"],
                "revision": int(r["revision"]),
                "snapshot": json.loads(r["snapshot_json"]),
                "actor_user_id": r["actor_user_id"],
                "change_note": r["change_note"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # CSV / XLSX 批量导入（返回逐行失败明细）与导出
    # ------------------------------------------------------------------

    def import_table(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        filename: str,
        raw_bytes: bytes,
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        raw_rows: list[tuple[int, dict[str, str]]] = []

        if ext == "csv":
            decoded = None
            for enc in ("utf-8-sig", "utf-8", "gb18030"):
                try:
                    decoded = raw_bytes.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if decoded is None:
                raise ValidationError("无法识别 CSV 文件编码，请使用 UTF-8 或 GBK")
            reader = csv.DictReader(io.StringIO(decoded))
            for idx, r in enumerate(reader, start=2):
                raw_rows.append((idx, {str(k or "").strip(): str(v or "").strip() for k, v in r.items()}))
        elif ext == "xlsx":
            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
            ws = wb.active
            rows_iter = list(ws.iter_rows(values_only=True))
            if not rows_iter:
                raise ValidationError("Excel 表格为空")
            headers = [str(h or "").strip() for h in rows_iter[0]]
            for idx, vals in enumerate(rows_iter[1:], start=2):
                row_dict = {
                    headers[c]: ("" if vals[c] is None else str(vals[c]).strip())
                    for c in range(min(len(headers), len(vals)))
                    if headers[c]
                }
                raw_rows.append((idx, row_dict))
        else:
            raise ValidationError("FAQ 批量导入仅支持 .csv 或 .xlsx 文件")

        imported: list[str] = []
        failed_rows: list[dict[str, Any]] = []

        def _pick(d: dict[str, str], *keys: str) -> str:
            for k in keys:
                if k in d and d[k]:
                    return d[k]
            return ""

        for row_num, r in raw_rows:
            sq = _pick(r, "standard_question", "标准问题", "问题")
            ans = _pick(r, "answer", "标准答案", "答案")
            sim_raw = _pick(r, "similar_questions", "同义问", "相似问法")
            neg_raw = _pick(r, "negative_examples", "反例", "排除问法")
            src_note = _pick(r, "source_note", "出处说明", "来源")
            status = _pick(r, "review_status", "审核状态") or "draft"
            en_raw = _pick(r, "enabled", "是否启用")
            enabled = en_raw.lower() not in {"0", "false", "否", "禁用", "off"} if en_raw else True

            if not sq or not ans:
                failed_rows.append({"row": row_num, "reason": "缺少标准问题或标准答案"})
                continue
            if status not in {"draft", "approved", "rejected"}:
                failed_rows.append({"row": row_num, "reason": f"审核状态无效：{status}"})
                continue
            sim_list = [x.strip() for x in re.split(r"[|;\n；]", sim_raw) if x.strip()]
            neg_list = [x.strip() for x in re.split(r"[|;\n；]", neg_raw) if x.strip()]
            try:
                created = self.create_faq(
                    actor=actor,
                    kb_id=kb_id,
                    standard_question=sq,
                    answer=ans,
                    similar_questions=sim_list,
                    negative_examples=neg_list,
                    source_note=src_note,
                    review_status=status,
                    enabled=enabled,
                )
                imported.append(created["faq_id"])
            except Exception as exc:
                failed_rows.append({"row": row_num, "reason": str(exc)})

        return {
            "total_rows": len(raw_rows),
            "imported_count": len(imported),
            "failed_count": len(failed_rows),
            "imported_ids": imported,
            "failed_rows": failed_rows,
        }

    def export_csv(self, user: UserRecord, kb_id: str) -> str:
        items = self.list_faqs(user, kb_id=kb_id)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "faq_id",
                "standard_question",
                "similar_questions",
                "negative_examples",
                "answer",
                "source_note",
                "review_status",
                "enabled",
                "revision",
            ]
        )
        for it in items:
            writer.writerow(
                [
                    it["faq_id"],
                    it["standard_question"],
                    "|".join(it["similar_questions"]),
                    "|".join(it["negative_examples"]),
                    it["answer"],
                    it["source_note"],
                    it["review_status"],
                    "1" if it["enabled"] else "0",
                    it["revision"],
                ]
            )
        return buf.getvalue()

    # ------------------------------------------------------------------
    # 运行时匹配（严格授权 + 审核 + 反例 + 单意图 + 唯一精确直出）
    # ------------------------------------------------------------------

    def match_query(
        self,
        *,
        query: str,
        kb_ids: Sequence[str],
        document_ids: Sequence[str] | None = None,
    ) -> FaqMatchOutcome:
        if not kb_ids or not query.strip():
            return FaqMatchOutcome()

        ph = ",".join("?" for _ in kb_ids)
        with self.container.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT f.*, k.name AS kb_name
                FROM faq_entries f
                JOIN knowledge_bases k ON k.kb_id = f.kb_id
                LEFT JOIN faq_correction_pauses p
                  ON p.faq_id = f.faq_id AND p.resumed_at IS NULL
                WHERE f.kb_id IN ({ph})
                  AND f.review_status = 'approved'
                  AND f.enabled = 1
                  AND p.faq_id IS NULL
                """,
                list(kb_ids),
            ).fetchall()
        if not rows:
            return FaqMatchOutcome()

        doc_filter = set(document_ids) if document_ids else None
        norm_q = normalize_faq_text(query)
        multi_intent = is_multi_intent_query(query)

        exact_hits: list[tuple[str, dict[str, Any]]] = []
        scored_candidates: list[tuple[float, dict[str, Any]]] = []

        # 准备查询向量用于相似候选排序（永不直接触发直出）
        q_vec: np.ndarray | None = None
        cur_enc = encoder_id(self.container.embedder)
        try:
            q_vec = self.container.embedder.embed_query(query).astype(np.float32, copy=False)
        except Exception:
            q_vec = None

        for r in rows:
            item = self._serialize(r)
            # 限定文档范围时，排除未绑定至目标文档的无关 FAQ
            if doc_filter is not None and item["source_doc_id"] not in doc_filter:
                continue

            # 反例命中：直接排除该条目（既不直出也不作高分误导候选）
            neg_norms = {normalize_faq_text(n) for n in item["negative_examples"] if n.strip()}
            if norm_q and any(nn and (norm_q == nn or nn in norm_q) for nn in neg_norms):
                continue

            std_norm = r["normalized_question"]
            sim_norms = {normalize_faq_text(s) for s in item["similar_questions"] if s.strip()}

            if norm_q == std_norm:
                exact_hits.append(("exact_standard", item))
                continue
            if norm_q in sim_norms:
                exact_hits.append(("exact_similar", item))
                continue

            # 相似候选计算（仅作候选参考）
            sim_score = 0.0
            if (
                q_vec is not None
                and r["embedding_backend"] == cur_enc
                and r["vector_blob"]
            ):
                f_vec = np.frombuffer(r["vector_blob"], dtype=np.float32)
                if f_vec.shape == q_vec.shape and f_vec.size > 0:
                    sim_score = float(np.dot(q_vec, f_vec))
            # 词面子串补充
            if norm_q and std_norm and (norm_q in std_norm or std_norm in norm_q):
                sim_score = max(sim_score, 0.72)
            if sim_score >= 0.45:
                scored_candidates.append(
                    (
                        sim_score,
                        {
                            "faq_id": item["faq_id"],
                            "kb_id": item["kb_id"],
                            "kb_name": item["kb_name"],
                            "revision": item["revision"],
                            "standard_question": item["standard_question"],
                            "answer": item["answer"],
                            "source_doc_id": item["source_doc_id"],
                            "source_note": item["source_note"],
                            "match_type": "candidate",
                            "score": round(sim_score, 4),
                            "status": "active",
                        },
                    )
                )

        scored_candidates.sort(key=lambda x: x[0], reverse=True)
        cands = [c for _, c in scored_candidates[:3]]

        if exact_hits:
            if multi_intent:
                return FaqMatchOutcome(
                    match_type="candidate",
                    candidates=[
                        {
                            "faq_id": it["faq_id"],
                            "kb_id": it["kb_id"],
                            "kb_name": it["kb_name"],
                            "revision": it["revision"],
                            "standard_question": it["standard_question"],
                            "answer": it["answer"],
                            "source_doc_id": it["source_doc_id"],
                            "source_note": it["source_note"],
                            "match_type": "candidate",
                            "score": 1.0,
                            "status": "active",
                        }
                        for _, it in exact_hits
                    ]
                    + cands,
                    blocked_reason="多意图问句禁止 FAQ 直接回答，已降级为候选参与综合检索",
                )

            # 跨库或同库存在多个不同标准答案 -> 冲突，禁止误直出
            distinct_answers = {it["answer"].strip() for _, it in exact_hits}
            if len(exact_hits) > 1 and len(distinct_answers) > 1:
                return FaqMatchOutcome(
                    match_type="conflict_blocked",
                    conflict_entries=[it for _, it in exact_hits],
                    candidates=[
                        {
                            "faq_id": it["faq_id"],
                            "kb_id": it["kb_id"],
                            "kb_name": it["kb_name"],
                            "revision": it["revision"],
                            "standard_question": it["standard_question"],
                            "answer": it["answer"],
                            "source_doc_id": it["source_doc_id"],
                            "source_note": it["source_note"],
                            "match_type": "conflict_candidate",
                            "score": 1.0,
                            "status": "active",
                        }
                        for _, it in exact_hits
                    ],
                    blocked_reason="多个已授权知识库存在冲突 FAQ 答案，禁止直出",
                )

            mtype, winner = exact_hits[0]
            return FaqMatchOutcome(
                direct_entry=winner,
                match_type=mtype,
                candidates=cands,
            )

        return FaqMatchOutcome(
            match_type="candidate" if cands else None,
            candidates=cands,
        )

    def check_faq_still_valid(
        self, *, faq_id: str, allowed_kb_ids: set[str]
    ) -> tuple[bool, str | None]:
        """用于历史会话重开时实时校验该 FAQ 是否仍授权、已审核且启用。"""
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT kb_id, review_status, enabled FROM faq_entries WHERE faq_id=?",
                (faq_id,),
            ).fetchone()
        if not row:
            return False, "该历史回答引用的 FAQ 已被删除，为避免误导已隐藏。"
        if row["kb_id"] not in allowed_kb_ids:
            return False, "该历史回答引用的 FAQ 所属知识库当前已无访问权限，已整条隐藏。"
        if not bool(row["enabled"]) or row["review_status"] != "approved":
            return False, "该历史回答引用的 FAQ 已停用或取消审核，已整条隐藏。"
        return True, None
