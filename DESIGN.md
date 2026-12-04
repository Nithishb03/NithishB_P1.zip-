# Omnichannel Inventory Reservation and Allocation

## 1. System overview

The service reserves sellable inventory across warehouses and stores, coordinates payment without holding database locks across network calls, and allocates confirmed orders to fulfilment nodes. PostgreSQL is the only durable authority. API replicas are stateless; all workflow state and worker claims are persisted in PostgreSQL.

```text
 Client / Test Harness
          |
          v
      Nginx :8000
  (round-robin; passive failover)
          |
       +--+--+
       v     v
     api-1  api-2
     FastAPI FastAPI
     |       |
     |       +-- Expiry Sweeper
     |       +-- Payment Reconciler
     |       +-- Saga Recovery
     +---------- Expiry Sweeper
     +---------- Payment Reconciler
     +---------- Saga Recovery
       |     |
       |     +-------------------+
       v                         v
 PostgreSQL 17              payment-mock
 (single source of truth)   (FastAPI; 80% success,
                             15% decline, 5% timeout/unknown; timeout outcomes are split 50/50 between silently charged and uncharged)
```

Both API replicas call payment-mock over HTTP only after committing and releasing database locks. Each replica runs the same worker loops. PostgreSQL row claims using `FOR UPDATE SKIP LOCKED` prevent both replicas from processing the same work item concurrently. Nginx uses passive upstream failure detection (`max_fails=1 fail_timeout=2s`); it does not make API state sticky.

## 2. The four hard cores

### 2.1 Zero oversell across replicas without a global lock

Inventory is split into independently lockable rows in `inventory_shards`, keyed by `(sku_id, node_id, shard_id)`. Warehouses default to eight shards and small stores to one; the count is configuration, not a schema assumption. A reservation first probes a randomized shard order for a fast path, then locks the selected rows in strict ascending `(sku_id, node_id, shard_id)` order whenever a transaction touches multiple rows or lines. Random probing spreads contention; canonical locking prevents cycles between transactions.

Each shard stores its own `initial_sellable`, `available`, `reserved`, and `sold`. Database checks enforce non-negative counters and `available + reserved + sold = initial_sellable` on every committed row. Online stock is provisioned from `GREATEST(0, initial_qty - safety_stock)`; the protected safety quantity is not represented in sellable shard counters and therefore cannot be consumed by online reservations. Provisioning must distribute the node's sellable quantity across shards exactly once; the cross-row sum is a provisioning invariant, not something a row-level CHECK can enforce. Conditional updates and row locks serialize the last-unit race without a global table lock.

### 2.2 Payment unknown is not payment success or failure

A network timeout only means the caller did not receive a definitive answer. The payment service may have charged the customer and lost the response, or may not have charged at all. Treating timeout as decline risks releasing stock after a real charge; treating timeout as success risks confirming an unpaid order.

Checkout therefore persists `PAYMENT_PENDING` and moves the reservation to `CHECKOUT_LOCKED` before calling payment-mock. The database transaction commits and releases all row locks before the HTTP request. A definitive response advances to `PAYMENT_SUCCEEDED` or `PAYMENT_DECLINED`; an ambiguous timeout advances to `PAYMENT_UNKNOWN` while stock remains held. The reconciler queries `GET /charges/{order_id}` (the order ID is the stable charge key), then records the definitive result transactionally. Unknown charges are retried with bounded backoff; they are never guessed.

### 2.3 Set-cover allocation optimization

Allocation considers only nodes with enough eligible sellable stock after safety stock and policy filters. Candidate pruning removes infeasible nodes; dominated-node elimination removes a node when another candidate can cover at least the same demand at no greater cost under the active objective. A one-node feasible solution is accepted immediately. Otherwise, a set-cover greedy solution supplies a valid upper bound, then bounded Branch-and-Bound searches for a better allocation with a 20 ms wall-clock or 2,000-node expansion cap, whichever comes first. The cap protects request latency; the best feasible solution found so far is returned if the search stops early.

