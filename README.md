# Omnichannel Inventory Reservation and Allocation

A multi-replica inventory reservation and checkout service built with FastAPI, PostgreSQL 17, Nginx, and a payment simulator. PostgreSQL is the durable source of truth for stock, reservations, idempotency, orders, and saga progress. See [DESIGN.md](DESIGN.md) for the architecture and four hard cores.

## Quick start

Requirements: Docker Engine and the Compose plugin.

```bash
docker compose up --build -d
docker compose ps
curl -i http://localhost:8000/health
```

Check both replicas directly and through Nginx:

```bash
curl -i http://localhost:8002/health                 # api-1
for i in $(seq 1 10); do
  curl -sSI http://localhost:8000/health | grep -i '^X-Replica-Id:'
done
```

Seed deterministic inventory (5 warehouses, 200 stores, 50 SKUs):

```bash
docker compose exec api-1 python -m harness.seed_data --reset --warehouse-shards 8 --store-shards 1 --seed 42
```

Nginx is on port 8000, payment-mock on 8001, direct api-1 on 8002, and PostgreSQL on 5432. The Compose file enables test hooks for the assessment harness; set `ENABLE_TEST_HOOKS=false` in any non-test deployment.

## API reference

All API routes are served through `http://localhost:8000`.

| Method and path | Purpose | Success / relevant statuses |
|---|---|---|
| `POST /reservations` | Create an expiring reservation; optional `preferred_node_id` pins a line | `201`, `400` missing key, `409` out of stock / idempotency conflict |
| `GET /reservations/{id}` | Read reservation and shard-level items | `200`, `404` |
| `POST /checkout` | Checkout an existing reservation or reserve supplied items directly | `201` confirmed, `202` payment unknown, `402` declined, `409` conflict |
| `GET /orders/{id}` | Read order/payment/saga status and allocations | `200`, `404` |
| `GET /orders/{id}/allocation-explanation` | Read persisted Level 3 allocation explanation | `200`, `404` |
| `GET /inventory/{sku_id}` | Read aggregate stock counters; optional node path filters one node | `200` |
| `GET /health` | API and PostgreSQL health plus replica ID | `200`, `503` |

**Idempotency:** `POST /reservations` and `POST /checkout` require a non-empty `Idempotency-Key` header. Same key + same endpoint/body replays the original status and body. A key reused for a different request, or a retry while the original is still in progress, returns `409`. Checkout returns `202 Accepted` for ambiguous payment and retains the stock hold until reconciliation; it does not treat a timeout as success or decline.

Example reservation:

```bash
curl -i -X POST http://localhost:8000/reservations \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: cart-001' \
  -d '{"items":[{"sku_id":"SKU-001","qty":1}],"ttl_seconds":120}'
```

## Verification and harness commands

Run from the repository root. The harness commands below expect the Compose stack to be running and seeded where applicable.

```bash
# Full integration suite
docker compose exec api-1 pytest -v tests/

# 250-order split-shipment optimizer benchmark
docker compose exec api-1 python -m harness.eval_allocation --orders 250 --seed 42

# Level 3 hot-SKU sharding comparison (both replicas must be alive)
docker compose exec api-1 python -m harness.benchmark_hot_sku \
  --base-url http://nginx \
  --database-url postgresql://postgres:postgres@postgres:5432/inventory \
  --requests 400 --concurrency 48 --rounds 3 --shards-low 1 --shards-high 8

# Standalone six-invariant verifier (sixth check is a skip unless flag supplied)
docker compose exec api-1 python -m harness.check_invariants
docker compose exec api-1 python -m harness.check_invariants --require-zero-reserved

# 5,000 checkouts + 500 exact replays + live api-1 kill -9
python -m pip install httpx "psycopg[binary]" pydantic pydantic-settings
python -m harness.load_and_chaos --base-url http://localhost:8000 \
  --database-url postgresql://postgres:postgres@localhost:5432/inventory \
  --payment-url http://localhost:8001 --total-checkouts 5000 \
  --concurrency 80 --replays 500 --kill-after 1500 \
  --kill-cmd "docker compose kill -s KILL api-1" --settle-timeout 120 --seed 42
```

The hot-SKU benchmark resets its fixture for each shard count, warms the API and connection pools with 20 discarded requests, then measures identical `qty=1` reservations for `SKU-HOT-BENCH` pinned to `W1`. It reports wall time, throughput, p50/p95/p99 latency, and requires all requests to return 201 with exactly the expected reserved quantity and no conservation violations.

