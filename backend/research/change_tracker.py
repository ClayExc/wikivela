"""E3 研报变更追踪与段落级精准复核清单服务 + 留档客户答复实时权限重验。

核心不变量：
1. 严格按 `(company, research_team, forecast_period)` 三元组对齐新旧研报，程序化逐项比对预测值与评级；
2. 不同研究团队（`research_team` 不同）绝不误判为「同一团队改口/修订」；
3. **精准复核清单过滤铁律**：当盈利预测下调而评级不变时（`forecast_changed=True, rating_changed=False`），
   沿段落引用关系（`citation_lineage`）**只列出**引用了旧预测（`cited_claim_kind == 'forecast'`）的简报、Wiki、FAQ 和答复，
   **严格跳过**仅引用评级（`rating`）或仅引用历史财务数据（`historical_data`）的材料，并记录跳过原因供审计与评测；
4. 已留档客户答复（`archived_client_replies`）永远保留原记录不静默覆写，且每次访问时均按当前权限重新校验！
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Sequence

from backend.core.deps import AppContainer
from backend.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from backend.enterprise.security import append_audit_chain
from backend.research.claim_extractor import ResearchClaimRecord, extract_research_claims
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso


@dataclass(frozen=True)
class FieldDiffItem:
    company: str
    research_team: str
    forecast_period: str
    claim_kind: str  # forecast | rating
    metric_name: str
    old_value: Any
    new_value: Any
    unit: str
    delta: float | None
    pct_change: float | None
    direction: str  # down | up | changed | unchanged
    old_chunk_id: str
    new_chunk_id: str
    old_quote: str
    new_quote: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "company": self.company,
            "research_team": self.research_team,
            "forecast_period": self.forecast_period,
            "claim_kind": self.claim_kind,
            "metric_name": self.metric_name,
            "old_value": self.old_value,
            "new_value": self.new_value,
            "unit": self.unit,
            "delta": self.delta,
            "pct_change": self.pct_change,
            "direction": self.direction,
            "old_chunk_id": self.old_chunk_id,
            "new_chunk_id": self.new_chunk_id,
            "old_quote": self.old_quote,
            "new_quote": self.new_quote,
        }


class ResearchChangeService:
    def __init__(self, container: AppContainer):
        self.container = container

    # ------------------------------------------------------------------
    # 文档研究元信息登记与结构化观点抽取
    # ------------------------------------------------------------------

    def upsert_document_research_meta(
        self,
        *,
        actor: UserRecord,
        doc_id: str,
        doc_type: str,
        company: str,
        research_team: str = "",
        reporting_period: str = "",
        published_at: str = "",
        correction_status: str = "normal",
        correction_priority: int = 0,
        extract_claims: bool = True,
    ) -> dict[str, Any]:
        doc = self.container.doc_repo.get_document(doc_id)
        if not doc:
            raise NotFoundError("文档不存在")
        self.container.space_service.require_kb_access(
            user=actor, kb_id=doc["kb_id"], require_manager=True
        )
        if doc_type not in {
            "financial_report",
            "research_commentary",
            "roadshow_brief",
            "client_reply",
            "policy",
            "general",
        }:
            raise ValidationError("不支持的文档研究类型")
        if correction_status not in {"normal", "correcting", "corrected", "retracted"}:
            raise ValidationError("不支持的更正状态")

        vers = self.container.doc_repo.list_versions_for_document(doc_id)
        active_vers = [v for v in vers if v.get("index_status") == "ready" and v.get("is_active", 1)]
        ver_id = (
            active_vers[0]["version_id"]
            if active_vers
            else (vers[0]["version_id"] if vers else "")
        )
        pub = (published_at or utc_now_iso()[:10]).strip()
        now = utc_now_iso()

        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO document_research_meta (
                    doc_id, version_id, kb_id, doc_type, company, research_team,
                    reporting_period, published_at, correction_status, correction_priority, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    version_id = excluded.version_id,
                    doc_type = excluded.doc_type,
                    company = excluded.company,
                    research_team = excluded.research_team,
                    reporting_period = excluded.reporting_period,
                    published_at = excluded.published_at,
                    correction_status = excluded.correction_status,
                    correction_priority = excluded.correction_priority,
                    updated_at = excluded.updated_at
                """,
                (
                    doc_id,
                    ver_id,
                    doc["kb_id"],
                    doc_type,
                    company.strip(),
                    research_team.strip(),
                    reporting_period.strip(),
                    pub,
                    correction_status,
                    int(correction_priority),
                    now,
                ),
            )

        extracted: list[ResearchClaimRecord] = []
        if extract_claims and ver_id and company.strip():
            chunks = self.container.doc_repo.get_chunks_by_version_ids([ver_id])
            extracted = extract_research_claims(
                chunks=chunks,
                company=company.strip(),
                research_team=research_team.strip(),
                reporting_period=reporting_period.strip(),
                published_at=pub,
                doc_type=doc_type,
                llm_client=self.container.llm_client,
            )
            with self.container.db.connect() as conn:
                conn.execute(
                    "DELETE FROM research_claims WHERE doc_id = ? AND version_id = ?",
                    (doc_id, ver_id),
                )
                for clm in extracted:
                    conn.execute(
                        """
                        INSERT INTO research_claims (
                            claim_id, doc_id, version_id, kb_id, chunk_id, company,
                            research_team, forecast_period, claim_kind, metric_name,
                            metric_value, unit, rating_value, quote_span, as_of_date,
                            extracted_by, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            clm.claim_id,
                            clm.doc_id,
                            clm.version_id,
                            clm.kb_id,
                            clm.chunk_id,
                            clm.company,
                            clm.research_team,
                            clm.forecast_period,
                            clm.claim_kind,
                            clm.metric_name,
                            clm.metric_value,
                            clm.unit,
                            clm.rating_value,
                            clm.quote_span,
                            clm.as_of_date,
                            clm.extracted_by,
                            now,
                        ),
                    )

        # 文档进入撤回或更正状态时清理相关空间缓存
        if correction_status in {"correcting", "corrected", "retracted"}:
            self.container.qa_service.invalidate_answer_cache(doc["kb_id"])

        return {
            "doc_id": doc_id,
            "version_id": ver_id,
            "kb_id": doc["kb_id"],
            "doc_type": doc_type,
            "company": company.strip(),
            "research_team": research_team.strip(),
            "reporting_period": reporting_period.strip(),
            "published_at": pub,
            "correction_status": correction_status,
            "extracted_claim_count": len(extracted),
            "claims": [
                {
                    "claim_id": c.claim_id,
                    "chunk_id": c.chunk_id,
                    "forecast_period": c.forecast_period,
                    "claim_kind": c.claim_kind,
                    "metric_name": c.metric_name,
                    "metric_value": c.metric_value,
                    "unit": c.unit,
                    "rating_value": c.rating_value,
                    "quote_span": c.quote_span,
                }
                for c in extracted
            ],
        }

    # ------------------------------------------------------------------
    # 段落级引用血缘登记
    # ------------------------------------------------------------------

    def register_citation_lineage(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        target_type: str,
        target_id: str,
        target_title: str,
        target_section_id: str,
        source_doc_id: str,
        source_version_id: str,
        source_chunk_id: str,
        cited_claim_kind: str,
        cited_metric: str = "",
        cited_excerpt: str = "",
        is_archived: bool = False,
        owner_user_id: str | None = None,
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=False
        )
        if target_type not in {"roadshow_brief", "wiki_page", "faq", "client_reply"}:
            raise ValidationError("不支持的下游材料类型")
        if cited_claim_kind not in {"forecast", "rating", "historical_data"}:
            raise ValidationError("不支持的引用字段类别")

        lid = f"lin_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO citation_lineage (
                    lineage_id, kb_id, target_type, target_id, target_title,
                    target_section_id, source_doc_id, source_version_id, source_chunk_id,
                    cited_claim_kind, cited_metric, cited_excerpt, is_archived,
                    owner_user_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lid,
                    kb_id,
                    target_type,
                    target_id,
                    target_title.strip()[:200],
                    target_section_id.strip()[:120],
                    source_doc_id,
                    source_version_id,
                    source_chunk_id,
                    cited_claim_kind,
                    cited_metric.strip()[:60],
                    cited_excerpt.strip()[:260],
                    1 if is_archived else 0,
                    owner_user_id or actor.user_id,
                    now,
                ),
            )
        return {"lineage_id": lid, "target_type": target_type, "target_id": target_id, "cited_claim_kind": cited_claim_kind}

    # ------------------------------------------------------------------
    # 程序按 (公司, 研究团队, 预测期) 逐项比对 + 段落级精准复核清单生成
    # ------------------------------------------------------------------

    def compare_reports_and_generate_review_queue(
        self,
        *,
        actor: UserRecord,
        old_doc_id: str,
        new_doc_id: str,
        old_version_id: str | None = None,
        new_version_id: str | None = None,
    ) -> dict[str, Any]:
        old_doc = self.container.doc_repo.get_document(old_doc_id)
        new_doc = self.container.doc_repo.get_document(new_doc_id)
        if not old_doc or not new_doc:
            raise NotFoundError("新旧研报文档不存在")
        self.container.space_service.require_kb_access(
            user=actor, kb_id=old_doc["kb_id"], require_manager=False
        )
        self.container.space_service.require_kb_access(
            user=actor, kb_id=new_doc["kb_id"], require_manager=False
        )

        def _resolve_active_ver(did: str) -> str:
            vs = self.container.doc_repo.list_versions_for_document(did)
            act = [v for v in vs if v.get("index_status") == "ready" and v.get("is_active", 1)]
            return act[0]["version_id"] if act else (vs[0]["version_id"] if vs else "")

        ov = old_version_id or _resolve_active_ver(old_doc_id)
        nv = new_version_id or _resolve_active_ver(new_doc_id)

        with self.container.db.connect() as conn:
            om = conn.execute(
                "SELECT * FROM document_research_meta WHERE doc_id = ?", (old_doc_id,)
            ).fetchone()
            nm = conn.execute(
                "SELECT * FROM document_research_meta WHERE doc_id = ?", (new_doc_id,)
            ).fetchone()
            old_claims = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM research_claims WHERE doc_id = ? AND version_id = ?",
                    (old_doc_id, ov),
                ).fetchall()
            ]
            new_claims = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM research_claims WHERE doc_id = ? AND version_id = ?",
                    (new_doc_id, nv),
                ).fetchall()
            ]

        if not om or not nm:
            raise ValidationError("请先为新旧研报登记研究元信息（公司、研究团队、报告期）")

        old_company, new_company = str(om["company"]), str(nm["company"])
        old_team, new_team = str(om["research_team"]), str(nm["research_team"])
        if old_company != new_company:
            raise ValidationError(f"两份研报公司不一致（{old_company} vs {new_company}），不能直接判为观点修订")

        # 铁律：不同研究团队之间绝不直接判为「改口/修订」
        if old_team and new_team and old_team != new_team:
            return {
                "change_event_id": f"chg_{uuid.uuid4().hex[:10]}",
                "company": old_company,
                "same_team": False,
                "team_divergence_note": f"属于不同研究团队（{old_team} vs {new_team}），不判定为同一团队观点改口，不触发自动修订提醒。",
                "diffs": [],
                "changed_claim_kinds": [],
                "review_tasks": [],
                "skipped_materials": [],
            }

        # 按 (company, research_team, forecast_period, claim_kind, metric_name) 对齐逐项比对
        old_idx: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
        for c in old_claims:
            if c["claim_kind"] in {"forecast", "rating"}:
                key = (c["company"], c["research_team"], c["forecast_period"], c["claim_kind"], c["metric_name"])
                old_idx[key] = c

        diffs: list[FieldDiffItem] = []
        changed_kinds: set[str] = set()
        changed_metrics: set[str] = set()
        changed_old_chunks: set[str] = set()
        rating_unchanged = False
        forecast_down = False

        for nc in new_claims:
            if nc["claim_kind"] not in {"forecast", "rating"}:
                continue
            key = (nc["company"], nc["research_team"], nc["forecast_period"], nc["claim_kind"], nc["metric_name"])
            oc = old_idx.get(key)
            if oc is None and nc["claim_kind"] == "rating":
                # 评级跨报告期匹配最新一条同团队同公司评级
                oc = next(
                    (
                        v
                        for (comp, tm, _fp, ck, _mn), v in old_idx.items()
                        if comp == nc["company"] and tm == nc["research_team"] and ck == "rating"
                    ),
                    None,
                )
            if oc is None:
                continue

            if nc["claim_kind"] == "rating":
                old_r = str(oc["rating_value"] or "")
                new_r = str(nc["rating_value"] or "")
                if old_r == new_r:
                    direction = "unchanged"
                    rating_unchanged = True
                else:
                    direction = "changed"
                    changed_kinds.add("rating")
                    changed_metrics.add("评级")
                    changed_old_chunks.add(str(oc["chunk_id"]))
                diffs.append(
                    FieldDiffItem(
                        company=nc["company"],
                        research_team=nc["research_team"],
                        forecast_period=nc["forecast_period"],
                        claim_kind="rating",
                        metric_name="评级",
                        old_value=old_r,
                        new_value=new_r,
                        unit="",
                        delta=None,
                        pct_change=None,
                        direction=direction,
                        old_chunk_id=str(oc["chunk_id"]),
                        new_chunk_id=str(nc["chunk_id"]),
                        old_quote=str(oc["quote_span"]),
                        new_quote=str(nc["quote_span"]),
                    )
                )
            else:
                ov_num = oc["metric_value"]
                nv_num = nc["metric_value"]
                if ov_num is None or nv_num is None:
                    continue
                delta = round(float(nv_num) - float(ov_num), 4)
                pct = round((delta / abs(float(ov_num))) * 100.0, 2) if float(ov_num) != 0 else None
                if abs(delta) < 1e-6:
                    direction = "unchanged"
                elif delta < 0:
                    direction = "down"
                    forecast_down = True
                    changed_kinds.add("forecast")
                    changed_metrics.add(str(nc["metric_name"]))
                    changed_old_chunks.add(str(oc["chunk_id"]))
                else:
                    direction = "up"
                    changed_kinds.add("forecast")
                    changed_metrics.add(str(nc["metric_name"]))
                    changed_old_chunks.add(str(oc["chunk_id"]))
                diffs.append(
                    FieldDiffItem(
                        company=nc["company"],
                        research_team=nc["research_team"],
                        forecast_period=nc["forecast_period"],
                        claim_kind="forecast",
                        metric_name=str(nc["metric_name"]),
                        old_value=float(ov_num),
                        new_value=float(nv_num),
                        unit=str(nc["unit"] or oc["unit"] or ""),
                        delta=delta,
                        pct_change=pct,
                        direction=direction,
                        old_chunk_id=str(oc["chunk_id"]),
                        new_chunk_id=str(nc["chunk_id"]),
                        old_quote=str(oc["quote_span"]),
                        new_quote=str(nc["quote_span"]),
                    )
                )

        # 沿段落引用血缘（citation_lineage）生成精准复核清单，严格跳过未变更字段（如仅引用评级或历史数据）
        change_event_id = f"chg_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        review_tasks: list[dict[str, Any]] = []
        skipped_materials: list[dict[str, Any]] = []

        with self.container.db.connect() as conn:
            lineage_rows = conn.execute(
                """
                SELECT * FROM citation_lineage
                WHERE source_doc_id = ?
                ORDER BY created_at ASC
                """,
                (old_doc_id,),
            ).fetchall()

            # 按 (target_type, target_id, target_section_id) 聚合该材料引用的所有字段类型
            grouped_targets: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
            for lr in lineage_rows:
                d = dict(lr)
                tk = (d["target_type"], d["target_id"], d["target_section_id"])
                grouped_targets.setdefault(tk, []).append(d)

            for (t_type, t_id, t_sec), edges in grouped_targets.items():
                cited_kinds = {e["cited_claim_kind"] for e in edges}
                matched_edges = [
                    e
                    for e in edges
                    if e["cited_claim_kind"] in changed_kinds
                    and (
                        not changed_old_chunks
                        or e["source_chunk_id"] in changed_old_chunks
                        or (e["cited_metric"] and e["cited_metric"] in changed_metrics)
                        or e["cited_claim_kind"] in changed_kinds
                    )
                ]
                # 精确过滤：若盈利预测变化而评级不变，仅引用 rating 或 historical_data 的材料必须跳过！
                if not matched_edges:
                    if cited_kinds == {"rating"} and rating_unchanged:
                        s_reason = "仅引用投资评级，且本次修订评级未变，已精准跳过"
                    elif cited_kinds == {"historical_data"}:
                        s_reason = "仅引用历史财务数据，未沿用旧盈利预测，已精准跳过"
                    elif cited_kinds.issubset({"rating", "historical_data"}) and "rating" not in changed_kinds:
                        s_reason = "仅引用评级或历史数据，未引用已变更的盈利预测，已精准跳过"
                    else:
                        s_reason = "引用的字段在本次修订中未发生变化，已跳过"
                    skipped_materials.append(
                        {
                            "target_type": t_type,
                            "target_id": t_id,
                            "target_title": edges[0]["target_title"],
                            "target_section_id": t_sec,
                            "cited_claim_kinds": sorted(cited_kinds),
                            "skipped_reason": s_reason,
                        }
                    )
                    continue

                reason_code = (
                    "forecast_down_rating_unchanged"
                    if (forecast_down and rating_unchanged and "rating" not in changed_kinds)
                    else ("forecast_revised" if "forecast" in changed_kinds else "rating_revised")
                )
                task_id = f"rev_{uuid.uuid4().hex[:12]}"
                changed_summary = {
                    "changed_kinds": sorted(changed_kinds),
                    "changed_metrics": sorted(changed_metrics),
                    "matched_chunks": [e["source_chunk_id"] for e in matched_edges],
                    "diffs": [d.to_dict() for d in diffs if d.direction != "unchanged"],
                }
                first_edge = matched_edges[0]
                conn.execute(
                    """
                    INSERT INTO revision_review_tasks (
                        task_id, change_event_id, kb_id, company, research_team,
                        forecast_period, target_type, target_id, target_title,
                        target_section_id, reason_code, changed_fields_json,
                        skipped_reason, confidence, status, is_archived_target,
                        owner_user_id, resolution_note, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 'exact_lineage', 'pending', ?, ?, '', ?, ?)
                    """,
                    (
                        task_id,
                        change_event_id,
                        first_edge["kb_id"],
                        old_company,
                        old_team,
                        str(nm["reporting_period"] or ""),
                        t_type,
                        t_id,
                        first_edge["target_title"],
                        t_sec,
                        reason_code,
                        json.dumps(changed_summary, ensure_ascii=False),
                        int(first_edge["is_archived"]),
                        first_edge["owner_user_id"],
                        now,
                        now,
                    ),
                )
                review_tasks.append(
                    {
                        "task_id": task_id,
                        "change_event_id": change_event_id,
                        "kb_id": first_edge["kb_id"],
                        "company": old_company,
                        "research_team": old_team,
                        "target_type": t_type,
                        "target_id": t_id,
                        "target_title": first_edge["target_title"],
                        "target_section_id": t_sec,
                        "reason_code": reason_code,
                        "confidence": "exact_lineage",
                        "is_archived_target": bool(first_edge["is_archived"]),
                        "status": "pending",
                        "changed_fields": changed_summary,
                    }
                )

        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="research.change_compare",
            resource_type="document",
            resource_id=new_doc_id,
            kb_id=new_doc["kb_id"],
            detail={
                "old_doc_id": old_doc_id,
                "company": old_company,
                "changed_kinds": sorted(changed_kinds),
                "review_task_count": len(review_tasks),
                "skipped_count": len(skipped_materials),
            },
        )
        return {
            "change_event_id": change_event_id,
            "company": old_company,
            "research_team": old_team,
            "same_team": True,
            "forecast_down_rating_unchanged": bool(forecast_down and rating_unchanged and "rating" not in changed_kinds),
            "changed_claim_kinds": sorted(changed_kinds),
            "diffs": [d.to_dict() for d in diffs],
            "review_tasks": review_tasks,
            "skipped_materials": skipped_materials,
        }

    def list_review_tasks(self, actor: UserRecord, kb_id: str, status: str | None = None) -> list[dict[str, Any]]:
        self.container.space_service.require_kb_access(user=actor, kb_id=kb_id)
        sql = "SELECT * FROM revision_review_tasks WHERE kb_id = ?"
        params: list[Any] = [kb_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC LIMIT 100"
        with self.container.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["changed_fields"] = json.loads(d.pop("changed_fields_json", "{}") or "{}")
            d["is_archived_target"] = bool(d["is_archived_target"])
            out.append(d)
        return out

    def resolve_review_task(
        self, *, actor: UserRecord, task_id: str, status: str, resolution_note: str = ""
    ) -> dict[str, Any]:
        if status not in {"reviewed", "updated", "dismissed"}:
            raise ValidationError("处理状态仅支持 reviewed / updated / dismissed")
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM revision_review_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            if not row:
                raise NotFoundError("复核任务不存在")
            self.container.space_service.require_kb_access(
                user=actor, kb_id=row["kb_id"], require_manager=False
            )
            now = utc_now_iso()
            conn.execute(
                "UPDATE revision_review_tasks SET status = ?, resolution_note = ?, updated_at = ? WHERE task_id = ?",
                (status, resolution_note.strip()[:500], now, task_id),
            )
        return {"task_id": task_id, "status": status, "resolution_note": resolution_note.strip()}

    # ------------------------------------------------------------------
    # E2.4 & E3.4: 留档客户答复（原记录永不覆写 + 访问时实时权限重验）
    # ------------------------------------------------------------------

    def archive_client_reply(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        company: str,
        title: str,
        query_text: str,
        answer_text: str,
        citations: Sequence[dict[str, Any]],
        claim_verifications: Sequence[dict[str, Any]] = (),
        recipient_user_id: str | None = None,
        recipient_scope: str = "",
        cited_claim_kind: str = "forecast",
    ) -> dict[str, Any]:
        self.container.space_service.require_kb_access(user=actor, kb_id=kb_id)
        reply_id = f"rep_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO archived_client_replies (
                    reply_id, kb_id, company, title, query_text, answer_text,
                    recipient_user_id, recipient_scope, source_citations_json,
                    claim_verifications_json, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reply_id,
                    kb_id,
                    company.strip(),
                    title.strip()[:200],
                    query_text.strip()[:2000],
                    answer_text,
                    recipient_user_id,
                    recipient_scope.strip()[:64],
                    json.dumps(list(citations), ensure_ascii=False),
                    json.dumps(list(claim_verifications), ensure_ascii=False),
                    actor.user_id,
                    now,
                ),
            )

        # 自动登记段落级引用血缘，标记 is_archived=True
        for c in citations:
            if c.get("doc_id") and c.get("chunk_id"):
                self.register_citation_lineage(
                    actor=actor,
                    kb_id=kb_id,
                    target_type="client_reply",
                    target_id=reply_id,
                    target_title=title.strip()[:200],
                    target_section_id="reply_body",
                    source_doc_id=str(c["doc_id"]),
                    source_version_id=str(c.get("version_id") or ""),
                    source_chunk_id=str(c["chunk_id"]),
                    cited_claim_kind=cited_claim_kind,
                    cited_excerpt=str(c.get("excerpt") or "")[:200],
                    is_archived=True,
                    owner_user_id=actor.user_id,
                )
        return {"reply_id": reply_id, "kb_id": kb_id, "title": title, "is_archived": True}

    def get_archived_client_reply(self, *, actor: UserRecord, reply_id: str) -> dict[str, Any]:
        """读取留档客户答复时按当前访问者实时权限重验每一条引用来源与撤回状态。"""
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM archived_client_replies WHERE reply_id = ?", (reply_id,)
            ).fetchone()
        if not row:
            raise NotFoundError("留档答复不存在")
        auth_kbs = self.container.space_repo.get_authorized_kb_ids(
            user_id=actor.user_id, is_admin=(actor.system_role == "admin")
        )
        if row["kb_id"] not in auth_kbs:
            raise ForbiddenError("无权访问该留档客户答复")
        citations = json.loads(row["source_citations_json"] or "[]")
        revoked = any(c.get("kb_id") not in auth_kbs for c in citations if c.get("kb_id"))
        if not revoked and citations:
            doc_ids = list({str(c["doc_id"]) for c in citations if c.get("doc_id")})
            if doc_ids:
                ph = ",".join("?" for _ in doc_ids)
                with self.container.db.connect() as conn:
                    r_cnt = conn.execute(
                        f"SELECT COUNT(*) AS c FROM document_research_meta WHERE doc_id IN ({ph}) AND correction_status = 'retracted'",
                        doc_ids,
                    ).fetchone()["c"]
                if int(r_cnt) > 0:
                    revoked = True
        if revoked:
            return {
                "reply_id": row["reply_id"],
                "kb_id": row["kb_id"],
                "title": row["title"],
                "redacted": True,
                "redaction_reason": "该留档答复引用的部分资料当前已无访问权限或已撤回，已按实时权限隐藏。",
                "answer_text": "该留档答复引用的部分资料当前已无访问权限或已撤回，已按实时权限隐藏。",
                "citations": [],
                "claim_verifications": [],
                "created_at": row["created_at"],
            }
        return {
            "reply_id": row["reply_id"],
            "kb_id": row["kb_id"],
            "company": row["company"],
            "title": row["title"],
            "query_text": row["query_text"],
            "answer_text": row["answer_text"],
            "recipient_user_id": row["recipient_user_id"],
            "recipient_scope": row["recipient_scope"],
            "redacted": False,
            "citations": citations,
            "claim_verifications": json.loads(row["claim_verifications_json"] or "[]"),
            "created_at": row["created_at"],
        }
