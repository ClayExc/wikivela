"""
FastAPI 主应用入口
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

from core.config import settings
from core.logger import setup_logger

# 导入路由
from api import chat, document


logger = setup_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 启动时初始化
    logger.info("=" * 50)
    logger.info("知识库问答系统启动中...")
    logger.info(f"模型提供商: {settings.llm_provider}")
    logger.info(f"向量库路径: {settings.chroma_persist_dir}")
    logger.info("=" * 50)
    yield
    # 关闭时清理
    logger.info("系统已关闭")


app = FastAPI(
    title="个人知识库智能问答系统",
    description="基于LangChain + Chroma的RAG问答系统API",
    version="1.0.0",
    lifespan=lifespan
)

# CORS配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(chat.router, prefix="/api/chat", tags=["对话问答"])
app.include_router(document.router, prefix="/api/document", tags=["文档管理"])


@app.get("/health")
async def health_check():
    """健康检查"""
    return {"status": "ok", "message": "服务运行正常"}


@app.get("/")
async def root():
    return {
        "name": "个人知识库智能问答系统",
        "version": "1.0.0",
        "docs": "/docs"
    }
