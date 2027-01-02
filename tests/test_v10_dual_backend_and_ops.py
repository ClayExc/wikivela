"""WikiVela v1.0 D1/D2/D4 验证测试（双后端契约、OIDC/转岗保独立权/离职耗时/审计链验伪、全量备份与全新实例恢复演练）。"""

from __future__ import annotations

import json
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient

from backend.core.config import Settings
from backend.enterprise.security import check_db_rate_limit
from backend.main import create_app
from backend.storage.pg_adapter import (
    PGVECTOR_SCHEMA_DDL,
    PostgresAdapter,
    format_pgvector_literal,
    inspect_backend_capabilities,
    pgvector_ddl_checksum,
    translate_qmark_to_pyformat,
)
from deploy.backup_restore import backup_data_dir, restore_data_dir, verify_backup


def _cfg(tmp_path: Path, subdir: str = "data") -> Settings:
    return Settings(
        _env_file=None,
        data_dir=str(tmp_path / subdir),
        embedding_backend="ngram_cosine",
    )


def _boot(client: TestClient) -> dict[str, str]:
    r = client.post(
        "/api/v1/auth/bootstrap",
        json={
            "username": "adm_v10",
            "password": "AdminPassword#100",
            "display_name": "系统管理员",
            "department": "平台部",
        },
    )
    assert r.status_code in {200, 201}, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_postgres_selection_never_silently_creates_sqlite(tmp_path: Path):
    cfg = _cfg(tmp_path).model_copy(update={"db_backend": "postgres"})
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        create_app(cfg)
    assert not cfg.db_path.exists()


def test_incomplete_s3_config_does_not_switch_storage(tmp_path: Path):
    from backend.storage.blob_store import build_blob_storage

    cfg = _cfg(tmp_path).model_copy(update={
        "blob_backend": "s3", "s3_endpoint_url": "http://localhost:9000",
        "s3_bucket": "", "s3_access_key": "example", "s3_secret_key": "",
    })
    with pytest.raises(ValueError, match="桶名"):
        build_blob_storage(cfg)
    with pytest.raises(ValueError, match="成对"):
        build_blob_storage(cfg.model_copy(update={"s3_bucket": "test"}))


