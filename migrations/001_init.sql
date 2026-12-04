-- Phase 1 schema foundation. Safe to re-run on a clean or already initialized database.
-- Cross-row shard provisioning totals are verified by the provisioning transaction/harness;
-- PostgreSQL CHECK constraints below enforce each shard's local conservation invariant.

CREATE TABLE IF NOT EXISTS nodes (
    node_id TEXT PRIMARY KEY,
    node_type TEXT NOT NULL CHECK (node_type IN ('WAREHOUSE', 'STORE')),
    lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN -180 AND 180)
);

CREATE TABLE IF NOT EXISTS inventory_nodes (
    sku_id TEXT NOT NULL,
    node_id TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE RESTRICT,
    initial_qty INTEGER NOT NULL CHECK (initial_qty >= 0),
    safety_stock INTEGER NOT NULL CHECK (safety_stock >= 0),
    CONSTRAINT pk_inventory_nodes PRIMARY KEY (sku_id, node_id),
    CONSTRAINT chk_safety_stock_not_above_initial
        CHECK (safety_stock <= initial_qty)
);

CREATE TABLE IF NOT EXISTS inventory_shards (
    sku_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    shard_id INTEGER NOT NULL CHECK (shard_id >= 0),
    initial_sellable INTEGER NOT NULL CHECK (initial_sellable >= 0),
    available INTEGER NOT NULL CHECK (available >= 0),
    reserved INTEGER NOT NULL CHECK (reserved >= 0),
    sold INTEGER NOT NULL CHECK (sold >= 0),
    CONSTRAINT pk_inventory_shards PRIMARY KEY (sku_id, node_id, shard_id),
    CONSTRAINT fk_inventory_shards_node
        FOREIGN KEY (sku_id, node_id)
        REFERENCES inventory_nodes(sku_id, node_id) ON DELETE RESTRICT,
    CONSTRAINT chk_shard_conservation
        CHECK (available + reserved + sold = initial_sellable)
);

CREATE TABLE IF NOT EXISTS reservations (
    id UUID PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (
        status IN ('ACTIVE', 'CHECKOUT_LOCKED', 'COMMITTED', 'EXPIRED', 'RELEASED')
    ),
    expires_at TIMESTAMPTZ NOT NULL,
    customer_lat DOUBLE PRECISION,
    customer_lon DOUBLE PRECISION,
    allocation_explanation JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_reservation_customer_coordinates_pair
        CHECK ((customer_lat IS NULL) = (customer_lon IS NULL)),
    CONSTRAINT chk_reservation_customer_lat
        CHECK (customer_lat IS NULL OR customer_lat BETWEEN -90 AND 90),
    CONSTRAINT chk_reservation_customer_lon
        CHECK (customer_lon IS NULL OR customer_lon BETWEEN -180 AND 180)
);

CREATE TABLE IF NOT EXISTS reservation_items (
    id BIGSERIAL PRIMARY KEY,
    reservation_id UUID NOT NULL
        REFERENCES reservations(id) ON DELETE CASCADE,
    sku_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    shard_id INTEGER NOT NULL,
    qty INTEGER NOT NULL CHECK (qty > 0),
    CONSTRAINT fk_reservation_items_shard
        FOREIGN KEY (sku_id, node_id, shard_id)
        REFERENCES inventory_shards(sku_id, node_id, shard_id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS orders (
    id UUID PRIMARY KEY,
    reservation_id UUID NOT NULL UNIQUE
        REFERENCES reservations(id) ON DELETE RESTRICT,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (
        status IN (
            'PAYMENT_PENDING',
            'PAYMENT_UNKNOWN',
            'PAYMENT_SUCCEEDED',
            'ALLOCATING',
            'CONFIRMED',
            'PAYMENT_DECLINED',
            'FAILED'
        )
    ),
    payment_ref TEXT,
    lease_expires_at TIMESTAMPTZ,
    next_reconcile_at TIMESTAMPTZ,
    reconcile_attempts INTEGER NOT NULL DEFAULT 0 CHECK (reconcile_attempts >= 0),
    allocation_explanation JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS order_allocations (
    id BIGSERIAL PRIMARY KEY,
    order_id UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    sku_id TEXT NOT NULL,
    node_id TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE RESTRICT,
    qty INTEGER NOT NULL CHECK (qty > 0),
    distance_km DOUBLE PRECISION NOT NULL CHECK (distance_km >= 0)
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    key TEXT PRIMARY KEY,
    endpoint TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('IN_PROGRESS', 'COMPLETED')),
    response_status INTEGER CHECK (response_status BETWEEN 100 AND 599),
    response_body JSONB,
    locked_until TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_idempotency_completed_response
        CHECK (
            status <> 'COMPLETED'
            OR (response_status IS NOT NULL AND response_body IS NOT NULL)
        )
);

-- Worker claim indexes: each worker filters by state and due/lease timestamp.
CREATE INDEX IF NOT EXISTS idx_reservations_active_expiry
    ON reservations (expires_at)
    WHERE status = 'ACTIVE';

CREATE INDEX IF NOT EXISTS idx_orders_payment_unknown
    ON orders (next_reconcile_at)
    WHERE status = 'PAYMENT_UNKNOWN';

CREATE INDEX IF NOT EXISTS idx_orders_saga_recovery
    ON orders (lease_expires_at)
    WHERE status IN ('PAYMENT_PENDING', 'PAYMENT_SUCCEEDED', 'ALLOCATING');

-- The primary key already supports (sku_id,node_id) prefix lookups. Do not
-- index the mutable available counter: that would block HOT updates.
DROP INDEX IF EXISTS idx_shards_sku_available;
ALTER TABLE inventory_shards SET (fillfactor = 70);

-- Additional hot-path lookup indexes.
CREATE INDEX IF NOT EXISTS idx_reservation_items_reservation
    ON reservation_items (reservation_id);

CREATE INDEX IF NOT EXISTS idx_order_allocations_order
    ON order_allocations (order_id);

-- Idempotent upgrade for databases initialized before Phase 6.
ALTER TABLE reservations ADD COLUMN IF NOT EXISTS allocation_explanation JSONB;
