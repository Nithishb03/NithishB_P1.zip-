"""5,000-checkout load, idempotency replay, and replica-kill chaos DoD harness."""
from __future__ import annotations
import argparse
import asyncio
from collections import Counter,defaultdict
from datetime import datetime,timezone
import json
import os
import random
import subprocess
import sys
import time
from typing import Any
import httpx
import psycopg
from harness.check_invariants import check_invariants

HUBS=[(37.7749,-122.4194),(34.0522,-118.2437),(41.8781,-87.6298),
      (32.7767,-96.7970),(40.7128,-74.0060)]


def db_scalar(url:str,sql:str):
    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchone()[0]


def seed_and_reset(database_url:str,payment_url:str,seed:int):
    env=dict(os.environ,DATABASE_URL=database_url)
    subprocess.run([sys.executable,"-m","harness.seed_data","--reset",
                    "--warehouse-shards","8","--store-shards","1","--seed",str(seed)],
                   check=True,env=env)
    response=httpx.post(payment_url.rstrip("/")+"/admin/reset",timeout=10)
    response.raise_for_status()
    result=check_invariants(database_url,False)
    if result["failed"]:
        raise RuntimeError("Pre-load invariant check failed")


def generate_requests(total:int,seed:int):
    rng=random.Random(seed)
    skus=[f"SKU-{i:03d}" for i in range(1,51)]
    requests=[]
    for i in range(total):
        count=rng.randint(1,3)
        selected=rng.sample(skus,count)
        lat,lon=HUBS[rng.randrange(len(HUBS))]
        lat+=rng.uniform(-0.08,0.08)
        lon+=rng.uniform(-0.08,0.08)
        payload={"items":[{"sku_id":sku,"qty":rng.randint(1,2)} for sku in selected],
                 "customer_lat":round(lat,6),"customer_lon":round(lon,6),
                 "amount_cents":1000}
        # Deterministic provider outcomes ensure the run exercises success, decline,
        # and unknown-payment recovery in addition to stock-exhaustion responses.
        if i%11==0:
            outcome="decline"
        elif i%19==0:
            outcome="timeout_charged"
        else:
            outcome="succeed"
        requests.append((f"load-{i}",payload,outcome))
    return requests


async def execute_load(args):
    requests=generate_requests(args.total_checkouts,args.seed)
    limits=httpx.Limits(max_connections=max(args.concurrency+20,100),
                        max_keepalive_connections=max(args.concurrency,80))
    timeout=httpx.Timeout(connect=8.0,read=8.0,write=8.0,pool=15.0)
    semaphore=asyncio.Semaphore(args.concurrency)
    records={}
    transient=[]
    unexpected=[]
    completed=0
    killed=False
    kill_info={}
    started=time.monotonic()
    counter_lock=asyncio.Lock()
    async with httpx.AsyncClient(base_url=args.base_url.rstrip("/"),limits=limits,
                                 timeout=timeout) as client:
        async def one(key,payload,outcome):
            nonlocal completed,killed
            async with semaphore:
                try:
                    response=await client.post("/checkout",
                        headers={"Idempotency-Key":key,"X-Mock-Outcome":outcome},
                        json=payload)
                    try:
                        body=response.json()
                    except ValueError:
                        body={"raw":response.text}
                    if response.status_code in (201,202,402,409):
                        records[key]={"payload":payload,"outcome":outcome,
                                      "status":response.status_code,"body":body}
                    else:
                        item={"key":key,"status":response.status_code,"body":body,
                              "time":datetime.now(timezone.utc).isoformat()}
                        if killed or completed>=args.kill_after-args.concurrency:
                            transient.append(item)
                        else:
                            unexpected.append(item)
                except (httpx.RequestError,asyncio.TimeoutError) as exc:
                    item={"key":key,"error":repr(exc),
                          "time":datetime.now(timezone.utc).isoformat()}
                    if killed or completed>=args.kill_after-args.concurrency:
                        transient.append(item)
                    else:
                        unexpected.append(item)
                finally:
                    async with counter_lock:
                        completed+=1
                        if not killed and completed>=args.kill_after:
                            killed=True
                            kill_info["completed_at_trigger"]=completed
                            kill_info["timestamp"]=datetime.now(timezone.utc).isoformat()
                            kill_info["elapsed_seconds"]=round(time.monotonic()-started,3)
                            kill_info["command"]=args.kill_cmd
                            print(f"\nCHAOS EVENT: killing api-1 after {completed} completed requests")
                            try:
                                proc=await asyncio.to_thread(subprocess.run,args.kill_cmd,
                                    shell=True,check=True,capture_output=True,text=True)
                                kill_info["stdout"]=proc.stdout[-1000:]
                                kill_info["stderr"]=proc.stderr[-1000:]
                                kill_info["success"]=True
                            except Exception as exc:
                                kill_info["success"]=False
                                kill_info["error"]=repr(exc)
                                unexpected.append({"kill_command_error":repr(exc)})
        await asyncio.gather(*(one(*request) for request in requests))
    elapsed=time.monotonic()-started
    return records,transient,unexpected,kill_info,elapsed


