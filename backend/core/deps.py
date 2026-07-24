"""
全局依赖单例
避免多个模块创建多个实例导致数据不共享
"""
from core.llm import get_llm, get_embeddings
from vectorstore.chroma_store import VectorStoreManager
from document_processor.processor import DocumentProcessor
from retriever.hybrid_retriever import HybridRetriever

# 全局单例
llm = get_llm()
embeddings = get_embeddings()
vector_store = VectorStoreManager(embeddings)
doc_processor = DocumentProcessor()
hybrid_retriever = HybridRetriever(vector_store)
