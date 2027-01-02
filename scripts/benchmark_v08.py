"""WikiVela 增量检索性能基准脚本（10,750+ 片段 · 30 轮真实文档增删改写后首查 + FTS5 对照 + 20 并发稳态）。

基准测量口径：
1. 隔离临时目录入库 500 份多格式文档（10,750 片段），记录全冷首次检索耗时；
2. 进程预热后连续执行 30 轮真实文档增/改/删（10 轮新增 + 10 轮修订 + 10 轮删除），每轮立即执行首查并核验召回结果随写入真实变化；
3. 拆解版本加载、分块加载、索引构建、稀疏评分、向量评分与总耗时，输出 30 轮写后首查 p50 / p95 / p99；
4. 同步实测：跨库写入隔离（向 B 库写文档，核验 A 库无重建/无停顿）、20 并发稳态 100 次查询、端到端 HTTP 预览问答耗时、FTS5 旁路对照、入库代价与峰值内存。
"""

from __future__ import annotations

import ctypes
import io
import json
import os
import shutil
import sqlite3
import statistics
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import openpyxl
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.config import Settings
from backend.core.deps import build_container
from backend.enterprise.migrations import apply_enterprise_migrations
from backend.ingestion.document_parser import parse_document_by_format
from backend.ingestion.embeddings import encoder_id
from backend.main import create_app


def _peak_rss_mb() -> float:
    if os.name == "nt":
        import ctypes.wintypes as wt

        class PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wt.DWORD),
                ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wt.HANDLE
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(PMC), wt.DWORD]
        psapi.GetProcessMemoryInfo.restype = wt.BOOL
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return round(c.PeakWorkingSetSize / (1024 * 1024), 2)
        return 0.0
    import resource

    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2)


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1))))
    return round(s[idx], 2)


def _gen_doc(idx: int) -> tuple[str, str, bytes]:
    dept = ["研发中心", "财务部", "法务合规", "客户支持", "运维安全"][idx % 5]
    if idx % 20 == 0:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = f"台账_{idx}"
        ws.append(["编号", "部门", "指标名称", "审批阈值", "说明"])
        for row_i in range(1, 320):
            ws.append(
                [
                    f"POL-{idx:04d}-{row_i:03d}",
                    dept,
                    f"预算控制项{row_i}",
                    f"{(row_i % 9 + 1) * 500}元",
                    f"适用于{dept}第{row_i}号业务线的年度采购与差旅核销规范，需提前提交工单审批。",
                ]
            )
        buf = io.BytesIO()
        wb.save(buf)
        return f"ledger_{idx:04d}.xlsx", "xlsx", buf.getvalue()
    if idx % 10 == 0:
        lines = ["编号,部门,规则项,阈值,执行说明"]
        for row_i in range(1, 320):
            lines.append(
                f"CSV-{idx:04d}-{row_i:03d},{dept},SLA指标{row_i},{15 + (row_i % 45)}分钟,"
                f"{dept}核心系统告警响应与升级路径细则第{row_i}条。"
            )
        return f"sla_{idx:04d}.csv", "csv", "\n".join(lines).encode("utf-8")
    sections = [f"# {dept}业务制度汇编第 {idx:04d} 号\n\n生效日期：2026-01-{(idx % 28) + 1:02d}\n"]
    for sec in range(1, 22):
        sections.append(
            f"## 第 {sec} 条 {dept}操作规范 {idx}-{sec}\n\n"
            f"本条款规定{dept}在执行第 {sec} 类高优先级任务（编号 RULE-{idx:04d}-{sec:02d}）时，"
            f"须满足响应时限不超过 {10 + (sec % 30)} 分钟，单笔限额为 {(sec + 1) * 300} 元，"
            f"并由直属负责人与安全合规接口人完成双人复核与日志留痕。\n"
        )
    return f"policy_{idx:04d}.md", "md", "\n".join(sections).encode("utf-8")


