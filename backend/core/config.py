"""
全局配置
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Optional


class Settings(BaseSettings):
    """应用配置"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    # ========== 大模型配置 ==========
    llm_provider: str = "doubao"
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "doubao-pro-32k"
    llm_temperature: float = 0.1

    # ========== Embedding配置 ==========
    embedding_model: str = "BAAI/bge-m3"
    embedding_device: str = "cpu"

    # ========== Reranker配置 ==========
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_device: str = "cpu"

    # ========== 向量数据库 ==========
    chroma_persist_dir: str = "./data/chroma_db"
    chroma_collection_name: str = "knowledge_base"

    # ========== 文档配置 ==========
    upload_dir: str = "./data/uploads"
    chunk_size: int = 512
    chunk_overlap: int = 50

    # ========== 服务配置 ==========
    server_host: str = "0.0.0.0"
    server_port: int = 8000

    # ========== 检索配置 ==========
    retrieve_top_k: int = 20
    rerank_top_k: int = 5

    # ========== 日志配置 ==========
    log_level: str = "INFO"


settings = Settings()
