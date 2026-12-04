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

**Phase 7 baseline verification** (GitHub Actions Run `47378785539`):

- 27/27 integration tests passed.
- Live mid-saga SIGKILL recovery passed.
- 5,000 checkout attempts, 500/500 exact idempotency replays, zero unexpected errors, zero leaked reservations, and all six invariants passed.

**Phase 8.1 latest verification attempt** (GitHub Actions Run `47386684469`, commit `7f71113514fbcea535a0d28002530ae541b924c0`):

- **Integration tests:** 30/30 passed in 18.33 seconds.
- **Allocation benchmark:** 250 orders; naive greedy split-shipment rate 100.00% and 4.552 average shipments/order; Branch-and-Bound split-shipment rate 0.00% and 1.000 average shipments/order; 100% proven optimal.
- **Hot-SKU benchmark:** three alternating paired rounds, 400 requests per round, concurrency 48. Each configuration returned 1,200/1,200 HTTP 201 responses and passed its six applicable inventory checks with zero conservation violations.
  - 1 shard: aggregate 197.38 req/s; median p50/p95/p99 = 179.94 / 724.26 / 960.43 ms.
  - 8 shards: aggregate 148.07 req/s; median p50/p95/p99 = 214.45 / 902.34 / 1,513.37 ms.
  - 8-shard speedup: **0.750x (-25.0%)**. The required strict `throughput_8_shards > throughput_1_shard` gate therefore **failed**.
- The full chaos, fresh-unzip, and artifact-upload stages were skipped after the strict benchmark failure. Do not treat the earlier Phase 8 Run #14 archive as matching the current `main` HEAD.

The first Phase 8 single-sample run (#14) measured a +2.7% 8-shard gain, but the later paired runs did not reproduce it. The result is intentionally reported as unresolved rather than presenting a noisy one-off gain as a performance claim. The current submission is **not yet Phase 8 approved**, and no final verified archive has been produced for the latest `main` commit.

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
