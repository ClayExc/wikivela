"""知识库问答服务。"""

import time
import uuid
from typing import Any, Callable, Dict, Iterator, List

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, AIMessage
from loguru import logger

from chains.qa_chain import QAChainManager
from core.config import settings
from core.exceptions import AppException, LLMCallError, ParamError, SessionNotFoundError
from core.metrics import runtime_metrics
from models.chat import ChatRequest, ChatResponse, SourceInfo, Usage
from models.retrieval import ResolvedRetrievalFilter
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

    @staticmethod
    def _validate_resolved_filter(
        resolved: ResolvedRetrievalFilter,
    ) -> None:
        """拒绝失效的显式过滤，防止意外扩大到全库。"""

        if resolved.allowed_doc_ids is None or resolved.allowed_doc_ids:
            return

        requested = resolved.requested
        if requested is None:
            return
        effective = resolved.effective
        effective_doc_ids = effective.doc_ids if effective else []
        effective_file_types = effective.file_types if effective else []
        if requested.doc_ids and not effective_doc_ids:
            if requested.file_types:
                message = (
                    "指定的 doc_ids 不存在，且所选文件类型没有可检索文档；"
                    "请先通过 /api/v1/document/list 获取真实 doc_id"
                )
            else:
                message = (
                    "指定的 doc_ids 均不存在或尚未处理完成；"
                    "请先通过 /api/v1/document/list 获取 ready 文档的真实 doc_id"
                )
        elif requested.doc_ids and requested.file_types:
            message = "指定文档与文件类型的交集为空，请调整筛选条件"
        else:
            message = "所选文件类型没有 ready 状态的可检索文档"

        logger.warning(
            "检索过滤被拒绝: requested_doc_ids={}, ignored_doc_ids={}, "
            "effective_doc_ids={}, effective_file_types={}, matched_documents=0",
            requested.doc_ids,
            resolved.ignored_doc_ids,
            effective_doc_ids,
            effective_file_types,
        )
        raise ParamError(message)

    def _resolve_filter(self, request: ChatRequest) -> ResolvedRetrievalFilter:
        """在历史加载/问题改写前解析并验证检索范围。"""

        resolved_filter = self.metadata_store.resolve_retrieval_filter(
            request.filters
        )
        self._validate_resolved_filter(resolved_filter)
        filter_notice = resolved_filter.to_notice()
        if filter_notice is not None:
            logger.warning(
                "检索过滤已降级: ignored_doc_ids={}, effective_doc_ids={}, "
                "effective_file_types={}, matched_documents={}",
                filter_notice.ignored_doc_ids,
                filter_notice.effective_doc_ids,
                filter_notice.effective_file_types,
                filter_notice.matched_document_count,
            )
        return resolved_filter

    @staticmethod
    def _build_sources(source_docs) -> List[SourceInfo]:
        """把命中分块转换为稳定、有限长度的公开来源信息。"""

        sources = []
        for doc in source_docs:
            content = doc.page_content
            sources.append(SourceInfo(
                filename=doc.metadata.get("source", "未知"),
                page=doc.metadata.get("page"),
                location=doc.metadata.get("location"),
                content=content[:200] + "..." if len(content) > 200 else content
            ))
        return sources

    @staticmethod
    def _log_retrieval(retrieval, filter_notice, effective_filter) -> None:
        """输出不包含分块全文的结构化检索日志。"""

        if retrieval is None:
            return
        logger.info(
            "检索完成: mode={}, candidates={}, cache_hit={}, dense_ms={:.2f}, "
            "sparse_ms={:.2f}, rerank_ms={:.2f}, total_ms={:.2f}",
            retrieval.mode,
            len(retrieval.candidates),
            retrieval.timings.cache_hit,
            retrieval.timings.dense_ms,
            retrieval.timings.sparse_ms,
            retrieval.timings.rerank_ms,
            retrieval.timings.total_ms,
        )
        if filter_notice is not None:
            logger.warning(
                "降级过滤检索完成: ignored_doc_ids={}, "
                "matched_documents={}, candidates={}",
                filter_notice.ignored_doc_ids,
                filter_notice.matched_document_count,
                len(retrieval.candidates),
            )
        logger.debug(
            "检索详情: {}",
            retrieval.to_debug(filters=effective_filter).model_dump(
                exclude_none=True
            ),
        )

    def _chat_impl(self, request: ChatRequest) -> tuple[ChatResponse, float]:
        """完成非流式问答并返回响应及检索耗时，供指标层复用。"""

        if request.stream:
            raise ParamError(
                "非流式接口不接受 stream=true，请改用 /api/v1/chat/stream"
            )

        start_time = time.time()
        session_id = request.session_id or str(uuid.uuid4())

        # 过滤解析必须早于历史加载和问题改写。这样无效范围可以立即失败，不会像
        # 旧实现一样先调用 LLM 数秒，最后才发现候选集为空。
        resolved_filter = self._resolve_filter(request)
        filter_notice = resolved_filter.to_notice()

        history = self._load_langchain_history(session_id)
        qa_manager = QAChainManager(self.llm_factory, self.retriever)
        allowed_doc_ids = resolved_filter.allowed_doc_ids

        try:
            if history:
                chain = qa_manager.create_history_aware_chain()
                result = chain(
                    {
                        "input": request.query,
                        "chat_history": history,
                        "allowed_doc_ids": allowed_doc_ids,
                    }
                )
            else:
                chain = qa_manager.create_qa_chain()
                result = chain(
                    {
                        "input": request.query,
                        "allowed_doc_ids": allowed_doc_ids,
                    }
                )
        except AppException:
            raise
        except Exception as exc:
            logger.exception("问答流程失败")
            raise LLMCallError("问答生成失败，请稍后重试") from exc

        answer = result["answer"]
        source_docs = result.get("context", [])
        retrieval = result.get("retrieval")
        self._log_retrieval(
            retrieval,
            filter_notice,
            resolved_filter.effective,
        )
        sources = self._build_sources(source_docs)

        self.metadata_store.append_exchange(session_id, request.query, answer)

        elapsed = time.time() - start_time
        logger.info(
            "问答完成: session={}, 耗时={:.2f}s, 来源数={}",
            session_id,
            elapsed,
            len(sources),
        )

        response = ChatResponse(
            answer=answer,
            sources=sources,
            session_id=session_id,
            usage=Usage(**result.get("usage", {})),
            elapsed=elapsed,
            retrieval_debug=(
                retrieval.to_debug(filters=resolved_filter.effective)
                if request.debug_retrieval and retrieval is not None
                else None
            ),
            filter_notice=filter_notice,
        )
        retrieval_ms = retrieval.timings.total_ms if retrieval is not None else 0
        return response, retrieval_ms

    def chat(self, request: ChatRequest) -> ChatResponse:
        """完成一次非流式问答并写入进程内运行指标。"""

        metric_start = time.perf_counter()
        runtime_metrics.chat_started()
        try:
            response, retrieval_ms = self._chat_impl(request)
        except Exception:
            runtime_metrics.chat_finished(
                success=False,
                elapsed_ms=(time.perf_counter() - metric_start) * 1000,
            )
            raise
        runtime_metrics.chat_finished(
            success=True,
            elapsed_ms=(time.perf_counter() - metric_start) * 1000,
            retrieval_ms=retrieval_ms,
        )
        return response

    def stream_chat(
        self,
        request: ChatRequest,
    ) -> Iterator[Dict[str, Any]]:
        """按 ``meta/status/delta/done`` 事件顺序增量生成一次回答。

        成功生成完毕后才写入会话历史，客户端中途取消不会留下只有半段内容的
        助手消息。过滤校验仍发生在任何问题改写和答案模型调用之前。
        """

        metric_start = time.perf_counter()
        runtime_metrics.chat_started()
        success = False
        retrieval_ms: float | None = None
        session_id = request.session_id or str(uuid.uuid4())

        try:
            yield {
                "event": "meta",
                "data": {"session_id": session_id},
            }
            yield {
                "event": "status",
                "data": {"stage": "filtering", "message": "正在确认知识范围"},
            }
            resolved_filter = self._resolve_filter(request)
            filter_notice = resolved_filter.to_notice()
            if filter_notice is not None:
                yield {
                    "event": "filter_notice",
                    "data": filter_notice.model_dump(mode="json"),
                }

            history = self._load_langchain_history(session_id)
            qa_manager = QAChainManager(self.llm_factory, self.retriever)
            if history:
                yield {
                    "event": "status",
                    "data": {
                        "stage": "rewriting",
                        "message": "正在结合对话理解问题",
                    },
                }
            yield {
                "event": "status",
                "data": {"stage": "retrieving", "message": "正在检索相关资料"},
            }
            retrieval = qa_manager.prepare_retrieval(
                request.query,
                history=history,
                allowed_doc_ids=resolved_filter.allowed_doc_ids,
            )
            retrieval_ms = retrieval.timings.total_ms
            self._log_retrieval(
                retrieval,
                filter_notice,
                resolved_filter.effective,
            )

            source_docs = retrieval.documents
            usage: Dict[str, int] = {}
            answer_parts: list[str] = []
            yield {
                "event": "status",
                "data": {"stage": "generating", "message": "正在组织回答"},
            }

            if not source_docs:
                answer_parts.append(QAChainManager.NO_CONTEXT_ANSWER)
                yield {
                    "event": "delta",
                    "data": {"content": QAChainManager.NO_CONTEXT_ANSWER},
                }
            else:
                for content, chunk_usage in qa_manager.stream_answer(
                    request.query,
                    source_docs,
                    history=history,
                ):
                    if content:
                        answer_parts.append(content)
                        yield {
                            "event": "delta",
                            "data": {"content": content},
                        }
                    if any(chunk_usage.values()):
                        usage = chunk_usage

            answer = "".join(answer_parts)
            sources = self._build_sources(source_docs)
            self.metadata_store.append_exchange(
                session_id,
                request.query,
                answer,
            )
            elapsed = time.perf_counter() - metric_start
            response = ChatResponse(
                answer=answer,
                sources=sources,
                session_id=session_id,
                usage=Usage(**usage),
                elapsed=elapsed,
                retrieval_debug=(
                    retrieval.to_debug(filters=resolved_filter.effective)
                    if request.debug_retrieval
                    else None
                ),
                filter_notice=filter_notice,
            )
            payload = response.model_dump(mode="json")
            for optional_field in ("retrieval_debug", "filter_notice"):
                if payload[optional_field] is None:
                    payload.pop(optional_field)
            for source in payload["sources"]:
                if source.get("location") is None:
                    source.pop("location")
            success = True
            yield {"event": "done", "data": payload}
        except GeneratorExit:
            # 浏览器取消/断连会关闭同步生成器；保留原异常语义交给 API 记录取消。
            raise
        except AppException:
            raise
        except Exception as exc:
            logger.exception("流式问答流程失败")
            raise LLMCallError("流式问答生成失败，请稍后重试") from exc
        finally:
            runtime_metrics.chat_finished(
                success=success,
                elapsed_ms=(time.perf_counter() - metric_start) * 1000,
                retrieval_ms=retrieval_ms,
            )

    def get_history(self, session_id: str):
        """读取完整会话历史。"""

        if not self.metadata_store.session_exists(session_id):
            raise SessionNotFoundError(f"会话不存在: {session_id}")
        return self.metadata_store.get_chat_history(session_id)

    def list_sessions(self, page: int, page_size: int):
        """返回分页会话摘要。"""

        return self.metadata_store.list_sessions(page, page_size)

    def rename_session(self, session_id: str, title: str) -> None:
        """修改会话标题。"""

        if not self.metadata_store.rename_session(session_id, title):
            raise SessionNotFoundError(f"会话不存在: {session_id}")

    def delete_history(self, session_id: str) -> None:
        """删除会话及其全部消息。"""

        if not self.metadata_store.delete_session(session_id):
            raise SessionNotFoundError(f"会话不存在: {session_id}")
