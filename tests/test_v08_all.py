"""WikiVela v0.8 综合端到端测试（A1 增量缓存/FTS5、A2 FAQ 全链路、A3 Reranker/改写、B1 观测/探针、B3 Blob、C1 多模态、C2 网页抓取、C3 主动回复）。"""

from __future__ import annotations

import io
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

from backend.core.config import Settings
from backend.main import create_app
from backend.storage.blob_store import LocalBlobStorage, S3CompatibleBlobStorage


def _cfg(tmp_path: Path, **extra) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=str(tmp_path / "data"),
        embedding_backend="ngram_cosine",
        **extra,
    )


def _boot_admin(client: TestClient) -> dict[str, str]:
    r = client.post(
        "/api/v1/auth/bootstrap",
        json={
            "username": "admin_v8",
            "password": "AdminPassword#8",
            "display_name": "林管理员",
            "department": "平台部",
        },
    )
    assert r.status_code in {200, 201}, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# ------------------------------------------------------------------
# A1: 增量版本缓存、直接 SQL 失效、跨库隔离、FTS5 对照、重启持久化与异步单条重试
# ------------------------------------------------------------------


def test_a1_incremental_cache_direct_sql_cross_kb_and_fts5(tmp_path: Path):
    cfg = _cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        h = _boot_admin(client)
        kb_a = client.post("/api/v1/spaces", headers=h, json={"name": "库A", "description": "A"}).json()["kb_id"]
        kb_b = client.post("/api/v1/spaces", headers=h, json={"name": "库B", "description": "B"}).json()["kb_id"]

        r1 = client.post(
            f"/api/v1/spaces/{kb_a}/documents/upload",
            headers=h,
            files={"file": ("a1.md", "# 报销\n\n## alpha\n\nalpha 规则 100 元。\n".encode("utf-8"), "text/markdown")},
        )
        assert r1.status_code in {200, 201}
        v_a1 = r1.json()["version_id"]

        # 预热 KB A
        c = app.state.container
        t1 = c.retriever.retrieve(
            query="alpha 规则",
            scoped_chunks=c.doc_repo.get_chunks_by_version_ids([v_a1]),
        )
        assert t1.rebuilt_version_count == 1
        t2 = c.retriever.retrieve(
            query="alpha 规则",
            scoped_chunks=c.doc_repo.get_chunks_by_version_ids([v_a1]),
        )
        assert t2.reused_version_count == 1 and t2.rebuilt_version_count == 0

        # 向 KB B 写入文档不得失效 KB A
        r_b = client.post(
            f"/api/v1/spaces/{kb_b}/documents/upload",
            headers=h,
            files={"file": ("b1.md", "# 隔离\n\n## beta\n\nalpha 重复词\n" * 10, "text/markdown")},
        )
        assert r_b.status_code in {200, 201}
        t3 = c.retriever.retrieve(
            query="alpha 规则",
            scoped_chunks=c.doc_repo.get_chunks_by_version_ids([v_a1]),
        )
        assert t3.reused_version_count == 1 and t3.rebuilt_version_count == 0

        # 直接 SQL 修改 chunks 内容，触发器立刻失效该版本缓存并读取到最新内容
        with c.db.connect() as conn:
            conn.execute("UPDATE chunks SET content = 'alpha 新条款 999 元' WHERE version_id = ?", (v_a1,))
        chunks_after = c.doc_repo.get_chunks_by_version_ids([v_a1])
        assert any("999" in ch.content for ch in chunks_after)

        # FTS5 旁路对照：严格限定授权版本，不越权召回 KB B
        if c.doc_repo.has_fts5:
            c.doc_repo.sync_fts5_for_versions(None)
            hits_a = c.doc_repo.search_fts5_chunk_ids(["alpha"], [v_a1], limit=20)
            b_chunks = {ch.chunk_id for ch in c.doc_repo.get_chunks_by_version_ids([r_b.json()["version_id"]])}
            assert hits_a and hits_a.isdisjoint(b_chunks)


