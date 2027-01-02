"""v0.9 B3 & B4 轻量实体关系知识图谱与授权 1–2 跳图谱检索服务（零独立图库依赖）。

安全与工程不变量：
1. 所有实体与关系均附带 `(kb_id, source_doc_id, source_version_id, source_chunk_id, evidence_excerpt)` 可溯源证据；
2. 任何图谱浏览、统计、摘要和检索扩展均严格过滤当前用户授权 `kb_id` 与 `is_active=1 AND index_status='ready'` 版本（R3 零越权）；
3. 支持同库重名区分（`entity_type` + `disambiguator`）、人工撤销错误关系与文档修订/删除时的增量清理；
4. B4 图谱检索严格限制在授权版本内进行 1–2 跳扩展，约束最大种子数、候选数、耗时预算（60 ms）与环路保护，
   失败或无匹配时自动静默回退双路混合检索。
"""

from __future__ import annotations

import json
import re
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Sequence

from backend.core.deps import AppContainer
from backend.core.exceptions import NotFoundError, ValidationError
from backend.enterprise.security import append_audit_chain
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso

# 通用领域实体识别模式（技术系统/服务/标准代号 + 中文角色/部门/流程/文档实体，无行业硬编码答案）
_CODE_ENTITY_RE = re.compile(
    r"\b(?:[A-Z][a-z]+[A-Z][A-Za-z0-9_-]{1,30}|[A-Z]{2,}(?:[-_][A-Z0-9]{1,10})+|(?:P[0-9]|S[1-4]|SLA|RPO|RTO|AES-256|OIDC|PKCE|MCP|VPN|SSO))\b"
)
_CN_ROLE_ORG_RE = re.compile(
    r"([\u4e00-\u9fff]{2,8}(?:总监|经理|专员|负责人|审计官|主管|团队|部门|中心|平台|系统|网关|体系|规范|手册|工单|报告|政策|指南|套餐|权限|仓库|空间))"
)
_REL_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("升级至", ("升级至", "升级到", "转交", "上报", "通知")),
    ("审批", ("审批", "会签", "双签", "签批", "复核", "审核")),
    ("依赖", ("依赖", "关联", "确认", "同步更新", "调用", "集成", "连接")),
    ("触发", ("触发", "超过", "低于", "发生", "中断", "熔断")),
    ("归属", ("规定", "包含", "支持", "适用", "负责", "管理")),
)
_STOP_ENTITIES = {
    "本条款",
    "本规范",
    "公司",
    "员工",
    "用户",
    "客户",
    "系统",
    "平台",
    "团队",
    "部门",
    "权限",
    "规范",
    "手册",
    "空间",
    "数据",
    "内容",
    "文件",
    "文档",
    "版本",
}


def _extract_entities_from_text(text: str) -> list[tuple[str, str]]:
    """返回 [(canonical_name, entity_type)] 去重列表（单段最多 10 个核心实体）。"""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    for m in _CODE_ENTITY_RE.findall(text):
        name = m.strip()
        if len(name) < 2 or name.lower() in seen:
            continue
        seen.add(name.lower())
        etype = "system" if any(c.islower() for c in name) else "code"
        found.append((name, etype))

    for m in _CN_ROLE_ORG_RE.findall(text):
        name = m.strip()
        if len(name) < 3 or name in _STOP_ENTITIES or name.lower() in seen:
            continue
        seen.add(name.lower())
        if name.endswith(("总监", "经理", "专员", "负责人", "审计官", "主管")):
            etype = "role"
        elif name.endswith(("团队", "部门", "中心")):
            etype = "org"
        elif name.endswith(("平台", "系统", "网关", "体系")):
            etype = "system"
        else:
            etype = "concept"
        found.append((name, etype))

    return found[:10]


def _infer_relation_type(sentence: str) -> str:
    for label, kws in _REL_HINTS:
        if any(kw in sentence for kw in kws):
            return label
    return "相关"


@dataclass
class GraphExpansionResult:
    chunk_scores: dict[str, float] = field(default_factory=dict)
    hop_chains: list[dict[str, Any]] = field(default_factory=list)
    seed_entities: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0
    degraded: bool = False


