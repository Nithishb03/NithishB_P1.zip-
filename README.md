# Omnichannel Inventory Reservation and Allocation

A distributed inventory reservation and order-allocation service built around FastAPI and PostgreSQL. PostgreSQL is the source of truth for stock counters, reservations, idempotency records, and checkout saga state.

## Architecture and boot

See [DESIGN.md](DESIGN.md) for the architecture, invariants, data model, failure handling, and scope cuts. The Compose stack contains PostgreSQL 17, payment-mock, two FastAPI replicas, and Nginx.

```bash
docker compose up --build -d
docker compose ps
curl -i http://localhost:8000/health
```

Nginx listens on port 8000. The `X-Replica-Id` response header identifies the selected API replica.

## Seed deterministic inventory

```bash
docker compose exec api-1 python -m harness.seed_data --reset --warehouse-shards 8 --store-shards 1 --seed 42
```

The fixture creates 5 warehouses, 200 stores, 50 SKUs, and exactly 1,200 sellable units. The seeder verifies the aggregate shard invariant.

## Reservation and inventory endpoints

All routes are served through `http://localhost:8000`.

### Create reservation

`POST /reservations` requires a non-blank `Idempotency-Key` header. The PostgreSQL-backed idempotency engine fingerprints the endpoint and canonical JSON request body, then atomically claims the key across both API replicas. The original HTTP status and JSON response are stored and replayed for duplicate requests. Reusing a key with a different endpoint or payload returns `409 IDEMPOTENCY_KEY_REUSE_MISMATCH`. A duplicate arriving while the first request is running waits for completion and replays the result; if the bounded wait expires it receives `409 IDEMPOTENCY_IN_PROGRESS` with `Retry-After: 1`. Missing keys return `400 MISSING_IDEMPOTENCY_KEY`. Terminal business failures such as `409 OUT_OF_STOCK` are also cached and replayed. Expired in-progress leases can be taken over after a replica crash; the reservation table is checked first to avoid executing a domain mutation twice.

```bash
curl -i -X POST http://localhost:8000/reservations \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: cart-001' \
  -d '{
    "items": [{"sku_id": "SKU-001", "qty": 1}],
    "customer_lat": 37.7749,
    "customer_lon": -122.4194,
    "ttl_seconds": 120
  }'
```

Request fields:
- `items`: one or more SKU lines with positive `qty`; optional `preferred_node_id` pins a line to that node.
- `customer_lat` and `customer_lon`: optional coordinate pair used for Haversine distance ranking.
- `ttl_seconds`: optional lifetime from 1 to 300 seconds; defaults to 300.

Returns `201` with reservation ID, `ACTIVE` status, expiry timestamp, and shard-level allocation rows. Insufficient sellable stock returns `409` with `OUT_OF_STOCK`; a missing idempotency key returns `400`.

### Read reservation
- `GET /reservations/{reservation_id}` returns reservation metadata and reserved shard lines, or `404` if missing.

### Read inventory
- `GET /inventory/{sku_id}` summarizes stock across all nodes.
- `GET /inventory/{sku_id}/{node_id}` returns one node's stock breakdown.

The summary includes `initial_qty`, `safety_stock`, `sellable_available`, `available_total`, `reserved`, and `sold`. Safety stock is excluded from reservable stock.

## Background auto-expiry

Both API replicas run the expiry sweeper. It claims due `ACTIVE` reservations with `FOR UPDATE SKIP LOCKED`, restores the associated shard counters in canonical order, and marks reservations `EXPIRED`. It never expires `CHECKOUT_LOCKED`, `COMMITTED`, or already terminal reservations.

The default poll interval is 1 second and can be changed with `EXPIRY_SWEEP_INTERVAL_SECONDS`. Both replicas also run a saga recovery worker every 2 seconds. It claims expired `PAYMENT_PENDING`, `PAYMENT_SUCCEEDED`, and `ALLOCATING` leases with `FOR UPDATE SKIP LOCKED`, commits the lease bump, and then marks pending payments unknown or idempotently finalizes successful payments. The default saga lease is 10 seconds.

## Checkout saga and payment reconciliation

Checkout accepts exactly one of two request modes and requires an `Idempotency-Key`:

- Existing reservation: `{"reservation_id":"<uuid>","amount_cents":5000}`
- Direct checkout: `{"items":[{"sku_id":"SKU-001","qty":1}],"customer_lat":37.7749,"customer_lon":-122.4194,"amount_cents":1000}`

`amount_cents` defaults to 1000. Direct checkout reserves and locks inventory in the same transaction that creates the pending order. Existing reservations are locked and validated before an order is created.

```bash
curl -i -X POST http://localhost:8000/checkout \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: checkout-001' \
  -H 'X-Mock-Outcome: succeed' \
  -d '{"reservation_id":"<reservation-uuid>","amount_cents":5000}'

curl -i http://localhost:8000/orders/<order-uuid>
```

Checkout status codes:

