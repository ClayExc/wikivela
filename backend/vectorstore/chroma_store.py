"""Chroma 向量数据库封装。"""

from __future__ import annotations

from typing import Callable, List, Optional, Sequence

import chromadb
from chromadb.errors import NotFoundError
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from core.config import settings
from core.exceptions import AppException, VectorStoreError


class VectorStoreManager:
    """提供显式向量 ID、批量删除和延迟 Embedding 初始化。"""

    def __init__(
        self,
        embedding_factory: Callable[[], Embeddings],
        persist_dir: Optional[str] = None,
        collection_name: Optional[str] = None,
    ):
        self._embedding_factory = embedding_factory
        self.persist_dir = persist_dir or settings.chroma_persist_dir
        self.collection_name = collection_name or settings.chroma_collection_name
        self._vector_store: Optional[Chroma] = None
        self._client: Optional[chromadb.ClientAPI] = None

    @property
    def client(self):
        """延迟创建 Chroma 客户端。"""

        if self._client is None:
            self._client = chromadb.PersistentClient(path=self.persist_dir)
        return self._client

    @property
    def vector_store(self) -> Chroma:
        """首次向量操作时才加载 Embedding 模型和 Chroma Collection。"""

        if self._vector_store is None:
            self._vector_store = Chroma(
                client=self.client,
                collection_name=self.collection_name,
                embedding_function=self._embedding_factory(),
                collection_metadata={"hnsw:space": "cosine"},
            )
        return self._vector_store

    def add_documents(
        self,
        documents: Sequence[Document],
        ids: Optional[Sequence[str]] = None,
    ) -> list[str]:
        """批量写入文档，优先使用业务层生成的稳定 chunk ID。"""

        try:
            return self.vector_store.add_documents(
                list(documents),
                ids=list(ids) if ids is not None else None,
            )
        except AppException:
            # 保留模型加载错误等业务异常的错误码和可操作提示。
            raise
        except Exception as exc:
            raise VectorStoreError(
                "向量入库失败，请根据 trace_id 查看服务日志"
            ) from exc

    def similarity_search(
        self,
        query: str,
        k: Optional[int] = None,
        where_filter: Optional[dict] = None,
    ) -> list[Document]:
        """返回稠密向量检索结果。"""

        try:
            return self.vector_store.similarity_search(
                query,
                k=k or settings.retrieve_top_k,
                filter=where_filter,
            )
        except AppException:
            raise
        except Exception as exc:
            raise VectorStoreError(
                "向量检索失败，请根据 trace_id 查看服务日志"
            ) from exc

    def similarity_search_with_score(
        self,
        query: str,
        k: Optional[int] = None,
        where_filter: Optional[dict] = None,
    ):
        """返回携带距离的稠密检索结果，可在向量检索前应用元数据过滤。"""

        try:
            return self.vector_store.similarity_search_with_score(
                query,
                k=k or settings.retrieve_top_k,
                filter=where_filter,
            )
        except AppException:
            raise
        except Exception as exc:
            raise VectorStoreError(
                "向量检索失败，请根据 trace_id 查看服务日志"
            ) from exc

    def delete(self, ids: List[str]) -> None:
        """按稳定向量 ID 批量删除；空列表保持幂等。"""

        if not ids:
            return
        try:
            # 删除无需计算向量。直接操作 collection，避免入库失败后的
            # 回滚阶段再次初始化或下载 Embedding 模型。
            collection = self.client.get_collection(self.collection_name)
            collection.delete(ids=ids)
        except NotFoundError:
            # collection 尚未创建等同于没有待删除数据，回滚保持幂等。
            return
        except AppException:
            raise
        except Exception as exc:
            raise VectorStoreError(
                "删除向量失败，请根据 trace_id 查看服务日志"
            ) from exc

    def get_collection_stats(self) -> int:
        """获取向量数量；Collection 尚未创建时返回 0。"""

        try:
            collection = self.client.get_collection(self.collection_name)
            return collection.count()
        except NotFoundError:
            return 0
        except Exception as exc:
            raise VectorStoreError(f"读取向量库统计失败: {exc}") from exc

    def rebuild_documents(
        self,
        documents: Sequence[Document],
        ids: Sequence[str],
    ) -> int:
        """清空并重建 Collection；仅供停机运维 CLI 显式调用。"""

        if len(documents) != len(ids):
            raise ValueError("documents 与 ids 数量必须一致")
        try:
            try:
                self.client.delete_collection(self.collection_name)
            except NotFoundError:
                pass
            self._vector_store = None
            if documents:
                self.add_documents(documents, ids=ids)
            return len(documents)
        except AppException:
            raise
        except Exception as exc:
            self._vector_store = None
            raise VectorStoreError(
                "重建向量索引失败；SQLite 和原始文件未被修改，可修复后重试"
            ) from exc
