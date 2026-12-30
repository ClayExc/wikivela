"""安全边界、跨空间去重隔离、删除清理、流式引用过滤、口语/文号检索与重置脚本护栏测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.core.config import Settings
from backend.main import create_app
from backend.qa.citations import CitationStreamFilter, validate_citations
from scripts.reset_demo_data import reset_demo_data, verify_safe_demo_dir
from scripts.seed_demo import DEMO_ACCOUNTS, seed_demo_data

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"


def _login_headers(client: TestClient, username: str) -> dict[str, str]:
    pw = next(a["password"] for a in DEMO_ACCOUNTS if a["username"] == username)
    token = client.post(
        "/api/v1/auth/login", json={"username": username, "password": pw}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_cross_space_dedup_does_not_leak_restricted_document(tmp_path: Path) -> None:
    """在另一空间导入与受限空间内容完全相同的文件必须成功，绝不从去重提示泄露受限文档存在。"""

    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES)
    client = TestClient(app)
    admin_hdr = _login_headers(client, "admin")

    new_kb = client.post(
        "/api/v1/spaces",
        headers=admin_hdr,
        json={"name": "独立审计沙箱", "description": "隔离空间测试", "visibility": "restricted"},
    ).json()["kb_id"]

    # 与 kb-finance 中 finance_audit_attachment.md 字节完全一致，但导入到不同空间必须允许
    same_bytes = (SAMPLES / "finance_audit_attachment.md").read_bytes()
    resp = client.post(
        f"/api/v1/spaces/{new_kb}/documents/upload",
        headers=admin_hdr,
        files={"file": ("copied_attachment.md", same_bytes, "text/markdown")},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["index_status"] == "ready"


def test_delete_version_removes_searchability_and_chunk_access(tmp_path: Path) -> None:
    """删除版本后立即无法检索、也无法通过原 chunk_id 读取内容。"""

    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES)
    client = TestClient(app)
    admin_hdr = _login_headers(client, "admin")
    fin_hdr = _login_headers(client, "finance")

    before = client.post(
        "/api/v1/chat",
        headers=fin_hdr,
        json={
            "query": "大额报销复核抽检要点和财务材料清单",
            "apply_date": "2026-07-15",
        },
    ).json()
    fin_cit = next(c for c in before["citations"] if c["kb_id"] == "kb-finance")

    del_resp = client.delete(
        f"/api/v1/versions/{fin_cit['version_id']}", headers=admin_hdr
    )
    assert del_resp.status_code == 200

    # 原引用直达立即被拒
    assert (
        client.get(f"/api/v1/chunks/{fin_cit['chunk_id']}", headers=fin_hdr).status_code
        == 403
    )
    # 再次提问零财务附件
    after = client.post(
        "/api/v1/chat",
        headers=fin_hdr,
        json={
            "query": "大额报销复核抽检要点和财务材料清单",
            "apply_date": "2026-07-15",
        },
    ).json()
    assert "FIN-AUDIT-MARK-902" not in json.dumps(after, ensure_ascii=False)


def test_exact_policy_code_and_colloquial_paraphrase_retrieval(tmp_path: Path) -> None:
    """精确制度文号与口语化提问均能命中正确版本条款。"""

    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES)
    client = TestClient(app)
    emp_hdr = _login_headers(client, "employee")

    # 1) 精确制度文号检索
    r_exact = client.post(
        "/api/v1/chat",
        headers=emp_hdr,
        json={
            "query": "WV-FIN-REIMB 中一线城市差旅住宿费上限是多少？",
            "apply_date": "2026-07-15",
            "kb_ids": ["kb-public"],
        },
    )
    assert r_exact.status_code == 200
    assert r_exact.json()["status"] == "answered"
    assert "650" in json.dumps(r_exact.json(), ensure_ascii=False)

    # 2) 口语化改写检索
    r_colloquial = client.post(
        "/api/v1/chat",
        headers=emp_hdr,
        json={
            "query": "7月15日报销6000块要不要总监签字批？",
            "kb_ids": ["kb-public"],
        },
    )
    assert r_colloquial.status_code == 200
    data = r_colloquial.json()
    assert data["status"] == "answered"
    assert data["apply_date"] == "2026-07-15"
    assert data["rule_evaluations"][0]["triggered"] is False


def test_sse_stream_matches_sync_and_persists_once(tmp_path: Path) -> None:
    """SSE 流式入口返回 meta/delta/done 事件，且仅落库一条助手消息。"""

    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES)
    client = TestClient(app)
    emp_hdr = _login_headers(client, "employee")

    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        headers=emp_hdr,
        json={
            "query": "我提交一笔 8000 元差旅报销，需要总监审批吗？",
            "apply_date": "2026-07-15",
            "kb_ids": ["kb-public"],
        },
    ) as resp:
        assert resp.status_code == 200
        raw_text = "".join(resp.iter_text())

    assert "event: meta" in raw_text
    assert "event: delta" in raw_text
    assert "event: done" in raw_text

    done_line = [
        ln[6:]
        for ln in raw_text.splitlines()
        if ln.startswith("data: ")
    ][-1]
    done_payload = json.loads(done_line)
    assert done_payload["status"] == "answered"
    assert done_payload["rule_evaluations"][0]["triggered"] is True

    session_detail = client.get(
        f"/api/v1/sessions/{done_payload['session_id']}", headers=emp_hdr
    ).json()
    assert len(session_detail["messages"]) == 2  # 1 user + 1 assistant


def test_unsupported_format_rejected_clearly(tmp_path: Path) -> None:
    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES)
    client = TestClient(app)
    admin_hdr = _login_headers(client, "admin")

    formats = client.get("/api/v1/formats", headers=admin_hdr).json()
    by_ext = {f["extension"]: f["status"] for f in formats}
    assert by_ext["md"] == "supported"
    assert by_ext["txt"] == "supported"
    assert by_ext["pdf"] == "supported"
    assert by_ext["docx"] == "supported"
    assert by_ext["pptx"] == "planned"
    assert by_ext["xlsx"] == "planned"

    up = client.post(
        "/api/v1/spaces/kb-public/documents/upload",
        headers=admin_hdr,
        files={
            "file": (
                "slides.pptx",
                b"PK\x03\x04 dummy pptx",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
    )
    assert up.status_code == 400
    assert up.json()["error"]["code"] == "UNSUPPORTED_FORMAT"


def test_citation_stream_filter_handles_split_brackets() -> None:
    sf = CitationStreamFilter(source_count=2)
    out = sf.feed("根据条款 [1] 和 [") + sf.feed("99] 以及 [2]")
    tail, stats = sf.finish()
    full = out + tail
    assert full == "根据条款 [1] 和  以及 [2]"
    assert stats.valid == 2
    assert stats.removed_numbers == [99]

    v = validate_citations("结论 [1][3][0][2]", source_count=2)
    assert v.answer == "结论 [1][2]"
    assert v.removed_numbers == [3, 0]


def test_reset_demo_guard_blocks_external_or_unmarked_dirs(tmp_path: Path) -> None:
    # 拒绝重置仓库外目录
    with pytest.raises(RuntimeError, match="仓库外"):
        verify_safe_demo_dir(tmp_path / "outside_dir", repo_root=ROOT)

    # 拒绝重置缺少 demo_marker.json 的非空目录
    fake_repo = tmp_path / "repo"
    unmarked_data = fake_repo / "data"
    unmarked_data.mkdir(parents=True)
    (unmarked_data / "important.txt").write_text("do not delete", encoding="utf-8")
    with pytest.raises(RuntimeError, match="demo_marker.json"):
        verify_safe_demo_dir(unmarked_data, repo_root=fake_repo)

    # 标记合法的 WikiVela 演示目录允许安全重置
    cfg = Settings(data_dir=str(fake_repo / "demo_data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES)
    summary = reset_demo_data(cfg, repo_root=fake_repo)
    assert summary["newly_imported_count"] == 3


def test_same_day_conflicting_policies_flagged_for_human_confirmation(
    tmp_path: Path,
) -> None:
    """同一申请日两份有权查看的有效制度给出相反阈值结论时，应标为 conflict 并列出各方依据。"""

    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES)
    client = TestClient(app)
    admin_hdr = _login_headers(client, "admin")
    emp_hdr = _login_headers(client, "employee")

    conflicting_doc = """---
