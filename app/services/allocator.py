"""Pure bounded shipment-count-first allocation solver plus DB snapshot adapter."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import time
from typing import Any


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2-lat1), math.radians(lon2-lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    a = min(1.0, max(0.0, a))
    return 2 * radius * math.asin(math.sqrt(a))


@dataclass(frozen=True)
class NodeCandidate:
    node_id: str
    node_type: str
    distance_km: float
    sellable: dict[str, int]
    initial_qty: dict[str, int] = field(default_factory=dict)
    safety_stock: dict[str, int] = field(default_factory=dict)
    available_shard_ids: dict[str, list[int]] = field(default_factory=dict)


@dataclass(frozen=True)
class PlannedLine:
    sku_id: str
    node_id: str
    qty: int
    distance_km: float


@dataclass
class AllocationResult:
    lines: list[PlannedLine]
    shipment_count: int
    total_distance_km: float
    explanation: dict


class OutOfStockError(Exception):
    def __init__(self, sku_id: str, qty: int, preferred_node_id: str | None = None):
        self.sku_id, self.qty, self.preferred_node_id = sku_id, qty, preferred_node_id
        super().__init__(f"Insufficient sellable stock for {sku_id}")


def _normalise(demand: dict[str, int]) -> dict[str, int]:
    result = {str(k): int(v) for k, v in demand.items() if int(v) > 0}
    if not result or any(v <= 0 for v in result.values()):
        raise ValueError("Demand must contain positive SKU quantities")
    return result


def solve_naive_greedy(demand: dict[str, int], candidates: list[NodeCandidate]) -> AllocationResult:
    """Nearest node(s) independently for each SKU line (reference baseline)."""
    demand = _normalise(demand)
    remaining = dict(demand)
    lines: list[PlannedLine] = []
    for sku in sorted(demand):
        need = remaining[sku]
        for node in sorted(candidates, key=lambda n: (n.distance_km, n.node_id)):
            take = min(need, max(0, int(node.sellable.get(sku, 0))))
            if take:
                lines.append(PlannedLine(sku, node.node_id, take, float(node.distance_km)))
                need -= take
            if need == 0:
                break
        if need:
            raise OutOfStockError(sku, demand[sku])
    chosen = {line.node_id: line.distance_km for line in lines}
    return AllocationResult(lines, len(chosen), sum(chosen.values()), {})


def solve_allocation(
    demand: dict[str, int], candidates: list[NodeCandidate],
    time_limit_ms: float = 20.0, node_limit: int = 2000,
    pinned_nodes: dict[str, str] | None = None,
    compute_baseline: bool = True,
) -> AllocationResult:
    """Bounded lexicographic set-cover: shipment count first, then distance."""
    t0 = time.perf_counter()
    demand = _normalise(demand)
    pinned_nodes = pinned_nodes or {}
    by_id = {n.node_id: n for n in candidates}
    if len(by_id) != len(candidates):
        raise ValueError("Candidate node_id values must be unique")
    remaining = dict(demand)
    pinned_qty: dict[tuple[str, str], int] = {}
    pinned_ids: set[str] = set()
    for sku, node_id in sorted(pinned_nodes.items()):
        if sku not in remaining:
            continue
        node = by_id.get(node_id)
        qty = remaining[sku]
        if node is None or int(node.sellable.get(sku, 0)) < qty:
            raise OutOfStockError(sku, qty, node_id)
        pinned_qty[(sku, node_id)] = qty
        pinned_ids.add(node_id)
        remaining[sku] = 0
    # Reuse already-pinned shipment nodes for any other SKU stock they hold.
    for sku in sorted(remaining):
        need = remaining[sku]
        for node_id in sorted(pinned_ids, key=lambda n:(by_id[n].distance_km,n)):
            available = max(0, int(by_id[node_id].sellable.get(sku,0)))
            take = min(need, available)
            if take:
                pinned_qty[(sku,node_id)] = pinned_qty.get((sku,node_id),0)+take
                need -= take
            if need == 0:
                break
        remaining[sku] = need
    remaining = {k: v for k, v in remaining.items() if v > 0}
    pinned_dist = sum(by_id[n].distance_km for n in pinned_ids)
    if not remaining:
        lines = [PlannedLine(s, n, q, by_id[n].distance_km)
                 for (s, n), q in sorted(pinned_qty.items())]
        chosen = sorted(pinned_ids)
        explanation = _explanation(demand, candidates, lines, chosen, pinned_dist, 0,
                                   0, time.perf_counter()-t0, time_limit_ms, node_limit,
                                   True, "pinned_only", None, compute_baseline)
        return AllocationResult(lines, len(chosen), pinned_dist, explanation)

    filtered = [n for n in candidates if any(int(n.sellable.get(s, 0)) > 0 for s in remaining)]
    for sku, qty in remaining.items():
        if sum(max(0, int(n.sellable.get(sku, 0))) for n in filtered) < qty:
            raise OutOfStockError(sku, qty, pinned_nodes.get(sku))
    # Keep pinned nodes available to the optimizer: selecting them adds no shipment.
    filtered = [n for n in filtered if n.node_id not in pinned_ids]
    useful = {n.node_id: {s: min(max(0, int(n.sellable.get(s, 0))), q)
                          for s, q in remaining.items()} for n in filtered}
    dominated: set[str] = set()
    for a in filtered:
        ua = useful[a.node_id]
        for b in filtered:
            if a.node_id == b.node_id:
                continue
            ub = useful[b.node_id]
            covers = all(ua[s] <= ub[s] for s in remaining)
            strictly_better = (b.distance_km < a.distance_km or
                               (b.distance_km == a.distance_km and b.node_id < a.node_id) or
                               any(ua[s] < ub[s] for s in remaining))
            if covers and b.distance_km <= a.distance_km and strictly_better:
                dominated.add(a.node_id)
                break
    pruned = [n for n in filtered if n.node_id not in dominated]
    considered = len(filtered)
    # Exact one-node fast path.
    singles = [n for n in pruned if all(n.sellable.get(s, 0) >= q for s, q in remaining.items())]
    strategy = "branch_and_bound"
    proven = False
    nodes_explored = 0
    budget_exhausted = False
    if singles:
        winner = min(singles, key=lambda n: (n.distance_km, n.node_id))
        selected = [winner]
        proven = True
        strategy = "exact_single_node"
    else:
        ordered = sorted(pruned, key=lambda n: (-sum(useful[n.node_id].values()),
                                                 n.distance_km, n.node_id))
        # Greedy feasible incumbent, accounting for pinned nodes as zero incremental cost.
        rem = dict(remaining)
        greedy: list[NodeCandidate] = []
        while any(rem.values()):
            viable = [n for n in ordered if n not in greedy and
                      any(min(rem[s], n.sellable.get(s, 0)) > 0 for s in rem)]
            if not viable:
                raise OutOfStockError(next(s for s,v in rem.items() if v), max(rem.values()))
            pick = min(viable, key=lambda n: (-sum(min(rem[s], n.sellable.get(s, 0)) for s in rem),
                                             n.distance_km, n.node_id))
            greedy.append(pick)
            for s in rem:
                rem[s] = max(0, rem[s] - int(pick.sellable.get(s, 0)))
        best_nodes = list(greedy)
        best_k = len(pinned_ids) + len(best_nodes)
        best_dist = pinned_dist + sum(n.distance_km for n in best_nodes)
        suffix = [[0 for _ in remaining] for _ in range(len(ordered)+1)]
        skus = list(remaining)
        max_unit_cap = [0] * (len(ordered)+1)
        for i in range(len(ordered)-1, -1, -1):
            for j, sku in enumerate(skus):
                suffix[i][j] = suffix[i+1][j] + useful[ordered[i].node_id][sku]
            max_unit_cap[i] = max(max_unit_cap[i+1], sum(useful[ordered[i].node_id].values()))
        def search(idx: int, remd: dict[str, int], chosen: list[NodeCandidate], dist: float):
            nonlocal best_nodes, best_k, best_dist, nodes_explored, budget_exhausted
            if budget_exhausted:
                return
            nodes_explored += 1
            if nodes_explored >= node_limit or (time.perf_counter()-t0)*1000 >= time_limit_ms:
                budget_exhausted = True
                return
            if not any(remd.values()):
                k = len(pinned_ids) + len(chosen)
                total_dist = pinned_dist + dist
                if (k, total_dist, tuple(n.node_id for n in chosen)) < (
                    best_k, best_dist, tuple(n.node_id for n in best_nodes)
                ):
                    best_nodes, best_k, best_dist = list(chosen), k, total_dist
                return
            if idx >= len(ordered):
                return
            for j, sku in enumerate(skus):
                if remd[sku] > suffix[idx][j]:
                    return
            cap = max_unit_cap[idx]
            if cap <= 0:
                return
            lb_extra = max(1, math.ceil(sum(remd.values()) / cap))
            if len(pinned_ids) + len(chosen) + lb_extra > best_k:
                return
            if (len(pinned_ids) + len(chosen) + lb_extra == best_k and
                    pinned_dist + dist >= best_dist):
                return
            node = ordered[idx]
            next_rem = {s: max(0, remd[s] - int(node.sellable.get(s, 0))) for s in skus}
            if next_rem != remd:
                search(idx+1, next_rem, chosen+[node], dist+node.distance_km)
            search(idx+1, remd, chosen, dist)
        search(0, dict(remaining), [], 0.0)
        selected = best_nodes
        proven = not budget_exhausted
    chosen_ids = set(pinned_ids) | {n.node_id for n in selected}
    # Deterministic nearest-first quantity assignment.
    lines = [PlannedLine(s, n, q, by_id[n].distance_km)
             for (s, n), q in sorted(pinned_qty.items())]
    for sku, qty in sorted(remaining.items()):
        need = qty
        for node in sorted(selected, key=lambda n: (n.distance_km, n.node_id)):
            take = min(need, int(node.sellable.get(sku, 0)))
            if take:
                lines.append(PlannedLine(sku, node.node_id, take, node.distance_km))
                need -= take
            if need == 0:
                break
        if need:
            raise RuntimeError("Solver returned an infeasible node set")
    total_dist = sum(by_id[n].distance_km for n in chosen_ids)
    elapsed = (time.perf_counter()-t0)*1000
    explanation = _explanation(demand, candidates, lines, sorted(chosen_ids), total_dist,
                               len(dominated), nodes_explored, elapsed, time_limit_ms,
                               node_limit, proven, strategy, (remaining, selected, dominated, by_id), compute_baseline)
    return AllocationResult(lines, len(chosen_ids), total_dist, explanation)


def _explanation(demand, candidates, lines, chosen_ids, total_dist, dominated, explored,
                 elapsed, time_limit_ms, node_limit, proven, strategy, context, compute_baseline=True):
    chosen_map = {}
    for line in lines:
        chosen_map.setdefault(line.node_id, []).append({"sku_id": line.sku_id, "qty": line.qty})
    by_id = {n.node_id:n for n in candidates}
    farthest = max((by_id[n].distance_km for n in chosen_ids), default=0)
    chosen = []
    for node_id in chosen_ids:
        node = by_id[node_id]
        chosen.append({"node_id":node_id,"node_type":node.node_type,
                       "distance_km":node.distance_km,"items":chosen_map.get(node_id,[]),
                       "reason":("Covers entire order in 1 shipment" if len(chosen_ids)==1 else
                                 f"Minimizes shipment count ({len(chosen_ids)} shipments, {total_dist:.1f} km total)")})
    skipped = []
    for node in sorted(candidates, key=lambda n:(n.distance_km,n.node_id)):
        if node.node_id in chosen_ids or node.distance_km >= farthest or len(skipped) >= 5:
            continue
        reason = "INSUFFICIENT_STOCK"
        detail = "Node lacked sellable stock for the order's SKUs"
        for sku, qty in demand.items():
            sell = int(node.sellable.get(sku,0))
            if node.initial_qty.get(sku,0)>0 and node.safety_stock.get(sku,0)>0 and sell<qty:
                reason = "SAFETY_STOCK_PROTECTED"
                detail = (f"{node.node_id} ({node.distance_km:.1f} km) skipped for {sku}: "
                          f"{node.initial_qty[sku]} total units, {node.safety_stock[sku]} reserved "
                          f"as safety_stock, only {sell} sellable (< {qty} requested)")
                break
            if sell>0:
                reason = "WOULD_SPLIT_SHIPMENT"
                detail = f"Partial stock at {node.node_id} would require an additional shipment"
        if reason != "SAFETY_STOCK_PROTECTED":
            for other in candidates:
                if other.node_id == node.node_id or other.distance_km > node.distance_km:
                    continue
                better = all(min(int(other.sellable.get(s,0)),qty) >=
                             min(int(node.sellable.get(s,0)),qty)
                             for s,qty in demand.items())
                strict = any(min(int(other.sellable.get(s,0)),qty) >
                             min(int(node.sellable.get(s,0)),qty)
                             for s,qty in demand.items())
                if better and strict:
                    reason = "DOMINATED_BY_BETTER_NODE"
                    detail = f"{node.node_id} is dominated by closer/equal node {other.node_id}, which covers at least as much useful stock"
                    break
        skipped.append({"node_id":node.node_id,"distance_km":node.distance_km,
                        "reason":reason,"detail":detail})
    if not compute_baseline:
        baseline_cmp = {"skipped":"Pinned-node request; no alternative allocation baseline computed"}
    else:
        try:
            baseline = solve_naive_greedy(demand, candidates)
            baseline_cmp = {"naive_greedy_shipments":baseline.shipment_count,
                            "naive_greedy_distance_km":baseline.total_distance_km,
                            "shipments_saved":baseline.shipment_count-len(chosen_ids),
                            "distance_delta_km":baseline.total_distance_km-total_dist,
                            "beat_greedy":len(chosen_ids)<baseline.shipment_count}
        except OutOfStockError:
            baseline_cmp = {"naive_greedy_shipments":None,"naive_greedy_distance_km":None,
                            "shipments_saved":None,"distance_delta_km":None,"beat_greedy":False}
    return {"shipment_count":len(chosen_ids),"total_distance_km":total_dist,
            "chosen_nodes":chosen,"skipped_closer_nodes":skipped,
            "baseline_comparison":baseline_cmp,
            "solver_stats":{"strategy":strategy,"candidates_considered":len(candidates),
                "dominated_pruned":dominated,"nodes_explored":explored,
                "elapsed_ms":elapsed,"time_limit_ms":time_limit_ms,
                "node_limit":node_limit,"proven_optimal":proven}}


async def plan_allocation(conn: Any, items: list[Any], customer_lat: float | None,
                          customer_lon: float | None,
                          excluded_nodes: dict[str, set[str]] | None = None) -> dict[str, Any]:
    """Read candidates; fully pinned orders use a narrow, unaggregated shard scan."""
    demand: dict[str, int] = {}
    pinned: dict[str, str] = {}
    for item in items:
        sku = item["sku_id"] if isinstance(item, dict) else item.sku_id
        qty = item["qty"] if isinstance(item, dict) else item.qty
        preferred = item.get("preferred_node_id") if isinstance(item, dict) else getattr(item,"preferred_node_id",None)
        demand[sku] = demand.get(sku,0)+int(qty)
        if preferred:
            pinned[sku] = preferred
    excluded_nodes = excluded_nodes or {}
    fully_pinned = len(pinned) == len(demand)
    grouped: dict[str, dict[str, Any]] = {}
    async with conn.cursor() as cur:
        if fully_pinned:
            pairs = sorted((sku, node) for sku, node in pinned.items())
            predicate = " OR ".join("(inv.sku_id=%s AND inv.node_id=%s)" for _ in pairs)
            params = [value for pair in pairs for value in pair]
            await cur.execute(f"""
                SELECT inv.node_id,n.node_type,n.lat,n.lon,inv.sku_id,inv.initial_qty,
                       inv.safety_stock,sh.shard_id,sh.available
                FROM inventory_nodes inv JOIN nodes n ON n.node_id=inv.node_id
                LEFT JOIN inventory_shards sh ON sh.sku_id=inv.sku_id AND sh.node_id=inv.node_id
                WHERE {predicate}
            """, params)
            rows = await cur.fetchall()
            for node,typ,lat,lon,sku,initial,safety,shard_id,available in rows:
                rec=grouped.setdefault(node,{"node_type":typ,"lat":lat,"lon":lon,
                    "sellable":{},"initial":{},"safety":{},"shards":{}})
                rec["sellable"].setdefault(sku,0)
                rec["initial"][sku]=int(initial)
                rec["safety"][sku]=int(safety)
                if shard_id is not None and int(available)>0:
                    rec["sellable"][sku]+=int(available)
                    rec["shards"].setdefault(sku,[]).append(int(shard_id))
        else:
            await cur.execute("""
                SELECT inv.node_id,n.node_type,n.lat,n.lon,inv.sku_id,inv.initial_qty,
                       inv.safety_stock,COALESCE(SUM(sh.available),0)::INTEGER,
                       COALESCE(array_agg(sh.shard_id) FILTER (WHERE sh.available>0), ARRAY[]::INTEGER[])
                FROM inventory_nodes inv JOIN nodes n ON n.node_id=inv.node_id
                LEFT JOIN inventory_shards sh ON sh.sku_id=inv.sku_id AND sh.node_id=inv.node_id
                WHERE inv.sku_id=ANY(%s)
                GROUP BY inv.node_id,n.node_type,n.lat,n.lon,inv.sku_id,inv.initial_qty,inv.safety_stock
            """, (list(demand),))
            rows = await cur.fetchall()
            for node,typ,lat,lon,sku,initial,safety,available,shard_ids in rows:
                rec=grouped.setdefault(node,{"node_type":typ,"lat":lat,"lon":lon,
                    "sellable":{},"initial":{},"safety":{},"shards":{}})
                rec["sellable"][sku]=int(available)
                rec["initial"][sku]=int(initial)
                rec["safety"][sku]=int(safety)
                rec["shards"][sku]=list(shard_ids or [])
    candidates=[]
    for node,rec in grouped.items():
        dist=haversine_km(customer_lat,customer_lon,rec["lat"],rec["lon"]) if customer_lat is not None else 0.0
        candidates.append(NodeCandidate(node,rec["node_type"],dist,rec["sellable"],
                                        rec["initial"],rec["safety"],rec["shards"]))
    if excluded_nodes:
        candidates=[NodeCandidate(n.node_id,n.node_type,n.distance_km,
                    {s:(0 if n.node_id in excluded_nodes.get(s,set()) else q) for s,q in n.sellable.items()},
                    n.initial_qty,n.safety_stock,n.available_shard_ids) for n in candidates]
    result=solve_allocation(demand,candidates,pinned_nodes=pinned,
                            compute_baseline=not fully_pinned)
    return {"lines":result.lines,"explanation":result.explanation,"candidates":candidates}