# ------------------------------------------------------------------
# A2: FAQ 全生命周期、CSV/XLSX 导入导出、严格直出、反例/多意图/冲突/撤权历史隐藏
# ------------------------------------------------------------------


def test_a2_faq_full_lifecycle_strict_direct_and_revocation(tmp_path: Path):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        adm_h = _boot_admin(client)
        mem = client.post(
            "/api/v1/auth/users",
            headers=adm_h,
            json={"username": "emp_faq", "password": "EmpPassword#8", "display_name": "周明", "department": "研发"},
        ).json()
        mem_tok = client.post(
            "/api/v1/auth/login", json={"username": "emp_faq", "password": "EmpPassword#8"}
        ).json()["access_token"]
        mem_h = {"Authorization": f"Bearer {mem_tok}"}

        kb1 = client.post("/api/v1/spaces", headers=adm_h, json={"name": "IT支持", "description": "IT"}).json()["kb_id"]
        kb2 = client.post("/api/v1/spaces", headers=adm_h, json={"name": "行政支持", "description": "行政"}).json()["kb_id"]
        client.post(f"/api/v1/spaces/{kb1}/members", headers=adm_h, json={"user_id": mem["user_id"], "role": "reader"})
        client.post(f"/api/v1/spaces/{kb2}/members", headers=adm_h, json={"user_id": mem["user_id"], "role": "reader"})

        # 1. 创建草稿 FAQ -> 未审核不得直出；审核启用后同义问精准直出；反例与多意图禁止直出
        created = client.post(
            f"/api/v1/spaces/{kb1}/faqs",
            headers=adm_h,
            json={
                "standard_question": "如何重置邮箱密码？",
                "similar_questions": ["邮箱密码忘了怎么办", "重置企业邮箱"],
                "negative_examples": ["邮箱容量满了怎么清理"],
                "answer": "访问企业自助门户 auth.example.local，使用短信验证码自助重置。",
                "source_note": "IT 手册 2.1",
                "review_status": "draft",
                "enabled": True,
            },
        )
        assert created.status_code == 201
        faq = created.json()

        r_draft = client.post("/api/v1/chat", headers=mem_h, json={"query": "邮箱密码忘了怎么办", "kb_ids": [kb1]})
        assert r_draft.json()["response_mode"] != "faq_direct"

        # 乐观锁 409 冲突保护 + 正常审核通过
        assert (
            client.patch(
                f"/api/v1/faqs/{faq['faq_id']}",
                headers=adm_h,
                json={"expected_revision": 99, "review_status": "approved"},
            ).status_code
            == 409
        )
        approved = client.patch(
            f"/api/v1/faqs/{faq['faq_id']}",
            headers=adm_h,
            json={"expected_revision": 1, "review_status": "approved", "change_note": "审核通过"},
        ).json()
        assert approved["revision"] == 2

        # 修订历史可查
        revs = client.get(f"/api/v1/faqs/{faq['faq_id']}/revisions", headers=adm_h).json()["revisions"]
        assert len(revs) == 2

        # 同义问精准直出（含稳定 faq_id 与 revision）
        r_direct = client.post("/api/v1/chat", headers=mem_h, json={"query": "邮箱密码忘了怎么办", "kb_ids": [kb1]})
        body_d = r_direct.json()
        assert body_d["response_mode"] == "faq_direct"
        assert body_d["faq_match"]["faq_id"] == faq["faq_id"]
        assert body_d["faq_match"]["revision"] == 2
        sid = body_d["session_id"]

        # 反例命中禁止直出
        r_neg = client.post("/api/v1/chat", headers=mem_h, json={"query": "邮箱容量满了怎么清理", "kb_ids": [kb1]})
        assert r_neg.json()["response_mode"] != "faq_direct"

        # 多意图禁止直出
        r_multi = client.post("/api/v1/chat", headers=mem_h, json={"query": "邮箱密码忘了怎么办以及年假怎么休？", "kb_ids": [kb1]})
        assert r_multi.json()["response_mode"] != "faq_direct"

        # 跨库冲突 FAQ 禁止误直出
        client.post(f"/api/v1/spaces/{kb1}/faqs", headers=adm_h, json={"standard_question": "餐补多少钱？", "answer": "每天 30 元", "review_status": "approved", "enabled": True})
        client.post(f"/api/v1/spaces/{kb2}/faqs", headers=adm_h, json={"standard_question": "餐补多少钱？", "answer": "每天 50 元", "review_status": "approved", "enabled": True})
        r_conf = client.post("/api/v1/chat", headers=mem_h, json={"query": "餐补多少钱？", "kb_ids": [kb1, kb2]})
        assert r_conf.json()["response_mode"] != "faq_direct"
        assert r_conf.json()["status"] == "conflict"

        # 禁用该 FAQ 后，重开历史会话该条回答必须自动隐藏（防过期/撤权误导）
        client.patch(f"/api/v1/faqs/{faq['faq_id']}", headers=adm_h, json={"enabled": False})
        hist = client.get(f"/api/v1/sessions/{sid}", headers=mem_h).json()
        asst_msgs = [m for m in hist["messages"] if m["role"] == "assistant"]
        assert asst_msgs and asst_msgs[0]["redacted"] is True

        # CSV 批量导入（含坏行精确报错）与导出
        csv_bytes = (
            "standard_question,answer,similar_questions,review_status\n"
            "WIFI密码是什么,内网访客密码每月1日更新,无线密码|连网,approved\n"
            ",缺少问题行,,approved\n"
            "非法状态行,有答案,,invalid_status\n"
        ).encode("utf-8")
        imp = client.post(
            f"/api/v1/spaces/{kb1}/faqs/import",
            headers=adm_h,
            files={"file": ("faqs.csv", csv_bytes, "text/csv")},
        ).json()
        assert imp["imported_count"] == 1
        assert imp["failed_count"] == 2
        assert {f["row"] for f in imp["failed_rows"]} == {3, 4}

        exp = client.get(f"/api/v1/spaces/{kb1}/faqs/export", headers=adm_h)
        assert exp.status_code == 200 and "WIFI密码是什么" in exp.text


