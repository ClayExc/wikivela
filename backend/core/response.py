"""
统一响应格式封装
"""
from typing import Any, Optional
from fastapi.responses import JSONResponse
from fastapi import Request
import uuid

from core.exceptions import AppException


def success_response(data: Any = None, message: str = "success") -> dict:
    """成功响应"""
    return {
        "code": 0,
        "message": message,
        "data": data
    }


def error_response(code: int, message: str, data: Any = None) -> dict:
    """错误响应"""
    return {
        "code": code,
        "message": message,
        "data": data
    }


async def global_exception_handler(request: Request, exc: Exception):
    """全局异常处理器"""
    if isinstance(exc, AppException):
        # 业务异常
        return JSONResponse(
            status_code=200,
            content=error_response(exc.code, exc.message, exc.data)
        )
    else:
        # 系统异常，不暴露详细信息
        return JSONResponse(
            status_code=500,
            content=error_response(50000, "服务器内部错误")
        )


def generate_trace_id() -> str:
    """生成请求追踪ID"""
    return str(uuid.uuid4())[:8]
