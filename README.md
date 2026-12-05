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
# Add --enforce-throughput-gate only on dedicated benchmarking hardware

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

**Phase 8.2 correctness and performance evidence — Runs #23 and #24** ([run 47389435043](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47389435043), commit `d376d9c6b39395f176501a0ff4b099ed4ad4cd1d`): all workflow gates passed.

- **Integration suite:** 30/30 tests passed across the two FastAPI replicas behind Nginx.
- **Allocation benchmark (250 orders):**
  - Naive greedy: 100.00% split-shipment, 4.552 average shipments/order, 25.77 km average total distance.
  - Branch-and-Bound: 0.00% split-shipment, 1.000 average shipments/order, 44.62 km average total distance; 1.587 ms average / 2.899 ms p95 solver latency; 100% proven optimal.
  - The optimizer reduced split shipments by 100 percentage points. Distance is the tie-break objective after minimizing shipment count, so the lower shipment count does not imply a shorter total distance.
- **Hot-SKU sharding benchmark:** three paired alternating rounds, 400 transactions/requests per configuration per round (1,200 per configuration). The benchmark has two layers: direct PostgreSQL transactions and end-to-end HTTP through Nginx and both FastAPI replicas.

  **PostgreSQL internals optimization (observed consistently):**
  - The mutable partial index on `available` was removed and `inventory_shards` uses `fillfactor=70` to leave room for HOT tuple updates.
  - Across the two same-code CI runs, aggregate HOT updates measured **97.4%–97.7%** (Run #23: 2,378/2,435; Run #24: 2,351/2,413), comfortably above the >50% correctness gate.
  - The sampled update plan used the `pk_inventory_shards` index scan, with roughly **0.2–0.3 ms** update execution and **75 WAL bytes/update** in the recorded Run #23 sample. The benchmark reported zero inventory conservation violations in every measured sub-round.

  **Measured sharding throughput and shared-runner variance:**
  - **Run #23** ([green run 47389435043](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47389435043), application commit `d376d9c`): Layer A K=1 **231.27 txn/s**, K=8 **314.66 txn/s**, **1.361×**.
  - **Run #24** ([run 47460318506](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47460318506), same application commit `d376d9c`): Layer A K=1 **237.94 txn/s**, K=8 **230.38 txn/s**, **0.968×**. Its strict timing comparison failed even though the HOT ratio was 97.4% and the benchmark reported zero conservation violations.
  - These two results demonstrate that the direct-DB K=8/K=1 wall-clock comparison is not stable on the shared 2-vCPU Actions runner. It is therefore **observational in shared CI**, not a correctness blocker. Use `--enforce-throughput-gate` on dedicated benchmarking hardware when a strict K=8 > K=1 performance assertion is appropriate.
  - **Layer B — end-to-end HTTP:** across the two runs, K=1 measured about **123–134 req/s** and K=8 about **92–94 req/s** (K=8/K=1 **0.689×–0.764×**). Each measured configuration returned 1,200/1,200 HTTP 201 responses, with zero conservation violations and an exact 600/600 request split across `api-1` and `api-2`. HTTP throughput is reported, not used as a hard gate.
  - **Engineering interpretation (hypotheses, not isolated measurements):** all eight benchmark shard rows may occupy the same 8 KB heap page, which could contribute to PostgreSQL `BufferContent` LWLock contention; uniform random shard selection can also produce collisions when concurrent workers choose the same shard. The benchmark does not directly measure heap-page placement or lock-wait attribution, so these remain hypotheses to validate with page-level and wait-event instrumentation. On the shared 2-vCPU runner, Nginx, FastAPI/Pydantic, idempotency round trips, container scheduling, and OS context switching can also dominate a roughly 0.3 ms row update (Amdahl's Law). The measured end-to-end regression is shown transparently rather than hidden.

  Both Level 3 deliverables are implemented: the **Allocation Explanation API** (`GET /orders/{order_id}/allocation-explanation`) and **sharded hot-SKU counters with HOT-update optimization and two-layer telemetry**.

- **Chaos and crash recovery:** 5,000 checkout attempts at concurrency 80; api-1 was killed with SIGKILL after 1,500 requests, followed by 500 exact replays. The load recorded 4,999 application responses (500×201, 27×202, 48×402, 4,424×409) and one expected kill-window drop. Replays matched exactly 500/500, and order count remained 575/575. A live mid-saga SIGKILL recovered to order `CONFIRMED` / reservation `COMMITTED`. Final inventory: 1,200 sold / 0 reserved / 1,995 available. All 6/6 invariants passed.
- **Clean-unzip packaging:** the dry run packaged 42 files under the single top-level folder `NithishRamannaGowda_P1/`, with no `.git`, `.github`, caches, virtual environments, bytecode, or nested zip files. Fresh extraction, rebuild, and targeted verification passed, including 10/10 tests.

The workflow artifact for this exact Run #23 is [NithishRamannaGowda_P1-submission](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47389435043/artifacts/15870221463) (artifact ID `15870221463`; SHA-256 `72b06a82776ef94ba9e2f438bd10f20f6c1061c4b771bf50ff0a1639b3be211c`). It expires 2026-12-18. This artifact is the verified Phase 8.2 package; a later documentation-only commit requires its own workflow artifact before it can be called the latest-HEAD artifact.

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
