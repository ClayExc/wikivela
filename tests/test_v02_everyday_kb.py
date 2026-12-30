"""WikiVela v0.2 日常通用知识库全链路测试。

覆盖 NEON_V02.md 全部验收项：
1. 空库首次初始化管理员 + 创建第二个真实成员账号（不依赖 seed_demo）；
2. 两批完全无关的非演示资料（MD / UTF-8 TXT / 文字 PDF / DOCX），无需 YAML 或文号；
3. 同名不同内容、重复上传拦截、批量导入一项失败（扫描件 PDF / 不支持格式）其余成功、单项重试；
4. 原地更新（更新失败时保留旧版可查、成功后原子切换）与防迟到任务覆盖（StaleTaskError）；
5. 库内无模型全文查找、标签组织、原文件下载、撤权后全路径阻断（查找/下载/历史/引用）；
6. 问答沉淀保存为同库普通文档（含只读拒绝、跨库拒绝、无引用拒绝、保存后可再搜索与更新）；
7. v0.1 旧库结构平滑增量升级到 v0.2 且旧数据零丢失。
"""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from backend.core.config import Settings
from backend.main import create_app
from backend.storage.db import Database
from backend.storage.document_repo import StaleTaskError


def _make_text_pdf_bytes(pages: list[str]) -> bytes:
    """构造可由 pypdf 真实提取文字的多页 PDF（使用标准 Type1 Helvetica 字体）。"""

    # 仅包含 ASCII / Latin 文本的纯标准 PDF 1.4，确保 pypdf 跨平台稳定提取且零外部字体依赖
    objects: list[bytes] = []
    # obj 1: Catalog, obj 2: Pages, obj 3: Font
    page_ids: list[int] = []
    content_ids: list[int] = []
    next_id = 4
    for _ in pages:
        page_ids.append(next_id)
        content_ids.append(next_id + 1)
        next_id += 2

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(
        f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>\nendobj\n".encode()
    )
    objects.append(
        b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    )

    for text, pid, cid in zip(pages, page_ids, content_ids, strict=True):
        safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET\n".encode("latin-1")
        objects.append(
            f"{pid} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {cid} 0 R >>\nendobj\n".encode()
        )
        objects.append(
            f"{cid} 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode()
            + stream
            + b"endstream\nendobj\n"
        )

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(offsets)}\n".encode())
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode())
    buf.write(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return buf.getvalue()


def _make_blank_scanned_pdf_bytes() -> bytes:
    """构造无任何文字层的空白/扫描件模拟 PDF。"""

    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_docx_bytes(title: str, paragraphs: list[str], table_rows: list[list[str]] | None = None) -> bytes:
    doc = DocxDocument()
    doc.add_heading(title, level=1)
    for para in paragraphs:
        doc.add_paragraph(para)
    if table_rows:
        tbl = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                tbl.cell(r_idx, c_idx).text = val
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _bootstrap_and_add_colleague(tmp_path: Path):
    cfg = Settings(data_dir=str(tmp_path / "clean_data"))
    app = create_app(cfg)
    client = TestClient(app)

    # 1) 空库状态校验
    st0 = client.get("/api/v1/auth/bootstrap-status")
    assert st0.status_code == 200
    assert st0.json()["initialized"] is False

    # 2) 初始化首个管理员
    boot = client.post(
        "/api/v1/auth/bootstrap",
        json={
            "username": "owner_lin",
            "password": "OwnerPassword!2026",
            "display_name": "林岚",
            "department": "运维工程部",
        },
    )
    assert boot.status_code == 201, boot.text
    owner_hdr = {"Authorization": f"Bearer {boot.json()['access_token']}"}

    # 已初始化后禁止再次 bootstrap
    st1 = client.get("/api/v1/auth/bootstrap-status")
    assert st1.json()["initialized"] is True
    second_boot = client.post(
        "/api/v1/auth/bootstrap",
        json={
            "username": "attacker",
            "password": "AttackPassword!2026",
            "display_name": "越权尝试",
            "department": "外部",
        },
    )
    assert second_boot.status_code == 403

    # 3) 创建第二个真实同事账号并登录
    colleague_resp = client.post(
        "/api/v1/auth/users",
        headers=owner_hdr,
        json={
            "username": "colleague_wu",
            "password": "ColleaguePass!2026",
            "display_name": "吴凡",
            "department": "现场支持部",
            "system_role": "member",
        },
    )
    assert colleague_resp.status_code == 201, colleague_resp.text
    colleague_id = colleague_resp.json()["user_id"]

    colleague_login = client.post(
        "/api/v1/auth/login",
        json={"username": "colleague_wu", "password": "ColleaguePass!2026"},
    )
    assert colleague_login.status_code == 200
    colleague_hdr = {
        "Authorization": f"Bearer {colleague_login.json()['access_token']}"
    }
    return app, client, owner_hdr, colleague_id, colleague_hdr


def test_clean_empty_start_two_identities_two_domains_and_full_lifecycle(
    tmp_path: Path,
) -> None:
    """验收项 1：空库起步，两个真实身份、两批非演示多格式资料，完整跑通建库→导入→查找→提问→开原文→更新→再问→撤权。"""

    _, client, owner_hdr, colleague_id, colleague_hdr = _bootstrap_and_add_colleague(
        tmp_path
    )

    # 建两个无关主题知识库
    kb_sensor = client.post(
        "/api/v1/spaces",
        headers=owner_hdr,
        json={"name": "工业传感器维护库", "description": "现场硬件与固件手册", "visibility": "restricted"},
    ).json()["kb_id"]
    kb_roast = client.post(
        "/api/v1/spaces",
        headers=owner_hdr,
        json={"name": "咖啡烘焙工艺库", "description": "生豆含水率与烘焙曲线", "visibility": "restricted"},
    ).json()["kb_id"]

    # 仅将传感器库授予同事只读权限
    assert (
        client.post(
            f"/api/v1/spaces/{kb_sensor}/members",
            headers=owner_hdr,
            json={"user_id": colleague_id, "role": "reader"},
        ).status_code
        == 200
    )

    # 准备 4 种格式的传感器资料（MD / TXT / 文字 PDF / DOCX），完全无 YAML、无制度文号
    md_bytes = "# 网关告警处理\n\n## E420 温度漂移\n当网关出现 E420 温度漂移告警时，先切换至冷备通道 CH-B 并校准零点。".encode(
        "utf-8"
    )
    txt_bytes = (
        "传感器日常点检清单\n\n"
        "每日早班检查光电探头镜片透光率，低于 85% 时用无水乙醇擦拭。\n\n"
        "电池模块电压低于 3.2V 时更换 CR123A 工业锂电池。"
    ).encode("utf-8")
    pdf_bytes = _make_text_pdf_bytes(
        [
            "Sensor Model XK-900 Overview and Wiring Guide for Field Engineers.",
            "Page Two Calibration Step: Hold RESET button for 6 seconds until amber LED blinks.",
        ]
    )
    docx_bytes = _make_docx_bytes(
        "固件升级与备件表",
        ["升级固件前请先备份 /etc/sensor.conf 配置文件。"],
        [["部件名称", "备件编号"], ["温湿度探头", "SP-TH-8840"]],
    )

    batch = client.post(
        f"/api/v1/spaces/{kb_sensor}/documents/batch-upload",
        headers=owner_hdr,
        data={"tags": "现场运维,硬件"},
        files=[
            ("files", ("gateway_alarm.md", md_bytes, "text/markdown")),
            ("files", ("daily_check.txt", txt_bytes, "text/plain")),
            ("files", ("xk900_manual.pdf", pdf_bytes, "application/pdf")),
            (
                "files",
                (
                    "firmware_parts.docx",
                    docx_bytes,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            ),
        ],
    )
    assert batch.status_code == 201, batch.text
    b_data = batch.json()
    assert b_data["total"] == 4
    assert b_data["ready_count"] == 4
    assert b_data["failed_count"] == 0

    # 在第二个无关库（咖啡烘焙）导入资料，确认同事完全看不到
    roast_md = "# 耶加雪菲烘焙曲线\n\n## 一爆温度\n一爆起始温度控制在 196 摄氏度，发展时间 75 秒。".encode(
        "utf-8"
    )
    up_roast = client.post(
        f"/api/v1/spaces/{kb_roast}/documents/upload",
        headers=owner_hdr,
        files={"file": ("yirgacheffe.md", roast_md, "text/markdown")},
    )
    assert up_roast.status_code == 201

    # 同事登录视图：仅能看到传感器库，看不到咖啡库
    colleague_spaces = client.get("/api/v1/spaces", headers=colleague_hdr).json()
    assert [s["kb_id"] for s in colleague_spaces] == [kb_sensor]
    assert client.get(f"/api/v1/spaces/{kb_roast}/documents", headers=colleague_hdr).status_code == 403

    # 同事使用文件名搜索、标签过滤与排序浏览资料
    filtered = client.get(
        f"/api/v1/spaces/{kb_sensor}/documents",
        headers=colleague_hdr,
        params={"q": "xk900", "tag": "硬件", "sort": "name_asc"},
    ).json()
    assert len(filtered) == 1
    assert filtered[0]["file_format"] == "pdf"
    pdf_version_id = filtered[0]["version_id"]

    # 同事无需模型直接在库内全文查找 PDF 第 2 页与 DOCX 表格备件号
    hits_pdf = client.get(
        f"/api/v1/spaces/{kb_sensor}/search",
        headers=colleague_hdr,
        params={"q": "amber LED"},
    ).json()
    assert hits_pdf, "应能直接命中 PDF 第 2 页内容"
    assert hits_pdf[0]["page_number"] == 2
    assert "第 2 页" in hits_pdf[0]["location_label"]

    hits_docx = client.get(
        f"/api/v1/spaces/{kb_sensor}/search",
        headers=colleague_hdr,
        params={"q": "SP-TH-8840"},
    ).json()
    assert hits_docx, "应能命中 DOCX 表格中的备件号"
    assert hits_docx[0]["file_format"] == "docx"

    # 同事预览 PDF 原文并下载原文件
    src_pdf = client.get(
        f"/api/v1/versions/{pdf_version_id}/source", headers=colleague_hdr
    )
    assert src_pdf.status_code == 200
    assert len(src_pdf.json()["sections"]) == 2
    dl_pdf = client.get(
        f"/api/v1/versions/{pdf_version_id}/download", headers=colleague_hdr
    )
    assert dl_pdf.status_code == 200
    assert dl_pdf.content.startswith(b"%PDF-1.4")

    # 同事基于传感器库提问并打开引用原文
    ask1 = client.post(
        "/api/v1/chat",
        headers=colleague_hdr,
        json={"kb_ids": [kb_sensor], "query": "E420 温度漂移告警怎么处理？"},
    )
    assert ask1.status_code == 200
    a1 = ask1.json()
    assert a1["status"] == "answered"
    assert "CH-B" in a1["answer"]
    chunk_id = a1["citations"][0]["chunk_id"]
    sess_id = a1["session_id"]
    assert client.get(f"/api/v1/chunks/{chunk_id}", headers=colleague_hdr).status_code == 200

    # 管理员原地更新 gateway_alarm.md，把切换通道从 CH-B 改为 CH-D
    gw_doc = next(
        it["version"]
        for it in b_data["items"]
        if it["filename"] == "gateway_alarm.md"
    )
    updated_md = "# 网关告警处理\n\n## E420 温度漂移\n新版规程：出现 E420 温度漂移告警时，请切换至热备通道 CH-D 并重启采样板。".encode(
        "utf-8"
    )
    upd = client.post(
        f"/api/v1/documents/{gw_doc['doc_id']}/update",
        headers=owner_hdr,
        files={"file": ("gateway_alarm_rev2.md", updated_md, "text/markdown")},
    )
    assert upd.status_code == 201, upd.text
    assert upd.json()["index_status"] == "ready"
    assert upd.json()["is_active"] is True

    # 同事再次提问应命中新版 CH-D，而非被替代的旧版 CH-B
    ask2 = client.post(
        "/api/v1/chat",
        headers=colleague_hdr,
        json={"kb_ids": [kb_sensor], "query": "E420 温度漂移告警怎么处理？"},
    ).json()
    assert "CH-D" in ask2["answer"]
    assert "CH-B" not in ask2["answer"]

    # 管理员撤销同事权限 -> 查找、原文件下载、原引用直达与旧会话重开全部立即阻断
    assert (
        client.delete(
            f"/api/v1/spaces/{kb_sensor}/members/{colleague_id}",
            headers=owner_hdr,
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/spaces/{kb_sensor}/search",
            headers=colleague_hdr,
            params={"q": "CH-D"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/versions/{pdf_version_id}/download", headers=colleague_hdr
        ).status_code
        == 403
    )
    assert client.get(f"/api/v1/chunks/{chunk_id}", headers=colleague_hdr).status_code == 403

    reopened = client.get(f"/api/v1/sessions/{sess_id}", headers=colleague_hdr).json()
    asst_msgs = [m for m in reopened["messages"] if m["role"] == "assistant"]
    assert asst_msgs and asst_msgs[0]["redacted"] is True
    assert "CH-B" not in json.dumps(reopened, ensure_ascii=False)


def test_same_filename_different_content_batch_partial_failure_retry_update_and_delete(
    tmp_path: Path,
) -> None:
    """验收项 2：同名不同内容、重复上传、一项失败其余成功、扫描 PDF 拒标可用、单独重试、更新失败保旧版、迟到任务不覆盖、删除彻底清理。"""

    app, client, owner_hdr, _, _ = _bootstrap_and_add_colleague(tmp_path)
    kb_id = client.post(
        "/api/v1/spaces",
        headers=owner_hdr,
        json={"name": "日常工程资料库", "description": "综合测试", "visibility": "restricted"},
    ).json()["kb_id"]

    # 1) 同名不同内容：两次上传都叫 readme.txt 但内容不同 -> 必须产生两个独立 doc_id
    r1 = client.post(
        f"/api/v1/spaces/{kb_id}/documents/upload",
        headers=owner_hdr,
        files={"file": ("readme.txt", "服务器机房巡检温度保持在 22 度。".encode("utf-8"), "text/plain")},
    )
    r2 = client.post(
        f"/api/v1/spaces/{kb_id}/documents/upload",
        headers=owner_hdr,
        files={"file": ("readme.txt", "网络交换机核心端口速率为 10Gbps。".encode("utf-8"), "text/plain")},
    )
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["doc_id"] != r2.json()["doc_id"]

    # 2) 重复上传相同内容 -> 409 拦截
    r_dup = client.post(
        f"/api/v1/spaces/{kb_id}/documents/upload",
        headers=owner_hdr,
        files={"file": ("another_name.txt", "服务器机房巡检温度保持在 22 度。".encode("utf-8"), "text/plain")},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "DUPLICATE_DOCUMENT"

    # 3) 批量上传：有效 TXT + 扫描件空白 PDF（必须失败不标可用） + 不支持 PPTX -> 一项失败其余成功
    blank_pdf = _make_blank_scanned_pdf_bytes()
    batch = client.post(
        f"/api/v1/spaces/{kb_id}/documents/batch-upload",
        headers=owner_hdr,
        files=[
            ("files", ("good_note.txt", "备份脚本每天凌晨两点自动运行。".encode("utf-8"), "text/plain")),
            ("files", ("scanned_scan.pdf", blank_pdf, "application/pdf")),
            ("files", ("deck.pptx", b"PK\x03\x04 fake", "application/octet-stream")),
        ],
    )
    assert batch.status_code == 201, batch.text
    b_res = batch.json()
    assert b_res["ready_count"] == 1
    assert b_res["failed_count"] == 1
    assert b_res["rejected_count"] == 1

    scanned_item = next(
        it for it in b_res["items"] if it["filename"] == "scanned_scan.pdf"
    )
    assert scanned_item["outcome"] == "failed"
    assert "扫描" in (scanned_item["error_message"] or "")
    failed_ver_id = scanned_item["version_id"]

    # 4) 单独重试失败的扫描件 PDF（替换为可提取文字 PDF）-> 成功就绪
    good_pdf = _make_text_pdf_bytes(["Recovered text PDF page one for retry verification."])
    retried = client.post(
        f"/api/v1/versions/{failed_ver_id}/retry",
        headers=owner_hdr,
        files={"file": ("fixed_manual.pdf", good_pdf, "application/pdf")},
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["index_status"] == "ready"
    assert retried.json()["chunk_count"] >= 1

    # 5) 更新已有资料但新文件为扫描空白 PDF -> 更新失败，旧就绪版本仍可查
    target_doc_id = r1.json()["doc_id"]
    target_v1_id = r1.json()["version_id"]
    bad_upd = client.post(
        f"/api/v1/documents/{target_doc_id}/update",
        headers=owner_hdr,
        files={"file": ("broken_scan.pdf", blank_pdf, "application/pdf")},
    )
    assert bad_upd.status_code == 201
    assert bad_upd.json()["index_status"] == "failed"
    assert bad_upd.json()["active_ready_version_id"] == target_v1_id

    # 旧就绪版本依然在库内搜索与问答中可查
    still_found = client.get(
        f"/api/v1/spaces/{kb_id}/search",
        headers=owner_hdr,
        params={"q": "22 度"},
    ).json()
    assert any(h["doc_id"] == target_doc_id for h in still_found)

    # 6) 防迟到旧任务覆盖新任务：模拟旧 attempt_token 回写被 StaleTaskError 阻断
    doc_repo = app.state.container.doc_repo
    failed_ver = doc_repo.get_version(bad_upd.json()["version_id"])
    assert failed_ver is not None
    stale_token = failed_ver["attempt_token"]
    # 开启一次新重试刷新了数据库中的 attempt_token
    _, _, fresh_token = doc_repo.start_retry_job(
        version_id=failed_ver["version_id"],
        kb_id=kb_id,
        triggered_by=failed_ver["uploaded_by"],
    )
    assert fresh_token != stale_token
    with pytest.raises(StaleTaskError):
        doc_repo.complete_version_atomic(
            version_id=failed_ver["version_id"],
            doc_id=target_doc_id,
            kb_id=kb_id,
            job_id="job_stale",
            policy_code=failed_ver["policy_code"],
            title="Stale Title",
            category="通用资料",
            date_basis="申请日",
            version_label="v2.0",
            effective_from=None,
            effective_to=None,
            chunks=[],
            rules=[],
            attempt_token=stale_token,
        )

    # 7) 删除整个文档后搜索与预览均彻底清空
    del_resp = client.delete(f"/api/v1/documents/{target_doc_id}", headers=owner_hdr)
    assert del_resp.status_code == 200
    after_del = client.get(
        f"/api/v1/spaces/{kb_id}/search",
        headers=owner_hdr,
        params={"q": "22 度"},
    ).json()
    assert not any(h["doc_id"] == target_doc_id for h in after_del)


def test_save_answer_as_document_permissions_scope_and_re_search(
    tmp_path: Path,
) -> None:
    """验收项 2 & 需求 3：回答编辑确认后沉淀为同库普通文档，可再搜索与更新；只读/跨库/无引用全部拒绝。"""

    _, client, owner_hdr, colleague_id, colleague_hdr = _bootstrap_and_add_colleague(
        tmp_path
    )
    kb_a = client.post(
        "/api/v1/spaces",
        headers=owner_hdr,
        json={"name": "研发规范库", "description": "研发流程", "visibility": "restricted"},
    ).json()["kb_id"]
    kb_b = client.post(
        "/api/v1/spaces",
        headers=owner_hdr,
        json={"name": "全员公告库", "description": "全员可见", "visibility": "public_org"},
    ).json()["kb_id"]

    # 给同事 kb_a 的只读权限
    client.post(
        f"/api/v1/spaces/{kb_a}/members",
        headers=owner_hdr,
        json={"user_id": colleague_id, "role": "reader"},
    )
    client.post(
        f"/api/v1/spaces/{kb_a}/documents/upload",
        headers=owner_hdr,
        files={
            "file": (
                "release_guide.md",
                "# 发版流程\n\n## 灰度回滚\n灰度发布异常时执行 rollback-v3 命令并在 5 分钟内恢复流量。".encode(
                    "utf-8"
                ),
                "text/markdown",
            )
        },
    )

    # 1) 只读同事提问后尝试保存为文档 -> 403 拒绝
    col_chat = client.post(
        "/api/v1/chat",
        headers=colleague_hdr,
        json={"kb_ids": [kb_a], "query": "灰度发布异常怎么回滚？"},
    ).json()
    col_save = client.post(
        "/api/v1/documents/from-answer",
        headers=colleague_hdr,
        json={
            "target_kb_id": kb_a,
            "session_id": col_chat["session_id"],
            "message_id": col_chat["message_id"],
            "title": "灰度回滚速查",
            "content": "执行 rollback-v3 命令。",
            "tags": ["速查"],
        },
    )
    assert col_save.status_code == 403

    # 2) 管理员提问后：
    own_chat = client.post(
        "/api/v1/chat",
        headers=owner_hdr,
        json={"kb_ids": [kb_a], "query": "灰度发布异常怎么回滚？"},
    ).json()
    assert own_chat["status"] == "answered"

    # 2a) 尝试跨库保存到全员公告库 kb_b -> 403 阻断
    cross_save = client.post(
        "/api/v1/documents/from-answer",
        headers=owner_hdr,
        json={
            "target_kb_id": kb_b,
            "session_id": own_chat["session_id"],
            "message_id": own_chat["message_id"],
            "title": "跨库泄露尝试",
            "content": "执行 rollback-v3 命令。",
            "tags": [],
        },
    )
    assert cross_save.status_code == 403

    # 2b) 尝试保存无引用依据的拒答消息 -> 400 CANNOT_VERIFY_SOURCE_SCOPE
    no_ev = client.post(
        "/api/v1/chat",
        headers=owner_hdr,
        json={"kb_ids": [kb_a], "query": "火星基地燃料配比标准是什么？"},
    ).json()
    assert no_ev["status"] == "insufficient_evidence"
    bad_save = client.post(
        "/api/v1/documents/from-answer",
        headers=owner_hdr,
        json={
            "target_kb_id": kb_a,
            "session_id": no_ev["session_id"],
            "message_id": no_ev["message_id"],
            "title": "无依据内容",
            "content": "不应允许保存",
            "tags": [],
        },
    )
    assert bad_save.status_code == 400
    assert bad_save.json()["error"]["code"] == "CANNOT_VERIFY_SOURCE_SCOPE"

    # 2c) 编辑并确认保存到同库 kb_a -> 成功入库，附带参考来源，且可立即再次检索与更新
    saved = client.post(
        "/api/v1/documents/from-answer",
        headers=owner_hdr,
        json={
            "target_kb_id": kb_a,
            "session_id": own_chat["session_id"],
            "message_id": own_chat["message_id"],
            "title": "灰度异常回滚操作卡",
            "content": "应急口诀：确认异常后立即运行 rollback-v3 并执行值班群播报（代码 OPS-R3）。",
            "tags": ["值班手册"],
        },
    )
    assert saved.status_code == 201, saved.text
    s_doc = saved.json()
    assert s_doc["source_origin"] == "saved_answer"
    assert "问答沉淀" in s_doc["tags"]
    assert "值班手册" in s_doc["tags"]

    # 验证保存后的文档包含参考来源并可被全文查找和问答再次检索
    src = client.get(f"/api/v1/versions/{s_doc['version_id']}/source", headers=owner_hdr).json()
    assert "## 参考来源" in src["content"]
    assert "发版流程" in src["content"]

    hits = client.get(
        f"/api/v1/spaces/{kb_a}/search",
        headers=colleague_hdr,
        params={"q": "OPS-R3"},
    ).json()
    assert hits and hits[0]["doc_id"] == s_doc["doc_id"]

    # 沉淀后的文档也可像普通文档一样更新
    upd = client.post(
        f"/api/v1/documents/{s_doc['doc_id']}/update",
        headers=owner_hdr,
        files={
            "file": (
                "rollback_card_v2.md",
                "# 灰度异常回滚操作卡\n\n升级口诀：改用 rollback-v4 脚本（代码 OPS-R4）。".encode(
                    "utf-8"
                ),
                "text/markdown",
            )
        },
    )
    assert upd.status_code == 201
    assert upd.json()["index_status"] == "ready"
    hits_v2 = client.get(
        f"/api/v1/spaces/{kb_a}/search",
        headers=colleague_hdr,
        params={"q": "OPS-R4"},
    ).json()
    assert hits_v2 and hits_v2[0]["doc_id"] == s_doc["doc_id"]


def test_v01_to_v02_sqlite_schema_incremental_upgrade_preserves_existing_data(
    tmp_path: Path,
) -> None:
    """验证真实 v0.1 旧表结构 SQLite 数据库平滑升级到 v0.2，旧用户、文档、分块、会话零丢失且立即可用。"""

    db_file = tmp_path / "legacy_v01" / "wikivela.db"
    db_file.parent.mkdir(parents=True, exist_ok=True)

    # 构造精确的 v0.1 旧表结构（不含任何 v0.2 新增列）
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE users (
            user_id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            department TEXT NOT NULL,
            system_role TEXT NOT NULL CHECK(system_role IN ('admin', 'member')),
            password_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE knowledge_bases (
            kb_id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL DEFAULT '',
            visibility TEXT NOT NULL DEFAULT 'restricted' CHECK(visibility IN ('public_org', 'restricted')),
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE kb_memberships (
            kb_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('reader', 'manager')),
            granted_by TEXT NOT NULL,
            granted_at TEXT NOT NULL,
            PRIMARY KEY (kb_id, user_id)
        );
        CREATE TABLE documents (
            doc_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            policy_code TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '通用制度',
            date_basis TEXT NOT NULL DEFAULT '申请日',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (kb_id, policy_code)
        );
        CREATE TABLE document_versions (
            version_id TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            version_label TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_format TEXT NOT NULL,
            file_size INTEGER NOT NULL,
            content_sha256 TEXT NOT NULL,
            save_path TEXT NOT NULL,
            effective_from TEXT,
            effective_to TEXT,
            index_status TEXT NOT NULL CHECK(index_status IN ('queued','parsing','indexing','ready','failed','deleted')),
            error_message TEXT,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            rule_count INTEGER NOT NULL DEFAULT 0,
            attempt_count INTEGER NOT NULL DEFAULT 1,
            uploaded_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX idx_versions_kb_sha_ready
            ON document_versions(kb_id, content_sha256)
            WHERE index_status = 'ready';
        CREATE TABLE chunks (
            chunk_id TEXT PRIMARY KEY,
            version_id TEXT NOT NULL,
            doc_id TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            clause_code TEXT NOT NULL DEFAULT '',
            section_path TEXT NOT NULL DEFAULT '',
            heading TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            parent_content TEXT NOT NULL,
            line_start INTEGER NOT NULL,
            line_end INTEGER NOT NULL,
            vector_blob BLOB NOT NULL,
            embedding_backend TEXT NOT NULL DEFAULT 'ngram_cosine'
        );
        """
    )
    from backend.core.security import hash_password

    pw_hash = hash_password("LegacyPass!2026")
    vec_blob = sqlite3.Binary(np.zeros(512, dtype=np.float32).tobytes())
    conn.execute(
        "INSERT INTO users VALUES ('u1','legacy_admin','旧版管理员','IT','admin',?,1,'2026-01-01T00:00:00Z')",
        (pw_hash,),
    )
    conn.execute(
        "INSERT INTO knowledge_bases VALUES ('kb_old','历史制度库','旧库','public_org','u1','2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO kb_memberships VALUES ('kb_old','u1','manager','u1','2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO documents VALUES ('doc_old','kb_old','OLD-01','历史入职指引','行政','申请日','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO document_versions VALUES ('ver_old','doc_old','kb_old','v1.0','old.md','md',42,'sha_old','missing.md',NULL,NULL,'ready',NULL,1,0,1,'u1','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO chunks VALUES ('chk_old','ver_old','doc_old','kb_old',0,'1.1','总则 > 1.1','门禁卡','新员工入职首日在前台领取门禁卡。','新员工入职首日在前台领取门禁卡。',1,3,?,'ngram_cosine')",
        (vec_blob,),
    )
    conn.commit()
    conn.close()

    # 启动 v0.2 应用执行自动增量迁移
    cfg = Settings(data_dir=str(db_file.parent))
    app = create_app(cfg)
    client = TestClient(app)

    login = client.post(
        "/api/v1/auth/login",
        json={"username": "legacy_admin", "password": "LegacyPass!2026"},
    )
    assert login.status_code == 200
    hdr = {"Authorization": f"Bearer {login.json()['access_token']}"}

    # 旧文档完好保留，且立刻支持 v0.2 库内全文搜索与打标签
    docs = client.get("/api/v1/spaces/kb_old/documents", headers=hdr).json()
    assert len(docs) == 1
    assert docs[0]["version_id"] == "ver_old"
    assert docs[0]["is_active"] is True

    hits = client.get(
        "/api/v1/spaces/kb_old/search", headers=hdr, params={"q": "门禁卡"}
    ).json()
    assert len(hits) == 1
    assert hits[0]["chunk_id"] == "chk_old"

    tag_resp = client.patch(
        "/api/v1/documents/doc_old/tags", headers=hdr, json={"tags": ["历史迁移"]}
    )
    assert tag_resp.status_code == 200
    assert tag_resp.json()["tags"] == ["历史迁移"]
