"""
对话问答接口
"""
from fastapi import APIRouter
from pydantic import BaseModel
from typing import List, Optional
from langchain_core.messages import HumanMessage, AIMessage
from loguru import logger

from core.response import success_response
from core.deps import llm, vector_store
from chains.qa_chain import QAChainManager

router = APIRouter()

# 简单的会话历史（内存版，后续换成持久化）
chat_histories = {}


class ChatRequest(BaseModel):
    query: str
    session_id: Optional[str] = None
    stream: bool = False


class SourceInfo(BaseModel):
    filename: str
    page: Optional[int] = None
    content: str


class ChatResponse(BaseModel):
    answer: str
    sources: List[SourceInfo]
    session_id: str
    elapsed: float


@router.post("", summary="问答接口")
async def chat(request: ChatRequest):
    """问答接口（非流式）"""
    import time
    import uuid
    start_time = time.time()

    # 获取或创建session_id
    session_id = request.session_id or str(uuid.uuid4())

    # 获取历史记录
    history = chat_histories.get(session_id, [])

    # 创建检索器
    retriever = vector_store.vector_store.as_retriever(
        search_kwargs={"k": 5}
    )

    # 创建QA Chain
    qa_chain_manager = QAChainManager(llm, retriever)

    # 如果有历史，用支持多轮的chain
    if history:
        chain = qa_chain_manager.create_history_aware_chain()
        result = chain.invoke({
            "input": request.query,
            "chat_history": history
        })
    else:
        chain = qa_chain_manager.create_qa_chain()
        result = chain.invoke({"input": request.query})

    answer = result["answer"]
    source_docs = result.get("context", [])

    # 处理引用来源
    sources = []
    for doc in source_docs:
        sources.append(SourceInfo(
            filename=doc.metadata.get("source", "未知"),
            page=doc.metadata.get("page"),
            content=doc.page_content[:200] + "..." if len(doc.page_content) > 200 else doc.page_content
        ))

    # 保存历史
    history.append(HumanMessage(content=request.query))
    history.append(AIMessage(content=answer))
    chat_histories[session_id] = history
    # 只保留最近10轮
    if len(history) > 20:
        chat_histories[session_id] = history[-20:]

    elapsed = time.time() - start_time
    logger.info(f"问答完成，session_id: {session_id}, 耗时: {elapsed:.2f}s, 来源数: {len(sources)}")

    return success_response(ChatResponse(
        answer=answer,
        sources=sources,
        session_id=session_id,
        elapsed=elapsed
    ).model_dump())
