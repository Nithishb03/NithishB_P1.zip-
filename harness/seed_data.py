"""Deterministic inventory fixture generator with a cross-shard invariant check."""

from __future__ import annotations

import argparse
import random
from typing import Any

import psycopg

from app.config import get_settings

HUBS = [
    (37.7749, -122.4194),  # San Francisco
    (34.0522, -118.2437),  # Los Angeles
    (41.8781, -87.6298),  # Chicago
    (32.7767, -96.7970),  # Dallas
    (40.7128, -74.0060),  # New York
]


def build_nodes(rng: random.Random) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for index, (lat, lon) in enumerate(HUBS, start=1):
        nodes.append(
            {"node_id": f"W{index}", "node_type": "WAREHOUSE", "lat": lat, "lon": lon}
        )

    for index in range(1, 201):
        hub_lat, hub_lon = HUBS[(index - 1) % len(HUBS)]
        nodes.append(
            {
                "node_id": f"S{index}",
                "node_type": "STORE",
                "lat": round(hub_lat + rng.uniform(-0.18, 0.18), 6),
                "lon": round(hub_lon + rng.uniform(-0.18, 0.18), 6),
            }
        )
    return nodes


def seed_database(
    *,
    reset: bool,
    warehouse_shards: int,
    store_shards: int,
    seed: int,
) -> None:
    if warehouse_shards < 1 or store_shards < 1:
        raise ValueError("Shard counts must both be at least 1")

    settings = get_settings()
    rng = random.Random(seed)
    nodes = build_nodes(rng)
    warehouses = [node["node_id"] for node in nodes if node["node_type"] == "WAREHOUSE"]
    stores = [node["node_id"] for node in nodes if node["node_type"] == "STORE"]

    inventory_nodes: list[tuple[str, str, int, int]] = []
    inventory_shards: list[tuple[str, str, int, int, int, int, int]] = []

    with psycopg.connect(settings.database_url) as connection:
        with connection.cursor() as cursor:
            if reset:
                cursor.execute(
                    """
                    TRUNCATE TABLE
                        order_allocations,
                        reservation_items,
                        orders,
                        reservations,
                        idempotency_keys,
                        inventory_shards,
                        inventory_nodes,
                        nodes
                    RESTART IDENTITY CASCADE
                    """
                )
            else:
                cursor.execute("SELECT EXISTS (SELECT 1 FROM nodes)")
                if cursor.fetchone()[0]:
                    raise RuntimeError(
                        "Database already contains node data; rerun with --reset "
                        "to avoid stale shard rows."
                    )

            cursor.executemany(
                """
                INSERT INTO nodes (node_id, node_type, lat, lon)
                VALUES (%s, %s, %s, %s)
                """,
                [
                    (n["node_id"], n["node_type"], n["lat"], n["lon"])
                    for n in nodes
                ],
            )

            # Every SKU is available in all five warehouses and fifteen deterministic stores.
            # Each SKU has exactly 24 sellable units: four nodes receive two, sixteen receive one.
            for sku_number in range(1, 51):
                sku_id = f"SKU-{sku_number:03d}"
                selected_stores = rng.sample(stores, 15)
                selected_nodes = warehouses + selected_stores
                two_unit_nodes = set(rng.sample(selected_nodes, 4))

                for node_id in selected_nodes:
                    node_type = "WAREHOUSE" if node_id.startswith("W") else "STORE"
                    safety_stock = rng.randint(1, 3)
                    sellable = 2 if node_id in two_unit_nodes else 1
                    initial_qty = sellable + safety_stock
                    shard_count = (
                        warehouse_shards if node_type == "WAREHOUSE" else store_shards
                    )

                    inventory_nodes.append(
                        (sku_id, node_id, initial_qty, safety_stock)
                    )
                    quotient, remainder = divmod(sellable, shard_count)
                    for shard_id in range(shard_count):
                        shard_sellable = quotient + (1 if shard_id < remainder else 0)
                        inventory_shards.append(
                            (
                                sku_id,
                                node_id,
                                shard_id,
                                shard_sellable,
                                shard_sellable,
                                0,
                                0,
                            )
                        )

            cursor.executemany(
                """
                INSERT INTO inventory_nodes (sku_id, node_id, initial_qty, safety_stock)
                VALUES (%s, %s, %s, %s)
                """,
                inventory_nodes,
            )
            cursor.executemany(
                """
                INSERT INTO inventory_shards
                    (sku_id, node_id, shard_id, initial_sellable, available, reserved, sold)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                inventory_shards,
            )

            cursor.execute(
                """
                SELECT inv.sku_id, inv.node_id,
                       COALESCE(SUM(sh.initial_sellable), 0) AS shard_sellable,
                       GREATEST(0, inv.initial_qty - inv.safety_stock) AS expected_sellable
                FROM inventory_nodes AS inv
                LEFT JOIN inventory_shards AS sh
                  ON sh.sku_id = inv.sku_id AND sh.node_id = inv.node_id
                GROUP BY inv.sku_id, inv.node_id, inv.initial_qty, inv.safety_stock
                HAVING COALESCE(SUM(sh.initial_sellable), 0)
                       <> GREATEST(0, inv.initial_qty - inv.safety_stock)
                ORDER BY inv.sku_id, inv.node_id
                """
            )
            violations = cursor.fetchall()
            if violations:
                sample = violations[:10]
                raise RuntimeError(
                    f"Shard provisioning invariant failed for {len(violations)} "
                    f"SKU/node pairs; sample={sample}"
                )

            cursor.execute(
                """
                SELECT COUNT(*), COALESCE(SUM(initial_sellable), 0)
                FROM inventory_shards
                """
            )
            shard_rows, sellable_total = cursor.fetchone()

    print(
        "Seed complete: "
        f"{len(warehouses)} warehouses, {len(stores)} stores, "
        f"50 SKUs, {len(inventory_nodes)} SKU/node pairs, "
        f"{shard_rows} shard rows, {sellable_total} sellable units."
    )
    print("Verified: SUM(shards.initial_sellable) = GREATEST(0, initial_qty - safety_stock).")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="truncate and recreate seed data")
    parser.add_argument("--warehouse-shards", type=int, default=8)
    parser.add_argument("--store-shards", type=int, default=1)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    seed_database(
        reset=args.reset,
        warehouse_shards=args.warehouse_shards,
        store_shards=args.store_shards,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()
