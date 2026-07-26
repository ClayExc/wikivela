"""混合检索的分数、过滤、融合和候选裁剪测试。"""

import time

from langchain_core.documents import Document

from models.retrieval import RankedDocument
from core.config import settings
from retriever.hybrid_retriever import HybridRetriever


class FakeVectorStore:
    def __init__(self, documents):
        self.documents = documents
        self.last_filter = None
        self.calls = 0

    def similarity_search_with_score(self, query, k, where_filter=None):
        self.calls += 1
        self.last_filter = where_filter
        documents = list(self.documents)
        if where_filter:
            condition = where_filter["doc_id"]
            if isinstance(condition, dict):
                allowed = set(condition["$in"])
            else:
                allowed = {condition}
            documents = [
                document
                for document in documents
                if document.metadata.get("doc_id") in allowed
            ]
        return [
            (document, index / 10)
            for index, document in enumerate(documents[:k], start=1)
        ]


class FakeReranker:
    def __init__(self):
        self.candidate_count = 0

    def score_documents(self, query, documents):
        self.candidate_count = len(documents)
        return [float(index) for index in range(len(documents))]


class SlowReranker:
    """模拟 CPU 精排阻塞，验证请求能够按预算降级。"""

    def __init__(self):
        self.calls = 0

    def score_documents(self, query, documents):
        self.calls += 1
        time.sleep(0.1)
        return [1.0 for _ in documents]


def test_hybrid_retrieval_keeps_scores_and_deduplicates():
    shared = Document(
        page_content="Python 支持异步编程",
        metadata={"chunk_id": "shared", "source": "python.txt"},
    )
    sparse_only = Document(
        page_content="Python 通过 asyncio 编写协程",
        metadata={"chunk_id": "sparse", "source": "asyncio.txt"},
    )
    unrelated = Document(
        page_content="今天的天气很好",
        metadata={"chunk_id": "weather", "source": "weather.txt"},
    )
    dense_only = Document(
        page_content="事件循环负责调度任务",
        metadata={"chunk_id": "dense", "source": "loop.txt"},
    )

    manager = FakeVectorStore([shared, dense_only])
    retriever = HybridRetriever(lambda: manager)
    retriever.build_index([shared, sparse_only, unrelated])
    try:
        outcome = retriever.retrieve_with_trace("Python asyncio", mode="hybrid")
    finally:
        retriever.close()

    ids = [
        candidate.document.metadata["chunk_id"]
        for candidate in outcome.candidates
    ]
    assert ids[0] == "shared"
    assert len(ids) == len(set(ids))
    assert "weather" not in ids

    shared_result = next(
        candidate
        for candidate in outcome.candidates
        if candidate.document.metadata["chunk_id"] == "shared"
    )
    assert shared_result.dense_rank == 1
    assert shared_result.dense_distance == 0.1
    assert shared_result.bm25_rank is not None
    assert shared_result.bm25_score is not None
    assert shared_result.rrf_score is not None
    assert shared_result.final_rank == 1
    assert outcome.timings.total_ms >= outcome.timings.fusion_ms


def test_empty_bm25_index_falls_back_to_dense_retrieval():
    dense = Document(
        page_content="向量结果",
        metadata={"chunk_id": "dense"},
    )
    manager = FakeVectorStore([dense])
    retriever = HybridRetriever(lambda: manager)
    retriever.build_index([])
    try:
        assert retriever.retrieve("任意问题", enable_rerank=False) == [dense]
    finally:
        retriever.close()


def test_doc_id_filter_is_shared_by_dense_and_bm25():
    allowed = Document(
        page_content="Python asyncio 指南",
        metadata={"chunk_id": "allowed", "doc_id": "doc-a"},
    )
    blocked = Document(
        page_content="Python asyncio 参考",
        metadata={"chunk_id": "blocked", "doc_id": "doc-b"},
    )
    manager = FakeVectorStore([allowed, blocked])
    retriever = HybridRetriever(lambda: manager)
    retriever.build_index([allowed, blocked])
    try:
        outcome = retriever.retrieve_with_trace(
            "Python asyncio",
            mode="hybrid",
            allowed_doc_ids=["doc-a"],
        )
    finally:
        retriever.close()

    assert manager.last_filter == {"doc_id": "doc-a"}
    assert {
        candidate.document.metadata["doc_id"]
        for candidate in outcome.candidates
    } == {"doc-a"}


def test_empty_filter_short_circuits_without_loading_vector_store():
    manager = FakeVectorStore([])
    retriever = HybridRetriever(lambda: manager)
    try:
        outcome = retriever.retrieve_with_trace(
            "不会执行",
            allowed_doc_ids=[],
        )
    finally:
        retriever.close()

    assert outcome.documents == []
    assert outcome.candidates == []
    assert manager.calls == 0


