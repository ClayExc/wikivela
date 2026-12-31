"""Compare fixed synthetic local API workloads across git revisions."""
import argparse
import json
import math
import os
import statistics
import tempfile
import time
from pathlib import Path


def peak_rss_bytes():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                        ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        handle = wintypes.HANDLE(ctypes.windll.kernel32.GetCurrentProcess())
        counters.cb = ctypes.sizeof(Counters)
        if not ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            raise ctypes.WinError()
        return counters.peak
    import resource
    import sys
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def measure(size, repeats, texts, queries, *, document=None):
    from fastapi.testclient import TestClient
    from backend.core.config import Settings
    from backend.main import create_app
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Settings(_env_file=None, data_dir=tmp, llm_provider="custom",
                       llm_api_key="", llm_model="", embedding_backend="ngram_cosine")
        app = create_app(cfg)
        with TestClient(app) as client:
            boot = client.post("/api/v1/auth/bootstrap", json={
                "username":"bench", "password":"fixture-only", "display_name":"Benchmark"})
            boot.raise_for_status()
            client.headers["Authorization"] = "Bearer " + boot.json()["access_token"]
            kb = client.post("/api/v1/spaces", json={"name":"测试"}).json()["kb_id"]
            body = document or "\n".join(f"## 记录 {i}\n{texts[i%len(texts)].splitlines()[-1]}" for i in range(size))
            start = time.perf_counter()
            upload = client.post(f"/api/v1/spaces/{kb}/documents/upload",
                files={"file":("bench.md", body.encode(), "text/markdown")}, data={"policy_code":"BENCH"})
            upload.raise_for_status()
            if document:
                size = upload.json()["chunk_count"]
            assert size and upload.json()["chunk_count"] == size, upload.json()["chunk_count"]
            ingest = time.perf_counter() - start
            def ask(i):
                start = time.perf_counter()
                resp = client.post("/api/v1/chat",json={"kb_ids":[kb],"query":queries[i%len(queries)]})
                elapsed = 1000*(time.perf_counter()-start)
                resp.raise_for_status()
                obj = resp.json()
                trace = obj["retrieval_trace"]
                assert trace["scoped_chunk_count"] == size
                return elapsed, trace["total_ms"], [c["line_start"] for c in obj["citations"]]
            cold = ask(0)
            rows = [ask(i) for i in range(repeats)]
            def stats(col):
                values = sorted(row[col] for row in rows)
                return [round(statistics.median(values),2),round(values[math.ceil(.95*repeats)-1],2)]
            return dict(chunks=size, requests=repeats, ingest_s=round(ingest,2), source_bytes=len(body.encode()),
                        cold_ms=round(cold[0],2), api_p50_p95_ms=stats(0),
                        retrieval_p50_p95_ms=stats(1), db_bytes=cfg.db_path.stat().st_size,
                        process_peak_bytes=peak_rss_bytes(), citations=[row[2] for row in rows])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+",type=int,default=[100,1000,5000])
    parser.add_argument("--repeats",type=int,default=100)
    parser.add_argument("--manual", type=Path, help="用本地 Markdown 手册测试自然长度段落")
    args = parser.parse_args()
    if not 1 <= args.repeats or min(args.sizes)<1:
        parser.error("参数必须为正整数")
    corpus = json.loads((Path(__file__).resolve().parents[1]/"samples/retrieval.json").read_text(encoding="utf-8-sig"))
    with tempfile.TemporaryDirectory() as isolated:
        os.environ.update(WIKIVELA_DATA_DIR=isolated, WIKIVELA_LLM_API_KEY="", WIKIVELA_LLM_MODEL="",
                          WIKIVELA_EMBEDDING_BACKEND="ngram_cosine")
        if args.manual:
            queries = ["模型配置", "检索", "知识库", "工作台", "如何导入文档", "云端服务", "如何启动后端"]
            result = measure(0, args.repeats, [], queries, document=args.manual.read_text(encoding="utf-8-sig"))
            print(json.dumps(result))
        for n in ([] if args.manual else args.sizes):
            result = measure(n, args.repeats, list(corpus["documents"].values()), [x[0] for x in corpus["questions"]])
            print(json.dumps(result),flush=True)
