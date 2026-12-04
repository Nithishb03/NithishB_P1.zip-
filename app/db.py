"""Async PostgreSQL connection-pool lifecycle and health helpers."""

from __future__ import annotations

from psycopg_pool import AsyncConnectionPool

from app.config import Settings


async def open_db_pool(settings: Settings) -> AsyncConnectionPool:
    pool = AsyncConnectionPool(
        conninfo=settings.database_url,
        min_size=settings.db_pool_min,
        max_size=settings.db_pool_max,
        open=False,
        name=f"inventory-{settings.replica_id}",
    )
    await pool.open(wait=True)
    return pool


async def close_db_pool(pool: AsyncConnectionPool) -> None:
    await pool.close()


async def check_db_health(pool: AsyncConnectionPool) -> bool:
    async with pool.connection() as connection:
        async with connection.cursor() as cursor:
            await cursor.execute("SELECT 1")
            row = await cursor.fetchone()
            return bool(row and row[0] == 1)
