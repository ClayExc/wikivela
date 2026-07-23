"""
LLM 初始化工具
所有兼容OpenAI格式的模型（豆包、DeepSeek、通义千问、Ollama等）都用ChatOpenAI
"""
import os
# ========== 国内镜像配置 ==========
# HuggingFace国内镜像，不用开代理就能下载模型
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
# 关闭HuggingFace遥测
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

from langchain_core.language_models import BaseLLM
from langchain_openai import ChatOpenAI
from langchain_core.embeddings import Embeddings
from langchain_huggingface import HuggingFaceEmbeddings

from core.config import settings


def get_llm() -> BaseLLM:
    """获取大模型实例"""
    llm = ChatOpenAI(
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout,
    )
    return llm


def get_embeddings() -> Embeddings:
    """获取BGE-M3 Embedding模型"""
    model_kwargs = {"device": settings.embedding_device}
    encode_kwargs = {"normalize_embeddings": True}

    embeddings = HuggingFaceEmbeddings(
        model_name=settings.embedding_model,
        model_kwargs=model_kwargs,
        encode_kwargs=encode_kwargs,
    )
    return embeddings
