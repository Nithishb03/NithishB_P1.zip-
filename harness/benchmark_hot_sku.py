"""Compare 1-shard and 8-shard hot-SKU reservation contention through Nginx."""
from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import time
import uuid

import httpx
import psycopg

from app.config import get_settings
from harness.seed_data import seed_database
from harness.check_invariants import check_invariants

HOT_SKU = "SKU-HOT-BENCH"
WARM_SKU = "SKU-HOT-WARMUP"


def reset_and_seed(database_url: str, shards: int, requests: int, seed: int) -> None:
    os.environ["DATABASE_URL"] = database_url
    get_settings.cache_clear()
    seed_database(reset=True, warehouse_shards=shards, store_shards=1, seed=seed)
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        for sku, initial in ((HOT_SKU, requests + 200), (WARM_SKU, 40)):
            cur.execute(
                "INSERT INTO inventory_nodes(sku_id,node_id,initial_qty,safety_stock) VALUES (%s,'W1',%s,0)",
                (sku, initial),
            )
            quotient, remainder = divmod(initial, shards)
            rows = []
            for shard in range(shards):
                qty = quotient + (1 if shard < remainder else 0)
                rows.append((sku, "W1", shard, qty, qty, 0, 0))
            cur.executemany(
                """INSERT INTO inventory_shards
                   (sku_id,node_id,shard_id,initial_sellable,available,reserved,sold)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""", rows
            )


async def warm_up(base_url: str, shards: int) -> None:
    prefix = f"hot-warm-{uuid.uuid4().hex}"
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=20) as client:
        for index in range(20):
            response = await client.post(
                "/reservations",
                headers={"Idempotency-Key": f"{prefix}-{index}"},
                json={"items": [{"sku_id": WARM_SKU, "qty": 1, "preferred_node_id": "W1"}]},
            )
            if response.status_code != 201:
                raise RuntimeError(f"Warm-up request {index} returned {response.status_code}: {response.text}")
    # Discard warm-up state so the measured inventory starts untouched.
    with psycopg.connect(get_settings().database_url) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM reservations WHERE idempotency_key LIKE %s", (prefix + "-%",))
        cur.execute("DELETE FROM idempotency_keys WHERE key LIKE %s", (prefix + "-%",))
        cur.execute("DELETE FROM inventory_shards WHERE sku_id=%s", (WARM_SKU,))
        cur.execute("DELETE FROM inventory_nodes WHERE sku_id=%s", (WARM_SKU,))


async def measure(base_url: str, requests: int, concurrency: int) -> dict:
    semaphore = asyncio.Semaphore(concurrency)
    latencies: list[float] = []
    statuses: list[int] = []
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)

    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=45, limits=limits) as client:
        async def one(index: int) -> None:
            key = f"hot-sku-{uuid.uuid4().hex}-{index}"
            async with semaphore:
                started = time.perf_counter()
                response = await client.post(
                    "/reservations",
                    headers={"Idempotency-Key": key},
                    json={"items": [{"sku_id": HOT_SKU, "qty": 1, "preferred_node_id": "W1"}]},
                )
                latencies.append((time.perf_counter() - started) * 1000)
                statuses.append(response.status_code)
                if response.status_code != 201:
                    raise RuntimeError(f"Measured request {index} returned {response.status_code}: {response.text}")

        started = time.perf_counter()
        await asyncio.gather(*(one(i) for i in range(requests)))
        elapsed = time.perf_counter() - started

    ordered = sorted(latencies)
    def percentile(p: float) -> float:
        return ordered[min(len(ordered)-1, max(0, int((len(ordered)-1)*p + 0.5)))]
    return {
        "seconds": elapsed,
        "throughput": requests / elapsed,
        "p50": percentile(0.50),
        "p95": percentile(0.95),
        "p99": percentile(0.99),
        "http201": statuses.count(201),
        "statuses": statuses,
    }


async def run_config(args, shards: int) -> dict:
    print(f"\n=== Hot SKU benchmark: {shards} shard(s) ===", flush=True)
    reset_and_seed(args.database_url, shards, args.requests, args.seed)
    await warm_up(args.base_url, shards)
    result = await measure(args.base_url, args.requests, args.concurrency)
    audit = check_invariants(args.database_url, require_zero_reserved=False)
    totals = audit["totals"]
    expected = args.requests
    if audit["failed"] or int(totals["total_reserved"]) != expected or int(totals["total_sold"]) != 0:
        raise RuntimeError(
            f"Invariant mismatch for {shards} shards: failed={audit['failed']}, "
            f"reserved={totals['total_reserved']} expected={expected}, sold={totals['total_sold']}"
        )
    if result["http201"] != args.requests or any(code != 201 for code in result["statuses"]):
        raise RuntimeError(f"Non-201 response in {shards}-shard run")
    print(
        f"shards={shards} requests={args.requests} HTTP201={result['http201']} "
        f"elapsed={result['seconds']:.3f}s throughput={result['throughput']:.2f} req/s "
        f"p50={result['p50']:.2f}ms p95={result['p95']:.2f}ms p99={result['p99']:.2f}ms"
    )
    print(f"Inventory verified: reserved={totals['total_reserved']} sold={totals['total_sold']}; "
          f"conservation violations={audit['failed']}")
    return result


async def run(args) -> int:
    low = await run_config(args, args.shards_low)
    high = await run_config(args, args.shards_high)
    speedup = high["throughput"] / low["throughput"]
    gain = (speedup - 1) * 100
    print("\nHOT-SKU COMPARISON")
    print(f"{'Metric':<26}{f'{args.shards_low} shard':>16}{f'{args.shards_high} shards':>18}{'Delta':>14}")
    print("-" * 74)
    print(f"{'Throughput (req/s)':<26}{low['throughput']:>16.2f}{high['throughput']:>18.2f}{(high['throughput']-low['throughput']):>14.2f}")
    print(f"{'Latency p50 (ms)':<26}{low['p50']:>16.2f}{high['p50']:>18.2f}{(high['p50']-low['p50']):>14.2f}")
    print(f"{'Latency p95 (ms)':<26}{low['p95']:>16.2f}{high['p95']:>18.2f}{(high['p95']-low['p95']):>14.2f}")
    print(f"{'Latency p99 (ms)':<26}{low['p99']:>16.2f}{high['p99']:>18.2f}{(high['p99']-low['p99']):>14.2f}")
    print(f"Throughput speedup: {speedup:.3f}x ({gain:+.1f}% gain)")
    passed = high["throughput"] > low["throughput"]
    print("HARD PASS GATE:", "PASS" if passed else "FAIL")
    return 0 if passed else 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/inventory"))
    parser.add_argument("--requests", type=int, default=400)
    parser.add_argument("--concurrency", type=int, default=32)
    parser.add_argument("--shards-low", type=int, default=1)
    parser.add_argument("--shards-high", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if min(args.requests, args.concurrency, args.shards_low, args.shards_high) < 1:
        parser.error("requests, concurrency, and shard counts must be positive")
    if args.shards_low == args.shards_high:
        parser.error("low and high shard counts must differ")
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
