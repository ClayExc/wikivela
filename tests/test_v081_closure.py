"""WikiVela v0.8.1 A1-A6 闭环验证测试（合并矩阵一致性/隔离、复合多意图 FAQ、网页版本化、带鉴权 SigV4 S3、本机 RapidOCR、业务指标埋点）。"""

from __future__ import annotations

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from backend.core.config import Settings
from backend.main import create_app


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
            "username": "adm_v81",
            "password": "AdminPassword#81",
            "display_name": "系统管理员",
            "department": "平台部",
        },
    )
    assert r.status_code in {200, 201}, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_a1_merged_scope_view_equivalence_isolation_and_invalidation(tmp_path: Path):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        h = _boot_admin(client)
        kb_a = client.post("/api/v1/spaces", headers=h, json={"name": "研发A", "description": "A"}).json()["kb_id"]
        kb_b = client.post("/api/v1/spaces", headers=h, json={"name": "机密B", "description": "B"}).json()["kb_id"]

        vids_a = []
        for i in range(6):
            r = client.post(
                f"/api/v1/spaces/{kb_a}/documents/upload",
                headers=h,
                files={
                    "file": (
                        f"doc_{i}.md",
                        f"# 规范 {i}\n\n## 第 1 条\n\n模块 MOD-{i:02d} 限流阈值 {1000 + i * 100} QPS。\n".encode("utf-8"),
                        "text/markdown",
                    )
                },
            )
            assert r.status_code in {200, 201}
            vids_a.append(r.json()["version_id"])

        r_b = client.post(
            f"/api/v1/spaces/{kb_b}/documents/upload",
            headers=h,
            files={"file": ("sec.md", "# 机密\n\n绝密令牌 SECRET-8899。\n".encode("utf-8"), "text/markdown")},
        )
        v_b = r_b.json()["version_id"]

        c = app.state.container
        scoped_a = c.doc_repo.get_chunks_by_version_ids(vids_a)
        # 第 1 次不建大矩阵，第 2 次命中延迟合并视图；排序结果与未合并路径完全一致
        t1 = c.retriever.retrieve(query="MOD-03 限流阈值", scoped_chunks=scoped_a)
        t2 = c.retriever.retrieve(query="MOD-03 限流阈值", scoped_chunks=scoped_a)
        assert t1.scope_view_hit is False
        assert t2.scope_view_hit is True
        assert [x.chunk.chunk_id for x in t1.selected] == [x.chunk.chunk_id for x in t2.selected]

        # 不同授权范围（只含 KB A vs 含 KB A + KB B）绝不复用同一视图，也不越权
        t_ab = c.retriever.retrieve(
            query="SECRET-8899",
            scoped_chunks=c.doc_repo.get_chunks_by_version_ids([*vids_a, v_b]),
        )
        assert any("SECRET-8899" in x.chunk.content for x in t_ab.selected)
        t_a_only = c.retriever.retrieve(
            query="SECRET-8899",
            scoped_chunks=c.doc_repo.get_chunks_by_version_ids(vids_a),
        )
        assert all("SECRET-8899" not in x.chunk.content for x in t_a_only.selected)

        # 删除文档后旧内容立即消失且不命中旧合并视图
        doc0_id = c.doc_repo.get_version(vids_a[0])["doc_id"]
        c.doc_repo.delete_document(doc0_id)
        remaining_vids = [v["version_id"] for v in c.doc_repo.list_versions_for_kbs([kb_a]) if v["index_status"] == "ready"]
        t_after_del = c.retriever.retrieve(
            query="MOD-00 限流阈值",
            scoped_chunks=c.doc_repo.get_chunks_by_version_ids(remaining_vids),
        )
        assert t_after_del.scope_view_hit is False
        assert all("MOD-00" not in x.chunk.content for x in t_after_del.selected)


