"""WikiVela v0.10 C1-C4 端到端测试（规划并行与故障恢复、审批防漂移与回执、跨会话记忆隔离与遗忘、标准 MCP Server 交集鉴权）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.agents.llm_adapter import AgentModelTurn, ToolCallRequest
from backend.agents.runner import AgentService
from backend.core.config import Settings
from backend.main import create_app


def _cfg(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=str(tmp_path / "data"),
        embedding_backend="ngram_cosine",
    )


def _boot(client: TestClient) -> dict[str, str]:
    r = client.post(
        "/api/v1/auth/bootstrap",
        json={
            "username": "adm_v10",
            "password": "AdminPassword#10",
            "display_name": "平台管理员",
            "department": "平台部",
        },
    )
    assert r.status_code in {200, 201}, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_c1_c2_parallel_readonly_retry_replay_recovery_and_approval_antidrift(tmp_path: Path, monkeypatch):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        h = _boot(client)
        kb = client.post("/api/v1/spaces", headers=h, json={"name": "研发手册", "description": "C1-C2"}).json()["kb_id"]
        doc = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=h,
            files={"file": ("rel.md", "# 发布手册\n\n灰度比例 5% -> 25% -> 100%，观察 15 分钟。\n".encode("utf-8"), "text/markdown")},
        ).json()
        agent = client.post(
            "/api/v1/agents",
            headers=h,
            json={
                "name": "发布整理助手",
                "scope_type": "kb_shared",
                "kb_ids": [kb],
                "allowed_tools": ["kb_search", "read_source", "search_wiki", "create_draft_note"],
                "max_steps": 5,
            },
        ).json()

        # 1) C1: 模拟多工具并发只读调用 + 首次只读失败自动重试恢复 + 只读回放不重跑
        class _FakeAdapter:
            configured = True

            def __init__(self):
                self.turn = 0

            def complete_with_tools(self, *, messages, tools, timeout_seconds):
                self.turn += 1
                if self.turn == 1:
                    return AgentModelTurn(
                        content="",
                        tool_calls=[
                            ToolCallRequest(call_id="c1", name="kb_search", arguments={"query": "灰度比例"}, raw_arguments='{"query":"灰度比例"}'),
                            ToolCallRequest(call_id="c2", name="search_wiki", arguments={"query": "发布"}, raw_arguments='{"query":"发布"}'),
                        ],
                        prompt_tokens=80,
                        completion_tokens=20,
                        total_tokens=100,
                    )
                return AgentModelTurn(
                    content="已并行核查文档与 Wiki：灰度比例为 5% -> 25% -> 100% [1]。",
                    tool_calls=[],
                    prompt_tokens=60,
                    completion_tokens=30,
                    total_tokens=90,
                )

        # 注入 search_wiki 首次瞬时超时异常，验证第 2 次自动重试恢复
        import backend.agents.runner as runner_mod

        real_exec = runner_mod.execute_tool
        wiki_calls = {"n": 0}

        def _flaky_exec(**kwargs: Any):
            if kwargs.get("tool_name") == "search_wiki":
                wiki_calls["n"] += 1
                if wiki_calls["n"] == 1:
                    from backend.agents.tools import ToolExecOutcome

                    return ToolExecOutcome(
                        ok=False,
                        tool_name="search_wiki",
                        access="read",
                        summary="瞬时超时",
                        output_text="",
                        elapsed_ms=5.0,
                        error="transient timeout",
                    )
            return real_exec(**kwargs)

        monkeypatch.setattr(runner_mod, "execute_tool", _flaky_exec)
        c = app.state.container
        admin_rec = c.auth_repo.get_by_username("adm_v10")
        assert admin_rec is not None

        run = AgentService(c).start_run(
            user=admin_rec,
            agent_id=agent["agent_id"],
            query="汇总灰度策略",
            llm_adapter=_FakeAdapter(),  # type: ignore[arg-type]
        )
        assert run["status"] == "completed"
        assert any(s.get("parallel") is True for s in run["steps"])
        wiki_step = next(s for s in run["steps"] if s["tool"] == "search_wiki")
        assert wiki_step["status"] == "ok" and wiki_step["retries"] == 1
        assert len((run["usage"] or {}).get("plan", [])) >= 1

        # 只读回放绝不重新触发工具调用
        calls_before_replay = wiki_calls["n"]
        rep = client.get(f"/api/v1/agent-runs/{run['run_id']}/replay", headers=h).json()
        assert rep["read_only_replay"] is True and len(rep["steps"]) == 2
        assert wiki_calls["n"] == calls_before_replay

        # 模型仍在运行时触发回收，然后用户主动取消。模型的迟到结果不能改写终态。
        class CancelDuringCall:
            configured = True

            def complete_with_tools(self, **kwargs):
                with c.db.connect() as conn:
                    live = conn.execute("SELECT run_id FROM agent_runs WHERE status='running'").fetchone()
                assert client.post("/api/v1/agent-runs/recover-interrupted", headers=h).json()["recovered_count"] == 0
                AgentService(c).cancel_run(admin_rec, live["run_id"])
                return AgentModelTurn(content="迟到结果", tool_calls=[], prompt_tokens=1, completion_tokens=1, total_tokens=2)

        cancelled = AgentService(c).start_run(
            user=admin_rec, agent_id=agent["agent_id"], query="检查取消", llm_adapter=CancelDuringCall()
        )
        assert cancelled["status"] == "cancelled" and "迟到结果" not in cancelled["answer"]

        # 重启中断恢复：模拟遗留 running 运行，回收后标记 failed 且不自动执行写入
        with c.db.connect() as conn:
            conn.execute("UPDATE agent_runs SET status='running' WHERE run_id=?", (run["run_id"],))
        assert client.post("/api/v1/agent-runs/recover-interrupted", headers=h).json()["recovered_count"] == 0
        with c.db.connect() as conn:
            conn.execute("UPDATE agent_runs SET updated_at=datetime('now','-5 minutes') WHERE run_id=?", (run["run_id"],))
        recov = client.post("/api/v1/agent-runs/recover-interrupted", headers=h).json()
        assert recov["recovered_count"] == 1
        assert client.get(f"/api/v1/agent-runs/{run['run_id']}", headers=h).json()["status"] == "failed"

        monkeypatch.setattr(runner_mod, "execute_tool", real_exec)

        # 2) C2: 审批防漂移（待审批期间源文档更新 -> 旧审批自动失效返回 409）+ 拒绝不写 + 重复确认只写一次
        run_prop = client.post(
            "/api/v1/agent-runs",
            headers=h,
            json={"agent_id": agent["agent_id"], "query": "请生成草稿：灰度策略", "propose_draft_title": "灰度整理草稿"},
        ).json()
        assert run_prop["status"] == "awaiting_approval"
        apr_id = run_prop["approvals"][0]["approval_id"]

        # 源文档在审批前被更新到 v2.0 -> 旧审批快照指纹漂移，确认必须被 409 拦截
        client.post(
            f"/api/v1/documents/{doc['doc_id']}/update",
            headers=h,
            files={"file": ("rel_v2.md", "# 发布手册\n\n灰度比例更新为 10% -> 50% -> 100%。\n".encode("utf-8"), "text/markdown")},
        )
        drift_resp = client.post(
            f"/api/v1/agent-runs/{run_prop['run_id']}/approvals/{apr_id}",
            headers=h,
            json={"decision": "approve"},
        )
        assert drift_resp.status_code == 409

        # 重新基于新版发起审批 -> 批准后仅写入一次，重复确认幂等不重生成
        run_prop2 = client.post(
            "/api/v1/agent-runs",
            headers=h,
            json={"agent_id": agent["agent_id"], "query": "请生成草稿：新版灰度", "propose_draft_title": "新版灰度草稿"},
        ).json()
        apr_id2 = run_prop2["approvals"][0]["approval_id"]
        ok1 = client.post(f"/api/v1/agent-runs/{run_prop2['run_id']}/approvals/{apr_id2}", headers=h, json={"decision": "approve"})
        ok2 = client.post(f"/api/v1/agent-runs/{run_prop2['run_id']}/approvals/{apr_id2}", headers=h, json={"decision": "approve"})
        assert ok1.status_code == 200 and ok2.status_code == 200
        pages = client.get(f"/api/v1/wiki/spaces/{kb}", headers=h).json()
        assert len([p for p in pages if p["title"] == "新版灰度草稿"]) == 1


def test_c3_c4_cross_session_memory_isolation_and_standard_mcp_server(tmp_path: Path):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        adm_h = _boot(client)
        u1 = client.post(
            "/api/v1/auth/users",
            headers=adm_h,
            json={"username": "u_alice", "password": "UserPassword#10", "display_name": "林清", "department": "研发"},
        ).json()
        u2 = client.post(
            "/api/v1/auth/users",
            headers=adm_h,
            json={"username": "u_bob", "password": "UserPassword#10", "display_name": "张远", "department": "运营"},
        ).json()
        h_alice = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'u_alice', 'password': 'UserPassword#10'}).json()['access_token']}"}
        h_bob = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'u_bob', 'password': 'UserPassword#10'}).json()['access_token']}"}

        kb = client.post("/api/v1/spaces", headers=adm_h, json={"name": "研发核心库", "description": "C3-C4"}).json()["kb_id"]
        client.post(f"/api/v1/spaces/{kb}/members", headers=adm_h, json={"user_id": u1["user_id"], "role": "reader"})
        up = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=adm_h,
            files={"file": ("sla.md", "# SLA规范\n\nP0 故障响应上限 15 分钟，代号 MCP-SLA-99。\n".encode("utf-8"), "text/markdown")},
        ).json()
        chunks = client.get(f"/api/v1/versions/{up['version_id']}/chunks", headers=adm_h).json()["items"]
        cid = chunks[0]["chunk_id"]
        client.post(
            f"/api/v1/spaces/{kb}/faqs",
            headers=adm_h,
            json={"standard_question": "测试库怎么申请？", "answer": "提交 DBA 只读工单。", "review_status": "approved", "enabled": True},
        )
        org = client.post(f"/api/v1/wiki/spaces/{kb}/organize", headers=adm_h, json={"apply": True}).json()
        wp_id = org["items"][0]["page_id"]
        wp_det = client.get(f"/api/v1/wiki/pages/{wp_id}", headers=adm_h).json()
        client.post(f"/api/v1/wiki/pages/{wp_id}/publish", headers=adm_h, json={"revision": wp_det["revision"], "reviewed": True})

        agent = client.post(
            "/api/v1/agents",
            headers=adm_h,
            json={"name": "研发只读助手", "scope_type": "kb_shared", "kb_ids": [kb], "allowed_tools": ["kb_search"]},
        ).json()

        # 1) C3: Alice 保存绑定来源的长期记忆 -> 新会话自动注入 -> Bob 完全不可见 -> 遗忘后彻底停止注入
        mem = client.post(
            "/api/v1/memories",
            headers=h_alice,
            json={"memory_type": "preference", "kb_id": kb, "source_chunk_id": cid, "content": "回答请优先附带工单编号与响应时间", "source_note": "研发周会约定"},
        ).json()
        assert mem["access_valid"] is True
        assert client.get("/api/v1/memories", headers=h_bob).json()["memories"] == []

        run_s2 = client.post(
            "/api/v1/agent-runs",
            headers=h_alice,
            json={"agent_id": agent["agent_id"], "session_id": "brand_new_session", "query": "P0 故障响应上限"},
        ).json()
        assert any(m["memory_id"] == mem["memory_id"] for m in run_s2["usage"]["applied_memories"])

        # 遗忘该记忆后，新会话绝不再注入
        client.delete(f"/api/v1/memories/{mem['memory_id']}", headers=h_alice)
        run_s3 = client.post(
            "/api/v1/agent-runs",
            headers=h_alice,
            json={"agent_id": agent["agent_id"], "session_id": "after_forget_session", "query": "P0 故障响应上限"},
        ).json()
        assert run_s3["usage"]["applied_memories"] == []

        # 再建一条记忆，随后撤权 Alice 对 kb 的访问权 -> 记忆失效且不再注入
        mem2 = client.post(
            "/api/v1/memories",
            headers=h_alice,
            json={"memory_type": "fact", "kb_id": kb, "content": "核心SLA为15分钟"},
        ).json()

        # 2) C4: 标准 MCP Server 客户端完整流程（initialize -> tools/list -> 4 tools/call -> 撤权拦截 -> 吊销拦截）
        tok_resp = client.post(
            "/api/v1/mcp/tokens",
            headers=h_alice,
            json={"name": "AliceIDE", "kb_ids": [kb], "expires_days": 7},
        ).json()
        mcp_h = {"Authorization": f"Bearer {tok_resp['raw_token']}"}

        r_init = client.post("/api/v1/mcp", headers=mcp_h, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).json()
        assert r_init["result"]["serverInfo"]["name"] == "WikiVela-MCP-Server"

        r_list = client.post("/api/v1/mcp", headers=mcp_h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}).json()
        tool_names = {t["name"] for t in r_list["result"]["tools"]}
        assert tool_names == {"search_knowledge", "read_source", "query_wiki", "ask_faq"}

        r_search = client.post("/api/v1/mcp", headers=mcp_h, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_knowledge", "arguments": {"query": "MCP-SLA-99"}}}).json()
        assert r_search["result"]["isError"] is False and "15 分钟" in r_search["result"]["content"][0]["text"]

        r_read = client.post("/api/v1/mcp", headers=mcp_h, json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "read_source", "arguments": {"chunk_id": cid}}}).json()
        assert r_read["result"]["isError"] is False and "MCP-SLA-99" in r_read["result"]["content"][0]["text"]

        r_wiki = client.post("/api/v1/mcp", headers=mcp_h, json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "query_wiki", "arguments": {"query": ""}}}).json()
        assert r_wiki["result"]["isError"] is False and len(r_wiki["result"]["structuredContent"]["pages"]) >= 1

        r_faq = client.post("/api/v1/mcp", headers=mcp_h, json={"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "ask_faq", "arguments": {"query": "测试库怎么申请？"}}}).json()
        assert r_faq["result"]["isError"] is False and "DBA 只读工单" in r_faq["result"]["content"][0]["text"]

        # 撤权 Alice 对 kb 的成员权限 -> 记忆与 MCP 令牌立即失效（交集为空，无法取用失权资料）
        client.delete(f"/api/v1/spaces/{kb}/members/{u1['user_id']}", headers=adm_h)
        mems_after_revoke = client.get("/api/v1/memories", headers=h_alice).json()["memories"]
        m2_view = next(m for m in mems_after_revoke if m["memory_id"] == mem2["memory_id"])
        assert m2_view["access_valid"] is False and "15分钟" not in m2_view["content"]

        r_revoked = client.post("/api/v1/mcp", headers=mcp_h, json={"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "search_knowledge", "arguments": {"query": "MCP-SLA-99"}}}).json()
        assert r_revoked["result"]["isError"] is True and "交集为空" in r_revoked["result"]["content"][0]["text"]

        # 吊销 MCP 令牌 -> 直接返回 JSON-RPC -32001 鉴权错误
        client.post(f"/api/v1/mcp/tokens/{tok_resp['token_id']}/revoke", headers=h_alice)
        r_dead = client.post("/api/v1/mcp", headers=mcp_h, json={"jsonrpc": "2.0", "id": 8, "method": "tools/list", "params": {}}).json()
        assert r_dead["error"]["code"] == -32001
