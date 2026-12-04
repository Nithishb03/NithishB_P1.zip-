from __future__ import annotations
import os
from uuid import uuid4
import psycopg
import pytest

DATABASE_URL=os.getenv("DATABASE_URL","postgresql://postgres:postgres@localhost:5432/inventory")

@pytest.fixture
def db():
    with psycopg.connect(DATABASE_URL) as connection:
        yield connection

def seed_sku(db,sku_id:str,node_id:str,initial_qty:int,safety_stock:int,shards:int):
    with db.cursor() as cur:
        cur.execute("""INSERT INTO nodes(node_id,node_type,lat,lon) VALUES (%s,%s,%s,%s)
                       ON CONFLICT(node_id) DO NOTHING""",
                    (node_id,"WAREHOUSE" if node_id.startswith("W") else "STORE",37.0,-122.0))
        cur.execute("DELETE FROM reservation_items WHERE sku_id=%s AND node_id=%s",(sku_id,node_id))
        cur.execute("DELETE FROM inventory_shards WHERE sku_id=%s AND node_id=%s",(sku_id,node_id))
        cur.execute("DELETE FROM inventory_nodes WHERE sku_id=%s AND node_id=%s",(sku_id,node_id))
        cur.execute("INSERT INTO inventory_nodes(sku_id,node_id,initial_qty,safety_stock) VALUES (%s,%s,%s,%s)",
                    (sku_id,node_id,initial_qty,safety_stock))
        sellable=max(0,initial_qty-safety_stock)
        q,r=divmod(sellable,shards)
        cur.executemany("""INSERT INTO inventory_shards
            (sku_id,node_id,shard_id,initial_sellable,available,reserved,sold)
            VALUES (%s,%s,%s,%s,%s,0,0)""",
            [(sku_id,node_id,i,q+(i<r),q+(i<r)) for i in range(shards)])
    # The API runs in a different process/connection and must see these fixtures now.
    db.commit()

def unique_key(prefix:str)->str:
    return f"{prefix}-{uuid4()}"
