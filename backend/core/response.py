"""统一响应和异常处理。

Trace ID 存放在 ``ContextVar`` 中，因此普通路由、线程池任务和异常处理器读取到的
都是同一个请求标识，不会再出现响应头与响应体 ID 不一致的问题。
"""

import uuid
from contextvars import ContextVar, Token
from typing import Any, Optional

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from loguru import logger

from core.exceptions import AppException


_trace_id_context: ContextVar[Optional[str]] = ContextVar(
    "trace_id",
    default=None,
)


def generate_trace_id() -> str:
    """生成短 Trace ID，便于日志检索和客户端报错反馈。"""

    return uuid.uuid4().hex[:8]


def set_trace_id(trace_id: str) -> Token:
    """绑定当前请求的 Trace ID，并返回可用于恢复上下文的 token。"""

    return _trace_id_context.set(trace_id)


def reset_trace_id(token: Token) -> None:
    """在请求结束后恢复上一个上下文，防止 ID 泄漏到后续请求。"""

    _trace_id_context.reset(token)


def get_trace_id() -> str:
    """获取当前 Trace ID；非请求上下文中按需生成。"""

    return _trace_id_context.get() or generate_trace_id()


def success_response(
    data: Any = None,
    message: str = "success",
    code: int = 0,
) -> dict:
    """构造统一成功响应。"""

    return {
        "code": code,
        "message": message,
        "data": data,
        "trace_id": get_trace_id(),
    }


def error_response(code: int, message: str, trace_id: Optional[str] = None) -> dict:
    """构造统一错误响应。"""

    return {
        "code": code,
        "message": message,
        "data": None,
        "trace_id": trace_id or get_trace_id(),
    }


async def app_exception_handler(request: Request, exc: AppException) -> JSONResponse:
    """处理可预期的业务异常，并保留正确的 HTTP 状态码。"""

    trace_id = getattr(request.state, "trace_id", get_trace_id())
    logger.warning("业务异常: code={}, message={}", exc.code, exc.message)
    return JSONResponse(
        status_code=exc.status_code,
        content=error_response(exc.code, exc.message, trace_id),
    )


async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """把 FastAPI/Pydantic 参数校验错误纳入统一响应格式。"""

    trace_id = getattr(request.state, "trace_id", get_trace_id())
    logger.warning("请求参数校验失败: {}", exc.errors())
    return JSONResponse(
        status_code=422,
        content=error_response(42201, "请求参数校验失败", trace_id),
    )


async def unexpected_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    """兜底处理未知异常；响应不暴露内部堆栈和敏感信息。"""

    trace_id = getattr(request.state, "trace_id", get_trace_id())
    logger.exception("未处理的系统异常: {}", exc)
    return JSONResponse(
        status_code=500,
        content=error_response(50000, "服务器内部错误", trace_id),
    )


# 保留旧名称，避免外部模块在迁移期间导入失败。
global_exception_handler = unexpected_exception_handler
