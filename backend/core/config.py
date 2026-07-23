"""
配置管理
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"  # 忽略.env中多余的字段
    )

    # 服务配置
    server_host: str = "0.0.0.0"
    server_port: int = 8000
    host: str = "0.0.0.0"
    port: int = 8000

    # LLM配置
    llm_provider: str = "openai"
    llm_model: str = "doubao-pro-32k"
    llm_api_key: str = ""
    llm_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    llm_temperature: float = 0.1
    llm_timeout: int = 30

    # Embedding配置
    embedding_model: str = "BAAI/bge-m3"
    embedding_device: str = "cpu"
    embedding_dim: int = 1024

    # Reranker配置
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_device: str = "cpu"

    # 向量库配置
    chroma_persist_dir: str = "./data/chroma_db"
    chroma_collection_name: str = "kb_collection"

    # 检索配置
    retrieve_top_k: int = 20
    rerank_top_k: int = 5
    chunk_size: int = 512
    chunk_overlap: int = 50

    # 文件配置
    upload_dir: str = "./data/uploads"
    max_file_size: int = 50 * 1024 * 1024  # 50MB
    allowed_extensions: set = {"pdf", "docx", "pptx", "xlsx", "md", "txt"}

    # 缓存配置
    cache_enabled: bool = True
    cache_ttl: int = 3600


settings = Settings()

# 确保目录存在
Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
Path(settings.chroma_persist_dir).mkdir(parents=True, exist_ok=True)
