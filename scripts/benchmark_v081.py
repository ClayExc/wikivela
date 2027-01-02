"""WikiVela v0.8.1 增量检索性能基准脚本（A1 协议：3 组独立运行 + 修改前后同口径对照）。

严格遵循 A1 性能测量协议：
- 复用 scripts/benchmark_v08.py 的同一语料生成规则、向量后端（ngram_cosine）与查询集；
- 500 份文档 / 10,750 初始片段，预热后执行 30 轮真实增/改/删（10 新增 + 10 修订 + 10 删除），
  其中修订同时核验新内容命中且旧内容消失，删除核验已删内容消失；
- 同步测跨库写入隔离、全冷首查、稳态单查、20 并发 100 次查询、HTTP 预览、入库耗时与峰值内存；
- 独立运行 3 组，完整保留各组结果与原始轮次样本，输出至 docs/v081/（不覆盖历史 docs/v08/）。
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import statistics
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import numpy as np
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.config import Settings
from backend.enterprise.migrations import apply_enterprise_migrations
from backend.main import create_app
from scripts.benchmark_v08 import _gen_doc, _ingest_one, _pct, _peak_rss_mb, _timed_retrieve


def run_single_trial(trial_idx: int) -> dict:
    bench_root = Path(tempfile.mkdtemp(prefix=f"wikivela_v081_bench_t{trial_idx}_"))
    try:
        settings = Settings(data_dir=str(bench_root / "data"), embedding_backend="ngram_cosine")
        app = create_app(settings)
        container = app.state.container
        apply_enterprise_migrations(container.db)

        _, _, admin = container.auth_service.bootstrap_admin(
            username="bench_admin",
            password="BenchPassword#81",
            display_name="压测管理员",
            department="平台部",
        )
        kb_a = container.space_service.create_space(
            actor=admin, name="主压测库A", description="10k 增量压测库", visibility="restricted"
        )["kb_id"]
        kb_b = container.space_service.create_space(
            actor=admin, name="隔离对比库B", description="跨库写入隔离验证", visibility="restricted"
        )["kb_id"]

        # 1. 入库 500 份基础文档（10,750 分块）
        t_ing = perf_counter()
        total_chunks = 0
        for idx in range(500):
            fname, fmt, raw = _gen_doc(idx)
            _, _, n_ch, _ = _ingest_one(container, admin, kb_a, f"BENCH-{idx:04d}", fname, fmt, raw)
            total_chunks += n_ch
        ingest_sec = round(perf_counter() - t_ing, 2)
        db_size_mb = round(settings.db_path.stat().st_size / (1024 * 1024), 2)

        # 2. 全冷首次查询 & 预热再查
        cold_res = _timed_retrieve(container, kb_a, "RULE-0001-01 响应时限")
        warm_res = _timed_retrieve(container, kb_a, "RULE-0001-01 响应时限")

        # 3. 30 轮真实文档增/改/删写后首查
        rounds: list[dict] = []
        created_docs: list[tuple[str, str, str]] = []
        ingest_single_ms_list: list[float] = []

        for i in range(10):
            marker = f"V081ADD{i:02d}X"
            pcode = f"MUT-{i:03d}"
            raw = (
                f"# 增量新增规范 {i}\n\n## 第 1 条 {marker}\n\n"
                f"本规范定义专属工单代码 {marker} 的应急审批上限为 {880 + i * 10} 元，须在 12 分钟内响应。\n"
            ).encode("utf-8")
            doc_id, _, _, w_ms = _ingest_one(container, admin, kb_a, pcode, f"mut_add_{i}.md", "md", raw)
            ingest_single_ms_list.append(w_ms)
            created_docs.append((doc_id, pcode, marker))
            r = _timed_retrieve(container, kb_a, f"{marker} 审批上限")
            verified = any(marker in c["content"] for c in r["top_chunks"])
            rounds.append(
                {
                    "round": i + 1,
                    "op": "add",
                    "write_ms": w_ms,
                    "verified": verified,
                    **{k: v for k, v in r.items() if k != "top_chunks"},
                }
            )

        for i in range(10):
            doc_id, pcode, old_marker = created_docs[i]
            new_marker = f"V081REV{i:02d}Y"
            raw = (
                f"# 增量修订规范 {i} v2\n\n## 第 1 条 {new_marker}\n\n"
                f"本修订版将原条款替换为 {new_marker}，最新审批上限调整为 {1500 + i * 20} 元。\n"
            ).encode("utf-8")
            _, _, _, w_ms = _ingest_one(container, admin, kb_a, pcode, f"mut_rev_{i}.md", "md", raw, supersede=True)
            ingest_single_ms_list.append(w_ms)
            r_new = _timed_retrieve(container, kb_a, f"{new_marker} 审批上限")
            # 额外确认旧版本标记彻底消失（不计入首查耗时）
            r_old = _timed_retrieve(container, kb_a, f"{old_marker} 审批上限")
            old_gone = all(old_marker not in c["content"] for c in r_old["top_chunks"])
            verified = any(new_marker in c["content"] for c in r_new["top_chunks"]) and old_gone
            created_docs[i] = (doc_id, pcode, new_marker)
            rounds.append(
                {
                    "round": 11 + i,
                    "op": "update",
                    "write_ms": w_ms,
                    "verified": verified,
                    "old_content_gone": old_gone,
                    **{k: v for k, v in r_new.items() if k != "top_chunks"},
                }
            )

        for i in range(10):
            doc_id, pcode, cur_marker = created_docs[i]
            td0 = perf_counter()
            container.doc_repo.delete_document(doc_id)
            del_ms = round((perf_counter() - td0) * 1000.0, 2)
            r = _timed_retrieve(container, kb_a, f"{cur_marker} 审批上限")
            verified = all(cur_marker not in c["content"] for c in r["top_chunks"])
            rounds.append(
                {
                    "round": 21 + i,
                    "op": "delete",
                    "write_ms": del_ms,
                    "verified": verified,
                    **{k: v for k, v in r.items() if k != "top_chunks"},
                }
            )

        # 4. 跨库写入隔离验证
        _ingest_one(
            container,
            admin,
            kb_b,
            "KBB-001",
            "kbb.md",
            "md",
            "# 隔离库B文档\n\n## alpha\n\n".encode("utf-8") + ("alpha 专项条款。\n" * 12).encode("utf-8"),
        )
        cross_kb_a = _timed_retrieve(container, kb_a, "RULE-0001-01 响应时限")
        # 再查一次稳态单查（此时应已触发延迟合并视图）
        steady_single = _timed_retrieve(container, kb_a, "RULE-0001-01 响应时限")

        # 5. 稳态 20 并发 × 100 次查询
        q_list = [
            "研发中心 响应时限 双人复核 限额",
            "财务部 年度采购 差旅核销 审批阈值",
            "法务合规 跨部门调拨 24小时 回收权限",
            "运维安全 核心系统 告警响应 SLA指标",
            "客户支持 RULE-0120-05 操作规范",
        ]
        t_c0 = perf_counter()
        conc_lats: list[float] = []
        with ThreadPoolExecutor(max_workers=20) as pool:
            for res in pool.map(lambda qi: _timed_retrieve(container, kb_a, q_list[qi % len(q_list)]), range(100)):
                conc_lats.append(res["total_ms"])
        conc_qps = round(100.0 / max(0.001, perf_counter() - t_c0), 2)

        # 6. 端到端完整 HTTP 预览请求（/api/v1/chat）
        e2e_lats: list[float] = []
        with TestClient(app) as client:
            tok = client.post(
                "/api/v1/auth/login",
                json={"username": "bench_admin", "password": "BenchPassword#81"},
            ).json()["access_token"]
            hdr = {"Authorization": f"Bearer {tok}"}
            for qi in range(10):
                te0 = perf_counter()
                resp = client.post("/api/v1/chat", headers=hdr, json={"query": q_list[qi % len(q_list)], "kb_ids": [kb_a]})
                assert resp.status_code == 200, resp.text
                e2e_lats.append(round((perf_counter() - te0) * 1000.0, 2))

        round_totals = [r["total_ms"] for r in rounds]
        return {
            "trial": trial_idx,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "doc_count": 500,
            "total_chunks": total_chunks,
            "ingest_500_seconds": ingest_sec,
            "ingest_single_doc_mean_ms": round(statistics.mean(ingest_single_ms_list), 2),
            "sqlite_db_size_mb": db_size_mb,
            "cold_first_query": {k: v for k, v in cold_res.items() if k != "top_chunks"},
            "warm_second_query": {k: v for k, v in warm_res.items() if k != "top_chunks"},
            "steady_single_query": {k: v for k, v in steady_single.items() if k != "top_chunks"},
            "write_then_first_query_30_rounds": {
                "rounds_count": len(rounds),
                "all_mutations_verified_in_results": all(r["verified"] for r in rounds),
                "p50_ms": _pct(round_totals, 50),
                "p95_ms": _pct(round_totals, 95),
                "p99_ms": _pct(round_totals, 99),
                "mean_ms": round(statistics.mean(round_totals), 2),
                "max_ms": round(max(round_totals), 2),
                "mean_ver_load_ms": round(statistics.mean(r["ver_load_ms"] for r in rounds), 2),
                "mean_chunk_load_ms": round(statistics.mean(r["chunk_load_ms"] for r in rounds), 2),
                "mean_index_build_ms": round(statistics.mean(r["index_build_ms"] for r in rounds), 2),
                "mean_bm25_ms": round(statistics.mean(r["bm25_ms"] for r in rounds), 2),
                "mean_dense_ms": round(statistics.mean(r["dense_ms"] for r in rounds), 2),
                "target_300ms_met": _pct(round_totals, 95) <= 300.0,
                "challenge_70ms_met": _pct(round_totals, 95) < 70.0,
                "rounds": rounds,
            },
            "cross_kb_isolation": {
                "kb_a_rebuilt_versions_after_kb_b_write": cross_kb_a["rebuilt_versions"],
                "kb_a_reused_versions": cross_kb_a["reused_versions"],
                "kb_a_total_ms": cross_kb_a["total_ms"],
            },
            "steady_20_concurrency_100_queries": {
                "qps": conc_qps,
                "p50_ms": _pct(conc_lats, 50),
                "p95_ms": _pct(conc_lats, 95),
                "p99_ms": _pct(conc_lats, 99),
                "challenge_20qps_met": conc_qps >= 20.0,
            },
            "e2e_http_chat_preview_10_queries": {
                "p50_ms": _pct(e2e_lats, 50),
                "p95_ms": _pct(e2e_lats, 95),
                "mean_ms": round(statistics.mean(e2e_lats), 2),
            },
            "peak_rss_mb": _peak_rss_mb(),
        }
    finally:
        shutil.rmtree(bench_root, ignore_errors=True)


def run_all(num_trials: int = 3) -> dict:
    trials = [run_single_trial(i + 1) for i in range(num_trials)]
    baseline_path = ROOT / "docs" / "v081" / "baseline_v08_before_a1.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else None
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "embedding_backend": "ngram_cosine",
            "concurrency_workers": 20,
            "num_trials": num_trials,
        },
        "baseline_before_a1": (
            {
                "cold_ms": baseline["cold_first_query"]["total_ms"],
                "warm_ms": baseline["warm_second_query"]["total_ms"],
                "w30_p50_ms": baseline["write_then_first_query_30_rounds"]["p50_ms"],
                "w30_p95_ms": baseline["write_then_first_query_30_rounds"]["p95_ms"],
                "c20_qps": baseline["steady_20_concurrency_100_queries"]["qps"],
                "c20_p95_ms": baseline["steady_20_concurrency_100_queries"]["p95_ms"],
                "peak_rss_mb": baseline["peak_rss_mb"],
            }
            if baseline
            else None
        ),
        "trials": trials,
        "aggregate": {
            "all_trials_30_of_30_verified": all(
                t["write_then_first_query_30_rounds"]["all_mutations_verified_in_results"]
                for t in trials
            ),
            "median_w30_p50_ms": round(statistics.median(t["write_then_first_query_30_rounds"]["p50_ms"] for t in trials), 2),
            "median_w30_p95_ms": round(statistics.median(t["write_then_first_query_30_rounds"]["p95_ms"] for t in trials), 2),
            "median_c20_qps": round(statistics.median(t["steady_20_concurrency_100_queries"]["qps"] for t in trials), 2),
            "median_c20_p95_ms": round(statistics.median(t["steady_20_concurrency_100_queries"]["p95_ms"] for t in trials), 2),
            "median_steady_single_ms": round(statistics.median(t["steady_single_query"]["total_ms"] for t in trials), 2),
            "median_e2e_http_p95_ms": round(statistics.median(t["e2e_http_chat_preview_10_queries"]["p95_ms"] for t in trials), 2),
            "max_peak_rss_mb": max(t["peak_rss_mb"] for t in trials),
        },
    }
    return report


def write_reports(report: dict) -> None:
    out_dir = ROOT / "docs" / "v081"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "benchmark_v081.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    env = report["environment"]
    agg = report["aggregate"]
    base = report["baseline_before_a1"]
    rows_md = []
    for t in report["trials"]:
        w = t["write_then_first_query_30_rounds"]
        c = t["steady_20_concurrency_100_queries"]
        e = t["e2e_http_chat_preview_10_queries"]
        x = t["cross_kb_isolation"]
        rows_md.append(
            f"| 第 {t['trial']} 组 | {w['all_mutations_verified_in_results']} | "
            f"{w['p50_ms']} / **{w['p95_ms']}** / {w['p99_ms']} ms | "
            f"{t['steady_single_query']['total_ms']} ms | "
            f"**{c['qps']} QPS** (P95 {c['p95_ms']} ms) | "
            f"{x['kb_a_rebuilt_versions_after_kb_b_write']} | "
            f"{e['p95_ms']} ms | {t['peak_rss_mb']} MB |"
        )
    base_line = (
        f"- **修改前同机独占基线**（`docs/v081/baseline_v08_before_a1.json`）：写后首查 P50 `{base['w30_p50_ms']} ms` / P95 `{base['w30_p95_ms']} ms`，20 并发 **`{base['c20_qps']} QPS`**（P95 `{base['c20_p95_ms']} ms`），峰值内存 `{base['peak_rss_mb']} MB`。"
        if base
        else "- 未找到修改前基线文件。"
    )
    md = f"""# WikiVela v0.8.1 A1 增量检索与并发矩阵优化基准报告（3 组独立运行）

