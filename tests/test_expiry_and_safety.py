from __future__ import annotations
import asyncio,os
from datetime import datetime,timezone
import httpx
import pytest
from tests.conftest import seed_sku,unique_key

BASE_URL=os.getenv("BASE_URL","http://localhost:8000")

@pytest.mark.asyncio
async def test_default_reservation_ttl_is_five_minutes(db):
    seed_sku(db,"SKU-EXP-DEFAULT","W1",10,0,8)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=30) as client:
        created=await client.post("/reservations",
            headers={"Idempotency-Key":unique_key("expiry-default")},
            json={"items":[{"sku_id":"SKU-EXP-DEFAULT","qty":2,"preferred_node_id":"W1"}]})
        assert created.status_code==201,created.text
        body=created.json()
        expires_at=datetime.fromisoformat(body["expires_at"].replace("Z","+00:00"))
        remaining=(expires_at-datetime.now(timezone.utc)).total_seconds()
        # Allow a small amount of request/CI scheduling time after the DB timestamp.
        assert 290 <= remaining <= 300, f"expected default TTL near 300s, got {remaining:.2f}s"
        assert body["status"]=="ACTIVE"
        inventory=(await client.get("/inventory/SKU-EXP-DEFAULT/W1")).json()
        assert inventory["available_total"]==8 and inventory["reserved"]==2

@pytest.mark.asyncio
async def test_active_reservation_is_released_by_expiry_worker(db):
    seed_sku(db,"SKU-EXP-1","W1",10,0,8)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=30) as client:
        created=await client.post("/reservations",headers={"Idempotency-Key":unique_key("expiry")},
            json={"items":[{"sku_id":"SKU-EXP-1","qty":3,"preferred_node_id":"W1"}],"ttl_seconds":2})
        assert created.status_code==201,created.text
        rid=created.json()["reservation_id"]
        before=(await client.get("/inventory/SKU-EXP-1/W1")).json()
        assert before["available_total"]==7 and before["reserved"]==3
        await asyncio.sleep(4)
        after=(await client.get("/inventory/SKU-EXP-1/W1")).json()
        assert after["available_total"]==10 and after["reserved"]==0
        detail=await client.get(f"/reservations/{rid}")
        assert detail.status_code==200 and detail.json()["status"]=="EXPIRED"

@pytest.mark.asyncio
async def test_preferred_node_safety_stock_and_unpinned_warehouse_fallback(db):
    seed_sku(db,"SKU-SAFE-1","S7",3,2,1)
    seed_sku(db,"SKU-SAFE-1","W1",5,0,8)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=30) as client:
        pinned=await client.post("/reservations",headers={"Idempotency-Key":unique_key("safe-pin")},
            json={"items":[{"sku_id":"SKU-SAFE-1","qty":2,"preferred_node_id":"S7"}]})
        assert pinned.status_code==409
        assert pinned.json()["detail"]["error"]=="OUT_OF_STOCK"
        store=(await client.get("/inventory/SKU-SAFE-1/S7")).json()
        assert store["available_total"]==3 and store["reserved"]==0
        any_node=await client.post("/reservations",headers={"Idempotency-Key":unique_key("safe-any")},
            json={"items":[{"sku_id":"SKU-SAFE-1","qty":2}]})
        assert any_node.status_code==201,any_node.text
        assert {x["node_id"] for x in any_node.json()["items"]}=={"W1"}
        store=(await client.get("/inventory/SKU-SAFE-1/S7")).json()
        assert store["available_total"]==3 and store["reserved"]==0
