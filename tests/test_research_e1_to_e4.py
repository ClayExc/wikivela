"""WikiVela E1–E4 金融研究助手与高级检索/引用校验/变更追踪/双索引原子切换全链路验证测试。"""

from __future__ import annotations

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backend.core.config import Settings
from backend.main import create_app
from backend.qa.citation_verifier import verify_answer_claims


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
            "username": "adm_res",
            "password": "AdminPassword#100",
            "display_name": "投研平台管理员",
            "department": "研究所",
        },
    )
    assert r.status_code in {200, 201}, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _make_financial_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "利润表对比"
    ws.append(["单位：亿元"])
    ws.append(["指标", "2025Q3", "", "2025前三季度", ""])
    ws.append(["项目", "单季", "单季同比", "累计", "累计同比"])
    ws.append(["营业收入", "412.5", "18.2%", "1180.0", "15.4%"])
    ws.append(["归母净利润", "58.6", "22.1%", "162.4", "19.8%"])
    ws.append(["扣非归母净利润", "54.2", "20.5%", "151.0", "18.1%"])
    ws.append(["注1：2025年7月起新增并表华东储能子公司，合并范围变更影响单季营收约12亿元。"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_e1_peer_grouped_recall_followup_and_financial_table_metadata(tmp_path: Path):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        h = _boot(client)
        kb = client.post("/api/v1/spaces", headers=h, json={"name": "新能源投研库", "description": "E1"}).json()["kb_id"]

        # 1) 校验模型预设含 DeepSeek-V4-Flash 与 Qwen3-Reranker
        presets = client.get("/api/v1/research/presets", headers=h).json()
        assert "deepseek-v4-flash" in presets["chat_presets"]
        assert "qwen3-reranker" in presets["reranker_presets"]

        # 2) 解析含多级表头、单位、脚注、单季与累计数据的 Excel 财报（同时保留传统上传端点格式白名单契约）
        from backend.ingestion.enterprise_parsers import parse_xlsx_document

        xlsx_bytes = _make_financial_xlsx()
        parsed_x = parse_xlsx_document(xlsx_bytes, filename="星辰电池_2025Q3财务表.xlsx")
        assert parsed_x.chunks, "Excel 分块不能为空"
        body = parsed_x.chunks[0].content
        assert "2025Q3 > 单季" in body and "2025前三季度 > 累计" in body
        assert "单位：亿元" in body and "注1：2025年7月起新增并表华东储能子公司" in body
        assert "含单季与累计" in body

        # 3) 上传同业对比语料：星辰电池 5 篇高频文档 + 远景能源 1 篇文档，验证按公司分组召回不让单家企业霸榜
        for i in range(5):
            r_doc = client.post(
                f"/api/v1/spaces/{kb}/documents/upload",
                headers=h,
                files={
                    "file": (
                        f"星辰电池_2025Q3深度_{i}.md",
                        f"# 星辰电池 2025Q3 毛利率与营收分析 {i}\n\n星辰电池 2025Q3 单季毛利率为 26.8%，扣非归母净利润 54.2 亿元。\n".encode("utf-8"),
                        "text/markdown",
                    )
                },
            ).json()
            client.put(
                f"/api/v1/research/documents/{r_doc['doc_id']}/meta",
                headers=h,
                json={"doc_type": "financial_report", "company": "星辰电池", "reporting_period": "2025Q3", "published_at": "2025-10-28"},
            )

        peer_doc = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=h,
            files={
                "file": (
                    "远景能源_2025Q3财报.md",
                    "# 远景能源 2025Q3 业绩摘要\n\n远景能源 2025Q3 单季毛利率为 21.4%，扣非归母净利润 19.6 亿元。\n".encode("utf-8"),
                    "text/markdown",
                )
            },
        ).json()
        client.put(
            f"/api/v1/research/documents/{peer_doc['doc_id']}/meta",
            headers=h,
            json={"doc_type": "financial_report", "company": "远景能源", "reporting_period": "2025Q3", "published_at": "2025-10-29"},
        )

        # 第一轮同业对比：必须同时覆盖「星辰电池」与「远景能源」
        c1 = client.post(
            "/api/v1/chat",
            headers=h,
            json={"query": "对比星辰电池和远景能源 2025Q3 毛利率", "kb_ids": [kb]},
        ).json()
        assert c1["status"] == "answered"
        tr1 = c1["retrieval_trace"]
        assert set(tr1["covered_entities"]) == {"星辰电池", "远景能源"}
        cit_titles = {c["doc_title"] for c in c1["citations"]}
        assert any("星辰电池" in t for t in cit_titles) and any("远景能源" in t for t in cit_titles)

        # 第二轮追问省略公司和报告期：自动补全两家公司与 2025Q3 并同时召回两家扣非归母净利润
        c2 = client.post(
            "/api/v1/chat",
            headers=h,
            json={"query": "那它们的扣非归母净利润呢？", "kb_ids": [kb], "session_id": c1["session_id"]},
        ).json()
        assert c2["status"] == "answered"
        assert c2["resolved_context"]["carried_from_history"] is True
        assert set(c2["resolved_context"]["companies"]) == {"星辰电池", "远景能源"}
        assert "2025Q3" in c2["resolved_context"]["reporting_periods"]
        assert "54.2" in c2["answer"] and "19.6" in c2["answer"]


def test_e2_recipient_acl_as_of_time_dual_track_and_claim_verification(tmp_path: Path):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        h_adm = _boot(client)
        # 创建受限成员（仅能看公开研究库，不能看高密投研库）
        mem = client.post(
            "/api/v1/auth/users",
            headers=h_adm,
            json={"username": "sales_ext", "password": "SalesPassword#1", "display_name": "机构销售", "department": "机构业务"},
        ).json()
        h_mem = {
            "Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'sales_ext', 'password': 'SalesPassword#1'}).json()['access_token']}"
        }

        kb_pub = client.post("/api/v1/spaces", headers=h_adm, json={"name": "公开投研库", "description": "pub"}).json()["kb_id"]
        kb_sec = client.post("/api/v1/spaces", headers=h_adm, json={"name": "高密内参库", "description": "sec"}).json()["kb_id"]
        client.post(f"/api/v1/spaces/{kb_pub}/members", headers=h_adm, json={"user_id": mem["user_id"], "role": "reader"})

        # 上传高密文档
        sec_doc = client.post(
            f"/api/v1/spaces/{kb_sec}/documents/upload",
            headers=h_adm,
            files={"file": ("内参.md", "# 华光精密内部风险\n\n高密标记 SECRET-ALPHA-999，大客户停单预警。\n".encode("utf-8"), "text/markdown")},
        ).json()
        assert sec_doc["doc_id"]

        # 上传公开库时间线：10-15 旧点评 -> 10-28 新财报 -> 11-02 未来点评
        d_old_comm = client.post(
            f"/api/v1/spaces/{kb_pub}/documents/upload",
            headers=h_adm,
            files={"file": ("华光精密_1015点评.md", "# 华光精密 2025Q3 前瞻点评\n\n电子研究组预计 2025E 归母净利润 12.0 亿元，维持「买入」评级。\n".encode("utf-8"), "text/markdown")},
        ).json()
        client.put(
            f"/api/v1/research/documents/{d_old_comm['doc_id']}/meta",
            headers=h_adm,
            json={"doc_type": "research_commentary", "company": "华光精密", "research_team": "电子研究组", "reporting_period": "2025E", "published_at": "2025-10-15"},
        )

        d_new_rep = client.post(
            f"/api/v1/spaces/{kb_pub}/documents/upload",
            headers=h_adm,
            files={"file": ("华光精密_2025Q3财报.md", "# 华光精密 2025年三季报\n\n2025Q3 单季营业收入 35.8 亿元，归母净利润 2.1 亿元（低于市场预期）。\n".encode("utf-8"), "text/markdown")},
        ).json()
        client.put(
            f"/api/v1/research/documents/{d_new_rep['doc_id']}/meta",
            headers=h_adm,
            json={"doc_type": "financial_report", "company": "华光精密", "reporting_period": "2025Q3", "published_at": "2025-10-28"},
        )

        d_future_comm = client.post(
            f"/api/v1/spaces/{kb_pub}/documents/upload",
            headers=h_adm,
            files={"file": ("华光精密_1102点评.md", "# 华光精密三季报正式点评\n\n未来标记 FUTURE-COMMENT-NOV02：电子研究组将 2025E 归母净利润下调至 9.5 亿元，维持「买入」评级。\n".encode("utf-8"), "text/markdown")},
        ).json()
        client.put(
            f"/api/v1/research/documents/{d_future_comm['doc_id']}/meta",
            headers=h_adm,
            json={"doc_type": "research_commentary", "company": "华光精密", "research_team": "电子研究组", "reporting_period": "2025E", "published_at": "2025-11-02"},
        )

        # 1) 未知外发受众必须拒答，绝不泄露受限内容
        r_unk = client.post(
            "/api/v1/chat",
            headers=h_adm,
            json={"query": "华光精密内部风险 SECRET-ALPHA-999", "recipient_scope": "external_unknown"},
        ).json()
        assert r_unk["status"] == "needs_clarification"
        assert "SECRET-ALPHA-999" not in r_unk["answer"]

        # 2) 管理员替受限接收方（sales_ext）起草答复：按 actor ∩ recipient 过滤，绝不命中高密库
        r_rec = client.post(
            "/api/v1/chat",
            headers=h_adm,
            json={"query": "华光精密高密标记 SECRET-ALPHA-999", "recipient_user_id": mem["user_id"]},
        ).json()
        assert "SECRET-ALPHA-999" not in r_rec["answer"]
        assert r_rec["recipient_scope_applied"] == "recipient:sales_ext"

        # 3) 10-29 时点查询（新财报已出但 11-02 点评尚未发布）：
        #    必须禁止泄露 FUTURE-COMMENT-NOV02，并且自动触发双轨分列「最新财报披露数据」与「此前研究判断」!
        r_dt = client.post(
            "/api/v1/chat",
            headers=h_mem,
            json={"query": "华光精密 2025Q3 归母净利润与研究判断", "kb_ids": [kb_pub], "as_of_time": "2025-10-29"},
        ).json()
        assert r_dt["status"] == "answered"
        assert "FUTURE-COMMENT-NOV02" not in r_dt["answer"]
        assert r_dt["dual_track"] is not None and r_dt["dual_track"]["triggered"] is True
        assert "最新财报披露数据" in r_dt["answer"] and "此前研究判断" in r_dt["answer"]
        assert len(r_dt["claim_verifications"]) >= 1

        # 4) 逐项结论核验器显式标明缺少依据的幻觉断言
        ver = verify_answer_claims(
            answer="华光精密 2025Q3 归母净利润为 2.1 亿元 [1]。此外该公司已签署 88 亿元海外订单。",
            citations=r_dt["citations"],
            annotate_missing=True,
        )
        assert ver.missing_evidence_count >= 1
        assert "缺少依据" in ver.verified_answer

        # 5) 留档客户答复在撤权后实时重验权限并隐藏
        arch = client.post(
            "/api/v1/research/client-replies",
            headers=h_mem,
            json={
                "kb_id": kb_pub,
                "company": "华光精密",
                "title": "华光精密客户答复留档",
                "query_text": "华光精密 2025Q3",
                "answer_text": r_dt["answer"],
                "citations": r_dt["citations"],
            },
        ).json()
        ok_read = client.get(f"/api/v1/research/client-replies/{arch['reply_id']}", headers=h_mem).json()
        assert ok_read["redacted"] is False
        # 撤回源文档后重读必须隐藏
        client.put(
            f"/api/v1/research/documents/{d_new_rep['doc_id']}/meta",
            headers=h_adm,
            json={"doc_type": "financial_report", "company": "华光精密", "reporting_period": "2025Q3", "published_at": "2025-10-28", "correction_status": "retracted"},
        )
        red_read = client.get(f"/api/v1/research/client-replies/{arch['reply_id']}", headers=h_mem).json()
        assert red_read["redacted"] is True


def test_e3_change_tracking_precision_checklist_and_team_isolation(tmp_path: Path):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        h = _boot(client)
        kb = client.post("/api/v1/spaces", headers=h, json={"name": "研报变更库", "description": "E3"}).json()["kb_id"]

        # 上传旧研报（电子团队：2025E 归母净利润 12.0 亿元，评级 买入，历史 2024 营收 90 亿元）
        d_old = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=h,
            files={
                "file": (
                    "天恒科技_旧研报.md",
                    (
                        "# 天恒科技深度研报\n\n"
                        "## 1. 盈利预测\n预计天恒科技 2025E 归母净利润 12.0 亿元。\n\n"
                        "## 2. 投资评级\n维持「买入」评级。\n\n"
                        "## 3. 历史财务数据\n2024年报营业收入 90.0 亿元。\n"
                    ).encode("utf-8"),
                    "text/markdown",
                )
            },
        ).json()
        m_old = client.put(
            f"/api/v1/research/documents/{d_old['doc_id']}/meta",
            headers=h,
            json={"doc_type": "research_commentary", "company": "天恒科技", "research_team": "电子研究组", "reporting_period": "2025E", "published_at": "2025-09-01"},
        ).json()
        assert m_old["extracted_claim_count"] >= 3

        chunks_old = app.state.container.doc_repo.get_chunks_by_version_ids([d_old["version_id"]])
        chk_forecast = next(c for c in chunks_old if "12.0" in c.content)
        chk_rating = next(c for c in chunks_old if "买入" in c.content)
        chk_hist = next(c for c in chunks_old if "90.0" in c.content)

        # 登记 4 份下游材料血缘：
        # 1) 简报 A：引用旧盈利预测（forecast）-> 必须命中复核清单！
        # 2) 客户答复 B（已留档）：引用旧盈利预测（forecast）-> 必须命中复核清单，且保留原留档标记！
        # 3) 简报 C：仅引用评级（rating）-> 盈利下调但评级不变时必须跳过！
        # 4) 简报 D：仅引用历史财务数据（historical_data）-> 必须跳过！
        for target_type, tid, title, cid, kind, is_arch in [
            ("roadshow_brief", "brf_forecast", "天恒科技路演简报（含盈利预测）", chk_forecast.chunk_id, "forecast", False),
            ("client_reply", "rep_forecast", "天恒科技客户答复（含盈利预测）", chk_forecast.chunk_id, "forecast", True),
            ("roadshow_brief", "brf_rating_only", "天恒科技评级摘要（仅引评级）", chk_rating.chunk_id, "rating", False),
            ("wiki_page", "wp_hist_only", "天恒科技历史财务手册（仅引历史）", chk_hist.chunk_id, "historical_data", False),
        ]:
            client.post(
                "/api/v1/research/lineage",
                headers=h,
                json={
                    "kb_id": kb,
                    "target_type": target_type,
                    "target_id": tid,
                    "target_title": title,
                    "target_section_id": "sec_1",
                    "source_doc_id": d_old["doc_id"],
                    "source_version_id": d_old["version_id"],
                    "source_chunk_id": cid,
                    "cited_claim_kind": kind,
                    "is_archived": is_arch,
                },
            )

        # 上传新研报（同一团队电子研究组：盈利预测下调至 9.6 亿元，但评级仍维持「买入」）
        d_new = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=h,
            files={
                "file": (
                    "天恒科技_新点评.md",
                    "# 天恒科技三季报点评\n\n预计天恒科技 2025E 归母净利润下调至 9.6 亿元，维持「买入」评级。\n".encode("utf-8"),
                    "text/markdown",
                )
            },
        ).json()
        client.put(
            f"/api/v1/research/documents/{d_new['doc_id']}/meta",
            headers=h,
            json={"doc_type": "research_commentary", "company": "天恒科技", "research_team": "电子研究组", "reporting_period": "2025E", "published_at": "2025-10-30"},
        )

        # 执行比对与复核清单生成
        cmp_res = client.post(
            "/api/v1/research/changes/compare",
            headers=h,
            json={"old_doc_id": d_old["doc_id"], "new_doc_id": d_new["doc_id"]},
        ).json()
        assert cmp_res["same_team"] is True
        assert cmp_res["forecast_down_rating_unchanged"] is True
        hit_ids = {t["target_id"] for t in cmp_res["review_tasks"]}
        skip_ids = {s["target_id"] for s in cmp_res["skipped_materials"]}
        assert hit_ids == {"brf_forecast", "rep_forecast"}
        assert skip_ids == {"brf_rating_only", "wp_hist_only"}

        # 验证不同研究团队（汽车研究组 vs 电子研究组）绝不误判为同一团队改口
        d_other_team = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=h,
            files={"file": ("天恒科技_汽车组点评.md", "# 天恒科技跨行业点评\n\n预计天恒科技 2025E 归母净利润 15.0 亿元，给予「强烈推荐」评级。\n".encode("utf-8"), "text/markdown")},
        ).json()
        client.put(
            f"/api/v1/research/documents/{d_other_team['doc_id']}/meta",
            headers=h,
            json={"doc_type": "research_commentary", "company": "天恒科技", "research_team": "汽车研究组", "reporting_period": "2025E", "published_at": "2025-10-31"},
        )
        cmp_diff_team = client.post(
            "/api/v1/research/changes/compare",
            headers=h,
            json={"old_doc_id": d_old["doc_id"], "new_doc_id": d_other_team["doc_id"]},
        ).json()
        assert cmp_diff_team["same_team"] is False
        assert cmp_diff_team["review_tasks"] == []