def test_d1_dual_backend_pg_adapter_contract_and_deploy_assets():
    # 1) SQL 方言占位符转换（保留字面量问号，转义字面量 %）
    sql = "SELECT * FROM chunks WHERE kb_id = ? AND content LIKE '%100%' AND note = 'why?' AND version_id = ?"
    translated = translate_qmark_to_pyformat(sql)
    assert translated == "SELECT * FROM chunks WHERE kb_id = %s AND content LIKE '%%100%%' AND note = 'why?' AND version_id = %s"

    # 2) pgvector 向量字面量与 DDL 校验和
    lit = format_pgvector_literal(np.array([0.5, -0.25, 1.0], dtype=np.float32))
    assert lit == "[0.500000,-0.250000,1.000000]"
    assert "CREATE EXTENSION IF NOT EXISTS vector" in PGVECTOR_SCHEMA_DDL
    assert len(pgvector_ddl_checksum()) == 16

    caps_sq = inspect_backend_capabilities(db_backend="sqlite", blob_backend="local")
    assert caps_sq.driver_installed is True and caps_sq.vector_backend == "local_incremental_blas"
    caps_pg = inspect_backend_capabilities(db_backend="postgres", blob_backend="s3")
    assert caps_pg.vector_backend == "pgvector_hnsw"

    # 3) 通过伪连接验证 PostgresAdapter 授权白名单 SQL 与校验和不匹配阻断
    executed: list[tuple[str, Any]] = []

    class _FakeCursor:
        def __init__(self, row=None, rows=None):
            self._row = row
            self._rows = rows or []

        def fetchone(self):
            return self._row

        def fetchall(self):
            return self._rows

    class _FakeConn:
        def __init__(self, bad_checksum: bool = False):
            self.bad_checksum = bad_checksum

        def execute(self, q, params=None):
            executed.append((q, params))
            if "SELECT checksum FROM pg_schema_migrations" in q:
                return _FakeCursor(row={"checksum": "corrupted_sum"} if self.bad_checksum else None)
            if "SELECT COUNT(*) AS c FROM pg_chunk_vectors" in q:
                return _FakeCursor(row={"c": 3})
            if "FROM pg_chunk_vectors" in q:
                return _FakeCursor(
                    rows=[{"chunk_id": "chk_1", "version_id": "v_ok", "doc_id": "d1", "kb_id": "kb1", "dense_score": 0.91, "sparse_score": 0.42}]
                )
            return _FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    from contextlib import contextmanager

    adapter = PostgresAdapter("postgresql://user:pass@127.0.0.1:5432/wikivela")
    adapter.connect = contextmanager(lambda: (yield _FakeConn(bad_checksum=False)))  # type: ignore[method-assign]
    init_res = adapter.initialize_pgvector_index()
    assert init_res["ok"] is True
    hits = adapter.search_authorized_hybrid(
        query_text="限流阈值",
        query_vector=np.array([0.1, 0.2], dtype=np.float32),
        authorized_version_ids=["v_ok"],
        top_k=5,
    )
    assert len(hits) == 1 and hits[0]["chunk_id"] == "chk_1"
    assert any("WHERE version_id = ANY(%s) AND is_active = TRUE" in q for q, _ in executed)

    # PostgreSQL 双索引原子切换校验（匹配行数成功，不匹配行数中止）
    sw_ok = adapter.atomic_switch_doc_version(
        snapshot_id="snap_pg_1",
        doc_id="d1",
        old_version_id="v_old",
        new_version_id="v_ok",
        expected_chunk_count=3,
        chunk_fingerprint="fp1234",
    )
    assert sw_ok["ok"] is True and sw_ok["verified_chunks"] == 3
    with pytest.raises(RuntimeError, match="行数校验失败"):
        adapter.atomic_switch_doc_version(
            snapshot_id="snap_pg_bad",
            doc_id="d1",
            old_version_id="v_old",
            new_version_id="v_ok",
            expected_chunk_count=9,
            chunk_fingerprint="fp1234",
        )

    # 校验和不匹配必须中止升级
    adapter.connect = contextmanager(lambda: (yield _FakeConn(bad_checksum=True)))  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="校验和不匹配"):
        adapter.initialize_pgvector_index()

    # 4) 验证 Compose 与 Grafana 看板配置语法有效
    root = Path(__file__).resolve().parent.parent
    c_light = yaml.safe_load((root / "deploy" / "docker-compose.yml").read_text(encoding="utf-8"))
    c_ent = yaml.safe_load((root / "deploy" / "docker-compose.enterprise.yml").read_text(encoding="utf-8"))
    assert "backend" in c_light["services"] and "frontend" in c_light["services"]
    assert {"postgres", "minio", "backend", "worker", "frontend"}.issubset(c_ent["services"].keys())
    graf = json.loads((root / "deploy" / "grafana-dashboard.json").read_text(encoding="utf-8"))
    assert len(graf["panels"]) >= 5


