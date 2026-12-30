"""验证零业务硬编码：对全新非报销领域制度（采购审批制度）同样准确解析、切版本与判边界。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.core.config import Settings
from backend.main import create_app
from scripts.seed_demo import DEMO_ACCOUNTS, seed_demo_data


PROCUREMENT_V1 = """---
policy_code: WV-PROC-01
title: 研发设备采购审批制度
version_label: v1.0
effective_from: 2026-01-01
effective_to: 2026-08-31
date_basis: 采购申请日
category: 采购制度
---

# 研发设备采购审批制度（旧版）

## 第一章 审批权限

### 1.1 采购金额审批阈值
自 2026-01-01 至 2026-08-31，单次采购金额满 15000 元（含 15000 元）须由副总裁审批；不满 15000 元由采购经理审批即可，无需副总裁审批。
""".encode("utf-8")

PROCUREMENT_V2 = """---
policy_code: WV-PROC-01
title: 研发设备采购审批制度
version_label: v2.0
effective_from: 2026-09-01
effective_to: null
date_basis: 采购申请日
category: 采购制度
---

# 研发设备采购审批制度（新版）

## 第一章 审批权限

### 1.1 采购金额审批阈值
自 2026-09-01 起，单次采购金额满 25000 元（含 25000 元）须由副总裁审批；不满 25000 元由采购经理审批即可，无需副总裁审批。
""".encode("utf-8")


def test_generic_procurement_policy_works_without_hardcoding(tmp_path: Path) -> None:
    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container)
    client = TestClient(app)

    admin_pw = next(a["password"] for a in DEMO_ACCOUNTS if a["username"] == "admin")
    emp_pw = next(a["password"] for a in DEMO_ACCOUNTS if a["username"] == "employee")
    admin_hdr = {
        "Authorization": "Bearer "
        + client.post("/api/v1/auth/login", json={"username": "admin", "password": admin_pw}).json()["access_token"]
    }
    emp_hdr = {
        "Authorization": "Bearer "
        + client.post("/api/v1/auth/login", json={"username": "employee", "password": emp_pw}).json()["access_token"]
    }

    # 管理员新建采购空间并授权员工
    kb = client.post(
        "/api/v1/spaces",
        headers=admin_hdr,
        json={"name": "采购制度库", "description": "研发与行政采购制度", "visibility": "restricted"},
    )
    assert kb.status_code == 201
    kb_id = kb.json()["kb_id"]
    assert (
        client.post(
            f"/api/v1/spaces/{kb_id}/members",
            headers=admin_hdr,
            json={"user_id": "usr_employee", "role": "reader"},
        ).status_code
        == 200
    )

    for fname, body in (("proc_v1.md", PROCUREMENT_V1), ("proc_v2.md", PROCUREMENT_V2)):
        up = client.post(
            f"/api/v1/spaces/{kb_id}/documents/upload",
            headers=admin_hdr,
            files={"file": (fname, body, "text/markdown")},
        )
        assert up.status_code == 201
        assert up.json()["index_status"] == "ready"
        assert up.json()["rule_count"] >= 1

    # 1) 缺采购申请日 -> 自动追问“采购申请日”
    q_missing = client.post(
        "/api/v1/chat",
        headers=emp_hdr,
        json={"query": "单次采购 20000 元需要副总裁审批吗？", "kb_ids": [kb_id]},
    )
    assert q_missing.status_code == 200
    assert q_missing.json()["status"] == "needs_clarification"
    assert "采购申请日" in q_missing.json()["answer"]

    # 2) 2026-08-31 下 20000 元 >= 15000 元 -> 触发副总裁审批
    q_old = client.post(
        "/api/v1/chat",
        headers=emp_hdr,
        json={
            "query": "单次采购 20000 元需要副总裁审批吗？",
            "apply_date": "2026-08-31",
            "kb_ids": [kb_id],
        },
    )
    assert q_old.json()["rule_evaluations"][0]["triggered"] is True
    assert q_old.json()["citations"][0]["version_label"] == "v1.0"

    # 3) 2026-09-01 下 24999 元 < 25000 元 -> 不触发；25000 元 >= 25000 元 -> 触发
    q_24999 = client.post(
        "/api/v1/chat",
        headers=emp_hdr,
        json={
            "query": "单次采购 24999 元需要副总裁审批吗？",
            "apply_date": "2026-09-01",
            "kb_ids": [kb_id],
        },
    )
    assert q_24999.json()["rule_evaluations"][0]["triggered"] is False

    q_25000 = client.post(
        "/api/v1/chat",
        headers=emp_hdr,
        json={
            "query": "单次采购 25000 元需要副总裁审批吗？",
            "apply_date": "2026-09-01",
            "kb_ids": [kb_id],
        },
    )
    assert q_25000.json()["rule_evaluations"][0]["triggered"] is True