## Measured results

Verified in the Phase 7 cloud run:

- **Integration tests:** 27/27 passed.
- **Allocation benchmark:** 250 orders; naive greedy split-shipment rate 100.00% and 4.552 average shipments/order; Branch-and-Bound split-shipment rate 0.00% and 1.000 average shipments/order.
- **Crash/chaos:** 5,000 checkout requests; 500/500 exact idempotency replays; two transient connection drops in the deliberate replica-kill window; zero unexpected errors; 592 orders before and after replay; 1,200 sold, 0 reserved, 1,995 available; all six invariants passed.

**Phase 8 — final green run #14 (GitHub Actions Run `47380568469`):**

- **Hot-SKU test:** 400/400 HTTP 201 reservations for each configuration; both audits reported 0 conservation violations, reserved=400, sold=0.
  - 1 shard: 109.18 req/s; p50 186.76 ms; p95 903.00 ms; p99 1,419.99 ms; elapsed 3.664 s.
  - 8 shards: 112.10 req/s; p50 208.44 ms; p95 725.65 ms; p99 1,073.46 ms; elapsed 3.568 s.
  - 8-shard throughput: **1.027x / +2.7%**. Tail latency improved (p95 by 177.35 ms and p99 by 346.53 ms), while p50 was 21.68 ms higher. This is a measured single-run result on one PostgreSQL host, not a claim of 8x throughput; database/API overhead dominates this 400-request workload.
- **Final 5,000-checkout chaos run:** 4,891 application responses plus 109 expected transient kill-window disconnects; 0 unexpected errors. Responses: 508 HTTP 201, 28 HTTP 202, 51 HTTP 402, and 4,304 HTTP 409. The harness killed api-1 after 1,500 completions; api-2 stayed alive. Load elapsed 64.96 s.
- **Replay/recovery:** 500/500 exact replays; order count stayed 587 before/after replay; recovery settled in 0.01 s. Final inventory: 1,200 sold, 0 reserved, 1,995 available (3,195 initial physical units); all 6 invariants passed.
- **Live SIGKILL demonstration:** api-1 was killed after payment success; api-2 recovered the order to CONFIRMED, reservation COMMITTED, and idempotency COMPLETED (201).
- **Fresh-unzip package:** 42 files, 60,610 bytes; one top-level folder; no `.git/`, `.github/`, caches, venv, bytecode, or nested zip files. Clean extraction rebuilt the stack, seeded it, passed 7 targeted tests, and passed all applicable inventory/ledger invariants. The verified artifact was uploaded successfully.

## Known limits

- **Single-node PostgreSQL ceiling:** the current Compose deployment has one PostgreSQL primary and no HA failover/read scaling.
- **Distance approximation:** allocation uses Haversine straight-line distance, not road routing, live traffic, or carrier cost.
- **Test hooks:** Compose enables `ENABLE_TEST_HOOKS` for crash/latency test scenarios; production must set it to false.
- **Payment mock:** payment outcomes live in process memory and are lost if the mock restarts.
- **Solver budget:** on unusually large or adversarial candidate graphs, the 20 ms / 2,000-node cap can return the best feasible incumbent without proving global optimality.
- Authentication/RBAC, tenant isolation, production gateway webhooks, and a customer UI are not included.

## What I would do next with another week

1. Add a transactional outbox and Kafka-compatible event stream for reliable downstream WMS, order, and analytics consumers.
2. Introduce PostgreSQL read replicas for catalog and inventory-summary reads, with explicit read-after-write consistency rules.
3. Add OpenTelemetry distributed traces, Prometheus metrics, and dashboards for lock waits, pool saturation, reservation latency, saga age, and reconciliation lag.
4. Implement dynamic hot-SKU detection and online shard-count migration with safe backfill and cutover.
5. Add PostgreSQL streaming replication and Patroni-managed failover, then test recovery objectives under primary loss.

## Submission package

GitHub Actions creates a clean `NithishRamannaGowda_P1.zip` with one top-level project directory. The archive excludes `.git/`, `.github/`, caches, virtual environments, bytecode, and nested zip files. CI extracts it into a fresh directory, rebuilds the Compose stack, seeds it, reruns targeted concurrency/allocator tests and invariant checks, then uploads the verified archive as the `NithishRamannaGowda_P1-submission` workflow artifact.
