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

The default poll interval is 1 second and can be changed with `EXPIRY_SWEEP_INTERVAL_SECONDS`.

## GitHub Actions cloud verification

`.github/workflows/verify.yml` runs on pushes to `main` and supports manual `workflow_dispatch`. It builds and starts the full Compose stack, waits up to 45 seconds for health, reruns the schema migration to verify idempotency, checks that Nginx reaches both API replicas, reseeds the 1,200-unit fixture, and runs integration tests against the live Nginx service. Container logs are emitted on failure and Compose is always torn down with its volume.

## Mock payment

The internal payment service exposes `GET /health`, `POST /charges`, `GET /charges/{charge_key}`, and `POST /admin/reset`. Deterministic outcomes use `X-Mock-Outcome`: `succeed`, `decline`, `timeout_charged`, or `timeout_uncharged`.

CI also runs `python -m compileall -q app harness tests` before building the runtime stack. The integration suite includes sequential replay, cross-replica in-flight replay, duplicate bursts, key/payload mismatch, terminal error replay, and expired-lease crash recovery.

## Phase boundary

Phase 3 implements reservations, sharded inventory mutation, stock summaries, and auto-expiry. Checkout orchestration and the optimized Branch-and-Bound allocator remain future work. The idempotency engine is reusable by future write endpoints; Phase 5 will integrate it with checkout.

## Stop

```bash
docker compose down
# Destructive: also removes the database volume
docker compose down -v
```
