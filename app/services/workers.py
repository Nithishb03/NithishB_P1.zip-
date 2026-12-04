"""Cooperating expiry, payment reconciliation, and saga crash-recovery workers."""
from __future__ import annotations
import asyncio
import logging
import httpx
from app.config import Settings
from app.services.inventory import release_reservation_shards
from app.services.saga import (
    mark_payment_succeeded, finalize_order_allocation,
    compensate_order_decline, mark_payment_unknown,
)

logger=logging.getLogger(__name__)


async def expiry_sweeper(pool, interval_seconds: float=1.0):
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
                        ids=[row[0] for row in await cur.fetchall()]
                        if ids:
                            await release_reservation_shards(cur,ids)
                            await cur.execute("""
                                UPDATE reservations SET status='EXPIRED',updated_at=NOW()
                                WHERE id=ANY(%s) AND status='ACTIVE'
                            """,(ids,))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Reservation expiry sweep failed")
        await asyncio.sleep(interval_seconds)


async def reconcile_unknown_payments(pool,settings:Settings,client:httpx.AsyncClient):
    while True:
        try:
            claimed=[]
            async with pool.connection() as conn:
                async with conn.transaction():
                    async with conn.cursor() as cur:
                        await cur.execute("""
                            SELECT id,reconcile_attempts FROM orders
                            WHERE status='PAYMENT_UNKNOWN' AND next_reconcile_at<=NOW()
                            ORDER BY next_reconcile_at ASC LIMIT 20 FOR UPDATE SKIP LOCKED
                        """)
                        claimed=await cur.fetchall()
                        if claimed:
                            ids=[r[0] for r in claimed]
                            await cur.execute("""
                                UPDATE orders SET next_reconcile_at=NOW()+INTERVAL '10 seconds',
                                    reconcile_attempts=reconcile_attempts+1,updated_at=NOW()
                                WHERE id=ANY(%s) AND status='PAYMENT_UNKNOWN'
                            """,(ids,))
            for order_id,attempts in claimed:
                try:
                    response=await client.get(
                        f"{settings.payment_base_url.rstrip('/')}/charges/{order_id}",
                        timeout=settings.payment_timeout_seconds,
                    )
                    if response.status_code >= 500:
                        raise httpx.HTTPStatusError("payment provider server error",
                                                    request=response.request,response=response)
                    if response.status_code >= 400:
                        raise httpx.HTTPStatusError("payment provider error",
                                                    request=response.request,response=response)
                    payment=response.json()
                    state=payment.get("status")
                    if state=="SUCCEEDED":
                        await mark_payment_succeeded(pool,order_id,payment.get("payment_ref"),
                                                      settings.saga_lease_seconds)
                        await finalize_order_allocation(pool,order_id)
                    elif state in ("DECLINED","NOT_FOUND"):
                        await compensate_order_decline(pool,order_id,payment.get("payment_ref"))
                except asyncio.CancelledError:
                    raise
                except (httpx.RequestError,httpx.TimeoutException,httpx.HTTPStatusError,ValueError):
                    delay=min(2 ** max(1,int(attempts)+1),30)
                    async with pool.connection() as conn:
                        async with conn.transaction():
                            async with conn.cursor() as cur:
                                await cur.execute("""
                                    UPDATE orders SET next_reconcile_at=NOW()+make_interval(secs => %s),
                                        updated_at=NOW()
                                    WHERE id=%s AND status='PAYMENT_UNKNOWN'
                                """,(delay,order_id))
                except Exception:
                    logger.exception("Payment reconciliation failed for order %s",order_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Payment reconciler poll failed")
        await asyncio.sleep(settings.reconcile_interval_seconds)


async def saga_recovery_loop(pool,settings:Settings):
    """Claim expired saga leases, commit the lease bump, then recover without holding locks."""
    while True:
        try:
            claimed=[]
            async with pool.connection() as conn:
                async with conn.transaction():
                    async with conn.cursor() as cur:
                        await cur.execute("""
                            SELECT id,status
                            FROM orders
                            WHERE status IN ('PAYMENT_PENDING','PAYMENT_SUCCEEDED','ALLOCATING')
                              AND lease_expires_at IS NOT NULL
                              AND lease_expires_at <= NOW()
                            ORDER BY lease_expires_at ASC
                            LIMIT 25
                            FOR UPDATE SKIP LOCKED
                        """)
                        claimed=await cur.fetchall()
                        if claimed:
                            ids=[row[0] for row in claimed]
                            await cur.execute("""
                                UPDATE orders
                                SET lease_expires_at=NOW()+make_interval(secs => %s),
                                    updated_at=NOW()
                                WHERE id=ANY(%s)
                            """,(settings.saga_lease_seconds,ids))
            # The short claim-and-bump transaction is committed before recovery work.
            for order_id,state in claimed:
                try:
                    if state=="PAYMENT_PENDING":
                        await mark_payment_unknown(pool,order_id)
                    elif state in ("PAYMENT_SUCCEEDED","ALLOCATING"):
                        await finalize_order_allocation(pool,order_id)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Saga crash recovery failed for order %s (%s)",order_id,state)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Saga recovery poll failed")
        await asyncio.sleep(settings.recovery_interval_seconds)


def start_expiry_worker(pool,settings:Settings)->asyncio.Task:
    return asyncio.create_task(expiry_sweeper(pool,settings.expiry_sweep_interval_seconds),
                               name=f"expiry-sweeper-{settings.replica_id}")


def start_payment_reconciler(pool,settings:Settings,client:httpx.AsyncClient)->asyncio.Task:
    return asyncio.create_task(reconcile_unknown_payments(pool,settings,client),
                               name=f"payment-reconciler-{settings.replica_id}")


def start_saga_recovery_worker(pool,settings:Settings)->asyncio.Task:
    return asyncio.create_task(saga_recovery_loop(pool,settings),
                               name=f"saga-recovery-{settings.replica_id}")