async def replay_records(args,records):
    grouped=defaultdict(list)
    for key,record in records.items():
        grouped[record["status"]].append((key,record))
    required=(201,202,402,409)
    missing=[status for status in required if not grouped[status]]
    if missing:
        raise RuntimeError(f"Cannot cover all deterministic response classes; missing {missing}")
    rng=random.Random(args.seed+17)
    selected=[rng.choice(grouped[status]) for status in required]
    remaining=[(key,record) for key,record in records.items()
               if key not in {item[0] for item in selected}]
    selected.extend(rng.sample(remaining,args.replays-len(selected)))
    rng.shuffle(selected)
    before=db_scalar(args.database_url,"SELECT COUNT(*) FROM orders")
    limits=httpx.Limits(max_connections=80,max_keepalive_connections=40)
    semaphore=asyncio.Semaphore(40)
    mismatches=[]
    async with httpx.AsyncClient(base_url=args.base_url.rstrip("/"),limits=limits,
                                 timeout=httpx.Timeout(15.0)) as client:
        async def replay(key,record):
            async with semaphore:
                try:
                    response=await client.post("/checkout",
                        headers={"Idempotency-Key":key,"X-Mock-Outcome":record["outcome"]},
                        json=record["payload"])
                    try: body=response.json()
                    except ValueError: body={"raw":response.text}
                    if response.status_code!=record["status"] or body!=record["body"]:
                        mismatches.append({"key":key,"expected_status":record["status"],
                            "actual_status":response.status_code,"expected_body":record["body"],
                            "actual_body":body})
                except Exception as exc:
                    mismatches.append({"key":key,"error":repr(exc)})
        await asyncio.gather(*(replay(key,record) for key,record in selected))
    after=db_scalar(args.database_url,"SELECT COUNT(*) FROM orders")
    if before!=after:
        mismatches.append({"orders_before":before,"orders_after":after})
    return len(selected)-len(mismatches),len(selected),mismatches,before,after


