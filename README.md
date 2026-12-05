# APTOS P1 — Omnichannel Inventory Reservation & Allocation Engine

A full-stack omnichannel inventory reservation, checkout, and fulfillment allocation platform. It combines a multi-replica FastAPI backend, PostgreSQL 17 sharded stock ledger, Nginx reverse proxy/load balancer, payment simulator, and a React + TypeScript operational dashboard.

## Problem & Capabilities

Concurrent flash-sale checkouts, ambiguous payment gateway timeouts, and naive nearest-node fulfillment create three failure modes: overselling, leaked stock holds, and unnecessary split shipments. APTOS P1 addresses these with:

- **Frontend dashboard (`frontend/`):** React + TypeScript control plane for live inventory inspection, reservation creation/lookup, order tracking, Branch-and-Bound allocation visualization, checkout/idempotency testing, and service health probing.
- **FastAPI multi-replica backend (`app/`):** Stateless `api-1` and `api-2` replicas sharing PostgreSQL 17, protected by canonical request-hashed `Idempotency-Key` semantics (`POST /reservations`, `POST /checkout`).
- **PostgreSQL 17 sharded inventory (`migrations/001_init.sql`):** Per-shard counters (`K=8` warehouse shards, `K=1` store shard) with `fillfactor=70`, HOT-update optimization, `CHECK` conservation constraints, and strict protection of `safety_stock`.
- **Checkout saga & payment reconciliation:** Commits `PAYMENT_PENDING` and `CHECKOUT_LOCKED` before external payment HTTP I/O, compensates declines (`HTTP 402`), and holds stock on `PAYMENT_UNKNOWN` (`HTTP 202`) until background workers resolve status via `GET /charges/{order_id}`.
- **Bounded Branch-and-Bound allocation optimizer:** Minimizes shipment count lexicographically first and breaks ties by total Haversine distance within a `20 ms` / `2,000`-node budget, persisting solver explanations in PostgreSQL JSONB.
- **Crash recovery & background workers:** `expiry_sweeper`, `reconcile_unknown_payments`, and `saga_recovery_loop` run on both API replicas using `FOR UPDATE SKIP LOCKED` and lease timestamps to recover from mid-saga `SIGKILL` failures.

---

## System Architecture

The complete stack runs in Docker Compose: `postgres`, `payment-mock`, `api-1`, `api-2`, `nginx`, and the production `frontend` container. Open the dashboard at `http://localhost:3000`. The frontend container serves the built React + TypeScript single-page app with its own Nginx server; that server proxies API requests to the backend services. For optional local development, Vite runs on `:5173` (and preview on `:4173`) using the proxy rules in `vite.config.ts`:

- `/api/*` → Nginx (`http://localhost:8000`) → round-robin across `api-1` and `api-2`
- `/api-replica-1/*` → `api-1` direct (`http://localhost:8002`) for direct replica health checks
- `/payment-api/*` → `payment-mock` (`http://localhost:8001`) for simulator health and `GET /charges/{order_id}` inspection

```mermaid
flowchart TD
    User["User / Administrator"] --> FE["React + TypeScript Frontend (production :3000 / Vite dev :5173)"]

    FE -->|"/api/* -> :8000"| Nginx["Nginx Reverse Proxy / Load Balancer (:8000)"]
    FE -->|"/api-replica-1/* -> :8002"| API1
    FE -->|"/payment-api/* -> :8001"| Pay["Payment Mock Service (:8001)"]

    Nginx --> API1["FastAPI Replica 1 (api-1 :8000 / host :8002)"]
    Nginx --> API2["FastAPI Replica 2 (api-2 :8000)"]

    API1 -->|"Reservations / Checkout Saga / Allocation Optimizer"| PG["PostgreSQL 17 (:5432)"]
    API2 -->|"Reservations / Checkout Saga / Allocation Optimizer"| PG

    PG --- Data["inventory_nodes, inventory_shards, reservations, orders, order_allocations, idempotency_keys"]

    API1 -.->|"Background Workers (SKIP LOCKED)"| W1["Expiry Sweeper / Payment Reconciler / Saga Recovery"]
    API2 -.->|"Background Workers (SKIP LOCKED)"| W1
    W1 --> PG

    API1 -->|"HTTP POST /charges & GET /charges/{id}"| Pay
    API2 -->|"HTTP POST /charges & GET /charges/{id}"| Pay
```

