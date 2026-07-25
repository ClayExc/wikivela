"""对话问答与历史记录接口。"""

import asyncio
import json
from typing import Annotated, Iterator

import math

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import StreamingResponse
from loguru import logger
from starlette.concurrency import run_in_threadpool

from core.deps import get_qa_service
from core.exceptions import AppException
from core.metrics import runtime_metrics
from core.response import success_response
from models.chat import (
    ChatHistoryResponse,
    ChatRequest,
    SessionListResponse,
    SessionRenameRequest,
)
from services.qa_service import QAService

router = APIRouter()
QAServiceDep = Annotated[QAService, Depends(get_qa_service)]
ChatRequestBody = Annotated[
    ChatRequest,
    Body(
        openapi_examples={
            "unfiltered": {
                "summary": "搜索全部 ready 文档",
                "value": {
                    "query": "如何构建 RAG 与知识库？",
                    "session_id": None,
                    "stream": False,
                    "debug_retrieval": False,
                },
            },
            "pdf_only": {
                "summary": "只搜索 PDF 文档",
                "value": {
                    "query": "PDF 资料中如何构建 RAG 与知识库？",
                    "session_id": None,
                    "stream": False,
                    "filters": {
                        "doc_ids": [],
                        "file_types": ["pdf"],
                    },
                    "debug_retrieval": True,
                },
            },
        }
    ),
]

_STREAM_END = object()


def _next_stream_event(iterator: Iterator[dict]):
    """在线程池中安全获取同步生成器事件，避免 StopIteration 进入 Future。"""

    try:
        return next(iterator)
    except StopIteration:
        return _STREAM_END


def _encode_sse(event: str, data: dict) -> str:
    """按 SSE 标准编码单个事件；JSON 保留中文，便于本地调试。"""

    return (
        f"event: {event}\n"
        f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
    )


@router.post("/stream", summary="流式问答接口（SSE）")
async def stream_chat(
    request: ChatRequestBody,
    http_request: Request,
    service: QAServiceDep,
):
    """返回增量回答，并在浏览器取消或断开时关闭下游生成器。"""

    stream_request = request.model_copy(update={"stream": True})
    trace_id = getattr(http_request.state, "trace_id", "")

    async def event_stream():
        iterator = service.stream_chat(stream_request)
        cancelled = False
        runtime_metrics.stream_started()
        try:
            while True:
                if await http_request.is_disconnected():
                    cancelled = True
                    break
                item = await run_in_threadpool(_next_stream_event, iterator)
                if item is _STREAM_END:
                    break
                event_name = item["event"]
                yield _encode_sse(event_name, item["data"])
        except asyncio.CancelledError:
            cancelled = True
            raise
        except AppException as exc:
            yield _encode_sse(
                "error",
                {
                    "code": exc.code,
                    "message": exc.message,
                    "trace_id": trace_id,
                },
            )
        except Exception:
            yield _encode_sse(
                "error",
                {
                    "code": 50000,
                    "message": "流式问答失败，请稍后重试",
                    "trace_id": trace_id,
                },
            )
        finally:
            if hasattr(iterator, "close"):
                try:
                    await run_in_threadpool(iterator.close)
                except (RuntimeError, ValueError):
                    # AnyIO 取消等待不会强制终止已经在线程中执行的同步 next()；
                    # 极短窗口内生成器可能仍在运行。此时不让清理竞态覆盖原取消。
                    logger.warning("流式生成器仍在执行，延迟到当前增量结束后释放")
            runtime_metrics.stream_finished(
                cancelled=cancelled,
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("", summary="问答接口")
async def chat(request: ChatRequestBody, service: QAServiceDep):
    """在线程池执行同步检索和 LLM 调用，避免阻塞 FastAPI 事件循环。"""

    result = await run_in_threadpool(service.chat, request)
    # 只移除新增的可选顶层字段，保留 sources.page=null 等既有响应语义。
    payload = result.model_dump()
    for optional_field in ("retrieval_debug", "filter_notice"):
        if payload[optional_field] is None:
            payload.pop(optional_field)
    for source in payload["sources"]:
        if source.get("location") is None:
            source.pop("location")
    return success_response(payload)


@router.get("/history/{session_id}", summary="获取会话历史")
async def get_chat_history(session_id: str, service: QAServiceDep):
    messages = await run_in_threadpool(service.get_history, session_id)
    result = ChatHistoryResponse(session_id=session_id, messages=messages)
    return success_response(result.model_dump(mode="json"))


@router.get("/sessions", summary="分页获取会话列表")
async def list_chat_sessions(
    service: QAServiceDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    total, sessions = await run_in_threadpool(
        service.list_sessions,
        page,
        page_size,
    )
    result = SessionListResponse(
        total=total,
        page=page,
        page_size=page_size,
        pages=math.ceil(total / page_size) if total else 0,
        list=sessions,
    )
    return success_response(result.model_dump(mode="json"))


@router.patch("/sessions/{session_id}", summary="修改会话标题")
async def rename_chat_session(
    session_id: str,
    request: SessionRenameRequest,
    service: QAServiceDep,
):
    await run_in_threadpool(service.rename_session, session_id, request.title)
    return success_response(message="会话标题已更新")


@router.delete("/history/{session_id}", summary="删除会话历史")
async def delete_chat_history(session_id: str, service: QAServiceDep):
    await run_in_threadpool(service.delete_history, session_id)
    return success_response(message="会话已删除")
