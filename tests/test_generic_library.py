"""普通资料通过真实 API 入库和检索，不依赖预置示例或外部模型。"""
import secrets

import pytest
from fastapi.testclient import TestClient

from backend.core.config import Settings
from backend.core.security import hash_password
from backend.main import create_app


@pytest.fixture
def client(tmp_path):
    settings = Settings(data_dir=str(tmp_path), llm_api_key="", embedding_backend="ngram_cosine")
    app = create_app(settings)
    password = secrets.token_urlsafe(18)
    app.state.container.auth_repo.create_user(
        user_id="owner", username="owner", display_name="Owner", department="QA",
        system_role="admin", password_hash=hash_password(password),
    )
    with TestClient(app) as api:
        auth = api.post("/api/v1/auth/login", json={"username": "owner", "password": password})
        api.headers["Authorization"] = "Bearer " + auth.json()["access_token"]
        yield api


def library(client, name, *documents):
    kb = client.post("/api/v1/spaces", json={"name": name}).json()["kb_id"]
    for index, content in enumerate(documents):
        result = client.post(
            f"/api/v1/spaces/{kb}/documents/upload",
            files={"file": (f"guide-{index}.md", content.encode(), "text/markdown")},
        )
        assert result.status_code == 201, result.text
        assert result.json()["index_status"] == "ready"
    return kb


def ask(client, kb, query, **fields):
    response = client.post("/api/v1/chat", json={"kb_ids": [kb], "query": query, **fields})
    assert response.status_code == 200, response.text
    return response.json()


def test_two_unrelated_libraries(client):
    manual = library(client, "设备手册", "# 设备手册\n## 无线配对\n长按蓝色按键，直到指示灯闪烁。")
    garden = library(client, "植物养护", "# 植物养护\n## 薄荷繁殖\n薄荷可以通过扦插繁殖，保持土壤湿润。")
    first = ask(client, manual, "无线配对怎么操作？")
    second = ask(client, garden, "薄荷如何繁殖？", session_id=first["session_id"])
    for reply, kb, term in [(first, manual, "蓝色按键"), (second, garden, "扦插")]:
        assert reply["status"] == "answered", reply
        assert term in reply["answer"]
        assert {c["kb_id"] for c in reply["citations"]} == {kb}
        assert "制度" not in reply["answer"]
    missing = ask(client, garden, "怎样校准激光雷达？")
    assert missing["status"] == "insufficient_evidence"
    assert "补贴" not in missing["answer"]


def test_distinct_sources_survive_similar_text(client):
    text = "# 导出手册\n## 图像导出\n在工作台选择图像导出，打开高级选项并勾选保留色彩配置，默认分辨率为 {} dpi，完成后点击保存并关闭预览。"
    kb = library(client, "设计资料", text.format(300), text.format(600))
    result = ask(client, kb, "图像导出默认分辨率是多少？")
    assert len({c["version_id"] for c in result["citations"]}) == 2, result["answer"]
    assert "300" in result["answer"] and "600" in result["answer"]


def test_switching_libraries_does_not_inherit_previous_date(client):
    a = library(client, "摄影", "# 设备\n## 相机\n相机使用外接电池。")
    b = library(client, "园艺", "# 花园\n## 水培\n薄荷可以水培。")
    first = ask(client, a, "相机使用什么电池？", apply_date="2026-05-17")
    second = ask(client, b, "那薄荷呢？", session_id=first["session_id"])
    assert second["apply_date"] is None
    third = ask(client, b, "还有呢？", session_id=first["session_id"])
    assert third["apply_date"] is None


def test_table_values_visible_in_preview(client):
    kb = library(client, "摄影", "# 相机资料\n## 配件规格\n| 配件 | 型号 |\n| --- | --- |\n| 相机电池 | LZ-970 |")
    reply = ask(client, kb, "相机电池型号是什么？")
    assert "LZ-970" in reply["answer"]
    assert reply["citations"]


def test_document_scope_and_history(client):
    kb = library(client, "资料库", "# 甲手册\n导出模式使用蓝色按钮。", "# 乙手册\n导出模式使用红色按钮。")
    docs = client.get(f"/api/v1/spaces/{kb}/documents").json()
    a, b = [doc["doc_id"] for doc in docs]
    q = "导出模式使用什么按钮？"
    first = ask(client, kb, q, document_ids=[a], apply_date="2026-05-10")
    assert {c["doc_id"] for c in first["citations"]} == {a}
    assert first["retrieval_trace"]["scoped_version_count"] == 1
    sid = first["session_id"]
    assert client.get(f"/api/v1/sessions/{sid}").json()["document_ids"] == [a]
    second = ask(client, kb, "那导出模式呢？", document_ids=[b], session_id=sid)
    assert second["apply_date"] is None
    assert {c["doc_id"] for c in second["citations"]} == {b}
    stream = client.post("/api/v1/chat/stream", json={"kb_ids":[kb], "document_ids":[a,b], "query":q})
    assert stream.status_code == 200 and "event: done" in stream.text
    assert a in stream.text and b in stream.text


