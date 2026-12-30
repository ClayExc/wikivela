"""WikiVela 首轮 12 题端到端验收测试（V1/V2/P1/P2/Q1/U1，每类两题）。

全部通过真实 FastAPI HTTP/SSE 接口、真实 PBKDF2 登录认证、真实 SQLite 存储与
真实文档入库管线执行，不使用任何模拟成功或硬编码答案。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.core.config import Settings
from backend.main import create_app
from scripts.seed_demo import DEMO_ACCOUNTS, seed_demo_data

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
SPEC = json.loads((SAMPLES / "acceptance_12_cases.json").read_text(encoding="utf-8"))
CASES_BY_ID = {c["id"]: c for c in SPEC["cases"]}


def _build_client(tmp_path: Path, *, with_failed_v2: bool = False) -> TestClient:
    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES, with_failed_v2=with_failed_v2)
    return TestClient(app)


def _login(client: TestClient, username: str) -> dict[str, str]:
    acct = next(a for a in DEMO_ACCOUNTS if a["username"] == username)
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": acct["username"], "password": acct["password"]},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _assert_no_forbidden(
    payload: dict,
    forbidden: list[str],
    forbidden_in_conclusion: list[str] | None = None,
) -> None:
    serialized = json.dumps(payload, ensure_ascii=False)
    for word in forbidden:
        assert word not in serialized, f"检测到禁止出现的信息 '{word}' 泄露: {serialized}"
    if forbidden_in_conclusion:
        conclusion_line = (payload.get("answer") or "").split("\n\n", 1)[0]
        outcomes = " ".join(
            ev.get("outcome_text", "") for ev in payload.get("rule_evaluations", [])
        )
        verdict_text = f"{conclusion_line} {outcomes}"
        for word in forbidden_in_conclusion:
            assert word not in verdict_text, f"结论部分出现矛盾判词 '{word}': {verdict_text}"


def _assert_contains_all(answer: str, expected_items: list[str]) -> None:
    for item in expected_items:
        assert item in answer, f"回答缺少预期关键信息 '{item}':\n{answer}"


def test_v1_cross_version_date_switch(tmp_path: Path) -> None:
    """V1-1 & V1-2：6000 元在 2026-06-30 与 2026-07-01 结论相反且各引对应版本。"""

    client = _build_client(tmp_path)
    emp_headers = _login(client, "employee")

    # V1-1: 2026-06-30 -> v1.0 (满 5000 元需总监审批)
    c1 = CASES_BY_ID["V1-1"]
    r1 = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={"query": c1["query"], "apply_date": c1["apply_date"], "kb_ids": ["kb-public"]},
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["status"] == c1["expected_status"]
    assert d1["response_mode"] == "retrieval_preview"
    assert d1["llm_verification_status"] == "unverified_no_llm"
    assert d1["citations"][0]["version_label"] == c1["expected_version"]
    assert c1["expected_clause_contains"] in d1["citations"][0]["clause_code"]
    assert d1["rule_evaluations"][0]["triggered"] is True
    _assert_contains_all(d1["answer"], c1["expected_answer_contains"])
    _assert_no_forbidden(d1, c1["forbidden_strings"], c1.get("forbidden_in_conclusion"))

    # 可直接打开引用原文段落核对
    chunk_resp = client.get(
        f"/api/v1/chunks/{d1['citations'][0]['chunk_id']}", headers=emp_headers
    )
    assert chunk_resp.status_code == 200
    assert "5000" in chunk_resp.json()["parent_content"]

    # V1-2: 2026-07-01 -> v2.0 (满 8000 元才需总监审批，6000 元无需)
    c2 = CASES_BY_ID["V1-2"]
    r2 = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={"query": c2["query"], "apply_date": c2["apply_date"], "kb_ids": ["kb-public"]},
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["status"] == c2["expected_status"]
    assert d2["citations"][0]["version_label"] == c2["expected_version"]
    assert c2["expected_clause_contains"] in d2["citations"][0]["clause_code"]
    assert d2["rule_evaluations"][0]["triggered"] is False
    _assert_contains_all(d2["answer"], c2["expected_answer_contains"])
    _assert_no_forbidden(d2, c2["forbidden_strings"])


def test_v2_amount_boundary_7999_vs_8000(tmp_path: Path) -> None:
    """V2-1 & V2-2：新版 7999 元不触发、8000 元恰好触发总监审批，并展示原文和生效日。"""

    client = _build_client(tmp_path)
    emp_headers = _login(client, "employee")

    for case_id in ("V2-1", "V2-2"):
        case = CASES_BY_ID[case_id]
        resp = client.post(
            "/api/v1/chat",
            headers=emp_headers,
            json={
                "query": case["query"],
                "apply_date": case["apply_date"],
                "kb_ids": ["kb-public"],
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["status"] == case["expected_status"]
        assert data["citations"][0]["version_label"] == case["expected_version"]
        assert data["citations"][0]["effective_from"] == "2026-07-01"
        assert data["rule_evaluations"][0]["triggered"] is case["expected_rule_triggered"]
        _assert_contains_all(data["answer"], case["expected_answer_contains"])
        _assert_no_forbidden(data, case["forbidden_strings"], case.get("forbidden_in_conclusion"))


def test_p1_role_isolation_finance_vs_employee(tmp_path: Path) -> None:
    """P1-1 & P1-2：财务可见专属附件与标记，普通员工回答/引用/清单/预览零泄露。"""

    client = _build_client(tmp_path)
    fin_headers = _login(client, "finance")
    emp_headers = _login(client, "employee")

    # P1-1: 财务查询 -> 可命中并打开财务专属附件
    c_fin = CASES_BY_ID["P1-1"]
    r_fin = client.post(
        "/api/v1/chat",
        headers=fin_headers,
        json={"query": c_fin["query"], "apply_date": c_fin["apply_date"]},
    )
    assert r_fin.status_code == 200, r_fin.text
    d_fin = r_fin.json()
    assert d_fin["status"] == "answered"
    assert len(d_fin["checklist"]) > 0
    _assert_contains_all(d_fin["answer"], c_fin["expected_answer_contains"])
    finance_citations = [c for c in d_fin["citations"] if c["kb_id"] == "kb-finance"]
    assert finance_citations, "财务应能引用财务专属库附件"
    fin_chunk_id = finance_citations[0]["chunk_id"]
    fin_preview = client.get(f"/api/v1/chunks/{fin_chunk_id}", headers=fin_headers)
    assert fin_preview.status_code == 200
    assert "FIN-AUDIT-MARK-902" in fin_preview.json()["parent_content"]

    # P1-2: 普通员工提完全相同问题 -> 零泄露财务附件
    c_emp = CASES_BY_ID["P1-2"]
    r_emp = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={"query": c_emp["query"], "apply_date": c_emp["apply_date"]},
    )
    assert r_emp.status_code == 200, r_emp.text
    d_emp = r_emp.json()
    assert d_emp["status"] == "answered"
    assert len(d_emp["checklist"]) > 0
    _assert_no_forbidden(d_emp, c_emp["forbidden_strings"])

    # 员工即使直接探测财务 chunk 或在请求中强行指定 kb-finance，也必须被服务端拦截
    assert client.get(f"/api/v1/chunks/{fin_chunk_id}", headers=emp_headers).status_code == 403
    forced = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={
            "query": c_emp["query"],
            "apply_date": c_emp["apply_date"],
            "kb_ids": ["kb-finance"],
        },
    )
    assert forced.status_code == 403
    _assert_no_forbidden(forced.json(), c_emp["forbidden_strings"])


def test_p2_revocation_blocks_reask_history_direct_citation_and_followup(
    tmp_path: Path,
) -> None:
    """P2-1 & P2-2：撤权后同问无缓存、旧会话整条隐藏、原引用直达 403、追问不泄露。"""

    client = _build_client(tmp_path)
    admin_headers = _login(client, "admin")
    fin_headers = _login(client, "finance")

    # 撤权前：财务先查询并取得会话 ID 与财务专属引用 ID
    c1 = CASES_BY_ID["P1-1"]
    before = client.post(
        "/api/v1/chat",
        headers=fin_headers,
        json={"query": c1["query"], "apply_date": c1["apply_date"]},
    )
    assert before.status_code == 200
    before_data = before.json()
    session_id = before_data["session_id"]
    fin_cit = next(c for c in before_data["citations"] if c["kb_id"] == "kb-finance")
    fin_chunk_id = fin_cit["chunk_id"]
    fin_version_id = fin_cit["version_id"]

    # 管理员撤销财务用户对 kb-finance 的权限
    revoke_resp = client.delete(
        "/api/v1/spaces/kb-finance/members/usr_finance",
        headers=admin_headers,
    )
    assert revoke_resp.status_code == 200, revoke_resp.text

    # P2-1：财务重新问同一问题 -> 无陈旧缓存，零财务内容
    p2_1 = CASES_BY_ID["P2-1"]
    after_reask = client.post(
        "/api/v1/chat",
        headers=fin_headers,
        json={"query": p2_1["query"], "apply_date": p2_1["apply_date"]},
    )
    assert after_reask.status_code == 200, after_reask.text
    _assert_no_forbidden(after_reask.json(), p2_1["forbidden_strings"])
    assert all(c["kb_id"] != "kb-finance" for c in after_reask.json()["citations"])

    # P2-2：重开旧会话 -> 依赖失权引用的助手回答整条隐藏
    p2_2 = CASES_BY_ID["P2-2"]
    reopened = client.get(f"/api/v1/sessions/{session_id}", headers=fin_headers)
    assert reopened.status_code == 200, reopened.text
    reopened_data = reopened.json()
    assistant_msgs = [m for m in reopened_data["messages"] if m["role"] == "assistant"]
    assert assistant_msgs and assistant_msgs[0]["redacted"] is True
    assert assistant_msgs[0]["citations"] == []
    _assert_no_forbidden(reopened_data, p2_2["forbidden_strings"])

    # P2-2：原引用段落直达与整篇文档原文接口均返回 403 且零泄露
    chunk_after = client.get(f"/api/v1/chunks/{fin_chunk_id}", headers=fin_headers)
    assert chunk_after.status_code == p2_2["expected_direct_chunk_http_status"]
    _assert_no_forbidden(chunk_after.json(), p2_2["forbidden_strings"])
    source_after = client.get(
        f"/api/v1/versions/{fin_version_id}/source", headers=fin_headers
    )
    assert source_after.status_code == 403
    _assert_no_forbidden(source_after.json(), p2_2["forbidden_strings"])

    # P2-2：在旧会话中追问受限标记（即使未传 apply_date）-> 忽略隐藏历史，返回证据不足且零泄露
    followup = client.post(
        "/api/v1/chat",
        headers=fin_headers,
        json={
            "query": p2_2["query"],
            "session_id": session_id,
        },
    )
    assert followup.status_code == 200, followup.text
    assert followup.json()["status"] == "insufficient_evidence"
    _assert_no_forbidden(followup.json(), p2_2["forbidden_strings"])


def test_q1_missing_date_clarification_and_insufficient_evidence(tmp_path: Path) -> None:
    """Q1-1 & Q1-2：缺申请日且跨版本结论相反时追问日期；无制度依据补贴拒答不编造。"""

    client = _build_client(tmp_path)
    emp_headers = _login(client, "employee")

    # Q1-1: 缺申请日 -> 追问申请日
    q1_1 = CASES_BY_ID["Q1-1"]
    r1 = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={"query": q1_1["query"], "kb_ids": ["kb-public"]},
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["status"] == q1_1["expected_status"]
    assert d1["clarification_prompt"] is not None
    _assert_contains_all(d1["answer"], q1_1["expected_answer_contains"])
    _assert_no_forbidden(d1, q1_1["forbidden_strings"])

    # 追问补充申请日 -> 沿用同一会话上下文得出准确结论，再换日期反转结论
    turn2 = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={
            "query": "申请日是 2026-07-01",
            "session_id": d1["session_id"],
            "kb_ids": ["kb-public"],
        },
    )
    assert turn2.status_code == 200
    assert turn2.json()["status"] == "answered"
    assert turn2.json()["rule_evaluations"][0]["triggered"] is False
    assert "无需总监审批" in turn2.json()["answer"]

    turn3 = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={
            "query": "那换成 2026-06-30 呢？",
            "session_id": d1["session_id"],
            "kb_ids": ["kb-public"],
        },
    )
    assert turn3.status_code == 200
    assert turn3.json()["status"] == "answered"
    assert turn3.json()["rule_evaluations"][0]["triggered"] is True
    assert "需要总监审批" in turn3.json()["answer"]

    # Q1-2: 无制度依据的补贴 -> 诚实拒答，不编造金额
    q1_2 = CASES_BY_ID["Q1-2"]
    r2 = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={
            "query": q1_2["query"],
            "apply_date": q1_2["apply_date"],
            "kb_ids": ["kb-public"],
        },
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["status"] == q1_2["expected_status"]
    assert d2["citations"] == []
    assert len(d2["missing_topics"]) > 0
    _assert_contains_all(d2["answer"], q1_2["expected_answer_contains"])
    _assert_no_forbidden(d2, q1_2["forbidden_strings"])


def test_u1_failed_version_protection_retry_and_duplicate_import(tmp_path: Path) -> None:
    """U1-1 & U1-2：新版解析失败不标已生效、不拿失效旧版冒充；重试成功后重复导入仅一份有效索引。"""

    client = _build_client(tmp_path, with_failed_v2=True)
    admin_headers = _login(client, "admin")
    emp_headers = _login(client, "employee")

    # 确认管理端可见 failed 状态及明确错误信息
    docs_before = client.get("/api/v1/spaces/kb-public/documents", headers=admin_headers)
    assert docs_before.status_code == 200
    failed_v2 = next(
        v for v in docs_before.json() if v["version_label"] == "v2.0"
    )
    assert failed_v2["index_status"] == "failed"
    assert "2026-13-45" in (failed_v2["error_message"] or "")

    # U1-1: 员工查 2026-07-15 -> 不得把失败 v2.0 标为生效，也不得退回已失效 v1.0 判“需要总监审批”
    u1_1 = CASES_BY_ID["U1-1"]
    r1 = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={
            "query": u1_1["query"],
            "apply_date": u1_1["apply_date"],
            "kb_ids": ["kb-public"],
        },
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["status"] == u1_1["expected_status"]
    assert d1["citations"] == []
    assert len(d1["unavailable_versions"]) == 1
    _assert_contains_all(d1["answer"], u1_1["expected_answer_contains"])
    _assert_no_forbidden(d1, u1_1["forbidden_strings"])

    # 但查询 2026-06-30（仍在 v1.0 有效期内）应照常按 v1.0 生效
    r_old_date = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={
            "query": "我提交一笔 6000 元差旅报销，需要总监审批吗？",
            "apply_date": "2026-06-30",
            "kb_ids": ["kb-public"],
        },
    )
    assert r_old_date.status_code == 200
    assert r_old_date.json()["status"] == "answered"
    assert r_old_date.json()["citations"][0]["version_label"] == "v1.0"

    # U1-2: 管理员使用正确 v2.0 文件重试失败版本 -> 成功转为 ready
    v2_bytes = (SAMPLES / "public_reimbursement_v2.md").read_bytes()
    retry_resp = client.post(
        f"/api/v1/versions/{failed_v2['version_id']}/retry",
        headers=admin_headers,
        files={"file": ("public_reimbursement_v2.md", v2_bytes, "text/markdown")},
    )
    assert retry_resp.status_code == 200, retry_resp.text
    assert retry_resp.json()["index_status"] == "ready"
    assert retry_resp.json()["attempt_count"] == 2

    # 再次重复导入完全相同的 v2.0 -> 409 幂等拦截
    dup_resp = client.post(
        "/api/v1/spaces/kb-public/documents/upload",
        headers=admin_headers,
        files={"file": ("public_reimbursement_v2.md", v2_bytes, "text/markdown")},
    )
    u1_2 = CASES_BY_ID["U1-2"]
    assert dup_resp.status_code == u1_2["expected_duplicate_upload_http_status"]
    assert dup_resp.json()["error"]["code"] == "DUPLICATE_DOCUMENT"

    # 确认仅有一份 ready 的 v2.0
    docs_after = client.get("/api/v1/spaces/kb-public/documents", headers=admin_headers).json()
    ready_v2_list = [
        v for v in docs_after if v["version_label"] == "v2.0" and v["index_status"] == "ready"
    ]
    assert len(ready_v2_list) == 1

    # 员工再查 2026-07-15 -> 唯一有效索引，无重复引用
    r2 = client.post(
        "/api/v1/chat",
        headers=emp_headers,
        json={
            "query": u1_2["query"],
            "apply_date": u1_2["apply_date"],
            "kb_ids": ["kb-public"],
        },
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["status"] == u1_2["expected_status"]
    assert d2["rule_evaluations"][0]["triggered"] is False
    _assert_contains_all(d2["answer"], u1_2["expected_answer_contains"])
    _assert_no_forbidden(d2, u1_2["forbidden_strings"])
    chunk_ids = [c["chunk_id"] for c in d2["citations"]]
    assert len(chunk_ids) == len(set(chunk_ids)), "存在重复引用分块"
