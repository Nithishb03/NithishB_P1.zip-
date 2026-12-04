from __future__ import annotations
import asyncio
import os
import uuid
import httpx
import pytest
from app.services.allocator import NodeCandidate, solve_allocation

BASE_URL=os.getenv("BASE_URL","http://localhost:8000")


def test_fewest_shipments_worked_example_and_greedy_comparison():
    candidates=[
        NodeCandidate("W1","WAREHOUSE",10,{"A":1,"B":1}),
        NodeCandidate("S7","STORE",5,{"C":1}),
        NodeCandidate("W2","WAREHOUSE",40,{"A":1,"B":1,"C":1}),
    ]
    result=solve_allocation({"A":1,"B":1,"C":1},candidates)
    assert result.shipment_count==1
    assert [n["node_id"] for n in result.explanation["chosen_nodes"]]==["W2"]
    comparison=result.explanation["baseline_comparison"]
    assert comparison["naive_greedy_shipments"]==2
    assert comparison["shipments_saved"]==1
    assert comparison["beat_greedy"] is True
    skipped={x["node_id"]:x["reason"] for x in result.explanation["skipped_closer_nodes"]}
    assert skipped["W1"]=="WOULD_SPLIT_SHIPMENT"
    assert skipped["S7"]=="WOULD_SPLIT_SHIPMENT"


def test_two_shipment_optimum_beats_three_shipment_greedy():
    candidates=[
        NodeCandidate("S1","STORE",1,{"A":1}),
        NodeCandidate("S2","STORE",2,{"B":1}),
        NodeCandidate("S3","STORE",3,{"C":1}),
        NodeCandidate("W1","WAREHOUSE",20,{"A":1,"B":1}),
        NodeCandidate("W2","WAREHOUSE",25,{"C":1}),
    ]
    result=solve_allocation({"A":1,"B":1,"C":1},candidates)
    assert result.shipment_count==2
    assert result.explanation["baseline_comparison"]["naive_greedy_shipments"]==3
    assert result.explanation["solver_stats"]["proven_optimal"] is True


def test_tie_breaks_by_shortest_total_distance():
    single=[
        NodeCandidate("W1","WAREHOUSE",15,{"A":1,"B":1}),
        NodeCandidate("W2","WAREHOUSE",40,{"A":1,"B":1}),
    ]
    assert solve_allocation({"A":1,"B":1},single).explanation["chosen_nodes"][0]["node_id"]=="W1"
    pairs=[
        NodeCandidate("A1","STORE",5,{"A":1}),
        NodeCandidate("B1","STORE",8,{"B":1}),
        NodeCandidate("A2","WAREHOUSE",12,{"A":1}),
        NodeCandidate("B2","WAREHOUSE",13,{"B":1}),
    ]
    result=solve_allocation({"A":1,"B":1},pairs)
    chosen={x["node_id"] for x in result.explanation["chosen_nodes"]}
    assert chosen=={"A1","B1"}


def test_budget_guard_returns_valid_incumbent_and_marks_unproven():
    candidates=[]
    for i in range(30):
        candidates.append(NodeCandidate(f"N{i:02d}","STORE",float(i+1),
            {f"S{j}":(1 if (i+j)%3 else 2) for j in range(8)}))
    demand={f"S{j}":3 for j in range(8)}
    result=solve_allocation(demand,candidates,time_limit_ms=1000,node_limit=5)
    assert result.shipment_count>=1
    for sku,qty in demand.items():
        assert sum(x.qty for x in result.lines if x.sku_id==sku)==qty
    assert result.explanation["solver_stats"]["nodes_explored"]<=5
    assert result.explanation["solver_stats"]["proven_optimal"] is False


@pytest.mark.asyncio
async def test_safety_stock_explanation_live_api(db):
    from tests.conftest import seed_sku
    sku=f"SKU-SAFE-{uuid.uuid4().hex[:8]}"
    s7=f"S7-{uuid.uuid4().hex[:6]}"
    w1=f"W1-{uuid.uuid4().hex[:6]}"
    seed_sku(db,sku,s7,3,2,1)
    seed_sku(db,sku,w1,5,0,1)
    with db.cursor() as cur:
        cur.execute("UPDATE nodes SET lat=37.0,lon=-122.05 WHERE node_id=%s",(s7,))
        cur.execute("UPDATE nodes SET lat=37.0,lon=-122.28 WHERE node_id=%s",(w1,))
    db.commit()
    key=f"alloc-safe-{uuid.uuid4()}"
    async with httpx.AsyncClient(base_url=BASE_URL,timeout=30) as client:
        reservation=await client.post("/reservations",headers={"Idempotency-Key":key},
            json={"items":[{"sku_id":sku,"qty":2}],"customer_lat":37.0,"customer_lon":-122.0})
        assert reservation.status_code==201,reservation.text
        checkout=await client.post("/checkout",headers={"Idempotency-Key":key+"-checkout",
            "X-Mock-Outcome":"succeed"},json={"reservation_id":reservation.json()["reservation_id"]})
        assert checkout.status_code==201,checkout.text
        order_id=checkout.json()["order_id"]
        response=await client.get(f"/orders/{order_id}/allocation-explanation")
    assert response.status_code==200,response.text
    body=response.json()
    assert body["order_status"]=="CONFIRMED"
    exp=body["allocation_explanation"]
    assert {x["node_id"] for x in exp["chosen_nodes"]}=={w1}
    skipped={x["node_id"]:x for x in exp["skipped_closer_nodes"]}
    assert s7 in skipped
    assert skipped[s7]["reason"]=="SAFETY_STOCK_PROTECTED"