def test_a2_composite_multi_intent_sync_stream_agent_and_sub_faq_redaction(tmp_path: Path):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        adm_h = _boot_admin(client)
        mem = client.post(
            "/api/v1/auth/users",
            headers=adm_h,
            json={"username": "u_comp", "password": "UserPassword#81", "display_name": "小李", "department": "研发"},
        ).json()
        mem_tok = client.post(
            "/api/v1/auth/login", json={"username": "u_comp", "password": "UserPassword#81"}
        ).json()["access_token"]
        mem_h = {"Authorization": f"Bearer {mem_tok}"}

        kb = client.post("/api/v1/spaces", headers=adm_h, json={"name": "协同库", "description": "A2"}).json()["kb_id"]
        client.post(f"/api/v1/spaces/{kb}/members", headers=adm_h, json={"user_id": mem["user_id"], "role": "reader"})
        client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=adm_h,
            files={
                "file": (
                    "travel.md",
                    "# 差旅规范\n\n## 住宿上限\n\nP5-P6 一线城市住宿上限 650 元/晚。\n".encode("utf-8"),
                    "text/markdown",
                )
            },
        )
        faq = client.post(
            f"/api/v1/spaces/{kb}/faqs",
            headers=adm_h,
            json={
                "standard_question": "如何申请开通 VPN？",
                "similar_questions": ["VPN怎么开"],
                "answer": "请在 IT 工单系统提交《远程接入申请》，审批后 30 分钟自动下发。",
                "review_status": "approved",
                "enabled": True,
            },
        ).json()

        # 1) E06 原题（FAQ + 文档复合问句）：不误直出、同时涵盖 FAQ 与文档引用
        r_sync = client.post(
            "/api/v1/chat",
            headers=mem_h,
            json={"query": "VPN怎么开以及一线城市住宿上限多少钱？", "kb_ids": [kb]},
        )
        assert r_sync.status_code == 200
        body = r_sync.json()
        assert body["status"] == "answered"
        assert body["response_mode"] != "faq_direct"
        assert "远程接入申请" in body["answer"] and "650" in body["answer"]
        assert len(body["citations"]) >= 1
        sid = body["session_id"]

        # 2) 流式 SSE 行为一致
        with client.stream(
            "POST",
            "/api/v1/chat/stream",
            headers=mem_h,
            json={"query": "VPN怎么开？另外公司月球补贴是多少？", "kb_ids": [kb]},
        ) as resp:
            assert resp.status_code == 200
            raw_sse = "".join(resp.iter_text())
        assert "远程接入申请" in raw_sse and "证据不足" in raw_sse

        # 3) 业务助手 kb_search 行为一致
        agent = client.post(
            "/api/v1/agents",
            headers=adm_h,
            json={"name": "协同助手", "scope_type": "kb_shared", "kb_ids": [kb], "allowed_tools": ["kb_search"]},
        ).json()
        run = client.post(
            "/api/v1/agent-runs",
            headers=mem_h,
            json={"agent_id": agent["agent_id"], "query": "VPN怎么开以及一线城市住宿上限多少钱？"},
        ).json()
        assert run["status"] == "completed"
        step_blob = json.dumps(run["steps"], ensure_ascii=False)
        assert "远程接入申请" in step_blob and "650" in step_blob

        # 4) 禁用该子 FAQ 后，历史复合回答自动隐藏（防止过时 FAQ 残留）
        client.patch(f"/api/v1/faqs/{faq['faq_id']}", headers=adm_h, json={"enabled": False})
        hist = client.get(f"/api/v1/sessions/{sid}", headers=mem_h).json()
        asst = [m for m in hist["messages"] if m["role"] == "assistant"]
        assert asst and asst[0]["redacted"] is True


