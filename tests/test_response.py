"""统一响应 Trace ID 测试。"""

from core.response import reset_trace_id, set_trace_id, success_response


def test_success_response_reuses_request_trace_id():
    token = set_trace_id("trace123")
    try:
        assert success_response({"ok": True})["trace_id"] == "trace123"
    finally:
        reset_trace_id(token)
