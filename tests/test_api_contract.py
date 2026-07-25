"""HTTP 错误语义与 Trace ID 契约测试。"""

from fastapi.testclient import TestClient

from core.deps import get_qa_service
from core.exceptions import ParamError
from main import app


class RejectingQAService:
    def chat(self, request):
        raise ParamError("模拟参数错误")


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
