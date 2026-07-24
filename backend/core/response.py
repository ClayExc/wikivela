"""
统一响应封装
"""
import uuid
from fastapi.responses import JSONResponse
from loguru import logger

def generate_trace_id() -> str:
    return uuid.uuid4().hex[:8]

def success_response(data=None, message: str = "success", code: int = 0):
    return {
        "code": code,
        "message": message,
        "data": data,
        "trace_id": generate_trace_id()
    }

def error_response(code: int, message: str, trace_id: str = None):
    return {
        "code": code,
        "message": message,
        "data": None,
        "trace_id": trace_id or generate_trace_id()
    }

async def global_exception_handler(request, exc):
    trace_id = getattr(request.state, "trace_id", generate_trace_id())
    if hasattr(exc, "code") and hasattr(exc, "message"):
        logger.error(f"[{trace_id}] 业务异常: code={exc.code}, message={exc.message}")
        return JSONResponse(
            status_code=200,
            content=error_response(exc.code, exc.message, trace_id)
        )
    else:
        logger.error(f"[{trace_id}] 系统异常: {str(exc)}")
        return JSONResponse(
            status_code=500,
            content=error_response(50000, f"服务器内部错误: {str(exc)}", trace_id)
        )