---

## Frontend Dashboard

Built with React, TypeScript, Vite, Tailwind CSS, Recharts, Lucide React, and Axios in `frontend/`:

- **Overview (`OverviewPage`):** Displays live inventory KPIs (`Available`, `Reserved`, `Sold`) aggregated across `SKU-001`–`SKU-050`, tracked order counts (`Confirmed`, `Declined`), inventory and order status charts, an inline Order UUID tracker, and a 5-service health summary.
- **Inventory (`InventoryPage`):** Provides SKU search, warehouse (`W1`–`W5`) and stock-status filters, custom `(sku_id, node_id)` lookup (`GET /inventory/{sku_id}/{node_id}`), and a per-warehouse breakdown inspector.
- **Reservations (`ReservationsPage`):** Supports creating reservations (`POST /reservations`), looking up reservations by UUID (`GET /reservations/{id}`), filtering by status (`ACTIVE`, `CHECKOUT_LOCKED`, `COMMITTED`, `RELEASED`, `EXPIRED`), live TTL countdowns, and shard-level line inspection.
- **Orders (`OrdersPage`):** Looks up orders via `GET /orders/{order_id}`, filters tracked orders by status or identifier, and displays committed allocations, payment references, reservation status, and timestamps.
- **Allocation (`AllocationPage`):** Integrates `GET /orders/{order_id}/allocation-explanation` to render actual Branch-and-Bound solver statistics (`strategy`, `elapsed_ms`, `nodes_explored`, `PROVEN OPTIMAL` / `INCUMBENT`), Naive Greedy comparison charts, selected node distances, and skipped closer nodes (`SAFETY_STOCK_PROTECTED`, `WOULD_SPLIT_SHIPMENT`).
- **Checkout & Payments (`PaymentsPage`):** Provides a live `POST /checkout` console (Direct or Reservation mode, `X-Mock-Outcome` selector, `Idempotency-Key` replay, automatic `202 PAYMENT_UNKNOWN` polling), a payment/saga status table cross-referenced with `payment-mock`, and an attempt log.
- **System Health (`HealthPage`):** Probes Nginx (`:8000`), `api-1` (`:8002`), `api-2` (via Nginx `X-Replica-Id` round-robin probes), PostgreSQL (from `/health` `database`), and `payment-mock` (`:8001`), charting per-request probe latency and replica distribution.

> Note: Because the backend does not expose global list endpoints (`GET /inventory`, `GET /nodes`, `GET /reservations`, or `GET /orders`), inventory scans query `SKU-001`–`SKU-050` directly and the Orders/Reservations views persist queried/created UUIDs in `localStorage` while fetching live state from PostgreSQL via FastAPI. No dashboard screenshots are currently stored in the repository.

---

## Backend Architecture

See [DESIGN.md](DESIGN.md) for the full design rationale and four hard cores:

