"""
FastAPI 主入口
"""
import time
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from core.response import global_exception_handler, generate_trace_id, success_response
from core.exceptions import AppException
from api import chat, document

app = FastAPI(
    title="个人知识库智能问答系统",
    description="基于LangChain + ChromaDB的RAG问答系统",
    version="1.0.0"
)

# ============ CORS配置 ============
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============ 请求日志中间件 ============
@app.middleware("http")
async def log_requests(request: Request, call_next):
    trace_id = generate_trace_id()
    request.state.trace_id = trace_id
    start_time = time.time()

    logger.info(f"[{trace_id}] 请求开始: {request.method} {request.url.path}")

    try:
        response = await call_next(request)
        process_time = (time.time() - start_time) * 1000
        logger.info(f"[{trace_id}] 请求完成: {response.status_code} 耗时: {process_time:.2f}ms")
        response.headers["X-Trace-Id"] = trace_id
        response.headers["X-Process-Time"] = f"{process_time:.2f}ms"
        return response
    except Exception as e:
        process_time = (time.time() - start_time) * 1000
        logger.error(f"[{trace_id}] 请求异常: {str(e)} 耗时: {process_time:.2f}ms")
        raise

# ============ 全局异常处理 ============
app.add_exception_handler(AppException, global_exception_handler)
app.add_exception_handler(Exception, global_exception_handler)

# ============ 注册路由 ============
app.include_router(chat.router, prefix="/api/v1/chat", tags=["对话"])
app.include_router(document.router, prefix="/api/v1/document", tags=["文档"])


@app.get("/", tags=["健康检查"])
async def root():
    return success_response({
        "service": "个人知识库智能问答系统",
        "version": "1.0.0",
        "status": "running"
    })


@app.get("/health", tags=["健康检查"])
async def health():
    return success_response({"status": "ok"})
