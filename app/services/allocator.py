"""Distance-ranked baseline planner; Phase 6 can replace it behind this contract."""
from __future__ import annotations
import math
from typing import Any

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2-lat1), math.radians(lon2-lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2 * radius * math.asin(math.sqrt(min(1.0, a)))

async def plan_allocation(conn: Any, items: list[Any], customer_lat: float | None,
                          customer_lon: float | None,
                          excluded_nodes: dict[str, set[str]] | None = None) -> list[dict[str, Any]]:
    """Return viable candidate nodes per SKU, nearest first; preferred node is a hard pin."""
    excluded_nodes = excluded_nodes or {}
    plans = []
    async with conn.cursor() as cur:
        for item in items:
            sku = item["sku_id"] if isinstance(item, dict) else item.sku_id
            qty = item["qty"] if isinstance(item, dict) else item.qty
            preferred = item.get("preferred_node_id") if isinstance(item, dict) else getattr(item, "preferred_node_id", None)
            sql = """
                SELECT inv.node_id, n.lat, n.lon, stock.sellable
                FROM inventory_nodes inv
                JOIN nodes n ON n.node_id = inv.node_id
                JOIN (
                    SELECT sku_id, node_id, SUM(available) sellable
                    FROM inventory_shards GROUP BY sku_id, node_id
                ) stock ON stock.sku_id=inv.sku_id AND stock.node_id=inv.node_id
                WHERE inv.sku_id=%s AND stock.sellable >= %s
            """
            params: list[Any] = [sku, qty]
            if preferred:
                sql += " AND inv.node_id=%s"
                params.append(preferred)
            await cur.execute(sql, params)
            candidates = []
            for node, lat, lon, available in await cur.fetchall():
                if node in excluded_nodes.get(sku, set()):
                    continue
                distance = haversine_km(customer_lat, customer_lon, lat, lon) if customer_lat is not None else 0.0
                candidates.append({"node_id": node, "available_qty": int(available), "distance_km": distance})
            candidates.sort(key=lambda x: (x["distance_km"], x["node_id"]))
            plans.append({"sku_id": sku, "qty": qty, "preferred_node_id": preferred, "candidates": candidates})
    return plans
