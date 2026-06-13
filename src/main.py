"""FastAPI application entrypoint.

Wires routers under /api/v1, the canonical error handlers, structured logging,
and liveness/readiness health checks (readiness pings Postgres + Redis).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI
from sqlalchemy import text

from src.api.v1 import (
    ads,
    competitive,
    discovery,
    user,
    watchlist,
    ws,
)
from src.core.config import settings
from src.core.db import async_engine
from src.core.errors import register_exception_handlers
from src.core.logging import configure_logging, get_logger
from src.core.redis import ping_redis

configure_logging()
logger = get_logger(__name__)

API_V1 = "/api/v1"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    logger.info("api_startup", environment=settings.environment)
    yield
    await async_engine.dispose()
    logger.info("api_shutdown")


app = FastAPI(
    title="Ecommerce Intelligence Backend",
    version="0.1.0",
    lifespan=lifespan,
)

register_exception_handlers(app)

for module in (discovery, competitive, ads, watchlist, user):
    app.include_router(module.router, prefix=API_V1)
app.include_router(ws.router, prefix=API_V1)


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    """Liveness — process is up."""
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"])
async def readiness() -> dict[str, Any]:
    """Readiness — dependencies reachable. Used by docker-compose healthcheck."""
    checks: dict[str, str] = {}

    try:
        async with async_engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["postgres"] = f"error: {exc}"

    try:
        checks["redis"] = "ok" if await ping_redis() else "error"
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {exc}"

    healthy = all(v == "ok" for v in checks.values())
    return {"status": "ok" if healthy else "degraded", "checks": checks}