def _ingest_one(container, admin, kb_id: str, policy_code: str, fname: str, fmt: str, raw: bytes, supersede: bool = False) -> tuple[str, str, int, float]:
    t0 = perf_counter()
    parsed = parse_document_by_format(
        raw, filename=fname, file_format=fmt, overrides={"policy_code": policy_code}, fallback_policy_code=policy_code
    )
    vectors = container.embedder.embed_texts([c.content for c in parsed.chunks])
    doc_id = container.doc_repo.upsert_document(
        kb_id=kb_id,
        policy_code=policy_code,
        title=parsed.metadata.title,
        category=parsed.metadata.category,
        date_basis=parsed.metadata.date_basis,
        tags=[fmt, "v08_bench"],
        has_explicit_policy_code=True,
        summary=parsed.metadata.summary,
    )
    version_id = f"ver_{uuid.uuid4().hex[:12]}"
    job_id, attempt_token = container.doc_repo.create_version_and_job(
        version_id=version_id,
        doc_id=doc_id,
        kb_id=kb_id,
        version_label="v2.0" if supersede else "v1.0",
        filename=fname,
        file_format=fmt,
        file_size=len(raw),
        content_sha256=f"sha_{uuid.uuid4().hex[:12]}",
        save_path=str(container.settings.upload_path / fname),
        effective_from=None,
        effective_to=None,
        uploaded_by=admin.user_id,
        is_active=True,
        location_unit=parsed.metadata.location_unit,
        source_origin="benchmark",
    )
    chunk_payloads = [
        {
            "chunk_id": c.chunk_id,
            "chunk_index": c.chunk_index,
            "clause_code": c.clause_code,
            "section_path": c.section_path,
            "heading": c.heading,
            "content": c.content,
            "parent_content": c.parent_content,
            "line_start": c.line_start,
            "line_end": c.line_end,
            "page_number": c.page_number,
            "paragraph_start": c.paragraph_start,
            "paragraph_end": c.paragraph_end,
            "vector": vec,
            "embedding_backend": encoder_id(container.embedder),
        }
        for c, vec in zip(parsed.chunks, vectors, strict=True)
    ]
    container.doc_repo.complete_version_atomic(
        version_id=version_id,
        doc_id=doc_id,
        kb_id=kb_id,
        job_id=job_id,
        policy_code=policy_code,
        title=parsed.metadata.title,
        category=parsed.metadata.category,
        date_basis=parsed.metadata.date_basis,
        version_label="v2.0" if supersede else "v1.0",
        effective_from=None,
        effective_to=None,
        chunks=chunk_payloads,
        rules=[],
        attempt_token=attempt_token,
        location_unit=parsed.metadata.location_unit,
        summary=parsed.metadata.summary,
        has_explicit_policy_code=True,
        supersede_previous=supersede,
    )
    return doc_id, version_id, len(chunk_payloads), round((perf_counter() - t0) * 1000.0, 2)


def _timed_retrieve(container, kb_id: str, query: str, sparse_backend: str = "incremental") -> dict:
    t0 = perf_counter()
    versions = container.doc_repo.list_versions_for_kbs([kb_id])
    vids = [v["version_id"] for v in versions if v["index_status"] == "ready"]
    t_ver = (perf_counter() - t0) * 1000.0

    t1 = perf_counter()
    scoped = container.doc_repo.get_chunks_by_version_ids(vids)
    t_chunks = (perf_counter() - t1) * 1000.0

    fts_ids = None
    t_fts = 0.0
    if sparse_backend == "fts5":
        from backend.retrieval.hybrid_retriever import tokenize_for_bm25

        tf0 = perf_counter()
        fts_ids = container.doc_repo.search_fts5_chunk_ids(
            tokenize_for_bm25(query), vids, limit=80
        )
        t_fts = (perf_counter() - tf0) * 1000.0

    trace = container.retriever.retrieve(
        query=query,
        scoped_chunks=scoped,
        sparse_backend=sparse_backend,
        fts5_candidate_ids=fts_ids,
    )
    total_ms = (perf_counter() - t0) * 1000.0
    return {
        "ver_load_ms": round(t_ver, 2),
        "chunk_load_ms": round(t_chunks, 2),
        "fts_query_ms": round(t_fts, 2),
        "index_build_ms": trace.index_build_ms,
        "bm25_ms": trace.bm25_ms,
        "dense_ms": trace.dense_ms,
        "total_ms": round(total_ms, 2),
        "reused_versions": trace.reused_version_count,
        "rebuilt_versions": trace.rebuilt_version_count,
        "scoped_chunks": trace.scoped_chunk_count,
        "top_chunks": [
            {"chunk_id": s.chunk.chunk_id, "policy_code": s.chunk.policy_code, "content": s.chunk.content}
            for s in trace.selected
        ],
    }


