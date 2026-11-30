"""HTTP endpoints /api/v1/connectors/moysklad/...

Every query/path param is checked by the rules in schemas.py before a provider call (422 with `fields`)."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BeforeValidator

from app.auth import User, get_current_user
from app.integrations.moysklad import client as ms
from app.integrations.moysklad.schemas import MoySkladConnectIn, check_offset, check_uuid, search_query

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])

SearchParam = Annotated[str | None, Query(), BeforeValidator(search_query)]
OffsetParam = Annotated[int, Query(), BeforeValidator(check_offset)]
OrderIdParam = Annotated[str, Path(), BeforeValidator(check_uuid)]


@router.post("/moysklad/connect")
async def moysklad_connect(body: MoySkladConnectIn, user: User = Depends(get_current_user)):
    return await ms.connect(user.id, body.token)


@router.post("/moysklad/disconnect")
async def moysklad_disconnect(user: User = Depends(get_current_user)):
    await ms.disconnect(user.id)
    return {"status": "ok"}


@router.get("/moysklad/stock")
async def moysklad_stock(q: SearchParam = None, offset: OffsetParam = 0, user: User = Depends(get_current_user)):
    return await ms.list_stock(user.id, q=q, offset=offset)


@router.get("/moysklad/orders")
async def moysklad_orders(q: SearchParam = None, offset: OffsetParam = 0, user: User = Depends(get_current_user)):
    return await ms.list_orders(user.id, q=q, offset=offset)


@router.get("/moysklad/orders/{order_id}")
async def moysklad_order(order_id: OrderIdParam, user: User = Depends(get_current_user)):
    return await ms.get_order(user.id, order_id)


@router.get("/moysklad/counterparties")
async def moysklad_counterparties(q: SearchParam = None, offset: OffsetParam = 0,
                                  user: User = Depends(get_current_user)):
    return await ms.search_counterparties(user.id, q=q, offset=offset)


@router.get("/moysklad/dashboard")
async def moysklad_dashboard(period: Literal["day", "week", "month"] = "day", user: User = Depends(get_current_user)):
    return await ms.dashboard(user.id, period)
