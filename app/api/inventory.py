"""Read-only stock summary endpoints."""
from fastapi import APIRouter,Request
from app.services.inventory import get_inventory_summary
router=APIRouter(tags=["inventory"])

@router.get("/inventory/{sku_id}")
async def inventory_by_sku(sku_id:str,request:Request):
    async with request.app.state.db_pool.connection() as conn:
        return await get_inventory_summary(conn,sku_id)

@router.get("/inventory/{sku_id}/{node_id}")
async def inventory_by_node(sku_id:str,node_id:str,request:Request):
    async with request.app.state.db_pool.connection() as conn:
        return await get_inventory_summary(conn,sku_id,node_id)
