"""
混合检索器：BM25稀疏检索 + 稠密向量检索 + RRF结果融合 + Reranker精排
"""
from typing import List, Dict
from rank_bm25 import BM25Okapi
import jieba
from langchain_core.documents import Document

from core.config import settings
from .reranker import BGEReranker


class HybridRetriever:
    """混合检索器（多路召回+融合+精排）"""

    def __init__(self, vector_store_manager):
        self.vector_store_manager = vector_store_manager
        self.top_k = settings.retrieve_top_k
        self.rerank_top_k = settings.rerank_top_k
        self.bm25: BM25Okapi = None
        self.documents: List[Document] = []
        self.reranker: BGEReranker = None
        # 延迟加载Reranker，避免启动慢
        # self._init_reranker()

    def _init_reranker(self):
        """初始化Reranker"""
        self.reranker = BGEReranker()

    def build_index(self, documents: List[Document]):
        """构建BM25索引"""
        self.documents = documents
        # 中文分词
        tokenized_corpus = [list(jieba.cut(doc.page_content)) for doc in documents]
        self.bm25 = BM25Okapi(tokenized_corpus)

    def add_documents(self, documents: List[Document]):
        """添加文档并重建索引"""
        self.documents.extend(documents)
        self.build_index(self.documents)

    def dense_retrieve(self, query: str, k: int = None) -> List[Document]:
        """稠密向量检索"""
        k = k or self.top_k
        return self.vector_store_manager.similarity_search(query, k=k)

    def bm25_retrieve(self, query: str, k: int = None) -> List[Document]:
        """BM25稀疏检索"""
        if not self.bm25:
            return []
        k = k or self.top_k
        tokenized_query = list(jieba.cut(query))
        scores = self.bm25.get_scores(tokenized_query)
        # 按分数排序取top_k
        top_n_indices = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:k]
        return [self.documents[i] for i in top_n_indices]

    def sparse_retrieve(self, query: str, k: int = None) -> List[Document]:
        """稀疏检索别名"""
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
                # 用内容+来源作为唯一标识
                doc_key = f"{doc.metadata.get('source', '')}_{doc.page_content[:100]}"
                if doc_key not in doc_scores:
                    doc_scores[doc_key] = 0
                    doc_map[doc_key] = doc
                doc_scores[doc_key] += 1 / (k + rank)

        # 按融合分数排序
        sorted_docs = sorted(doc_scores.items(), key=lambda x: x[1], reverse=True)
        return [doc_map[doc_key] for doc_key, _ in sorted_docs]

    def rerank(self, query: str, documents: List[Document], top_k: int = None) -> List[Document]:
        """
        Reranker精排
        使用BGE-Reranker对检索结果精排
        """
        if not self.reranker:
            self._init_reranker()
        top_k = top_k or self.rerank_top_k
        return self.reranker.rerank(query, documents, top_k=top_k)

    def retrieve(self, query: str, enable_rerank: bool = False) -> List[Document]:
        """完整检索流程：多路召回 + 融合 + 精排"""
        # 1. 两路召回
        bm25_results = self.bm25_retrieve(query)
        dense_results = self.dense_retrieve(query)

        # 2. RRF结果融合
        fused_results = self.rrf_fusion([bm25_results, dense_results])

        # 3. Reranker精排（可选，默认关闭）
        if enable_rerank:
            fused_results = self.rerank(query, fused_results)
            return fused_results

        return fused_results[:self.rerank_top_k]

    def invoke(self, query: str, **kwargs) -> List[Document]:
        """兼容LangChain Retriever接口"""
        return self.retrieve(query)
