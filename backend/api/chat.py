"""
对话问答接口
"""
from fastapi import APIRouter
from pydantic import BaseModel
from typing import List, Optional

router = APIRouter()


class ChatRequest(BaseModel):
    """对话请求"""
    query: str
    session_id: Optional[str] = None
    stream: bool = False


class ChatResponse(BaseModel):
    """对话响应"""
    answer: str
    sources: List[dict] = []


@router.post("/")
async def chat(request: ChatRequest):
    """
    知识库问答接口
    - query: 用户问题
    - session_id: 会话ID，用于多轮对话
    - stream: 是否流式输出
    """
    # TODO: 实现RAG问答逻辑
    return {
        "answer": "功能开发中...",
        "sources": []
    }


@router.post("/stream")
async def chat_stream(request: ChatRequest):
    """流式问答接口（SSE）"""
    # TODO: 实现流式输出
    return {"message": "流式接口开发中"}
