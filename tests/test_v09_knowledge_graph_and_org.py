"""WikiVela v0.9 B1-B4 端到端测试（文件夹树、分块编辑/回滚、自维护 Wiki 保留人工修改与巡检、轻量图谱 RBAC 与 1-2 跳检索）。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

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
            "username": "adm_v9",
            "password": "AdminPassword#9",
            "display_name": "维拉管理员",
            "department": "平台部",
        },
    )
    assert r.status_code in {200, 201}, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_b1_folders_scoped_retrieval_and_chunk_edit_rollback_restart(tmp_path: Path):
    cfg = _cfg(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        h = _boot(client)
        kb = client.post("/api/v1/spaces", headers=h, json={"name": "研发规范库", "description": "B1"}).json()["kb_id"]

        # 1) 文件夹树（父/子目录）、移动、按目录筛选与检索范围收窄、删目录不删文档
        f_root = client.post(f"/api/v1/spaces/{kb}/folders", headers=h, json={"name": "架构规范"}).json()
        f_sub = client.post(
            f"/api/v1/spaces/{kb}/folders",
            headers=h,
            json={"name": "网关子目录", "parent_id": f_root["folder_id"]},
        ).json()
        d1 = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=h,
            files={"file": ("gw.md", "# 网关限流\n\n默认限流 1500 QPS，密钥标记 FOLDER-GW-01。\n".encode("utf-8"), "text/markdown")},
        ).json()
        d2 = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=h,
            files={"file": ("hr.md", "# 考勤手册\n\n弹性打卡窗口 09:00 至 10:30，标记 FOLDER-HR-02。\n".encode("utf-8"), "text/markdown")},
        ).json()

        mv = client.post(f"/api/v1/documents/{d1['doc_id']}/move-folder", headers=h, json={"folder_id": f_sub["folder_id"]})
        assert mv.status_code == 200

        # 按父目录递归筛选文档与检索：只能看到 gw.md，看不到 hr.md
        listed = client.get(f"/api/v1/spaces/{kb}/documents?folder_id={f_root['folder_id']}", headers=h).json()
        assert [x["doc_id"] for x in listed] == [d1["doc_id"]]

        chat_in = client.post("/api/v1/chat", headers=h, json={"query": "FOLDER-GW-01 限流", "kb_ids": [kb], "folder_id": f_root["folder_id"]}).json()
        assert "1500" in chat_in["answer"]
        c = app.state.container
        history_scope = dict(user=c.auth_repo.get_by_username("adm_v9"), session_id=chat_in["session_id"],
                             kb_ids=[kb], document_ids=[])
        assert c.qa_service._authorized_history_user_turns(**history_scope, folder_id=f_root["folder_id"])
        assert not c.qa_service._authorized_history_user_turns(**history_scope, folder_id=f_sub["folder_id"])
        assert not c.qa_service._authorized_history_user_turns(**history_scope)
        chat_out = client.post("/api/v1/chat", headers=h, json={"query": "FOLDER-HR-02 打卡", "kb_ids": [kb], "folder_id": f_root["folder_id"]}).json()
        assert "09:00" not in chat_out["answer"]

        empty = client.post(f"/api/v1/spaces/{kb}/folders", headers=h, json={"name": "空目录"}).json()
        for i, source in enumerate([None, d1["doc_id"], d2["doc_id"]]):
            question = f"如何申请第{i}类发布权限？"
            faq = client.post(f"/api/v1/spaces/{kb}/faqs", headers=h, json={
                "standard_question": question, "answer": f"流程编号 FAQ-{i}",
                "source_doc_id": source, "review_status": "approved", "enabled": True,
            })
            assert faq.status_code == 201, faq.text
            for folder, expected in [(None, True), (empty["folder_id"], False), (f_root["folder_id"], i == 1)]:
                response = client.post("/api/v1/chat", headers=h, json={
                    "query": question, "kb_ids": [kb], "folder_id": folder,
                })
                assert response.status_code == 200, response.text
                assert (response.json()["response_mode"] == "faq_direct") == expected
                assert (f"FAQ-{i}" in response.json()["answer"]) == expected

        # 删除文件夹后文档必须保留
        del_f = client.delete(f"/api/v1/folders/{f_root['folder_id']}", headers=h)
        assert del_f.status_code == 200
        assert len(client.get(f"/api/v1/spaces/{kb}/documents", headers=h).json()) == 2

        # 2) 分块在线编辑（409 乐观锁）、diff 比对、局部重索引即时可查、回滚与重启持久化
        chunks = client.get(f"/api/v1/versions/{d1['version_id']}/chunks", headers=h).json()["items"]
        cid = chunks[0]["chunk_id"]

        assert (
            client.patch(
                f"/api/v1/chunks/{cid}",
                headers=h,
                json={"content": "非法版本", "expected_revision": 99},
            ).status_code
            == 409
        )
        edited = client.patch(
            f"/api/v1/chunks/{cid}",
            headers=h,
            json={
                "content": "默认限流已人工修订为 4200 QPS，密钥标记 FOLDER-GW-01。",
                "expected_revision": 0,
                "change_note": "调整最新压测限额",
            },
        ).json()
        assert edited["current_revision"] == 1
        assert "1500" in edited["original_content"] and "4200" in edited["diff_vs_original"]

        # 编辑后无需重传整份文档，立即检索命中新值 4200
        q_edit = client.post("/api/v1/chat", headers=h, json={"query": "FOLDER-GW-01 限流", "kb_ids": [kb]}).json()
        assert "4200" in q_edit["answer"]

    # 重启进程后分块编辑依然持久生效，并可回滚至原文
    app2 = create_app(cfg)
    with TestClient(app2) as client2:
        tok = client2.post("/api/v1/auth/login", json={"username": "adm_v9", "password": "AdminPassword#9"}).json()["access_token"]
        h2 = {"Authorization": f"Bearer {tok}"}
        q_after_restart = client2.post("/api/v1/chat", headers=h2, json={"query": "FOLDER-GW-01 限流", "kb_ids": [kb]}).json()
        assert "4200" in q_after_restart["answer"]

        rb = client2.post(f"/api/v1/chunks/{cid}/rollback", headers=h2, json={"target_revision": 0, "expected_revision": 1}).json()
        assert rb["current_revision"] == 2 and "1500" in rb["current_content"]
        q_after_rb = client2.post("/api/v1/chat", headers=h2, json={"query": "FOLDER-GW-01 限流", "kb_ids": [kb]}).json()
        assert "1500" in q_after_rb["answer"]


def test_b2_b3_b4_stage_demo_wiki_manual_preserve_patrol_graph_rbac_and_multihop(tmp_path: Path):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        adm_h = _boot(client)
        mem = client.post(
            "/api/v1/auth/users",
            headers=adm_h,
            json={"username": "reader_v9", "password": "MemberPassword#9", "display_name": "受限成员", "department": "支持"},
        ).json()
        mem_tok = client.post("/api/v1/auth/login", json={"username": "reader_v9", "password": "MemberPassword#9"}).json()["access_token"]
        mem_h = {"Authorization": f"Bearer {mem_tok}"}

        kb_main = client.post("/api/v1/spaces", headers=adm_h, json={"name": "研发与值班库", "description": "B2-B4"}).json()["kb_id"]
        kb_sec = client.post("/api/v1/spaces", headers=adm_h, json={"name": "高密库", "description": "不可见"}).json()["kb_id"]
        client.post(f"/api/v1/spaces/{kb_main}/members", headers=adm_h, json={"user_id": mem["user_id"], "role": "reader"})

        # 导入相互关联的资料（NebulaGateway -> AuroraOnCall -> P0 应急桥接会）
        d_gw = client.post(
            f"/api/v1/spaces/{kb_main}/documents/upload",
            headers=adm_h,
            data={"tags": "发布治理"},
            files={
                "file": (
                    "gateway.md",
                    "# 网关发布规范\n\n## 依赖路由\n\n核心网关 NebulaGateway 上线前必须同步确认 AuroraOnCall 告警路由，默认限流 1800 QPS。\n".encode("utf-8"),
                    "text/markdown",
                )
            },
        ).json()
        d_oncall = client.post(
            f"/api/v1/spaces/{kb_main}/documents/upload",
            headers=adm_h,
            data={"tags": "发布治理"},
            files={
                "file": (
                    "oncall.md",
                    "# 值班响应手册\n\n## 应急升级\n\n值班体系 AuroraOnCall 收到告警后，P0 中断必须在 12 分钟内拉起应急桥接会。\n".encode("utf-8"),
                    "text/markdown",
                )
            },
        ).json()
        client.post(
            f"/api/v1/spaces/{kb_sec}/documents/upload",
            headers=adm_h,
            files={"file": ("top.md", "# 绝密架构\n\nSecretCoreEngine 连接 VaultBlackBox 密钥 9999。\n".encode("utf-8"), "text/markdown")},
        )

        # 1) B2: 自动整理主题 -> 人工修改一段 -> 更新源文档 -> 影响差异列出 -> 合并保留人工段落 -> 发布 -> 巡检复核
        org = client.post(f"/api/v1/wiki/spaces/{kb_main}/organize", headers=adm_h, json={"apply": True, "enabled": True}).json()
        page_id = org["items"][0]["page_id"]
        page_v1 = client.get(f"/api/v1/wiki/pages/{page_id}", headers=adm_h).json()

        manual_sentence = "【团队人工补充】每次网关灰度前必须由值班经理二次确认回滚脚本。"
        saved_manual = client.post(
            "/api/v1/wiki/drafts",
            headers=adm_h,
            json={
                "kb_id": kb_main,
                "page_id": page_id,
                "base_revision": page_v1["revision"],
                "title": page_v1["title"],
                "summary": page_v1["summary"],
                "content": page_v1["content"] + "\n\n" + manual_sentence,
                "source_refs": [
                    {
                        "ref_index": r["ref_index"],
                        "doc_id": r["doc_id"],
                        "version_id": r["version_id"],
                        "chunk_id": r["chunk_id"],
                    }
                    for r in page_v1["source_refs"]
                ],
                "related_page_ids": [],
            },
        ).json()
        client.post(f"/api/v1/wiki/pages/{page_id}/publish", headers=adm_h, json={"revision": saved_manual["revision"], "reviewed": True})

        # 更新网关文档到 v2.0（限流变为 3600 QPS）
        upd = client.post(
            f"/api/v1/documents/{d_gw['doc_id']}/update",
            headers=adm_h,
            files={
                "file": (
                    "gateway_v2.md",
                    "# 网关发布规范\n\n## 依赖路由\n\n核心网关 NebulaGateway 上线前必须同步确认 AuroraOnCall 告警路由，最新限流提升至 3600 QPS。\n".encode("utf-8"),
                    "text/markdown",
                )
            },
        ).json()
        assert upd["version_label"] == "v2.0"

        # 自动整理不得覆盖人工修订；impact-diffs 精确指出受影响主题与旧/新差异
        imp = client.get(f"/api/v1/wiki/spaces/{kb_main}/impact-diffs", headers=adm_h).json()
        assert imp["impacted_count"] >= 1
        item = next(i for i in imp["items"] if i["page_id"] == page_id)
        assert item["is_manually_edited"] is True
        assert any("3600" in d["new_excerpt"] for d in item["evidence_diffs"])

        # 巡检发现该过时主题 -> 执行保留人工编辑的来源更新合并 -> 发布新修订 -> 再次巡检清零
        pat1 = client.get(f"/api/v1/wiki/spaces/{kb_main}/patrol", headers=adm_h).json()
        assert pat1["open_issues"] >= 1
        merged = client.post(
            f"/api/v1/wiki/pages/{page_id}/apply-source-update",
            headers=adm_h,
            json={"expected_revision": item["revision"]},
        ).json()
        assert manual_sentence in merged["content"]
        assert "3600" in merged["content"]
        pub2 = client.post(
            f"/api/v1/wiki/pages/{page_id}/publish",
            headers=adm_h,
            json={"revision": merged["revision"], "reviewed": True},
        ).json()
        assert pub2["status"] == "published"

        pat2 = client.get(f"/api/v1/wiki/spaces/{kb_main}/patrol", headers=adm_h).json()
        assert all(i["issue_type"] != "outdated_wiki" for i in pat2["issues"])

        # 2) B3: 图谱节点/关系回源、重名区分、人工撤销与严格 RBAC（受限成员看不到高密库图谱）
        g_main = client.get(f"/api/v1/spaces/{kb_main}/graph", headers=mem_h).json()
        assert g_main["edge_count"] > 0
        assert any(n["name"] == "NebulaGateway" for n in g_main["nodes"])
        assert any(n["name"] == "AuroraOnCall" for n in g_main["nodes"])
        # 受限成员禁止访问未授权高密库图谱（403）
        assert client.get(f"/api/v1/spaces/{kb_sec}/graph", headers=mem_h).status_code == 403

        # 同名不同类型/消歧符支持与撤销错误关系
        ch_id = g_main["edges"][0]["source_chunk_id"]
        rel_new = client.post(
            f"/api/v1/spaces/{kb_main}/graph/relations",
            headers=adm_h,
            json={
                "source_name": "Mercury",
                "target_name": "AuroraOnCall",
                "relation_type": "告警上报",
                "source_chunk_id": ch_id,
                "source_type": "system",
                "source_disambiguator": "监控子系统",
                "source_aliases": ["水星监控"],
            },
        ).json()
        assert rel_new["relation_id"]
        client.post(f"/api/v1/graph/relations/{rel_new['relation_id']}/revoke", headers=adm_h)
        g_after_rev = client.get(f"/api/v1/spaces/{kb_main}/graph?q=Mercury", headers=adm_h).json()
        assert g_after_rev["edge_count"] == 0

        # 3) B4: 开启图谱检索后命中 1-2 跳跨文档实体链（NebulaGateway -> AuroraOnCall）且绝不越权
        chat_g = client.post(
            "/api/v1/chat",
            headers=mem_h,
            json={
                "query": "NebulaGateway 关联的值班应急桥接会要求几分钟内拉起？",
                "kb_ids": [kb_main],
                "enable_graph": True,
            },
        ).json()
        tr = chat_g["retrieval_trace"]
        assert tr["graph_applied"] is True
        assert len(tr["graph_hops"]) >= 1
        assert "12 分钟" in chat_g["answer"]
        assert "SecretCoreEngine" not in chat_g["answer"]
