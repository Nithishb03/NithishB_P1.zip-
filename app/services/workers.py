"""Cooperating auto-expiry workers using PostgreSQL row claims."""
from __future__ import annotations
import asyncio
import logging
from app.config import Settings
from app.services.inventory import release_reservation_shards

logger = logging.getLogger(__name__)

async def expiry_sweeper(pool, interval_seconds: float = 1.0) -> None:
    while True:
        try:
            async with pool.connection() as conn:
                async with conn.transaction():
                    async with conn.cursor() as cur:
                        await cur.execute("""
                            SELECT id FROM reservations
                            WHERE status='ACTIVE' AND expires_at<=NOW()
                            ORDER BY expires_at ASC LIMIT 50 FOR UPDATE SKIP LOCKED
                        """)
                        ids = [row[0] for row in await cur.fetchall()]
                        if ids:
                            await release_reservation_shards(cur, ids)
                            await cur.execute("""
                                UPDATE reservations SET status='EXPIRED',updated_at=NOW()
                                WHERE id=ANY(%s) AND status='ACTIVE'
                            """, (ids,))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Reservation expiry sweep failed")
        await asyncio.sleep(interval_seconds)

def start_expiry_worker(pool, settings: Settings) -> asyncio.Task:
    return asyncio.create_task(expiry_sweeper(pool, settings.expiry_sweep_interval_seconds),
                                name=f"expiry-sweeper-{settings.replica_id}")
