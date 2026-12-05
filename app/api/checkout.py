"""Checkout and order-read endpoints."""
from __future__ import annotations
import asyncio
from uuid import UUID
import httpx
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from app.config import get_settings
from app.schemas import CheckoutRequest
from app.services.idempotency import (
    Action, IdempotencyConflictError, IdempotencyInProgressError,
    canonical_request_hash, claim_or_wait, release_on_unexpected_error, require_idempotency_key,
)
from app.services.saga import (
    call_payment_provider, compensate_order_decline, create_pending_order,
    finalize_order_allocation, mark_payment_succeeded, mark_payment_unknown, recover_checkout,
    crash_after_payment_if_requested,
)

router=APIRouter(tags=["checkout"])
ENDPOINT="POST /checkout"

@router.post("/checkout")
async def checkout(
    payload: CheckoutRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None,alias="Idempotency-Key"),
    test_delay_ms: str | None = Header(default=None,alias="X-Test-Delay-Ms"),
    mock_outcome: str | None = Header(default=None,alias="X-Mock-Outcome"),
    crash_after_payment: str | None = Header(default=None,alias="X-Test-Crash-After-Payment"),
):
    try:
        key=require_idempotency_key(idempotency_key)
    except ValueError:
        return JSONResponse(status_code=400,content={"error":"MISSING_IDEMPOTENCY_KEY",
                                                     "message":"The Idempotency-Key header is required."})
    pool=request.app.state.db_pool
    settings=get_settings()
    request_hash=canonical_request_hash(ENDPOINT,payload.model_dump(mode="json"))
    try:
        claim=await claim_or_wait(pool,key,ENDPOINT,request_hash,
                                 settings.idempotency_lease_seconds,
                                 settings.idempotency_wait_timeout_seconds)
        if claim.action == Action.REPLAY:
            return JSONResponse(status_code=claim.response_status,content=claim.response_body)
        if settings.enable_test_hooks and test_delay_ms is not None:
            try: delay=max(0,min(int(test_delay_ms),20000))
            except ValueError: delay=0
            if delay: await asyncio.sleep(delay/1000.0)
        if claim.action == Action.RECOVER:
            recovered=await recover_checkout(pool,key,settings)
            if recovered is not None:
                return JSONResponse(status_code=recovered[0],content=recovered[1])

        code,body,order_id=await create_pending_order(pool,payload,key,settings)
        if code:
            return JSONResponse(status_code=code,content=body)

        # Tx 1 has committed. No connection, transaction, or row lock is held here.
        try:
            response=await call_payment_provider(
                request.app.state.payment_client,settings,order_id,payload.amount_cents,mock_outcome
            )
        except (httpx.TimeoutException,httpx.RequestError):
            code,body=await mark_payment_unknown(pool,order_id)
            return JSONResponse(status_code=code,content=body)

        if response.status_code == 402:
            payment=response.json()
            code,body=await compensate_order_decline(pool,order_id,payment.get("payment_ref"))
            return JSONResponse(status_code=code,content=body)
        if response.status_code >= 500:
            code,body=await mark_payment_unknown(pool,order_id)
            return JSONResponse(status_code=code,content=body)
        if response.status_code >= 400:
            code,body=await mark_payment_unknown(pool,order_id)
            return JSONResponse(status_code=code,content=body)
        payment=response.json()
        if payment.get("status") == "SUCCEEDED":
            await mark_payment_succeeded(pool,order_id,payment.get("payment_ref"),settings.saga_lease_seconds)
            crash_after_payment_if_requested(settings, crash_after_payment)
            code,body=await finalize_order_allocation(pool,order_id)
            return JSONResponse(status_code=code,content=body)
        if payment.get("status") == "DECLINED":
            code,body=await compensate_order_decline(pool,order_id,payment.get("payment_ref"))
            return JSONResponse(status_code=code,content=body)
        code,body=await mark_payment_unknown(pool,order_id)
        return JSONResponse(status_code=code,content=body)

    except IdempotencyConflictError:
        return JSONResponse(status_code=409,content={"error":"IDEMPOTENCY_KEY_REUSE_MISMATCH",
                                                     "message":"This key was already used for a different request."})
    except IdempotencyInProgressError:
        return JSONResponse(status_code=409,headers={"Retry-After":"1"},
                             content={"error":"IDEMPOTENCY_IN_PROGRESS",
                                      "message":"The original request is still running; retry shortly."})
    except Exception:
        await release_on_unexpected_error(pool,key)
        raise


@router.get("/orders/{order_id}")
async def get_order(order_id: UUID,request: Request):
    async with request.app.state.db_pool.connection() as conn:
        async with conn.cursor() as cur:
            from app.services.saga import _get_order_body
            body=await _get_order_body(cur,order_id)
    if body is None:
        return JSONResponse(status_code=404,content={"error":"ORDER_NOT_FOUND","order_id":str(order_id)})
    return JSONResponse(status_code=200,content=body)


@router.get("/orders/{order_id}/allocation-explanation")
async def get_allocation_explanation(order_id: UUID, request: Request):
    async with request.app.state.db_pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                SELECT o.id,o.reservation_id,o.status,o.allocation_explanation
                FROM orders o WHERE o.id=%s
            """,(order_id,))
            order=await cur.fetchone()
            if order is None:
                return JSONResponse(status_code=404,content={"error":"ORDER_NOT_FOUND","order_id":str(order_id)})
            await cur.execute("""
                SELECT sku_id,node_id,qty,distance_km FROM order_allocations
                WHERE order_id=%s ORDER BY sku_id,node_id
            """,(order_id,))
            allocations=[{"sku_id":r[0],"node_id":r[1],"qty":int(r[2]),"distance_km":float(r[3])}
                         for r in await cur.fetchall()]
    return JSONResponse(status_code=200,content={
        "order_id":str(order[0]),"reservation_id":str(order[1]),
        "order_status":order[2],"allocations":allocations,
        "allocation_explanation":order[3] or {},
    })
