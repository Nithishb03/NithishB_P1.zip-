"""Checkout saga transitions. Every database transaction ends before payment HTTP I/O."""
from __future__ import annotations

from collections import defaultdict
import logging
import os
import signal
from typing import Any
from uuid import UUID, uuid4

import httpx
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from app.config import Settings
from app.schemas import CheckoutRequest
from app.services.allocator import haversine_km
from app.services.idempotency import complete_in_cur
from app.services.inventory import OutOfStockError, release_reservation_shards, reserve_items

logger = logging.getLogger(__name__)


def _order_body(order_id, reservation_id, state, payment_ref, allocations, created_at, updated_at):
    return jsonable_encoder({
        "order_id": order_id, "reservation_id": reservation_id, "status": state,
        "payment_ref": payment_ref, "allocations": allocations,
        "created_at": created_at, "updated_at": updated_at,
    })


async def _get_order_body(cur, order_id: UUID):
    await cur.execute("""
        SELECT id,reservation_id,status,payment_ref,created_at,updated_at
        FROM orders WHERE id=%s
    """, (order_id,))
    order = await cur.fetchone()
    if order is None:
        return None
    await cur.execute("""
        SELECT sku_id,node_id,qty,distance_km FROM order_allocations
        WHERE order_id=%s ORDER BY sku_id,node_id
    """, (order_id,))
    allocations = [
        {"sku_id": r[0], "node_id": r[1], "qty": int(r[2]), "distance_km": float(r[3])}
        for r in await cur.fetchall()
    ]
    return _order_body(*order[:3], order[3], allocations, order[4], order[5])


async def _complete_if_in_progress(cur, key: str, code: int, body: dict):
    await cur.execute("""
        UPDATE idempotency_keys
        SET status='COMPLETED',response_status=%s,response_body=%s,updated_at=NOW()
        WHERE key=%s AND status='IN_PROGRESS'
    """, (code, Jsonb(body), key))


async def create_pending_order(pool, payload: CheckoutRequest, key: str, settings: Settings):
    """Tx 1: reserve/lock stock and create PAYMENT_PENDING order atomically."""
    order_id = uuid4()
    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                if payload.reservation_id is not None:
                    await cur.execute("""
                        SELECT id,status,expires_at,customer_lat,customer_lon
                        FROM reservations WHERE id=%s FOR UPDATE
                    """, (payload.reservation_id,))
                    reservation = await cur.fetchone()
                    if reservation is None:
                        body = {"error":"RESERVATION_NOT_FOUND","reservation_id":str(payload.reservation_id)}
                        await _complete_if_in_progress(cur,key,404,body)
                        return 404, body, None
                    rid,state,expires_at,_,_ = reservation
                    if state == "ACTIVE":
                        await cur.execute("SELECT (%s <= NOW())", (expires_at,))
                        expired = (await cur.fetchone())[0]
                        if expired:
                            await release_reservation_shards(cur,[rid])
                            await cur.execute("UPDATE reservations SET status='EXPIRED',updated_at=NOW() WHERE id=%s",(rid,))
                            body = {"error":"RESERVATION_EXPIRED","reservation_id":str(rid)}
                            await _complete_if_in_progress(cur,key,409,body)
                            return 409,body,None
                    if state != "ACTIVE":
                        body = {"error":"RESERVATION_NOT_ACTIVE","reservation_id":str(rid),"status":state}
                        await _complete_if_in_progress(cur,key,409,body)
                        return 409,body,None
                    await cur.execute("UPDATE reservations SET status='CHECKOUT_LOCKED',updated_at=NOW() WHERE id=%s",(rid,))
                else:
                    try:
                        await reserve_items(
                            conn, payload.items, payload.customer_lat, payload.customer_lon,
                            settings.reservation_ttl_seconds, f"checkout:{key}",
                            reservation_status="CHECKOUT_LOCKED", complete_idempotency=False,
                        )
                    except OutOfStockError as exc:
                        body={"detail":{"error":"OUT_OF_STOCK","sku_id":exc.sku_id,
                                        "qty":exc.qty,"preferred_node_id":exc.preferred_node_id}}
                        await _complete_if_in_progress(cur,key,409,body)
                        return 409,body,None
                    await cur.execute("SELECT id FROM reservations WHERE idempotency_key=%s",(f"checkout:{key}",))
                    rid = (await cur.fetchone())[0]

                await cur.execute("""
                    INSERT INTO orders(id,reservation_id,idempotency_key,status,lease_expires_at,
                                       next_reconcile_at,reconcile_attempts,created_at,updated_at)
                    VALUES (%s,%s,%s,'PAYMENT_PENDING',
                            NOW()+make_interval(secs => %s),NULL,0,NOW(),NOW())
                """, (order_id,rid,key,settings.saga_lease_seconds))
    return 0, {}, order_id