def test_document_scope_never_expands_on_error(client):
    a = library(client, "A", "# 手册甲\n安装工具。")
    b = library(client, "B", "# 手册乙\n安装插件。")
    def doc(kb):
        return client.get(f"/api/v1/spaces/{kb}/documents").json()[0]["doc_id"]
    for path in ["/api/v1/chat", "/api/v1/chat/stream"]:
        for docs in [[doc(a), doc(b)], ["missing"], []]:
            response = client.post(path, json={"kb_ids":[a], "document_ids":docs, "query":"安装"})
            assert response.status_code in (400, 404, 422)
            assert "手册" not in response.text
    assert not client.get("/api/v1/sessions").json()


def test_deleted_document_cannot_silently_expand_scope(client):
    kb = library(client, "手册", "# 编辑器\n导出为文本。", "# 相册\n导出为图片。")
    doc = client.get(f"/api/v1/spaces/{kb}/documents").json()[0]["doc_id"]
    reply = ask(client, kb, "导出", document_ids=[doc])
    assert reply["citations"]
    client.delete(f"/api/v1/documents/{doc}").raise_for_status()
    detail = client.get("/api/v1/sessions/" + reply["session_id"]).json()
    assert detail["messages"][-1]["redacted"]
    assert detail["kb_ids"] == detail["document_ids"] == []


def test_followup_uses_last_topic_but_not_old_answer(client):
    kb = library(client, "设备", "# 青檀耳机\n## 配对\n青檀耳机通过蓝牙配对。\n## 重置\n长按圆键重置，指示灯变白。",
                 "# 云杉键盘\n## 重置\n双击方键重置，指示灯变红。")
    first = ask(client, kb, "青檀耳机怎么配对？")
    sid = first["session_id"]
    reply = ask(client, kb, "它怎么重置？", session_id=sid)
    assert reply["status"] == "answered"
    assert {c["doc_title"] for c in reply["citations"]} == {"青檀耳机"}
    assert "圆键" in reply["answer"] and "方键" not in reply["answer"]
    assert reply["retrieval_trace"]["followup_source"] == "青檀耳机"
    history = client.get("/api/v1/sessions/" + sid).json()
    assert history["messages"][-2]["content"] == "它怎么重置？"
    other = ask(client, kb, "云杉键盘怎么重置？", session_id=sid)
    assert "方键" in other["answer"]
    assert not other["retrieval_trace"]["followup_source"]


def test_ambiguous_followup_requires_selection(client):
    kb = library(client, "手册", "# 甲型\n设备重置按红键。", "# 乙型\n设备重置按蓝键。")
    first = ask(client, kb, "设备重置")
    assert len({c["doc_id"] for c in first["citations"]}) == 2
    reply = ask(client, kb, "那它怎么重置？", session_id=first["session_id"])
    assert reply["status"] == "needs_document" and not reply["citations"]
    assert "指定文档" in reply["answer"]
    single = ask(client, kb, "它怎么重置？", session_id=first["session_id"],
                 document_ids=[first["citations"][0]["doc_id"]])
    assert single["status"] == "answered"
    assert {c["doc_id"] for c in single["citations"]} == {first["citations"][0]["doc_id"]}


def test_followup_cannot_cross_library_or_invent_details(client):
    a = library(client, "A", "# 青檀耳机\n青檀耳机通过蓝牙配对。")
    b = library(client, "B", "# 键盘\n按方键重置。")
    first = ask(client, a, "青檀耳机怎么配对？")
    unknown = ask(client, a, "它支持防水吗？", session_id=first["session_id"])
    assert unknown["status"] == "insufficient_evidence"
    switched = ask(client, b, "它怎么重置？", session_id=first["session_id"])
    assert switched["status"] == "needs_document"
    assert "青檀" not in str(switched)


def test_preview_requires_support_for_requested_property(client):
    kb = library(client, "设施手册", "# 会议投影设备\n投影设备使用遥控器启动，预热需要三分钟。",
                 "# 存储设备\n磁盘容量为 5 TB。")
    for q in ["投影设备的维修单价是多少？", "投影设备的重量是多少？"]:
        res = ask(client,kb,q)
        assert res["status"] == "insufficient_evidence", res["answer"]
        assert not res["citations"]
    assert ask(client,kb,"投影设备怎么启动？")["status"] == "answered"
    assert ask(client,kb,"磁盘容量是多少？")["status"] == "answered"
    assert ask(client,kb,"投影设备预热需要几分钟？")["status"] == "answered"


def test_english_preview_needs_more_than_common_topic(client):
    kb = library(client, "Studio", "# Microphone\nConnect the microphone to the mixer with a balanced cable.")
    assert ask(client,kb,"What is the microphone serial number?")["status"] == "insufficient_evidence"
    assert ask(client,kb,"How do I connect the microphone to the mixer?")["status"] == "answered"
