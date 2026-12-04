"""Standalone PostgreSQL invariant audit for the omnichannel inventory system."""
from __future__ import annotations
import argparse
import os
import sys
import psycopg

DEFAULT_DATABASE_URL="postgresql://postgres:postgres@localhost:5432/inventory"


def check_invariants(database_url: str | None=None, require_zero_reserved: bool=False) -> dict:
    url=database_url or os.getenv("DATABASE_URL",DEFAULT_DATABASE_URL)
    results=[]
    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            checks=[
                ("1. Cross-shard provisioning", """
                    SELECT inv.sku_id,inv.node_id,
                           COALESCE(SUM(sh.initial_sellable),0) AS actual,
                           GREATEST(0,inv.initial_qty-inv.safety_stock) AS expected
                    FROM inventory_nodes inv LEFT JOIN inventory_shards sh
                      ON sh.sku_id=inv.sku_id AND sh.node_id=inv.node_id
                    GROUP BY inv.sku_id,inv.node_id,inv.initial_qty,inv.safety_stock
                    HAVING COALESCE(SUM(sh.initial_sellable),0)
                           <> GREATEST(0,inv.initial_qty-inv.safety_stock)
                    ORDER BY inv.sku_id,inv.node_id
                """),
                ("2. Per-shard conservation", """
                    SELECT sku_id,node_id,shard_id,available,reserved,sold,initial_sellable
                    FROM inventory_shards
                    WHERE available<0 OR reserved<0 OR sold<0
                       OR available+reserved+sold<>initial_sellable
                    ORDER BY sku_id,node_id,shard_id
                """),
                ("3. Per-(SKU,node) conservation", """
                    SELECT inv.sku_id,inv.node_id,
                           COALESCE(SUM(sh.available),0)+LEAST(inv.initial_qty,inv.safety_stock)
                               +COALESCE(SUM(sh.reserved),0)+COALESCE(SUM(sh.sold),0) AS actual,
                           inv.initial_qty AS expected
                    FROM inventory_nodes inv LEFT JOIN inventory_shards sh
                      ON sh.sku_id=inv.sku_id AND sh.node_id=inv.node_id
                    GROUP BY inv.sku_id,inv.node_id,inv.initial_qty,inv.safety_stock
                    HAVING COALESCE(SUM(sh.available),0)+LEAST(inv.initial_qty,inv.safety_stock)
                           +COALESCE(SUM(sh.reserved),0)+COALESCE(SUM(sh.sold),0)<>inv.initial_qty
                    ORDER BY inv.sku_id,inv.node_id
                """),
                ("4. Safety stock guard", """
                    SELECT inv.sku_id,inv.node_id,
                           COALESCE(SUM(sh.available),0)+LEAST(inv.initial_qty,inv.safety_stock) AS available_total,
                           LEAST(inv.initial_qty,inv.safety_stock) AS protected
                    FROM inventory_nodes inv LEFT JOIN inventory_shards sh
                      ON sh.sku_id=inv.sku_id AND sh.node_id=inv.node_id
                    GROUP BY inv.sku_id,inv.node_id,inv.initial_qty,inv.safety_stock
                    HAVING COALESCE(SUM(sh.available),0)+LEAST(inv.initial_qty,inv.safety_stock)
                           < LEAST(inv.initial_qty,inv.safety_stock)
                    ORDER BY inv.sku_id,inv.node_id
                """),
                ("5. Cross-table ledger and allocation integrity", """
                    WITH confirmed AS (
                        SELECT oa.sku_id,oa.node_id,SUM(oa.qty)::BIGINT AS allocated
                        FROM order_allocations oa JOIN orders o ON o.id=oa.order_id
                        WHERE o.status='CONFIRMED'
                        GROUP BY oa.sku_id,oa.node_id
                    ), sold AS (
                        SELECT sku_id,node_id,SUM(sold)::BIGINT AS sold
                        FROM inventory_shards GROUP BY sku_id,node_id
                    ), bad_confirmed AS (
                        SELECT o.id::TEXT,'CONFIRMED_WITHOUT_ALLOCATION' AS problem
                        FROM orders o WHERE o.status='CONFIRMED'
                          AND NOT EXISTS (SELECT 1 FROM order_allocations oa WHERE oa.order_id=o.id)
                    ), bad_nonconfirmed AS (
                        SELECT DISTINCT o.id::TEXT,'ALLOCATION_ON_NONCONFIRMED_ORDER' AS problem
                        FROM orders o JOIN order_allocations oa ON oa.order_id=o.id
                        WHERE o.status<>'CONFIRMED'
                    ), bad_ledger AS (
                        SELECT COALESCE(s.sku_id,c.sku_id) AS sku_id,
                               COALESCE(s.node_id,c.node_id) AS node_id,
                               COALESCE(s.sold,0) AS sold,COALESCE(c.allocated,0) AS allocated,
                               'SOLD_ALLOCATION_MISMATCH' AS problem
                        FROM sold s FULL OUTER JOIN confirmed c
                          ON c.sku_id=s.sku_id AND c.node_id=s.node_id
                        WHERE COALESCE(s.sold,0)<>COALESCE(c.allocated,0)
                    ), bad_oversell AS (
                        SELECT inv.sku_id,inv.node_id,COALESCE(SUM(sh.sold),0) AS sold,
                               GREATEST(0,inv.initial_qty-inv.safety_stock) AS sellable,
                               'SELLABLE_OVERSOLD' AS problem
                        FROM inventory_nodes inv JOIN inventory_shards sh
                          ON sh.sku_id=inv.sku_id AND sh.node_id=inv.node_id
                        GROUP BY inv.sku_id,inv.node_id,inv.initial_qty,inv.safety_stock
                        HAVING COALESCE(SUM(sh.sold),0)>GREATEST(0,inv.initial_qty-inv.safety_stock)
                    )
                    SELECT * FROM bad_confirmed
                    UNION ALL SELECT * FROM bad_nonconfirmed
                    UNION ALL SELECT sku_id||'/'||node_id,problem FROM bad_ledger
                    UNION ALL SELECT sku_id||'/'||node_id,problem FROM bad_oversell
                """),
            ]
            for name,sql in checks:
                cur.execute(sql)
                rows=cur.fetchall()
                results.append((name,len(rows),rows[:20]))
            if require_zero_reserved:
                cur.execute("""
                    SELECT 'reserved_shard_units' AS problem,COALESCE(SUM(reserved),0)::TEXT AS actual
                    FROM inventory_shards HAVING COALESCE(SUM(reserved),0)<>0
                    UNION ALL
                    SELECT 'active_reservations',COUNT(*)::TEXT FROM reservations
                    WHERE status IN ('ACTIVE','CHECKOUT_LOCKED') HAVING COUNT(*)<>0
                    UNION ALL
                    SELECT 'in_flight_orders',COUNT(*)::TEXT FROM orders
                    WHERE status IN ('PAYMENT_PENDING','PAYMENT_UNKNOWN','PAYMENT_SUCCEEDED','ALLOCATING')
                    HAVING COUNT(*)<>0
                """)
                rows=cur.fetchall()
                results.append(("6. Zero leaked reservations / in-flight sagas",len(rows),rows[:20]))
            else:
                results.append(("6. Zero leaked reservations / in-flight sagas",None,[]))
            cur.execute("""
                SELECT
                  COALESCE((SELECT SUM(initial_qty) FROM inventory_nodes),0),
                  COALESCE((SELECT SUM(safety_stock) FROM inventory_nodes),0),
                  COALESCE((SELECT SUM(initial_sellable) FROM inventory_shards),0),
                  COALESCE((SELECT SUM(sold) FROM inventory_shards),0),
                  COALESCE((SELECT SUM(reserved) FROM inventory_shards),0),
                  COALESCE((SELECT SUM(available) FROM inventory_shards),0)
                    +COALESCE((SELECT SUM(LEAST(initial_qty,safety_stock)) FROM inventory_nodes),0),
                  (SELECT COUNT(*) FROM orders WHERE status='CONFIRMED'),
                  (SELECT COUNT(*) FROM orders WHERE status='PAYMENT_DECLINED')
            """)
            totals=cur.fetchone()
    passed=sum(1 for _,count,_ in results if count in (0,None))
    failed=sum(1 for _,count,_ in results if count not in (0,None))
    print("\nINVARIANT AUDIT")
    for name,count,rows in results:
        if count is None:
            print(f"SKIP  {name}: not requested (use --require-zero-reserved)")
        elif count==0:
            print(f"PASS  {name}: 0 violating rows")
        else:
            print(f"FAIL  {name}: {count} violating rows")
            for row in rows:
                print("      ",row)
    labels=["total_initial","total_safety_stock","total_sellable_initial","total_sold",
            "total_reserved","total_available","confirmed_orders","declined_orders"]
    print("\nSUMMARY")
    for label,value in zip(labels,totals):
        print(f"{label}: {value}")
    print(f"RESULT: {passed} passed, {failed} failed")
    return {"passed":passed,"failed":failed,"results":results,"totals":dict(zip(labels,totals))}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url",default=os.getenv("DATABASE_URL",DEFAULT_DATABASE_URL))
    parser.add_argument("--require-zero-reserved",action="store_true")
    args=parser.parse_args()
    result=check_invariants(args.database_url,args.require_zero_reserved)
    raise SystemExit(0 if result["failed"]==0 else 1)


if __name__=="__main__":
    main()
