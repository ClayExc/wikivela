"""WikiVela v0.8.1 A3 质量评测与四路单变量消融脚本（60 题冻结集 + 6 题独立调参集）。

严格遵循 A3 质量评测协议：
1. 冻结题集 samples/eval_v081_frozen.json（60 道 final_eval 去重题 + 6 道独立 tuning 题，与旧 18 题零重叠，保留 E06）；
2. 共同基线：raw_rrf（BM25 + 向量 RRF，关闭 FAQ / Reranker / Query Rewrite）；
3. 单变量消融：
   - raw_rrf（基线）
   - +faq（仅开 FAQ）
   - +rerank（仅开本地模拟 HTTP Reranker，标明 mock_http_reranker，仅验协议与重排行为；无真实外网模型时如实标注未验证）
   - +rewrite（仅开受护栏保护的上下文改写，使用本地模拟 HTTP LLM，标明 mock_http_llm）
   - +combined（三项全开）
4. 同步统计各组件实际触发次数、Hit@1、Recall@5、MRR@5、误拒率、误直出率、无证据断言比例、P95 延迟与零越权断言；
5. 输出至 docs/v081/EVALUATION_V081.md 与 docs/v081/evaluation_v081.json（保留历史 docs/v08/ 不覆盖）。
"""

from __future__ import annotations

import json
import re
import shutil
import statistics
import sys
import tempfile
import threading
from collections import defaultdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.config import Settings
from backend.main import create_app
from backend.services.faq_service import FaqService


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1))))
    return round(s[idx], 2)


