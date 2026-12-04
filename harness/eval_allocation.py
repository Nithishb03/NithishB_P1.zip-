"""Deterministic omnichannel benchmark for shipment-count optimization."""
from __future__ import annotations
import argparse
import random
import statistics
import time
from app.services.allocator import NodeCandidate, solve_allocation, solve_naive_greedy


def build_topology(seed: int):
    rng=random.Random(seed)
    skus=[f"SKU-{i:03d}" for i in range(1,51)]
    nodes=[]
    # Regional warehouses carry broad assortments, but are farther from most customers.
    for wi in range(5):
        stock={sku:rng.randint(18,35) for sku in skus}
        nodes.append(NodeCandidate(f"W{wi+1}","WAREHOUSE",45.0+wi*13,stock,
                                   {s:q+3 for s,q in stock.items()},
                                   {s:3 for s in skus}))
    # Sparse store backrooms: one to three SKUs per store, each with protected safety stock.
    for si in range(200):
        chosen=rng.sample(skus,rng.randint(1,3))
        stock={sku:rng.randint(1,3) for sku in chosen}
        nodes.append(NodeCandidate(f"S{si+1}","STORE",1.0+rng.random()*35,stock,
                                   {s:q+2 for s,q in stock.items()},
                                   {s:2 for s in stock}))
    return skus,nodes


def feasible_orders(orders: int, seed: int, skus, nodes):
    rng=random.Random(seed+991)
    for _ in range(orders):
        lines=rng.randint(2,5)
        chosen=rng.sample(skus,lines)
        demand={sku:rng.randint(1,3) for sku in chosen}
        # The warehouses provide a guaranteed feasible stock envelope.
        yield demand


def evaluate(orders: int, seed: int):
    skus,nodes=build_topology(seed)
    naive=[]; optimized=[]; latencies=[]; proven=0
    for demand in feasible_orders(orders,seed,skus,nodes):
        base=solve_naive_greedy(demand,nodes)
        start=time.perf_counter()
        result=solve_allocation(demand,nodes,time_limit_ms=20,node_limit=2000)
        latencies.append((time.perf_counter()-start)*1000)
        naive.append(base); optimized.append(result)
        proven += bool(result.explanation["solver_stats"]["proven_optimal"])
        # Every planned unit is sellable and safety stock remains untouched.
        for line in result.lines:
            node=next(n for n in nodes if n.node_id==line.node_id)
            assert line.qty <= node.sellable[line.sku_id]
            assert node.initial_qty[line.sku_id]-line.qty >= node.safety_stock[line.sku_id]
        for sku,qty in demand.items():
            assert sum(x.qty for x in result.lines if x.sku_id==sku)==qty
    n_split=sum(x.shipment_count>1 for x in naive)/orders*100
    b_split=sum(x.shipment_count>1 for x in optimized)/orders*100
    n_avg=sum(x.shipment_count for x in naive)/orders
    b_avg=sum(x.shipment_count for x in optimized)/orders
    n_dist=sum(x.total_distance_km for x in naive)/orders
    b_dist=sum(x.total_distance_km for x in optimized)/orders
    reduction=n_split-b_split
    relative=(reduction/n_split*100) if n_split else 0.0
    print(f"Orders evaluated: {orders}")
    print(f"{'Metric':<34}{'Naive Greedy':>18}{'Branch-and-Bound':>22}")
    print("-"*74)
    print(f"{'Split-shipment rate (%)':<34}{n_split:>18.2f}{b_split:>22.2f}")
    print(f"{'Avg shipments / order':<34}{n_avg:>18.3f}{b_avg:>22.3f}")
    print(f"{'Avg total distance (km)':<34}{n_dist:>18.2f}{b_dist:>22.2f}")
    print(f"{'Latency avg / p95 (ms)':<34}{'-':>18}{statistics.mean(latencies):>10.3f} / {sorted(latencies)[int(.95*(len(latencies)-1))]:.3f}")
    print(f"{'Proven optimal (%)':<34}{'-':>18}{proven/orders*100:>21.2f}")
    print(f"Split-shipment reduction: {reduction:.2f} percentage points ({relative:.1f}% relative)")
    passed=b_split<n_split
    print("HARD PASS GATE:", "PASS" if passed else "FAIL")
    return passed


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orders",type=int,default=250)
    parser.add_argument("--seed",type=int,default=42)
    args=parser.parse_args()
    if args.orders<1:
        parser.error("--orders must be positive")
    raise SystemExit(0 if evaluate(args.orders,args.seed) else 1)


if __name__=="__main__":
    main()
