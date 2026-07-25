"""LLM 与 Embedding 工厂。

两个模型都使用延迟单例：导入 Web 应用时不会下载或加载模型，只有第一次真正问答或
向量检索时才初始化。这样健康检查、文档列表和数据库迁移不会被模型启动时间阻塞。
"""

import os
from functools import lru_cache

from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_openai import ChatOpenAI

from core.config import settings
from core.exceptions import LLMCallError


# 使用 setdefault，允许部署环境显式覆盖镜像地址和遥测策略。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


@lru_cache(maxsize=1)
def get_llm() -> BaseChatModel:
    """获取 OpenAI 兼容的聊天模型单例。"""

    if not settings.llm_api_key:
        raise LLMCallError("未配置 LLM_API_KEY")

    return ChatOpenAI(
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout,
        max_retries=2,
    )


@lru_cache(maxsize=1)
def get_embeddings() -> Embeddings:
    """延迟加载 BGE-M3 Embedding 模型。"""

    return HuggingFaceEmbeddings(
        model_name=settings.embedding_model,
        model_kwargs={"device": settings.embedding_device},
        encode_kwargs={"normalize_embeddings": True},
    )


def clear_model_caches() -> None:
    """清理模型单例，主要供测试或运行时配置切换使用。"""

    get_llm.cache_clear()
    get_embeddings.cache_clear()