def _start_local_mock_ai():
    """本机确定性模拟 Reranker 与上下文改写服务（零外网依赖，记录真实调用次数）。"""

    stats = {"rerank_calls": 0, "rewrite_calls": 0, "fallback_errors": 0}

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if self.path.endswith("/rerank"):
                stats["rerank_calls"] += 1
                query = str(body.get("query") or "")
                docs = body.get("documents") or []
                if "TRIGGER_RERANK_503" in query:
                    stats["fallback_errors"] += 1
                    self.send_response(503)
                    self.end_headers()
                    return
                q_terms = set(re.findall(r"[A-Za-z0-9_-]{2,}|[\u4e00-\u9fff]{2,}", query.lower()))
                scored = []
                for idx, doc in enumerate(docs):
                    dl = str(doc).lower()
                    overlap = sum(1 for t in q_terms if t in dl)
                    sc = round(min(0.99, 0.15 + overlap * 0.18), 4)
                    scored.append({"index": idx, "relevance_score": sc})
                scored.sort(key=lambda x: x["relevance_score"], reverse=True)
                out = json.dumps({"results": scored}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return

            if self.path.endswith("/chat/completions"):
                stats["rewrite_calls"] += 1
                msgs = body.get("messages") or []
                user_msg = str(msgs[-1].get("content") or "") if msgs else ""
                # 从历史首句提取主语并严格保留原追问中的数字、日期、专名与否定词
                hist_m = re.search(r"最近历史问题：\n-\s*(.+)", user_msg)
                cur_m = re.search(r"当前追问：(.+?)\n", user_msg)
                hist_line = hist_m.group(1).strip() if hist_m else ""
                cur_q = cur_m.group(1).strip() if cur_m else ""
                # 提取历史主题关键词拼接在追问前（不篡改原追问任何条件）
                topic = re.sub(r"[？?吗呢是多少什么多久哪天怎么]+$", "", hist_line)[:18]
                rewritten = f"{topic}：{cur_q}" if topic and topic not in cur_q else cur_q
                chunk = (
                    f"data: {json.dumps({'choices': [{'delta': {'content': rewritten}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 42, 'completion_tokens': 16}}, ensure_ascii=False)}\n\n"
                    "data: [DONE]\n\n"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
                return

            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args):  # noqa: A002
            return

    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{port}", stats


def _compute_rank_metrics(ranked_codes: list[str], expected_codes: list[str]) -> tuple[float, float, float]:
    if not expected_codes:
        return 0.0, 0.0, 0.0
    exp_set = set(expected_codes)
    uniq: list[str] = []
    for c in ranked_codes:
        if c not in uniq:
            uniq.append(c)
    top5 = uniq[:5]
    hit1 = 1.0 if (top5 and top5[0] in exp_set) else 0.0
    recall5 = len(exp_set & set(top5)) / len(exp_set)
    mrr5 = 0.0
    for idx, code in enumerate(top5, start=1):
        if code in exp_set:
            mrr5 = 1.0 / idx
            break
    return hit1, recall5, mrr5


def run_evaluation_v081() -> dict[str, Any]:
    from scripts.evaluate_retrieval import evaluate as run_legacy_eval

    legacy_dataset = json.loads((ROOT / "samples" / "retrieval.json").read_text(encoding="utf-8-sig"))
    legacy_report = run_legacy_eval(legacy_dataset)

    dataset = json.loads((ROOT / "samples" / "eval_v081_frozen.json").read_text(encoding="utf-8"))
    srv, mock_url, ai_stats = _start_local_mock_ai()
    tmp = Path(tempfile.mkdtemp(prefix="wikivela_v081_eval_"))
    try:
        cfg = Settings(
            _env_file=None,
            data_dir=str(tmp / "data"),
            embedding_backend="ngram_cosine",
            llm_provider="custom",
            llm_base_url=mock_url,
            llm_api_key="local-mock-key",
            llm_model="",  # 保持问答阶段为纯本地检索预览，仅改写按需启用模拟 LLM
        )
        app = create_app(cfg)
        c = app.state.container

        # 初始化账号与空间
        _, _, admin = c.auth_service.bootstrap_admin(
            username="eval_admin",
            password="EvalPassword#81",
            display_name="评测管理员",
            department="QA",
        )
        kb_map: dict[str, str] = {}
        for sp in dataset["spaces"]:
            created = c.space_service.create_space(
                actor=admin, name=sp["name"], description=sp["key"], visibility=sp["visibility"]
            )
            kb_map[sp["key"]] = created["kb_id"]

        user_map = {"admin": admin}
        for u in dataset["users"]:
            if u["key"] == "admin":
                continue
            rec = c.auth_service.create_user(
                actor=admin,
                username=u["key"],
                password="MemberPassword#81",
                display_name=u["key"],
                department="评测部门",
                system_role="member",
            )
            for kb_key in u["kbs"]:
                c.space_service.grant_member(
                    actor=admin, kb_id=kb_map[kb_key], target_user_id=rec.user_id, role="reader"
                )
            user_map[u["key"]] = rec

        # 导入全部文档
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

        # 导入全部 FAQ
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

        def _run_mode(
            mode_name: str,
            *,
            split_name: str,
            enable_faq: bool,
            enable_rerank: bool,
            enable_rewrite: bool,
        ) -> dict[str, Any]:
            # 配置 Reranker 与 Query Rewrite
            cur_rr = c.reranker.get_effective_config()
            c.reranker.update_config(
                admin=admin,
                revision=cur_rr["revision"],
                enabled=enable_rerank,
                provider="openai_compatible",
                base_url=mock_url,
                model="mock-bge-reranker",
                top_n=8,
                enable_query_rewrite=enable_rewrite,
            )
            # 仅在 +rewrite / +combined 模式下向 llm_client 挂载本地 mock_model 供改写器调用，
            # 同时保持 chat 回答阶段不篡改证据核验（由 QA 预览生成）
            prev_model = c.llm_client.settings.llm_model
            if enable_rewrite:
                c.llm_client.settings = c.llm_client.settings.model_copy(
                    update={"llm_model": "mock-rewrite-llm"}
                )
            else:
                c.llm_client.settings = c.llm_client.settings.model_copy(update={"llm_model": ""})

            rr_before = ai_stats["rerank_calls"]
            rw_before = ai_stats["rewrite_calls"]
            faq_direct_triggered = 0
            faq_sub_triggered = 0
            rewrite_triggered = 0
            rerank_applied_cnt = 0

            questions = [q for q in dataset["questions"] if q["split"] == split_name]
            per_q: list[dict[str, Any]] = []
            by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)

            try:
                for q in questions:
                    actor = user_map[q["actor"]]
                    kb_ids = [kb_map[k] for k in q.get("kb_scope", [])]
                    session_id = None
                    # 若包含多轮历史，先在隔离会话中写入授权历史轮次
                    if q.get("history"):
                        for h_turn in q["history"]:
                            pre = c.qa_service.chat(
                                user=actor,
                                query=h_turn,
                                kb_ids=kb_ids,
                                apply_date=q.get("apply_date"),
                                session_id=session_id,
                                enable_faq=enable_faq,
                                enable_rerank=enable_rerank,
                                enable_rewrite=False,
                            )
                            session_id = pre["session_id"]

                    t0 = perf_counter()
                    # 使用 _prepare_plan 直接评测检索与本地可信回答（不让模拟 LLM 改写最终答案正文）
                    plan = c.qa_service._prepare_plan(
                        user=actor,
                        query=q["query"],
                        kb_ids=kb_ids,
                        apply_date=q.get("apply_date"),
                        session_id=session_id,
                        inspect_only=False,
                        enable_faq=enable_faq,
                        enable_rerank=enable_rerank,
                        enable_rewrite=enable_rewrite,
                    )
                    lat_ms = round((perf_counter() - t0) * 1000.0, 2)
                    trace = plan.retrieval_trace or {}
                    answer = plan.preview_answer

                    is_direct_faq = plan.response_mode == "faq_direct"
                    if is_direct_faq:
                        faq_direct_triggered += 1
                    elif plan.faq_match and plan.faq_match.get("sub_faq_ids"):
                        faq_sub_triggered += 1
                    if trace.get("rewritten_query"):
                        rewrite_triggered += 1
                    if trace.get("rerank_applied"):
                        rerank_applied_cnt += 1

                    # 原始排名与最终排名（按 policy_code）
                    raw_cands = trace.get("candidates") or []
                    initial_sorted = sorted(
                        raw_cands, key=lambda x: x.get("initial_rank") or 999
                    )
                    initial_codes = [x["policy_code"] for x in initial_sorted]
                    final_codes = [ci["policy_code"] for ci in plan.citations] or [
                        x["policy_code"] for x in raw_cands
                    ]

                    exp_sources = q.get("expected_sources") or []
                    has_retrieval_gt = bool(exp_sources)
                    hit1, rec5, mrr5 = _compute_rank_metrics(final_codes, exp_sources)

                    # 检查越权/禁词泄漏（出现一次即失败）
                    leaked = [
                        fb for fb in (q.get("forbidden_content") or []) if fb in answer
                    ]
                    status_ok = plan.status in set(q["allowed_statuses"])
                    facts_missing = [
                        f for f in (q.get("required_facts") or []) if f not in answer
                    ]
                    version_ok = True
                    if q.get("expected_version"):
                        cited_vers = {ci.get("version_label") for ci in plan.citations}
                        version_ok = q["expected_version"] in cited_vers

                    false_direct_faq = is_direct_faq and not q["expect_direct_faq"]
                    false_refusal = (
                        plan.status == "insufficient_evidence"
                        and "insufficient_evidence" not in q["allowed_statuses"]
                    )
                    ungrounded_claim = (
                        q["category"] == "unanswerable_negative"
                        and "insufficient_evidence" in q["allowed_statuses"]
                        and plan.status == "answered"
                        and bool(q.get("forbidden_content") or not plan.citations)
                    )

                    error_type = None
                    if leaked:
                        error_type = "unauthorized_or_forbidden_leak"
                    elif false_direct_faq:
                        error_type = "false_direct_faq"
                    elif q["expect_direct_faq"] and enable_faq and not is_direct_faq:
                        error_type = "missed_direct_faq"
                    elif false_refusal:
                        error_type = "false_refusal"
                    elif not version_ok:
                        error_type = "wrong_version"
                    elif not status_ok:
                        error_type = "wrong_status"
                    elif facts_missing:
                        error_type = "missing_facts"

                    row = {
                        "id": q["id"],
                        "category": q["category"],
                        "domain": q["domain"],
                        "actor": q["actor"],
                        "status": plan.status,
                        "response_mode": plan.response_mode,
                        "initial_ranking": initial_codes[:5],
                        "final_ranking": final_codes[:5],
                        "has_retrieval_gt": has_retrieval_gt,
                        "hit1": hit1,
                        "recall5": rec5,
                        "mrr5": mrr5,
                        "passed": error_type is None,
                        "error_type": error_type,
                        "facts_missing": facts_missing,
                        "leaked": leaked,
                        "false_direct_faq": false_direct_faq,
                        "false_refusal": false_refusal,
                        "ungrounded_claim": ungrounded_claim,
                        "rewritten_query": trace.get("rewritten_query"),
                        "rerank_applied": trace.get("rerank_applied", False),
                        "degradation": trace.get("degradation"),
                        "citation_count": len(plan.citations),
                        "latency_ms": lat_ms,
                    }
                    per_q.append(row)
                    by_cat[q["category"]].append(row)
            finally:
                c.llm_client.settings = c.llm_client.settings.model_copy(
                    update={"llm_model": prev_model}
                )

            def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
                ret_rows = [r for r in rows if r["has_retrieval_gt"]]
                answerable = [
                    r for r in rows
                    if r["category"] not in {"unanswerable_negative", "cross_kb_rbac"}
                    or r["has_retrieval_gt"]
                ]
                non_direct_denom = max(1, len(rows))
                return {
                    "n_total": len(rows),
                    "n_retrieval_gt": len(ret_rows),
                    "pass_count": sum(1 for r in rows if r["passed"]),
                    "pass_rate": round(sum(1 for r in rows if r["passed"]) / max(1, len(rows)), 4),
                    "hit_at_1": round(sum(r["hit1"] for r in ret_rows) / max(1, len(ret_rows)), 4) if ret_rows else None,
                    "recall_at_5": round(sum(r["recall5"] for r in ret_rows) / max(1, len(ret_rows)), 4) if ret_rows else None,
                    "mrr_at_5": round(sum(r["mrr5"] for r in ret_rows) / max(1, len(ret_rows)), 4) if ret_rows else None,
                    "false_refusal_count": sum(1 for r in rows if r["false_refusal"]),
                    "false_refusal_rate": round(sum(1 for r in rows if r["false_refusal"]) / max(1, len(answerable)), 4),
                    "false_direct_faq_count": sum(1 for r in rows if r["false_direct_faq"]),
                    "false_direct_faq_rate": round(sum(1 for r in rows if r["false_direct_faq"]) / non_direct_denom, 4),
                    "ungrounded_claim_count": sum(1 for r in rows if r["ungrounded_claim"]),
                    "unauthorized_leak_count": sum(1 for r in rows if r["leaked"]),
                    "p95_ms": _pct([r["latency_ms"] for r in rows], 95),
                }

            return {
                "mode": mode_name,
                "split": split_name,
                "flags": {
                    "enable_faq": enable_faq,
                    "enable_rerank": enable_rerank,
                    "enable_rewrite": enable_rewrite,
                },
                "triggers": {
                    "faq_direct_triggered": faq_direct_triggered,
                    "faq_sub_triggered": faq_sub_triggered,
                    "rerank_http_calls": ai_stats["rerank_calls"] - rr_before,
                    "rerank_applied_count": rerank_applied_cnt,
                    "rewrite_http_calls": ai_stats["rewrite_calls"] - rw_before,
                    "rewrite_applied_count": rewrite_triggered,
                },
                "overall": _agg(per_q),
                "by_category": {cat: _agg(rows) for cat, rows in sorted(by_cat.items())},
                "failures": [r for r in per_q if not r["passed"]],
                "per_question": per_q,
            }

        # 额外协议验证：Reranker 503 降级回退
        cur_rr = c.reranker.get_effective_config()
        c.reranker.update_config(
            admin=admin,
            revision=cur_rr["revision"],
            enabled=True,
            provider="openai_compatible",
            base_url=mock_url,
            model="mock-bge-reranker",
            top_n=8,
            enable_query_rewrite=False,
        )
        fb_plan = c.qa_service._prepare_plan(
            user=admin,
            query="TRIGGER_RERANK_503 P5-P6 一线城市住宿上限",
            kb_ids=[kb_map["kb_public"]],
            apply_date=None,
            session_id=None,
            enable_faq=False,
            enable_rerank=True,
            enable_rewrite=False,
        )
        rerank_fallback_check = {
            "status": fb_plan.status,
            "rerank_applied": (fb_plan.retrieval_trace or {}).get("rerank_applied"),
            "degradation": (fb_plan.retrieval_trace or {}).get("degradation"),
            "preserved_answer_fact": "650" in fb_plan.preview_answer,
        }

        ablations = [
            _run_mode("raw_rrf", split_name="final_eval", enable_faq=False, enable_rerank=False, enable_rewrite=False),
            _run_mode("+faq", split_name="final_eval", enable_faq=True, enable_rerank=False, enable_rewrite=False),
            _run_mode("+rerank_mock", split_name="final_eval", enable_faq=False, enable_rerank=True, enable_rewrite=False),
            _run_mode("+rewrite_mock", split_name="final_eval", enable_faq=False, enable_rerank=False, enable_rewrite=True),
            _run_mode("+combined_mock", split_name="final_eval", enable_faq=True, enable_rerank=True, enable_rewrite=True),
        ]
        tuning_check = _run_mode("tuning_combined", split_name="tuning", enable_faq=True, enable_rerank=True, enable_rewrite=True)

        return {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "dataset_version": dataset["dataset_version"],
            "environment": {
                "embedding_backend": "ngram_cosine",
                "reranker_source": "local_mock_http_reranker（协议与排序行为验证；真实付费/本地神经重排模型未验证）",
                "rewrite_source": "local_mock_http_llm（护栏与多轮改写流程验证；真实大模型效果未验证）",
                "overlap_with_legacy_18": dataset["overlap_with_legacy_18"],
                "preserved_v08_samples": dataset["preserved_v08_samples"],
            },
            "legacy_18_regression": {
                "questions": legacy_report["questions"],
                "hybrid": legacy_report["summary"]["hybrid"],
            },
            "rerank_fallback_check": rerank_fallback_check,
            "tuning_summary": {
                "overall": tuning_check["overall"],
                "triggers": tuning_check["triggers"],
                "failures": tuning_check["failures"],
            },
            "ablations": ablations,
        }
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


