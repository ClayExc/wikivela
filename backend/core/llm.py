"""
LLM 初始化工具
【面试坑点】LangChain 1.x 推荐用各厂商独立包
- langchain-openai: 兼容所有OpenAI格式的API（豆包、通义千问等）
- 不再推荐用LiteLLM包LangChain，直接用ChatOpenAI兼容模式更稳定
"""
from langchain_core.language_models import BaseLLM
from langchain_openai import ChatOpenAI
from langchain_core.embeddings import Embeddings
from langchain_community.embeddings import HuggingFaceBgeEmbeddings

from core.config import settings


def get_llm() -> BaseLLM:
    """
    获取大模型实例
    豆包/通义千问等国产模型都兼容OpenAI API格式
    """
    llm = ChatOpenAI(
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        temperature=settings.llm_temperature,
    )
    return llm


def get_embeddings() -> Embeddings:
    """
    获取Embedding模型
    使用BGE-M3中文开源SOTA模型
    【面试坑点】sentence-transformers 3.x API有变化
    - 2.x: HuggingFaceEmbeddings
    - 3.x: 推荐用HuggingFaceBgeEmbeddings，参数更全
    """
    model_kwargs = {"device": settings.embedding_device}
    encode_kwargs = {"normalize_embeddings": True}

    embeddings = HuggingFaceBgeEmbeddings(
        model_name=settings.embedding_model,
        model_kwargs=model_kwargs,
        encode_kwargs=encode_kwargs,
        query_instruction="为这个句子生成表示以用于检索相关文章："
    )
    return embeddings