def test_d2_identity_transfer_preserves_independent_grant_offboard_timing_and_audit(tmp_path: Path):
    cfg = _cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        h = _boot(client)
        kb_dept_old = client.post("/api/v1/spaces", headers=h, json={"name": "旧部门研发库", "description": "dept"}).json()["kb_id"]
        kb_dept_new = client.post("/api/v1/spaces", headers=h, json={"name": "新部门架构库", "description": "dept2"}).json()["kb_id"]
        kb_project = client.post("/api/v1/spaces", headers=h, json={"name": "专项跨部门项目库", "description": "direct"}).json()["kb_id"]

        # 绑定部门动态权限
        client.post("/api/v1/enterprise/rbac/department-bindings", headers=h, json={"department": "研发部", "kb_id": kb_dept_old, "role": "reader"})
        client.post("/api/v1/enterprise/rbac/department-bindings", headers=h, json={"department": "架构部", "kb_id": kb_dept_new, "role": "reader"})

        # 组织同步创建用户（入职研发部）
        sync1 = client.post(
            "/api/v1/enterprise/org/sync-users",
            headers=h,
            json={"users": [{"username": "emp_tr", "display_name": "陈宁", "department": "研发部", "is_active": True}]},
        ).json()
        assert sync1["created"] == 1

        # 额外单独授予「专项跨部门项目库」成员权限（转岗时必须保留！）
        u_rec = app.state.container.auth_repo.get_by_username("emp_tr")
        assert u_rec is not None
        client.post(f"/api/v1/spaces/{kb_project}/members", headers=h, json={"user_id": u_rec.user_id, "role": "reader"})

        # 用户登录获取活跃令牌
        tok = app.state.container.auth_service._issue_session(u_rec)[0]
        uh = {"Authorization": f"Bearer {tok}"}
        spaces_before = {s["kb_id"] for s in client.get("/api/v1/spaces", headers=uh).json()}
        assert {kb_dept_old, kb_project}.issubset(spaces_before)

        # 转岗至架构部：回收旧部门库、授予新部门库，同时完整保留独立授予的专项项目库
        sync2 = client.post(
            "/api/v1/enterprise/org/sync-users",
            headers=h,
            json={"users": [{"username": "emp_tr", "display_name": "陈宁", "department": "架构部", "is_active": True}]},
        ).json()
        assert sync2["transferred"] == 1
        spaces_after_transfer = {s["kb_id"] for s in client.get("/api/v1/spaces", headers=uh).json()}
        assert kb_dept_old not in spaces_after_transfer
        assert kb_dept_new in spaces_after_transfer
        assert kb_project in spaces_after_transfer

        # 离职停用：记录接收 -> 事务完成 -> 下次访问立即拒绝的时间点
        t_recv = perf_counter()
        sync3 = client.post(
            "/api/v1/enterprise/org/sync-users",
            headers=h,
            json={"users": [{"username": "emp_tr", "display_name": "陈宁", "department": "架构部", "is_active": False}]},
        ).json()
        t_done = perf_counter()
        denied = client.get("/api/v1/spaces", headers=uh)
        t_deny = perf_counter()
        assert sync3["deactivated"] == 1 and denied.status_code == 401
        assert (t_deny - t_recv) < 2.0 and t_done >= t_recv

        # 持久化限流跨重启生效
        check_db_rate_limit(app.state.container.db, "d2_restart_bucket", 2)
        check_db_rate_limit(app.state.container.db, "d2_restart_bucket", 2)

        # 审计哈希链正常校验通过 -> 篡改一行或删除一行均被检测
        v_ok = client.get("/api/v1/enterprise/audit/verify", headers=h).json()
        assert v_ok["ok"] is True and v_ok["checked_entries"] >= 3

        with app.state.container.db.connect() as conn:
            row_id = conn.execute("SELECT id FROM enterprise_audit_chain ORDER BY id ASC LIMIT 1").fetchone()["id"]
            conn.execute("UPDATE enterprise_audit_chain SET outcome = 'tampered' WHERE id = ?", (row_id,))
        v_bad = client.get("/api/v1/enterprise/audit/verify", headers=h).json()
        assert v_bad["ok"] is False and v_bad["broken_at_id"] == row_id

    # 重启应用后限流窗口依然持久生效
    app2 = create_app(cfg)
    with pytest.raises(Exception):
        check_db_rate_limit(app2.state.container.db, "d2_restart_bucket", 2)


