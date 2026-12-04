"""Host-side live SIGKILL demonstration for the post-payment/pre-allocation window."""
from __future__ import annotations
import argparse
import time
from uuid import uuid4
import httpx
import psycopg


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api1-url",default="http://localhost:8002")
    parser.add_argument("--database-url",default="postgresql://postgres:postgres@localhost:5432/inventory")
    parser.add_argument("--payment-url",default="http://localhost:8001")
    parser.add_argument("--settle-timeout",type=int,default=40)
    args=parser.parse_args()
    sku="SKU-PHASE7-CRASH-DEMO"
    node="W-PHASE7-CRASH-DEMO"
    key=f"phase7-crash-demo-{uuid4()}"
    qty=2
    with psycopg.connect(args.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM orders WHERE idempotency_key=%s",(key,))
            cur.execute("DELETE FROM reservation_items WHERE sku_id=%s",(sku,))
            cur.execute("DELETE FROM reservations WHERE idempotency_key=%s",(f"reservation-{key}",))
            cur.execute("DELETE FROM inventory_shards WHERE sku_id=%s",(sku,))
            cur.execute("DELETE FROM inventory_nodes WHERE sku_id=%s",(sku,))
            cur.execute("INSERT INTO nodes(node_id,node_type,lat,lon) VALUES (%s,'WAREHOUSE',37.7749,-122.4194) ON CONFLICT(node_id) DO NOTHING",(node,))
            cur.execute("INSERT INTO inventory_nodes(sku_id,node_id,initial_qty,safety_stock) VALUES (%s,%s,5,0)",(sku,node))
            cur.execute("""INSERT INTO inventory_shards
                (sku_id,node_id,shard_id,initial_sellable,available,reserved,sold)
                VALUES (%s,%s,0,5,5,0,0)""",(sku,node))
    payment=httpx.post(args.payment_url.rstrip("/")+"/admin/reset",timeout=10)
    payment.raise_for_status()
    payload={"items":[{"sku_id":sku,"qty":qty,"preferred_node_id":node}],
             "amount_cents":1000}
    print(f"Triggering real SIGKILL on api-1 with key {key}")
    try:
        response=httpx.post(args.api1_url.rstrip("/")+"/checkout",
            headers={"Idempotency-Key":key,"X-Mock-Outcome":"succeed",
                     "X-Test-Crash-After-Payment":"true"},
            json=payload,timeout=8)
        raise RuntimeError(f"Crash hook unexpectedly returned HTTP {response.status_code}: {response.text}")
    except (httpx.RequestError, httpx.TimeoutException) as exc:
        print(f"Expected client disconnect after SIGKILL: {type(exc).__name__}")
    deadline=time.monotonic()+args.settle_timeout
    order=None
    while time.monotonic()<deadline:
        with psycopg.connect(args.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT id,status,reservation_id FROM orders
                               WHERE idempotency_key=%s""",(key,))
                order=cur.fetchone()
                if order and order[1]=="CONFIRMED":
                    cur.execute("SELECT status FROM reservations WHERE id=%s",(order[2],))
                    reservation_status=cur.fetchone()[0]
                    cur.execute("SELECT SUM(available),SUM(reserved),SUM(sold) FROM inventory_shards WHERE sku_id=%s AND node_id=%s",(sku,node))
                    stock=tuple(int(x or 0) for x in cur.fetchone())
                    cur.execute("SELECT status,response_status FROM idempotency_keys WHERE key=%s",(key,))
                    idem=cur.fetchone()
                    break
        time.sleep(1)
    if not order or order[1]!="CONFIRMED":
        raise SystemExit(f"FAIL: api-2 did not recover crash demo; last order={order}")
    running=__import__("subprocess").run("docker compose ps --status running --services",
        shell=True,capture_output=True,text=True).stdout.split()
    api1_dead="api-1" not in running
    api2_alive="api-2" in running
    passed=(reservation_status=="COMMITTED" and stock==(3,0,2)
            and idem and idem[0]=="COMPLETED" and api1_dead and api2_alive)
    print("LIVE CRASH RECOVERY SUMMARY")
    print(f"order_id: {order[0]}")
    print(f"order_status: {order[1]}")
    print(f"reservation_status: {reservation_status}")
    print(f"stock available/reserved/sold: {stock}")
    print(f"idempotency: {idem}")
    print(f"api-1 dead: {api1_dead}; api-2 alive: {api2_alive}")
    print("RESULT:", "PASS" if passed else "FAIL")
    raise SystemExit(0 if passed else 1)


if __name__=="__main__":
    main()
