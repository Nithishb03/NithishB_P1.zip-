"""Two-layer hot-SKU benchmark: direct PostgreSQL contention and HTTP end-to-end."""
from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import time
import uuid
from collections import Counter
from typing import Any

import httpx
import psycopg
from psycopg_pool import AsyncConnectionPool

from app.config import get_settings
from app.schemas import ReservationItemRequest
from app.services.inventory import reserve_items
from harness.check_invariants import check_invariants
from harness.seed_data import seed_database

HOT_SKU = "SKU-HOT-BENCH"
WARM_SKU = "SKU-HOT-WARMUP"


def reset_and_seed(database_url: str, shards: int, requests: int, seed: int) -> None:
    """Keep the seeded topology fixed; vary only W1's hot-SKU shard count."""
    os.environ["DATABASE_URL"] = database_url
    get_settings.cache_clear()
    seed_database(reset=True, warehouse_shards=8, store_shards=1, seed=seed)
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        initial = requests + 200
        cur.execute(
            "INSERT INTO inventory_nodes(sku_id,node_id,initial_qty,safety_stock) VALUES (%s,'W1',%s,0)",
            (HOT_SKU, initial),
        )
        quotient, remainder = divmod(initial, shards)
        rows = [
            (HOT_SKU, "W1", shard_id, qty, qty, 0, 0)
            for shard_id in range(shards)
            for qty in [quotient + (1 if shard_id < remainder else 0)]
        ]
        cur.executemany(
            """INSERT INTO inventory_shards
               (sku_id,node_id,shard_id,initial_sellable,available,reserved,sold)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            rows,
        )
        cur.execute("ANALYZE inventory_shards")


def table_stats(database_url: str) -> tuple[int, int]:
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_stat_clear_snapshot()")
        cur.execute(
            "SELECT n_tup_upd,n_tup_hot_upd FROM pg_stat_user_tables WHERE relname='inventory_shards'"
        )
        row = cur.fetchone() or (0, 0)
        return int(row[0]), int(row[1])


def explain_sample_update(database_url: str) -> None:
    """Capture a real UPDATE plan/buffer profile, then roll the sample back."""
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        cur.execute("BEGIN")
        cur.execute(
            """EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT TEXT)
               UPDATE inventory_shards
               SET available=available-1,reserved=reserved+1
               WHERE sku_id=%s AND node_id='W1' AND shard_id=0 AND available>=1""",
            (HOT_SKU,),
        )
        print("Sample UPDATE plan (rolled back):", flush=True)
        for row in cur.fetchall():
            print(row[0], flush=True)
        conn.rollback()


async def direct_transaction(pool: AsyncConnectionPool, index: int, prefix: str) -> None:
    item = ReservationItemRequest(sku_id=HOT_SKU, qty=1, preferred_node_id="W1")
    async with pool.connection() as conn:
        await reserve_items(
            conn, [item], None, None, 300, f"{prefix}-{index}",
            complete_idempotency=False,
        )


async def measure_database(args: argparse.Namespace, shards: int, round_index: int) -> dict[str, Any]:
    print(f"\nDB layer: K={shards}, paired round {round_index + 1}", flush=True)
    reset_and_seed(args.database_url, shards, args.requests, args.seed)
    before_upd, before_hot = table_stats(args.database_url)
    prefix = f"db-hot-{uuid.uuid4().hex}"
    pool = AsyncConnectionPool(
        conninfo=args.database_url, min_size=1, max_size=args.db_concurrency, open=False
    )
    await pool.open()
    started = time.perf_counter()
    try:
        semaphore = asyncio.Semaphore(args.db_concurrency)
        async def bounded(index: int) -> None:
            async with semaphore:
                await direct_transaction(pool, index, prefix)
        await asyncio.gather(*(bounded(i) for i in range(args.requests)))
    finally:
        await pool.close()
    elapsed = time.perf_counter() - started
    after_upd, after_hot = table_stats(args.database_url)
    upd = max(0, after_upd - before_upd)
    hot = max(0, after_hot - before_hot)
    ratio = hot / upd if upd else 0.0
    audit = check_invariants(args.database_url, require_zero_reserved=False)
    reserved = int(audit["totals"]["total_reserved"])
    if audit["failed"] or reserved != args.requests or int(audit["totals"]["total_sold"]) != 0:
        raise RuntimeError(
            f"DB K={shards} invariant failure: failed={audit['failed']} "
            f"reserved={reserved}/{args.requests}, sold={audit['totals']['total_sold']}"
        )
    explain_sample_update(args.database_url)
    result = {
        "throughput": args.requests / elapsed, "seconds": elapsed,
        "updates": upd, "hot_updates": hot, "hot_ratio": ratio,
        "reserved": reserved, "violations": audit["failed"],
    }
    print(
        f"DB K={shards}: {args.requests} committed reserve_items transactions in {elapsed:.3f}s; "
        f"{result['throughput']:.2f} txn/s; updates={upd}, HOT={hot}, "
        f"HOT ratio={ratio:.1%}; reserved={reserved}; violations={audit['failed']}",
        flush=True,
    )
    return result


async def measure_http(base_url: str, requests: int, concurrency: int) -> dict[str, Any]:
    semaphore = asyncio.Semaphore(concurrency)
    latencies: list[float] = []
    statuses: list[int] = []
    replicas: Counter[str] = Counter()
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(
        base_url=base_url.rstrip("/"), timeout=45,
        limits=limits, follow_redirects=True,
    ) as client:
        async def one(index: int) -> None:
            key = f"http-hot-{uuid.uuid4().hex}-{index}"
            async with semaphore:
                started = time.perf_counter()
                response = await client.post(
                    "/reservations",
                    headers={"Idempotency-Key": key},
                    json={"items": [{"sku_id": HOT_SKU, "qty": 1, "preferred_node_id": "W1"}]},
                )
                latencies.append((time.perf_counter() - started) * 1000)
                statuses.append(response.status_code)
                replicas[response.headers.get("x-replica-id", "header-missing")] += 1
                if response.status_code != 201:
                    raise RuntimeError(
                        f"HTTP request {index} returned {response.status_code}: {response.text}"
                    )
        started = time.perf_counter()
        await asyncio.gather(*(one(i) for i in range(requests)))
        elapsed = time.perf_counter() - started
    ordered = sorted(latencies)
    def percentile(p: float) -> float:
        return ordered[min(len(ordered)-1, max(0, int((len(ordered)-1)*p + 0.5)))]
    return {
        "seconds": elapsed, "throughput": requests / elapsed,
        "p50": percentile(.50), "p95": percentile(.95), "p99": percentile(.99),
        "http201": statuses.count(201), "statuses": statuses, "replicas": dict(replicas),
    }


async def run_http_config(args: argparse.Namespace, shards: int, round_index: int) -> dict[str, Any]:
    print(f"\nHTTP layer: K={shards}, paired round {round_index + 1}", flush=True)
    reset_and_seed(args.database_url, shards, args.requests, args.seed)
    result = await measure_http(args.base_url, args.requests, args.concurrency)
    audit = check_invariants(args.database_url, require_zero_reserved=False)
    reserved = int(audit["totals"]["total_reserved"])
    if (audit["failed"] or reserved != args.requests or
            int(audit["totals"]["total_sold"]) != 0 or result["http201"] != args.requests):
        raise RuntimeError(
            f"HTTP K={shards} invariant/status failure: failed={audit['failed']} "
            f"reserved={reserved}/{args.requests}, HTTP201={result['http201']}/{args.requests}"
        )
    print(
        f"HTTP K={shards}: {result['throughput']:.2f} req/s; "
        f"p50/p95/p99={result['p50']:.2f}/{result['p95']:.2f}/{result['p99']:.2f}ms; "
        f"HTTP201={result['http201']}; replicas={result['replicas']}; "
        f"reserved={reserved}; violations={audit['failed']}",
        flush=True,
    )
    return result


def summarize(samples: dict[int, list[dict[str, Any]]], requests: int, label: str) -> dict[int, dict[str, float]]:
    result: dict[int, dict[str, float]] = {}
    for shards, values in samples.items():
        elapsed = sum(item["seconds"] for item in values)
        result[shards] = {
            "throughput": requests * len(values) / elapsed,
            "p50": statistics.median(item.get("p50", 0) for item in values),
            "p95": statistics.median(item.get("p95", 0) for item in values),
            "p99": statistics.median(item.get("p99", 0) for item in values),
            "hot_ratio": statistics.median(item.get("hot_ratio", 0) for item in values),
            "updates": sum(item.get("updates", 0) for item in values),
            "hot_updates": sum(item.get("hot_updates", 0) for item in values),
            "http201": sum(item.get("http201", 0) for item in values),
        }
    low, high = sorted(result)
    print(f"\n{label} SUMMARY")
    print(f"K={low}: {result[low]}")
    print(f"K={high}: {result[high]}")
    print(
        f"{label} throughput speedup K={high}/K={low}: "
        f"{result[high]['throughput']/result[low]['throughput']:.3f}x"
    )
    return result


async def run(args: argparse.Namespace) -> int:
    db_samples: dict[int, list[dict[str, Any]]] = {args.shards_low: [], args.shards_high: []}
    http_samples: dict[int, list[dict[str, Any]]] = {args.shards_low: [], args.shards_high: []}
    for round_index in range(args.rounds):
        order = ((args.shards_low, args.shards_high) if round_index % 2 == 0
                 else (args.shards_high, args.shards_low))
        for shards in order:
            db_samples[shards].append(await measure_database(args, shards, round_index))
        for shards in order:
            http_samples[shards].append(await run_http_config(args, shards, round_index))

    db = summarize(db_samples, args.requests, "LAYER A — DIRECT POSTGRESQL")
    http = summarize(http_samples, args.requests, "LAYER B — HTTP END-TO-END")
    low, high = sorted(db)
    db_speedup = db[high]["throughput"] / db[low]["throughput"]
    all_updates = db[low]["updates"] + db[high]["updates"]
    all_hot = db[low]["hot_updates"] + db[high]["hot_updates"]
    hot_ratio = all_hot / all_updates if all_updates else 0.0
    print(f"Aggregate HOT update ratio: {all_hot}/{all_updates} = {hot_ratio:.1%}")
    print(f"DB sharding speedup: {db_speedup:.3f}x")
    print(
        "HTTP sharding speedup: "
        f"{http[high]['throughput']/http[low]['throughput']:.3f}x "
        "(reported transparently; HTTP is not a hard gate)"
    )
    hot_gate = hot_ratio > 0.5
    db_gate = db[high]["throughput"] > db[low]["throughput"]
    print(f"HOT UPDATE GATE (>50%): {'PASS' if hot_gate else 'FAIL'}")
    if args.enforce_throughput_gate:
        print(f"DB SHARDING TIMING GATE (K={high} > K={low}): {'PASS' if db_gate else 'FAIL'}")
    else:
        print(
            "DB SHARDING TIMING CHECK: OBSERVATIONAL "
            "(shared CI runner; pass --enforce-throughput-gate on dedicated hardware)"
        )
    correctness_pass = hot_gate
    throughput_pass = db_gate if args.enforce_throughput_gate else True
    print("OVERALL LEVEL 3 GATE:", "PASS" if correctness_pass and throughput_pass else "FAIL")
    return 0 if correctness_pass and throughput_pass else 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--database-url", default=os.getenv(
        "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/inventory"
    ))
    parser.add_argument("--requests", type=int, default=400)
    parser.add_argument("--concurrency", type=int, default=48)
    parser.add_argument("--db-concurrency", type=int, default=32)
    parser.add_argument("--shards-low", type=int, default=1)
    parser.add_argument("--shards-high", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument(
        "--enforce-throughput-gate", action="store_true",
        help="Fail when K=8 direct-DB throughput is not greater than K=1; use on dedicated hardware",
    )
    args = parser.parse_args()
    if min(args.requests, args.concurrency, args.db_concurrency,
           args.shards_low, args.shards_high, args.rounds) < 1:
        parser.error("request, concurrency, shard count, and round values must be positive")
    if args.shards_low == args.shards_high:
        parser.error("low and high shard counts must differ")
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
