"""FastAPI 应用入口。"""

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from api import chat, document, knowledge_base
from core.config import settings
from core.deps import (
    clear_dependency_caches,
    get_hybrid_retriever,
    get_metadata_store,
)
from core.exceptions import AppException
from core.logger import setup_logger
from core.metrics import runtime_metrics
from core.response import (
    app_exception_handler,
    generate_trace_id,
    reset_trace_id,
    set_trace_id,
    success_response,
    unexpected_exception_handler,
    validation_exception_handler,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """初始化轻量依赖并从 SQLite 恢复 BM25；不会加载大模型。"""

    settings.ensure_directories()
    setup_logger(settings.log_level)
    metadata_store = get_metadata_store()
    retriever = get_hybrid_retriever()
    stats = metadata_store.get_stats()
    logger.info(
        "服务启动完成: documents={}, chunks={}, bm25_documents={}",
        stats.document_count,
        stats.chunk_count,
        len(retriever.documents),
    )
    try:
        yield
    finally:
        retriever.close()
        # 测试或嵌入式运行可能在同一进程内重复进入 lifespan，不能复用已关闭线程池。
        clear_dependency_caches()
        logger.info("服务已关闭")

app = FastAPI(
    title="个人知识库智能问答系统",
    description="基于 LangChain + ChromaDB + SQLite 的 RAG 问答系统",
    version="0.4.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    trace_id = generate_trace_id()
    request.state.trace_id = trace_id
    token = set_trace_id(trace_id)
    start_time = time.time()
    status_code = 500
    runtime_metrics.request_started()

    with logger.contextualize(trace_id=trace_id):
        logger.info("请求开始: {} {}", request.method, request.url.path)
        try:
            response = await call_next(request)
            status_code = response.status_code
            process_time = (time.time() - start_time) * 1000
            logger.info(
                "请求完成: status={}, elapsed_ms={:.2f}",
                response.status_code,
                process_time,
            )
            response.headers["X-Trace-Id"] = trace_id
            response.headers["X-Process-Time"] = f"{process_time:.2f}ms"
            return response
        except Exception:
            process_time = (time.time() - start_time) * 1000
            logger.exception("请求异常: elapsed_ms={:.2f}", process_time)
            raise
        finally:
            runtime_metrics.request_finished(
                status_code,
                (time.time() - start_time) * 1000,
            )
            reset_trace_id(token)


app.add_exception_handler(AppException, app_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(Exception, unexpected_exception_handler)

app.include_router(chat.router, prefix="/api/v1/chat", tags=["对话"])
app.include_router(document.router, prefix="/api/v1/document", tags=["文档"])
app.include_router(
    knowledge_base.router,
    prefix="/api/v1/kb",
    tags=["知识库"],
)


@app.get("/", tags=["健康检查"])
async def root():
    return success_response({
        "service": "个人知识库智能问答系统",
        "version": app.version,
        "status": "running",
    })


@app.get("/health", tags=["健康检查"])
async def health():
    metadata_ok = get_metadata_store().ping()
    return success_response(
        {
            "status": "ok" if metadata_ok else "degraded",
            "sqlite": "ok" if metadata_ok else "error",
        }
    )
