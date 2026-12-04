from __future__ import annotations
import asyncio
import os
import uuid
import httpx
import pytest
from tests.conftest import seed_sku

BASE_URL=os.getenv("BASE_URL","http://localhost:8000")
PAYMENT_URL=os.getenv("PAYMENT_MOCK_URL","http://payment-mock:8001")

async def reset_payment():
    async with httpx.AsyncClient(timeout=10) as client:
        response=await client.post(f"{PAYMENT_URL}/admin/reset")
        assert response.status_code==200

def stock(db,sku,node):
    with db.cursor() as cur:
        cur.execute("""SELECT COALESCE(SUM(available),0),COALESCE(SUM(reserved),0),
                              COALESCE(SUM(sold),0),COALESCE(SUM(initial_sellable),0)
                       FROM inventory_shards WHERE sku_id=%s AND node_id=%s""",(sku,node))
        row=cur.fetchone()
    db.commit()
    return tuple(map(int,row))

def order_rows(db,key):
    with db.cursor() as cur:
        cur.execute("SELECT id,reservation_id,status FROM orders WHERE idempotency_key=%s",(key,))
        rows=cur.fetchall()
    db.commit()
    return rows

def reservation_state(db,rid):
    with db.cursor() as cur:
        cur.execute("SELECT status FROM reservations WHERE id=%s",(rid,))
        row=cur.fetchone()
    db.commit()
    return row[0] if row else None

def allocation_count(db,order_id):
    with db.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM order_allocations WHERE order_id=%s",(order_id,))
        n=cur.fetchone()[0]
    db.commit()
    return n

def assert_conserved(db,sku,node):
    available,reserved,sold,initial=stock(db,sku,node)
    assert available+reserved+sold==initial

async def reserve(client,sku,node,qty=1,ttl=120):
    response=await client.post("/reservations",headers={"Idempotency-Key":f"reserve-{uuid.uuid4()}"},
        json={"items":[{"sku_id":sku,"qty":qty,"preferred_node_id":node}],
              "ttl_seconds":ttl})
    assert response.status_code==201,response.text
    return response.json()["reservation_id"]

@pytest.mark.asyncio
async def test_checkout_happy_path_confirms_and_sells_reserved_stock(db):
    await reset_payment()
    seed_sku(db,"SKU-CHK-HAPPY","W-CHK-HAPPY",5,0,2)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=20) as client:
        rid=await reserve(client,"SKU-CHK-HAPPY","W-CHK-HAPPY",2)
        response=await client.post("/checkout",headers={"Idempotency-Key":"saga-happy",
            "X-Mock-Outcome":"succeed"},json={"reservation_id":rid,"amount_cents":5000})
        assert response.status_code==201,response.text
        order=response.json()
        assert order["status"]=="CONFIRMED"
        detail=(await client.get(f"/orders/{order['order_id']}")).json()
    assert detail["status"]=="CONFIRMED"
    assert detail["reservation_id"]==rid
    assert detail["allocations"]
    assert reservation_state(db,rid)=="COMMITTED"
    assert stock(db,"SKU-CHK-HAPPY","W-CHK-HAPPY")==(3,0,2,5)
    assert_conserved(db,"SKU-CHK-HAPPY","W-CHK-HAPPY")

@pytest.mark.asyncio
async def test_decline_compensates_and_restores_stock(db):
    await reset_payment()
    seed_sku(db,"SKU-CHK-DECLINE","W-CHK-DECLINE",5,0,2)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=20) as client:
        rid=await reserve(client,"SKU-CHK-DECLINE","W-CHK-DECLINE",2)
        response=await client.post("/checkout",headers={"Idempotency-Key":"saga-decline",
            "X-Mock-Outcome":"decline"},json={"reservation_id":rid})
    assert response.status_code==402,response.text
    order=response.json()
    assert order["status"]=="PAYMENT_DECLINED"
    assert reservation_state(db,rid)=="RELEASED"
    assert allocation_count(db,order["order_id"])==0
    assert stock(db,"SKU-CHK-DECLINE","W-CHK-DECLINE")==(5,0,0,5)
    assert_conserved(db,"SKU-CHK-DECLINE","W-CHK-DECLINE")

@pytest.mark.asyncio
async def test_unknown_silently_charged_is_reconciled_to_confirmed(db):
    await reset_payment()
    seed_sku(db,"SKU-CHK-CHARGED","W-CHK-CHARGED",4,0,2)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=20) as client:
        rid=await reserve(client,"SKU-CHK-CHARGED","W-CHK-CHARGED",2)
        response=await client.post("/checkout",headers={"Idempotency-Key":"saga-charged",
            "X-Mock-Outcome":"timeout_charged"},json={"reservation_id":rid})
        assert response.status_code==202,response.text
        order=response.json()
        assert order["status"]=="PAYMENT_UNKNOWN"
        assert reservation_state(db,rid)=="CHECKOUT_LOCKED"
        assert stock(db,"SKU-CHK-CHARGED","W-CHK-CHARGED")==(2,2,0,4)
        deadline=asyncio.get_running_loop().time()+8
        latest=None
        while asyncio.get_running_loop().time()<deadline:
            latest=(await client.get(f"/orders/{order['order_id']}")).json()
            if latest["status"]=="CONFIRMED": break
            await asyncio.sleep(.2)
    assert latest["status"]=="CONFIRMED"
    assert reservation_state(db,rid)=="COMMITTED"
    assert stock(db,"SKU-CHK-CHARGED","W-CHK-CHARGED")==(2,0,2,4)
    assert allocation_count(db,order["order_id"])>0
    assert_conserved(db,"SKU-CHK-CHARGED","W-CHK-CHARGED")