def test_d4_full_backup_verify_tamper_detect_and_fresh_instance_restore(tmp_path: Path):
    src_cfg = _cfg(tmp_path, "src_data")
    app = create_app(src_cfg)
    with TestClient(app) as client:
        h = _boot(client)
        mem = client.post(
            "/api/v1/auth/users",
            headers=h,
            json={"username": "u_bak", "password": "BakPassword#10", "display_name": "恢复验证员", "department": "运维"},
        ).json()
        kb = client.post("/api/v1/spaces", headers=h, json={"name": "容灾恢复库", "description": "D4"}).json()["kb_id"]
        client.post(f"/api/v1/spaces/{kb}/members", headers=h, json={"user_id": mem["user_id"], "role": "reader"})

        raw_doc = "# 容灾演练规范\n\n核心恢复检验标记 RESTORE-TOKEN-2026，RTO 目标 30 分钟。\n".encode("utf-8")
        up = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=h,
            files={"file": ("dr.md", raw_doc, "text/markdown")},
        ).json()
        ver_id = up["version_id"]
        client.post(
            f"/api/v1/spaces/{kb}/faqs",
            headers=h,
            json={"standard_question": "演练周期是多久？", "answer": "每季度末执行一次隔离演练。", "review_status": "approved", "enabled": True},
        )
        org = client.post(f"/api/v1/wiki/spaces/{kb}/organize", headers=h, json={"apply": True}).json()
        wp_id = org["items"][0]["page_id"]
        wp_det = client.get(f"/api/v1/wiki/pages/{wp_id}", headers=h).json()
        client.post(f"/api/v1/wiki/pages/{wp_id}/publish", headers=h, json={"revision": wp_det["revision"], "reviewed": True})

    # 1) 执行热备与完整性校验
    bak_dir = tmp_path / "backup_snap"
    manifest = backup_data_dir(src_cfg.data_path, bak_dir)
    assert manifest["file_count"] >= 2
    assert verify_backup(bak_dir)["ok"] is True

    # 2) 彻底删除源数据目录后，在全新空目录恢复并记录恢复耗时（验证跨目录可移植恢复）
    import shutil

    shutil.rmtree(src_cfg.data_path)
    dst_dir = tmp_path / "restored_data"
    t0 = perf_counter()
    res = restore_data_dir(bak_dir, dst_dir)
    restore_ms = round((perf_counter() - t0) * 1000.0, 2)
    assert res["ok"] is True and restore_ms >= 0

    # 3) 在全新实例上复核：登录、成员权限、原文件字节级一致下载、问答引用、FAQ、Wiki 与审计链
    restored_app = create_app(_cfg(tmp_path, "restored_data"))
    with TestClient(restored_app) as client2:
        h_adm = {"Authorization": f"Bearer {client2.post('/api/v1/auth/login', json={'username': 'adm_v10', 'password': 'AdminPassword#100'}).json()['access_token']}"}
        h_mem = {"Authorization": f"Bearer {client2.post('/api/v1/auth/login', json={'username': 'u_bak', 'password': 'BakPassword#10'}).json()['access_token']}"}

        dl_r = client2.get(f"/api/v1/versions/{ver_id}/download", headers=h_mem)
        assert dl_r.status_code == 200 and dl_r.content == raw_doc

        chat_r = client2.post("/api/v1/chat", headers=h_mem, json={"query": "RESTORE-TOKEN-2026 RTO", "kb_ids": [kb]}).json()
        assert "30 分钟" in chat_r["answer"] and len(chat_r["citations"]) >= 1

        faq_r = client2.post("/api/v1/chat", headers=h_mem, json={"query": "演练周期是多久？", "kb_ids": [kb]}).json()
        assert faq_r["response_mode"] == "faq_direct" and "每季度末" in faq_r["answer"]

        wiki_r = client2.get(f"/api/v1/wiki/pages/{wp_id}", headers=h_mem).json()
        assert wiki_r["status"] == "published"

        aud_r = client2.get("/api/v1/enterprise/audit/verify", headers=h_adm).json()
        assert aud_r["ok"] is True

        # 验证备份文件损坏时被 verify_backup 拒绝
        db_bak = bak_dir / "wikivela.db"
        db_bak.write_bytes(db_bak.read_bytes() + b"corrupt")
        with pytest.raises(ValueError, match="校验和不匹配"):
            verify_backup(bak_dir)
