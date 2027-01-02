"""WikiVela v0.9 B4 图谱检索独立消融脚本：在冻结 60 题（重点看 10 题跨文档关联与 10 题单文档事实）上对照开关前后。"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.config import Settings
from backend.main import create_app
from backend.services.faq_service import FaqService
from scripts.evaluate_v081 import _compute_rank_metrics, _pct


def run_v09_graph_ablation() -> dict:
    dataset = json.loads((ROOT / "samples" / "eval_v081_frozen.json").read_text(encoding="utf-8"))
    tmp = Path(tempfile.mkdtemp(prefix="wikivela_v09_graph_eval_"))
    try:
        cfg = Settings(
            _env_file=None,
            data_dir=str(tmp / "data"),
            embedding_backend="ngram_cosine",
            llm_api_key="",
        )
        app = create_app(cfg)
        c = app.state.container
        _, _, admin = c.auth_service.bootstrap_admin(
            username="g_admin", password="AdminPassword#9", display_name="评测", department="QA"
        )
        kb_map = {}
        for sp in dataset["spaces"]:
            kb_map[sp["key"]] = c.space_service.create_space(
                actor=admin, name=sp["name"], description=sp["key"], visibility=sp["visibility"]
            )["kb_id"]
        user_map = {"admin": admin}
        for u in dataset["users"]:
            if u["key"] == "admin":
                continue
            rec = c.auth_service.create_user(
                actor=admin,
                username=u["key"],
                password="MemberPassword#9",
                display_name=u["key"],
                department="评测",
                system_role="member",
            )
            for k in u["kbs"]:
                c.space_service.grant_member(actor=admin, kb_id=kb_map[k], target_user_id=rec.user_id, role="reader")
            user_map[u["key"]] = rec
        for doc in dataset["documents"]:
            c.document_service.upload_document(
                actor=admin,
                kb_id=kb_map[doc["kb"]],
                filename=doc["filename"],
                raw_bytes=doc["content"].encode("utf-8"),
                overrides={
                    "policy_code": doc["policy_code"],
                    "version_label": doc["version_label"],
                    "effective_from": doc.get("effective_from"),
                    "effective_to": doc.get("effective_to"),
                },
            )
        fsvc = FaqService(c)
        for fq in dataset["faqs"]:
            fsvc.create_faq(
                actor=admin,
                kb_id=kb_map[fq["kb"]],
                standard_question=fq["standard_question"],
                similar_questions=fq.get("similar_questions"),
                negative_examples=fq.get("negative_examples"),
                answer=fq["answer"],
                source_note=fq.get("source_note", ""),
                review_status=fq.get("review_status", "approved"),
                enabled=bool(fq.get("enabled", True)),
            )

        questions = [q for q in dataset["questions"] if q["split"] == "final_eval"]

        def _eval(mode_name: str, enable_graph: bool) -> dict:
            rows = []
            by_cat = defaultdict(list)
            graph_triggered = 0
            for q in questions:
                actor = user_map[q["actor"]]
                kb_ids = [kb_map[k] for k in q.get("kb_scope", [])]
                t0 = perf_counter()
                plan = c.qa_service._prepare_plan(
                    user=actor,
                    query=q["query"],
                    kb_ids=kb_ids,
                    apply_date=q.get("apply_date"),
                    session_id=None,
                    enable_faq=False,
                    enable_rerank=False,
                    enable_rewrite=False,
                    enable_graph=enable_graph,
                )
                lat = round((perf_counter() - t0) * 1000.0, 2)
                tr = plan.retrieval_trace or {}
                if tr.get("graph_applied"):
                    graph_triggered += 1
                final_codes = [ci["policy_code"] for ci in plan.citations] or [
                    x["policy_code"] for x in (tr.get("candidates") or [])
                ]
                exp = q.get("expected_sources") or []
                h1, r5, m5 = _compute_rank_metrics(final_codes, exp)
                leaked = [fb for fb in (q.get("forbidden_content") or []) if fb in plan.preview_answer]
                row = {
                    "id": q["id"],
                    "category": q["category"],
                    "has_gt": bool(exp),
                    "hit1": h1,
                    "recall5": r5,
                    "mrr5": m5,
                    "leaked": bool(leaked),
                    "graph_applied": bool(tr.get("graph_applied")),
                    "graph_ms": float(tr.get("graph_ms") or 0.0),
                    "latency_ms": lat,
                }
                rows.append(row)
                by_cat[q["category"]].append(row)

            def _agg(sub):
                gt = [r for r in sub if r["has_gt"]]
                return {
                    "n": len(sub),
                    "n_gt": len(gt),
                    "hit_at_1": round(sum(r["hit1"] for r in gt) / max(1, len(gt)), 4) if gt else None,
                    "recall_at_5": round(sum(r["recall5"] for r in gt) / max(1, len(gt)), 4) if gt else None,
                    "mrr_at_5": round(sum(r["mrr5"] for r in gt) / max(1, len(gt)), 4) if gt else None,
                    "leaks": sum(1 for r in sub if r["leaked"]),
                    "p95_ms": _pct([r["latency_ms"] for r in sub], 95),
                    "mean_graph_ms": round(sum(r["graph_ms"] for r in sub) / max(1, len(sub)), 2),
                }

            return {
                "mode": mode_name,
                "enable_graph": enable_graph,
                "graph_triggered_count": graph_triggered,
                "overall": _agg(rows),
                "cross_doc_multi_hop": _agg(by_cat["cross_doc_multi_hop"]),
                "single_doc_fact": _agg(by_cat["single_doc_fact"]),
            }

        base = _eval("raw_rrf_no_graph", enable_graph=False)
        with_g = _eval("raw_rrf_plus_graph", enable_graph=True)
        return {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "dataset_version": dataset["dataset_version"],
            "comparison": [base, with_g],
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def write_report(rep: dict) -> None:
    out_dir = ROOT / "docs" / "v09"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "graph_ablation_v09.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rows = []
    for item in rep["comparison"]:
        ov = item["overall"]
        mh = item["cross_doc_multi_hop"]
        sf = item["single_doc_fact"]
        rows.append(
            f"| `{item['mode']}` | {item['graph_triggered_count']} | "
            f"{ov['hit_at_1']} / {ov['recall_at_5']} / {ov['mrr_at_5']} | "
            f"{mh['hit_at_1']} / {mh['recall_at_5']} / {mh['mrr_at_5']} | "
            f"{sf['hit_at_1']} / {sf['recall_at_5']} / {sf['mrr_at_5']} | "
            f"{ov['leaks']} | {ov['p95_ms']} ms (图谱均值 {ov['mean_graph_ms']} ms) |"
        )
    md = f"""# WikiVela v0.9 B4 图谱检索开关前后消融对照报告（60 题冻结集）

> 生成时间（UTC）：`{rep['generated_at_utc']}` · 题集：`{rep['dataset_version']}` · 向量后端：`ngram_cosine`

| 模式 | 图谱实际触发题数 | 全集 39 检索题 Hit@1 / R@5 / MRR@5 | 跨文档 10 题 Hit@1 / R@5 / MRR@5 | 单文档 10 题 Hit@1 / R@5 / MRR@5 | 越权泄漏 | P95 延迟 |
| --- | --- | --- | --- | --- | --- | --- |
{chr(10).join(rows)}

## 工程取舍结论

- 图谱检索严格限定在当前用户已授权空间与活跃版本内做 1–2 跳扩展（耗时预算 60 ms，环路保护），默认保持可选关闭（`WIKIVELA_ENABLE_GRAPH_RETRIEVAL=false`），可按请求或空间显式开启；异常时自动退回双路混合检索。
"""
    (out_dir / "GRAPH_ABLATION_V09.md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    r = run_v09_graph_ablation()
    write_report(r)
    print(json.dumps(r, ensure_ascii=False, indent=2))
