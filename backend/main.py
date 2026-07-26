"""FastAPI 应用入口。"""

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, PlainTextResponse

from api import agent, chat, document, knowledge_base
from core.config import settings
from core.deps import (
    clear_dependency_caches,
    get_hybrid_retriever,
    get_metadata_store,
    get_redis_coordinator,
    get_vector_store,
)
from core.exceptions import AppException
from core.logger import setup_logger
from core.metrics import runtime_metrics
from core.prometheus import render_prometheus_metrics
from core.token_usage import estimate_exchange_tokens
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
    if settings.token_usage_backfill_enabled:
        backfilled = metadata_store.backfill_missing_token_usage(
            estimate_exchange_tokens,
            input_cost_per_million=settings.llm_input_cost_per_million,
            output_cost_per_million=settings.llm_output_cost_per_million,
            llm_model=settings.llm_model,
        )
        if backfilled:
            logger.info("历史 Token 审计回填完成: records={}", backfilled)
    runtime_metrics.set_request_recorder(
        metadata_store.record_request_metric
    )
    redis_coordinator = get_redis_coordinator()
    redis_health = redis_coordinator.ping_health()
    if redis_health.available:
        logger.info(
            "Redis 协调层已连接: mode={}, latency_ms={:.2f}",
            redis_health.mode,
            redis_health.latency_ms,
        )
    elif redis_health.enabled:
        logger.warning("{}", redis_health.message)
    retriever = get_hybrid_retriever()
    stats = metadata_store.get_stats()
    vector_count = get_vector_store().get_collection_stats()
    if stats.chunk_count and vector_count == 0:
        logger.error(
            "SQLite 存在 {} 个分块，但配置的 Chroma 集合 {} 没有向量；"
            "请检查 CHROMA_COLLECTION_NAME",
            stats.chunk_count,
            settings.chroma_collection_name,
        )
    logger.info(
        "服务启动完成: documents={}, chunks={}, vectors={}, bm25_documents={}",
        stats.document_count,
        stats.chunk_count,
        vector_count,
        len(retriever.documents),
    )
    try:
        yield
    finally:
        runtime_metrics.set_request_recorder(None)
        retriever.close()
        redis_coordinator.close()
        # 测试或嵌入式运行可能在同一进程内重复进入 lifespan，不能复用已关闭线程池。
        clear_dependency_caches()
        logger.info("服务已关闭")

app = FastAPI(
    title="个人知识库智能问答系统",
    description="基于 LangChain + ChromaDB + SQLite 的 RAG 问答系统",
    version="0.8.0",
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
app.include_router(agent.router, prefix="/a2a", tags=["Subagent / A2A"])
app.include_router(
    knowledge_base.router,
    prefix="/api/v1/kb",
    tags=["知识库"],
)


@app.get(
    "/.well-known/agent-card.json",
    tags=["Subagent / A2A"],
    include_in_schema=True,
)
async def agent_card(request: Request):
    """返回编排平台可发现的 A2A Agent Card（能力卡）。"""

    if not settings.subagent_enabled:
        raise HTTPException(status_code=404, detail="Subagent 未启用")
    card = agent.build_agent_card(str(request.base_url))
    return JSONResponse(
        card,
        headers={
            "Cache-Control": "public, max-age=300",
            "ETag": f'W/"{settings.subagent_version}"',
        },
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
    redis_health = get_redis_coordinator().ping_health()
    redis_ok = redis_health.available or not redis_health.required
    return success_response(
        {
            "status": "ok" if metadata_ok and redis_ok else "degraded",
            "sqlite": "ok" if metadata_ok else "error",
            "redis": redis_health.model_dump(mode="json"),
        }
    )


@app.get("/health/live", tags=["健康检查"])
async def liveness():
    """只确认进程事件循环可响应，供容器自动重启判断。"""

    return success_response({"status": "alive"})


@app.get("/health/ready", tags=["健康检查"])
async def readiness():
    """确认 SQLite/Chroma 数据面可用；Redis 仅在 required 模式下阻断流量。"""

    metadata_store = get_metadata_store()
    metadata_ok = metadata_store.ping()
    stats = metadata_store.get_stats() if metadata_ok else None
    sqlite_chunks = stats.chunk_count if stats is not None else -1
    try:
        vector_count = get_vector_store().get_collection_stats()
        chroma_ok = metadata_ok and vector_count == sqlite_chunks
    except AppException:
        vector_count = -1
        chroma_ok = False
    redis_health = get_redis_coordinator().ping_health()
    redis_ok = (
        not redis_health.required
        or redis_health.available
        or settings.redis_fail_open
    )
    ready = metadata_ok and chroma_ok and redis_ok
    payload = {
        "status": "ready" if ready else "not_ready",
        "sqlite": "ok" if metadata_ok else "error",
        "chroma": "ok" if chroma_ok else "error",
        "sqlite_chunks": sqlite_chunks,
        "vector_count": vector_count,
        "redis": redis_health.model_dump(mode="json"),
    }
    if not ready:
        raise HTTPException(status_code=503, detail=payload)
    return success_response(payload)


@app.get(
    "/metrics",
    tags=["监控"],
    response_class=PlainTextResponse,
    include_in_schema=True,
)
async def prometheus_metrics():
    """返回 Prometheus 0.0.4 文本格式指标。"""

    if not settings.prometheus_enabled:
        raise HTTPException(status_code=404, detail="Prometheus 指标未启用")
    metadata_store = get_metadata_store()
    persistent, quality = await run_in_threadpool(
        lambda: (
            metadata_store.get_persistent_runtime_stats(
                settings.metrics_retention_days
            ),
            metadata_store.get_quality_stats(),
        )
    )
    return PlainTextResponse(
        render_prometheus_metrics(
            runtime_metrics.snapshot(),
            persistent,
            quality,
        ),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
