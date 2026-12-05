# Omnichannel Inventory Reservation & Allocation Engine

A distributed, multi-replica inventory reservation and checkout backend designed to demonstrate **concurrency-safe stock management, idempotent APIs, payment-saga recovery, and shipment allocation optimization**.

The service runs two stateless FastAPI replicas behind Nginx. Both replicas use PostgreSQL 17 as the durable source of truth and communicate with a separate payment simulator over HTTP. The system is containerized with Docker Compose and includes integration, performance, invariant, packaging, and chaos-verification harnesses.

> **Project scope:** This repository delivers a backend/API system. It does not include a customer-facing web frontend or production payment gateway.

---

## Contents

- [Highlights](#highlights)
- [System architecture](#system-architecture)
- [Request and checkout flow](#request-and-checkout-flow)
- [Technology stack](#technology-stack)
- [Repository layout](#repository-layout)
- [Prerequisites](#prerequisites)
- [Run locally](#run-locally)
- [Verify the services](#verify-the-services)
- [API overview](#api-overview)
- [Example API usage](#example-api-usage)
- [Tests and engineering harnesses](#tests-and-engineering-harnesses)
- [Latest verified results](#latest-verified-results)
- [Design decisions and limitations](#design-decisions-and-limitations)
- [Submission package](#submission-package)

## Highlights

- **Multi-replica API:** two FastAPI instances behind an Nginx reverse proxy.
- **Sharded inventory counters:** warehouse inventory is split across counter shards to reduce contention on popular SKUs.
- **Oversell protection:** conditional atomic updates, row-level locking, database constraints, and consistent lock ordering protect stock.
- **Reservation lifecycle:** temporary stock holds expire and are released by background workers.
- **Idempotent operations:** reservation and checkout retries can return the original response without duplicating work.
- **Payment saga:** payment is performed outside the database transaction; declines are compensated and ambiguous outcomes remain pending for reconciliation.
- **Crash recovery:** a surviving replica can resume eligible in-progress saga work after another replica stops unexpectedly.
- **Branch-and-Bound allocation:** the allocator minimizes shipment count and then uses Haversine distance as a tie-break objective.
- **Allocation explanations:** the selected fulfilment nodes and solver reasoning are persisted and exposed through an API.
- **Verification tooling:** integration tests, inventory invariant checks, load tests, hot-SKU benchmarks, crash tests, and clean-package checks.

## System architecture

PostgreSQL is the durable source of truth for inventory, reservations, orders, idempotency records, allocations, and saga progress. The API replicas are stateless with respect to durable business state.

```mermaid
flowchart TB
    Client[Client / Test Harness]
    Proxy[Nginx Reverse Proxy :8000]
    API1[FastAPI Replica api-1 :8002]
    API2[FastAPI Replica api-2]
    DB[(PostgreSQL 17 :5432)]
    Pay[Payment Simulator :8001]

    Client --> Proxy
    Proxy --> API1
    Proxy --> API2
    API1 <--> DB
    API2 <--> DB
    API1 -->|HTTP payment request / status query| Pay
    API2 -->|HTTP payment request / status query| Pay
```

### Background workers

Each API replica runs database-backed worker loops:

1. **Expiry Sweeper** — finds expired reservations and releases their held stock.
2. **Payment Reconciler** — checks payment outcomes that were previously ambiguous.
3. **Saga Crash Recovery** — resumes eligible checkout work left incomplete by a process failure.

Workers coordinate through PostgreSQL row claims using `FOR UPDATE SKIP LOCKED`. This allows both replicas to run the worker loops without relying on sticky sessions or in-memory ownership.

### Local service map

| Service | Container / role | Host port | Purpose |
|---|---|---:|---|
| Nginx | `nginx` | `8000` | Client entry point and load balancer |
| FastAPI replica 1 | `api-1` | `8002` | API instance; directly exposed for diagnostics |
| FastAPI replica 2 | `api-2` | Internal | Second API instance behind Nginx |
| Payment simulator | `payment-mock` | `8001` | Simulated charge and payment-status API |
| PostgreSQL | `postgres` | `5432` | Persistent application database |

## Request and checkout flow

### 1. Reservation

1. A client submits one or more SKU/quantity lines to `POST /reservations`.
2. The API checks available inventory and atomically moves units from `available` to `reserved`.
3. The reservation and its item/shard ownership records are committed with the idempotency result.
4. The reservation remains valid until its TTL expires or checkout changes its state.
5. The Expiry Sweeper releases stock for reservations that expire.

### 2. Checkout and payment

1. A client submits a checkout request with an `Idempotency-Key`.
2. The service persists the order and moves the reservation into checkout processing.
3. The payment request is sent to the payment simulator **outside** the PostgreSQL transaction.
4. A definitive payment success continues to allocation and confirmation.
5. A definitive decline triggers compensation and releases the held stock.
6. A timeout or ambiguous result is recorded as `PAYMENT_UNKNOWN`; the API returns `202 Accepted` and stock remains held until reconciliation determines the outcome.

### 3. Allocation and confirmation

1. The allocator filters infeasible fulfilment nodes and prunes dominated candidates.
2. It builds a feasible greedy upper bound and runs a bounded Branch-and-Bound search.
3. The primary objective is to minimize the number of shipments; Haversine straight-line distance breaks ties.
4. The allocation explanation and chosen fulfilment nodes are persisted.
5. The order, inventory counters, allocation records, and idempotency completion are finalized transactionally.

### 4. Replica failure and recovery

Order state and worker lease timestamps are persisted in PostgreSQL. If a replica is terminated during checkout, the other replica can claim eligible work after lease expiry and resume the idempotent finalization, compensation, or payment-reconciliation path.

## Technology stack

| Area | Technology | Role |
|---|---|---|
| Language | Python 3.12 | Backend and harness implementation |
| API framework | FastAPI | HTTP API and request handling |
| ASGI server | Uvicorn | Runs each API replica |
| Validation/configuration | Pydantic, pydantic-settings | Request schemas and application settings |
| Database | PostgreSQL 17 | Durable transactional state |
| Database driver | Psycopg 3 with binary and pool extras | PostgreSQL connectivity and connection pooling |
| Reverse proxy | Nginx | Routes requests across API replicas |
| Payment integration | HTTP payment simulator | Simulates charge and payment-status responses |
| Containers | Docker | Packages application services |
| Local orchestration | Docker Compose | Starts the complete multi-service system |
| Testing | Pytest, pytest-asyncio, HTTPX | Integration and automated verification |
| Optimization | Bounded Branch-and-Bound | Shipment allocation search |

The pinned and bounded Python dependencies are listed in [requirements.txt](requirements.txt). Container images and service wiring are defined in [Dockerfile](Dockerfile) and [docker-compose.yml](docker-compose.yml).

## Repository layout

```text
.
├── app/
│   ├── api/                 # HTTP route handlers
│   ├── services/            # Reservation, checkout, allocation and worker logic
│   ├── config.py            # Application configuration
│   ├── db.py                # Database connectivity
│   ├── entrypoint.py        # Replica startup and worker lifecycle
│   ├── main.py              # FastAPI application
│   └── schemas.py           # Request and response schemas
├── harness/
│   ├── mock_payment/        # Payment simulator
│   ├── seed_data.py         # Deterministic development data
│   ├── eval_allocation.py   # Allocation benchmark
│   ├── benchmark_hot_sku.py # Hot-SKU benchmark
│   ├── check_invariants.py  # Inventory consistency checks
│   ├── load_and_chaos.py    # Load, replay and replica-failure harness
│   └── package_submission.py# Submission archive builder
├── migrations/
│   └── 001_init.sql         # Database schema and constraints
├── nginx/
│   └── nginx.conf           # Reverse-proxy configuration
├── tests/                   # Automated tests
├── .github/workflows/       # CI and submission packaging
├── DESIGN.md                # Detailed design and consistency decisions
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── README.md
```

## Prerequisites

- Docker Engine with the Docker Compose plugin (or Docker Desktop with its Linux container engine).
- Git, to clone the repository.
- `curl` for the command-line examples below (optional; a REST client or browser can also be used).

No local Python installation is required for the standard Docker-based run. The application dependencies are installed inside the API image.

## Run locally

### 1. Clone the repository

```bash
git clone https://github.com/NithishB03/NithishB_P1.zip-.git
cd NithishB_P1.zip-
```

### 2. Build and start all services

```bash
docker compose up --build -d
```

Check the containers:

```bash
docker compose ps
```

Wait until PostgreSQL, the payment simulator, and both API replicas are healthy. Nginx starts after both API replicas pass their health checks.

### 3. Seed deterministic development inventory

For a fresh local database, run:

```bash
docker compose exec api-1 python -m harness.seed_data --reset --warehouse-shards 8 --store-shards 1 --seed 42
```

The deterministic seed creates a development dataset containing 5 warehouses, 200 stores, 50 SKUs, and inventory shard rows.

> **Warning:** `--reset` resets the seeded application data. Use it only when you intend to replace the current local assessment dataset. Do not run it against data you need to keep.

### 4. Open the API documentation

- Swagger UI: [http://localhost:8000/docs](http://localhost:8000/docs)
- OpenAPI schema: [http://localhost:8000/openapi.json](http://localhost:8000/openapi.json)

The API is accessed through Nginx on port `8000`.

### 5. Stop the stack

```bash
docker compose down
```

This stops and removes the containers and network but keeps the named PostgreSQL volume. To also delete the local database volume and all data stored in it, use the following **destructive** command only when that is intended:

```bash
docker compose down -v
```

## Verify the services

Run these checks after the stack has started:

```bash
# Nginx -> load-balanced API health
curl -i http://localhost:8000/health

# Direct health check for api-1
curl -i http://localhost:8002/health

# Payment simulator health
curl -i http://localhost:8001/health
```

To observe Nginx distributing requests across the replicas:

```bash
for i in $(seq 1 10); do
  curl -sSI http://localhost:8000/health | grep -i '^X-Replica-Id:'
done
```

The health response includes the replica identifier and database status. Nginx adds the replica header so that load distribution can be observed.

## API overview

All application routes below are available through `http://localhost:8000`.

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/reservations` | Create an expiring inventory reservation |
| `GET` | `/reservations/{reservation_id}` | Read reservation state and reserved items |
| `POST` | `/checkout` | Start checkout and payment processing |
| `GET` | `/orders/{order_id}` | Read order, payment, saga, and allocation state |
| `GET` | `/orders/{order_id}/allocation-explanation` | Read the persisted allocation explanation |
| `GET` | `/inventory/{sku_id}` | Read inventory counters |
| `GET` | `/health` | Check API and database health |

### Important response behavior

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

Use the returned reservation identifier in the checkout request. The exact checkout request schema is available from Swagger UI at `/docs`; consult that schema rather than guessing fields.

Read inventory:

```bash
curl -i http://localhost:8000/inventory/SKU-001
```

Read a reservation or order:

```bash
curl -i http://localhost:8000/reservations/<reservation_id>
curl -i http://localhost:8000/orders/<order_id>
curl -i http://localhost:8000/orders/<order_id>/allocation-explanation
```

## Tests and engineering harnesses

Run commands from the repository root with the Docker Compose stack running.

### Integration tests

```bash
docker compose exec api-1 pytest -v tests/
```

### Allocation benchmark

```bash
docker compose exec api-1 python -m harness.eval_allocation --orders 250 --seed 42
```

### Inventory invariants

```bash
docker compose exec api-1 python -m harness.check_invariants
docker compose exec api-1 python -m harness.check_invariants --require-zero-reserved
```

The second command enables the additional zero-reserved check, which is useful after a test run has settled and all expected reservations have been resolved.

### Hot-SKU benchmark

Both API replicas should be running. The benchmark exercises direct database transactions and HTTP requests through Nginx:

```bash
docker compose exec api-1 python -m harness.benchmark_hot_sku \
  --base-url http://nginx \
  --database-url postgresql://postgres:postgres@postgres:5432/inventory \
  --requests 400 --concurrency 48 --rounds 3 \
  --shards-low 1 --shards-high 8
```

Use `--enforce-throughput-gate` only on dedicated benchmarking hardware. Shared CI runners can have significant timing variation.

### Load, idempotency replay, and crash recovery

This is a resource-intensive chaos test. Run it only against a disposable local assessment environment:

```bash
python -m pip install httpx "psycopg[binary]" pydantic pydantic-settings
python -m harness.load_and_chaos \
  --base-url http://localhost:8000 \
  --database-url postgresql://postgres:postgres@localhost:5432/inventory \
  --payment-url http://localhost:8001 \
  --total-checkouts 5000 --concurrency 80 --replays 500 \
  --kill-after 1500 \
  --kill-cmd "docker compose kill -s KILL api-1" \
  --settle-timeout 120 --seed 42
```

The chaos harness deliberately terminates an API replica. Do not run it against a shared or production environment.

## Latest verified results

The latest release verification is GitHub Actions [Run #25](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47461292545), executed against release commit `0d1bf21f2e7523f25898f27ea19424de55461abf`.

| Verification area | Result |
|---|---|
| Integration tests | 30 / 30 passed |
| Allocation benchmark | 250 orders; Branch-and-Bound proved optimal in 100% of measured cases |
| Allocation shipment count | Average 4.552 shipments/order for greedy vs. 1.000 for Branch-and-Bound |
| Allocation distance | Average 25.77 km for greedy vs. 44.62 km for Branch-and-Bound; distance is a tie-break after shipment count |
| Branch-and-Bound latency | 2.333 ms average; 5.281 ms p95 |
| Direct PostgreSQL hot-SKU benchmark | K=1: 353.07 txn/s; K=8: 411.42 txn/s (1.165× observed ratio) |
| PostgreSQL HOT updates | 2,378 / 2,433 (97.7%) |
| End-to-end HTTP hot-SKU benchmark | K=1: 170.03 req/s; K=8: 146.36 req/s (0.861× observed ratio) |
| Replica routing | 1,200 successful requests per configuration; requests distributed across both replicas |
| SIGKILL recovery | Surviving replica recovered the order to CONFIRMED and reservation to COMMITTED |
| Checkout chaos test | 4,998 / 5,000 application responses recorded; two transient kill-window drops |
| Idempotency replay | 500 / 500 exact replay matches; order count unchanged by replay |
| Inventory invariants | 6 / 6 checks passed; zero conservation violations |
| Submission packaging | Fresh archive extraction, rebuild, targeted tests, and invariant audit passed |

**Interpretation matters:** the direct PostgreSQL K=8 result was faster in this run, but the end-to-end HTTP K=8 result was slower than K=1. The project reports both layers separately and does not claim that increasing the shard count always improves end-to-end throughput. Benchmark timings are environment-dependent.

The verified workflow artifact is available from [Run #25 artifacts](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47461292545/artifacts/15906868292).

## Design decisions and limitations

- **One PostgreSQL primary:** the current deployment has a single database write authority; PostgreSQL HA failover, read replicas, and multi-region writes are not implemented.
- **Payment simulator:** payment state is held in the mock service's process memory and is not durable across simulator restarts. A production integration needs a real provider, signed webhooks, and durable reconciliation.
- **Test hooks:** the assessment Compose configuration enables test hooks. Set `ENABLE_TEST_HOOKS=false` in any non-test deployment.
- **No customer UI:** the delivered interface is an HTTP API with Swagger documentation.
- **No production authentication or tenant isolation:** authentication, authorization/RBAC, and tenant isolation are outside this assessment scope.
- **Distance model:** allocation uses Haversine straight-line distance, not road routing, live traffic, or carrier pricing.
- **Bounded optimizer:** the solver has a 20 ms / 2,000-node search budget. On unusually large or adversarial candidate graphs, it can return its best feasible solution without proving global optimality.
- **Benchmark variability:** throughput depends on the runtime environment. Direct database and end-to-end HTTP measurements must be interpreted separately.

For the detailed database consistency model, concurrency strategy, saga state transitions, failure handling, and optimization design, see [DESIGN.md](DESIGN.md).

## Submission package

GitHub Actions builds a clean `NithishRamannaGowda_P1.zip` archive with one top-level project directory. The package excludes Git metadata, workflow files, caches, virtual environments, bytecode, and nested zip files. The workflow extracts the archive into a fresh directory, rebuilds the Docker Compose stack, seeds it, runs targeted verification, and uploads the resulting submission artifact.

The latest verified artifact is attached to [GitHub Actions Run #25](https://github.com/NithishB03/NithishB_P1.zip-/actions/runs/47461292545).
