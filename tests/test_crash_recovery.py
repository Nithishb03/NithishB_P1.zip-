from __future__ import annotations
import asyncio
import logging
import os
import signal
from uuid import uuid4
import httpx
import pytest
from app.config import Settings
from app.services import saga
from tests.conftest import seed_sku

BASE_URL=os.getenv("BASE_URL","http://nginx")
PAYMENT_URL=os.getenv("PAYMENT_BASE_URL","http://payment-mock:8001")


def _insert_orphan(db,status:str,sku:str,node:str,qty:int=2):
    order_id=uuid4()
    reservation_id=uuid4()
    key=f"crash-recovery-{uuid4()}"
    seed_sku(db,sku,node,8,0,1)
    with db.cursor() as cur:
        cur.execute("""
            UPDATE inventory_shards SET available=available-%s,reserved=reserved+%s
            WHERE sku_id=%s AND node_id=%s AND shard_id=0 AND available >= %s
            RETURNING shard_id
        """,(qty,qty,sku,node,qty))
        row=cur.fetchone()
        assert row is not None
        cur.execute("""
            INSERT INTO reservations(id,idempotency_key,status,expires_at)
            VALUES (%s,%s,'CHECKOUT_LOCKED',NOW()+INTERVAL '1 day')
        """,(reservation_id,f"reservation-{key}"))
        cur.execute("""
            INSERT INTO reservation_items(reservation_id,sku_id,node_id,shard_id,qty)
            VALUES (%s,%s,%s,0,%s)
        """,(reservation_id,sku,node,qty))
        cur.execute("""
            INSERT INTO idempotency_keys(key,endpoint,request_hash,status,locked_until)
            VALUES (%s,'POST /checkout','crash-test-hash','IN_PROGRESS',NOW()+INTERVAL '1 hour')
        """,(key,))
        cur.execute("""
            INSERT INTO orders(id,reservation_id,idempotency_key,status,lease_expires_at,
                               next_reconcile_at,reconcile_attempts)
            VALUES (%s,%s,%s,%s,NOW()-INTERVAL '5 seconds',NULL,0)
        """,(order_id,reservation_id,key,status))
    db.commit()
    return order_id,reservation_id,key


def _state(db,order_id):
    with db.cursor() as cur:
        cur.execute("SELECT status,reservation_id,idempotency_key FROM orders WHERE id=%s",(order_id,))
        return cur.fetchone()


async def _wait_for_status(db,order_id,expected,timeout=12):
    deadline=asyncio.get_running_loop().time()+timeout
    while asyncio.get_running_loop().time()<deadline:
        row=_state(db,order_id)
        if row and row[0] in expected:
            return row
        await asyncio.sleep(.25)
    raise AssertionError(f"order {order_id} did not reach {expected}; last={_state(db,order_id)}")


def _stock(db,sku,node):
    with db.cursor() as cur:
        cur.execute("""SELECT SUM(available),SUM(reserved),SUM(sold)
                       FROM inventory_shards WHERE sku_id=%s AND node_id=%s""",(sku,node))
        return tuple(int(x or 0) for x in cur.fetchone())


def _assert_completed(db,key):
    with db.cursor() as cur:
        cur.execute("SELECT status,response_status FROM idempotency_keys WHERE key=%s",(key,))
        row=cur.fetchone()
    assert row is not None and row[0]=="COMPLETED",row
    assert row[1] in (201,202,402),row


@pytest.mark.asyncio
async def test_stuck_payment_succeeded_is_finalized_by_recovery_worker(db):
    sku=f"SKU-REC-SUCC-{uuid4().hex[:8]}"
    node=f"W-REC-SUCC-{uuid4().hex[:8]}"
    order_id,rid,key=_insert_orphan(db,"PAYMENT_SUCCEEDED",sku,node)
    await _wait_for_status(db,order_id,{"CONFIRMED"})
    with db.cursor() as cur:
        cur.execute("SELECT status FROM reservations WHERE id=%s",(rid,))
        assert cur.fetchone()[0]=="COMMITTED"
        cur.execute("SELECT COUNT(*) FROM order_allocations WHERE order_id=%s",(order_id,))
        assert cur.fetchone()[0]>=1
    assert _stock(db,sku,node)==(6,0,2)
    _assert_completed(db,key)


@pytest.mark.asyncio
async def test_stuck_payment_pending_silently_charged_reconciles_to_confirmed(db):
    sku=f"SKU-REC-CHG-{uuid4().hex[:8]}"
    node=f"W-REC-CHG-{uuid4().hex[:8]}"
    order_id,rid,key=_insert_orphan(db,"PAYMENT_PENDING",sku,node)
    async with httpx.AsyncClient(timeout=10) as client:
        response=await client.post(PAYMENT_URL+"/charges",
            headers={"X-Mock-Outcome":"succeed"},
            json={"charge_key":str(order_id),"amount_cents":1000})
    assert response.status_code==200,response.text
    await _wait_for_status(db,order_id,{"CONFIRMED"})
    with db.cursor() as cur:
        cur.execute("SELECT status FROM reservations WHERE id=%s",(rid,))
        assert cur.fetchone()[0]=="COMMITTED"
    assert _stock(db,sku,node)==(6,0,2)
    _assert_completed(db,key)


@pytest.mark.asyncio
async def test_stuck_payment_pending_silently_uncharged_is_compensated(db):
    sku=f"SKU-REC-NOCHG-{uuid4().hex[:8]}"
    node=f"W-REC-NOCHG-{uuid4().hex[:8]}"
    order_id,rid,key=_insert_orphan(db,"PAYMENT_PENDING",sku,node)
    await _wait_for_status(db,order_id,{"PAYMENT_DECLINED"})
    with db.cursor() as cur:
        cur.execute("SELECT status FROM reservations WHERE id=%s",(rid,))
        assert cur.fetchone()[0]=="RELEASED"
    assert _stock(db,sku,node)==(8,0,0)
    _assert_completed(db,key)


def test_test_only_crash_hook_sends_sigkill_only_when_enabled(monkeypatch):
    calls=[]
    monkeypatch.setattr(saga.os,"getpid",lambda:1234)
    monkeypatch.setattr(saga.os,"kill",lambda pid,sig:calls.append(("kill",pid,sig)))
    monkeypatch.setattr(saga.os,"_exit",lambda code:calls.append(("exit",code)))
    monkeypatch.setattr(logging,"shutdown",lambda:None)
    disabled=Settings(enable_test_hooks=False)
    saga.crash_after_payment_if_requested(disabled,"true")
    assert calls==[]
    enabled=Settings(enable_test_hooks=True)
    saga.crash_after_payment_if_requested(enabled,"false")
    assert calls==[]
    saga.crash_after_payment_if_requested(enabled,"true")
    assert calls==[("kill",1234,signal.SIGKILL),("exit",137)]