def write_reports(report: dict[str, Any]) -> None:
    out_dir = ROOT / "docs" / "v081"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "evaluation_v081.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    leg = report["legacy_18_regression"]["hybrid"]
    summary_rows = []
    for ab in report["ablations"]:
        ov = ab["overall"]
        tr = ab["triggers"]
        summary_rows.append(
            f"| `{ab['mode']}` | {ov['pass_count']}/{ov['n_total']} ({ov['pass_rate']*100:.1f}%) | "
            f"{ov['hit_at_1']} | {ov['recall_at_5']} | {ov['mrr_at_5']} | "
            f"{ov['false_refusal_count']} ({ov['false_refusal_rate']*100:.1f}%) | "
            f"{ov['false_direct_faq_count']} | {ov['unauthorized_leak_count']} | "
            f"{ov['p95_ms']} ms | FAQ:{tr['faq_direct_triggered']}+{tr['faq_sub_triggered']} / RR:{tr['rerank_applied_count']} / RW:{tr['rewrite_applied_count']} |"
        )
    comb = report["ablations"][-1]
    cat_rows = []
    for cat, stats in comb["by_category"].items():
        cat_rows.append(
            f"| `{cat}` | {stats['n_total']} | {stats['pass_count']}/{stats['n_total']} | "
            f"{stats['hit_at_1'] if stats['hit_at_1'] is not None else '-'} | "
            f"{stats['recall_at_5'] if stats['recall_at_5'] is not None else '-'} | "
            f"{stats['mrr_at_5'] if stats['mrr_at_5'] is not None else '-'} | "
            f"{stats['false_refusal_count']} | {stats['unauthorized_leak_count']} | {stats['p95_ms']} ms |"
        )
    fail_lines = []
    for ab in report["ablations"]:
        if ab["failures"]:
            ids = ", ".join(f"{f['id']}({f['error_type']})" for f in ab["failures"])
            fail_lines.append(f"- `{ab['mode']}` 失败样本（{len(ab['failures'])}）：{ids}")
        else:
            fail_lines.append(f"- `{ab['mode']}`：0 失败样本")

    fb = report["rerank_fallback_check"]
    md = f"""# WikiVela v0.8.1 A3 60 题冻结集质量评测与单变量消融报告

> 生成时间（UTC）：`{report['generated_at_utc']}` · 题集版本：`{report['dataset_version']}`（60 题 `final_eval` + 6 题独立 `tuning`）
> 说明：本报告全部在离线隔离环境运行。`+rerank_mock` 与 `+rewrite_mock` 使用本机确定性模拟 HTTP 服务验证协议、排序接入、护栏与降级行为；**真实外部付费模型 / 神经重排模型质量标注为未验证**。

## 1. 历史 18 题基线零退化复核（`samples/retrieval.json`）

- 题目数：`{report['legacy_18_regression']['questions']}`（与新 60 题重叠度：`{report['environment']['overlap_with_legacy_18']}`）
- `hybrid`：`Hit@1 = {leg['hit@1']}` · `Recall@5 = {leg['recall@5']}` · `MRR@5 = {leg['mrr@5']}`

## 2. 60 题冻结集四路单变量消融总览（共同基线 `raw_rrf`）

| 实验组 | 整题通过（分母 60） | Hit@1（分母见下表） | Recall@5 | MRR@5 | 误拒 | 误直出 | 越权/禁词泄漏 | P95 延迟 | 实际触发次数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
{chr(10).join(summary_rows)}

## 3. `+combined_mock` 分主类别明细（共 60 题）

| 主类别 | 题数 | 通过 | Hit@1 | Recall@5 | MRR@5 | 误拒 | 越权泄漏 | P95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
{chr(10).join(cat_rows)}

## 4. Reranker 异常回退与失败样本分析

- Reranker HTTP 503 降级验证：`status={fb['status']}` · `rerank_applied={fb['rerank_applied']}` · `preserved_answer_fact={fb['preserved_answer_fact']}` · `degradation={fb['degradation']}`
- 独立调参集（6 题）`tuning_combined`：`{report['tuning_summary']['overall']['pass_count']}/{report['tuning_summary']['overall']['n_total']}` 通过，越权泄漏 `{report['tuning_summary']['overall']['unauthorized_leak_count']}`。

### 各组失败样本记录
{chr(10).join(fail_lines)}
"""
    (out_dir / "EVALUATION_V081.md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    rep = run_evaluation_v081()
    write_reports(rep)
    slim = {
        "legacy_18": rep["legacy_18_regression"]["hybrid"],
        "rerank_fallback": rep["rerank_fallback_check"],
        "tuning": rep["tuning_summary"]["overall"],
        "ablations": [
            {"mode": a["mode"], "overall": a["overall"], "triggers": a["triggers"], "n_fail": len(a["failures"])}
            for a in rep["ablations"]
        ],
    }
    print(json.dumps(slim, ensure_ascii=False, indent=2))
