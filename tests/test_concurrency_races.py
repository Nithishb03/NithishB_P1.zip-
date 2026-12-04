from __future__ import annotations
import asyncio,os
import httpx
import pytest
from tests.conftest import seed_sku,unique_key

BASE_URL=os.getenv("BASE_URL","http://localhost:8000")

@pytest.mark.asyncio
async def test_only_one_concurrent_reservation_can_claim_last_unit(db):
    seed_sku(db,"SKU-RACE-1","W-RACE-1",1,0,4)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=30) as client:
        async def attempt(i):
            return await client.post("/reservations",headers={"Idempotency-Key":unique_key(f"race-{i}")},
                json={"items":[{"sku_id":"SKU-RACE-1","qty":1}],"customer_lat":37.0,"customer_lon":-122.0})
        responses=await asyncio.gather(*(attempt(i) for i in range(25)))
        assert sum(r.status_code==201 for r in responses)==1
        assert sum(r.status_code==409 for r in responses)==24
        stock=(await client.get("/inventory/SKU-RACE-1/W-RACE-1")).json()
        assert stock["reserved"]==1 and stock["sellable_available"]==0
        assert stock["available_total"]+stock["reserved"]+stock["sold"]==stock["initial_qty"]

@pytest.mark.asyncio
async def test_tail_path_consolidates_across_eight_shards(db):
    seed_sku(db,"SKU-TAIL-1","W-TAIL-1",3,0,8)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=30) as client:
        response=await client.post("/reservations",headers={"Idempotency-Key":unique_key("tail")},
            json={"items":[{"sku_id":"SKU-TAIL-1","qty":3,"preferred_node_id":"W-TAIL-1"}]})
        assert response.status_code==201,response.text
        assert sum(x["qty"] for x in response.json()["items"])==3
        assert len(response.json()["items"])==3


from app.services.inventory import _take_from_node


class _FakeCursor:
    def __init__(self, one_rows=(), many_rows=()):
        self.statements = []
        self.one_rows = list(one_rows)
        self.many_rows = list(many_rows)

    async def execute(self, query, params=None):
        self.statements.append(" ".join(query.split()))

    async def fetchone(self):
        return self.one_rows.pop(0) if self.one_rows else None

    async def fetchall(self):
        return self.many_rows


@pytest.mark.asyncio
async def test_shard_fast_path_uses_one_primary_key_update():
    cur = _FakeCursor(one_rows=[(3,)])
    allocations = await _take_from_node(cur, "SKU-FAST", "W-FAST", 1, [3, 4, 5, 6])
    assert allocations == [{"sku_id":"SKU-FAST","node_id":"W-FAST","shard_id":3,"qty":1}]
    assert len(cur.statements) == 1
    assert cur.statements[0].startswith("UPDATE inventory_shards SET available=available-%s")
    assert "shard_id=%s" in cur.statements[0]
    assert "ORDER BY" not in cur.statements[0]
    assert "random()" not in cur.statements[0]


@pytest.mark.asyncio
async def test_shard_fallback_uses_single_ordered_skip_locked_cte():
    cur = _FakeCursor(one_rows=[None, (6,)])
    allocations = await _take_from_node(cur, "SKU-FALLBACK", "W-FALLBACK", 1, [2])
    assert allocations == [{"sku_id":"SKU-FALLBACK","node_id":"W-FALLBACK","shard_id":6,"qty":1}]
    assert len(cur.statements) == 2
    assert cur.statements[1].startswith("WITH picked AS")
    assert "ORDER BY shard_id ASC" in cur.statements[1]
    assert "FOR UPDATE SKIP LOCKED" in cur.statements[1]
    assert "random()" not in cur.statements[1]


@pytest.mark.asyncio
async def test_shard_fragmentation_tail_locks_and_consolidates_ascending():
    cur = _FakeCursor(one_rows=[None], many_rows=[(0, 1), (1, 1)])
    allocations = await _take_from_node(cur, "SKU-TAIL-UNIT", "W-TAIL-UNIT", 2, [])
    assert allocations == [
        {"sku_id":"SKU-TAIL-UNIT","node_id":"W-TAIL-UNIT","shard_id":0,"qty":1},
        {"sku_id":"SKU-TAIL-UNIT","node_id":"W-TAIL-UNIT","shard_id":1,"qty":1},
    ]
    assert "ORDER BY shard_id ASC FOR UPDATE" in cur.statements[1]
    assert len(cur.statements) == 4