def test_a4_web_import_versioning_same_title_and_no_silent_delete(tmp_path: Path, monkeypatch):
    pages_state = {
        "/docs/a.html": b"<html><head><title>SameTitle</title></head><body><h1>PageA</h1><a href='/docs/b.html'>B</a><p>AlphaVersionOne 1111.</p></body></html>",
        "/docs/b.html": b"<html><head><title>SameTitle</title></head><body><h1>PageB</h1><p>BetaPage 2222.</p></body></html>",
    }

    class _Site(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/docs/redirect-bad":
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest")
                self.end_headers()
                return
            if self.path in pages_state:
                raw = pages_state[self.path]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args):  # noqa: A002
            return

    srv = HTTPServer(("127.0.0.1", 0), _Site)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    try:
        monkeypatch.setenv("WIKIVELA_TRUSTED_WEB_HOSTS", f"127.0.0.1:{port}")
        app = create_app(_cfg(tmp_path))
        with TestClient(app) as client:
            h = _boot_admin(client)
            kb = client.post("/api/v1/spaces", headers=h, json={"name": "网页库", "description": "A4"}).json()["kb_id"]

            # 1) 预读同名不同页 -> 两个独立 policy_code，不串档
            prev = client.post(
                "/api/v1/enterprise/web-import/preview",
                headers=h,
                json={"kb_id": kb, "root_url": f"{base}/docs/a.html", "allowed_prefix": "/docs/", "max_depth": 1},
            ).json()
            assert len(prev["pages"]) == 2
            assert prev["pages"][0]["policy_code"] != prev["pages"][1]["policy_code"]

            # 2) 首次同步导入 2 份文档（同名不同页生成 2 个独立 doc_id）
            s1 = client.post(
                "/api/v1/enterprise/web-import/sync",
                headers=h,
                json={"kb_id": kb, "root_url": f"{base}/docs/a.html", "allowed_prefix": "/docs/", "max_depth": 1},
            ).json()
            assert s1["imported"] == 2 and s1["updated"] == 0 and s1["skipped"] == 0
            doc_ids = {it["doc_id"] for it in s1["items"]}
            assert len(doc_ids) == 2

            # 3) 重复抓取不重复入库
            s2 = client.post(
                "/api/v1/enterprise/web-import/sync",
                headers=h,
                json={"kb_id": kb, "root_url": f"{base}/docs/a.html", "allowed_prefix": "/docs/", "max_depth": 1},
            ).json()
            assert s2["imported"] == 0 and s2["skipped"] == 2

            # 4) 同一页面更新 -> 产生新版本 v2.0（doc_id 保持不变）；b.html 消失 -> 仅提示 missing_urls，绝不静默删档
            pages_state["/docs/a.html"] = (
                b"<html><head><title>SameTitle</title></head><body><h1>PageA</h1><p>AlphaVersionTwo 3333.</p></body></html>"
            )
            pages_state.pop("/docs/b.html")
            s3 = client.post(
                "/api/v1/enterprise/web-import/sync",
                headers=h,
                json={"kb_id": kb, "root_url": f"{base}/docs/a.html", "allowed_prefix": "/docs/", "max_depth": 1},
            ).json()
            assert s3["updated"] == 1 and s3["items"][0]["version_label"] == "v2.0"
            assert any("/docs/b.html" in m["url"] for m in s3["missing_urls"])

            # 核实 b.html 仍在知识库中未被静默删除
            docs_now = client.get(f"/api/v1/spaces/{kb}/documents", headers=h).json()
            assert len(docs_now) == 2

            # 5) 跨站/内网元数据重定向必须被逐跳拦截
            prev_bad = client.post(
                "/api/v1/enterprise/web-import/preview",
                headers=h,
                json={"kb_id": kb, "root_url": f"{base}/docs/redirect-bad", "allowed_prefix": "/docs/", "max_depth": 0},
            ).json()
            assert len(prev_bad["pages"]) == 0 and len(prev_bad["errors"]) == 1
    finally:
        srv.shutdown()