@pytest.mark.asyncio
async def test_unknown_silently_uncharged_is_reconciled_and_released(db):
    await reset_payment()
    seed_sku(db,"SKU-CHK-UNCHARGED","W-CHK-UNCHARGED",4,0,2)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=20) as client:
        rid=await reserve(client,"SKU-CHK-UNCHARGED","W-CHK-UNCHARGED",2)
        response=await client.post("/checkout",headers={"Idempotency-Key":"saga-uncharged",
            "X-Mock-Outcome":"timeout_uncharged"},json={"reservation_id":rid})
        assert response.status_code==202,response.text
        order=response.json()
        assert order["status"]=="PAYMENT_UNKNOWN"
        assert reservation_state(db,rid)=="CHECKOUT_LOCKED"
        assert stock(db,"SKU-CHK-UNCHARGED","W-CHK-UNCHARGED")==(2,2,0,4)
        deadline=asyncio.get_running_loop().time()+8
        latest=None
        while asyncio.get_running_loop().time()<deadline:
            latest=(await client.get(f"/orders/{order['order_id']}")).json()
            if latest["status"]=="PAYMENT_DECLINED": break
            await asyncio.sleep(.2)
    assert latest["status"]=="PAYMENT_DECLINED"
    assert reservation_state(db,rid)=="RELEASED"
    assert stock(db,"SKU-CHK-UNCHARGED","W-CHK-UNCHARGED")==(4,0,0,4)
    assert allocation_count(db,order["order_id"])==0
    assert_conserved(db,"SKU-CHK-UNCHARGED","W-CHK-UNCHARGED")

@pytest.mark.asyncio
async def test_last_unit_direct_checkout_race_across_replicas(db):
    await reset_payment()
    seed_sku(db,"SKU-CHK-RACE","W-CHK-RACE",1,0,1)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=30) as client:
        async def attempt(i):
            return await client.post("/checkout",headers={"Idempotency-Key":f"race-checkout-{i}",
                "X-Mock-Outcome":"succeed"},json={"items":[{"sku_id":"SKU-CHK-RACE",
                "qty":1,"preferred_node_id":"W-CHK-RACE"}],"amount_cents":1000})
        responses=await asyncio.gather(*[attempt(i) for i in range(15)])
    assert sum(r.status_code==201 for r in responses)==1,[(r.status_code,r.text) for r in responses]
    assert sum(r.status_code==409 and r.json().get("detail",{}).get("error")=="OUT_OF_STOCK"
               for r in responses)==14,[(r.status_code,r.text) for r in responses]
    assert stock(db,"SKU-CHK-RACE","W-CHK-RACE")== (0,0,1,1)
    assert_conserved(db,"SKU-CHK-RACE","W-CHK-RACE")

@pytest.mark.asyncio
async def test_inflight_checkout_retry_replays_exactly_one_order(db):
    await reset_payment()
    seed_sku(db,"SKU-CHK-IDEMP","W-CHK-IDEMP",5,0,2)
    body={"items":[{"sku_id":"SKU-CHK-IDEMP","qty":2,"preferred_node_id":"W-CHK-IDEMP"}]}
    headers={"Idempotency-Key":"k-77-test","X-Mock-Outcome":"succeed"}
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=30) as client:
        first_task=asyncio.create_task(client.post("/checkout",
            headers={**headers,"X-Test-Delay-Ms":"700"},json=body))
        await asyncio.sleep(.15)
        second_task=asyncio.create_task(client.post("/checkout",headers=headers,json=body))
        first,second=await asyncio.gather(first_task,second_task)
    assert first.status_code==second.status_code==201,(first.text,second.text)
    assert first.json()==second.json()
    assert len(order_rows(db,"k-77-test"))==1
    assert stock(db,"SKU-CHK-IDEMP","W-CHK-IDEMP")== (3,0,2,5)

@pytest.mark.asyncio
async def test_expired_reservation_is_rejected_at_checkout(db):
    await reset_payment()
    seed_sku(db,"SKU-CHK-EXPIRED","W-CHK-EXPIRED",3,0,1)
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=20) as client:
        rid=await reserve(client,"SKU-CHK-EXPIRED","W-CHK-EXPIRED",1,ttl=1)
        await asyncio.sleep(2.5)
        response=await client.post("/checkout",headers={"Idempotency-Key":"saga-expired",
            "X-Mock-Outcome":"succeed"},json={"reservation_id":rid})
    assert response.status_code==409,response.text
    assert len(order_rows(db,"saga-expired"))==0
    assert stock(db,"SKU-CHK-EXPIRED","W-CHK-EXPIRED")== (3,0,0,3)
