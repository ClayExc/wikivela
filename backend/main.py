"""WikiVela FastAPI 应用入口。"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.api import auth, chat, documents, spaces
from backend.core.config import Settings
from backend.core.deps import build_container
from backend.core.exceptions import AppError


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    container = build_container(cfg)

    app = FastAPI(
        title="WikiVela（维拉）",
        description="维拉（WikiVela）企业级智能知识库与业务助手平台",
        version=cfg.app_version,
    )
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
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
        return {
            "status": "ok",
            "app": cfg.app_name,
            "version": cfg.app_version,
            "embedding_backend": container.embedder.backend_name,
            "is_neural_embedding": container.embedder.is_neural,
            "llm_configured": cfg.llm_configured,
            "llm_provider": cfg.llm_provider,
            "response_mode": (
                "llm_grounded" if cfg.llm_configured else "retrieval_preview"
            ),
        }

    app.include_router(auth.router)
    app.include_router(spaces.router)
    app.include_router(documents.router)
    app.include_router(chat.router)
    return app


app = create_app()
