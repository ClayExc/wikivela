"""应用依赖工厂。

使用 ``lru_cache`` 提供进程内单例，同时保留构造器注入能力，测试无需真实模型或
Chroma。所有重量级依赖都在首次使用时初始化。
"""

from functools import lru_cache

from cache.redis_coordinator import RedisCoordinator
from core.llm import get_llm, get_embeddings
from core.config import settings
from document_processor.processor import DocumentProcessor
from document_processor.splitters import SemanticParentChildSplitter
from retriever.hybrid_retriever import HybridRetriever
from services.document_service import DocumentService
from services.agent_service import AgentService
from services.qa_service import QAService
from storage.metadata_store import MetadataStore
from vectorstore.chroma_store import VectorStoreManager


@lru_cache(maxsize=1)
def get_metadata_store() -> MetadataStore:
    store = MetadataStore(settings.sqlite_db_path)
    store.initialize()
    return store


@lru_cache(maxsize=1)
def get_document_processor() -> DocumentProcessor:
    if settings.semantic_chunking_enabled:
        return DocumentProcessor(
            SemanticParentChildSplitter(get_embeddings)
        )
    return DocumentProcessor()


@lru_cache(maxsize=1)
def get_vector_store() -> VectorStoreManager:
    return VectorStoreManager(get_embeddings)


@lru_cache(maxsize=1)
def get_redis_coordinator() -> RedisCoordinator:
    """创建 Redis（远程字典服务器）协调器；连接在首次操作时延迟建立。"""

    return RedisCoordinator()


@lru_cache(maxsize=1)
def get_hybrid_retriever() -> HybridRetriever:
    """从 SQLite 恢复全部分块，保证重启后 BM25 与 Chroma 语料一致。"""

    metadata_store = get_metadata_store()
    retriever = HybridRetriever(
        get_vector_store,
        redis_coordinator=get_redis_coordinator(),
        corpus_loader=metadata_store.list_chunks,
    )
    retriever.build_index(metadata_store.list_chunks())
    return retriever


@lru_cache(maxsize=1)
def get_document_service() -> DocumentService:
    return DocumentService(
        processor=get_document_processor(),
        vector_store=get_vector_store(),
        retriever=get_hybrid_retriever(),
        metadata_store=get_metadata_store(),
        redis_coordinator=get_redis_coordinator(),
    )


@lru_cache(maxsize=1)
def get_qa_service() -> QAService:
    return QAService(
        retriever=get_hybrid_retriever(),
        metadata_store=get_metadata_store(),
        llm_factory=get_llm,
        redis_coordinator=get_redis_coordinator(),
    )


@lru_cache(maxsize=1)
def get_agent_service() -> AgentService:
    """创建复用现有 QA 链路的 Subagent 协议适配器。"""

    return AgentService(
        qa_service=get_qa_service(),
        redis_coordinator=get_redis_coordinator(),
    )


def clear_dependency_caches() -> None:
    """清理依赖单例，供测试隔离使用。"""

    get_document_service.cache_clear()
    get_agent_service.cache_clear()
    get_qa_service.cache_clear()
    get_hybrid_retriever.cache_clear()
    get_vector_store.cache_clear()
    get_document_processor.cache_clear()
    get_metadata_store.cache_clear()
    get_redis_coordinator.cache_clear()
