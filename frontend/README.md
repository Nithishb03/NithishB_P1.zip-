# APTOS P1 — Inventory & Allocation Dashboard

Enterprise dark-themed control plane built with React, TypeScript, Vite, Tailwind CSS, Recharts, Lucide React, and Axios for the APTOS P1 Omnichannel Inventory Reservation & Allocation backend.

## Architecture & CORS Integration

To preserve the verified FastAPI backend and Nginx configuration untouched (zero CORS modifications required), Vite's `server.proxy` and `preview.proxy` in `vite.config.ts` forward browser requests to the running Docker Compose services:

| Browser Path | Upstream Service | Purpose |
|---|---|---|
| `/api/*` | `http://localhost:8000` (Nginx) | Load-balanced API (`api-1` & `api-2`) |
| `/api-replica-1/*` | `http://localhost:8002` (`api-1`) | Direct replica-1 health inspection |
| `/payment-api/*` | `http://localhost:8001` (`payment-mock`) | Payment simulator health & `/charges/{id}` |

## Setup & Running Locally

### 1. Start the Backend Stack (from repository root)

```bash
docker compose up -d
# Optional (if DB has not been seeded or needs fresh sellable inventory):
docker compose exec -T api-1 python -m harness.seed_data --reset --warehouse-shards 8 --store-shards 1 --seed 42
```

### 2. Start the Frontend Dashboard

```bash
cd frontend
cp .env.example .env   # optional; defaults work out of the box
npm install
npm run dev
```

Open `http://localhost:5173`.

### 3. Typecheck & Production Build

```bash
cd frontend
npm run typecheck
npm run build
npm run preview
```

## Implemented Pages & Backend Mapping

1. **Overview (`/`)** — Live inventory KPIs across `SKU-001..SKU-050` (`GET /inventory/{sku_id}`), inventory distribution & tracked order charts, recent tracked orders, and cluster health summary.
2. **Inventory (`/inventory`)** — Searchable SKU table, warehouse filter (`W1`–`W5`), status filtering, custom `(sku_id, node_id)` lookup (`GET /inventory/{sku_id}/{node_id}`), and per-warehouse breakdown panel.
3. **Reservations (`/reservations`)** — Create reservations (`POST /reservations`), look up by UUID (`GET /reservations/{id}`), filter by `ACTIVE` / `CHECKOUT_LOCKED` / `COMMITTED` / `RELEASED` / `EXPIRED`, and inspect shard-level holds.
4. **Orders (`/orders`)** — Look up orders by UUID (`GET /orders/{id}`), search/filter tracked orders, inspect committed allocations, reservation status, and payment charge state.
5. **Allocation Engine (`/allocation`)** — Integrates `GET /orders/{id}/allocation-explanation` to render actual Branch-and-Bound solver metrics, shipment count vs. naive greedy baseline charts, chosen node distances, and skipped closer nodes (`SAFETY_STOCK_PROTECTED`, `WOULD_SPLIT_SHIPMENT`).
6. **Payments & Checkout (`/payments`)** — Interactive `POST /checkout` console (Direct or Reservation mode, `X-Mock-Outcome`, `Idempotency-Key` replay, live `202 PAYMENT_UNKNOWN` reconciliation polling) and charge audit table (`GET /charges/{id}`).
7. **System Health (`/health`)** — Probes Nginx, `api-1`, `api-2` (via Nginx round-robin `X-Replica-Id` inspection), PostgreSQL health, and `payment-mock`, with per-probe latency visualization.

## Known Backend Limitations

- FastAPI does not expose global list endpoints (`GET /inventory`, `GET /nodes`, `GET /reservations`, or `GET /orders`). Inventory scans query `SKU-001..SKU-050`, and Orders/Reservations track UUIDs created or queried in the dashboard (IDs persisted in `localStorage`, always live-fetched from the backend).
- `api-2` is not mapped to a host port in `docker-compose.yml`, so its health is checked via Nginx round-robin `/health` probes.
