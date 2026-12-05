# Omnichannel Inventory Reservation and Allocation

## Architecture

PostgreSQL 17 is the durable source of truth. The browser loads the production React + TypeScript single-page application from the frontend container (Nginx on host port 3000). That frontend Nginx serves static assets and reverse-proxies API paths: `/api/` to the backend Nginx load balancer, `/api-replica-1/` to api-1 for a direct health probe, and `/payment-api/` to payment-mock. Backend Nginx (host port 8000) routes requests to two stateless FastAPI replicas; both share PostgreSQL and run the same three database-backed workers. Payment-mock (host port 8001) is an external HTTP dependency, not part of a database transaction.

```text
Browser
   |
Frontend Nginx :3000 (serves built React SPA)
   |                 |                         |
 /api/             /api-replica-1/           /payment-api/
   |                 |                         |
Backend Nginx :8000 api-1 :8000             payment-mock :8001
   |                 |                         ^
   +-------> api-1 / api-2                    |
                |                             |
       +--------+-----------------------------+
       |        |              |
  Expiry Sweeper |       Payment Reconciler
       Saga Crash Recovery (worker loops on both replicas)
                |
           PostgreSQL 17
           (durable state)
```

Each replica runs the **Expiry Sweeper**, **Payment Reconciler**, and **Saga Crash Recovery** loops. Workers claim rows with `FOR UPDATE SKIP LOCKED`; API state is not sticky to a replica. Backend Nginx provides round-robin routing and passive failover. Compose publishes the frontend on 3000, backend Nginx on 8000, payment-mock on 8001, api-1 on 8002, and PostgreSQL on 5432 for the assessment harness. For optional local frontend development, Vite serves on 5173 and uses equivalent proxy paths.


## Four hard cores

### 1. Sharded stock counters: no oversell without a global lock

`inventory_shards` stores independent counters keyed by `(sku_id,node_id,shard_id)`. Warehouse nodes are provisioned with K=8 shards; store nodes use K=1. The table uses fillfactor=70 to leave page space for same-page tuple versions. Its mutable available counter is deliberately absent from all index keys and predicates: the primary key (sku_id,node_id,shard_id) already supports the SKU/node prefix lookup, while dropping the partial available>0 index permits HOT updates when page space is available. The migration drops the legacy index idempotently and reapplies the table reloption. For fully pinned requests, planning queries only the requested `(sku_id,node_id)` pairs and returns available shard IDs. The hot path chooses one ID in Python and performs a single atomic primary-key `UPDATE ... WHERE ... available >= qty RETURNING shard_id` (O(1) index lookup; no random sort or preliminary lock query). If the snapshot is stale or the target cannot satisfy the request, a single `SKIP LOCKED` CTE walks the shard primary-key order and atomically updates one eligible row. Only if that returns no row (fragmentation or all candidates momentarily busy) does the tail lock non-empty shards in strict ascending `shard_id` order and consolidate. SKU/node lines are processed in canonical ascending `(sku_id,node_id)` order. Counter deductions precede insertion of the reservation parent, item rows, and idempotency completion, all within one transaction.

Each shard has a database CHECK enforcing non-negative `available`, `reserved`, and `sold`, plus `available + reserved + sold = initial_sellable`. Safety stock is excluded when sellable shard balances are provisioned as `GREATEST(0, initial_qty - safety_stock)`; it cannot be reserved online. The cross-row provisioning sum is verified by the seeder and invariant harness.

### 2. Payment uncertainty: hold stock until the provider is definitive

Checkout commits `PAYMENT_PENDING` and moves the reservation to `CHECKOUT_LOCKED` before making the payment HTTP call; no database transaction or row lock is held over the network. A definitive success advances the saga and sells the reserved units. A decline returns HTTP 402 and compensates by releasing the hold. A timeout or ambiguous response becomes `PAYMENT_UNKNOWN`, returns HTTP 202, and keeps stock locked. The Payment Reconciler claims due rows with `FOR UPDATE SKIP LOCKED` and queries `GET /charges/{order_id}` using the stable order ID as the charge key; bounded backoff avoids guessing whether the customer was charged.

### 3. Bounded Branch-and-Bound allocation

The allocator filters infeasible candidates, prunes dominated nodes, checks an exact one-shipment solution first, and builds a capacitated set-cover greedy upper bound. A bounded Branch-and-Bound search then minimizes shipment count and breaks ties by total Haversine distance. The default budget is 20 ms or 2,000 expanded nodes. The best feasible incumbent is retained if the budget expires. The explanation is persisted as `allocation_explanation` JSONB and exposed through `GET /orders/{id}/allocation-explanation`, including candidate exclusions, greedy comparison, chosen nodes, and solver statistics. Haversine is straight-line distance, not road routing.

### 4. Mid-saga kill -9 recovery

Order state and lease timestamps are persisted in PostgreSQL. After a process dies, the surviving replica claims expired `PAYMENT_PENDING`, `PAYMENT_SUCCEEDED`, or `ALLOCATING` work with `FOR UPDATE SKIP LOCKED` after the 10-second lease. It reconciles payment uncertainty or resumes the idempotent `finalize_order_allocation` / `compensate_order_decline` transition. Stock movement, order state, allocations, and idempotency completion share transaction boundaries, preventing duplicate selling or leaked holds.

## Data and consistency

| Table | Responsibility |
|---|---|
| `nodes`, `inventory_nodes` | Fulfilment locations, physical opening quantity, protected safety stock |
| `inventory_shards` | Per-shard sellable counters and conservation |
| `reservations`, `reservation_items` | Expiring holds and exact shard ownership |
| `orders`, `order_allocations` | Payment/saga state and confirmed fulfilment split |
| `idempotency_keys` | Request hash, lease, and exact HTTP response replay |

The application uses PostgreSQL READ COMMITTED, explicit row locks, unique constraints, foreign keys, CHECK constraints, parameterized SQL, and canonical lock ordering. A reservation's stock mutation and idempotency completion commit together. Payment remains a saga boundary handled through durable state and reconciliation rather than a distributed transaction.

## Failure modes

| Failure | Handling |
|---|---|
| Concurrent last-unit reservations | Shard row lock + conditional counter update + database conservation CHECK |
| All eligible shards momentarily busy | Wait on one randomized eligible shard; do not lock all shards |
| Quantity fragmented across shards | Ascending shard-ID consolidation tail |
| Payment decline | Idempotent compensation releases reserved units |
| Payment timeout / unknown | HTTP 202; keep `CHECKOUT_LOCKED`; query provider by order ID |
| Duplicate or mismatched idempotency key | Exact replay or HTTP 409 conflict/in-progress response |
| Replica killed mid-saga | Lease expiry and SKIP LOCKED takeover by surviving replica |
| Expired reservation | Expiry worker claims and releases it transactionally |

## Scope cuts and residual risks

- **Single-node PostgreSQL:** one database is the write authority; no HA failover or multi-region write path is implemented.
- **Payment mock:** provider state is in memory and is not durable across payment-mock restarts; production needs a real gateway plus signed webhooks and durable reconciliation.
- **Routing:** Haversine distance is not road distance, traffic, or carrier cost.
- **Solver bound:** a 20 ms / 2,000-node cap may return a feasible, not proven-optimal, solution on extreme graphs.
- **Security and product surface:** authentication/RBAC, tenant isolation, customer UI, and production secrets management are outside this assessment. `ENABLE_TEST_HOOKS` must remain disabled in production.
