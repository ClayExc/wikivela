"""WikiVela FastAPI 应用入口（含 v0.8 请求 ID、脱敏结构化日志、live/ready 探针与受保护 Prometheus 指标）。"""

from __future__ import annotations

import hmac
import os
from time import perf_counter

from fastapi import FastAPI, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse

from backend.agents.schema import init_agents_schema
from backend.api import (
    agents,
    auth,
    chat,
    diagnostics,
    documents,
    enterprise,
    faq,
    integrations,
    knowledge_v09,
    research,
    spaces,
    v010_agent_mcp,
    wiki,
)
from backend.core.config import Settings
from backend.core.deps import build_container, extract_bearer_token
from backend.core.exceptions import AppError, ForbiddenError
from backend.core.observability import (
    MetricsRegistry,
    emit_structured_log,
    evaluate_readiness,
    new_request_id,
    request_id_var,
)
from backend.enterprise.migrations import apply_enterprise_migrations
from backend.integrations.schema import init_integrations_schema
from backend.jobs.schema import init_jobs_schema


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    container = build_container(cfg)
    metrics = container.metrics

    app = FastAPI(
        title="WikiVela（维拉）",
        description="维拉（WikiVela）企业级智能知识库与业务助手平台",
        version=cfg.app_version,
    )
    app.state.container = container
    app.state.metrics = metrics

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def observability_middleware(request: Request, call_next):
        req_id = new_request_id(request.headers.get("X-Request-ID"))
        token = request_id_var.set(req_id)
        t0 = perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = req_id
            return response
        finally:
            dur = perf_counter() - t0
            metrics.record_http(request.method, request.url.path, status_code, dur)
            emit_structured_log(
                "http.request",
                method=request.method,
                path=request.url.path,
                status=status_code,
                elapsed_ms=round(dur * 1000.0, 2),
            )
            request_id_var.reset(token)

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        if exc.status_code >= 500:
            metrics.record_error(exc.code.lower())
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            },
        )

    @app.get("/health")
    def health() -> dict:
        active = container.llm_client.settings
        return {
            "status": "ok",
            "app": cfg.app_name,
            "version": cfg.app_version,
            "embedding_backend": container.embedder.backend_name,
            "is_neural_embedding": container.embedder.is_neural,
            "llm_configured": active.llm_configured,
            "llm_provider": active.llm_provider,
            "response_mode": (
                "llm_grounded" if active.llm_configured else "retrieval_preview"
            ),
        }

    @app.get("/health/live")
    def health_live() -> dict:
        """存活探针：仅确认进程响应正常，不依赖外部服务或数据库。"""
        return {"status": "alive", "app": cfg.app_name, "version": cfg.app_version}

    @app.get("/health/ready")
    def health_ready() -> JSONResponse:
        """就绪探针：校验数据库、迁移与任务队列状态；绝不调用付费模型接口。"""
        ok, payload = evaluate_readiness(container)
        return JSONResponse(status_code=200 if ok else 503, content=payload)

    @app.get("/metrics")
    def prometheus_metrics(
        authorization: str | None = Header(default=None),
        x_metrics_token: str | None = Header(default=None, alias="X-Metrics-Token"),
    ) -> PlainTextResponse:
        """受保护的 Prometheus 指标端点（支持 WIKIVELA_METRICS_TOKEN 或管理员 Bearer 鉴权）。"""
        configured_tok = (
            cfg.metrics_token or os.environ.get("WIKIVELA_METRICS_TOKEN", "")
        ).strip()
        bearer = extract_bearer_token(authorization)
        authorized = False
        if configured_tok:
            cand = (x_metrics_token or bearer or "").strip()
            if cand and hmac.compare_digest(cand, configured_tok):
                authorized = True
        if not authorized and bearer:
            try:
                user = container.auth_service.authenticate(bearer)
                if user.system_role == "admin":
                    authorized = True
            except Exception:
                authorized = False
        if not authorized:
            raise ForbiddenError("未授权访问监控指标，请提供有效管理员令牌或 WIKIVELA_METRICS_TOKEN")

        ok, ready_info = evaluate_readiness(container)
        jobs_info = ready_info["checks"].get("jobs", {})
        body = metrics.render_prometheus(
            db_ready=1 if ok else 0,
            active_jobs=int(jobs_info.get("active_jobs", 0)),
            failed_jobs=int(jobs_info.get("failed_jobs", 0)),
        )
        return PlainTextResponse(
            content=body,
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    app.include_router(auth.router)
    app.include_router(spaces.router)
    app.include_router(documents.router)
    app.include_router(chat.router)
    app.include_router(diagnostics.router)
    app.include_router(wiki.router)
    if os.environ.get("WIKIVELA_ENABLE_AGENTS", "1") != "0":
        init_agents_schema(container.db)
        app.include_router(agents.router)
    if os.environ.get("WIKIVELA_ENABLE_INTEGRATIONS", "1") != "0":
        apply_enterprise_migrations(container.db)
        init_integrations_schema(container.db)
        init_jobs_schema(container.db)
        app.include_router(integrations.router)
    if os.environ.get("WIKIVELA_ENABLE_ENTERPRISE", "1") != "0":
        apply_enterprise_migrations(container.db)
        app.include_router(enterprise.router)
        app.include_router(faq.router)
        app.include_router(knowledge_v09.router)
        app.include_router(v010_agent_mcp.router)
        app.include_router(research.router)
    return app


app = create_app()
