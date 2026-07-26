"""问答请求、响应和会话历史模型。"""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from models.retrieval import FilterNotice, RetrievalDebug, RetrievalFilter


class Usage(BaseModel):
    prompt_tokens: int = Field(default=0, ge=0, description="Prompt Token 数")
    completion_tokens: int = Field(default=0, ge=0, description="生成 Token 数")
    total_tokens: int = Field(default=0, ge=0, description="总 Token 数")
    estimated: bool = Field(
        default=False,
        description="模型网关未返回用量时，是否由本地分词器估算",
    )


class SourceInfo(BaseModel):
    filename: str = Field(description="来源文件名")
    page: Optional[int] = Field(default=None, description="来源页码")
    location: Optional[str] = Field(
        default=None,
        description="Office 文档中的章节、幻灯片或工作表位置",
    )
    content: str = Field(description="引用片段")


class ChatRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "query": "如何构建 RAG 与知识库？",
                    "session_id": None,
                    "stream": False,
                    "debug_retrieval": False,
                },
                {
                    "query": "PDF 资料中如何构建 RAG 与知识库？",
                    "session_id": None,
                    "stream": False,
                    "filters": {
                        "doc_ids": [],
                        "file_types": ["pdf"],
                    },
                    "debug_retrieval": True,
                },
            ]
        }
    )

    query: str = Field(
        description="用户问题",
        min_length=1,
        max_length=2000,
        examples=["如何构建 RAG 与知识库？"],
    )
    session_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="会话 ID；不传则创建新会话",
        examples=[None],
    )
    stream: bool = Field(
        default=False,
        description="普通问答接口请设为 false；SSE 接口会强制按流式处理",
    )
    filters: Optional[RetrievalFilter] = Field(
        default=None,
        description="可选文档过滤；字段内 OR、字段间 AND",
    )
    debug_retrieval: bool = Field(
        default=False,
        description="是否返回不含分块全文的检索排名与耗时",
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
    retrieval_debug: Optional[RetrievalDebug] = Field(
        default=None,
        description="显式开启 debug_retrieval 时返回的检索信息",
    )
    filter_notice: Optional[FilterNotice] = Field(
        default=None,
        description="无效 doc_id 被忽略并按剩余有效条件检索时返回",
    )


class ChatMessage(BaseModel):
    """会话历史中的单条消息。"""

    role: Literal["user", "assistant"]
    content: str
    created_at: datetime


class ChatHistoryResponse(BaseModel):
    """会话历史查询结果。"""

    session_id: str
    messages: List[ChatMessage] = Field(default_factory=list)


class SessionSummary(BaseModel):
    """会话列表中的轻量摘要。"""

    session_id: str
    title: str
    created_at: datetime
    updated_at: datetime
    message_count: int = Field(ge=0)
    last_message: Optional[str] = None


class SessionListResponse(BaseModel):
    """分页会话列表。"""

    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    pages: int = Field(ge=0)
    list: List[SessionSummary] = Field(default_factory=list)


class SessionRenameRequest(BaseModel):
    """用户手动修改会话标题。"""

    title: str = Field(min_length=1, max_length=80)

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("title 不能为空")
        return value
