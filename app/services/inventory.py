"""Atomic sharded inventory reserve/release and read operations."""
from __future__ import annotations
from collections import defaultdict
import random
from typing import Any
from uuid import UUID, uuid4
from fastapi.encoders import jsonable_encoder
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from app.services.allocator import OutOfStockError, plan_allocation
from app.services.idempotency import complete_in_cur

class _ReplanRequired(Exception):
    def __init__(self, failed: dict[str, set[str]]):
        self.failed = failed

async def _take_from_node(cur: Any, sku: str, node: str, qty: int,
                           available_shard_ids: list[int] | None = None):
    """Deduct stock with an O(1) PK update, then bounded fallback paths."""
    shard_ids = list(available_shard_ids or [])
    if shard_ids:
        target_shard = random.choice(shard_ids)
        await cur.execute("""
            UPDATE inventory_shards
            SET available=available-%s, reserved=reserved+%s
            WHERE sku_id=%s AND node_id=%s AND shard_id=%s AND available >= %s
            RETURNING shard_id
        """, (qty, qty, sku, node, target_shard, qty))
        row = await cur.fetchone()
        if row:
            return [{"sku_id":sku,"node_id":node,"shard_id":int(row[0]),"qty":qty}]

    await cur.execute("""
        WITH picked AS (
            SELECT shard_id FROM inventory_shards
            WHERE sku_id=%s AND node_id=%s AND available >= %s
            ORDER BY shard_id ASC LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        UPDATE inventory_shards s
        SET available=s.available-%s, reserved=s.reserved+%s
        FROM picked
        WHERE s.sku_id=%s AND s.node_id=%s AND s.shard_id=picked.shard_id
        RETURNING s.shard_id
    """, (sku, node, qty, qty, qty, sku, node))
    row = await cur.fetchone()
    if row:
        return [{"sku_id":sku,"node_id":node,"shard_id":int(row[0]),"qty":qty}]

    # Fragmentation or all eligible shards momentarily busy: lock in PK order.
    await cur.execute("""
        SELECT shard_id, available FROM inventory_shards
        WHERE sku_id=%s AND node_id=%s AND available>0
        ORDER BY shard_id ASC FOR UPDATE SKIP LOCKED
    """, (sku, node))
    rows = await cur.fetchall()
    remaining, result = qty, []
    for shard, available in rows:
        take = min(int(available), remaining)
        if take:
            await cur.execute("""
                UPDATE inventory_shards SET available=available-%s, reserved=reserved+%s
                WHERE sku_id=%s AND node_id=%s AND shard_id=%s
            """, (take, take, sku, node, shard))
            result.append({"sku_id":sku,"node_id":node,"shard_id":int(shard),"qty":take})
            remaining -= take
            if remaining == 0:
                return result
    return None

async def reserve_items(conn: AsyncConnection, items: list[Any], customer_lat: float | None,
                        customer_lon: float | None, ttl_seconds: int, idempotency_key: str,
                        reservation_status: str = "ACTIVE",
                        complete_idempotency: bool = True):
    """Reserve the solver's complete multi-SKU plan under canonical shard locks."""
    ordered = sorted(items, key=lambda x: x.sku_id)
    excluded: dict[str, set[str]] = defaultdict(set)
    for attempt in range(3):
        reservation_id = uuid4()
        try:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    plan = await plan_allocation(conn, ordered, customer_lat, customer_lon, excluded)
                    shard_map = {(candidate.node_id, sku): ids
                                 for candidate in plan["candidates"]
                                 for sku, ids in candidate.available_shard_ids.items()}
                    allocations = []
                    for line in sorted(plan["lines"], key=lambda x:(x.sku_id,x.node_id)):
                        taken = await _take_from_node(
                            cur, line.sku_id, line.node_id, line.qty,
                            shard_map.get((line.node_id, line.sku_id), []))
                        if taken is None:
                            raise _ReplanRequired({line.sku_id:{line.node_id}})
                        allocations.extend(taken)
                    allocations.sort(key=lambda x:(x["sku_id"],x["node_id"],x["shard_id"]))
                    # Counter deductions happen before parent/child inserts; all
                    # writes and idempotency completion still commit atomically.
                    await cur.execute("""
                        INSERT INTO reservations(id,idempotency_key,status,expires_at,customer_lat,customer_lon)
                        VALUES (%s,%s,%s,NOW()+(%s*INTERVAL '1 second'),%s,%s)
                        RETURNING expires_at
                    """, (reservation_id,idempotency_key,reservation_status,ttl_seconds,
                          customer_lat,customer_lon))
                    expires_at = (await cur.fetchone())[0]
                    await cur.executemany("""
                        INSERT INTO reservation_items(reservation_id,sku_id,node_id,shard_id,qty)
                        VALUES (%s,%s,%s,%s,%s)
                    """, [(reservation_id,x["sku_id"],x["node_id"],x["shard_id"],x["qty"])
                          for x in allocations])
                    response_payload = jsonable_encoder({
                        "reservation_id": reservation_id, "status": reservation_status,
                        "expires_at": expires_at, "items": allocations})
                    await cur.execute("""
                        UPDATE reservations SET allocation_explanation=%s,updated_at=NOW()
                        WHERE id=%s
                    """,(Jsonb(dict(plan["explanation"])),reservation_id))
                    if complete_idempotency:
                        await complete_in_cur(cur, idempotency_key, 201, response_payload)
                    return response_payload
        except _ReplanRequired as retry:
            for sku, nodes in retry.failed.items():
                excluded[sku].update(nodes)
            if attempt == 2:
                sku = next(iter(retry.failed))
                raise OutOfStockError(sku, next(x.qty for x in ordered if x.sku_id==sku)) from retry
        except OutOfStockError:
            raise
    first = ordered[0]
    raise OutOfStockError(first.sku_id,first.qty)

