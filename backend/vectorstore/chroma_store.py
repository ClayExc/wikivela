"""
Chroma向量数据库封装
适配ChromaDB 1.x + langchain-chroma 1.x新API
"""
from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings
from typing import List, Optional
import chromadb

from core.config import settings


class VectorStoreManager:
    """向量数据库管理器"""

    def __init__(self, embedding_function: Embeddings):
        self.embedding_function = embedding_function
        self._vector_store: Optional[Chroma] = None
        # ChromaDB 1.x: 先创建持久化客户端
        self._client = chromadb.PersistentClient(path=settings.chroma_persist_dir)

    @property
    def vector_store(self) -> Chroma:
        """获取或初始化向量库"""
        if self._vector_store is None:
            self._vector_store = Chroma(
                client=self._client,
                collection_name=settings.chroma_collection_name,
                embedding_function=self.embedding_function,
            )
        return self._vector_store

    def add_documents(self, documents):
        """添加文档到向量库"""
        return self.vector_store.add_documents(documents)

    def similarity_search(self, query: str, k: int = None):
        """相似度检索"""
        k = k or settings.retrieve_top_k
        return self.vector_store.similarity_search(query, k=k)

    def similarity_search_with_score(self, query: str, k: int = None):
        """带分数的相似度检索"""
        k = k or settings.retrieve_top_k
        return self.vector_store.similarity_search_with_score(query, k=k)

    def delete(self, ids: List[str]):
        """删除指定ID的文档"""
        return self.vector_store.delete(ids=ids)

    def get_collection_stats(self):
        """获取集合统计信息"""
        collection = self._client.get_collection(settings.chroma_collection_name)
        return collection.count()