def run_benchmark_v08() -> dict:
    bench_root = Path(tempfile.mkdtemp(prefix="wikivela_v08_bench_"))
    try:
        settings = Settings(data_dir=str(bench_root / "data"), embedding_backend="ngram_cosine")
        app = create_app(settings)
        container = app.state.container
        apply_enterprise_migrations(container.db)

        _, _, admin = container.auth_service.bootstrap_admin(
            username="bench_admin",
            password="BenchPassword#8",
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

        # 3. 30 轮真实文档增/改/删写后首查（10 新增 + 10 修订 + 10 删除，逐轮核验结果变化）
        rounds: list[dict] = []
        created_docs: list[tuple[str, str, str]] = []  # (doc_id, policy_code, marker_token)
        ingest_single_ms_list: list[float] = []

        # 3a: 10 轮新增
        for i in range(10):
            marker = f"V08ADD{i:02d}X"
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
            rounds.append({"round": i + 1, "op": "add", "write_ms": w_ms, "verified": verified, **{k: v for k, v in r.items() if k != "top_chunks"}})

        # 3b: 10 轮原地修订（supersede=True）
        for i in range(10):
            doc_id, pcode, old_marker = created_docs[i]
            new_marker = f"V08REV{i:02d}Y"
            raw = (
                f"# 增量修订规范 {i} v2\n\n## 第 1 条 {new_marker}\n\n"
                f"本修订版将原条款替换为 {new_marker}，最新审批上限调整为 {1500 + i * 20} 元。\n"
            ).encode("utf-8")
            _, _, _, w_ms = _ingest_one(container, admin, kb_a, pcode, f"mut_rev_{i}.md", "md", raw, supersede=True)
            ingest_single_ms_list.append(w_ms)
            r = _timed_retrieve(container, kb_a, f"{new_marker} 审批上限")
            verified = any(new_marker in c["content"] for c in r["top_chunks"])
            created_docs[i] = (doc_id, pcode, new_marker)
            rounds.append({"round": 11 + i, "op": "update", "write_ms": w_ms, "verified": verified, **{k: v for k, v in r.items() if k != "top_chunks"}})

        # 3c: 10 轮删除
        for i in range(10):
            doc_id, pcode, cur_marker = created_docs[i]
            td0 = perf_counter()
            container.doc_repo.delete_document(doc_id)
            del_ms = round((perf_counter() - td0) * 1000.0, 2)
            r = _timed_retrieve(container, kb_a, f"{cur_marker} 审批上限")
            verified = all(cur_marker not in c["content"] for c in r["top_chunks"])
            rounds.append({"round": 21 + i, "op": "delete", "write_ms": del_ms, "verified": verified, **{k: v for k, v in r.items() if k != "top_chunks"}})

        # 4. 跨库写入隔离验证：向 KB B 写入文档后立刻查 KB A，KB A 应 0 版本重建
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

        # 5. 稳态 20 并发 100 次查询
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
                json={"username": "bench_admin", "password": "BenchPassword#8"},
            ).json()["access_token"]
            hdr = {"Authorization": f"Bearer {tok}"}
            for qi in range(10):
                te0 = perf_counter()
                resp = client.post("/api/v1/chat", headers=hdr, json={"query": q_list[qi % len(q_list)], "kb_ids": [kb_a]})
                assert resp.status_code == 200, resp.text
                e2e_lats.append(round((perf_counter() - te0) * 1000.0, 2))

        # 7. FTS5 旁路对照（回填 FTS5 后对比同查询耗时与 Top-5 重合度）
        fts_sync_t0 = perf_counter()
        fts_rows = container.doc_repo.sync_fts5_for_versions(None)
        fts_backfill_ms = round((perf_counter() - fts_sync_t0) * 1000.0, 2)
        fts_res = _timed_retrieve(container, kb_a, "RULE-0001-01 响应时限", sparse_backend="fts5")
        inc_ids = {c["chunk_id"] for c in warm_res["top_chunks"]}
        fts_ids = {c["chunk_id"] for c in fts_res["top_chunks"]}
        fts_overlap = len(inc_ids & fts_ids)

        round_totals = [r["total_ms"] for r in rounds]
        all_verified = all(r["verified"] for r in rounds)

        return {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "doc_count": 500,
            "total_chunks": total_chunks,
            "ingest_500_seconds": ingest_sec,
            "ingest_single_doc_mean_ms": round(statistics.mean(ingest_single_ms_list), 2),
            "sqlite_db_size_mb": db_size_mb,
            "cold_first_query": {k: v for k, v in cold_res.items() if k != "top_chunks"},
            "warm_second_query": {k: v for k, v in warm_res.items() if k != "top_chunks"},
            "write_then_first_query_30_rounds": {
                "rounds_count": len(rounds),
                "all_mutations_verified_in_results": all_verified,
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
            },
            "e2e_http_chat_preview_10_queries": {
                "p50_ms": _pct(e2e_lats, 50),
                "p95_ms": _pct(e2e_lats, 95),
                "mean_ms": round(statistics.mean(e2e_lats), 2),
            },
            "fts5_comparison": {
                "has_fts5": container.doc_repo.has_fts5,
                "backfilled_rows": fts_rows,
                "backfill_ms": fts_backfill_ms,
                "fts5_query_total_ms": fts_res["total_ms"],
                "fts5_query_sql_ms": fts_res["fts_query_ms"],
                "top5_overlap_with_incremental": fts_overlap,
            },
            "peak_rss_mb": _peak_rss_mb(),
        }
    finally:
        shutil.rmtree(bench_root, ignore_errors=True)


