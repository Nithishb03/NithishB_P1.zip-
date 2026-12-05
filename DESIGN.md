# Omnichannel Inventory Reservation and Allocation — Design

## Architecture

PostgreSQL 17 is the durable source of truth. The production React + TypeScript SPA is served by frontend Nginx on :3000. It proxies `/api/` to backend Nginx on :8000, `/api-replica-1/` to api-1 on :8002 for direct health checks, and `/payment-api/` to payment-mock on :8001. Backend Nginx load-balances two stateless FastAPI replicas (api-1 and api-2); both share PostgreSQL and run the expiry, payment-reconciliation, and saga-recovery workers. Payment-mock is an external HTTP dependency, never part of a database transaction. Vite :5173 is for local frontend development only.

```text
Browser -> Frontend Nginx :3000 -> Backend Nginx :8000 -> api-1 / api-2
                 |                     |                    |
                 +-> payment-mock :8001 +----------------> PostgreSQL 17
                       (HTTP dependency)      shared durable state
```

Workers coordinate through database claims using `FOR UPDATE SKIP LOCKED`; no replica-local memory is authoritative. Compose also exposes PostgreSQL :5432 and api-1 :8002 for the assessment harness.

## Four hard cores

### 1. Sharded stock counters: no oversell and protected safety stock

`inventory_shards` stores counters by `(sku_id,node_id,shard_id)`: warehouses use K=8 shards and stores K=1. Sellable stock is provisioned as `GREATEST(0, initial_qty - safety_stock)`, so protected safety stock is never available to online reservations. Database CHECK constraints enforce non-negative available/reserved/sold values and `available + reserved + sold = initial_sellable`.

The table uses `fillfactor=70`; the mutable available counter is excluded from index keys and predicates so updates can use PostgreSQL HOT updates when page space permits. The reservation hot path attempts one conditional primary-key UPDATE. If its selected shard is stale or insufficient, a `SKIP LOCKED` CTE selects another eligible shard; only the fragmentation fallback consolidates shards in ascending shard-ID order. SKU/node lines are processed in canonical order. Counter changes, reservation rows, and idempotency completion commit in one transaction.

### 2. Checkout saga and payment uncertainty

Checkout commits `PAYMENT_PENDING` and `CHECKOUT_LOCKED` before calling the payment provider; it holds no database transaction or row lock over network I/O. A definitive success advances the order and sells the reserved units. A decline returns HTTP 402 and compensates by releasing the hold. A timeout or ambiguous result becomes `PAYMENT_UNKNOWN` (HTTP 202) and keeps stock locked until reconciliation.

The Payment Reconciler claims due rows with `FOR UPDATE SKIP LOCKED`, queries `GET /charges/{order_id}` using the stable order ID, and applies bounded backoff. This avoids treating an unknown payment result as a decline.

### 3. Cross-replica idempotency and allocation

Reservation and checkout requests require an `Idempotency-Key`. A canonical request hash detects mismatched key reuse; completed responses replay exactly across replicas, while in-flight duplicates receive HTTP 409. The idempotency lease is 30 seconds, longer than the 14-second duplicate-wait window, preventing a healthy long-running request from being taken over prematurely.

The allocator removes infeasible and dominated candidates, checks a one-shipment solution, and builds a capacitated greedy upper bound before bounded Branch-and-Bound. It minimizes shipment count first, then total Haversine distance, within 20 ms or 2,000 expanded nodes. If the budget expires, it retains the best feasible incumbent. The persisted `allocation_explanation` JSONB is exposed by `GET /orders/{id}/allocation-explanation`. Haversine is straight-line distance, not road routing.

### 4. Reservation expiry and mid-saga crash recovery

Reservations default to a five-minute TTL. The expiry worker claims due ACTIVE reservations and releases their shard holds transactionally. Order saga leases are separate from idempotency leases: `saga_lease_seconds` is 10 seconds, and the recovery worker polls every 2 seconds. After a replica dies, the surviving replica claims expired `PAYMENT_PENDING`, `PAYMENT_SUCCEEDED`, or `ALLOCATING` work with `FOR UPDATE SKIP LOCKED`, bumps the lease in a short committed transaction, then marks payment unknown or resumes idempotent finalization. This separates recovery ownership from the longer idempotency-request lease.

## Data and consistency

| Data | Responsibility |
|---|---|
| `nodes`, `inventory_nodes`, `inventory_shards` | Fulfilment locations, physical/safety stock, conserved shard counters |
| `reservations`, `reservation_items` | Expiring holds and exact shard ownership |
| `orders`, `order_allocations` | Payment/saga state and confirmed fulfilment split |
| `idempotency_keys` | Request hash, lease, and exact HTTP response replay |

The application uses PostgreSQL READ COMMITTED, explicit row locks, unique constraints, foreign keys, CHECK constraints, parameterized SQL, and canonical lock ordering. Inventory changes and related state transitions share transaction boundaries. Payment is a saga boundary, not a distributed transaction.

## Failure modes

| Failure | Handling |
|---|---|
| Concurrent last-unit reservation | Conditional shard update, row lock, conservation CHECK |
| Hot shard contention / fragmented quantity | `SKIP LOCKED` alternative; ordered consolidation fallback |
| Payment decline | Idempotent compensation releases held stock |
| Payment timeout / unknown | HTTP 202; retain hold and reconcile by order ID |
| Duplicate or mismatched idempotency key | Exact replay or HTTP 409 |
| Replica killed mid-saga | Expired lease and `SKIP LOCKED` takeover |
| Reservation TTL expires | Sweeper releases hold transactionally |

## Scope cuts and residual risks

- **Database availability:** one PostgreSQL primary; no HA failover or multi-region writes.
- **Payment provider:** mock state is in memory and is lost on mock restart; production needs a durable gateway integration, signed webhooks, and reconciliation.
- **Allocation:** Haversine ignores roads, traffic, and carrier cost; the bounded solver may return a feasible incumbent without proving optimality on extreme graphs.
- **Production hardening:** authentication/RBAC, tenant isolation, customer storefront, and production secrets management are outside this assessment. `ENABLE_TEST_HOOKS` must be disabled in production.