def wait_for_settle(database_url:str,timeout_seconds:int):
    started=time.monotonic()
    deadline=started+timeout_seconds
    last=None
    while time.monotonic()<deadline:
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT COALESCE((SELECT SUM(reserved) FROM inventory_shards),0),
                           (SELECT COUNT(*) FROM orders WHERE status IN
                            ('PAYMENT_PENDING','PAYMENT_UNKNOWN','PAYMENT_SUCCEEDED','ALLOCATING'))
                """)
                last=cur.fetchone()
        if int(last[0])==0 and int(last[1])==0:
            return True,time.monotonic()-started,last
        time.sleep(2)
    return False,time.monotonic()-started,last


async def run(args):
    seed_and_reset(args.database_url,args.payment_url,args.seed)
    print("\nPHASE A — concurrent checkout load and live replica kill")
    records,transient,unexpected,kill_info,load_elapsed=await execute_load(args)
    print(f"Application responses recorded: {len(records)} / {args.total_checkouts}")
    counts=Counter(str(r["status"]) for r in records.values())
    for code in (201,202,402,409):
        print(f"HTTP {code}: {counts[str(code)]}")
    print(f"Transient kill-window drops: {len(transient)}")
    print(f"Unexpected non-application errors: {len(unexpected)}")
    print(f"Load elapsed: {load_elapsed:.2f}s")
    running=subprocess.run("docker compose ps --status running --services",shell=True,
                            capture_output=True,text=True).stdout.split()
    api1_dead="api-1" not in running
    api2_alive="api-2" in running
    print(f"Replica state after kill: api-1_dead={api1_dead}, api-2_alive={api2_alive}")

    print("\nPHASE B — deterministic idempotency response replays")
    replay_ok,replay_total,mismatches,orders_before,orders_after=await replay_records(args,records)
    print(f"Replay pass count: {replay_ok}/{replay_total}")
    print(f"Orders before/after replay: {orders_before}/{orders_after}")
    if mismatches:
        print("Replay mismatches (first 10):")
        for item in mismatches[:10]: print(json.dumps(item,default=str))

    print("\nPHASE C — settle recovery and verify invariants")
    settled,settle_elapsed,last=await asyncio.to_thread(wait_for_settle,args.database_url,args.settle_timeout)
    print(f"Settled: {settled}; elapsed: {settle_elapsed:.2f}s; reserved/inflight={last}")
    invariant=check_invariants(args.database_url,True)
    totals=invariant["totals"]
    print("\nFINAL CHAOS SUMMARY")
    print(f"Total requests: {args.total_checkouts}")
    print(f"HTTP counts: {dict(counts)}")
    print(f"Transient kill drops: {len(transient)}")
    print(f"Kill event: {json.dumps(kill_info,default=str)}")
    print(f"Replay exact matches: {replay_ok}/{replay_total}")
    print(f"Settle elapsed: {settle_elapsed:.2f}s")
    print("Final stock: "
          f"sold={totals['total_sold']} reserved={totals['total_reserved']} "
          f"available={totals['total_available']} initial={totals['total_initial']}")
    passed=(len(records)+len(transient)+len(unexpected)==args.total_checkouts
            and kill_info.get("success") is True and api1_dead and api2_alive
            and not unexpected and replay_ok==replay_total and orders_before==orders_after
            and settled and invariant["failed"]==0)
    print("OVERALL:", "PASS" if passed else "FAIL")
    return 0 if passed else 1


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url",default="http://localhost:8000")
    parser.add_argument("--database-url",default=os.getenv("DATABASE_URL",
        "postgresql://postgres:postgres@localhost:5432/inventory"))
    parser.add_argument("--payment-url",default="http://localhost:8001")
    parser.add_argument("--total-checkouts",type=int,default=5000)
    parser.add_argument("--concurrency",type=int,default=80)
    parser.add_argument("--replays",type=int,default=500)
    parser.add_argument("--kill-after",type=int,default=1500)
    parser.add_argument("--kill-cmd",default="docker compose kill -s KILL api-1")
    parser.add_argument("--settle-timeout",type=int,default=90)
    parser.add_argument("--seed",type=int,default=42)
    args=parser.parse_args()
    if min(args.total_checkouts,args.concurrency,args.replays,args.settle_timeout)<1:
        parser.error("checkout, concurrency, replay, and timeout values must be positive")
    if args.replays>args.total_checkouts:
        parser.error("--replays cannot exceed --total-checkouts")
    raise SystemExit(asyncio.run(run(args)))


if __name__=="__main__":
    main()
