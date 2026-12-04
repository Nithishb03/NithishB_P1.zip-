# Omnichannel Inventory Reservation and Allocation

A distributed inventory reservation and order-allocation service built around FastAPI and PostgreSQL. PostgreSQL is the single source of truth for stock counters, reservations, idempotency records, and checkout saga state.

## Architecture

See [DESIGN.md](DESIGN.md) for the system diagram, invariants, data model, failure handling, and deliberate scope cuts.

The Phase 2 local stack contains five containers:

- PostgreSQL 17 — durable database and schema initialization.
- payment-mock — deterministic, idempotent mock payment provider.
- api-1 and api-2 — identical FastAPI replicas with replica identity headers.
- Nginx — host entry point on port 8000 with upstream failover.

## Prerequisites

- Docker Engine with the Compose plugin.
- Git.

## Boot the stack

From the repository root:

```bash
docker compose up --build -d
docker compose ps
```

Nginx is available at `http://localhost:8000`. PostgreSQL initializes the schema from `migrations/001_init.sql` when its data volume is first created.

## Verify both API replicas

Run the health check more than once. The `X-Replica-Id` response header identifies the replica selected by Nginx:

```bash
curl -i http://localhost:8000/health
curl -i http://localhost:8000/health
```

A healthy response body includes `status: "ok"`, `database: "ok"`, and the selected `replica_id`.

To inspect container health:

```bash
docker compose ps
docker compose logs --tail=100 api-1 api-2 nginx postgres payment-mock
```

## Seed deterministic inventory data

The generator creates five warehouses, 200 stores, 50 SKUs, and sharded inventory. The fixture contains exactly 1,200 sellable units while preserving non-zero safety stock.

```bash
docker compose exec api-1 python -m harness.seed_data --reset --warehouse-shards 8 --store-shards 1 --seed 42
```

The seeder verifies for every SKU/node pair:

```sql
SUM(inventory_shards.initial_sellable)
  = GREATEST(0, inventory_nodes.initial_qty - inventory_nodes.safety_stock)
```

It fails the run if any pair violates the aggregate invariant.

## Mock payment endpoints

The internal payment service is reachable by the API replicas at `http://payment-mock:8001`:

- `GET /health`
- `POST /charges`
- `GET /charges/{charge_key}`
- `POST /admin/reset`

For deterministic integration checks, pass `X-Mock-Outcome: succeed`, `decline`, `timeout_charged`, or `timeout_uncharged`. The timeout cases intentionally wait 3.5 seconds before returning HTTP 504; the API payment client timeout is configured as 1.5 seconds.

## Current phase boundary

Phase 2 supplies infrastructure, service configuration, database connectivity, request/response contracts, payment mock, and deterministic seed data. Reservation, checkout orchestration, inventory mutation, allocation optimization, and background workers are intentionally deferred to later phases.

## Stop the stack

```bash
docker compose down
```

To remove the local database volume as well (destructive):

```bash
docker compose down -v
```