> 生成时间（UTC）：`{report['generated_at_utc']}` · Python `{env['python']}` · NumPy `{env['numpy']}` · 平台 `{env['platform']}` · CPU 核数 `{env['cpu_count']}` · 向量后端 `{env['embedding_backend']}` · 规模：500 文档 / 10,750 初始片段

## 1. 修改前后同口径对照（独占负载）

{base_line}
- **A1 优化后 3 组中位数**：
  - 30 轮增删改写后首查：30/30 变更与旧版消失全部核验通过 = **{agg['all_trials_30_of_30_verified']}**，P50 **`{agg['median_w30_p50_ms']} ms`** / P95 **`{agg['median_w30_p95_ms']} ms`**（业务线 ≤ 300 ms，挑战值 < 70 ms）
  - 预热稳态单查中位数：**`{agg['median_steady_single_ms']} ms`**
  - 20 并发 × 100 次查询中位数：**`{agg['median_c20_qps']} QPS`**（P95 **`{agg['median_c20_p95_ms']} ms`**，挑战值 ≥ 20 QPS）
  - 端到端 `/api/v1/chat` 检索预览 P95 中位数：**`{agg['median_e2e_http_p95_ms']} ms`**（纯检索预览，不含外部 LLM 生成耗时）
  - 峰值内存上限：**`{agg['max_peak_rss_mb']} MB`**

## 2. 3 组独立运行明细

| 组别 | 30/30 变更+旧版消失核验 | 写后首查 P50 / P95 / P99 | 稳态单查 | 20 并发 × 100 查询 | 跨库 B 写后 A 重建版本 | HTTP 预览 P95 | 峰值内存 |
| --- | --- | --- | --- | --- | --- | --- | --- |
{chr(10).join(rows_md)}

## 3. 实现取舍说明

- 按 `version_id` 复用只读倒排块与向量小矩阵，查询时单次加锁批量查表并利用预分组序列消除万级分块重复分组；
- 仅在精确授权版本集合、版本块对象身份与向量空间完全一致且重复命中时，以单飞方式延迟合并为连续 `float32` BLAS 矩阵视图（硬上限 8 份视图 / 160 MB），并懒缓存单次词项倒排，兼得写后首查零大矩阵拷贝与 20 并发释放 GIL 的高吞吐。
"""
    (out_dir / "BENCHMARK_V081.md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    rep = run_all(num_trials=n)
    write_reports(rep)
    print(json.dumps({"baseline": rep["baseline_before_a1"], "aggregate": rep["aggregate"]}, ensure_ascii=False, indent=2))