1. **Sharded stock counters (`app/services/inventory.py`):** `inventory_shards` stores `K=8` shards per warehouse and `K=1` per store with `fillfactor=70` and no mutable index on `available`, permitting PostgreSQL HOT updates. Reservations attempt a randomized O(1) primary-key update first, fall back to a single `FOR UPDATE SKIP LOCKED` CTE, and consolidate fragmented shards in ascending `(sku_id, node_id, shard_id)` order. Safety stock is excluded from `initial_sellable = GREATEST(0, initial_qty - safety_stock)` and enforced by `CHECK` constraints.
2. **Checkout saga & payment uncertainty (`app/services/saga.py`):** Tx 1 transitions the reservation to `CHECKOUT_LOCKED` and inserts the order as `PAYMENT_PENDING` before calling `payment-mock`. No DB transaction or row lock is held during HTTP I/O. Success advances to `PAYMENT_SUCCEEDED` → `ALLOCATING` → `CONFIRMED`; `402` runs `compensate_order_decline` and releases shards (`RELEASED`); timeouts/5xx transition to `PAYMENT_UNKNOWN` (`HTTP 202`) while keeping stock held.
3. **Cross-replica idempotency (`app/services/idempotency.py`):** `POST /reservations` and `POST /checkout` require `Idempotency-Key`. Canonical SHA-256 request hashes detect mismatched reuse (`409 IDEMPOTENCY_KEY_REUSE_MISMATCH`), completed responses replay identically across replicas, and expired `IN_PROGRESS` leases (`30s`) are safely taken over or recovered from committed domain rows.
4. **Bounded Branch-and-Bound allocator (`app/services/allocator.py`):** Filters infeasible candidates, prunes dominated nodes, checks single-shipment solutions, computes a capacitated greedy upper bound, and runs bounded Branch-and-Bound (`20 ms` / `2,000` nodes) minimizing shipment count first and Haversine distance second.
**Supporting workers & crash recovery (`app/services/workers.py`):** Both `api-1` and `api-2` run `expiry_sweeper` (`1s` interval), `reconcile_unknown_payments` (`1s` interval, exponential backoff querying `GET /charges/{order_id}`), and `saga_recovery_loop` (`2s` interval claiming expired `PAYMENT_PENDING` / `PAYMENT_SUCCEEDED` / `ALLOCATING` leases).

---

## Technology Stack

### Frontend
- **UI & Build:** React `18.3.1`, TypeScript `5.7.2`, Vite `6.0.5`
- **Styling & Icons:** Tailwind CSS `3.4.17`, PostCSS, Autoprefixer, Lucide React `0.468.0`
- **Data & Charts:** Axios `1.7.9`, Recharts `2.15.0`

### Backend
- **API Framework:** FastAPI `0.115.14`, Uvicorn (`uvicorn[standard]==0.34.0`)
- **Database Driver & Config:** Psycopg 3 (`psycopg[binary,pool]>=3.2.0,<4.0.0`), Pydantic (`>=2.9.0,<3.0.0`), Pydantic Settings (`>=2.6.0,<3.0.0`)
- **HTTP Client & Tests:** HTTPX (`>=0.27.0,<1.0.0`), Pytest (`>=8.3.0,<9.0.0`), `pytest-asyncio`
- **Runtime:** Python `3.12-slim` in containers (`Dockerfile`, `harness/mock_payment/Dockerfile`)

### Database
- **Engine:** PostgreSQL 17 (`postgres:17-alpine`, `max_connections=250`)
- **Features Used:** `CHECK` conservation constraints, partial worker indexes (`WHERE status = ...`), `FOR UPDATE SKIP LOCKED`, `fillfactor=70` HOT updates, `JSONB` allocation explanations and idempotency payloads

### Infrastructure
- **Containers & Proxy:** Docker, Docker Compose, Nginx (`nginx:alpine` round-robin upstream with `keepalive 64` and `proxy_next_upstream`)
- **CI:** GitHub Actions (`.github/workflows/verify.yml`)

---

## Repository Structure