def test_weighted_rrf_preserves_branch_scores():
    dense_doc = Document(
        page_content="dense",
        metadata={"chunk_id": "dense"},
    )
    sparse_doc = Document(
        page_content="sparse",
        metadata={"chunk_id": "sparse"},
    )
    retriever = HybridRetriever(lambda: FakeVectorStore([]))
    retriever.dense_weight = 1.0
    retriever.sparse_weight = 3.0
    try:
        fused = retriever._rrf_fusion_scored(
            [
                RankedDocument(
                    document=dense_doc,
                    dense_rank=1,
                    dense_distance=0.2,
                )
            ],
            [
                RankedDocument(
                    document=sparse_doc,
                    bm25_rank=1,
                    bm25_score=2.5,
                )
            ],
        )
    finally:
        retriever.close()

    assert [item.document.metadata["chunk_id"] for item in fused] == [
        "sparse",
        "dense",
    ]
    assert fused[0].bm25_score == 2.5
    assert fused[1].dense_distance == 0.2


def test_reranker_only_scores_configured_candidate_pool():
    documents = [
        Document(
            page_content=f"候选 {index}",
            metadata={"chunk_id": f"chunk-{index}"},
        )
        for index in range(25)
    ]
    manager = FakeVectorStore(documents)
    reranker = FakeReranker()
    retriever = HybridRetriever(lambda: manager)
    retriever.reranker = reranker
    retriever.rerank_candidate_k = 7
    retriever.final_top_k = 3
    retriever.build_index([])
    try:
        outcome = retriever.retrieve_with_trace(
            "候选",
            mode="hybrid_rerank",
        )
    finally:
        retriever.close()

    assert reranker.candidate_count == 7
    assert len(outcome.documents) == 3
    assert outcome.candidates[0].rerank_score == 6.0


def test_reranker_timeout_falls_back_and_opens_circuit(monkeypatch):
    document = Document(
        page_content="Agent 架构包含规划、记忆与工具。",
        metadata={"chunk_id": "agent-1", "doc_id": "doc-agent"},
    )
    manager = FakeVectorStore([document])
    reranker = SlowReranker()
    monkeypatch.setattr(settings, "cache_enabled", False)
    monkeypatch.setattr(settings, "reranker_timeout_seconds", 0.01)
    monkeypatch.setattr(
        settings,
        "reranker_circuit_breaker_seconds",
        60,
    )
    monkeypatch.setattr(settings, "reranker_fail_open", True)
    retriever = HybridRetriever(lambda: manager)
    retriever.reranker = reranker
    retriever.build_index([document])
    try:
        started = time.perf_counter()
        first = retriever.retrieve_with_trace(
            "Agent 架构",
            mode="hybrid_rerank",
        )
        first_elapsed = time.perf_counter() - started
        started = time.perf_counter()
        second = retriever.retrieve_with_trace(
            "另一个 Agent 问题",
            mode="hybrid_rerank",
        )
        second_elapsed = time.perf_counter() - started
    finally:
        retriever.close()

    assert first.mode == "hybrid"
    assert first.timings.rerank_applied is False
    assert first.timings.rerank_degraded_reason == "timeout"
    assert first_elapsed < 0.08
    assert second.mode == "hybrid"
    assert second.timings.rerank_degraded_reason == "circuit_open"
    assert second_elapsed < 0.05
    assert reranker.calls == 1


def test_retrieval_cache_reuses_results_and_index_change_invalidates(
    monkeypatch,
):
    document = Document(
        page_content="缓存测试知识",
        metadata={"chunk_id": "cached", "doc_id": "doc-1"},
    )
    manager = FakeVectorStore([document])
    monkeypatch.setattr(settings, "cache_enabled", True)
    retriever = HybridRetriever(lambda: manager)
    retriever.build_index([document])
    try:
        first = retriever.retrieve_with_trace("缓存测试", mode="hybrid")
        second = retriever.retrieve_with_trace("缓存测试", mode="hybrid")
        assert first.timings.cache_hit is False
        assert second.timings.cache_hit is True
        assert manager.calls == 1

        retriever.build_index([document])
        third = retriever.retrieve_with_trace("缓存测试", mode="hybrid")
        assert third.timings.cache_hit is False
        assert manager.calls == 2
    finally:
        retriever.close()


def test_context_selection_removes_near_duplicates_and_promotes_other_docs():
    candidates = [
        RankedDocument(
            document=Document(
                page_content="RAG 系统包含文档解析、向量检索与答案生成。",
                metadata={"chunk_id": "a-1", "doc_id": "doc-a"},
            )
        ),
        RankedDocument(
            document=Document(
                page_content="RAG系统包含文档解析、向量检索与答案生成。",
                metadata={"chunk_id": "a-duplicate", "doc_id": "doc-a"},
            )
        ),
        RankedDocument(
            document=Document(
                page_content="另一章节介绍部署、监控和备份策略。",
                metadata={"chunk_id": "a-2", "doc_id": "doc-a"},
            )
        ),
        RankedDocument(
            document=Document(
                page_content="评估文档介绍召回率和引用有效率。",
                metadata={"chunk_id": "b-1", "doc_id": "doc-b"},
            )
        ),
    ]
    retriever = HybridRetriever(lambda: FakeVectorStore([]))
    retriever.final_top_k = 3
    retriever.context_max_chunks_per_document = 1
    retriever.context_dedup_threshold = 0.85
    try:
        selected, stats = retriever._select_context_candidates(candidates)
    finally:
        retriever.close()

    assert [item.document.metadata["chunk_id"] for item in selected] == [
        "a-1",
        "b-1",
        "a-2",
    ]
    assert stats.near_duplicates_removed == 1
    assert stats.selected_candidates == 3
    assert stats.distinct_documents == 2
