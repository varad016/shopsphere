import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST

from app.config import get_settings
from app.consumer import run_consumer_loop
from app.db import check_db_ready, dispose_engine, get_session_factory
from app.logging_config import configure_logging, request_id_ctx
from app.metrics import (
    HTTP_REQUESTS_TOTAL,
    HTTP_REQUEST_DURATION_SECONDS,
    HTTP_REQUEST_ERRORS_TOTAL,
    render_metrics,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start SQS consumer loop and drain in-flight message cleanly on SIGTERM."""
    settings = get_settings()
    configure_logging(service_name=settings.service_name, log_level=settings.log_level)

    stop_event = asyncio.Event()
    app.state.stop_event = stop_event
    consumer_task: asyncio.Task | None = None
    if settings.consumer_enabled:
        consumer_task = asyncio.create_task(
            run_consumer_loop(stop_event, get_session_factory(), settings)
        )
    app.state.consumer_task = consumer_task

    logger.info("Notification worker starting", extra={"port": settings.port})
    try:
        yield
    finally:
        logger.info("Notification worker shutting down; waiting for in-flight message")
        stop_event.set()
        if consumer_task is not None:
            try:
                await asyncio.wait_for(
                    consumer_task,
                    timeout=settings.shutdown_grace_seconds,
                )
            except TimeoutError:
                logger.warning("Consumer loop did not exit within grace period; cancelling")
                consumer_task.cancel()
                with suppress(asyncio.CancelledError):
                    await consumer_task
        await dispose_engine()


def _consumer_healthy(app: FastAPI) -> bool:
    task = getattr(app.state, "consumer_task", None)
    if task is None:
        return True
    if task.done() and not task.cancelled():
        return task.exception() is None
    return True


def create_app() -> FastAPI:
    """Create and configure the Notification Worker FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title="ShopSphere Notification Worker",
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
            request_id_ctx.reset(token)

    @app.get("/health/live", tags=["health"])
    async def health_live() -> JSONResponse:
        if _consumer_healthy(app):
            return JSONResponse(status_code=200, content={"status": "ok"})
        return JSONResponse(status_code=503, content={"status": "consumer_crashed"})

    @app.get("/health/ready", tags=["health"])
    async def health_ready() -> JSONResponse:
        db_ok = await check_db_ready()
        consumer_ok = _consumer_healthy(app)
        if db_ok and consumer_ok:
            return JSONResponse(
                status_code=200,
                content={"status": "ready", "postgres": True, "consumer": True},
            )
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "postgres": db_ok, "consumer": consumer_ok},
        )

    @app.get("/metrics", tags=["observability"])
    async def metrics() -> Response:
        return Response(content=render_metrics(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