async def mark_payment_succeeded(pool, order_id: UUID, payment_ref: str | None, lease_seconds: int = 15):
    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("""
                    UPDATE orders SET status='PAYMENT_SUCCEEDED',payment_ref=%s,
                        lease_expires_at=NOW()+make_interval(secs => %s),
                        next_reconcile_at=NULL,updated_at=NOW()
                    WHERE id=%s AND status IN ('PAYMENT_PENDING','PAYMENT_UNKNOWN')
                    RETURNING id
                """,(payment_ref,lease_seconds,order_id))
                return await cur.fetchone() is not None


async def finalize_order_allocation(pool, order_id: UUID):
    """Tx 3: idempotently convert all reservation shard quantities into sold quantities."""
    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT reservation_id,status,idempotency_key FROM orders WHERE id=%s FOR UPDATE",(order_id,))
                order=await cur.fetchone()
                if order is None:
                    return 404, {"error":"ORDER_NOT_FOUND","order_id":str(order_id)}
                rid,state,key=order
                if state == "CONFIRMED":
                    body=await _get_order_body(cur,order_id)
                    await _complete_if_in_progress(cur,key,201,body)
                    return 201,body
                if state not in ("PAYMENT_SUCCEEDED","ALLOCATING"):
                    body=await _get_order_body(cur,order_id)
                    body=body or {"error":"ORDER_NOT_READY","status":state}
                    await _complete_if_in_progress(cur,key,409,body)
                    return 409,body
                await cur.execute("""
                    SELECT status,customer_lat,customer_lon,allocation_explanation FROM reservations WHERE id=%s FOR UPDATE
                """,(rid,))
                reservation=await cur.fetchone()
                if reservation is None:
                    raise RuntimeError("Order reservation is missing")
                reservation_state,customer_lat,customer_lon,reservation_explanation=reservation
                if reservation_state not in ("CHECKOUT_LOCKED","COMMITTED"):
                    raise RuntimeError(f"Reservation cannot be finalized from {reservation_state}")
                await cur.execute("""
                    SELECT sku_id,node_id,shard_id,SUM(qty)::INTEGER
                    FROM reservation_items WHERE reservation_id=%s
                    GROUP BY sku_id,node_id,shard_id
                    ORDER BY sku_id ASC,node_id ASC,shard_id ASC
                """,(rid,))
                shard_lines=await cur.fetchall()
                per_node=defaultdict(int)
                for sku,node,shard,qty in shard_lines:
                    await cur.execute("""
                        SELECT reserved FROM inventory_shards
                        WHERE sku_id=%s AND node_id=%s AND shard_id=%s FOR UPDATE
                    """,(sku,node,shard))
                    stock=await cur.fetchone()
                    if stock is None or int(stock[0]) < int(qty):
                        raise RuntimeError("Reservation/shard counter invariant violated during allocation")
                    await cur.execute("""
                        UPDATE inventory_shards SET reserved=reserved-%s,sold=sold+%s
                        WHERE sku_id=%s AND node_id=%s AND shard_id=%s
                    """,(qty,qty,sku,node,shard))
                    per_node[(sku,node)] += int(qty)
                allocations=[]
                for (sku,node),qty in sorted(per_node.items()):
                    await cur.execute("SELECT lat,lon FROM nodes WHERE node_id=%s",(node,))
                    coordinates=await cur.fetchone()
                    if coordinates is None:
                        raise RuntimeError(f"Unknown allocation node {node}")
                    distance=(haversine_km(float(customer_lat),float(customer_lon),
                                           float(coordinates[0]),float(coordinates[1]))
                              if customer_lat is not None else 0.0)
                    await cur.execute("""
                        INSERT INTO order_allocations(order_id,sku_id,node_id,qty,distance_km)
                        VALUES (%s,%s,%s,%s,%s)
                    """,(order_id,sku,node,qty,distance))
                    allocations.append({"sku_id":sku,"node_id":node,"qty":qty,"distance_km":distance})
                explanation=dict(reservation_explanation or {})
                explanation["order_id"]=str(order_id)
                explanation["reservation_id"]=str(rid)
                explanation["committed_allocations"]=allocations
                await cur.execute("""
                    UPDATE reservations SET status='COMMITTED',updated_at=NOW() WHERE id=%s
                """,(rid,))
                await cur.execute("""
                    UPDATE orders SET status='CONFIRMED',allocation_explanation=%s,
                        lease_expires_at=NULL,next_reconcile_at=NULL,updated_at=NOW()
                    WHERE id=%s
                """,(Jsonb(explanation),order_id))
                body=await _get_order_body(cur,order_id)
                await _complete_if_in_progress(cur,key,201,body)
                return 201,body


