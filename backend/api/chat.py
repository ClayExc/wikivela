"""
对话问答接口
"""
from fastapi import APIRouter
from models.chat import ChatRequest, ChatResponse
from services.qa_service import qa_service
from core.response import success_response

router = APIRouter()

@router.post("", summary="问答接口")
async def chat(request: ChatRequest):
    result = qa_service.chat(request)
    return success_response(result.model_dump())
