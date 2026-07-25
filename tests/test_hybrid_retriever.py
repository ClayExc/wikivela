"""混合检索器测试。"""

from langchain_core.documents import Document

from retriever.hybrid_retriever import HybridRetriever


class FakeVectorStore:
    def __init__(self, documents):
        self.documents = documents

    def similarity_search(self, query, k):
        return self.documents[:k]


def test_hybrid_retrieval_filters_zero_score_and_deduplicates():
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
        results = retriever.retrieve("Python asyncio", enable_rerank=False)
    finally:
        retriever.close()

    ids = [document.metadata["chunk_id"] for document in results]
    assert ids[0] == "shared"
    assert len(ids) == len(set(ids))
    assert "weather" not in ids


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