async def compensate_order_decline(pool, order_id: UUID, payment_ref: str | None = None):
    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT reservation_id,status,idempotency_key FROM orders WHERE id=%s FOR UPDATE",(order_id,))
                order=await cur.fetchone()
                if order is None:
                    return 404,{"error":"ORDER_NOT_FOUND","order_id":str(order_id)}
                rid,state,key=order
                if state == "PAYMENT_DECLINED":
                    body=await _get_order_body(cur,order_id)
                    await _complete_if_in_progress(cur,key,402,body)
                    return 402,body
                if state == "CONFIRMED":
                    body=await _get_order_body(cur,order_id)
                    await _complete_if_in_progress(cur,key,201,body)
                    return 201,body
                await cur.execute("SELECT status FROM reservations WHERE id=%s FOR UPDATE",(rid,))
                reservation=await cur.fetchone()
                if reservation and reservation[0] == "CHECKOUT_LOCKED":
                    await release_reservation_shards(cur,[rid])
                    await cur.execute("UPDATE reservations SET status='RELEASED',updated_at=NOW() WHERE id=%s",(rid,))
                await cur.execute("""
                    UPDATE orders SET status='PAYMENT_DECLINED',
                        payment_ref=COALESCE(%s,payment_ref),lease_expires_at=NULL,
                        next_reconcile_at=NULL,updated_at=NOW() WHERE id=%s
                """,(payment_ref,order_id))
                body=await _get_order_body(cur,order_id)
                await _complete_if_in_progress(cur,key,402,body)
                return 402,body


async def mark_payment_unknown(pool, order_id: UUID):
    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT idempotency_key,status FROM orders WHERE id=%s FOR UPDATE",(order_id,))
                row=await cur.fetchone()
                if row is None:
                    return 404,{"error":"ORDER_NOT_FOUND","order_id":str(order_id)}
                key,state=row
                if state == "PAYMENT_PENDING":
                    await cur.execute("""
                        UPDATE orders SET status='PAYMENT_UNKNOWN',lease_expires_at=NULL,
                            next_reconcile_at=NOW(),updated_at=NOW()
                        WHERE id=%s AND status='PAYMENT_PENDING'
                    """,(order_id,))
                body=await _get_order_body(cur,order_id)
                if state == "PAYMENT_PENDING":
                    body["status"]="PAYMENT_UNKNOWN"
                await _complete_if_in_progress(cur,key,202,body)
                return 202,body


async def recover_checkout(pool, key: str, settings: Settings):
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT id,status FROM orders WHERE idempotency_key=%s",(key,))
            row=await cur.fetchone()
    if row is None:
        return None
    order_id,state=row
    if state == "CONFIRMED":
        async with pool.connection() as conn:
            async with conn.cursor() as cur:
                body=await _get_order_body(cur,order_id)
        from app.services.idempotency import complete_standalone
        await complete_standalone(pool,key,201,body)
        return 201,body
    if state == "PAYMENT_DECLINED":
        code,body=await compensate_order_decline(pool,order_id)
        return code,body
    if state == "PAYMENT_UNKNOWN":
        code,body=await mark_payment_unknown(pool,order_id)
        return code,body
    if state in ("PAYMENT_SUCCEEDED","ALLOCATING"):
        return await finalize_order_allocation(pool,order_id)
    if state == "PAYMENT_PENDING":
        return await mark_payment_unknown(pool,order_id)
    return 409,{"error":"ORDER_NOT_RECOVERABLE","status":state}


async def call_payment_provider(client: httpx.AsyncClient, settings: Settings,
                                order_id: UUID, amount_cents: int,
                                mock_outcome: str | None = None):
    headers={}
    if settings.enable_test_hooks and mock_outcome:
        headers["X-Mock-Outcome"]=mock_outcome
    return await client.post(
        f"{settings.payment_base_url.rstrip('/')}/charges",
        json={"charge_key":str(order_id),"amount_cents":amount_cents},
        headers=headers,timeout=settings.payment_timeout_seconds,
    )




def crash_after_payment_if_requested(settings: Settings, header_value: str | None) -> None:
    """Test-only deterministic SIGKILL after payment success is durably recorded."""
    if settings.enable_test_hooks and (header_value or "").strip().lower() in ("true", "1", "yes"):
        logger.critical("TEST CHAOS: SIGKILL immediately after PAYMENT_SUCCEEDED commit")
        for handler in logger.handlers:
            try:
                handler.flush()
            except Exception:
                pass
        logging.shutdown()
        try:
            os.kill(os.getpid(), signal.SIGKILL)
        except OSError:
            logger.exception("SIGKILL delivery failed; forcing immediate process exit")
        # SIGKILL is uncatchable; this is a final guard for unusual PID-1 runtimes.
        os._exit(137)
