"""WikiVela v0.6 数据源中心、同步策略、持久队列、开放 API、企业渠道、观测与备份恢复测试（N61–N66）。"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from backend.agents.schema import init_agents_schema
from backend.core.config import Settings
from backend.integrations.schema import init_integrations_schema
from backend.jobs.queue import JobQueueService
from backend.jobs.schema import init_jobs_schema
from backend.main import create_app
from deploy.backup_restore import backup_data_dir, restore_data_dir, verify_backup


class _MockGitLabState:
    mode = "ok"
    files = {
        "docs/guide.md": b"# GitLab Guide\n\nInitial hardware SOP v1.\n",
        "docs/faq.txt": b"FAQ v1: Reboot when error E-42 appears.\n",
    }


class _LocalGitLabHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return

    def do_GET(self):  # noqa: N802
        if _MockGitLabState.mode == "unreachable":
            self.send_response(503)
            self.end_headers()
            return
        if self.headers.get("PRIVATE-TOKEN") != "test-gitlab-tok":
            self.send_response(401)
            self.end_headers()
            return

        parsed = urlsplit(self.path)
        path = parsed.path
        if path.endswith("/repository/commits/main"):
            body = json.dumps({"id": "rev_abc123"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if path.endswith("/repository/tree"):
            rows = [{"path": k, "type": "blob"} for k in sorted(_MockGitLabState.files)]
            body = json.dumps(rows).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if "/repository/files/" in path and path.endswith("/raw"):
            from urllib.parse import unquote

            rel = path.split("/repository/files/", 1)[1].rsplit("/raw", 1)[0]
            rel = unquote(rel)
            if rel in _MockGitLabState.files:
                data = _MockGitLabState.files[rel]
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                self.wfile.write(data)
                return
        self.send_response(404)
        self.end_headers()


def _sign(secret: str, ts: str, raw: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + raw, hashlib.sha256).hexdigest()


def _setup_v6_app(tmp_path: Path):
    data_dir = tmp_path / "v06_data"
    cfg = Settings(data_dir=str(data_dir))
    app = create_app(cfg)
    client = TestClient(app)

    boot = client.post(
        "/api/v1/auth/bootstrap",
        json={
            "username": "admin_v6",
            "password": "AdminPassword#6",
            "display_name": "林管理员",
            "department": "平台部",
        },
    )
    assert boot.status_code in {200, 201}
    admin_hdr = {"Authorization": f"Bearer {boot.json()['access_token']}"}

    mem = client.post(
        "/api/v1/auth/users",
        headers=admin_hdr,
        json={
            "username": "reader_v6",
            "password": "ReaderPassword#6",
            "display_name": "周明",
            "department": "客服部",
            "system_role": "member",
        },
    )
    assert mem.status_code in {200, 201}
    member_id = mem.json()["user_id"]
    mem_login = client.post(
        "/api/v1/auth/login",
        json={"username": "reader_v6", "password": "ReaderPassword#6"},
    )
    member_hdr = {"Authorization": f"Bearer {mem_login.json()['access_token']}"}

    kb_id = client.post(
        "/api/v1/spaces",
        headers=admin_hdr,
        json={"name": "同步测试库", "description": "v0.6 同步与渠道验收", "visibility": "restricted"},
    ).json()["kb_id"]
    client.post(
        f"/api/v1/spaces/{kb_id}/members",
        headers=admin_hdr,
        json={"user_id": member_id, "role": "reader"},
    )
    return app, client, cfg, data_dir, admin_hdr, member_hdr, member_id, kb_id


def test_n61_n62_n63_sources_sync_policy_and_persistent_queue(tmp_path: Path, monkeypatch):
    app, client, _cfg, _data_dir, admin_hdr, member_hdr, _member_id, kb_id = _setup_v6_app(tmp_path)

    _MockGitLabState.mode = "ok"
    _MockGitLabState.files = {
        "docs/guide.md": b"# GitLab Guide\n\nInitial hardware SOP v1.\n",
        "docs/faq.txt": b"FAQ v1: Reboot when error E-42 appears.\n",
    }
    server = HTTPServer(("127.0.0.1", 0), _LocalGitLabHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    monkeypatch.setenv("WIKIVELA_SRC_GL_LOCAL_TOKEN", "test-gitlab-tok")

    try:
        # N61: 创建数据源（无权限只读成员看不到配置）
        src_resp = client.post(
            "/api/v1/sources",
            headers=admin_hdr,
            json={
                "kb_id": kb_id,
                "name": "本地 GitLab 运维仓库",
                "connector_kind": "gitlab",
                "host": f"http://127.0.0.1:{port}",
                "root_id": "ops/docs",
                "branch_ref": "main",
                "credential_alias": "GL_LOCAL",
                "delete_policy": "quarantine",
            },
        )
        assert src_resp.status_code == 200
        src = src_resp.json()
        sid = src["source_id"]
        assert src["has_credential"] is True
        assert client.get("/api/v1/sources", headers=member_hdr).json() == []
        assert client.get(f"/api/v1/sources/{sid}", headers=member_hdr).status_code == 403

        # 连接测试 + 预读（预读绝不入库）
        tested = client.post(f"/api/v1/sources/{sid}/test", headers=admin_hdr).json()
        assert tested["ok"] is True
        assert tested["found"] == 2

        preview = client.post(f"/api/v1/sources/{sid}/preview", headers=admin_hdr).json()
        assert preview["found"] == 2
        assert client.get(f"/api/v1/spaces/{kb_id}/documents", headers=admin_hdr).json() == []

        # 首次同步（通过持久队列执行，带幂等 key）
        job1 = client.post(
            f"/api/v1/sources/{sid}/sync",
            headers=admin_hdr,
            json={"idempotency_key": "sync-once-1", "execute_now": True},
        ).json()
        assert job1["status"] == "succeeded"
        assert job1["result"]["counts"]["created"] == 2
        assert len(job1["events"]) >= 2

        # 相同 idempotency_key 重复触发只运行一次
        job1_dup = client.post(
            f"/api/v1/sources/{sid}/sync",
            headers=admin_hdr,
            json={"idempotency_key": "sync-once-1", "execute_now": True},
        ).json()
        assert job1_dup["job_id"] == job1["job_id"]

        # 原样重跑 -> 全部 unchanged
        job2 = client.post(
            f"/api/v1/sources/{sid}/sync",
            headers=admin_hdr,
            json={"execute_now": True},
        ).json()
        assert job2["result"]["counts"]["unchanged"] == 2
        assert job2["result"]["counts"]["created"] == 0

        # N63: 本地人工编辑保护 + 源端局部更新 + 源端删除隔离待确认
        items = client.get(f"/api/v1/sources/{sid}/items", headers=admin_hdr).json()
        faq_doc_id = next(i["doc_id"] for i in items if i["resource_ref"] == "docs/faq.txt")
        # 人工原地更新 faq.txt（source_origin='upload'）
        upd = client.post(
            f"/api/v1/documents/{faq_doc_id}/update",
            headers=admin_hdr,
            files={"file": ("faq.txt", b"Local manual edit must be protected.\n", "text/plain")},
            data={"title": "docs/faq.txt"},
        )
        assert upd.status_code in {200, 201}

        # 源端同时：修改 faq.txt（应被跳过保护）、移除 guide.md（应进入 quarantined）
        _MockGitLabState.files = {
            "docs/faq.txt": b"Remote overwrite attempt.\n",
        }
        job3 = client.post(
            f"/api/v1/sources/{sid}/sync",
            headers=admin_hdr,
            json={"execute_now": True},
        ).json()
        assert job3["result"]["counts"]["skipped_local_edit"] == 1
        assert job3["result"]["counts"]["quarantined"] == 1

        # 管理员确认删除被隔离条目
        items_after = client.get(f"/api/v1/sources/{sid}/items", headers=admin_hdr).json()
        quarantined_item = next(i for i in items_after if i["state"] == "quarantined")
        conf = client.post(
            f"/api/v1/sources/{sid}/items/{quarantined_item['item_id']}/confirm-delete",
            headers=admin_hdr,
        )
        assert conf.status_code == 200

        # N63: 源端不可达时中止，绝不把现有文档判为已删除
        _MockGitLabState.mode = "unreachable"
        job_fail = client.post(
            f"/api/v1/sources/{sid}/sync",
            headers=admin_hdr,
            json={"execute_now": True},
        ).json()
        assert job_fail["status"] == "failed"
        assert len(client.get(f"/api/v1/spaces/{kb_id}/documents", headers=admin_hdr).json()) == 1

        # N62: 租约超时重启恢复验证
        queue = JobQueueService(app.state.container)
        _MockGitLabState.mode = "ok"
        stuck = queue.enqueue(
            user=app.state.container.auth_repo.get_by_username("admin_v6"),
            job_type="source_sync",
            resource_key=f"source:{sid}",
            kb_id=kb_id,
            payload={"source_id": sid},
            trigger_mode="once",
        )
        with app.state.container.db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='running', attempt=1, lease_owner='crashed-worker', lease_expires_at='2020-01-01T00:00:00+00:00' WHERE job_id=?",
                (stuck["job_id"],),
            )
        recovered = queue.recover_expired_leases()
        assert recovered == 1
        ran = queue.process_one(worker_id="recovered-worker")
        assert ran is not None and ran["status"] == "succeeded"

        # N62: 周期配置自动联动队列（设置 3600s 自动生成 queued recurring 任务；暂停后自动取消）
        client.patch(
            f"/api/v1/sources/{sid}",
            headers=admin_hdr,
            json={"schedule_interval_sec": 3600, "enabled": True},
        )
        recurring_jobs = [
            j
            for j in client.get("/api/v1/jobs?status=queued", headers=admin_hdr).json()
            if j["resource_key"] == f"source:{sid}" and j["trigger_mode"] == "recurring"
        ]
        assert len(recurring_jobs) == 1

        client.patch(
            f"/api/v1/sources/{sid}",
            headers=admin_hdr,
            json={"enabled": False},
        )
        recurring_after_pause = [
            j
            for j in client.get("/api/v1/jobs?status=queued", headers=admin_hdr).json()
            if j["resource_key"] == f"source:{sid}" and j["trigger_mode"] == "recurring"
        ]
        assert recurring_after_pause == []

        # N65: 观测概览返回脱敏统计且未知费用如实返回 null
        overview = client.get("/api/v1/ops/overview", headers=admin_hdr).json()
        assert overview["summary"]["estimated_cost"] is None
        assert overview["summary"]["total_jobs"] >= 4
        assert client.get("/api/v1/ops/overview", headers=member_hdr).status_code == 403
    finally:
        _MockGitLabState.mode = "ok"
        server.shutdown()
        server.server_close()


def test_n64_api_keys_channels_signature_dedup_and_ratelimit(tmp_path: Path, monkeypatch):
    _app, client, _cfg, _data_dir, admin_hdr, _member_hdr, _member_id, kb_id = _setup_v6_app(tmp_path)

    # 上传一份文档并创建助手
    client.post(
        f"/api/v1/spaces/{kb_id}/documents/upload",
        headers=admin_hdr,
        files={
            "file": (
                "channel_sop.md",
                "# 渠道客服手册\n\n退款到账时间为 3 个工作日内原路退回。\n".encode("utf-8"),
                "text/markdown",
            )
        },
        data={"title": "渠道客服手册"},
    )
    agent_id = client.post(
        "/api/v1/agents",
        headers=admin_hdr,
        json={
            "name": "渠道客服助手",
            "scope_type": "kb_shared",
            "kb_ids": [kb_id],
            "allowed_tools": ["kb_search", "read_source"],
        },
    ).json()["agent_id"]

    # 1) 作用域 API Key：仅首次返回 raw_key，撤销后立即可拒
    created_key = client.post(
        "/api/v1/api-keys",
        headers=admin_hdr,
        json={
            "name": "CRM 调用密钥",
            "kb_ids": [kb_id],
            "agent_id": agent_id,
            "rate_limit_rpm": 2,
        },
    ).json()
    raw_key = created_key["raw_key"]
    assert raw_key.startswith("wv_")
    listed_keys = client.get("/api/v1/api-keys", headers=admin_hdr).json()
    assert "raw_key" not in listed_keys[0]

    ask1 = client.post(
        "/api/v1/open/ask",
        headers={"X-API-Key": raw_key},
        json={"query": "退款多久到账"},
    )
    assert ask1.status_code == 200
    assert "3 个工作日" in ask1.json()["answer"]

    # 限流测试（rpm=2，第 3 次返回 429）
    assert client.post("/api/v1/open/ask", headers={"X-API-Key": raw_key}, json={"query": "退款"}).status_code == 200
    assert client.post("/api/v1/open/ask", headers={"X-API-Key": raw_key}, json={"query": "退款"}).status_code == 429

    # 撤销后拒绝
    client.post(f"/api/v1/api-keys/{created_key['key_id']}/revoke", headers=admin_hdr)
    assert client.post("/api/v1/open/ask", headers={"X-API-Key": raw_key}, json={"query": "退款"}).status_code == 401

    # 2) 企业微信 & 飞书本地回调沙箱（验签 + 去重防重放）+ 网页嵌入（匿名禁下载）
    monkeypatch.setenv("WIKIVELA_CHANNEL_WECOM_TEST_SECRET", "wecom-secret-key")
    monkeypatch.setenv("WIKIVELA_CHANNEL_FEISHU_TEST_SECRET", "feishu-secret-key")

    wecom = client.post(
        "/api/v1/channels",
        headers=admin_hdr,
        json={
            "channel_type": "wecom_bot",
            "name": "企微客服机器人",
            "agent_id": agent_id,
            "kb_ids": [kb_id],
            "secret_alias": "WECOM_TEST",
        },
    ).json()
    feishu_chn = client.post(
        "/api/v1/channels",
        headers=admin_hdr,
        json={
            "channel_type": "feishu_bot",
            "name": "飞书客服机器人",
            "agent_id": agent_id,
            "kb_ids": [kb_id],
            "secret_alias": "FEISHU_TEST",
        },
    ).json()
    embed = client.post(
        "/api/v1/channels",
        headers=admin_hdr,
        json={
            "channel_type": "web_embed",
            "name": "官网帮助浮窗",
            "agent_id": agent_id,
            "kb_ids": [kb_id],
            "allow_anonymous": True,
        },
    ).json()

    # 企微无签名被拒 401
    raw_payload = json.dumps({"query": "退款多久到账", "session_id": "wc_u1", "event_id": "evt_1"}).encode("utf-8")
    assert (
        client.post(
            f"/api/v1/channels/{wecom['channel_id']}/webhook/wecom",
            content=raw_payload,
            headers={"Content-Type": "application/json"},
        ).status_code
        == 401
    )

    # 企微合法签名成功 + 重复 event_id 去重返回 deduplicated=True
    sig = _sign("wecom-secret-key", "1700000000", raw_payload)
    wc_ok = client.post(
        f"/api/v1/channels/{wecom['channel_id']}/webhook/wecom",
        content=raw_payload,
        headers={
            "Content-Type": "application/json",
            "X-WikiVela-Timestamp": "1700000000",
            "X-WikiVela-Signature": sig,
        },
    ).json()
    assert wc_ok["deduplicated"] is False
    assert wc_ok["citations"][0]["download_allowed"] is False

    wc_dup = client.post(
        f"/api/v1/channels/{wecom['channel_id']}/webhook/wecom",
        content=raw_payload,
        headers={
            "Content-Type": "application/json",
            "X-WikiVela-Timestamp": "1700000000",
            "X-WikiVela-Signature": sig,
        },
    ).json()
    assert wc_dup["deduplicated"] is True
    assert wc_dup["run_id"] == wc_ok["run_id"]

    # 飞书合法签名成功
    fs_payload = json.dumps({"query": "退款时间", "session_id": "fs_u1", "event_id": "evt_fs_1"}).encode("utf-8")
    fs_sig = _sign("feishu-secret-key", "1700000001", fs_payload)
    fs_ok = client.post(
        f"/api/v1/channels/{feishu_chn['channel_id']}/webhook/feishu",
        content=fs_payload,
        headers={
            "Content-Type": "application/json",
            "X-WikiVela-Timestamp": "1700000001",
            "X-WikiVela-Signature": fs_sig,
        },
    )
    assert fs_ok.status_code == 200

    # 匿名网页嵌入无需登录可查受限回答，且不含下载权限
    em_ok = client.post(
        f"/api/v1/channels/{embed['channel_id']}/embed/ask",
        json={"query": "退款时间", "session_id": "anon_1"},
    )
    assert em_ok.status_code == 200
    assert em_ok.json()["citations"][0]["download_allowed"] is False


def test_n66_backup_restore_and_legacy_db_migration(tmp_path: Path):
    """N66: 冷启动导入 -> 热备与 SHA-256 校验 -> 恢复至新目录 -> 旧库副本幂等迁移验证。"""
    _app, client, _cfg, data_dir, admin_hdr, _member_hdr, _member_id, kb_id = _setup_v6_app(tmp_path)

    up = client.post(
        f"/api/v1/spaces/{kb_id}/documents/upload",
        headers=admin_hdr,
        files={"file": ("backup_doc.md", "# 备份验证\n\n恢复后必须依然可查此段文字。\n".encode("utf-8"), "text/markdown")},
        data={"title": "备份验证"},
    )
    assert up.status_code in {200, 201}

    backup_dir = tmp_path / "backup_snap"
    restored_dir = tmp_path / "restored_data"

    manifest = backup_data_dir(data_dir, backup_dir)
    assert manifest["file_count"] >= 2
    assert verify_backup(backup_dir)["ok"] is True

    # 恢复到全新目录并冷启动验证数据完整可查
    res = restore_data_dir(backup_dir, restored_dir)
    assert res["ok"] is True

    restored_app = create_app(Settings(data_dir=str(restored_dir)))
    rclient = TestClient(restored_app)
    login = rclient.post("/api/v1/auth/login", json={"username": "admin_v6", "password": "AdminPassword#6"})
    assert login.status_code == 200
    rhdr = {"Authorization": f"Bearer {login.json()['access_token']}"}
    docs = rclient.get(f"/api/v1/spaces/{kb_id}/documents", headers=rhdr).json()
    assert len(docs) == 1
    assert docs[0]["title"] == "备份验证"

    # 模拟旧版库（删除 v0.5/v0.6 新表后的副本），验证幂等迁移不破坏既有表与数据
    legacy_dir = tmp_path / "legacy_copy"
    restore_data_dir(backup_dir, legacy_dir)
    conn = sqlite3.connect(legacy_dir / "wikivela.db")
    try:
        for tbl in ("agents", "agent_runs", "agent_approvals", "sync_sources", "sync_items", "jobs", "job_events", "api_keys", "channels"):
            conn.execute(f"DROP TABLE IF EXISTS {tbl}")
        conn.commit()
    finally:
        conn.close()

    migrated_app = create_app(Settings(data_dir=str(legacy_dir)))
    mclient = TestClient(migrated_app)
    mlogin = mclient.post("/api/v1/auth/login", json={"username": "admin_v6", "password": "AdminPassword#6"})
    assert mlogin.status_code == 200
    mhdr = {"Authorization": f"Bearer {mlogin.json()['access_token']}"}
    assert len(mclient.get(f"/api/v1/spaces/{kb_id}/documents", headers=mhdr).json()) == 1
    assert mclient.get("/api/v1/agents", headers=mhdr).status_code == 200
    assert mclient.get("/api/v1/sources", headers=mhdr).status_code == 200