The order stores an `allocation_explanation` JSONB audit payload: considered and pruned candidates, safety-stock skips, objective/cost inputs, greedy baseline, search termination reason, explored-node count, and chosen node quantities. Distance uses Haversine as a deterministic approximation, not road routing.

### 2.4 Mid-saga kill -9 crash recovery

Saga progress is durable, not held in process memory. The persisted order state moves through `PAYMENT_PENDING -> PAYMENT_SUCCEEDED / PAYMENT_DECLINED / PAYMENT_UNKNOWN -> ALLOCATING -> CONFIRMED` (with failure transitions where appropriate). Work ownership is represented by `lease_expires_at`; the worker renews the lease while progressing. If a replica dies, its lease expires and the surviving replica claims eligible work using `FOR UPDATE SKIP LOCKED`, re-reads committed state, and resumes an idempotent transition. Payment-unknown recovery uses the payment reconciler; post-payment recovery must complete allocation or enter a compensating/retryable state without releasing stock incorrectly.

## 3. Data model and consistency model

`nodes` describes fulfilment locations. `inventory_nodes` holds physical opening quantity and protected safety stock per SKU/node. `inventory_shards` holds the online sellable counters. `reservations` and `reservation_items` persist expiring stock holds. `orders` persists checkout/payment/saga state; `order_allocations` records the final fulfilment split and distance. `idempotency_keys` stores request identity, in-flight/completed status, and the exact response needed for replay.

The consistency model is PostgreSQL `READ COMMITTED` with explicit row locks, conditional updates, unique constraints, foreign keys, and CHECK constraints. Each state transition and its stock-counter changes commit atomically. The application uses parameterized SQL and canonical lock ordering. This is preferable to PostgreSQL plus Redis: a process killed between writes can leave a dual-write system with a reservation in one store and no matching record in the other. Here, the durable state transition and inventory mutation share one transaction boundary. External payment remains a saga boundary and is resolved through durable state plus reconciliation, not a distributed transaction.

## 4. Failure modes and mitigations

| Failure | Mitigation |
|---|---|
| Concurrent last-unit requests hit api-1 and api-2 | Lock shard rows; conditional decrement; CHECK constraints reject negative or non-conserving commits. |
| Payment decline | Persist decline, then release the checkout hold exactly once in a transaction. |
| Payment timeout / unknown | Keep reservation `CHECKOUT_LOCKED`; reconcile by stable charge key before commit or release. |
| Duplicate in-flight `Idempotency-Key` | Unique key row serializes ownership; replayers wait/re-read and receive the original status and body; reject hash/endpoint mismatch. |
| `kill -9` during or after payment | Persist saga state and lease; another replica claims expired work with `SKIP LOCKED`; reconcile uncertain charges. |
| Shard lock deadlock | Lock all affected rows in ascending `(sku_id, node_id, shard_id)`; retry bounded serialization/deadlock failures. |
| Abandoned cart / expired hold | Expiry worker claims active expired reservations with `SKIP LOCKED` and releases each hold transactionally and idempotently. |

## 5. Deliberate scope cuts and residual risks

- **UI:** API and harness only; operators need HTTP tooling, so there is no end-user browsing experience.
- **Authentication / RBAC:** omitted for a controlled assessment environment; an exposed deployment would lack tenant isolation and authorization.
- **Real payment gateway webhooks:** replaced by a deterministic mock and polling reconciliation; real gateways add signature verification, webhook delivery duplication, and provider-specific reconciliation semantics.
- **Road-network routing:** Haversine distance is used; actual travel time, road restrictions, and carrier costs may produce a different fulfilment choice.
- **Multi-region PostgreSQL replication:** single-region PostgreSQL is authoritative; regional outage and cross-region write availability are not addressed.
- **Cross-row shard provisioning validation:** row CHECK constraints guarantee each shard's local conservation, but the total shard opening balance must be verified by the provisioning transaction/harness against `GREATEST(0, initial_qty - safety_stock)`.
- **Bounded optimizer:** a 20 ms / 2,000-expansion cutoff can return the best feasible result found rather than a global optimum; the explanation payload records this limitation.
