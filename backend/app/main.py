from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import Settings, get_settings
from app.core.database import db_manager
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.redis import redis_manager
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.interviews.legacy_router import legacy_router
from app.modules.interviews.router import router as interviews_router
from app.modules.notifications.router import router as notifications_router
from app.modules.resumes.router import router as resumes_router
from app.modules.tasks.router import router as tasks_router
from app.modules.users.router import router as users_router


def create_app(
    settings: Settings | None = None,
    *,
    manage_lifespan_deps: bool = True,
) -> FastAPI:
    """FastAPI application factory for the IARS Modular Monolith."""
    cfg = settings or get_settings()
    configure_logging(
        log_level=cfg.log_level,
        json_logs=cfg.environment != "development",
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        if manage_lifespan_deps:
            db_manager.init_async(cfg.database_url)
            redis_manager.init(cfg.redis_url)
        try:
            yield
        finally:
            if manage_lifespan_deps:
                await redis_manager.close()
                await db_manager.close()

    app = FastAPI(
        title=cfg.app_name,
        description="Modular Monolith AI Interview Intelligence & Analysis Platform",
        version=cfg.app_version,
        lifespan=lifespan,
    )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )

    register_exception_handlers(app)

    @app.get("/", tags=["System"])
    async def root() -> dict[str, str]:
        """Preserved root health banner matching legacy prototype."""
        return {"message": "Interview Intelligence API is running 🚀"}

    @app.get(f"{cfg.api_v1_prefix}/health", tags=["System"])
    async def health_check() -> JSONResponse:
        """Readiness and liveness check verifying PostgreSQL and Redis connectivity."""
        pg_status, pg_error = await db_manager.check_health()
        redis_status, redis_error = await redis_manager.check_health()

        checks: dict[str, Any] = {
            "postgres": pg_status,
            "redis": redis_status,
        }
        details: dict[str, str] = {}
        if pg_error:
            details["postgres"] = pg_error
        if redis_error:
            details["redis"] = redis_error

        overall_healthy = pg_status == "ok" and redis_status == "ok"
        payload: dict[str, Any] = {
            "status": "healthy" if overall_healthy else "degraded",
            "version": cfg.app_version,
            "environment": cfg.environment,
            "checks": checks,
        }
        if details and cfg.environment != "production":
            payload["details"] = details

        return JSONResponse(
            status_code=(
                status.HTTP_200_OK
                if overall_healthy
                else status.HTTP_503_SERVICE_UNAVAILABLE
            ),
            content=payload,
        )

    app.include_router(auth_router, prefix=cfg.api_v1_prefix)
    app.include_router(users_router, prefix=cfg.api_v1_prefix)
    app.include_router(interviews_router, prefix=cfg.api_v1_prefix)
    app.include_router(resumes_router, prefix=cfg.api_v1_prefix)
    app.include_router(notifications_router, prefix=cfg.api_v1_prefix)
    app.include_router(tasks_router, prefix=cfg.api_v1_prefix)
    app.include_router(audit_router, prefix=cfg.api_v1_prefix)
    app.include_router(legacy_router)

    return app


app = create_app()
