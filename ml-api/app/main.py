import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .config import ORIGINS, VERSION, log
from .routers import analytics, health, models, prediction
from .services.model_service import PredictionError, Service, startup


def create_app(loader: Callable[[], Service] = startup) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        start = perf_counter()
        log("starting")
        try:
            app.state.service = await run_in_threadpool(loader)
            log("ready", startup_seconds=perf_counter() - start)
        except Exception as exc:
            log("startup_failed", logging.ERROR, error=type(exc).__name__, reason=str(exc))
        try:
            yield
        finally:
            app.state.service = None
            log("stopped")

    app = FastAPI(title="MLPricePredictor", version=VERSION, lifespan=lifespan)
    app.state.service = None

    @app.exception_handler(PredictionError)
    async def prediction_error(request: Request, exc: PredictionError) -> JSONResponse:
        rid = str(request.state.request_id)
        log("prediction_failed", logging.ERROR, request_id=rid, model_id=exc.model_id,
            error=type(exc.__cause__).__name__)
        return JSONResponse({"detail": str(exc), "model_id": exc.model_id, "request_id": rid},
                            status_code=500)

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Не отражаем исходные значения, в том числе NaN и Infinity.
        errors = [{"loc": error["loc"], "type": error["type"], "msg": error["msg"]}
                  for error in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.middleware("http")
    async def trace(request: Request, call_next: Callable) -> Response:
        request.state.request_id = uuid4()
        rid = str(request.state.request_id)
        start = perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:
            log("request_failed", logging.ERROR, request_id=rid, error=type(exc).__name__)
            response = JSONResponse({"detail": "Внутренняя ошибка сервиса", "request_id": rid},
                                    status_code=500)
        response.headers["X-Request-ID"] = rid
        log("request", request_id=rid, method=request.method, path=request.url.path,
            status=response.status_code, elapsed_ms=(perf_counter() - start) * 1000)
        return response

    if ORIGINS:
        app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST"],
                           allow_headers=["Content-Type"], expose_headers=["X-Request-ID"])
    app.include_router(health.router)
    for router in (models.router, prediction.router, analytics.router):
        app.include_router(router, prefix="/api/v1", responses={
            503: {"description": "Модели не готовы"}, 500: {"description": "Ошибка сервиса"},
        })
    return app


app = create_app()
