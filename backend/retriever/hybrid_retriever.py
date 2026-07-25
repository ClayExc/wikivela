"""BM25 + 稠密向量 + RRF + 可选 Reranker 的混合检索器。"""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from typing import Callable, Dict, List, Optional

import jieba
from langchain_core.documents import Document
from rank_bm25 import BM25Okapi

from core.config import settings
from vectorstore.chroma_store import VectorStoreManager
from .reranker import BGEReranker


class HybridRetriever:
    """维护内存 BM25，并与持久化 Chroma 检索结果融合。"""

    def __init__(
        self,
        vector_store_factory: Callable[[], VectorStoreManager],
    ):
        self._vector_store_factory = vector_store_factory
        self.top_k = settings.retrieve_top_k
        self.rerank_top_k = settings.rerank_top_k
        self.bm25: Optional[BM25Okapi] = None
        self.documents: List[Document] = []
        self.reranker: Optional[BGEReranker] = None
        self._lock = RLock()
        self._executor = ThreadPoolExecutor(
            max_workers=2,
            thread_name_prefix="hybrid-retrieve",
        )

    @property
    def vector_store_manager(self) -> VectorStoreManager:
        """第一次稠密检索时才触发 Embedding/Chroma 初始化。"""

        return self._vector_store_factory()

    def _init_reranker(self) -> None:
        """延迟初始化体积较大的 Reranker。"""

        self.reranker = BGEReranker()

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        """中文分词并过滤空白 token。"""

        return [token for token in jieba.cut(text) if token.strip()]

    def build_index(self, documents: List[Document]) -> None:
        """从 SQLite 恢复的全部分块重建 BM25 索引。"""

        with self._lock:
            self.documents = list(documents)
            if not self.documents:
                self.bm25 = None
                return
            tokenized_corpus = [
                self._tokenize(doc.page_content) for doc in self.documents
            ]
            self.bm25 = BM25Okapi(tokenized_corpus)

    def add_documents(self, documents: List[Document]) -> None:
        """添加分块后重建索引。

        ``rank_bm25`` 不支持真正增量更新，Phase 1 数据量下重建更简单且行为可预测。
        """

        with self._lock:
            combined = list(self.documents) + list(documents)
        self.build_index(combined)

    def remove_document(self, doc_id: str) -> None:
        """删除指定文档的全部 BM25 分块。"""

        with self._lock:
            remaining = [
                document
                for document in self.documents
                if document.metadata.get("doc_id") != doc_id
            ]
        self.build_index(remaining)

    def dense_retrieve(
        self,
        query: str,
        k: Optional[int] = None,
    ) -> List[Document]:
        """稠密向量检索"""

        k = k or self.top_k
        return self.vector_store_manager.similarity_search(query, k=k)

    def bm25_retrieve(
        self,
        query: str,
        k: Optional[int] = None,
    ) -> List[Document]:
        """BM25 稀疏检索；零分候选不会进入融合结果。"""

        with self._lock:
            bm25 = self.bm25
            documents = list(self.documents)
        if bm25 is None:
            return []

        tokenized_query = self._tokenize(query)
        if not tokenized_query:
            return []
        scores = bm25.get_scores(tokenized_query)
        ranked = sorted(
            (
                (index, float(score))
                for index, score in enumerate(scores)
                if score > 0
            ),
            key=lambda item: item[1],
            reverse=True,
        )
        return [documents[index] for index, _ in ranked[: k or self.top_k]]

    def sparse_retrieve(
        self,
        query: str,
        k: Optional[int] = None,
    ) -> List[Document]:
        """稀疏检索别名。"""

        return self.bm25_retrieve(query, k)

    @staticmethod
    def rrf_fusion(results_list: List[List[Document]], k: int = 60) -> List[Document]:
        """
        RRF (Reciprocal Rank Fusion) 倒数排名融合
        公式: score = sum(1/(k + rank))
        """
        doc_scores: Dict[str, float] = {}
        doc_map: Dict[str, Document] = {}

        for results in results_list:
            for rank, doc in enumerate(results, start=1):
                # 新数据优先使用稳定 chunk_id；兼容历史数据时回退到内容摘要。
                doc_key = str(doc.metadata.get("chunk_id") or "")
                if not doc_key:
                    raw_key = (
                        f"{doc.metadata.get('source', '')}|"
                        f"{doc.metadata.get('page', '')}|"
                        f"{doc.page_content}"
                    )
                    doc_key = hashlib.sha256(
                        raw_key.encode("utf-8")
                    ).hexdigest()
                if doc_key not in doc_scores:
                    doc_scores[doc_key] = 0
                    doc_map[doc_key] = doc
                doc_scores[doc_key] += 1 / (k + rank)

        # 按融合分数排序
        sorted_docs = sorted(doc_scores.items(), key=lambda x: x[1], reverse=True)
        return [doc_map[doc_key] for doc_key, _ in sorted_docs]

    def rerank(
        self,
        query: str,
        documents: List[Document],
        top_k: Optional[int] = None,
    ) -> List[Document]:
        """使用 BGE Reranker 对融合结果精排。"""

        if not self.reranker:
            self._init_reranker()
        return self.reranker.rerank(  # type: ignore[union-attr]
            query,
            documents,
            top_k=top_k or self.rerank_top_k,
        )

    def retrieve(
        self,
        query: str,
        enable_rerank: Optional[bool] = None,
    ) -> List[Document]:
        """并行执行两路召回，再进行 RRF 和可选精排。"""

        sparse_future = self._executor.submit(self.bm25_retrieve, query)
        dense_future = self._executor.submit(self.dense_retrieve, query)
        bm25_results = sparse_future.result()
        dense_results = dense_future.result()
        fused_results = self.rrf_fusion([bm25_results, dense_results])

        if enable_rerank is None:
            enable_rerank = settings.reranker_enabled
        if enable_rerank:
            return self.rerank(query, fused_results)
        return fused_results[:self.rerank_top_k]

    def invoke(self, query: str, **kwargs) -> List[Document]:
        """兼容 LangChain Retriever 的 ``invoke`` 调用约定。"""

        return self.retrieve(query, enable_rerank=kwargs.get("enable_rerank"))

    def close(self) -> None:
        """释放检索线程池。"""

        self._executor.shutdown(wait=False, cancel_futures=True)
