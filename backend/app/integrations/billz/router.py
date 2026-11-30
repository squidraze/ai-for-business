"""HTTP endpoints /api/v1/connectors/billz/...

Every body, query and path value goes through the models in `schemas.py` first: a bad value is a
422 with per-field codes and BILLZ is never called."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BeforeValidator

from app.auth import User, get_current_user
from app.integrations.billz import client as billz
from app.integrations.billz.schemas import BillzConnectIn, ListQuery, PeriodQuery, SalesQuery, check_uuid

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])

ClientId = Annotated[str, Path(max_length=64), BeforeValidator(check_uuid)]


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
async def billz_products(query: Annotated[ListQuery, Query()], user: User = Depends(get_current_user)):
    return await billz.list_products(user.id, q=query.q, page=query.page)


@router.get("/billz/clients")
async def billz_clients(query: Annotated[ListQuery, Query()], user: User = Depends(get_current_user)):
    return await billz.list_clients(user.id, q=query.q, page=query.page)


@router.get("/billz/clients/{client_id}")
async def billz_client(client_id: ClientId, user: User = Depends(get_current_user)):
    return await billz.get_client(user.id, client_id)


@router.get("/billz/sales")
async def billz_sales(query: Annotated[SalesQuery, Query()], user: User = Depends(get_current_user)):
    start, end = query.period()
    return await billz.list_sales(user.id, start=start, end=end, page=query.page)


@router.get("/billz/sales/totals")
async def billz_sales_totals(query: Annotated[PeriodQuery, Query()], user: User = Depends(get_current_user)):
    start, end = query.period()
    return await billz.sales_totals(user.id, start=start, end=end)
