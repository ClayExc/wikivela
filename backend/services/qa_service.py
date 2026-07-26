"""知识库问答服务。"""

import time
import uuid
from contextlib import contextmanager
from threading import BoundedSemaphore
from typing import Any, Callable, Dict, Iterator, List

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, AIMessage
from loguru import logger

from cache.redis_coordinator import RedisCoordinator
from chains.qa_chain import QAChainManager
from chains.citations import (
    CitationStreamFilter,
    CitationValidation,
    validate_citations,
)
from core.config import settings
from core.exceptions import (
    AppException,
    LLMCallError,
    ParamError,
    ServiceBusyError,
    SessionNotFoundError,
)
from core.metrics import runtime_metrics
from core.token_usage import complete_usage, merge_usage
from models.chat import ChatRequest, ChatResponse, SourceInfo, Usage
from models.quality import QAQualityAudit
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
        redis_coordinator: RedisCoordinator | None = None,
    ):
        self.retriever = retriever
        self.metadata_store = metadata_store
        self.llm_factory = llm_factory
        self.redis_coordinator = redis_coordinator
        self._chat_semaphore = BoundedSemaphore(
            value=settings.chat_local_concurrency
        )

    @contextmanager
    def _chat_capacity(self):
        """同时限制单 Worker 与全部 Worker 的问答并发，避免 CPU/LLM 被压垮。"""

        acquired = self._chat_semaphore.acquire(
            timeout=settings.chat_concurrency_wait_seconds
        )
        if not acquired:
            raise ServiceBusyError("当前 Worker 问答并发已满，请稍后重试")
        try:
            if self.redis_coordinator is None:
                yield
                return
            with self.redis_coordinator.concurrency_slot(
                "chat",
                limit=settings.chat_global_concurrency,
                ttl_seconds=max(settings.redis_lock_timeout, 30),
                wait_seconds=settings.chat_concurrency_wait_seconds,
            ):
                yield
        finally:
            self._chat_semaphore.release()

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

    def _record_quality_audit(
        self,
        *,
        session_id: str,
        answer: str,
        sources: List[SourceInfo],
        usage: Usage,
        retrieval,
        citations: CitationValidation,
        elapsed_ms: float,
    ) -> None:
        """尽力记录匿名质量特征；审计失败不能覆盖已经生成的用户答案。"""

        try:
            selection = retrieval.context_selection
            input_cost = (
                usage.prompt_tokens
                * settings.llm_input_cost_per_million
                / 1_000_000
            )
            output_cost = (
                usage.completion_tokens
                * settings.llm_output_cost_per_million
                / 1_000_000
            )
            query_plan = retrieval.query_plan
            self.metadata_store.record_qa_audit(
                QAQualityAudit(
                    session_id=session_id,
                    source_count=len(sources),
                    citations_total=citations.total,
                    citations_valid=citations.valid,
                    citations_invalid=citations.invalid,
                    answer_char_count=len(answer),
                    prompt_tokens=usage.prompt_tokens,
                    completion_tokens=usage.completion_tokens,
                    total_tokens=usage.total_tokens,
                    retrieval_ms=retrieval.timings.total_ms,
                    elapsed_ms=elapsed_ms,
                    cache_hit=retrieval.timings.cache_hit,
                    retrieval_mode=retrieval.mode,
                    context_candidates=selection.input_candidates,
                    context_selected=selection.selected_candidates,
                    llm_model=settings.llm_model,
                    query_intent=(
                        query_plan.intent if query_plan else "factual"
                    ),
                    hyde_used=bool(query_plan and query_plan.hyde_used),
                    input_cost_usd=input_cost,
                    output_cost_usd=output_cost,
                    estimated_cost_usd=input_cost + output_cost,
                    token_usage_estimated=usage.estimated,
                )
            )
        except Exception:
            logger.exception("问答质量审计写入失败: session={}", session_id)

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

        source_docs = result.get("context", [])
        citation_validation = validate_citations(
            result["answer"],
            len(source_docs),
        )
        answer = citation_validation.answer
        runtime_metrics.citation_validation(
            total=citation_validation.total,
            invalid=citation_validation.invalid,
        )
        if citation_validation.removed_numbers:
            logger.warning(
                "已移除越界引用: session={}, source_count={}, numbers={}",
                session_id,
                len(source_docs),
                citation_validation.removed_numbers,
            )
        retrieval = result.get("retrieval")
        self._log_retrieval(
            retrieval,
            filter_notice,
            resolved_filter.effective,
        )
        runtime_metrics.context_selection(
            candidates=retrieval.context_selection.input_candidates,
            selected=retrieval.context_selection.selected_candidates,
        )
        sources = self._build_sources(source_docs)
        usage = complete_usage(
            Usage(
                **result.get("usage", {}),
                estimated=bool(result.get("usage_estimated", False)),
            ),
            query=request.query,
            answer=answer,
            documents=source_docs,
            history=history,
            baseline_tokens=(
                int(retrieval.planning_usage.get("total_tokens", 0))
                if retrieval is not None
                else 0
            ),
        )

        self.metadata_store.append_exchange(session_id, request.query, answer)

        elapsed = time.time() - start_time
        logger.info(
            "问答完成: session={}, 耗时={:.2f}s, 来源数={}",
            session_id,
            elapsed,
            len(sources),
        )
        if retrieval is not None:
            self._record_quality_audit(
                session_id=session_id,
                answer=answer,
                sources=sources,
                usage=usage,
                retrieval=retrieval,
                citations=citation_validation,
                elapsed_ms=elapsed * 1000,
            )

        response = ChatResponse(
            answer=answer,
            sources=sources,
            session_id=session_id,
            usage=usage,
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
            with self._chat_capacity():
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

    def _stream_chat_impl(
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
            runtime_metrics.context_selection(
                candidates=retrieval.context_selection.input_candidates,
                selected=retrieval.context_selection.selected_candidates,
            )

            source_docs = retrieval.documents
            planning_usage = dict(retrieval.planning_usage)
            planning_tokens = int(
                planning_usage.get("total_tokens", 0)
            )
            usage: Dict[str, int] = planning_usage
            usage_estimated = retrieval.planning_usage_estimated
            answer_parts: list[str] = []
            citation_validation = validate_citations("", len(source_docs))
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
                citation_filter = CitationStreamFilter(len(source_docs))
                for content, chunk_usage in qa_manager.stream_answer(
                    request.query,
                    source_docs,
                    history=history,
                ):
                    if content:
                        filtered_content = citation_filter.feed(content)
                        if filtered_content:
                            answer_parts.append(filtered_content)
                            yield {
                                "event": "delta",
                                "data": {"content": filtered_content},
                            }
                    if any(chunk_usage.values()):
                        usage = merge_usage(
                            planning_usage,
                            chunk_usage,
                        )
                tail, citation_validation = citation_filter.finish()
                if tail:
                    answer_parts.append(tail)
                    yield {
                        "event": "delta",
                        "data": {"content": tail},
                    }
                runtime_metrics.citation_validation(
                    total=citation_validation.total,
                    invalid=citation_validation.invalid,
                )
                if citation_validation.removed_numbers:
                    logger.warning(
                        "已移除流式越界引用: session={}, "
                        "source_count={}, numbers={}",
                        session_id,
                        len(source_docs),
                        citation_validation.removed_numbers,
                    )

            answer = "".join(answer_parts)
            sources = self._build_sources(source_docs)
            usage_model = complete_usage(
                Usage(**usage, estimated=usage_estimated),
                query=request.query,
                answer=answer,
                documents=source_docs,
                history=history,
                baseline_tokens=planning_tokens,
            )
            self.metadata_store.append_exchange(
                session_id,
                request.query,
                answer,
            )
            elapsed = time.perf_counter() - metric_start
            self._record_quality_audit(
                session_id=session_id,
                answer=answer,
                sources=sources,
                usage=usage_model,
                retrieval=retrieval,
                citations=citation_validation,
                elapsed_ms=elapsed * 1000,
            )
            response = ChatResponse(
                answer=answer,
                sources=sources,
                session_id=session_id,
                usage=usage_model,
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

    def stream_chat(
        self,
        request: ChatRequest,
    ) -> Iterator[Dict[str, Any]]:
        """在完整 SSE 生命周期内持有并发令牌，断连时自动释放。"""

        with self._chat_capacity():
            yield from self._stream_chat_impl(request)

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
