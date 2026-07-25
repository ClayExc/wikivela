"""对话问答与历史记录接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from core.deps import get_qa_service
from core.response import success_response
from models.chat import ChatHistoryResponse, ChatRequest
from services.qa_service import QAService

router = APIRouter()
QAServiceDep = Annotated[QAService, Depends(get_qa_service)]


@router.post("", summary="问答接口")
async def chat(request: ChatRequest, service: QAServiceDep):
    """在线程池执行同步检索和 LLM 调用，避免阻塞 FastAPI 事件循环。"""

    result = await run_in_threadpool(service.chat, request)
    return success_response(result.model_dump())


@router.get("/history/{session_id}", summary="获取会话历史")
async def get_chat_history(session_id: str, service: QAServiceDep):
    messages = await run_in_threadpool(service.get_history, session_id)
    result = ChatHistoryResponse(session_id=session_id, messages=messages)
    return success_response(result.model_dump(mode="json"))


@router.delete("/history/{session_id}", summary="删除会话历史")
async def delete_chat_history(session_id: str, service: QAServiceDep):
    await run_in_threadpool(service.delete_history, session_id)
    return success_response(message="会话已删除")
