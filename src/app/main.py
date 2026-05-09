"""FastAPI application factory with lifespan hooks."""

from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.db import init_db
from app.observability import setup_logging

log = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    init_db()
    log.info("app_started")
    yield
    log.info("app_stopped")


app = FastAPI(
    title="TaskFlow Support Agent",
    description="AI-powered customer support for TaskFlow — Meraki Labs PS3",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(router)


# ── Global exception handlers ────────────────────────────────

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    log.error("unhandled_exception", path=request.url.path, error=str(exc), exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error"},
    )


# ── Mount demo UI ────────────────────────────────────────────

demo_path = Path(__file__).parent / "api" / "demo"
if demo_path.exists():
    app.mount("/demo", StaticFiles(directory=str(demo_path), html=True), name="demo")
