"""LLM 与 Embedding 工厂。

两个模型都使用延迟单例：导入 Web 应用时不会下载或加载模型，只有第一次真正问答或
向量检索时才初始化。这样健康检查、文档列表和数据库迁移不会被模型启动时间阻塞。
"""

import os
from functools import lru_cache
from pathlib import Path

from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI

from core.config import settings
from core.exceptions import LLMCallError, ModelLoadError


def configure_huggingface_environment() -> None:
    """在导入 Hugging Face 相关库前配置模型仓库和缓存。

    Hugging Face 的部分配置会在模块首次导入时固化，因此必须先设置环境，
    不能像原实现那样先导入 ``langchain_huggingface`` 再指定 endpoint。
    """

    cache_dir = Path(settings.hf_home).resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    os.environ["HF_ENDPOINT"] = settings.hf_endpoint.rstrip("/")
    os.environ["HF_HOME"] = str(cache_dir)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


# core.llm 会在依赖装配阶段较早导入，先完成环境配置再加载模型集成。
configure_huggingface_environment()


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
        # 自定义 OpenAI 兼容网关默认不会开启流式 usage，需要显式请求。
        stream_usage=True,
    )


@lru_cache(maxsize=1)
def get_embeddings() -> Embeddings:
    """延迟加载 BGE-M3 Embedding 模型。"""

    try:
        # 延迟导入，确保 huggingface_hub 读取到上方 endpoint/cache 配置。
        from langchain_huggingface import HuggingFaceEmbeddings

        return HuggingFaceEmbeddings(
            model_name=settings.embedding_model,
            cache_folder=str(Path(settings.hf_home).resolve()),
            model_kwargs={
                "device": settings.embedding_device,
                "local_files_only": settings.embedding_local_files_only,
            },
            encode_kwargs={"normalize_embeddings": True},
        )
    except Exception as exc:
        raise ModelLoadError(
            f"Embedding 模型加载失败：{settings.embedding_model}。"
            f"请检查 {settings.hf_endpoint} 的网络访问，"
            "或将 EMBEDDING_MODEL 配置为已下载的本地模型目录。"
        ) from exc


def clear_model_caches() -> None:
    """清理模型单例，主要供测试或运行时配置切换使用。"""

    get_llm.cache_clear()
    get_embeddings.cache_clear()
