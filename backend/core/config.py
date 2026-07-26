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
    token_usage_fallback_enabled: bool = True
    token_usage_backfill_enabled: bool = True
    tokenizer_encoding: str = "cl100k_base"

    # Embedding（嵌入模型）配置
    embedding_model: str = "BAAI/bge-m3"
    embedding_device: str = "cpu"
    embedding_dim: int = 1024
    embedding_local_files_only: bool = False

    # Hugging Face 模型仓库与缓存。默认使用官方站点，避免第三方镜像
    # 元数据不兼容导致模型明明存在、客户端却判断为无法下载。
    hf_endpoint: str = "https://huggingface.co"
    hf_home: str = "./data/models/huggingface"

    # Reranker（重排模型）默认关闭，避免首次问答时无提示地加载大型模型。
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_device: str = "cpu"
    reranker_local_files_only: bool = False
    reranker_enabled: bool = False
    reranker_batch_size: int = Field(default=16, ge=1)
    # CPU 环境下大型 CrossEncoder（交叉编码器）可能单次推理数分钟。
    # 超过预算后保留已完成的 Hybrid（混合检索）结果，禁止请求无限等待。
    reranker_timeout_seconds: float = Field(default=20.0, gt=0, le=600)
    reranker_circuit_breaker_seconds: int = Field(
        default=300,
        ge=1,
        le=3600,
    )
    reranker_fail_open: bool = True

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

    # Phase 4（阶段 4）高级文档能力。可能增加 CPU/模型开销的功能默认关闭，
    # 必须先用本地黄金集验证收益，再通过环境变量启用。
    ocr_enabled: bool = False
    ocr_min_text_chars: int = Field(default=20, ge=0)
    ocr_dpi: int = Field(default=180, ge=72, le=400)
    ocr_language: str = "ch"
    semantic_chunking_enabled: bool = False
    semantic_chunk_min_size: int = Field(default=160, ge=50)
    semantic_chunk_max_size: int = Field(default=900, ge=100)
    semantic_breakpoint_threshold: float = Field(
        default=0.55,
        ge=-1,
        le=1,
    )
    parent_context_enabled: bool = False
    parent_context_max_chars: int = Field(default=2000, ge=200)
    query_intent_enabled: bool = True
    hyde_enabled: bool = False
    hyde_max_chars: int = Field(default=800, ge=100, le=4000)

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

    # Phase 5（阶段 5）评估与运维。价格按“每一百万 Token 的美元价格”
    # 配置；保持 0 表示只统计 Token、不估算费用。
    llm_input_cost_per_million: float = Field(default=0, ge=0)
    llm_output_cost_per_million: float = Field(default=0, ge=0)
    metrics_retention_days: int = Field(default=90, ge=1, le=3650)
    prometheus_enabled: bool = True

    # Redis 用于跨 Worker 缓存、语料版本同步、分布式锁和全局并发保护。
    # fail_open=true 时 Redis 故障只会降级为进程内能力，不阻断知识库问答。
    redis_enabled: bool = True
    redis_mode: str = "standalone"
    redis_url: str = "redis://localhost:6379/0"
    redis_sentinel_nodes: str = "localhost:26379"
    redis_sentinel_master: str = "kbqa-master"
    redis_username: str = ""
    redis_password: str = ""
    redis_ssl: bool = False
    redis_required: bool = False
    redis_fail_open: bool = True
    redis_socket_timeout: float = Field(default=1.0, gt=0, le=30)
    redis_max_connections: int = Field(default=64, ge=4, le=1000)
    redis_key_prefix: str = "kbqa"
    redis_cache_ttl: int = Field(default=3600, ge=1)
    redis_lock_timeout: int = Field(default=120, ge=5)
    redis_lock_wait_timeout: int = Field(default=15, ge=1)
    redis_circuit_breaker_seconds: int = Field(default=10, ge=1)

    # 多 Worker 与过载保护。开发入口仍使用 reload 单进程，生产入口读取 workers。
    server_workers: int = Field(default=2, ge=1, le=32)
    server_limit_concurrency: int = Field(default=64, ge=1, le=4096)
    server_backlog: int = Field(default=256, ge=16, le=8192)
    server_timeout_keep_alive: int = Field(default=5, ge=1, le=120)
    server_graceful_shutdown_seconds: int = Field(
        default=30,
        ge=1,
        le=600,
    )
    chat_local_concurrency: int = Field(default=4, ge=1, le=128)
    chat_global_concurrency: int = Field(default=8, ge=1, le=1024)
    chat_concurrency_wait_seconds: int = Field(default=5, ge=0, le=120)

    # Subagent（子智能体）兼容层。当前实现 A2A 1.0 HTTP+JSON 的发现、
    # 同步消息与任务查询子集，复用同一套问答、过滤、并发和审计链路。
    subagent_enabled: bool = True
    subagent_name: str = "knowledge-base-rag"
    subagent_version: str = "0.8.0"
    subagent_description: str = (
        "基于本地知识库进行可追溯检索问答，返回答案、来源与 Token 用量"
    )
    subagent_protocol_version: str = "1.0"
    subagent_public_base_url: str = ""
    subagent_task_ttl: int = Field(default=3600, ge=60, le=86400)
    subagent_task_cache_size: int = Field(default=256, ge=16, le=10000)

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
