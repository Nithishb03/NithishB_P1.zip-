# Omnichannel Inventory Reservation and Allocation

A distributed inventory reservation and order-allocation service built around FastAPI and PostgreSQL. PostgreSQL is the single source of truth for stock counters, reservations, idempotency records, and checkout saga state.

## Architecture

See [DESIGN.md](DESIGN.md) for the system diagram, invariants, data model, failure handling, and deliberate scope cuts.

## Repository layout

- `app/` — API and application services (introduced in a later phase).
- `migrations/` — explicit PostgreSQL schema migrations.
- `tests/` — automated correctness and integration tests.
- `harness/` — seed data, load/chaos scripts, benchmarks, and invariant checks.

## Runbook

### Prerequisites

To be documented with the local development stack in the infrastructure phase.

### Database initialization

Apply `migrations/001_init.sql` to PostgreSQL 17. Shard provisioning must distribute exactly `GREATEST(0, initial_qty - safety_stock)` units across a SKU/node's shards.

### Start services

To be documented when the API and multi-replica Docker stack are introduced.

### Tests

To be documented as the test harness is added.

### Operational recovery

Worker claiming, payment reconciliation, and saga recovery procedures will be documented alongside their implementations.