```text
.
├── .github/
│   └── workflows/
│       └── verify.yml              # CI build, tests, benchmarks, chaos, and packaging
├── app/
│   ├── api/
│   │   ├── checkout.py             # POST /checkout, GET /orders/{id}, allocation explanation
│   │   ├── inventory.py            # GET /inventory/{sku_id} and /{node_id}
│   │   └── reservations.py         # POST /reservations, GET /reservations/{id}
│   ├── services/
│   │   ├── allocator.py            # Bounded Branch-and-Bound + greedy baseline
│   │   ├── idempotency.py          # Cross-replica SHA-256 request claims & replay
│   │   ├── inventory.py            # Sharded reserve/release and summary queries
│   │   ├── saga.py                 # Checkout saga state machine & compensation
│   │   └── workers.py              # Expiry sweeper, payment reconciler, crash recovery
│   ├── config.py                   # Pydantic environment settings
│   ├── db.py                       # AsyncConnectionPool lifecycle & SELECT 1 health
│   ├── entrypoint.py               # PID-1 supervisor for Uvicorn + SIGKILL test hook
│   ├── main.py                     # FastAPI app, lifespan workers, /health
│   └── schemas.py                  # Strict request/response Pydantic contracts
├── frontend/
│   ├── Dockerfile                 # Multi-stage production build + static Nginx server
│   ├── nginx.conf                 # SPA serving and API reverse-proxy routes
│   ├── src/
│   │   ├── components/             # KpiCard, StateViews, StatusBadge, ToastContainer
│   │   ├── hooks/                  # useDashboardStore context & localStorage ID index
│   │   ├── layouts/                # DashboardLayout (responsive sidebar & top bar)
│   │   ├── pages/                  # Overview, Inventory, Reservations, Orders, Allocation, Payments, Health
│   │   ├── services/               # Centralized Axios API client & health prober
│   │   ├── types/                  # TypeScript API & UI contracts
│   │   ├── utils/                  # Formatters, UUID validation, seeded constants
│   │   ├── App.tsx
│   │   ├── index.css
│   │   ├── main.tsx
│   │   └── vite-env.d.ts
│   ├── .env.example
│   ├── index.html
│   ├── package.json
│   ├── postcss.config.js
│   ├── README.md
│   ├── tailwind.config.js
│   ├── tsconfig.json
│   ├── tsconfig.node.json
│   └── vite.config.ts              # Vite dev/preview proxy to Nginx, api-1, payment-mock
├── harness/
│   ├── mock_payment/
│   │   ├── Dockerfile
│   │   └── server.py               # Deterministic payment simulator (:8001)
│   ├── benchmark_hot_sku.py        # Two-layer K=1 vs K=8 + HOT update benchmark
│   ├── check_invariants.py         # Six-invariant PostgreSQL auditor
│   ├── crash_demo.py               # Live mid-saga SIGKILL demonstration
│   ├── eval_allocation.py          # 250-order split-shipment optimizer benchmark
│   ├── load_and_chaos.py           # 5,000-checkout load + 500 replays + SIGKILL chaos
│   ├── package_submission.py       # Clean single-root submission archive builder
│   └── seed_data.py                # Deterministic 5 warehouses / 200 stores / 50 SKUs seeder
├── migrations/
│   └── 001_init.sql                # Idempotent PostgreSQL 17 schema & reloptions
├── nginx/
│   └── nginx.conf                  # Upstream round-robin & passive failover config
├── tests/
│   ├── conftest.py
│   ├── test_allocator.py
│   ├── test_concurrency_races.py
│   ├── test_crash_recovery.py
│   ├── test_expiry_and_safety.py
│   ├── test_idempotency.py
│   └── test_saga_and_payment.py
├── DESIGN.md
├── Dockerfile
├── docker-compose.yml
├── README.md
└── requirements.txt
```

---

## Installation and Execution

### Prerequisites
- Docker Engine and Docker Compose plugin (`docker compose`)
- Node.js (v18+ / v24 tested) and `npm`
- Python 3.11+ (optional on host for running host-side chaos/invariant harness scripts)

### 1. Clone the repository

```bash
git clone https://github.com/Nithishb03/NithishB_P1.zip-.git
cd NithishB_P1.zip-
```

### 2. Start the complete application (Docker Compose)

```bash
docker compose up --build -d
docker compose ps
```

Exposed host ports:
- **Frontend dashboard:** `http://localhost:3000`
- **Nginx load balancer:** `http://localhost:8000`
- **Payment simulator (`payment-mock`):** `http://localhost:8001`
- **Direct `api-1`:** `http://localhost:8002`
- **PostgreSQL 17:** `localhost:5432`

> `docker-compose.yml` sets `ENABLE_TEST_HOOKS=true` for the verification harness; set `ENABLE_TEST_HOOKS=false` in any non-test deployment.

### 3. Verify backend health and Swagger docs

```bash
curl -i http://localhost:8000/health
curl -i http://localhost:8002/health
curl -i http://localhost:8001/health
```

Check round-robin balancing across both replicas through Nginx:

```bash
for i in $(seq 1 10); do
  curl -sSI http://localhost:8000/health | grep -i '^X-Replica-Id:'
done
```

