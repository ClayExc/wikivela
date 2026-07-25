"""问答请求、响应和会话历史模型。"""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class Usage(BaseModel):
    prompt_tokens: int = Field(default=0, ge=0, description="Prompt Token 数")
    completion_tokens: int = Field(default=0, ge=0, description="生成 Token 数")
    total_tokens: int = Field(default=0, ge=0, description="总 Token 数")


class SourceInfo(BaseModel):
    filename: str = Field(description="来源文件名")
    page: Optional[int] = Field(default=None, description="来源页码")
    content: str = Field(description="引用片段")


class ChatRequest(BaseModel):
    query: str = Field(description="用户问题", min_length=1, max_length=2000)
    session_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="会话 ID；不传则创建新会话",
    )
    stream: bool = Field(
        default=False,
        description="预留字段；Phase 1 仅支持非流式问答",
    )

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        """拒绝只包含空白字符的问题。"""

        value = value.strip()
        if not value:
            raise ValueError("query 不能为空")
        return value


class ChatResponse(BaseModel):
    answer: str = Field(description="回答内容")
    sources: List[SourceInfo] = Field(default_factory=list, description="引用来源")
    session_id: str = Field(description="会话 ID")
    usage: Usage = Field(default_factory=Usage, description="Token 用量")
    elapsed: float = Field(ge=0, description="耗时（秒）")


class ChatMessage(BaseModel):
    """会话历史中的单条消息。"""

    role: Literal["user", "assistant"]
    content: str
    created_at: datetime


class ChatHistoryResponse(BaseModel):
    """会话历史查询结果。"""

    session_id: str
    messages: List[ChatMessage] = Field(default_factory=list)
