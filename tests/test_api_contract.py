"""HTTP 错误语义与 Trace ID 契约测试。"""

from fastapi.testclient import TestClient

from core.deps import get_document_service, get_qa_service
from core.exceptions import ModelLoadError, ParamError
from main import app
from models.chat import ChatResponse, SourceInfo
from models.retrieval import FilterNotice


class RejectingQAService:
    def chat(self, request):
        raise ParamError("模拟参数错误")


class UnavailableEmbeddingDocumentService:
    def upload_document(self, filename, file):
        raise ModelLoadError("Embedding 模型加载失败：测试模型")


class SuccessfulQAService:
    def chat(self, request):
        return ChatResponse(
            answer="测试回答",
            sources=[
                SourceInfo(
                    filename="guide.txt",
                    page=None,
                    content="测试来源",
                )
            ],
            session_id="session-1",
            elapsed=0.1,
        )


class DegradedFilterQAService:
    def chat(self, request):
        return ChatResponse(
            answer="按 PDF 范围生成的回答",
            sources=[],
            session_id="session-2",
            elapsed=0.1,
            filter_notice=FilterNotice(
                ignored_doc_ids=["string"],
                effective_file_types=["pdf"],
                matched_document_count=2,
                message="部分文档筛选不存在，已按有效的 PDF 文档继续检索。",
            ),
        )


class StreamingQAService:
    def stream_chat(self, request):
        assert request.stream is True
        yield {"event": "meta", "data": {"session_id": "stream-session"}}
        yield {"event": "status", "data": {"stage": "retrieving", "message": "检索"}}
        yield {"event": "delta", "data": {"content": "增量回答"}}
        yield {
            "event": "done",
            "data": {
                "answer": "增量回答",
                "sources": [],
                "session_id": "stream-session",
                "usage": {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                },
                "elapsed": 0.01,
            },
        }


def test_business_error_keeps_http_status_and_trace_id():
    app.dependency_overrides[get_qa_service] = lambda: RejectingQAService()
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/chat",
                json={"query": "有效问题", "stream": False},
            )
    finally:
        app.dependency_overrides.clear()

    body = response.json()
    assert response.status_code == 400
    assert body["code"] == 40001
    assert response.headers["X-Trace-Id"] == body["trace_id"]


def test_validation_error_uses_unified_response():
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/chat",
            json={"query": "   ", "stream": False},
        )

    body = response.json()
    assert response.status_code == 422
    assert body["code"] == 42201
    assert body["message"] == "请求参数校验失败"
    assert response.headers["X-Trace-Id"] == body["trace_id"]


def test_model_load_error_returns_actionable_503_without_internal_stack():
    app.dependency_overrides[get_document_service] = (
        lambda: UnavailableEmbeddingDocumentService()
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/document/upload",
                files={"file": ("guide.txt", b"test", "text/plain")},
            )
    finally:
        app.dependency_overrides.clear()

    body = response.json()
    assert response.status_code == 503
    assert body["code"] == 50005
    assert body["message"] == "Embedding 模型加载失败：测试模型"
    assert "Traceback" not in response.text
    assert response.headers["X-Trace-Id"] == body["trace_id"]


def test_chat_rejects_unsupported_filter_file_type():
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/chat",
            json={
                "query": "测试问题",
                "filters": {"file_types": ["csv"]},
            },
        )

    body = response.json()
    assert response.status_code == 422
    assert body["code"] == 42201


def test_chat_default_response_keeps_old_shape_and_nested_nulls():
    app.dependency_overrides[get_qa_service] = lambda: SuccessfulQAService()
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/chat",
                json={"query": "测试问题"},
            )
    finally:
        app.dependency_overrides.clear()

    data = response.json()["data"]
    assert "retrieval_debug" not in data
    assert "filter_notice" not in data
    assert data["sources"][0]["page"] is None


def test_chat_returns_filter_notice_only_when_degraded():
    app.dependency_overrides[get_qa_service] = lambda: DegradedFilterQAService()
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/chat",
                json={
                    "query": "测试问题",
                    "filters": {
                        "doc_ids": ["string"],
                        "file_types": ["pdf"],
                    },
                },
            )
    finally:
        app.dependency_overrides.clear()

    notice = response.json()["data"]["filter_notice"]
    assert notice["degraded"] is True
    assert notice["ignored_doc_ids"] == ["string"]
    assert notice["effective_file_types"] == ["pdf"]


def test_stream_chat_uses_sse_event_contract():
    app.dependency_overrides[get_qa_service] = lambda: StreamingQAService()
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/chat/stream",
                json={"query": "流式测试", "stream": True},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: meta" in response.text
    assert "event: status" in response.text
    assert "event: delta" in response.text
    assert "event: done" in response.text
    assert '"content": "增量回答"' in response.text


def test_openapi_chat_examples_do_not_suggest_string_ids():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()

    chat_schema = schema["components"]["schemas"]["ChatRequest"]
    examples = chat_schema["examples"]
    # JSON Schema 会省略值为 null 的示例字段；省略即代表让后端创建新会话。
    assert examples[0].get("session_id") is None
    assert "filters" not in examples[0]
    assert examples[1]["filters"]["doc_ids"] == []

    body_examples = schema["paths"]["/api/v1/chat"]["post"]["requestBody"][
        "content"
    ]["application/json"]["examples"]
    assert body_examples["unfiltered"]["value"].get("session_id") is None
    assert "filters" not in body_examples["unfiltered"]["value"]
    assert body_examples["pdf_only"]["value"]["filters"]["doc_ids"] == []
