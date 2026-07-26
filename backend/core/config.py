"""应用配置。

配置只负责描述运行参数，不在导入模块时创建目录或加载模型。这样测试代码可以安全
地导入配置，应用启动失败时也不会留下难以解释的文件系统副作用。
"""

from pathlib import Path
from typing import Set

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """从环境变量和 ``.env`` 文件读取的类型安全配置。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # 服务配置
    server_host: str = "0.0.0.0"
    server_port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    log_level: str = "INFO"

    # LLM 配置。当前通过 OpenAI 兼容协议接入豆包、DeepSeek 等模型。
    llm_provider: str = "openai"
    llm_model: str = "doubao-pro-32k"
    llm_api_key: str = ""
    llm_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    llm_temperature: float = 0.1
    llm_timeout: int = Field(default=30, ge=1)

    # Embedding 配置
    embedding_model: str = "BAAI/bge-m3"
    embedding_device: str = "cpu"
    embedding_dim: int = 1024
    embedding_local_files_only: bool = False

    # Hugging Face 模型仓库与缓存。默认使用官方站点，避免第三方镜像
    # 元数据不兼容导致模型明明存在、客户端却判断为无法下载。
    hf_endpoint: str = "https://huggingface.co"
    hf_home: str = "./data/models/huggingface"

    # Reranker 默认关闭，避免首次问答时无提示地加载一个大型交叉编码模型。
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_device: str = "cpu"
    reranker_local_files_only: bool = False
    reranker_enabled: bool = False
    reranker_batch_size: int = Field(default=16, ge=1)

    # 数据存储配置
    chroma_persist_dir: str = "./data/chroma_db"
    chroma_collection_name: str = "kb_collection"
    sqlite_db_path: str = "./data/sqlite/knowledge_base.db"

    # 检索与分块配置
    retrieve_top_k: int = Field(default=20, ge=1)
    rerank_top_k: int = Field(default=5, ge=1)
    rerank_candidate_k: int = Field(default=20, ge=1)
    rrf_k: int = Field(default=60, ge=1)
    dense_rrf_weight: float = Field(default=1.0, gt=0)
    sparse_rrf_weight: float = Field(default=1.0, gt=0)
    context_compression_enabled: bool = True
    context_dedup_threshold: float = Field(default=0.9, ge=0.5, le=1.0)
    context_max_chunks_per_document: int = Field(default=2, ge=1)
    chunk_size: int = Field(default=512, ge=50)
    chunk_overlap: int = Field(default=50, ge=0)

    # 文件配置。这里只声明已经存在 Loader 的格式，避免“校验通过、解析失败”。
    upload_dir: str = "./data/uploads"
    max_file_size: int = Field(default=50 * 1024 * 1024, ge=1)
    upload_buffer_size: int = Field(default=1024 * 1024, ge=4096)
    allowed_extensions: Set[str] = {
        "pdf",
        "md",
        "txt",
        "docx",
        "pptx",
        "xlsx",
    }
    excel_rows_per_chunk: int = Field(default=40, ge=1, le=500)

    # 会话与缓存配置
    max_history_turns: int = Field(default=10, ge=1)
    cache_enabled: bool = True
    cache_ttl: int = Field(default=3600, ge=1)
    cache_max_entries: int = Field(default=256, ge=1)

    @property
    def cors_origin_list(self) -> list[str]:
        """把逗号分隔的 CORS 配置转换为 FastAPI 需要的列表。"""

        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    def ensure_directories(self) -> None:
        """在应用启动阶段创建所有运行时数据目录。"""

        Path(self.upload_dir).mkdir(parents=True, exist_ok=True)
        Path(self.chroma_persist_dir).mkdir(parents=True, exist_ok=True)
        Path(self.sqlite_db_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.hf_home).mkdir(parents=True, exist_ok=True)


settings = Settings()