Open FastAPI Swagger documentation at `http://localhost:8000/docs`.

### 4. Seed deterministic inventory (5 warehouses, 200 stores, 50 SKUs)

```bash
docker compose exec -T api-1 python -m harness.seed_data --reset --warehouse-shards 8 --store-shards 1 --seed 42
```

### 5. Open the frontend dashboard

The production frontend is built and started by Docker Compose. After `docker compose up --build -d`, open `http://localhost:3000`; no separate frontend command is required. The frontend container serves the compiled SPA and proxies `/api/`, `/api-replica-1/`, and `/payment-api/` to the backend services.

For optional frontend development with Vite and hot reload, run:

Default environment variables in `frontend/.env.example`:
- `VITE_API_BASE_URL=/api` (proxied to `VITE_PROXY_API_TARGET=http://localhost:8000`)
- `VITE_API1_BASE_URL=/api-replica-1` (proxied to `VITE_PROXY_API1_TARGET=http://localhost:8002`)
- `VITE_PAYMENT_BASE_URL=/payment-api` (proxied to `VITE_PROXY_PAYMENT_TARGET=http://localhost:8001`)

Open the Vite development dashboard at `http://localhost:5173`. To serve the production bundle locally via Vite preview:

```bash
cd frontend
npm run build
npm run preview   # serves on http://localhost:4173 with the same API proxies
```

---

## API Reference

All main API routes are served through Nginx at `http://localhost:8000` (and proxied at `/api/*` by Vite). The backend does not expose general collection-listing endpoints (`GET /inventory`, `GET /nodes`, `GET /reservations`, or `GET /orders`); lookups require `sku_id`, `reservation_id`, or `order_id`.

### Main API (`:8000`)

| Method & Path | Purpose | Relevant Statuses |
|---|---|---|
| `GET /health` | API and PostgreSQL (`SELECT 1`) health plus `X-Replica-Id` | `200`, `503` |
| `GET /inventory/{sku_id}` | Aggregate stock counters across all nodes for one SKU | `200` |
| `GET /inventory/{sku_id}/{node_id}` | Stock counters for one SKU at a specific warehouse or store | `200` |
| `POST /reservations` | Create an expiring shard reservation; optional `preferred_node_id` pins a line | `201`, `400` missing key, `409` out of stock / idempotency |
| `GET /reservations/{reservation_id}` | Read reservation status and shard-level items | `200`, `404` |
| `POST /checkout` | Checkout an existing `reservation_id` or reserve `items` directly | `201` confirmed, `202` payment unknown, `402` declined, `409` conflict, `404`, `400` |
| `GET /orders/{order_id}` | Read order/payment/saga status and committed allocations | `200`, `404` |
| `GET /orders/{order_id}/allocation-explanation` | Read persisted Branch-and-Bound allocation explanation | `200`, `404` |

### Payment Simulator (`:8001`)

| Method & Path | Purpose | Relevant Statuses |
|---|---|---|
| `GET /health` | Payment mock liveness check | `200` |
| `POST /charges` | Idempotent simulated charge (`X-Mock-Outcome`: `succeed`, `decline`, `timeout_charged`, `timeout_uncharged`) | `200`, `402`, `504` |
| `GET /charges/{charge_key}` | Read current charge record (`SUCCEEDED`, `DECLINED`, `NOT_FOUND`) | `200` |
| `POST /admin/reset` | Clear in-memory mock charge store | `200` |

**Idempotency:** `POST /reservations` and `POST /checkout` require a non-empty `Idempotency-Key` header. Same key + same endpoint and canonical JSON body replays the original HTTP status and body; reusing a key with a different request returns `409 IDEMPOTENCY_KEY_REUSE_MISMATCH`; concurrent in-flight retries return `409 IDEMPOTENCY_IN_PROGRESS`.

| Situation | Expected behavior |
|---|---|
| Reservation or checkout succeeds | `201 Created` |
| Payment outcome is ambiguous | `202 Accepted`; stock remains held pending reconciliation |
| Payment is definitively declined | `402 Payment Required`; compensation releases the hold |
| Stock or request conflicts | `409 Conflict` |
| Required resource is not found | `404 Not Found` |
| Health check cannot reach the database | `503 Service Unavailable` |

