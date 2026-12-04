"""Reservation creation and lookup endpoints."""
from __future__ import annotations
from uuid import UUID
from fastapi import APIRouter, Header, HTTPException, Request, status
from psycopg import IntegrityError
from app.config import get_settings
from app.schemas import ReservationCreateRequest, ReservationResponse
from app.services.inventory import OutOfStockError, reserve_items

router = APIRouter(tags=["reservations"])

@router.post("/reservations",response_model=ReservationResponse,status_code=status.HTTP_201_CREATED)
async def create_reservation(payload: ReservationCreateRequest, request: Request,
                             idempotency_key: str | None = Header(default=None,alias="Idempotency-Key")):
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(status_code=400,detail={"error":"IDEMPOTENCY_KEY_REQUIRED"})
    ttl = payload.ttl_seconds if payload.ttl_seconds is not None else get_settings().reservation_ttl_seconds
    try:
        # Pool.connection() leases one AsyncConnection; reserve_items owns its transaction.
        async with request.app.state.db_pool.connection() as conn:
            return await reserve_items(conn,payload.items,payload.customer_lat,
                                       payload.customer_lon,ttl,idempotency_key.strip())
    except OutOfStockError as exc:
        raise HTTPException(status_code=409,detail={"error":"OUT_OF_STOCK","sku_id":exc.sku_id,
                           "qty":exc.qty,"preferred_node_id":exc.preferred_node_id}) from exc
    except IntegrityError as exc:
        raise HTTPException(status_code=409,detail={"error":"IDEMPOTENCY_KEY_IN_USE"}) from exc

@router.get("/reservations/{reservation_id}",response_model=ReservationResponse)
async def get_reservation(reservation_id: UUID,request:Request):
    async with request.app.state.db_pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT id,status,expires_at FROM reservations WHERE id=%s",(reservation_id,))
            reservation=await cur.fetchone()
            if reservation is None:
                raise HTTPException(status_code=404,detail="Reservation not found")
            await cur.execute("""SELECT sku_id,node_id,shard_id,qty FROM reservation_items
                                 WHERE reservation_id=%s ORDER BY sku_id,node_id,shard_id""",(reservation_id,))
            lines=await cur.fetchall()
    return {"reservation_id":reservation[0],"status":reservation[1],"expires_at":reservation[2],
            "items":[{"sku_id":r[0],"node_id":r[1],"shard_id":r[2],"qty":r[3]} for r in lines]}
