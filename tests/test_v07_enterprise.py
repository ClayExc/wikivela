"""v0.7 企业级生产加固端到端测试（多格式/OCR/异步导入、真企微/飞书协议、OIDC PKCE SSO、动态部门RBAC、持久化限流与防篡改审计链）。"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import openpyxl
import pytest
from fastapi.testclient import TestClient
from pptx import Presentation

from backend.core.config import Settings
from backend.enterprise.connector_resilience import resilient_request
from backend.enterprise.feishu_protocol import feishu_encrypt_event
from backend.enterprise.migrations import apply_enterprise_migrations
from backend.enterprise.wecom_protocol import (
    wecom_decrypt,
    wecom_encrypt,
)
from backend.main import create_app


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=str(tmp_path / "data"),
        embedding_backend="ngram_cosine",
    )


def _bootstrap_admin(client: TestClient) -> str:
    resp = client.post(
        "/api/v1/auth/bootstrap",
        json={
            "username": "admin_v7",
            "password": "AdminPassword#7",
            "display_name": "企业管理员",
            "department": "安全合规部",
        },
    )
    assert resp.status_code in {200, 201}, resp.text
    return resp.json()["access_token"]


def _build_real_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "差旅标准"
    ws.append(["职级", "一线城市住宿上限", "餐补标准"])
    ws.append(["P5-P6", "650元/晚", "120元/天"])
    ws.append(["P7及以上", "900元/晚", "150元/天"])
    ws2 = wb.create_sheet("审批链路")
    ws2.append(["金额区间", "审批人"])
    ws2.append(["5000元以上", "财务总监与VP双签"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _build_real_pptx() -> bytes:
    prs = Presentation()
    slide1 = prs.slides.add_slide(prs.slide_layouts[1])
    slide1.shapes.title.text = "2026年数据安全分级规范"
    slide1.placeholders[1].text = "L4绝密级客户隐私严禁导出至个人网盘，所有访问必须留痕。"
    slide1.notes_slide.notes_text_frame.text = "演讲者备注：本规范自2026年3月起强制执行。"

    slide2 = prs.slides.add_slide(prs.slide_layouts[5])
    slide2.shapes.title.text = "故障响应SLA"
    table = slide2.shapes.add_table(2, 2, 0, 0, 4000000, 1500000).table
    table.cell(0, 0).text = "故障等级"
    table.cell(0, 1).text = "响应时限"
    table.cell(1, 0).text = "P0核心中断"
    table.cell(1, 1).text = "15分钟内拉起应急群"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _build_blank_pdf() -> bytes:
    """构造一个无文字层的最小合法 PDF（模拟扫描件），用于验证 OCR 插件链路。"""
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


# ------------------------------------------------------------------
# Pillar 1: 工业级多格式解析（XLSX/PPTX/CSV/HTML + 扫描PDF OCR）与异步批量导入
# ------------------------------------------------------------------


def test_enterprise_multiformat_ocr_and_async_ingestion(tmp_path: Path, monkeypatch):
    # 启动本机 Mock OCR HTTP 服务验证扫描件 PDF 外部 OCR 钩子
    class _OcrHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            body = json.dumps(
                {
                    "pages": [
                        {
                            "page_number": 1,
                            "text": "扫描合同第一条：供应商违约金比例为合同总额的百分之二十（20%），争议由上海仲裁委管辖。",
                        }
                    ]
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):  # noqa: A002
            return

    ocr_srv = HTTPServer(("127.0.0.1", 0), _OcrHandler)
    ocr_port = ocr_srv.server_address[1]
    t = threading.Thread(target=ocr_srv.serve_forever, daemon=True)
    t.start()
    monkeypatch.setenv("WIKIVELA_OCR_ENDPOINT", f"http://127.0.0.1:{ocr_port}/ocr")

    try:
        app = create_app(_make_settings(tmp_path))
        with TestClient(app) as client:
            token = _bootstrap_admin(client)
            headers = {"Authorization": f"Bearer {token}"}

            # 1. 格式清单返回全部 8 种企业格式且显示 OCR 已配置
            fmt_resp = client.get("/api/v1/enterprise/formats", headers=headers)
            assert fmt_resp.status_code == 200
            fmt_data = fmt_resp.json()
            assert fmt_data["ocr_configured"] is True
            exts = {f["extension"] for f in fmt_data["formats"]}
            assert {"xlsx", "pptx", "csv", "html", "pdf", "docx", "md", "txt"} <= exts

            # 2. 创建目标知识库并异步上传 5 种文件（XLSX + PPTX + GBK CSV + HTML + 扫描件PDF）
            kb = client.post(
                "/api/v1/spaces",
                headers=headers,
                json={"name": "企业多格式测试库", "description": "v0.7 工业解析验收"},
            ).json()
            kb_id = kb["kb_id"]

            gbk_csv = "部门,年度预算,负责人\n研发中心,1200万元,林总监\n安全部,450万元,陈经理\n".encode("gb18030")
            html_doc = (
                "<html><head><title>内网发布规范</title><script>alert(1)</script></head>"
                "<body><h1>灰度发布守则</h1><p>所有核心服务上线前必须完成金丝雀5%流量观测至少30分钟。</p></body></html>"
            ).encode("utf-8")

            upload_resp = client.post(
                "/api/v1/enterprise/ingestion/async-upload",
                headers=headers,
                data={"kb_id": kb_id, "tags": "财务,安全"},
                files=[
                    ("files", ("travel_policy.xlsx", _build_real_xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
                    ("files", ("security_sla.pptx", _build_real_pptx(), "application/vnd.openxmlformats-officedocument.presentationml.presentation")),
                    ("files", ("dept_budget.csv", gbk_csv, "text/csv")),
                    ("files", ("canary_guide.html", html_doc, "text/html")),
                    ("files", ("scanned_contract.pdf", _build_blank_pdf(), "application/pdf")),
                ],
            )
            assert upload_resp.status_code == 202, upload_resp.text
            batch_id = upload_resp.json()["batch_id"]

            # 轮询等待后台工作线程完成全部 5 份文件解析与入库
            batch = None
            for _ in range(80):
                b_resp = client.get(f"/api/v1/enterprise/ingestion/batches/{batch_id}", headers=headers)
                assert b_resp.status_code == 200
                batch = b_resp.json()
                if batch["status"] in {"completed", "partial_failed", "failed"}:
                    break
                time.sleep(0.1)
            assert batch is not None
            assert batch["status"] == "completed", batch
            assert batch["succeeded_files"] == 5
            assert batch["failed_files"] == 0

            # 3. 确认每种格式的内容都能被真实检索命中
            for kw, expected_substr in [
                ("一线城市住宿上限 P7", "900元/晚"),
                ("P0核心中断 响应时限", "15分钟"),
                ("研发中心 年度预算", "1200万元"),
                ("金丝雀 流量观测", "30分钟"),
                ("供应商违约金 上海仲裁委", "百分之二十"),
            ]:
                r = client.post(
                    "/api/v1/chat",
                    headers=headers,
                    json={"query": kw, "kb_ids": [kb_id]},
                )
                assert r.status_code == 200, r.text
                body = r.json()
                combined = body["answer"] + " ".join(c["excerpt"] for c in body["citations"])
                assert expected_substr in combined, f"未命中 {expected_substr} in {combined[:300]}"
    finally:
        ocr_srv.shutdown()


# ------------------------------------------------------------------
# Pillar 2: 真实企业微信 WXBizMsgCrypt + 飞书事件订阅 2.0 + 429/5xx 弹性重试
# ------------------------------------------------------------------


def test_real_wecom_feishu_protocols_and_connector_resilience(tmp_path: Path, monkeypatch):
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        token = _bootstrap_admin(client)
        headers = {"Authorization": f"Bearer {token}"}

        kb = client.post(
            "/api/v1/spaces",
            headers=headers,
            json={"name": "协议测试库", "description": "企微飞书真协议验收"},
        ).json()
        kb_id = kb["kb_id"]
        up = client.post(
            f"/api/v1/spaces/{kb_id}/documents/upload",
            headers=headers,
            files={"file": ("sla.md", "# 客服值班制度\n\n夜班值班时间为 22:00 至次日 08:00，补贴 200 元。\n".encode("utf-8"), "text/markdown")},
        )
        assert up.status_code in {200, 201}, up.text

        agent = client.post(
            "/api/v1/agents",
            headers=headers,
            json={"name": "客服机器人助手", "kb_ids": [kb_id], "allowed_tools": ["kb_search"]},
        ).json()

        # 1. 创建企业微信渠道并测试真实 WXBizMsgCrypt GET URL 验证 + POST 加密 XML 回复
        wecom_ch = client.post(
            "/api/v1/channels",
            headers=headers,
            json={
                "channel_type": "wecom_bot",
                "name": "企微真协议机器人",
                "agent_id": agent["agent_id"],
                "kb_ids": [kb_id],
                "secret_alias": "PROD",
            },
        ).json()
        aes_key = base64.b64encode(os.urandom(32)).decode("ascii").rstrip("=")
        wc_token = "wecom_prod_token_2026"
        wc_corp = "ww_corp_prod_01"
        monkeypatch.setenv("WIKIVELA_WECOM_PROD_TOKEN", wc_token)
        monkeypatch.setenv("WIKIVELA_WECOM_PROD_AES_KEY", aes_key)
        monkeypatch.setenv("WIKIVELA_WECOM_PROD_CORP_ID", wc_corp)

        enc_echo, sig, ts, nonce = wecom_encrypt(
            token=wc_token, encoding_aes_key=aes_key, receive_id=wc_corp, plaintext="verify_echo_2026"
        )
        get_r = client.get(
            f"/api/v1/enterprise/protocols/wecom/{wecom_ch['channel_id']}",
            params={"msg_signature": sig, "timestamp": ts, "nonce": nonce, "echostr": enc_echo},
        )
        assert get_r.status_code == 200
        assert get_r.text == "verify_echo_2026"

        # 错误签名必须 401 拒绝
        bad_r = client.get(
            f"/api/v1/enterprise/protocols/wecom/{wecom_ch['channel_id']}",
            params={"msg_signature": "deadbeef" * 5, "timestamp": ts, "nonce": nonce, "echostr": enc_echo},
        )
        assert bad_r.status_code == 401

        # POST 真实加密 XML 消息 -> 解密问答 -> 返回加密 XML -> 客户端按相同密钥解密应包含 200 元
        in_xml = (
            "<xml><ToUserName><![CDATA[ww_bot]]></ToUserName>"
            "<FromUserName><![CDATA[zhangsan]]></FromUserName>"
            "<MsgId>wc_msg_1001</MsgId><MsgType><![CDATA[text]]></MsgType>"
            "<Content><![CDATA[夜班值班补贴多少钱？]]></Content></xml>"
        )
        enc_in, sig2, ts2, nonce2 = wecom_encrypt(
            token=wc_token, encoding_aes_key=aes_key, receive_id=wc_corp, plaintext=in_xml
        )
        post_r = client.post(
            f"/api/v1/enterprise/protocols/wecom/{wecom_ch['channel_id']}",
            params={"msg_signature": sig2, "timestamp": ts2, "nonce": nonce2},
            content=f"<xml><Encrypt><![CDATA[{enc_in}]]></Encrypt></xml>".encode("utf-8"),
            headers={"Content-Type": "application/xml"},
        )
        assert post_r.status_code == 200, post_r.text
        import xml.etree.ElementTree as ET

        reply_root = ET.fromstring(post_r.content)
        decrypted_reply = wecom_decrypt(
            token=wc_token,
            encoding_aes_key=aes_key,
            receive_id=wc_corp,
            msg_signature=reply_root.findtext("MsgSignature") or "",
            timestamp=reply_root.findtext("TimeStamp") or "",
            nonce=reply_root.findtext("Nonce") or "",
            encrypt_b64=reply_root.findtext("Encrypt") or "",
        )
        assert "200" in decrypted_reply

        # 2. 创建飞书渠道并测试真实事件订阅 2.0 加密 url_verification + im.message.receive_v1 + 去重
        fs_ch = client.post(
            "/api/v1/channels",
            headers=headers,
            json={
                "channel_type": "feishu_bot",
                "name": "飞书真协议机器人",
                "agent_id": agent["agent_id"],
                "kb_ids": [kb_id],
                "secret_alias": "FSPROD",
            },
        ).json()
        fs_key = "feishu_encrypt_secret_2026"
        fs_tok = "feishu_verify_tok_2026"
        monkeypatch.setenv("WIKIVELA_FEISHU_FSPROD_ENCRYPT_KEY", fs_key)
        monkeypatch.setenv("WIKIVELA_FEISHU_FSPROD_VERIFY_TOKEN", fs_tok)

        uv_body = feishu_encrypt_event(
            fs_key, {"type": "url_verification", "token": fs_tok, "challenge": "fs_ch_8899"}
        )
        uv_r = client.post(
            f"/api/v1/enterprise/protocols/feishu/{fs_ch['channel_id']}",
            json=uv_body,
        )
        assert uv_r.status_code == 200
        assert uv_r.json() == {"challenge": "fs_ch_8899"}

        msg_body = feishu_encrypt_event(
            fs_key,
            {
                "schema": "2.0",
                "header": {
                    "event_id": "fs_evt_777",
                    "event_type": "im.message.receive_v1",
                    "token": fs_tok,
                },
                "event": {
                    "sender": {"sender_id": {"open_id": "ou_123"}},
                    "message": {
                        "chat_id": "oc_123",
                        "content": json.dumps({"text": "夜班值班时间和补贴"}, ensure_ascii=False),
                    },
                },
            },
        )
        fs_r1 = client.post(
            f"/api/v1/enterprise/protocols/feishu/{fs_ch['channel_id']}", json=msg_body
        )
        assert fs_r1.status_code == 200
        assert fs_r1.json()["deduplicated"] is False
        assert "200" in fs_r1.json()["answer"]

        # 重放同一 event_id 命中持久化去重
        fs_r2 = client.post(
            f"/api/v1/enterprise/protocols/feishu/{fs_ch['channel_id']}", json=msg_body
        )
        assert fs_r2.status_code == 200
        assert fs_r2.json()["deduplicated"] is True

        # 管理员本机协议自检接口均通过
        assert client.post("/api/v1/enterprise/protocols/wecom/self-test", headers=headers).json()["ok"] is True
        assert client.post("/api/v1/enterprise/protocols/feishu/self-test", headers=headers).json()["ok"] is True

    # 3. 外部连接器 429 Retry-After 与 503 退避重试测试
    attempts = {"count": 0}

    class _FlakyHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            attempts["count"] += 1
            if attempts["count"] == 1:
                self.send_response(429)
                self.send_header("Retry-After", "0.05")
                self.end_headers()
            elif attempts["count"] == 2:
                self.send_response(503)
                self.end_headers()
            else:
                payload = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        def log_message(self, format, *args):  # noqa: A002
            return

    srv = HTTPServer(("127.0.0.1", 0), _FlakyHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    import httpx

    try:
        with httpx.Client(timeout=5.0) as hc:
            res = resilient_request(
                hc, "GET", f"http://127.0.0.1:{port}/sync", max_attempts=4, base_delay=0.05
            )
        assert res.status_code == 200
        assert attempts["count"] == 3
    finally:
        srv.shutdown()


# ------------------------------------------------------------------
# Pillar 3 & 4: OIDC PKCE SSO + 部门动态 RBAC + 转岗/离职撤权 + 跨重启限流 + 防篡改审计链 + 版本化迁移
# ------------------------------------------------------------------


def test_oidc_pkce_sso_dynamic_rbac_persistent_ratelimit_and_audit_chain(tmp_path: Path, monkeypatch):
    # 启动本机 Mock OIDC IdP，真实校验 PKCE S256 code_challenge / code_verifier
    issued_challenges: dict[str, str] = {}

    class _IdpHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            form = {k: v[0] for k, v in parse_qs(raw).items()}
            verifier = form.get("code_verifier", "")
            expected_ch = issued_challenges.get(form.get("code", ""))
            actual_ch = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
                .rstrip(b"=")
                .decode("ascii")
            )
            if not expected_ch or actual_ch != expected_ch:
                self.send_response(400)
                self.end_headers()
                return
            payload = json.dumps({"access_token": "idp_tok_ok"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if self.headers.get("Authorization") != "Bearer idp_tok_ok":
                self.send_response(401)
                self.end_headers()
                return
            payload = json.dumps(
                {
                    "sub": "sso_u_99",
                    "preferred_username": "sso_lin",
                    "name": "林晓（SSO）",
                    "department": "研发中心",
                    "active": True,
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):  # noqa: A002
            return

    idp = HTTPServer(("127.0.0.1", 0), _IdpHandler)
    idp_port = idp.server_address[1]
    threading.Thread(target=idp.serve_forever, daemon=True).start()
    monkeypatch.setenv("WIKIVELA_SSO_CORP_SECRET", "top_secret_client")

    settings = _make_settings(tmp_path)
    try:
        app = create_app(settings)
        with TestClient(app) as client:
            admin_tok = _bootstrap_admin(client)
            adm_h = {"Authorization": f"Bearer {admin_tok}"}

            # 1. 创建两个部门专属知识库并配置部门映射
            kb_rd = client.post("/api/v1/spaces", headers=adm_h, json={"name": "研发机密库", "description": "研发"}).json()["kb_id"]
            kb_fin = client.post("/api/v1/spaces", headers=adm_h, json={"name": "财务制度库", "description": "财务"}).json()["kb_id"]

            assert client.post(
                "/api/v1/enterprise/rbac/department-bindings",
                headers=adm_h,
                json={"department": "研发中心", "kb_id": kb_rd, "role": "reader"},
            ).status_code == 200
            assert client.post(
                "/api/v1/enterprise/rbac/department-bindings",
                headers=adm_h,
                json={"department": "财务部", "kb_id": kb_fin, "role": "reader"},
            ).status_code == 200

            # 2. 配置 OIDC 提供商并走完整 PKCE S256 授权 -> 回调 -> JIT 建号 -> 自动获得研发库权限
            prov = client.post(
                "/api/v1/enterprise/sso/providers",
                headers=adm_h,
                json={
                    "name": "企业 Okta OIDC",
                    "protocol": "oidc",
                    "authorization_endpoint": f"http://127.0.0.1:{idp_port}/authorize",
                    "token_endpoint": f"http://127.0.0.1:{idp_port}/token",
                    "userinfo_endpoint": f"http://127.0.0.1:{idp_port}/userinfo",
                    "client_id": "wikivela_web",
                    "client_secret_alias": "CORP",
                },
            ).json()
            assert prov["has_secret"] is True

            # 公开登录页可拉取启用中的 SSO 列表
            pub = client.get("/api/v1/enterprise/sso/public-providers").json()["providers"]
            assert any(p["provider_id"] == prov["provider_id"] for p in pub)

            auth_start = client.post(
                f"/api/v1/enterprise/sso/{prov['provider_id']}/authorize",
                json={"redirect_uri": "http://127.0.0.1:3100/login"},
            ).json()
            qs = parse_qs(urlsplit(auth_start["authorize_url"]).query)
            issued_challenges["code_abc"] = qs["code_challenge"][0]

            cb = client.post(
                f"/api/v1/enterprise/sso/{prov['provider_id']}/callback",
                json={"code": "code_abc", "state": auth_start["state"]},
            )
            assert cb.status_code == 200, cb.text
            sso_user_tok = cb.json()["access_token"]
            sso_h = {"Authorization": f"Bearer {sso_user_tok}"}

            # 重放同一 state 必须 401 拒绝
            replay = client.post(
                f"/api/v1/enterprise/sso/{prov['provider_id']}/callback",
                json={"code": "code_abc", "state": auth_start["state"]},
            )
            assert replay.status_code == 401

            # JIT 新用户立即拥有「研发机密库」权限，但无「财务制度库」权限
            spaces_before = {s["kb_id"] for s in client.get("/api/v1/spaces", headers=sso_h).json()}
            assert kb_rd in spaces_before
            assert kb_fin not in spaces_before

            # 3. 组织同步：将 sso_lin 从「研发中心」转岗至「财务部」 -> 自动撤销研发库、授予财务库
            sync1 = client.post(
                "/api/v1/enterprise/org/sync-users",
                headers=adm_h,
                json={
                    "users": [
                        {
                            "username": "sso_lin",
                            "display_name": "林晓（已转财务）",
                            "department": "财务部",
                            "is_active": True,
                        }
                    ]
                },
            ).json()
            assert sync1["transferred"] == 1
            spaces_after = {s["kb_id"] for s in client.get("/api/v1/spaces", headers=sso_h).json()}
            assert kb_rd not in spaces_after
            assert kb_fin in spaces_after

            # 4. 组织同步：sso_lin 离职（is_active=False） -> 旧 token 立刻 401 失效
            sync2 = client.post(
                "/api/v1/enterprise/org/sync-users",
                headers=adm_h,
                json={
                    "users": [
                        {
                            "username": "sso_lin",
                            "display_name": "林晓",
                            "department": "财务部",
                            "is_active": False,
                        }
                    ]
                },
            ).json()
            assert sync2["deactivated"] == 1
            assert client.get("/api/v1/spaces", headers=sso_h).status_code == 401

            # 5. 持久化限流跨进程重启不丢失（创建 1 RPM API Key，打满后重建 create_app 仍被 429 拦截）
            agent = client.post(
                "/api/v1/agents",
                headers=adm_h,
                json={"name": "限流测试助手", "kb_ids": [kb_rd]},
            ).json()
            key_data = client.post(
                "/api/v1/api-keys",
                headers=adm_h,
                json={"name": "1rpm-key", "kb_ids": [kb_rd], "agent_id": agent["agent_id"], "rate_limit_rpm": 1},
            ).json()
            raw_key = key_data["raw_key"]
            r1 = client.post(
                "/api/v1/open/ask",
                headers={"X-API-Key": raw_key},
                json={"query": "第一次提问"},
            )
            assert r1.status_code == 200

            # 6. 版本化迁移记录与防篡改审计链校验
            migs = client.get("/api/v1/enterprise/migrations", headers=adm_h).json()["migrations"]
            versions = [m["version"] for m in migs]
            assert versions[:3] == ["0001", "0002", "0003"]
            assert versions == sorted(versions)
            assert apply_enterprise_migrations(app.state.container.db) == []  # 幂等

            ver_ok = client.get("/api/v1/enterprise/audit/verify", headers=adm_h).json()
            assert ver_ok["ok"] is True
            assert ver_ok["checked_entries"] >= 4

            # 直接用 SQL 篡改审计表中的一条 detail_json，verify 必须精准检出篡改行！
            with app.state.container.db.connect() as conn:
                first_id = conn.execute("SELECT id FROM enterprise_audit_chain ORDER BY id ASC LIMIT 1").fetchone()["id"]
                conn.execute(
                    "UPDATE enterprise_audit_chain SET detail_json='{\"tampered\":true}' WHERE id=?",
                    (first_id,),
                )
            ver_bad = client.get("/api/v1/enterprise/audit/verify", headers=adm_h).json()
            assert ver_bad["ok"] is False
            assert ver_bad["broken_at_id"] == first_id

        # 重建全新 App 实例（模拟服务重启），同一把 1 RPM API Key 依然触发 SQLite 持久化 429 限流
        app2 = create_app(settings)
        with TestClient(app2) as client2:
            r2 = client2.post(
                "/api/v1/open/ask",
                headers={"X-API-Key": raw_key},
                json={"query": "重启后立刻重试"},
            )
            assert r2.status_code == 429
    finally:
        idp.shutdown()
