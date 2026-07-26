"""问答服务与会话持久化测试。"""

import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.runnables import RunnableLambda
from loguru import logger

from models.chat import ChatRequest
from models.retrieval import (
    RankedDocument,
    ResolvedRetrievalFilter,
    RetrievalFilter,
    RetrievalOutcome,
    RetrievalTimings,
)
from core.exceptions import ParamError
from services.qa_service import QAService
from storage.metadata_store import MetadataStore


class FakeRetriever:
    def __init__(self, documents):
        self.documents = documents
        self.queries = []
        self.allowed_doc_ids = None

    def invoke(self, query, **kwargs):
        self.queries.append(query)
        return self.documents

    def retrieve_with_trace(self, query, allowed_doc_ids=None):
        self.queries.append(query)
        self.allowed_doc_ids = allowed_doc_ids
        documents = [
            document
            for document in self.documents
            if allowed_doc_ids is None
            or document.metadata.get("doc_id") in set(allowed_doc_ids)
        ]
        candidates = []
        for rank, document in enumerate(documents, start=1):
            candidates.append(
                RankedDocument(
                    document=document,
                    dense_rank=rank,
                    dense_distance=rank / 10,
                    final_rank=rank,
                )
            )
        return RetrievalOutcome(
            query=query,
            mode="hybrid",
            documents=documents,
            candidates=candidates,
            timings=RetrievalTimings(dense_ms=1, total_ms=1),
        )


def _fake_llm():
    return RunnableLambda(
        lambda _: AIMessage(
            content="这是模拟回答[1]",
            usage_metadata={
                "input_tokens": 8,
                "output_tokens": 4,
                "total_tokens": 12,
            },
        )
    )


