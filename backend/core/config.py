"""WikiVela 应用配置（零导入期副作用，完全独立于旧项目环境变量与端口）。"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from backend.core.providers import BASE_URLS, Provider


SUPPORTED_UPLOAD_FORMATS: dict[str, dict[str, str]] = {
    "md": {
        "status": "supported",
        "label": "Markdown (.md)",
        "note": "支持章节标题、精确行号定位、表格保真切分与可选规则提取",
    },
    "txt": {
        "status": "supported",
        "label": "纯文本 (.txt)",
        "note": "支持 UTF-8 纯文本，按段落与原文行号定位",
    },
    "pdf": {
        "status": "supported",
        "label": "PDF (.pdf)",
        "note": "支持可提取文字型 PDF 并保留页码定位；扫描图片型 PDF 暂不支持 OCR（不会标为可用）",
    },
    "docx": {
        "status": "supported",
        "label": "Word (.docx)",
        "note": "支持正文段落、标题层级与表格提取，保留段落定位",
    },
    "pptx": {
        "status": "planned",
        "label": "PowerPoint (.pptx)",
        "note": "暂未启用，建议导出为 PDF 或 Markdown 后上传",
    },
    "xlsx": {
        "status": "planned",
        "label": "Excel (.xlsx)",
        "note": "暂未启用，建议整理为 Markdown 表格后上传",
    },
}


class Settings(BaseSettings):
    """通过 ``WIKIVELA_*`` 环境变量管理配置，默认开箱即可在本地隔离运行。"""

    model_config = SettingsConfigDict(
        env_prefix="WIKIVELA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "WikiVela"
    app_version: str = "0.7.0"
    host: str = "127.0.0.1"
    port: int = 8100
    data_dir: str = "./data"
    cors_origins: str = "http://127.0.0.1:3100,http://localhost:3100"

    # 认证与会话
    session_secret: str = "wikivela-local-dev-secret-change-in-prod"
    session_ttl_hours: int = 24

    # 检索配置
    embedding_backend: Literal[
        "ngram_cosine", "sentence_transformers", "openai_compatible"
    ] = "ngram_cosine"
    embedding_model: str = "BAAI/bge-m3"
    embedding_base_url: str = ""
    embedding_api_key: str = Field(default="", repr=False)
    retrieve_top_k: int = 12
    final_top_k: int = 5
    rrf_k: int = 60
    dense_weight: float = 1.0
    sparse_weight: float = 1.2
    max_chunks_per_doc: int = 3

    # 可选大模型（留空时严格运行于「检索预览」模式，绝不伪造大模型效果）
    llm_provider: Provider = "custom"
    provider_keys: dict[Provider, str] = Field(default_factory=dict, repr=False)
    llm_api_key: str = Field(default="", repr=False)
    llm_base_url: str = ""
    llm_model: str = ""
    llm_timeout_seconds: float = 30.0

    # 文档上传边界
    max_upload_bytes: int = 10 * 1024 * 1024
    allowed_extensions: tuple[str, ...] = Field(
        default=("md", "txt", "pdf", "docx")
    )

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir).resolve()

    @property
    def db_path(self) -> Path:
        return self.data_path / "wikivela.db"

    @property
    def upload_path(self) -> Path:
        return self.data_path / "uploads"

    @property
    def demo_marker_path(self) -> Path:
        return self.data_path / "demo_marker.json"

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    @property
    def chat_base_url(self) -> str:
        return (self.llm_base_url.strip() or BASE_URLS[self.llm_provider]).rstrip("/")

    @property
    def llm_configured(self) -> bool:
        return bool(
            (self.llm_api_key.strip() or self.llm_provider in {"ollama", "litellm"})
            and self.chat_base_url
            and self.llm_model.strip()
        )

    def ensure_directories(self) -> None:
        self.data_path.mkdir(parents=True, exist_ok=True)
        self.upload_path.mkdir(parents=True, exist_ok=True)
