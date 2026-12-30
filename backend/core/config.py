"""WikiVela 应用配置（零导入期副作用，完全独立于旧项目环境变量与端口）。"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


SUPPORTED_UPLOAD_FORMATS: dict[str, dict[str, str]] = {
    "md": {
        "status": "supported",
        "label": "Markdown (.md)",
        "note": "首版支持，可按标题与条款号精确定位原文行号并提取结构化规则",
    },
    "pdf": {
        "status": "planned",
        "label": "PDF (.pdf)",
        "note": "首版暂未启用，后续版本在完成版面条款定位核验后开放",
    },
    "docx": {
        "status": "planned",
        "label": "Word (.docx)",
        "note": "首版暂未启用，建议导出为结构化 Markdown 后上传",
    },
    "pptx": {
        "status": "planned",
        "label": "PowerPoint (.pptx)",
        "note": "首版暂未启用",
    },
    "xlsx": {
        "status": "planned",
        "label": "Excel (.xlsx)",
        "note": "首版暂未启用",
    },
    "txt": {
        "status": "planned",
        "label": "纯文本 (.txt)",
        "note": "首版暂未启用（缺少章节标题层级，难以稳定定位条款）",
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
    app_version: str = "0.1.0"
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
    retrieve_top_k: int = 12
    final_top_k: int = 5
    rrf_k: int = 60
    dense_weight: float = 1.0
    sparse_weight: float = 1.2
    context_dedup_threshold: float = 0.82
    max_chunks_per_doc: int = 3

    # 可选大模型（留空时严格运行于「检索预览」模式，绝不伪造大模型效果）
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""
    llm_timeout_seconds: float = 30.0

    # 文档上传边界
    max_upload_bytes: int = 10 * 1024 * 1024
    allowed_extensions: tuple[str, ...] = Field(default=("md",))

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
    def llm_configured(self) -> bool:
        return bool(
            self.llm_api_key.strip()
            and self.llm_base_url.strip()
            and self.llm_model.strip()
        )

    def ensure_directories(self) -> None:
        self.data_path.mkdir(parents=True, exist_ok=True)
        self.upload_path.mkdir(parents=True, exist_ok=True)