def test_chat_persists_history_and_usage(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    retriever = FakeRetriever(
        [
            Document(
                page_content="测试资料正文",
                metadata={"source": "guide.txt", "page": 1},
            )
        ]
    )
    service = QAService(retriever, store, _fake_llm)

    response = service.chat(ChatRequest(query="资料写了什么？"))

    assert response.answer == "这是模拟回答[1]"
    assert response.sources[0].filename == "guide.txt"
    assert response.usage.total_tokens == 12
    history = service.get_history(response.session_id)
    assert [message.role for message in history] == ["user", "assistant"]
    quality = store.get_quality_stats()
    assert quality.answers_total == 1
    assert quality.citations_valid == 1


def test_history_rewrite_and_answer_usage_are_aggregated(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    store.append_exchange("session-usage", "上一轮问题", "上一轮回答")
    retriever = FakeRetriever(
        [
            Document(
                page_content="测试资料正文",
                metadata={"source": "guide.txt", "page": 1},
            )
        ]
    )
    model = FakeListChatModel(
        responses=["改写后的独立问题", "这是本轮回答[1]"]
    )
    service = QAService(retriever, store, lambda: model)

    response = service.chat(
        ChatRequest(
            query="那它有什么作用？",
            session_id="session-usage",
        )
    )

    assert retriever.queries[-1] == "改写后的独立问题"
    assert response.usage.total_tokens > 0
    assert response.usage.estimated is True


def test_no_context_does_not_initialize_llm(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    retriever = FakeRetriever([])

    def unexpected_llm_load():
        raise AssertionError("无检索上下文时不应加载或调用 LLM")

    service = QAService(retriever, store, unexpected_llm_load)
    response = service.chat(ChatRequest(query="未知问题"))

    assert response.answer == "根据现有资料无法回答这个问题。"
    assert response.usage.total_tokens == 0


def test_filters_and_debug_trace_do_not_expose_chunk_content(
    tmp_path,
    monkeypatch,
):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    monkeypatch.setattr(
        store,
        "resolve_retrieval_filter",
        lambda requested: ResolvedRetrievalFilter(
            requested=requested,
            effective=RetrievalFilter(
                doc_ids=["doc-a"],
                file_types=["pdf"],
            ),
            allowed_doc_ids=["doc-a"],
        ),
    )
    retriever = FakeRetriever(
        [
            Document(
                page_content="不应出现在调试数据中的完整正文",
                metadata={
                    "chunk_id": "chunk-a",
                    "doc_id": "doc-a",
                    "source": "guide.pdf",
                    "page": 2,
                },
            ),
            Document(
                page_content="被过滤的正文",
                metadata={
                    "chunk_id": "chunk-b",
                    "doc_id": "doc-b",
                    "source": "other.txt",
                },
            ),
        ]
    )
    service = QAService(retriever, store, _fake_llm)

    response = service.chat(
        ChatRequest(
            query="资料内容是什么？",
            filters=RetrievalFilter(
                doc_ids=["doc-a", "doc-b"],
                file_types=["PDF"],
            ),
            debug_retrieval=True,
        )
    )

    assert retriever.allowed_doc_ids == ["doc-a"]
    assert response.retrieval_debug is not None
    assert response.retrieval_debug.query == "资料内容是什么？"
    assert response.retrieval_debug.candidates[0].chunk_id == "chunk-a"
    debug_json = response.retrieval_debug.model_dump_json()
    assert "完整正文" not in debug_json
    assert "被过滤" not in debug_json


def test_invalid_doc_ids_fall_back_to_valid_file_type_with_notice(
    tmp_path,
    monkeypatch,
):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    requested = RetrievalFilter(
        doc_ids=["string"],
        file_types=["pdf"],
    )
    monkeypatch.setattr(
        store,
        "resolve_retrieval_filter",
        lambda _: ResolvedRetrievalFilter(
            requested=requested,
            effective=RetrievalFilter(file_types=["pdf"]),
            allowed_doc_ids=["pdf-1", "pdf-2"],
            ignored_doc_ids=["string"],
        ),
    )
    retriever = FakeRetriever(
        [
            Document(
                page_content="RAG 资料",
                metadata={
                    "chunk_id": "chunk-1",
                    "doc_id": "pdf-1",
                    "source": "rag.pdf",
                },
            )
        ]
    )
    service = QAService(retriever, store, _fake_llm)

    warning_messages = []
    sink_id = logger.add(
        warning_messages.append,
        level="WARNING",
        format="{message}",
    )
    try:
        response = service.chat(
            ChatRequest(
                query="如何构建 RAG？",
                filters=requested,
                debug_retrieval=True,
            )
        )
    finally:
        logger.remove(sink_id)

    assert retriever.allowed_doc_ids == ["pdf-1", "pdf-2"]
    assert response.filter_notice is not None
    assert response.filter_notice.ignored_doc_ids == ["string"]
    assert response.filter_notice.effective_file_types == ["pdf"]
    assert response.filter_notice.matched_document_count == 2
    assert response.retrieval_debug is not None
    assert response.retrieval_debug.filters == RetrievalFilter(file_types=["pdf"])
    joined_warnings = "\n".join(warning_messages)
    assert "ignored_doc_ids=['string']" in joined_warnings
    assert "matched_documents=2" in joined_warnings
    assert "candidates=1" in joined_warnings


@pytest.mark.parametrize(
    ("requested", "effective"),
    [
        (
            RetrievalFilter(doc_ids=["missing"]),
            RetrievalFilter(),
        ),
        (
            RetrievalFilter(file_types=["md"]),
            RetrievalFilter(file_types=["md"]),
        ),
        (
            RetrievalFilter(doc_ids=["txt-1"], file_types=["pdf"]),
            RetrievalFilter(doc_ids=["txt-1"], file_types=["pdf"]),
        ),
    ],
)
def test_empty_explicit_filter_fails_before_history_or_llm(
    tmp_path,
    monkeypatch,
    requested,
    effective,
):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    store.append_exchange("existing-session", "上一问", "上一答")
    monkeypatch.setattr(
        store,
        "resolve_retrieval_filter",
        lambda _: ResolvedRetrievalFilter(
            requested=requested,
            effective=effective,
            allowed_doc_ids=[],
            ignored_doc_ids=(
                requested.doc_ids if not effective.doc_ids else []
            ),
        ),
    )
    monkeypatch.setattr(
        store,
        "get_chat_history",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("过滤失败时不应加载历史")
        ),
    )

    def unexpected_llm_load():
        raise AssertionError("过滤失败时不应加载或调用 LLM")

    service = QAService(FakeRetriever([]), store, unexpected_llm_load)

    with pytest.raises(ParamError):
        service.chat(
            ChatRequest(
                query="测试",
                session_id="existing-session",
                filters=requested,
            )
        )


def test_history_debug_uses_rewritten_retrieval_query(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    store.append_exchange("session-1", "上一问", "上一答")
    retriever = FakeRetriever(
        [
            Document(
                page_content="上下文",
                metadata={"chunk_id": "chunk-1", "source": "guide.txt"},
            )
        ]
    )
    service = QAService(retriever, store, _fake_llm)

    response = service.chat(
        ChatRequest(
            query="它还有什么特点？",
            session_id="session-1",
            debug_retrieval=True,
        )
    )

    assert response.retrieval_debug is not None
    assert response.retrieval_debug.query == "这是模拟回答[1]"


def test_stream_chat_yields_status_delta_done_and_persists(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    retriever = FakeRetriever(
        [
            Document(
                page_content="流式上下文",
                metadata={"chunk_id": "stream-1", "source": "guide.txt"},
            )
        ]
    )
    service = QAService(retriever, store, _fake_llm)

    events = list(
        service.stream_chat(
            ChatRequest(query="流式问题", stream=True, debug_retrieval=True)
        )
    )

    assert events[0]["event"] == "meta"
    assert any(event["event"] == "status" for event in events)
    deltas = [
        event["data"]["content"]
        for event in events
        if event["event"] == "delta"
    ]
    assert "".join(deltas) == "这是模拟回答[1]"
    done = next(event["data"] for event in events if event["event"] == "done")
    assert done["answer"] == "这是模拟回答[1]"
    assert done["usage"]["total_tokens"] == 12
    assert done["usage"]["estimated"] is False
    assert done["retrieval_debug"]["query"] == "流式问题"
    history = service.get_history(done["session_id"])
    assert [message.role for message in history] == ["user", "assistant"]


def test_chat_removes_citation_that_has_no_matching_source(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    retriever = FakeRetriever(
        [
            Document(
                page_content="只有一个来源",
                metadata={"chunk_id": "only-1", "source": "only.txt"},
            )
        ]
    )

    def invalid_citation_llm():
        return RunnableLambda(
            lambda _: AIMessage(content="合法事实[1]，错误引用[4]。")
        )

    service = QAService(retriever, store, invalid_citation_llm)
    response = service.chat(ChatRequest(query="测试引用"))

    assert response.answer == "合法事实[1]，错误引用。"
    history = service.get_history(response.session_id)
    assert history[-1].content == "合法事实[1]，错误引用。"