- `201 Created`: payment succeeded and inventory was committed to sold stock.
- `202 Accepted`: payment outcome is unknown; inventory remains locked while both API replicas' reconciler workers query the provider.
- `402 Payment Required`: payment declined; compensation releases the locked reservation back to available stock.
- `409 Conflict`: out of stock, expired/inactive reservation, idempotency mismatch, or a still-running duplicate request.
- `404 Not Found`: referenced reservation or order does not exist.
- `400 Bad Request`: missing idempotency key; malformed mode combinations are rejected with `422`.

`GET /orders/{order_id}` returns order and reservation IDs, current saga status, payment reference, committed allocations (SKU, node, quantity, and Haversine distance), and timestamps. `GET /orders/{order_id}/allocation-explanation` returns the Level 3 solver explanation, selected nodes, skipped closer nodes, baseline comparison, and bounded-search statistics.

The checkout saga commits its initial order/reservation transition before contacting payment-mock. No PostgreSQL transaction or row lock is held during payment HTTP I/O. Unknown outcomes are reconciled using short claim-and-bump transactions with `FOR UPDATE SKIP LOCKED`; the provider call happens after the claim transaction commits. Both replicas run this reconciler and the expiry sweeper.

The deterministic payment test outcomes are forwarded only when `ENABLE_TEST_HOOKS=true`: `succeed`, `decline`, `timeout_charged`, and `timeout_uncharged`. The test-only `X-Test-Crash-After-Payment: true` header sends SIGKILL immediately after the durable `PAYMENT_SUCCEEDED` transition and before allocation starts.

## Allocation solver benchmark\n\nThe allocator uses a bounded Branch-and-Bound set-cover search. Its lexicographic objective minimizes unique shipment nodes first, then total node distance. The solver explanation is persisted with each reservation and copied onto the order at checkout. Run the deterministic omnichannel split-shipment benchmark with:\n\n```bash\npython -m harness.eval_allocation --orders 250 --seed 42\n```\n\nCI runs the same benchmark after the integration suite.\n\n## GitHub Actions cloud verification

`.github/workflows/verify.yml` runs on pushes to `main` and supports manual `workflow_dispatch`. It builds and starts the full Compose stack, waits up to 45 seconds for health, reruns the schema migration to verify idempotency, checks that Nginx reaches both API replicas, reseeds the 1,200-unit fixture, and runs integration tests against the live Nginx service. Container logs are emitted on failure and Compose is always torn down with its volume.

## Mock payment

The internal payment service exposes `GET /health`, `POST /charges`, `GET /charges/{charge_key}`, and `POST /admin/reset`. Deterministic outcomes use `X-Mock-Outcome`: `succeed`, `decline`, `timeout_charged`, or `timeout_uncharged`.

CI also runs `python -m compileall -q app harness tests` before building the runtime stack. The integration suite includes sequential replay, cross-replica in-flight replay, duplicate bursts, key/payload mismatch, terminal error replay, and expired-lease crash recovery.

## Phase boundary

Phase 3 implements reservations, sharded inventory mutation, stock summaries, and auto-expiry. Phase 4 adds cross-replica idempotency. Phase 5 adds the checkout saga, payment-decline compensation, and PAYMENT_UNKNOWN reconciliation. Phase 6 adds the bounded Branch-and-Bound allocator and Level 3 explanation API. Phase 7 adds expired-lease saga recovery, the standalone invariant checker, deterministic SIGKILL testing, and the full load/replay/chaos harness.

## Stop

```bash
docker compose down
# Destructive: also removes the database volume
docker compose down -v
```


## Phase 7 crash recovery and chaos verification

The Postgres and payment-mock services publish host ports `5432` and `8001`. API replica `api-1` is published on host port `8002` for the deterministic crash demonstration. The API replicas intentionally have no automatic restart policy: after `docker compose kill -s KILL api-1`, Nginx routes traffic to `api-2` and the surviving workers recover orphaned saga leases.

Run the standalone invariant checker:

```bash
python -m harness.check_invariants
python -m harness.check_invariants --require-zero-reserved
```

Run the real mid-saga SIGKILL demonstration against `api-1`:

```bash
python -m harness.crash_demo --api1-url http://localhost:8002 --database-url postgresql://postgres:postgres@localhost:5432/inventory --payment-url http://localhost:8001
```

Run the complete 5,000-checkout load, 500 exact idempotency replays, and live replica-kill exercise:

```bash
python -m harness.load_and_chaos --base-url http://localhost:8000 --database-url postgresql://postgres:postgres@localhost:5432/inventory --payment-url http://localhost:8001 --total-checkouts 5000 --concurrency 80 --replays 500 --kill-after 1500 --kill-cmd "docker compose kill -s KILL api-1" --settle-timeout 120 --seed 42
```

The chaos harness resets the deterministic 1,200-sellable-unit seed and payment mock, verifies inventory/ledger invariants, records application outcomes, kills `api-1` once the completion threshold is crossed, replays 500 sampled keys through Nginx, waits for reserved stock and in-flight sagas to drain, and requires a zero-reserved invariant pass. It tolerates transient transport failures around the kill event and reports them separately.

GitHub Actions runs unit and live crash-recovery tests, the allocation benchmark, the direct `api-1` SIGKILL demonstration, and the full host-side 5,000-checkout chaos harness. API replicas have no auto-restart policy so the run can verify that `api-2` alone survives and recovers work.