**Idempotency requirement:** reservation and checkout requests require a non-empty `Idempotency-Key` header. Repeating the same request with the same key returns the original response. Reusing a key for a different request, or retrying while the original operation is still in progress, returns a conflict.

## Example API usage

Create a reservation:

```bash
curl -i -X POST http://localhost:8000/reservations \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-reservation-001' \
  -d '{
    "items": [
      {"sku_id": "SKU-001", "qty": 1}
    ],
    "ttl_seconds": 120
  }'
```

---

## Testing and Verification

### Frontend Checks (`frontend/`)

```bash
cd frontend
npm run typecheck   # tsc --noEmit
npm run build       # tsc -b && vite build
```

### Backend Integration Tests

Run from repository root with the Compose stack running:

```bash
docker compose exec -T -e BASE_URL=http://nginx api-1 pytest -v tests/
```

### Allocation, Hot-SKU, Invariants, and Chaos Harness

```bash
# 250-order split-shipment optimizer benchmark
docker compose exec -T api-1 python -m harness.eval_allocation --orders 250 --seed 42

# Level 3 hot-SKU sharding comparison (both replicas must be alive)
docker compose exec -T api-1 python -m harness.benchmark_hot_sku \
  --base-url http://nginx \
  --database-url postgresql://postgres:postgres@postgres:5432/inventory \
  --requests 400 --concurrency 48 --rounds 3 --shards-low 1 --shards-high 8
# Add --enforce-throughput-gate only on dedicated benchmarking hardware

# Standalone six-invariant verifier (sixth check skipped unless flag supplied)
docker compose exec -T api-1 python -m harness.check_invariants
docker compose exec -T api-1 python -m harness.check_invariants --require-zero-reserved

# Host-side live SIGKILL demo + 5,000-checkout chaos test
python -m pip install httpx "psycopg[binary]" pydantic pydantic-settings
python -m harness.crash_demo --api1-url http://localhost:8002 \
  --database-url postgresql://postgres:postgres@localhost:5432/inventory \
  --payment-url http://localhost:8001 --settle-timeout 45

python -m harness.load_and_chaos --base-url http://localhost:8000 \
  --database-url postgresql://postgres:postgres@localhost:5432/inventory \
  --payment-url http://localhost:8001 --total-checkouts 5000 \
  --concurrency 80 --replays 500 --kill-after 1500 \
  --kill-cmd "docker compose kill -s KILL api-1" --settle-timeout 120 --seed 42
```

---

## Measured Results & Verification Status

### 1. CI benchmark baseline — Run #34; latest verification — Run #42