def test_e4_paragraph_diff_dual_index_atomic_switch_faq_pause_and_brief_notes(tmp_path: Path):
    app = create_app(_cfg(tmp_path))
    with TestClient(app) as client:
        h = _boot(client)
        kb = client.post("/api/v1/spaces", headers=h, json={"name": "更正版本库", "description": "E4"}).json()["kb_id"]

        # 上传 v1.0 财报（2 个章节，其中第 1 节不变，第 2 节稍后更正）
        v1_md = (
            "# 恒通光电 2025Q3 财报\n\n"
            "## 1. 公司主营业务概况\n恒通光电主营高端光学镜头与车载模组，海外产能稳步释放。\n\n"
            "## 2. 第三季度核心盈利数据\n2025Q3 单季归母净利润 OLD-VALUE-12.50 亿元。\n"
        )
        d1 = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            headers=h,
            files={"file": ("恒通光电_2025Q3.md", v1_md.encode("utf-8"), "text/markdown")},
        ).json()
        doc_id = d1["doc_id"]
        v1_chunks = app.state.container.doc_repo.get_chunks_by_version_ids([d1["version_id"]])
        profit_chunk = next(c for c in v1_chunks if "OLD-VALUE-12.50" in c.content)

        # 绑定已审核 FAQ 与路演简报（带研究员批注 + 另一无关段落）
        faq = client.post(
            f"/api/v1/spaces/{kb}/faqs",
            headers=h,
            json={
                "standard_question": "恒通光电2025Q3归母净利润是多少？",
                "answer": "恒通光电 2025Q3 归母净利润为 12.50 亿元。",
                "source_doc_id": doc_id,
                "review_status": "approved",
                "enabled": True,
            },
        ).json()
        # 更正前 FAQ 可直出
        q_before = client.post(
            "/api/v1/chat",
            headers=h,
            json={"query": "恒通光电2025Q3归母净利润是多少？", "kb_ids": [kb]},
        ).json()
        assert q_before["response_mode"] == "faq_direct"

        brief = client.post(
            "/api/v1/research/briefs",
            headers=h,
            json={
                "kb_id": kb,
                "title": "恒通光电秋季路演简报",
                "company": "恒通光电",
                "sections": [
                    {
                        "heading": "第三季度核心盈利数据",
                        "body": profit_chunk.content,
                        "researcher_notes": "【研究员批注】需现场向客户重点解释车载镜头毛利爬坡节奏。",
                        "source_doc_id": doc_id,
                        "source_version_id": d1["version_id"],
                        "source_chunk_id": profit_chunk.chunk_id,
                        "cited_claim_kind": "forecast",
                    },
                    {
                        "heading": "行业竞争格局总览",
                        "body": "本段为通用行业背景，未引用该更正财报，更新时必须保持原样。",
                        "researcher_notes": "【行业批注】保留不动。",
                    },
                ],
            },
        ).json()

        # 1) 验证新版本校验失败时安全保留旧版本（绝不污染在线服务）
        from backend.research.version_switch import DualIndexVersionService

        admin_user = app.state.container.auth_repo.get_by_username("adm_res")
        assert admin_user is not None
        with pytest.raises(Exception):
            DualIndexVersionService(app.state.container).update_document_atomic_switch(
                actor=admin_user,
                doc_id=doc_id,
                filename="恒通光电_2025Q3_bad.md",
                raw_bytes=v1_md.replace("OLD-VALUE-12.50", "BROKEN-99").encode("utf-8"),
                version_label="v1.1-bad",
                simulate_vector_failure=True,
            )
        still_old = client.post(
            "/api/v1/chat",
            headers=h,
            json={"query": "恒通光电 OLD-VALUE-12.50", "kb_ids": [kb]},
        ).json()
        assert "OLD-VALUE-12.50" in still_old["answer"] and "BROKEN-99" not in still_old["answer"]

        # 2) 并发读 + 财报更正原子切换（第 1 节复用旧向量，第 2 节更新为 NEW-VALUE-10.80）
        v2_md = v1_md.replace("OLD-VALUE-12.50", "NEW-VALUE-10.80")
        mixed_detected = []
        stop_evt = threading.Event()

        def reader_loop():
            while not stop_evt.is_set():
                res = app.state.container.qa_service.chat(
                    user=admin_user,
                    query="恒通光电 第三季度核心盈利数据 归母净利润",
                    kb_ids=[kb],
                    enable_faq=False,
                )
                ans = res["answer"]
                if "OLD-VALUE-12.50" in ans and "NEW-VALUE-10.80" in ans:
                    mixed_detected.append(ans)

        t_reader = threading.Thread(target=reader_loop)
        t_reader.start()
        try:
            sw = client.post(
                f"/api/v1/research/documents/{doc_id}/correction-update",
                headers=h,
                files={"file": ("恒通光电_2025Q3_更正稿.md", v2_md.encode("utf-8"), "text/markdown")},
                data={"version_label": "v2.0-更正", "is_correction": "true", "correction_reason": "三季报会计差错更正"},
            ).json()
        finally:
            stop_evt.set()
            t_reader.join(timeout=5)

        assert sw["ok"] is True and sw["dual_index_verified"] is True
        assert sw["diff_stats"]["reused_chunks"] >= 1
        assert sw["diff_stats"]["updated_or_added_chunks"] >= 1
        assert faq["faq_id"] in sw["paused_faq_ids"]
        assert mixed_detected == [], "并发读绝不允许同一答复混用新旧版本数据"

        # 3) 更正期间关联 FAQ 必须自动暂停直答，问答返回新版 10.80 而非旧版 12.50
        q_during = client.post(
            "/api/v1/chat",
            headers=h,
            json={"query": "恒通光电2025Q3归母净利润是多少？", "kb_ids": [kb]},
        ).json()
        assert q_during["response_mode"] != "faq_direct"
        assert "NEW-VALUE-10.80" in q_during["answer"] and "OLD-VALUE-12.50" not in q_during["answer"]

        # 4) 路演简报应用更正：仅更新关联段落正文、未关联段落不动、研究员批注 100% 保留且标出冲突复核提示
        applied = client.post(
            f"/api/v1/research/briefs/{brief['brief_id']}/apply-correction",
            headers=h,
            json={"source_doc_id": doc_id},
        ).json()
        assert len(applied["updated_section_ids"]) == 1
        assert len(applied["untouched_section_ids"]) == 1
        assert applied["preserved_notes_count"] == 1
        sec0, sec1 = applied["brief"]["sections"]
        assert "NEW-VALUE-10.80" in sec0["body"]
        assert "【研究员批注】需现场向客户重点解释车载镜头毛利爬坡节奏。" == sec0["researcher_notes"]
        assert sec0["has_conflict"] is True
        assert "保持原样" in sec1["body"] and sec1["has_conflict"] is False

        # 5) 管理员更新并恢复 FAQ 后直答重新生效
        client.post(f"/api/v1/research/faqs/{faq['faq_id']}/resume", headers=h)
        q_resumed = client.post(
            "/api/v1/chat",
            headers=h,
            json={"query": "恒通光电2025Q3归母净利润是多少？", "kb_ids": [kb]},
        ).json()
        assert q_resumed["response_mode"] == "faq_direct"
