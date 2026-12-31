"""
ZionhiltPay — FastAPI application entrypoint.
Powered by Zionhilt.
"""
import logging
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from slowapi.errors import RateLimitExceeded
from slowapi import _rate_limit_exceeded_handler

from app.core.config import settings
from app.core.limiter import limiter
from app.core.database import engine, Base
from app.api import auth, wallet, devices, admin, payments
from app.services.live_payments import validate_live_database
from app.core.database import AsyncSessionLocal

logging.basicConfig(
    level=logging.INFO if not settings.DEBUG else logging.DEBUG,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("zionhiltpay")
# Avoid logging provider URLs containing account numbers, or HTTP headers.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.validate_payments()
    logger.info("ZionhiltPay backend starting up (env=%s)", settings.APP_ENV)
    # Dev convenience: ensure tables exist. Apply db/migrations explicitly for
    # existing installations; create_all cannot upgrade their constraints.
    if settings.AUTO_CREATE_SCHEMA:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    if settings.PAYMENT_PROVIDER == "paystack" and settings.PAYSTACK_MODE == "live":
        async with AsyncSessionLocal() as db:
            await validate_live_database(db)
    logger.info("Database schema verified/created.")
    worker = None
    if settings.PAYMENT_WORKER_IN_PROCESS:
        from scripts.payment_worker import run as run_worker
        worker = asyncio.create_task(run_worker(SimpleNamespace(reconcile_only=False, once=False)))
        app.state.payment_worker = worker
        def stopped(task):
            if not task.cancelled() and task.exception():
                logger.error("Embedded staging payment worker stopped; readiness will fail")
        worker.add_done_callback(stopped)
    try:
        yield
    finally:
        if worker:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        logger.info("ZionhiltPay backend shutting down.")
        await engine.dispose()


app = FastAPI(
    title="ZionhiltPay API",
    description="Digital wallet with transaction rewards and device insurance. Powered by Zionhilt.",
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url="/docs" if settings.APP_ENV == "development" else None,
    redoc_url="/redoc" if settings.APP_ENV == "development" else None,
    openapi_url="/openapi.json" if settings.APP_ENV == "development" else None,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    # Pydantic's default response echoes rejected input, including IDs/passwords.
    return JSONResponse(status_code=422, content={'detail': [
        {'loc': list(error['loc']), 'msg': error['msg'], 'type': error['type']}
        for error in exc.errors()
    ]})

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["Retry-After", "Idempotency-Replayed"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    """Adds baseline security headers to every response."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    if settings.APP_ENV in ("staging", "production"):
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled exception on %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "An unexpected error occurred. Our team has been notified."},
    )


app.include_router(auth.router)
app.include_router(wallet.router)
app.include_router(devices.router)
app.include_router(admin.router)
app.include_router(payments.router)


@app.get("/api/health", tags=["health"])
async def health_check():
    return {"status": "ok", "service": settings.APP_NAME, "version": settings.APP_VERSION}


@app.get("/api/ready", tags=["health"])
async def readiness_check():
    if settings.PAYMENT_WORKER_IN_PROCESS and (not getattr(app.state, "payment_worker", None) or app.state.payment_worker.done()):
        return JSONResponse(status_code=503, content={"status": "worker_unavailable"})
    try:
        async with asyncio.timeout(2):
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok", "environment": settings.APP_ENV, "payment_mode": settings.PAYSTACK_MODE}


@app.get("/", tags=["health"])
async def root():
    if os.environ.get("FRONTEND_DIST"):
        return FileResponse(Path(os.environ["FRONTEND_DIST"]) / "index.html")
    return {
        "message": "ZionhiltPay API is running. Powered by Zionhilt.",
        "docs": "/docs",
        "health": "/api/health",
    }


# Staging's Docker build serves the frontend from the same HTTPS origin as the
# API. Unknown /api routes never fall through to the SPA or a static file.
if os.environ.get("FRONTEND_DIST"):
    frontend = Path(os.environ["FRONTEND_DIST"]).resolve()
    app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="frontend-assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def frontend_route(path: str):
        if path == "api" or path.startswith("api/") or path in ("docs", "redoc", "openapi.json"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        return FileResponse(frontend / "index.html")