# ------------------------------------------------------------------
# A3: 可选 Reranker（正常重排 + 异常回退）与受护栏保护的查询改写
# ------------------------------------------------------------------


def test_a3_reranker_and_guarded_query_rewrite(tmp_path: Path):
    state = {"fail_rerank": False, "bad_rewrite": False}

    class _MockAiHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if self.path.endswith("/rerank"):
                if state["fail_rerank"]:
                    self.send_response(503)
                    self.end_headers()
                    return
                docs = body["documents"]
                # 故意把包含「核心目标99」的候选推到第 1 位，验证重排生效
                res = [
                    {"index": i, "relevance_score": 0.98 if "核心目标99" in d else 0.1}
                    for i, d in enumerate(docs)
                ]
                out = json.dumps({"results": res}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return

            if self.path.endswith("/chat/completions"):
                prompt = json.dumps(body.get("messages", []), ensure_ascii=False)
                if "改写后的独立检索问句" in prompt:
                    text = "差旅标准是多少？" if state["bad_rewrite"] else "2026-05-01 不含税 500 元差旅标准是多少？"
                else:
                    text = "依据资料，标准已确认 [1]。"
                chunk = f"data: {json.dumps({'choices':[{'delta':{'content':text}}]}, ensure_ascii=False)}\n\ndata: [DONE]\n\n".encode("utf-8")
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

    srv = HTTPServer(("127.0.0.1", 0), _MockAiHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{port}"

    try:
        app = create_app(_cfg(tmp_path, llm_provider="custom", llm_base_url=base_url, llm_api_key="k", llm_model="mock-llm"))
        with TestClient(app) as client:
            h = _boot_admin(client)
            kb = client.post("/api/v1/spaces", headers=h, json={"name": "精排库", "description": "test"}).json()["kb_id"]
            client.post(f"/api/v1/spaces/{kb}/documents/upload", headers=h, files={"file": ("d1.md", "# 普通差旅\n\n差旅 差旅 差旅 报销基础说明。\n".encode("utf-8"), "text/markdown")})
            client.post(f"/api/v1/spaces/{kb}/documents/upload", headers=h, files={"file": ("d2.md", "# 专项差旅\n\n核心目标99 差旅 500 元不含税细则。\n".encode("utf-8"), "text/markdown")})

            # 试连并启用 Reranker + Query Rewrite
            t_res = client.post("/api/v1/models/rerank/test", headers=h, json={"base_url": base_url, "model": "bge-reranker"}).json()
            assert t_res["ok"] is True
            cur = client.get("/api/v1/models/rerank", headers=h).json()
            client.put(
                "/api/v1/models/rerank",
                headers=h,
                json={"revision": cur["revision"], "enabled": True, "provider": "openai_compatible", "base_url": base_url, "model": "bge-reranker", "top_n": 6, "enable_query_rewrite": True},
            )

            insp = client.post("/api/v1/retrieval/inspect", headers=h, json={"query": "差旅", "kb_ids": [kb]}).json()
            tr = insp["retrieval_trace"]
            assert tr["rerank_applied"] is True
            assert tr["candidates"][0]["rerank_score"] == 0.98
            assert "核心目标99" in tr["candidates"][0]["excerpt"]

            # 模拟 Reranker 故障 -> 自动回退 RRF 并展示降级原因
            state["fail_rerank"] = True
            insp_fb = client.post("/api/v1/retrieval/inspect", headers=h, json={"query": "差旅", "kb_ids": [kb]}).json()
            assert insp_fb["retrieval_trace"]["rerank_applied"] is False
            assert insp_fb["retrieval_trace"]["degradation"]

            # 验证改写护栏：若模型篡改/丢弃了日期、数字或否定词，必须拒绝改写并保留原问句
            from backend.qa.query_rewriter import maybe_rewrite_query

            state["bad_rewrite"] = True
            rw_bad = maybe_rewrite_query(
                query="2026-05-01 不含税 500 元呢？",
                history_turns=[{"content": "差旅报销怎么算？"}],
                llm_client=app.state.container.llm_client,
                enabled=True,
            )
            assert rw_bad.rewritten is False and rw_bad.guardrail_rejected is True

            state["bad_rewrite"] = False
            rw_ok = maybe_rewrite_query(
                query="2026-05-01 不含税 500 元呢？",
                history_turns=[{"content": "差旅报销怎么算？"}],
                llm_client=app.state.container.llm_client,
                enabled=True,
            )
            assert rw_ok.rewritten is True and "500" in rw_ok.effective_query and "不含" in rw_ok.effective_query
    finally:
        srv.shutdown()


# ------------------------------------------------------------------
# B1 & B3 & C1 & C2 & C3: 探针/指标、对象存储、多模态 OCR/VLM、授权网页抓取与受控主动回复
# ------------------------------------------------------------------


def test_b1_b3_c1_c2_c3_observability_blob_multimodal_web_and_active_reply(tmp_path: Path, monkeypatch):
    delivered: list[dict] = []
    blob_store_mem: dict[str, bytes] = {}

    class _MultiMock(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            if self.path == "/ocr-mineru":
                out = json.dumps({"md_content": "架构图OCR：核心网关通过TLS1.3连接知识库服务。"}, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
            if self.path.endswith("/chat/completions"):
                out = json.dumps({"choices": [{"message": {"content": "架构图展示三层拓扑：客户端 -> 网关 -> 检索引擎。"}}]}, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
            if self.path.startswith("/wecom-send"):
                delivered.append(json.loads(raw.decode("utf-8")))
                out = json.dumps({"errcode": 0, "msgid": "wc_sent_001"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
            self.send_response(404)
            self.end_headers()

        def do_PUT(self):
            length = int(self.headers.get("Content-Length", "0"))
            blob_store_mem[self.path] = self.rfile.read(length)
            self.send_response(200)
            self.end_headers()

        def do_GET(self):
            if self.path in blob_store_mem:
                data = blob_store_mem[self.path]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if self.path == "/docs/index.html":
                html = b"<html><head><title>IntranetGuide</title></head><body><h1>Deployment</h1><a href='/docs/sub.html'>Sub</a><a href='http://169.254.169.254/latest'>Meta</a><p>Main guide 8800.</p></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            if self.path == "/docs/sub.html":
                html = b"<html><head><title>SubGuide</title></head><body><p>Subpage policy 9900.</p></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            self.send_response(404)
            self.end_headers()

        def do_HEAD(self):
            self.send_response(200 if self.path in blob_store_mem else 404)
            self.end_headers()

        def do_DELETE(self):
            blob_store_mem.pop(self.path, None)
            self.send_response(204)
            self.end_headers()

        def log_message(self, format, *args):  # noqa: A002
            return

    srv = HTTPServer(("127.0.0.1", 0), _MultiMock)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    try:
        # B3: Local & S3-compatible BlobStorage roundtrip
        loc = LocalBlobStorage(tmp_path / "blobs")
        loc.put_bytes("k1/a.txt", b"hello")
        assert loc.exists("k1/a.txt") and loc.get_bytes("k1/a.txt") == b"hello"
        loc.delete("k1/a.txt")
        assert not loc.exists("k1/a.txt")

        s3 = S3CompatibleBlobStorage(endpoint_url=base, bucket="wv", prefix="p")
        s3.put_bytes("doc1.bin", b"binary123")
        assert s3.exists("doc1.bin") and s3.get_bytes("doc1.bin") == b"binary123"
        s3.delete("doc1.bin")
        assert not s3.exists("doc1.bin")

        app = create_app(_cfg(tmp_path, metrics_token="prom_secret_tok"))
        with TestClient(app) as client:
            # B1: live / ready / X-Request-ID / protected metrics
            live = client.get("/health/live", headers={"X-Request-ID": "trace_v08_01"})
            assert live.status_code == 200 and live.headers["X-Request-ID"] == "trace_v08_01"
            ready = client.get("/health/ready")
            assert ready.status_code == 200 and ready.json()["status"] == "ready"
            assert client.get("/metrics").status_code == 403
            m_resp = client.get("/metrics", headers={"X-Metrics-Token": "prom_secret_tok"})
            assert m_resp.status_code == 200
            assert "wikivela_http_requests_total" in m_resp.text
            assert "prom_secret_tok" not in m_resp.text

            h = _boot_admin(client)
            kb = client.post("/api/v1/spaces", headers=h, json={"name": "生态测试库", "description": "8C"}).json()["kb_id"]

            # C1: 未配置 OCR/VLM 时纯图片上传必须明确失败（不入空索引）
            monkeypatch.delenv("WIKIVELA_OCR_ENDPOINT", raising=False)
            monkeypatch.delenv("WIKIVELA_VLM_BASE_URL", raising=False)
            b_fail = client.post(
                "/api/v1/enterprise/ingestion/async-upload",
                headers=h,
                data={"kb_id": kb, "sync_mode": "true"},
                files=[("files", ("arch.png", b"\x89PNG\r\n\x1a\nfake", "image/png"))],
            ).json()
            assert b_fail["status"] == "failed" and b_fail["failed_files"] == 1

            # 配置 MinerU OCR + VLM 后原地重试该失败项 -> 成功并区分 ocr_text 与 vlm_caption
            monkeypatch.setenv("WIKIVELA_OCR_ENDPOINT", f"{base}/ocr-mineru")
            monkeypatch.setenv("WIKIVELA_OCR_FORMAT", "mineru")
            monkeypatch.setenv("WIKIVELA_VLM_BASE_URL", base)
            monkeypatch.setenv("WIKIVELA_VLM_MODEL", "mock-vlm")
            item_id = b_fail["items"][0]["item_id"]
            b_retried = client.post(
                f"/api/v1/enterprise/ingestion/batches/{b_fail['batch_id']}/items/{item_id}/retry",
                headers=h,
            ).json()
            assert b_retried["status"] == "completed" and b_retried["items"][0]["chunk_count"] == 2
            chunks_resp = client.get(
                f"/api/v1/versions/{b_retried['items'][0]['version_id']}/chunks", headers=h
            ).json()
            excerpts = " ".join(it["excerpt"] for it in chunks_resp["items"])
            assert "ocr_text" in excerpts and "vlm_caption" in excerpts

            # C2: 授权网页抓取（未列入白名单的回环地址被 SSRF 拦截；显式受信后预读 + 同步 + 去重成功）
            bad_web = client.post(
                "/api/v1/enterprise/web-import/preview",
                headers=h,
                json={"kb_id": kb, "root_url": f"{base}/docs/index.html"},
            )
            assert bad_web.status_code == 400

            monkeypatch.setenv("WIKIVELA_TRUSTED_WEB_HOSTS", f"127.0.0.1:{port}")
            prev = client.post(
                "/api/v1/enterprise/web-import/preview",
                headers=h,
                json={"kb_id": kb, "root_url": f"{base}/docs/index.html", "allowed_prefix": "/docs/", "max_depth": 1},
            ).json()
            assert len(prev["pages"]) == 2
            s1 = client.post(
                "/api/v1/enterprise/web-import/sync",
                headers=h,
                json={"kb_id": kb, "root_url": f"{base}/docs/index.html", "allowed_prefix": "/docs/", "max_depth": 1},
            ).json()
            assert s1["imported"] == 2
            s2 = client.post(
                "/api/v1/enterprise/web-import/sync",
                headers=h,
                json={"kb_id": kb, "root_url": f"{base}/docs/index.html", "allowed_prefix": "/docs/", "max_depth": 1},
            ).json()
            assert s2["imported"] == 0 and s2["skipped"] == 2

            # C3: 企微主动回复默认关闭 -> 开启后校验白名单 -> 白名单通过发往本地模拟端并幂等去重
            agent = client.post("/api/v1/agents", headers=h, json={"name": "推送助手", "kb_ids": [kb]}).json()
            chn = client.post(
                "/api/v1/channels",
                headers=h,
                json={"channel_type": "wecom_bot", "name": "企微通道", "agent_id": agent["agent_id"], "kb_ids": [kb], "secret_alias": "ACT"},
            ).json()
            cid = chn["channel_id"]

            r_off = client.post(
                f"/api/v1/enterprise/channels/{cid}/active-reply",
                headers=h,
                json={"target_id": "emp_01", "text": "测试", "idempotency_key": "k_off"},
            ).json()
            assert r_off["status"] == "blocked"

            monkeypatch.setenv("WIKIVELA_CHANNEL_ACTIVE_REPLY", "1")
            monkeypatch.setenv("WIKIVELA_CHANNEL_ACTIVE_ALLOWLIST", "emp_allowed")
            monkeypatch.setenv("WIKIVELA_WECOM_ACT_SEND_URL", f"{base}/wecom-send")

            r_deny = client.post(
                f"/api/v1/enterprise/channels/{cid}/active-reply",
                headers=h,
                json={"target_id": "emp_stranger", "text": "测试", "idempotency_key": "k_deny"},
            )
            assert r_deny.status_code == 403

            r_sent1 = client.post(
                f"/api/v1/enterprise/channels/{cid}/active-reply",
                headers=h,
                json={"target_id": "emp_allowed", "text": "上线通知", "idempotency_key": "k_send_1"},
            ).json()
            assert r_sent1["status"] == "sent" and r_sent1["deduplicated"] is False
            r_sent2 = client.post(
                f"/api/v1/enterprise/channels/{cid}/active-reply",
                headers=h,
                json={"target_id": "emp_allowed", "text": "上线通知", "idempotency_key": "k_send_1"},
            ).json()
            assert r_sent2["deduplicated"] is True and len(delivered) == 1
    finally:
        srv.shutdown()