async def release_reservation_shards(cur: Any, reservation_ids: list[UUID]) -> None:
    if not reservation_ids:
        return
    await cur.execute("""
        SELECT sku_id,node_id,shard_id,SUM(qty)::INTEGER
        FROM reservation_items WHERE reservation_id=ANY(%s)
        GROUP BY sku_id,node_id,shard_id
        ORDER BY sku_id ASC,node_id ASC,shard_id ASC
    """, (reservation_ids,))
    for sku,node,shard,qty in await cur.fetchall():
        await cur.execute("""
            SELECT reserved FROM inventory_shards
            WHERE sku_id=%s AND node_id=%s AND shard_id=%s FOR UPDATE
        """, (sku,node,shard))
        row = await cur.fetchone()
        if row is None or row[0] < qty:
            raise RuntimeError("Reservation/shard counter invariant violated")
        await cur.execute("""
            UPDATE inventory_shards SET reserved=reserved-%s,available=available+%s
            WHERE sku_id=%s AND node_id=%s AND shard_id=%s
        """, (qty,qty,sku,node,shard))

async def get_inventory_summary(conn: AsyncConnection, sku_id: str, node_id: str | None = None):
    async with conn.cursor() as cur:
        if node_id is None:
            await cur.execute("""
                SELECT COALESCE(SUM(x.initial_qty),0),COALESCE(SUM(x.safety_stock),0),
                       COALESCE(SUM(x.avail),0),COALESCE(SUM(x.reserved),0),COALESCE(SUM(x.sold),0)
                FROM (
                    SELECT inv.node_id,inv.initial_qty,inv.safety_stock,
                           COALESCE(SUM(sh.available),0) avail,
                           COALESCE(SUM(sh.reserved),0) reserved,COALESCE(SUM(sh.sold),0) sold
                    FROM inventory_nodes inv LEFT JOIN inventory_shards sh
                      ON sh.sku_id=inv.sku_id AND sh.node_id=inv.node_id
                    WHERE inv.sku_id=%s GROUP BY inv.node_id,inv.initial_qty,inv.safety_stock
                ) x
            """, (sku_id,))
        else:
            await cur.execute("""
                SELECT COALESCE(MAX(inv.initial_qty),0),COALESCE(MAX(inv.safety_stock),0),
                       COALESCE(SUM(sh.available),0),COALESCE(SUM(sh.reserved),0),COALESCE(SUM(sh.sold),0)
                FROM inventory_nodes inv LEFT JOIN inventory_shards sh
                  ON sh.sku_id=inv.sku_id AND sh.node_id=inv.node_id
                WHERE inv.sku_id=%s AND inv.node_id=%s
            """, (sku_id,node_id))
        initial,safety,available,reserved,sold = await cur.fetchone()
    return {"sku_id":sku_id,"node_id":node_id,"initial_qty":int(initial),
            "safety_stock":int(safety),"sellable_available":int(available),
            "available_total":int(available)+min(int(initial),int(safety)),
            "reserved":int(reserved),"sold":int(sold)}
