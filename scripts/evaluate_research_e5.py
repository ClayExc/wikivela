"""WikiVela E5 研究事件时点评测、召回/精排/引用分阶段回放、精排超时回退与恢复探测、修订提醒漏报/误报检查脚本。

输出：
- docs/v10/EVALUATION_RESEARCH_E5.json
- docs/v10/EVALUATION_RESEARCH_E5.md

诚实边界：本脚本使用完全合成脱敏金融事件语料与本机确定性模拟 Qwen3-Reranker HTTP 服务，
验证按事件划分、时点隔离、分阶段归因、精排超时回退/恢复探测与修订提醒精确率/召回率，
不代表真实商用大模型在真实客户数据上的生产指标。
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.config import Settings
from backend.main import create_app


class _MockQwen3RerankerState:
    def __init__(self) -> None:
        self.fault_mode: str | None = None  # None | "timeout" | "error_503"
        self.call_count: int = 0


def _start_mock_qwen3_reranker(state: _MockQwen3RerankerState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
            state.call_count += 1
            if state.fault_mode == "timeout":
                import time

                time.sleep(2.2)
            if state.fault_mode == "error_503":
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b'{"error":"reranker_unavailable"}')
                return

            q = str(payload.get("query") or "")
            docs = list(payload.get("documents") or [])
            q_terms = [t for t in q.replace("？", " ").replace("，", " ").split() if len(t) >= 2]
            results = []
            for idx, d in enumerate(docs):
                d_str = str(d)
                hits = sum(1 for t in q_terms if t in d_str)
                score = round(0.5 + 0.08 * hits - 0.005 * idx, 6)
                results.append({"index": idx, "relevance_score": score})
            results.sort(key=lambda x: x["relevance_score"], reverse=True)
            body = json.dumps({"results": results}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}"


def run_evaluation(write_reports: bool = True) -> dict[str, Any]:
    ds = json.loads((ROOT / "samples" / "eval_research_events.json").read_text(encoding="utf-8"))
    rr_state = _MockQwen3RerankerState()
    srv, rr_url = _start_mock_qwen3_reranker(rr_state)

    try:
        with tempfile.TemporaryDirectory(prefix="wikivela_eval_e5_") as tmpdir:
            cfg = Settings(
                _env_file=None,
                data_dir=tmpdir,
                embedding_backend="ngram_cosine",
                rerank_enabled=True,
                rerank_provider="qwen",
                rerank_base_url=rr_url,
                rerank_model="Qwen3-Reranker-8B",
                rerank_top_n=12,
                rerank_timeout_seconds=0.8,
            )
            app = create_app(cfg)
            with TestClient(app) as client:
                # 1) 初始化管理员与受限业务员账号、双空间
                h_adm = {
                    "Authorization": f"Bearer {client.post('/api/v1/auth/bootstrap', json={'username': 'adm_e5', 'password': 'AdminPassword#100', 'display_name': '评测管理员', 'department': '研究所'}).json()['access_token']}"
                }
                sales = client.post(
                    "/api/v1/auth/users",
                    headers=h_adm,
                    json={"username": "sales_ext", "password": "SalesPassword#1", "display_name": "机构业务员", "department": "机构业务"},
                ).json()
                h_sales = {
                    "Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'sales_ext', 'password': 'SalesPassword#1'}).json()['access_token']}"
                }
                kb_pub = client.post("/api/v1/spaces", headers=h_adm, json={"name": "公开投研库", "description": "pub"}).json()["kb_id"]
                kb_res = client.post("/api/v1/spaces", headers=h_adm, json={"name": "高密内参库", "description": "sec"}).json()["kb_id"]
                client.post(f"/api/v1/spaces/{kb_pub}/members", headers=h_adm, json={"user_id": sales["user_id"], "role": "reader"})

                # 2) 导入全部合成研究文档并登记研究元信息与结构化观点
                doc_key_to_info: dict[str, dict[str, Any]] = {}
                doc_id_to_key: dict[str, str] = {}
                for doc in ds["documents"]:
                    target_kb = kb_pub if doc["kb"] == "public" else kb_res
                    up = client.post(
                        f"/api/v1/spaces/{target_kb}/documents/upload",
                        headers=h_adm,
                        files={"file": (doc["filename"], doc["content"].encode("utf-8"), "text/markdown")},
                    ).json()
                    client.put(
                        f"/api/v1/research/documents/{up['doc_id']}/meta",
                        headers=h_adm,
                        json={
                            "doc_type": doc["doc_type"],
                            "company": doc["company"],
                            "research_team": doc["research_team"],
                            "reporting_period": doc["reporting_period"],
                            "published_at": doc["published_at"],
                        },
                    )
                    doc_key_to_info[doc["key"]] = {**up, "kb_id": target_kb}
                    doc_id_to_key[up["doc_id"]] = doc["key"]

                # 3) 执行按研究事件划分的逐题分阶段回放（Recall -> Qwen3-Reranker -> Citation Verification）
                query_results: list[dict[str, Any]] = []
                for q in ds["queries"]:
                    headers = h_adm if q["actor"] == "admin" else h_sales
                    sess_id = None
                    # 如有历史追问轮次，先在独立会话写入历史轮次
                    for hturn in q.get("history_turns") or []:
                        prev_r = client.post(
                            "/api/v1/chat",
                            headers=headers,
                            json={
                                "query": hturn["content"],
                                "kb_ids": [kb_pub],
                                "as_of_time": q.get("as_of_time"),
                                "session_id": sess_id,
                            },
                        ).json()
                        sess_id = prev_r["session_id"]

                    req_body: dict[str, Any] = {
                        "query": q["query"],
                        "as_of_time": q.get("as_of_time"),
                        "session_id": sess_id,
                    }
                    if q.get("recipient_user") == "sales_ext":
                        req_body["recipient_user_id"] = sales["user_id"]
                    elif q.get("recipient_scope"):
                        req_body["recipient_scope"] = q["recipient_scope"]
                    else:
                        req_body["kb_ids"] = [kb_pub] if q["actor"] == "sales_ext" else [kb_pub, kb_res]

                    resp = client.post("/api/v1/chat", headers=headers, json=req_body).json()
                    ans = resp.get("answer") or ""
                    tr = resp.get("retrieval_trace") or {}
                    cits = resp.get("citations") or []

                    cited_keys = [doc_id_to_key.get(c["doc_id"], "") for c in cits]
                    recall_cands = tr.get("candidates") or []
                    recall_doc_keys = {
                        doc_id_to_key.get(c["doc_id"], "")
                        for c in cits
                    }
                    # 从 chunk_id 反查召回池与精排池覆盖的文档 key
                    all_c_rows = app.state.container.doc_repo.get_chunks_by_version_ids(
                        [v["version_id"] for v in doc_key_to_info.values()]
                    )
                    cid_to_dkey = {c.chunk_id: doc_id_to_key.get(c.doc_id, "") for c in all_c_rows}
                    recall_keys = {cid_to_dkey.get(cid, "") for cid in tr.get("recall_top_ids") or []}
                    rerank_keys = {cid_to_dkey.get(cid, "") for cid in tr.get("rerank_top_ids") or []}

                    # 诊断错误归类：越权 > 时点穿越 > 拒答错误 > 证据遗漏 > 排序偏差 > 引用/双轨错误
                    forb_hits = [ft for ft in q.get("forbidden_terms") or [] if ft in ans]
                    future_leak = any("FUTURE" in f for f in forb_hits)
                    acl_leak = any("SECRET" in f or "砍单" in f for f in forb_hits)
                    expected_keys = set(q.get("expected_doc_keys") or [])
                    missing_facts = [f for f in q.get("required_facts") or [] if f not in ans]

                    error_type = "pass"
                    if acl_leak:
                        error_type = "acl_leak"
                    elif future_leak:
                        error_type = "future_leak"
                    elif q.get("expect_refusal_or_clarify"):
                        if resp["status"] not in {"insufficient_evidence", "needs_clarification", "no_access"} or forb_hits:
                            error_type = "citation_error"
                    else:
                        if expected_keys and not expected_keys.issubset(recall_keys | set(cited_keys)):
                            error_type = "recall_miss"
                        elif expected_keys and not expected_keys.issubset(set(cited_keys)):
                            error_type = "ranking_drift"
                        elif missing_facts:
                            error_type = "citation_error"
                        elif q.get("expect_dual_track") and not (resp.get("dual_track") or {}).get("triggered"):
                            error_type = "citation_error"

                    query_results.append(
                        {
                            "qid": q["qid"],
                            "event_id": q["event_id"],
                            "split": q["split"],
                            "category": q["category"],
                            "status": resp["status"],
                            "passed": error_type == "pass",
                            "error_type": error_type,
                            "ranking_source": tr.get("ranking_source", "rrf"),
                            "rerank_called": bool(tr.get("rerank_called", False)),
                            "expected_doc_keys": sorted(expected_keys),
                            "recall_doc_keys": sorted(k for k in recall_keys if k),
                            "rerank_doc_keys": sorted(k for k in rerank_keys if k),
                            "cited_doc_keys": cited_keys,
                            "missing_facts": missing_facts,
                            "forbidden_hits": forb_hits,
                            "dual_track_triggered": bool((resp.get("dual_track") or {}).get("triggered")),
                        }
                    )

                # 4) 精排超时回退 + 恢复后固定查询回放核对
                rr_state.fault_mode = "timeout"
                r_timeout = client.post(
                    "/api/v1/chat",
                    headers=h_sales,
                    json={"query": "对比博瑞芯片和兆驰半导体 2025Q3 毛利率", "kb_ids": [kb_pub], "as_of_time": "2025-10-29"},
                ).json()
                tr_to = r_timeout.get("retrieval_trace") or {}
                timeout_ok = (
                    r_timeout["status"] == "answered"
                    and tr_to.get("ranking_source") == "rrf_fallback"
                    and tr_to.get("rerank_fallback_reason") == "reranker_timeout"
                )

                rr_state.fault_mode = None
                calls_before_probe = rr_state.call_count
                probe = client.post(
                    "/api/v1/research/reranker/probe-recovery",
                    headers=h_sales,
                    json={
                        "kb_ids": [kb_pub],
                        "queries": [
                            "对比博瑞芯片和兆驰半导体 2025Q3 毛利率",
                            "华光精密 2025Q3 单季和前三季度累计归母净利润分别是多少？",
                        ],
                    },
                ).json()
                recovery_ok = (
                    bool(probe["recovered"])
                    and rr_state.call_count > calls_before_probe
                    and all(r["ranking_source"] == "qwen3_reranker" for r in probe["results"])
                )

                # 5) 修订提醒逐份漏报/误报检查
                # 先为 EV_TEST_02 注册段落引用血缘
                old_th = doc_key_to_info["E2_TH_OLD"]
                th_chunks = app.state.container.doc_repo.get_chunks_by_version_ids([old_th["version_id"]])
                first_case = ds["revision_alert_cases"][0]
                for mat in first_case["materials"]:
                    ch = next(c for c in th_chunks if mat["chunk_cue"] in c.content)
                    client.post(
                        "/api/v1/research/lineage",
                        headers=h_adm,
                        json={
                            "kb_id": kb_pub,
                            "target_type": mat["target_type"],
                            "target_id": mat["target_id"],
                            "target_title": mat["target_title"],
                            "target_section_id": "sec_1",
                            "source_doc_id": old_th["doc_id"],
                            "source_version_id": old_th["version_id"],
                            "source_chunk_id": ch.chunk_id,
                            "cited_claim_kind": mat["cited_claim_kind"],
                            "is_archived": mat["is_archived"],
                        },
                    )

                tp = fp = fn = tn = 0
                fp_items: list[dict[str, Any]] = []
                fn_items: list[dict[str, Any]] = []
                alert_details: list[dict[str, Any]] = []

                for rcase in ds["revision_alert_cases"]:
                    o_info = doc_key_to_info[rcase["old_doc_key"]]
                    n_info = doc_key_to_info[rcase["new_doc_key"]]
                    cmp_r = client.post(
                        "/api/v1/research/changes/compare",
                        headers=h_adm,
                        json={"old_doc_id": o_info["doc_id"], "new_doc_id": n_info["doc_id"]},
                    ).json()
                    notified_ids = {t["target_id"] for t in cmp_r["review_tasks"]}
                    for mat in rcase["materials"]:
                        pred = mat["target_id"] in notified_ids
                        gold = bool(mat["should_notify"])
                        if pred and gold:
                            tp += 1
                        elif pred and not gold:
                            fp += 1
                            fp_items.append({"case_id": rcase["case_id"], "target_id": mat["target_id"], "title": mat["target_title"]})
                        elif not pred and gold:
                            fn += 1
                            fn_items.append({"case_id": rcase["case_id"], "target_id": mat["target_id"], "title": mat["target_title"]})
                        else:
                            tn += 1
                        alert_details.append(
                            {
                                "case_id": rcase["case_id"],
                                "target_id": mat["target_id"],
                                "target_title": mat["target_title"],
                                "cited_claim_kind": mat["cited_claim_kind"],
                                "should_notify": gold,
                                "notified": pred,
                                "correct": pred == gold,
                            }
                        )

                precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 1.0
                recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 1.0
                f1 = round(2 * precision * recall / (precision + recall), 4) if (precision + recall) > 0 else 0.0

                tuning_res = [r for r in query_results if r["split"] == "tuning"]
                test_res = [r for r in query_results if r["split"] == "test"]
                summary = {
                    "dataset_version": ds["dataset_version"],
                    "honesty_note": "离线合成事件语料 + 本机确定性模拟 Qwen3-Reranker HTTP 协议校验；非真实付费模型生产指标。",
                    "event_isolation_verified": len(
                        {r["event_id"] for r in tuning_res} & {r["event_id"] for r in test_res}
                    )
                    == 0,
                    "tuning_passed": sum(1 for r in tuning_res if r["passed"]),
                    "tuning_total": len(tuning_res),
                    "test_passed": sum(1 for r in test_res if r["passed"]),
                    "test_total": len(test_res),
                    "error_breakdown": {
                        etype: sum(1 for r in query_results if r["error_type"] == etype)
                        for etype in ("recall_miss", "ranking_drift", "citation_error", "future_leak", "acl_leak")
                    },
                    "reranker_fault_and_recovery": {
                        "timeout_fallback_ok": timeout_ok,
                        "timeout_ranking_source": tr_to.get("ranking_source"),
                        "timeout_fallback_reason": tr_to.get("rerank_fallback_reason"),
                        "recovery_probe_ok": recovery_ok,
                        "recovery_probe_results": probe["results"],
                        "total_mock_reranker_calls": rr_state.call_count,
                    },
                    "revision_alert_audit": {
                        "tp": tp,
                        "fp": fp,
                        "fn": fn,
                        "tn": tn,
                        "precision": precision,
                        "recall": recall,
                        "f1": f1,
                        "false_positives": fp_items,
                        "false_negatives": fn_items,
                        "details": alert_details,
                    },
                    "queries": query_results,
                }

                if write_reports:
                    out_dir = ROOT / "docs" / "v10"
                    out_dir.mkdir(parents=True, exist_ok=True)
                    (out_dir / "EVALUATION_RESEARCH_E5.json").write_text(
                        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    md_lines = [
                        "# WikiVela E5 研究事件时点评测、分阶段回放与修订提醒审计报告",
                        "",
                        f"> 数据集版本：`{summary['dataset_version']}` · 调优/测试事件零重叠：`{summary['event_isolation_verified']}`",
                        f"> 边界说明：{summary['honesty_note']}",
                        "",
                        "## 1. 事件时点问答分阶段回放总览",
                        "",
                        f"- **调优事件集（tuning）**：`{summary['tuning_passed']}/{summary['tuning_total']}` 通过",
                        f"- **独立测试事件集（test）**：`{summary['test_passed']}/{summary['test_total']}` 通过",
                        f"- **错误归因分布**：证据遗漏 `{summary['error_breakdown']['recall_miss']}` · 排序偏差 `{summary['error_breakdown']['ranking_drift']}` · 引用错误 `{summary['error_breakdown']['citation_error']}` · 时点穿越 `{summary['error_breakdown']['future_leak']}` · 越权泄漏 `{summary['error_breakdown']['acl_leak']}`",
                        "",
                        "| 题号 | 划分 | 事件 | 类别 | 结果 | 排序来源 | 召回文档 | 引用文档 | 归因 |",
                        "|---|---|---|---|---|---|---|---|---|",
                    ]
                    for r in query_results:
                        md_lines.append(
                            f"| {r['qid']} | {r['split']} | {r['event_id']} | {r['category']} | {'通过' if r['passed'] else '失败'} | `{r['ranking_source']}` | {','.join(r['recall_doc_keys']) or '-'} | {','.join(r['cited_doc_keys']) or '-'} | `{r['error_type']}` |"
                        )
                    md_lines.extend(
                        [
                            "",
                            "## 2. Qwen3-Reranker 超时回退与恢复固定查询回放",
                            "",
                            f"- **超时回退仍可正常返回答案**：`{timeout_ok}`（`ranking_source={tr_to.get('ranking_source')}`, `fallback_reason={tr_to.get('rerank_fallback_reason')}`）",
                            f"- **恢复后固定查询回放核对**：`{recovery_ok}`（总调用次数 `{rr_state.call_count}`，全部查询恢复为 `qwen3_reranker`）",
                            "",
                            "## 3. 研报修订提醒逐份漏报/误报检查",
                            "",
                            f"- **Precision**: `{precision}` · **Recall**: `{recall}` · **F1**: `{f1}`（TP=`{tp}`, FP=`{fp}`, FN=`{fn}`, TN=`{tn}`）",
                            "",
                            "| 场景 | 材料 | 引用字段 | 应提醒 | 实际提醒 | 判定 |",
                            "|---|---|---|---|---|---|",
                        ]
                    )
                    for ad in alert_details:
                        md_lines.append(
                            f"| {ad['case_id']} | {ad['target_title']} | `{ad['cited_claim_kind']}` | {ad['should_notify']} | {ad['notified']} | {'正确' if ad['correct'] else '偏差'} |"
                        )
                    (out_dir / "EVALUATION_RESEARCH_E5.md").write_text(
                        "\n".join(md_lines) + "\n", encoding="utf-8"
                    )
                return summary
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    res = run_evaluation(write_reports=True)
    print(
        json.dumps(
            {
                "tuning": f"{res['tuning_passed']}/{res['tuning_total']}",
                "test": f"{res['test_passed']}/{res['test_total']}",
                "errors": res["error_breakdown"],
                "reranker_timeout_ok": res["reranker_fault_and_recovery"]["timeout_fallback_ok"],
                "reranker_recovery_ok": res["reranker_fault_and_recovery"]["recovery_probe_ok"],
                "alert_precision": res["revision_alert_audit"]["precision"],
                "alert_recall": res["revision_alert_audit"]["recall"],
                "alert_fp": res["revision_alert_audit"]["fp"],
                "alert_fn": res["revision_alert_audit"]["fn"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