class KnowledgeGraphService:
    def __init__(self, container: AppContainer):
        self.container = container

    def _upsert_entity(
        self,
        conn: Any,
        *,
        kb_id: str,
        canonical_name: str,
        entity_type: str = "concept",
        disambiguator: str = "",
        aliases: Sequence[str] | None = None,
        description: str = "",
    ) -> str:
        clean_name = canonical_name.strip()[:80]
        clean_type = (entity_type or "concept").strip()[:32]
        clean_dis = (disambiguator or "").strip()[:60]
        row = conn.execute(
            """
            SELECT entity_id, aliases_json FROM kg_entities
            WHERE kb_id = ? AND canonical_name = ? AND entity_type = ? AND disambiguator = ?
            """,
            (kb_id, clean_name, clean_type, clean_dis),
        ).fetchone()
        now = utc_now_iso()
        if row:
            if aliases:
                cur_aliases = json.loads(row["aliases_json"] or "[]")
                merged = list(dict.fromkeys([*cur_aliases, *[a.strip() for a in aliases if a.strip()]]))[:20]
                conn.execute(
                    "UPDATE kg_entities SET aliases_json = ?, updated_at = ? WHERE entity_id = ?",
                    (json.dumps(merged, ensure_ascii=False), now, row["entity_id"]),
                )
            return row["entity_id"]
        eid = f"ent_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO kg_entities (
                entity_id, kb_id, canonical_name, entity_type, disambiguator,
                aliases_json, description, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid,
                kb_id,
                clean_name,
                clean_type,
                clean_dis,
                json.dumps(list(dict.fromkeys(a.strip() for a in (aliases or []) if a.strip()))[:20], ensure_ascii=False),
                description.strip()[:240],
                now,
                now,
            ),
        )
        return eid

    def extract_for_version(self, version_id: str) -> dict[str, int]:
        """为指定就绪版本增量抽取实体与关系三元组（幂等覆盖该版本先前自动抽取结果）。"""
        ver = self.container.doc_repo.get_version(version_id)
        if not ver or ver["index_status"] != "ready":
            return {"entities": 0, "relations": 0}
        kb_id = ver["kb_id"]
        doc_id = ver["doc_id"]
        doc_title = (ver.get("title") or "").strip()
        chunks = self.container.doc_repo.list_chunks_for_version(version_id)
        if not chunks:
            return {"entities": 0, "relations": 0}

        now = utc_now_iso()
        rel_count = 0
        ent_ids: set[str] = set()

        with self.container.db.connect() as conn:
            # 仅清理该版本先前的自动抽取关系，保留人工维护与撤销记录
            conn.execute(
                "DELETE FROM kg_relations WHERE source_version_id = ? AND created_by = 'system'",
                (version_id,),
            )
            doc_ent_id = None
            if doc_title:
                doc_ent_id = self._upsert_entity(
                    conn, kb_id=kb_id, canonical_name=doc_title, entity_type="document"
                )
                ent_ids.add(doc_ent_id)

            for ch in chunks:
                content = ch["content"] or ""
                excerpt = content.strip()[:260]
                sentences = [s.strip() for s in re.split(r"[。\n；;!?！？]+", content) if s.strip()]
                chunk_entities: list[tuple[str, str]] = []
                for sent in sentences:
                    s_ents = _extract_entities_from_text(sent)
                    if not s_ents:
                        continue
                    rel_type = _infer_relation_type(sent)
                    s_ids = []
                    for ename, etype in s_ents:
                        eid = self._upsert_entity(
                            conn, kb_id=kb_id, canonical_name=ename, entity_type=etype
                        )
                        ent_ids.add(eid)
                        s_ids.append((eid, ename))
                        if (eid, ename) not in chunk_entities:
                            chunk_entities.append((eid, ename))
                    # 同一句子中实体建立有向共现关系（保留精确证据段落）
                    for i in range(len(s_ids)):
                        for j in range(i + 1, min(len(s_ids), i + 4)):
                            if s_ids[i][0] == s_ids[j][0]:
                                continue
                            conn.execute(
                                """
                                INSERT INTO kg_relations (
                                    relation_id, kb_id, source_entity_id, target_entity_id,
                                    relation_type, source_doc_id, source_version_id, source_chunk_id,
                                    evidence_excerpt, confidence, status, created_by, created_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 'system', ?)
                                """,
                                (
                                    f"rel_{uuid.uuid4().hex[:10]}",
                                    kb_id,
                                    s_ids[i][0],
                                    s_ids[j][0],
                                    rel_type,
                                    doc_id,
                                    version_id,
                                    ch["chunk_id"],
                                    excerpt,
                                    0.82,
                                    now,
                                ),
                            )
                            rel_count += 1
                # 文档标题节点关联本段核心实体
                if doc_ent_id:
                    for eid, _ in chunk_entities[:4]:
                        if eid == doc_ent_id:
                            continue
                        conn.execute(
                            """
                            INSERT INTO kg_relations (
                                relation_id, kb_id, source_entity_id, target_entity_id,
                                relation_type, source_doc_id, source_version_id, source_chunk_id,
                                evidence_excerpt, confidence, status, created_by, created_at
                            ) VALUES (?, ?, ?, ?, '归属', ?, ?, ?, ?, 0.75, 'active', 'system', ?)
                            """,
                            (
                                f"rel_{uuid.uuid4().hex[:10]}",
                                kb_id,
                                doc_ent_id,
                                eid,
                                doc_id,
                                version_id,
                                ch["chunk_id"],
                                excerpt,
                                now,
                            ),
                        )
                        rel_count += 1

        return {"entities": len(ent_ids), "relations": rel_count}

    def rebuild_space_graph(self, actor: UserRecord, kb_id: str) -> dict[str, Any]:
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        versions = [
            v
            for v in self.container.doc_repo.list_versions_for_kbs([kb_id])
            if v["index_status"] == "ready"
        ]
        tot_e = 0
        tot_r = 0
        for v in versions:
            res = self.extract_for_version(v["version_id"])
            tot_e += res["entities"]
            tot_r += res["relations"]
        return {"kb_id": kb_id, "versions_processed": len(versions), "entities": tot_e, "relations": tot_r}

    def query_graph(
        self,
        *,
        user: UserRecord,
        kb_id: str,
        doc_id: str | None = None,
        entity_q: str = "",
        relation_type: str = "",
        limit: int = 120,
    ) -> dict[str, Any]:
        """严格按当前用户授权与活跃就绪版本返回图谱节点、边与统计（无权内容完全不可见）。"""
        self.container.space_service.require_kb_access(
            user=user, kb_id=kb_id, require_manager=False
        )
        with self.container.db.connect() as conn:
            sql = """
                SELECT r.relation_id, r.relation_type, r.source_doc_id, r.source_version_id,
                       r.source_chunk_id, r.evidence_excerpt, r.confidence, r.created_by, r.created_at,
                       s.entity_id AS src_id, s.canonical_name AS src_name, s.entity_type AS src_type,
                       s.disambiguator AS src_dis, s.aliases_json AS src_aliases,
                       t.entity_id AS tgt_id, t.canonical_name AS tgt_name, t.entity_type AS tgt_type,
                       t.disambiguator AS tgt_dis, t.aliases_json AS tgt_aliases,
                       d.title AS doc_title, v.version_label
                FROM kg_relations r
                JOIN document_versions v ON v.version_id = r.source_version_id
                JOIN documents d ON d.doc_id = r.source_doc_id
                JOIN kg_entities s ON s.entity_id = r.source_entity_id
                JOIN kg_entities t ON t.entity_id = r.target_entity_id
                WHERE r.kb_id = ?
                  AND r.status = 'active'
                  AND v.index_status = 'ready'
                  AND v.is_active = 1
            """
            params: list[Any] = [kb_id]
            if doc_id:
                sql += " AND r.source_doc_id = ?"
                params.append(doc_id)
            if relation_type.strip():
                sql += " AND r.relation_type = ?"
                params.append(relation_type.strip())
            if entity_q.strip():
                needle = f"%{entity_q.strip()}%"
                sql += " AND (s.canonical_name LIKE ? OR t.canonical_name LIKE ? OR s.aliases_json LIKE ? OR t.aliases_json LIKE ?)"
                params.extend([needle, needle, needle, needle])
            sql += " ORDER BY r.confidence DESC, r.created_at DESC LIMIT ?"
            params.append(max(1, min(300, int(limit))))
            rows = conn.execute(sql, params).fetchall()

        nodes_map: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []
        rel_types: set[str] = set()
        for r in rows:
            rel_types.add(r["relation_type"])
            for prefix in ("src", "tgt"):
                eid = r[f"{prefix}_id"]
                if eid not in nodes_map:
                    nodes_map[eid] = {
                        "entity_id": eid,
                        "name": r[f"{prefix}_name"],
                        "entity_type": r[f"{prefix}_type"],
                        "disambiguator": r[f"{prefix}_dis"],
                        "aliases": json.loads(r[f"{prefix}_aliases"] or "[]"),
                        "degree": 0,
                    }
                nodes_map[eid]["degree"] += 1
            edges.append(
                {
                    "relation_id": r["relation_id"],
                    "source_entity_id": r["src_id"],
                    "source_name": r["src_name"],
                    "target_entity_id": r["tgt_id"],
                    "target_name": r["tgt_name"],
                    "relation_type": r["relation_type"],
                    "source_doc_id": r["source_doc_id"],
                    "doc_title": r["doc_title"],
                    "source_version_id": r["source_version_id"],
                    "version_label": r["version_label"],
                    "source_chunk_id": r["source_chunk_id"],
                    "evidence_excerpt": r["evidence_excerpt"],
                    "confidence": float(r["confidence"]),
                    "created_by": r["created_by"],
                }
            )
        return {
            "kb_id": kb_id,
            "node_count": len(nodes_map),
            "edge_count": len(edges),
            "relation_types": sorted(rel_types),
            "nodes": sorted(nodes_map.values(), key=lambda x: (-x["degree"], x["name"])),
            "edges": edges,
        }

    def add_manual_relation(
        self,
        *,
        actor: UserRecord,
        kb_id: str,
        source_name: str,
        target_name: str,
        relation_type: str,
        source_chunk_id: str,
        source_type: str = "concept",
        target_type: str = "concept",
        source_disambiguator: str = "",
        target_disambiguator: str = "",
        source_aliases: Sequence[str] | None = None,
        target_aliases: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """管理员手工补充可溯源实体关系（支持重名区分与别名）。"""
        self.container.space_service.require_kb_access(
            user=actor, kb_id=kb_id, require_manager=True
        )
        chunk = self.container.doc_repo.get_chunk_with_meta(source_chunk_id)
        if not chunk or chunk["kb_id"] != kb_id or chunk["index_status"] != "ready":
            raise ValidationError("来源证据段落不存在或不属于当前知识库就绪版本")
        now = utc_now_iso()
        rel_id = f"rel_{uuid.uuid4().hex[:10]}"
        with self.container.db.connect() as conn:
            sid = self._upsert_entity(
                conn,
                kb_id=kb_id,
                canonical_name=source_name,
                entity_type=source_type,
                disambiguator=source_disambiguator,
                aliases=source_aliases,
            )
            tid = self._upsert_entity(
                conn,
                kb_id=kb_id,
                canonical_name=target_name,
                entity_type=target_type,
                disambiguator=target_disambiguator,
                aliases=target_aliases,
            )
            if sid == tid:
                raise ValidationError("源实体与目标实体不能相同")
            conn.execute(
                """
                INSERT INTO kg_relations (
                    relation_id, kb_id, source_entity_id, target_entity_id,
                    relation_type, source_doc_id, source_version_id, source_chunk_id,
                    evidence_excerpt, confidence, status, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1.0, 'active', ?, ?)
                """,
                (
                    rel_id,
                    kb_id,
                    sid,
                    tid,
                    relation_type.strip()[:40] or "相关",
                    chunk["doc_id"],
                    chunk["version_id"],
                    source_chunk_id,
                    (chunk["content"] or "")[:260],
                    actor.user_id,
                    now,
                ),
            )
        return {"relation_id": rel_id, "source_entity_id": sid, "target_entity_id": tid}

    def revoke_relation(self, *, actor: UserRecord, relation_id: str) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            row = conn.execute(
                "SELECT kb_id, status FROM kg_relations WHERE relation_id = ?",
                (relation_id,),
            ).fetchone()
            if not row:
                raise NotFoundError("图谱关系不存在")
            self.container.space_service.require_kb_access(
                user=actor, kb_id=row["kb_id"], require_manager=True
            )
            conn.execute(
                "UPDATE kg_relations SET status = 'revoked' WHERE relation_id = ?",
                (relation_id,),
            )
        append_audit_chain(
            self.container.db,
            actor_user_id=actor.user_id,
            action="kg.relation.revoke",
            resource_type="kg_relation",
            resource_id=relation_id,
            kb_id=row["kb_id"],
        )
        return {"ok": True, "relation_id": relation_id}

    # ------------------------------------------------------------------
    # B4: 授权范围 1–2 跳图谱检索扩展（受时间预算、候选数和环路保护）
    # ------------------------------------------------------------------

    def expand_authorized_chunks(
        self,
        *,
        query: str,
        authorized_kb_ids: Sequence[str],
        active_version_ids: Sequence[str],
        max_hops: int = 2,
        max_candidates: int = 10,
        time_budget_ms: float = 60.0,
    ) -> GraphExpansionResult:
        t0 = perf_counter()
        if not query.strip() or not authorized_kb_ids or not active_version_ids:
            return GraphExpansionResult()

        q_lower = query.lower()
        kb_list = list(dict.fromkeys(authorized_kb_ids))
        ver_set = set(active_version_ids)
        kb_ph = ",".join("?" for _ in kb_list)

        try:
            with self.container.db.connect() as conn:
                ent_rows = conn.execute(
                    f"""
                    SELECT entity_id, canonical_name, aliases_json
                    FROM kg_entities
                    WHERE kb_id IN ({kb_ph})
                    """,
                    kb_list,
                ).fetchall()
                if not ent_rows:
                    return GraphExpansionResult(elapsed_ms=round((perf_counter() - t0) * 1000, 2))

                # 1) 匹配查询中的种子实体（精确子串或别名匹配，最多 6 个）
                seeds: list[tuple[str, str]] = []
                id_to_name: dict[str, str] = {}
                for r in ent_rows:
                    name = r["canonical_name"]
                    id_to_name[r["entity_id"]] = name
                    aliases = json.loads(r["aliases_json"] or "[]")
                    matched = len(name) >= 2 and name.lower() in q_lower
                    if not matched:
                        matched = any(len(a) >= 2 and a.lower() in q_lower for a in aliases)
                    if matched:
                        seeds.append((r["entity_id"], name))
                seeds = sorted(seeds, key=lambda x: -len(x[1]))[:6]
                if not seeds:
                    return GraphExpansionResult(elapsed_ms=round((perf_counter() - t0) * 1000, 2))

                # 2) 加载授权 KB + 活跃版本内的有效边构建局部邻接表
                rel_rows = conn.execute(
                    f"""
                    SELECT r.relation_id, r.source_entity_id, r.target_entity_id,
                           r.relation_type, r.source_version_id, r.source_chunk_id,
                           r.confidence, d.title AS doc_title
                    FROM kg_relations r
                    JOIN documents d ON d.doc_id = r.source_doc_id
                    WHERE r.kb_id IN ({kb_ph}) AND r.status = 'active'
                    """,
                    kb_list,
                ).fetchall()

            adj: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for r in rel_rows:
                if r["source_version_id"] not in ver_set:
                    continue
                edge = dict(r)
                adj[r["source_entity_id"]].append(edge)
                adj[r["target_entity_id"]].append(edge)

            # 3) 受控 BFS 1–2 跳扩展（防循环路径、控时间预算与最大候选数）
            visited_entities: set[str] = {sid for sid, _ in seeds}
            visited_edges: set[str] = set()
            queue: deque[tuple[str, int]] = deque((sid, 0) for sid, _ in seeds)
            chunk_scores: dict[str, float] = {}
            hop_chains: list[dict[str, Any]] = []

            while queue and len(chunk_scores) < max_candidates:
                if (perf_counter() - t0) * 1000.0 > time_budget_ms:
                    break
                cur_ent, depth = queue.popleft()
                if depth >= max_hops:
                    continue
                for edge in adj.get(cur_ent, ()):
                    rid = edge["relation_id"]
                    if rid in visited_edges:
                        continue
                    visited_edges.add(rid)
                    nxt_ent = (
                        edge["target_entity_id"]
                        if edge["source_entity_id"] == cur_ent
                        else edge["source_entity_id"]
                    )
                    hop = depth + 1
                    weight = (1.0 / hop) * float(edge["confidence"])
                    cid = edge["source_chunk_id"]
                    chunk_scores[cid] = max(chunk_scores.get(cid, 0.0), round(weight, 4))
                    hop_chains.append(
                        {
                            "hop": hop,
                            "from": id_to_name.get(cur_ent, cur_ent),
                            "relation": edge["relation_type"],
                            "to": id_to_name.get(nxt_ent, nxt_ent),
                            "doc_title": edge["doc_title"],
                            "chunk_id": cid,
                        }
                    )
                    if nxt_ent not in visited_entities and len(visited_entities) < 32:
                        visited_entities.add(nxt_ent)
                        queue.append((nxt_ent, hop))
                    if len(chunk_scores) >= max_candidates:
                        break

            return GraphExpansionResult(
                chunk_scores=chunk_scores,
                hop_chains=hop_chains[:12],
                seed_entities=[n for _, n in seeds],
                elapsed_ms=round((perf_counter() - t0) * 1000, 2),
                degraded=False,
            )
        except Exception:
            return GraphExpansionResult(
                elapsed_ms=round((perf_counter() - t0) * 1000, 2),
                degraded=True,
            )
