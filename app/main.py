"""FastAPI application entry point for the multi-replica stack."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request

from app.config import get_settings
from app.db import check_db_health, close_db_pool, open_db_pool
from app.schemas import HealthResponse

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = await open_db_pool(settings)
    app.state.db_pool = pool
    try:
        yield
    finally:
        await close_db_pool(pool)


app = FastAPI(
    title="Omnichannel Inventory Reservation API",
    version="0.1.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def attach_replica_header(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Replica-Id"] = settings.replica_id
    return response


@app.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database pool is not initialized")
    try:
        healthy = await check_db_health(pool)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="PostgreSQL health check failed") from exc
    if not healthy:
        raise HTTPException(status_code=503, detail="PostgreSQL health check failed")
    return HealthResponse(status="ok", replica_id=settings.replica_id, database="ok")
