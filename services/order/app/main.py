import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST

from app.clients import ServiceHttpClient
from app.config import get_settings
from app.db import check_db_ready, dispose_engine, get_session_factory
from app.logging_config import configure_logging, request_id_ctx
from app.metrics import (
    HTTP_REQUESTS_TOTAL,
    HTTP_REQUEST_DURATION_SECONDS,
    HTTP_REQUEST_ERRORS_TOTAL,
    render_metrics,
)
from app.recovery import recover_once
from app.routes import router as order_router
from app.sqs import SqsPublisher

logger = logging.getLogger(__name__)


async def _recovery_loop(
    stop_event: asyncio.Event,
    service_client: ServiceHttpClient,
    sqs_publisher: SqsPublisher,
) -> None:
    """Periodic multi-replica-safe background recovery worker."""
    settings = get_settings()
    session_factory = get_session_factory()
    while not stop_event.is_set():
        try:
            await recover_once(session_factory, service_client, sqs_publisher, settings)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Order recovery sweep failed", extra={"error": str(exc)})

        with suppress(TimeoutError):
            await asyncio.wait_for(
                stop_event.wait(),
                timeout=settings.recovery_interval_seconds,
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Validate configuration, initialize clients/recovery loop, and shut down gracefully."""
    settings = get_settings()
    configure_logging(service_name=settings.service_name, log_level=settings.log_level)

    service_client = ServiceHttpClient(settings)
    sqs_publisher = SqsPublisher()
    app.state.service_client = service_client
    app.state.sqs_publisher = sqs_publisher

    stop_event = asyncio.Event()
    recovery_task: asyncio.Task | None = None
    if settings.recovery_enabled:
        recovery_task = asyncio.create_task(
            _recovery_loop(stop_event, service_client, sqs_publisher)
        )

    logger.info("Order service starting", extra={"port": settings.port})
    try:
        yield
    finally:
        logger.info("Order service shutting down")
        stop_event.set()
        if recovery_task is not None:
            recovery_task.cancel()
            with suppress(asyncio.CancelledError):
                await recovery_task
        await service_client.close()
        await dispose_engine()


def create_app() -> FastAPI:
    """Create and configure the Order FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title="ShopSphere Order Service",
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
        if await check_db_ready():
            return JSONResponse(status_code=200, content={"status": "ready", "postgres": True})
        return JSONResponse(status_code=503, content={"status": "not_ready", "postgres": False})

    @app.get("/metrics", tags=["observability"])
    async def metrics() -> Response:
        return Response(content=render_metrics(), media_type=CONTENT_TYPE_LATEST)

    app.include_router(order_router)

    return app


app = create_app()
