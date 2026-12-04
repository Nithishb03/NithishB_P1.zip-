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
