"""文档领域模型。"""

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class DocumentMeta(BaseModel):
    """对外暴露的文档元数据。"""

    doc_id: str = Field(description="文档唯一 ID")
    filename: str = Field(description="原始文件名")
    file_type: str = Field(description="文件类型")
    file_size: int = Field(ge=0, description="文件大小（字节）")
    upload_time: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="上传时间（UTC）",
    )
    chunk_count: int = Field(default=0, ge=0, description="分块数量")
    status: Literal["processing", "ready", "failed"] = Field(
        default="processing",
        description="处理状态",
    )
    md5: Optional[str] = Field(default=None, description="文件 MD5")


class Chunk(BaseModel):
    """持久化到 SQLite 并同步写入向量库的文本分块。"""

    chunk_id: str = Field(description="分块 ID，同时作为 Chroma 向量 ID")
    doc_id: str = Field(description="所属文档 ID")
    content: str = Field(description="分块内容")
    page: Optional[int] = Field(default=None, description="页码")
    chunk_index: int = Field(ge=0, description="分块序号")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="扩展元数据",
    )


class KnowledgeBaseStats(BaseModel):
    """不加载模型即可返回的知识库统计信息。"""

    document_count: int
    chunk_count: int
    vector_count: int = 0
    session_count: int
