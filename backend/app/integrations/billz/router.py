"""HTTP endpoints /api/v1/connectors/billz/..."""

from fastapi import APIRouter, Depends, Query

from app.auth import User, get_current_user
from app.integrations.billz import client as billz
from app.integrations.billz.schemas import BillzConnectIn

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])


@router.post("/billz/connect")
async def billz_connect(body: BillzConnectIn, user: User = Depends(get_current_user)):
    return await billz.connect(user.id, body.secret_key)


@router.post("/billz/disconnect")
async def billz_disconnect(user: User = Depends(get_current_user)):
    await billz.disconnect(user.id)
    return {"status": "ok"}


@router.get("/billz/shops")
async def billz_shops(user: User = Depends(get_current_user)):
    return {"items": await billz.list_shops(user.id)}


@router.get("/billz/products")
async def billz_products(q: str | None = None, page: int = Query(1, ge=1, le=1000),
                         user: User = Depends(get_current_user)):
    return await billz.list_products(user.id, q=q or None, page=page)


@router.get("/billz/clients")
async def billz_clients(q: str | None = None, page: int = Query(1, ge=1, le=1000),
                        user: User = Depends(get_current_user)):
    return await billz.list_clients(user.id, q=q or None, page=page)


@router.get("/billz/clients/{client_id}")
async def billz_client(client_id: str, user: User = Depends(get_current_user)):
    return await billz.get_client(user.id, client_id)


@router.get("/billz/sales")
async def billz_sales(start_date: str | None = None, end_date: str | None = None,
                      page: int = Query(1, ge=1, le=1000), user: User = Depends(get_current_user)):
    return await billz.list_sales(user.id, start=start_date, end=end_date, page=page)


@router.get("/billz/sales/totals")
async def billz_sales_totals(start_date: str | None = None, end_date: str | None = None,
                             user: User = Depends(get_current_user)):
    return await billz.sales_totals(user.id, start=start_date, end=end_date)