policy_code: WV-FIN-REIMB-BU
title: 研发事业部补充报销审批细则
version_label: v1.0
effective_from: 2026-07-01
effective_to: null
date_basis: 申请日
category: 部门细则
---

# 研发事业部补充报销审批细则

## 第一章 审批补充

### 1.1 补充阈值
自 2026-07-01 起，单笔报销金额满 4000 元（含 4000 元）须由总监审批；不满 4000 元由部门经理审批即可，无需总监审批。
""".encode("utf-8")

    up = client.post(
        "/api/v1/spaces/kb-public/documents/upload",
        headers=admin_hdr,
        files={"file": ("bu_reimb.md", conflicting_doc, "text/markdown")},
    )
    assert up.status_code == 201

    resp = client.post(
        "/api/v1/chat",
        headers=emp_hdr,
        json={
            "query": "我提交一笔 6000 元差旅报销，需要总监审批吗？",
            "apply_date": "2026-07-15",
            "kb_ids": ["kb-public"],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "conflict"
    assert len(data["rule_evaluations"]) == 2
    triggers = {ev["triggered"] for ev in data["rule_evaluations"]}
    assert triggers == {True, False}


def test_transient_parse_failure_recovers_via_plain_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """瞬时解析异常导致失败后，管理员不替换文件直接重试即可恢复为 ready。"""

    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES)
    client = TestClient(app)
    admin_hdr = _login_headers(client, "admin")

    new_kb = client.post(
        "/api/v1/spaces",
        headers=admin_hdr,
        json={"name": "瞬时重试测试库", "description": "U1 瞬时失败验证", "visibility": "restricted"},
    ).json()["kb_id"]

    from backend.services import document_service as doc_svc_mod

    real_parse = doc_svc_mod.parse_markdown_document
    calls = {"n": 0}

    def flaky_parse(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("模拟瞬时解析器超时")
        return real_parse(*args, **kwargs)

    monkeypatch.setattr(doc_svc_mod, "parse_markdown_document", flaky_parse)
    v2_bytes = (SAMPLES / "public_reimbursement_v2.md").read_bytes()

    first = client.post(
        f"/api/v1/spaces/{new_kb}/documents/upload",
        headers=admin_hdr,
        files={"file": ("reimb_v2.md", v2_bytes, "text/markdown")},
    )
    assert first.status_code == 201
    assert first.json()["index_status"] == "failed"
    version_id = first.json()["version_id"]

    retried = client.post(
        f"/api/v1/versions/{version_id}/retry",
        headers=admin_hdr,
    )
    assert retried.status_code == 200
    assert retried.json()["index_status"] == "ready"
    assert retried.json()["attempt_count"] == 2

    jobs = client.get(f"/api/v1/versions/{version_id}/jobs", headers=admin_hdr).json()
    assert len(jobs) == 2
    assert jobs[0]["status"] == "completed"
    assert jobs[1]["status"] == "failed"


def test_admin_can_toggle_extracted_rule_confirmation(tmp_path: Path) -> None:
    """管理员可在复核界面停用/重新确认已提取规则，并立即影响问答规则比较。"""

    cfg = Settings(data_dir=str(tmp_path / "data"))
    app = create_app(cfg)
    seed_demo_data(app.state.container, samples_dir=SAMPLES)
    client = TestClient(app)
    admin_hdr = _login_headers(client, "admin")
    emp_hdr = _login_headers(client, "employee")

    docs = client.get("/api/v1/spaces/kb-public/documents", headers=admin_hdr).json()
    v2 = next(d for d in docs if d["version_label"] == "v2.0")
    rules = client.get(f"/api/v1/versions/{v2['version_id']}/rules", headers=admin_hdr).json()
    threshold_rule = next(r for r in rules if r["rule_type"] == "threshold")

    # 停用规则后，不再触发自动阈值结论卡片
    disable = client.patch(
        f"/api/v1/versions/{v2['version_id']}/rules/{threshold_rule['rule_id']}",
        headers=admin_hdr,
        json={"confirmed": False},
    )
    assert disable.status_code == 200
    assert disable.json()["confirmed"] is False

    ans_disabled = client.post(
        "/api/v1/chat",
        headers=emp_hdr,
        json={
            "query": "新版制度下 8000 元需要总监审批吗？",
            "apply_date": "2026-07-15",
            "kb_ids": ["kb-public"],
        },
    ).json()
    assert ans_disabled["rule_evaluations"] == []

    # 重新确认启用后恢复确定性规则核验
    enable = client.patch(
        f"/api/v1/versions/{v2['version_id']}/rules/{threshold_rule['rule_id']}",
        headers=admin_hdr,
        json={"confirmed": True},
    )
    assert enable.status_code == 200
    ans_enabled = client.post(
        "/api/v1/chat",
        headers=emp_hdr,
        json={
            "query": "新版制度下 8000 元需要总监审批吗？",
            "apply_date": "2026-07-15",
            "kb_ids": ["kb-public"],
        },
    ).json()
    assert ans_enabled["rule_evaluations"][0]["triggered"] is True
