"""Reservation creation and lookup endpoints with cross-replica idempotency."""
from __future__ import annotations

import asyncio
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.schemas import ReservationCreateRequest, ReservationResponse
from app.services.idempotency import (
    Action,
    IdempotencyConflictError,
    IdempotencyInProgressError,
    canonical_request_hash,
    claim_or_wait,
    complete_standalone,
    release_on_unexpected_error,
    require_idempotency_key,
)
from app.services.inventory import OutOfStockError, reserve_items

router = APIRouter(tags=["reservations"])
RESERVATION_ENDPOINT = "POST /reservations"


async def _recover_reservation(pool, key: str) -> dict | None:
    """Rebuild the original creation response from committed domain rows."""
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT id, expires_at FROM reservations WHERE idempotency_key = %s",
                (key,),
            )
            reservation = await cur.fetchone()
            if reservation is None:
                return None
            await cur.execute(
                """
                SELECT sku_id, node_id, shard_id, qty
                FROM reservation_items
                WHERE reservation_id = %s
                ORDER BY sku_id, node_id, shard_id
                """,
                (reservation[0],),
            )
            lines = await cur.fetchall()
    # The original POST response was ACTIVE, even if a later expiry worker has
    # since advanced the persisted reservation status.
    return jsonable_encoder({
        "reservation_id": reservation[0],
        "status": "ACTIVE",
        "expires_at": reservation[1],
        "items": [
            {"sku_id": row[0], "node_id": row[1], "shard_id": row[2], "qty": row[3]}
            for row in lines
        ],
    })


@router.post("/reservations", response_model=ReservationResponse,
             status_code=status.HTTP_201_CREATED)
async def create_reservation(
    payload: ReservationCreateRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    test_delay_ms: str | None = Header(default=None, alias="X-Test-Delay-Ms"),
):
    try:
        key = require_idempotency_key(idempotency_key)
    except ValueError:
        return JSONResponse(
            status_code=400,
            content={"error": "MISSING_IDEMPOTENCY_KEY",
                     "message": "The Idempotency-Key header is required."},
        )

    pool = request.app.state.db_pool
    settings = get_settings()
    payload_dict = payload.model_dump(mode="json")
    request_hash = canonical_request_hash(RESERVATION_ENDPOINT, payload_dict)

    try:
        claim = await claim_or_wait(pool, key, RESERVATION_ENDPOINT, request_hash,
                                    settings.idempotency_lease_seconds,
                                    settings.idempotency_wait_timeout_seconds)

        if claim.action == Action.REPLAY:
            return JSONResponse(status_code=claim.response_status, content=claim.response_body)

        if claim.action == Action.RECOVER:
            recovered = await _recover_reservation(pool, key)
            if recovered is not None:
                await complete_standalone(pool, key, 201, recovered)
                return JSONResponse(status_code=201, content=recovered)

        if settings.enable_test_hooks and test_delay_ms is not None:
            try:
                delay = max(0, min(int(test_delay_ms), 20000))
            except ValueError:
                delay = 0
            if delay:
                await asyncio.sleep(delay / 1000.0)

        async with pool.connection() as conn:
            result = await reserve_items(
                conn, payload.items, payload.customer_lat, payload.customer_lon,
                payload.ttl_seconds if payload.ttl_seconds is not None
                else settings.reservation_ttl_seconds,
                key,
            )
        return JSONResponse(status_code=201, content=result)

    except IdempotencyConflictError:
        return JSONResponse(
            status_code=409,
            content={"error": "IDEMPOTENCY_KEY_REUSE_MISMATCH",
                     "message": "This key was already used for a different request."},
        )
    except IdempotencyInProgressError:
        return JSONResponse(
            status_code=409,
            headers={"Retry-After": "1"},
            content={"error": "IDEMPOTENCY_IN_PROGRESS",
                     "message": "The original request is still running; retry shortly."},
        )
    except OutOfStockError as exc:
        error_payload = {
            "detail": {
                "error": "OUT_OF_STOCK",
                "sku_id": exc.sku_id,
                "qty": exc.qty,
                "preferred_node_id": exc.preferred_node_id,
            }
        }
        await complete_standalone(pool, key, 409, error_payload)
        return JSONResponse(status_code=409, content=error_payload)
    except Exception:
        # The domain transaction and its completion record are atomic. An
        # unexpected failure therefore leaves no committed reservation to replay.
        await release_on_unexpected_error(pool, key)
        raise


@router.get("/reservations/{reservation_id}", response_model=ReservationResponse)
async def get_reservation(reservation_id: UUID, request: Request):
    async with request.app.state.db_pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT id,status,expires_at FROM reservations WHERE id=%s",
                (reservation_id,),
            )
            reservation = await cur.fetchone()
            if reservation is None:
                raise HTTPException(status_code=404, detail="Reservation not found")
            await cur.execute(
                """
                SELECT sku_id,node_id,shard_id,qty FROM reservation_items
                WHERE reservation_id=%s ORDER BY sku_id,node_id,shard_id
                """,
                (reservation_id,),
            )
            lines = await cur.fetchall()
    return {
        "reservation_id": reservation[0],
        "status": reservation[1],
        "expires_at": reservation[2],
        "items": [
            {"sku_id": row[0], "node_id": row[1], "shard_id": row[2], "qty": row[3]}
            for row in lines
        ],
    }