Benchmark measurements below were recorded in [Run #34](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47489907903) (5 December 2026). The latest full submission verification is [Run #42](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47492756302), which passed after the final reservation-TTL and inventory deadlock fixes. These benchmark measurements come from the shared GitHub Actions runner; throughput values are observational and should not be treated as dedicated-hardware performance guarantees.

- **Integration suite:** `31/31` tests passed across the two FastAPI replicas behind Nginx.
- **Allocation benchmark (250 orders, seed 42):**
  - Naive greedy: `100.00%` split-shipment, `4.552` average shipments/order, `25.77 km` average total distance.
  - Branch-and-Bound: `0.00%` split-shipment, `1.000` average shipments/order, `44.62 km` average total distance; `1.696 ms` average / `3.377 ms` p95 solver latency; `100.00%` proven optimal. The hard pass gate passed.
- **Hot-SKU benchmark (3 paired rounds × 400 transactions per configuration):**
  - Database layer aggregate: K=1 `219.91 txn/s`; K=8 `288.50 txn/s`.
  - HTTP layer aggregate: K=1 `127.17 req/s`; K=8 `93.50 req/s`; all `1,200/1,200` requests returned HTTP `201` for each configuration across the three rounds.
  - Aggregate HOT updates: `2,362/2,426 = 97.4%`, above the `>50%` correctness gate. All reported hot-SKU invariant audits had zero violations. Shared-runner timing is telemetry, not a throughput gate.
- **5,000-checkout chaos and recovery:** `4,999/5,000` application responses were recorded during the live `api-1` SIGKILL test (`494×201`, `28×202`, `45×402`, `4,432×409`); one request dropped during the kill window and there were zero unexpected non-application errors. The surviving replica remained alive. Exact idempotency replays passed `500/500` with the order count unchanged (`567/567`). Recovery settled with `0` reserved/in-flight operations, final stock of `1,200` sold / `0` reserved / `1,995` available, and `6/6` invariants passed.
- **Clean-unzip packaging:** Run #34's fresh-unzip targeted suite passed `10/10` tests. The latest Run #42 also completed clean archive extraction/audit and fresh-unzip Docker build/smoke tests; its [NithishRamannaGowda_P1-submission artifact](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47492756302/artifacts/15920952848) (artifact ID `15920952848`) is `144,963` bytes with SHA-256 `11e11b6e0627fade6680e2cabf9c7d5f2926c8e7fca462fb9d59b90ac7722c8f`.

### 2. Local Full-Stack Verification Summary

- **Backend integration tests (`docker compose exec -T -e BASE_URL=http://nginx api-1 pytest -v tests/`):** `30/30` passed locally on the running Docker Compose stack.
- **Frontend build & typecheck (`frontend/`):** `npm run typecheck` (`0` errors) and `npm run build` (`dist/` bundle built) passed.
- **Frontend dev server & proxy connectivity (`http://localhost:5173`):** Vite dev server and proxy endpoints (`/`, `/api/health`, `/api-replica-1/health`, `/payment-api/health`, `/api/inventory/SKU-001`, `/api/orders/{id}`, `/api/reservations/{id}`, `/api/orders/{id}/allocation-explanation`, `/payment-api/charges/{id}`) verified returning HTTP `200` against the live Docker stack. Automated browser UI clicks were not executed in headless/DevTools Chrome because remote debugging (`DevToolsActivePort`) was not enabled on the host browser.

---

## Known Limits

- **No collection listing APIs:** Inventory, nodes, reservations, and orders are queried by identifier rather than paginated list endpoints.
- **Single-node PostgreSQL ceiling:** The Compose deployment has one PostgreSQL primary and no HA failover or read scaling.
- **Distance approximation:** Allocation uses Haversine straight-line distance, not road routing, live traffic, or carrier cost.
- **Test hooks:** Compose enables `ENABLE_TEST_HOOKS` for crash/latency test scenarios; production must set it to `false`.
- **Payment mock:** Payment outcomes live in process memory and are lost if the mock restarts.
- **Solver budget:** On unusually large or adversarial candidate graphs, the `20 ms` / `2,000`-node cap can return the best feasible incumbent without proving global optimality.
- Authentication/RBAC, tenant isolation, production gateway webhooks, and a customer-facing storefront are not included.

## What I Would Do Next With Another Week

1. Add paginated list/search endpoints (`GET /inventory`, `GET /orders`, `GET /reservations`) and optional backend CORS configuration for standalone frontend hosting.
2. Add a transactional outbox and Kafka-compatible event stream for reliable downstream WMS, order, and analytics consumers.
3. Introduce PostgreSQL read replicas for catalog and inventory-summary reads with explicit read-after-write consistency rules.
4. Add OpenTelemetry distributed traces, Prometheus metrics, and dashboards for lock waits, pool saturation, reservation latency, saga age, and reconciliation lag.
5. Implement dynamic hot-SKU detection and online shard-count migration with safe backfill and cutover.
6. Add PostgreSQL streaming replication and Patroni-managed failover, then test recovery objectives under primary loss.

## Submission Package

GitHub Actions creates a clean `NithishRamannaGowda_P1.zip` via `harness/package_submission.py` with one top-level project directory (`NithishRamannaGowda_P1/`), excluding `.git/`, `.github/`, caches, virtual environments, bytecode, and nested zip files. CI extracts it into a fresh directory, rebuilds the Compose stack, seeds it, reruns targeted concurrency/allocator tests and invariant checks, then uploads the verified archive as the `NithishRamannaGowda_P1-submission` workflow artifact.
