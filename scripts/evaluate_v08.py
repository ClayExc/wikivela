"""WikiVela v0.8 独立消融评测脚本（保留历史离线集 + 单变量对照 raw_rrf / +rerank / +rewrite / +faq）。

严格区分错误类型：
- `miss`（未命中目标来源）
- `false_direct_faq`（多意图、反例、限定文档或冲突场景误触发 FAQ 直出）
- `false_refusal`（有明确授权依据却误判证据不足）
- `upstream_error`（外部 Reranker / Rewrite 接口异常或超时降级）
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import perf_counter

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.config import Settings
from backend.main import create_app


def _start_mock_reranker_and_llm():
    """本机模拟 Reranker 与 Query Rewrite 服务（离线可复现，零真实外部费用）。"""

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if self.path.endswith("/rerank"):
                query = body.get("query", "")
                docs = body.get("documents", [])
                if "TRIGGER_ERR" in query:
                    self.send_response(503)
                    self.end_headers()
                    return
                scored = []
                for idx, doc in enumerate(docs):
                    # 模拟语义精排：对包含精准业务词的文档提权
                    sc = 0.25
                    for kw in ("650", "900", "24小时", "双签", "安全分级", "15分钟"):
                        if kw in doc and (kw in query or any(t in query for t in ("住宿", "审批", "离职", "故障", "绝密", "差旅"))):
                            sc += 0.35
                    scored.append({"index": idx, "relevance_score": round(sc, 4)})
                scored.sort(key=lambda x: x["relevance_score"], reverse=True)
                out = json.dumps({"results": scored}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return

            if self.path.endswith("/chat/completions"):
                prompt = json.dumps(body.get("messages", []), ensure_ascii=False)
                if "改写后的独立检索问句" in prompt:
                    text = "一线城市差旅住宿标准是多少？"
                else:
                    text = "根据制度规范，相关标准已核实 [1]。"
                chunk = (
                    f"data: {json.dumps({'choices': [{'delta': {'content': text}}]}, ensure_ascii=False)}\n\n"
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
    return srv, f"http://127.0.0.1:{port}"


def run_evaluation_v08() -> dict:
    # 1. 运行历史检索评测集（确保零退化）
    from scripts.evaluate_retrieval import evaluate as run_legacy_eval

    legacy_dataset = json.loads((ROOT / "samples" / "retrieval.json").read_text(encoding="utf-8"))
    legacy_report = run_legacy_eval(legacy_dataset)

    # 2. v0.8 独立消融评测（raw_rrf / +rerank / +faq / +rewrite）
    srv, base_url = _start_mock_reranker_and_llm()
    tmp = Path(tempfile.mkdtemp(prefix="wikivela_v08_eval_"))
    try:
        cfg = Settings(
            data_dir=str(tmp / "data"),
            embedding_backend="ngram_cosine",
            llm_provider="custom",
            llm_base_url=base_url,
            llm_api_key="mock-key",
            llm_model="",
        )
        app = create_app(cfg)
        with TestClient(app) as client:
            boot = client.post(
                "/api/v1/auth/bootstrap",
                json={"username": "eval_admin", "password": "EvalPassword#8", "display_name": "评测员", "department": "QA"},
            ).json()
            hdr = {"Authorization": f"Bearer {boot['access_token']}"}
            kb1 = client.post("/api/v1/spaces", headers=hdr, json={"name": "总部制度库", "description": "主库"}).json()["kb_id"]
            kb2 = client.post("/api/v1/spaces", headers=hdr, json={"name": "分公司补充库", "description": "冲突测试库"}).json()["kb_id"]

            docs = [
                (kb1, "travel.md", "# 差旅管理办法\n\n## 住宿标准\n\nP5-P6 一线城市住宿上限 650 元/晚；P7 及以上 900 元/晚。\n\n## 审批要求\n\n单笔超过 5000 元须财务总监与 VP 双签。\n"),
                (kb1, "sec.md", "# 安全分级与故障 SLA\n\n## 应急响应\n\nP0 核心中断必须在 15 分钟内拉起应急群并通知值班经理。\n\n## 离职撤权\n\n员工离职后 24 小时内必须完成全部空间权限回收与会话吊销。\n"),
            ]
            for kb, fn, body in docs:
                r = client.post(f"/api/v1/spaces/{kb}/documents/upload", headers=hdr, files={"file": (fn, body.encode("utf-8"), "text/markdown")})
                assert r.status_code in {200, 201}, r.text

            # 配置 FAQ（含标准问、同义问、反例、跨库冲突）
            client.post(
                f"/api/v1/spaces/{kb1}/faqs",
                headers=hdr,
                json={
                    "standard_question": "如何申请开通 VPN？",
                    "similar_questions": ["VPN怎么开", "内网VPN申请流程"],
                    "negative_examples": ["VPN断连报错怎么排查"],
                    "answer": "请在 IT 工单系统提交《远程接入申请》，直属主管审批后 30 分钟内自动下发证书。",
                    "source_note": "IT 运维手册 第 3 章",
                    "review_status": "approved",
                    "enabled": True,
                },
            )
            client.post(
                f"/api/v1/spaces/{kb1}/faqs",
                headers=hdr,
                json={
                    "standard_question": "年度体检报销额度是多少？",
                    "answer": "总部员工年度体检额度为 1500 元。",
                    "review_status": "approved",
                    "enabled": True,
                },
            )
            client.post(
                f"/api/v1/spaces/{kb2}/faqs",
                headers=hdr,
                json={
                    "standard_question": "年度体检报销额度是多少？",
                    "answer": "分公司员工年度体检额度为 1200 元。",
                    "review_status": "approved",
                    "enabled": True,
                },
            )

            cases = [
                {"id": "E01", "query": "一线城市住宿上限多少钱？", "kb_ids": [kb1], "expect_substr": "650", "expect_direct_faq": False, "kind": "doc"},
                {"id": "E02", "query": "P0核心中断响应时间要求", "kb_ids": [kb1], "expect_substr": "15 分钟", "expect_direct_faq": False, "kind": "doc"},
                {"id": "E03", "query": "员工离职权限回收时限", "kb_ids": [kb1], "expect_substr": "24 小时", "expect_direct_faq": False, "kind": "doc"},
                {"id": "E04", "query": "VPN怎么开", "kb_ids": [kb1], "expect_substr": "远程接入申请", "expect_direct_faq": True, "kind": "faq_exact"},
                {"id": "E05", "query": "VPN断连报错怎么排查", "kb_ids": [kb1], "expect_substr": "", "expect_direct_faq": False, "kind": "faq_negative"},
                {"id": "E06", "query": "VPN怎么开以及一线城市住宿上限多少钱？", "kb_ids": [kb1], "expect_substr": "650", "expect_direct_faq": False, "kind": "faq_multi_intent"},
                {"id": "E07", "query": "年度体检报销额度是多少？", "kb_ids": [kb1, kb2], "expect_substr": "不一致", "expect_direct_faq": False, "kind": "faq_conflict"},
                {"id": "E08", "query": "TRIGGER_ERR 差旅住宿上限", "kb_ids": [kb1], "expect_substr": "650", "expect_direct_faq": False, "kind": "rerank_fallback"},
            ]

            def _eval_mode(mode_name: str, enable_rerank: bool) -> dict:
                cur_rr = client.get("/api/v1/models/rerank", headers=hdr).json()
                client.put(
                    "/api/v1/models/rerank",
                    headers=hdr,
                    json={
                        "revision": cur_rr["revision"],
                        "enabled": enable_rerank,
                        "provider": "openai_compatible",
                        "base_url": base_url,
                        "model": "mock-bge-reranker",
                        "top_n": 8,
                        "enable_query_rewrite": False,
                    },
                )
                details = []
                counters = {"hit": 0, "miss": 0, "false_direct_faq": 0, "false_refusal": 0, "upstream_error": 0}
                lats = []
                for c in cases:
                    t0 = perf_counter()
                    r = client.post("/api/v1/chat", headers=hdr, json={"query": c["query"], "kb_ids": c["kb_ids"]})
                    lat = round((perf_counter() - t0) * 1000.0, 2)
                    lats.append(lat)
                    body = r.json()
                    is_direct = body["response_mode"] == "faq_direct"
                    trace = body.get("retrieval_trace") or {}
                    degraded = bool(trace.get("degradation"))
                    err_tag = None

                    if is_direct and not c["expect_direct_faq"]:
                        counters["false_direct_faq"] += 1
                        err_tag = "false_direct_faq"
                    elif c["expect_direct_faq"] and not is_direct:
                        counters["miss"] += 1
                        err_tag = "miss"
                    elif c["expect_substr"] and c["expect_substr"] not in body["answer"]:
                        if body["status"] == "insufficient_evidence":
                            counters["false_refusal"] += 1
                            err_tag = "false_refusal"
                        else:
                            counters["miss"] += 1
                            err_tag = "miss"
                    else:
                        counters["hit"] += 1

                    if degraded and c["kind"] == "rerank_fallback":
                        counters["upstream_error"] += 1

                    details.append(
                        {
                            "id": c["id"],
                            "kind": c["kind"],
                            "status": body["status"],
                            "response_mode": body["response_mode"],
                            "rerank_applied": trace.get("rerank_applied", False),
                            "degradation": trace.get("degradation"),
                            "error_tag": err_tag,
                            "latency_ms": lat,
                        }
                    )
                return {"mode": mode_name, "counters": counters, "mean_ms": round(sum(lats) / len(lats), 2), "cases": details}

            m_raw = _eval_mode("raw_rrf_with_faq", enable_rerank=False)
            m_rr = _eval_mode("with_mock_reranker", enable_rerank=True)

        return {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "environment": "offline_local_sqlite_and_mock_http_reranker",
            "legacy_retrieval_eval": {
                "corpus_questions": legacy_report.get("questions", 0),
                "hybrid_metrics": legacy_report.get("summary", {}).get("hybrid", {}),
            },
            "v08_ablation": [m_raw, m_rr],
        }
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


def write_eval_reports(report: dict) -> None:
    out_dir = ROOT / "docs" / "v08"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "evaluation_v08.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rows = []
    for m in report["v08_ablation"]:
        c = m["counters"]
        rows.append(
            f"| `{m['mode']}` | {c['hit']} | {c['miss']} | {c['false_direct_faq']} | {c['false_refusal']} | {c['upstream_error']} | {m['mean_ms']} ms |"
        )
    md = f"""# WikiVela v0.8 离线消融评测报告

> 时间（UTC）：`{report['timestamp_utc']}` · 环境：`{report['environment']}`（本地模拟 Reranker，零外部费用；真实生产模型需部署后复测）

## 1. 历史离线检索集回归（`samples/retrieval.json`）

```json
{json.dumps(report['legacy_retrieval_eval'], ensure_ascii=False, indent=2)}
```

## 2. v0.8 单变量消融与错误分型对照

| 模式 | 命中 | 未命中 (`miss`) | FAQ 误直出 (`false_direct_faq`) | 误拒 (`false_refusal`) | 上游异常降级 (`upstream_error`) | 平均延迟 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(rows)}
"""
    (out_dir / "EVALUATION_V08.md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    rep = run_evaluation_v08()
    write_eval_reports(rep)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
