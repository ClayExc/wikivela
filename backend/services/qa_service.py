"""知识库问答服务。"""

import time
import uuid
from typing import Callable, List

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, AIMessage
from loguru import logger

from chains.qa_chain import QAChainManager
from core.config import settings
from core.exceptions import AppException, LLMCallError, ParamError, SessionNotFoundError
from models.chat import ChatRequest, ChatResponse, SourceInfo, Usage
from retriever.hybrid_retriever import HybridRetriever
from storage.metadata_store import MetadataStore


class QAService:
    """执行检索增强问答，并把成功对话持久化到 SQLite。"""

    def __init__(
        self,
        retriever: HybridRetriever,
        metadata_store: MetadataStore,
        llm_factory: Callable[[], BaseChatModel],
    ):
        self.retriever = retriever
        self.metadata_store = metadata_store
        self.llm_factory = llm_factory

    def _load_langchain_history(self, session_id: str) -> List:
        """把持久化消息转换为 LangChain 消息对象。"""

        messages = self.metadata_store.get_chat_history(
            session_id,
            limit_messages=settings.max_history_turns * 2,
        )
        result = []
        for message in messages:
            if message.role == "user":
                result.append(HumanMessage(content=message.content))
            else:
                result.append(AIMessage(content=message.content))
        return result

    def chat(self, request: ChatRequest) -> ChatResponse:
        """完成一次非流式问答。"""

        if request.stream:
            raise ParamError("Phase 1 暂不支持流式输出，请将 stream 设为 false")

        start_time = time.time()
        session_id = request.session_id or str(uuid.uuid4())
        history = self._load_langchain_history(session_id)
        qa_manager = QAChainManager(self.llm_factory, self.retriever)

        try:
            if history:
                chain = qa_manager.create_history_aware_chain()
                result = chain(
                    {
                        "input": request.query,
                        "chat_history": history,
                    }
                )
            else:
                chain = qa_manager.create_qa_chain()
                result = chain({"input": request.query})
        except AppException:
            raise
        except Exception as exc:
            logger.exception("问答流程失败")
            raise LLMCallError("问答生成失败，请稍后重试") from exc

        answer = result["answer"]
        source_docs = result.get("context", [])

        sources = []
        for doc in source_docs:
            content = doc.page_content
            sources.append(SourceInfo(
                filename=doc.metadata.get("source", "未知"),
                page=doc.metadata.get("page"),
                content=content[:200] + "..." if len(content) > 200 else content
            ))

        self.metadata_store.append_exchange(session_id, request.query, answer)

        elapsed = time.time() - start_time
        logger.info(
            "问答完成: session={}, 耗时={:.2f}s, 来源数={}",
            session_id,
            elapsed,
            len(sources),
        )

        return ChatResponse(
            answer=answer,
            sources=sources,
            session_id=session_id,
            usage=Usage(**result.get("usage", {})),
            elapsed=elapsed,
        )

    def get_history(self, session_id: str):
        """读取完整会话历史。"""

        if not self.metadata_store.session_exists(session_id):
            raise SessionNotFoundError(f"会话不存在: {session_id}")
        return self.metadata_store.get_chat_history(session_id)

    def delete_history(self, session_id: str) -> None:
        """删除会话及其全部消息。"""

        if not self.metadata_store.delete_session(session_id):
            raise SessionNotFoundError(f"会话不存在: {session_id}")
