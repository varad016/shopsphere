import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST

from app.auth_routes import router as auth_router
from app.cart_routes import router as cart_router
from app.config import get_settings
from app.product_routes import router as product_router
from app.db import check_db_ready, dispose_engine
from app.logging_config import configure_logging, request_id_ctx
from app.metrics import (
    HTTP_REQUESTS_TOTAL,
    HTTP_REQUEST_DURATION_SECONDS,
    HTTP_REQUEST_ERRORS_TOTAL,
    render_metrics,
)
from app.redis_client import check_redis_ready, close_redis

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Validate settings, configure logging, and dispose DB/Redis cleanly on shutdown."""
    settings = get_settings()
    configure_logging(service_name=settings.service_name, log_level=settings.log_level)
    logger.info("Catalog service starting", extra={"port": settings.port})
    try:
        yield
    finally:
        logger.info("Catalog service shutting down")
        await close_redis()
        await dispose_engine()


def create_app() -> FastAPI:
    """Create and configure the Catalog FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title="ShopSphere Catalog Service",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def observability_middleware(request: Request, call_next) -> Response:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        token = request_id_ctx.set(req_id)
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = req_id
            return response
        finally:
            duration = time.perf_counter() - start
            route = request.scope.get("route")
            path_label = route.path if route else request.url.path
            HTTP_REQUESTS_TOTAL.labels(
                service=settings.service_name,
                method=request.method,
                path=path_label,
                status_code=str(status_code),
            ).inc()
            HTTP_REQUEST_DURATION_SECONDS.labels(
                service=settings.service_name,
                method=request.method,
                path=path_label,
            ).observe(duration)
            if status_code >= 500:
                HTTP_REQUEST_ERRORS_TOTAL.labels(
                    service=settings.service_name,
                    method=request.method,
                    path=path_label,
                    status_code=str(status_code),
                ).inc()
            logger.info(
                "HTTP request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "duration_ms": round(duration * 1000, 2),
                },
            )
            request_id_ctx.reset(token)

    @app.get("/health/live", tags=["health"])
    async def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    async def health_ready() -> JSONResponse:
        db_ok = await check_db_ready()
        redis_ok = await check_redis_ready()
        if db_ok:
            return JSONResponse(
                status_code=200,
                content={
                    "status": "ready" if redis_ok else "degraded",
                    "postgres": True,
                    "redis": redis_ok,
                },
            )
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "postgres": False, "redis": redis_ok},
        )

    @app.get("/metrics", tags=["observability"])
    async def metrics() -> Response:
        return Response(content=render_metrics(), media_type=CONTENT_TYPE_LATEST)

    app.include_router(auth_router)
    app.include_router(product_router)
    app.include_router(cart_router)

    return app


app = create_app()