def test_a5_authenticated_sigv4_s3_shared_ref_and_local_rapidocr(tmp_path: Path, monkeypatch):
    s3_mem: dict[str, bytes] = {}
    auth_headers_seen: list[str] = []

    class _SigV4MinioMock(BaseHTTPRequestHandler):
        def _check_sigv4(self) -> bool:
            auth = self.headers.get("Authorization", "")
            auth_headers_seen.append(auth)
            return auth.startswith("AWS4-HMAC-SHA256") and "Credential=minioadmin/" in auth

        def do_PUT(self):
            if not self._check_sigv4():
                self.send_response(403)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", "0"))
            s3_mem[self.path] = self.rfile.read(length)
            self.send_response(200)
            self.send_header("ETag", '"mock-etag"')
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            if not self._check_sigv4():
                self.send_response(403)
                self.end_headers()
                return
            if self.path not in s3_mem:
                self.send_response(404)
                self.end_headers()
                return
            data = s3_mem[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_HEAD(self):
            if not self._check_sigv4():
                self.send_response(403)
                self.end_headers()
                return
            if self.path in s3_mem:
                self.send_response(200)
                self.send_header("Content-Length", str(len(s3_mem[self.path])))
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()

        def do_DELETE(self):
            if not self._check_sigv4():
                self.send_response(403)
                self.end_headers()
                return
            s3_mem.pop(self.path, None)
            self.send_response(204)
            self.end_headers()

        def log_message(self, format, *args):  # noqa: A002
            return

    srv = HTTPServer(("127.0.0.1", 0), _SigV4MinioMock)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    endpoint = f"http://127.0.0.1:{port}"

    try:
        app = create_app(
            _cfg(
                tmp_path,
                blob_backend="s3",
                s3_endpoint_url=endpoint,
                s3_bucket="wikivela-test",
                s3_prefix="objs",
                s3_access_key="minioadmin",
                s3_secret_key="miniosecret123",
            )
        )
        assert app.state.container.blob_store.uses_boto3_sigv4 is True

        with TestClient(app) as client:
            h = _boot_admin(client)
            kb = client.post("/api/v1/spaces", headers=h, json={"name": "对象存储库", "description": "A5"}).json()["kb_id"]

            # 1) 文档上传、原文预览、下载全部经 boto3 SigV4 S3 往返
            up = client.post(
                f"/api/v1/spaces/{kb}/documents/upload",
                headers=h,
                files={"file": ("s3doc.md", "# S3对象存储\n\n核心内容 S3-TOKEN-4455。\n".encode("utf-8"), "text/markdown")},
            )
            assert up.status_code in {200, 201}, up.text
            ver_id = up.json()["version_id"]
            assert any(k.startswith("/wikivela-test/objs/") for k in s3_mem)
            assert any(a.startswith("AWS4-HMAC-SHA256") for a in auth_headers_seen)

            src = client.get(f"/api/v1/versions/{ver_id}/source", headers=h).json()
            assert src["download_available"] is True and "S3-TOKEN-4455" in src["content"]
            dl = client.get(f"/api/v1/versions/{ver_id}/download", headers=h)
            assert dl.status_code == 200 and b"S3-TOKEN-4455" in dl.content

            # 2) 共享文件引用保护：两份版本引用同一 save_path 时，删其一不删底层对象，全删后才释放
            up2 = client.post(
                f"/api/v1/spaces/{kb}/documents/upload",
                headers=h,
                files={"file": ("s3doc2.md", "# 共享引用\n\n内容 B。\n".encode("utf-8"), "text/markdown")},
            ).json()
            v1_save = app.state.container.doc_repo.get_version(ver_id)["save_path"]
            with app.state.container.db.connect() as conn:
                conn.execute("UPDATE document_versions SET save_path=? WHERE version_id=?", (v1_save, up2["version_id"]))
            client.delete(f"/api/v1/versions/{ver_id}", headers=h)
            assert app.state.container.blob_store.exists_ref(v1_save) is True
            client.delete(f"/api/v1/versions/{up2['version_id']}", headers=h)
            assert app.state.container.blob_store.exists_ref(v1_save) is False

            # 3) 本机真实 RapidOCR 实例识别生成图片文字 + 聊天回源 + 空白图明确报错
            monkeypatch.delenv("WIKIVELA_OCR_ENDPOINT", raising=False)
            monkeypatch.setenv("WIKIVELA_LOCAL_OCR_ENABLED", "1")
            img = Image.new("RGB", (640, 180), color=(255, 255, 255))
            draw = ImageDraw.Draw(img)
            try:
                font = ImageFont.truetype("arial.ttf", 44)
            except Exception:
                font = ImageFont.load_default()
            draw.text((30, 60), "WIKIVELA OCR 2026", fill=(0, 0, 0), font=font)
            buf = io.BytesIO()
            img.save(buf, format="PNG")

            b_ocr = client.post(
                "/api/v1/enterprise/ingestion/async-upload",
                headers=h,
                data={"kb_id": kb, "sync_mode": "true"},
                files=[("files", ("banner.png", buf.getvalue(), "image/png"))],
            ).json()
            assert b_ocr["status"] == "completed", b_ocr
            chunks = client.get(f"/api/v1/versions/{b_ocr['items'][0]['version_id']}/chunks", headers=h).json()
            txt = " ".join(it["excerpt"] for it in chunks["items"]).upper()
            assert "OCR_TEXT" in txt and ("WIKIVELA" in txt or "2026" in txt)

            # 空白图片无法抽字时必须明确报错（不入空索引）
            blank = Image.new("RGB", (200, 100), color=(255, 255, 255))
            bbuf = io.BytesIO()
            blank.save(bbuf, format="PNG")
            b_blank = client.post(
                "/api/v1/enterprise/ingestion/async-upload",
                headers=h,
                data={"kb_id": kb, "sync_mode": "true"},
                files=[("files", ("blank.png", bbuf.getvalue(), "image/png"))],
            ).json()
            assert b_blank["status"] == "failed" and b_blank["failed_files"] == 1
    finally:
        srv.shutdown()


def test_a6_prometheus_business_metrics_tokens_and_request_id_trace(tmp_path: Path):
    mode = {"with_usage": True, "rerank_fail": False}

    class _MetricsMockAI(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path.endswith("/rerank"):
                if mode["rerank_fail"]:
                    self.send_response(503)
                    self.end_headers()
                    return
                out = json.dumps({"results": [{"index": 0, "relevance_score": 0.9}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
            if self.path.endswith("/chat/completions"):
                payload = {"choices": [{"delta": {"content": "根据文档 [1]，已确认。"}, "finish_reason": "stop"}]}
                if mode["with_usage"]:
                    payload["usage"] = {"prompt_tokens": 120, "completion_tokens": 35}
                chunk = f"data: {json.dumps(payload, ensure_ascii=False)}\n\ndata: [DONE]\n\n".encode("utf-8")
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

    srv = HTTPServer(("127.0.0.1", 0), _MetricsMockAI)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    try:
        app = create_app(
            _cfg(
                tmp_path,
                metrics_token="m_tok_81",
                llm_provider="custom",
                llm_base_url=base,
                llm_api_key="sk-secret-dont-leak",
                llm_model="mock-llm",
            )
        )
        with TestClient(app) as client:
            h = _boot_admin(client)
            kb = client.post("/api/v1/spaces", headers=h, json={"name": "指标库", "description": "A6"}).json()["kb_id"]
            client.post(
                f"/api/v1/spaces/{kb}/documents/upload",
                headers=h,
                files={"file": ("m.md", "# 指标\n\n测试内容 7788。\n".encode("utf-8"), "text/markdown")},
            )
            client.post(
                f"/api/v1/spaces/{kb}/documents/upload",
                headers=h,
                files={"file": ("m2.md", "# 指标补充\n\n测试内容 9900。\n".encode("utf-8"), "text/markdown")},
            )

            # 开启 Reranker -> 触发成功 + 失败；触发有 usage 与无 usage 的 LLM 调用
            cur = client.get("/api/v1/models/rerank", headers=h).json()
            client.put(
                "/api/v1/models/rerank",
                headers=h,
                json={"revision": cur["revision"], "enabled": True, "provider": "openai_compatible", "base_url": base, "model": "mock-rr", "top_n": 6, "enable_query_rewrite": False},
            )
            client.post(
                "/api/v1/chat",
                headers={**h, "X-Request-ID": "req_trace_a6_01"},
                json={"query": "测试内容 7788 私密手机号 13800138000", "kb_ids": [kb]},
            )
            mode["with_usage"] = False
            mode["rerank_fail"] = True
            client.post("/api/v1/chat", headers=h, json={"query": "测试内容 9900", "kb_ids": [kb]})

            # 触发异步任务并校验 request_id 关联
            b = client.post(
                "/api/v1/enterprise/ingestion/async-upload",
                headers={**h, "X-Request-ID": "req_job_trace_99"},
                data={"kb_id": kb, "sync_mode": "true"},
                files=[("files", ("a.txt", b"hello metrics job", "text/plain"))],
            )
            assert b.status_code == 202 and b.headers["X-Request-ID"] == "req_job_trace_99"

            m_text = client.get("/metrics", headers={"X-Metrics-Token": "m_tok_81"}).text
            assert "wikivela_retrieval_duration_seconds_count" in m_text
            assert "wikivela_retrieval_cache_total" in m_text
            assert 'wikivela_model_calls_total{kind="llm",outcome="ok"} 2' in m_text
            assert 'wikivela_model_tokens_total{kind="llm",token_type="prompt"} 120' in m_text
            assert 'wikivela_model_usage_unknown_total{kind="llm"} 1' in m_text
            assert 'wikivela_model_calls_total{kind="rerank",outcome="ok"} 1' in m_text
            assert 'wikivela_model_calls_total{kind="rerank",outcome="error"} 1' in m_text
            assert 'wikivela_job_events_total{kind="async_ingest",status="succeeded"} 1' in m_text
            # 脱敏与低基数校验：绝不泄露正文、手机号或密钥
            assert "13800138000" not in m_text
            assert "sk-secret-dont-leak" not in m_text
            assert "m_tok_81" not in m_text
    finally:
        srv.shutdown()