def write_reports(data: dict) -> None:
    out_dir = ROOT / "docs" / "v08"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "benchmark_v08.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    w = data["write_then_first_query_30_rounds"]
    c20 = data["steady_20_concurrency_100_queries"]
    e2e = data["e2e_http_chat_preview_10_queries"]
    fts = data["fts5_comparison"]
    xkb = data["cross_kb_isolation"]
    md = f"""# WikiVela v0.8 增量检索 30 轮写后首查基准报告

> 实测时间（UTC）：`{data['timestamp_utc']}` · 规模：**{data['doc_count']} 份文档 / {data['total_chunks']} 片段** · SQLite 体积：**{data['sqlite_db_size_mb']} MB** · 峰值内存：**{data['peak_rss_mb']} MB**

## 1. 核心验收：30 轮真实文档增/改/删写后首查（目标 p95 ≤ 300 ms）

| 指标 | 实测结果 |
| --- | --- |
| 轮次与真实性校验 | 30 轮（10 新增 + 10 原地修订 + 10 删除），全部 30 轮召回变化核验：**{w['all_mutations_verified_in_results']}** |
| 写后首查 P50 / **P95** / P99 | **{w['p50_ms']} ms** / **{w['p95_ms']} ms** / **{w['p99_ms']} ms**（最大 {w['max_ms']} ms） |
| 300 ms p95 挑战目标达成 | **{"PASS" if w['target_300ms_met'] else "MISS"}** |
| 阶段耗时均值拆解 | 版本加载 {w['mean_ver_load_ms']} ms · 分块加载 {w['mean_chunk_load_ms']} ms · 增量索引构建 {w['mean_index_build_ms']} ms · BM25 评分 {w['mean_bm25_ms']} ms · 向量评分 {w['mean_dense_ms']} ms |
| 跨库写入隔离（向 B 库写入后查 A 库） | A 库重建版本数 **{xkb['kb_a_rebuilt_versions_after_kb_b_write']}** · 复用版本数 **{xkb['kb_a_reused_versions']}** · 总耗时 **{xkb['kb_a_total_ms']} ms** |

## 2. 全冷启动、稳态 20 并发、端到端 HTTP 预览与入库代价

| 场景 | 实测结果 |
| --- | --- |
| 500 份基础文档入库耗时 / 单份增改入库均值 | **{data['ingest_500_seconds']} s** / **{data['ingest_single_doc_mean_ms']} ms** |
| 全冷首次查询（500 版本全部冷建） | **{data['cold_first_query']['total_ms']} ms**（分块加载 {data['cold_first_query']['chunk_load_ms']} ms + 索引构建 {data['cold_first_query']['index_build_ms']} ms） |
| 预热后稳态单查 | **{data['warm_second_query']['total_ms']} ms** |
| 稳态 20 并发 × 100 次查询 | **{c20['qps']} QPS** · P50 **{c20['p50_ms']} ms** · P95 **{c20['p95_ms']} ms** · P99 **{c20['p99_ms']} ms** |
| 端到端 `/api/v1/chat` 预览请求（10 次） | P50 **{e2e['p50_ms']} ms** · P95 **{e2e['p95_ms']} ms** · 均值 **{e2e['mean_ms']} ms** |

## 3. FTS5 旁路对照（`WIKIVELA_SPARSE_BACKEND=fts5`）

| 指标 | 实测结果 |
| --- | --- |
| SQLite FTS5 可用性 / 回填行数与耗时 | `{fts['has_fts5']}` · {fts['backfilled_rows']} 行 / {fts['backfill_ms']} ms |
| FTS5 旁路查询总耗时（其中 FTS SQL 耗时） | **{fts['fts5_query_total_ms']} ms**（SQL {fts['fts5_query_sql_ms']} ms） |
| 与默认增量 BM25Plus Top-5 重合度 | **{fts['top5_overlap_with_incremental']} / 5** |
"""
    (out_dir / "BENCHMARK_V08.md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    result = run_benchmark_v08()
    write_reports(result)
    summary = {k: v for k, v in result.items() if k != "write_then_first_query_30_rounds"}
    summary["write_then_first_query_30_rounds"] = {
        k: v for k, v in result["write_then_first_query_30_rounds"].items() if k != "rounds"
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
