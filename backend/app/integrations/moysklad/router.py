"""HTTP endpoints /api/v1/connectors/moysklad/..."""

from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.auth import User, get_current_user
from app.integrations.moysklad import client as ms
from app.integrations.moysklad.schemas import MoySkladConnectIn

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])


@router.post("/moysklad/connect")
async def moysklad_connect(body: MoySkladConnectIn, user: User = Depends(get_current_user)):
    return await ms.connect(user.id, body.token)


@router.post("/moysklad/disconnect")
async def moysklad_disconnect(user: User = Depends(get_current_user)):
    await ms.disconnect(user.id)
    return {"status": "ok"}


@router.get("/moysklad/stock")
async def moysklad_stock(q: str | None = None, offset: int = Query(0, ge=0), user: User = Depends(get_current_user)):
    return await ms.list_stock(user.id, q=(q or "").strip() or None, offset=offset)


@router.get("/moysklad/orders")
async def moysklad_orders(q: str | None = None, offset: int = Query(0, ge=0), user: User = Depends(get_current_user)):
    return await ms.list_orders(user.id, q=(q or "").strip() or None, offset=offset)


@router.get("/moysklad/orders/{order_id}")
async def moysklad_order(order_id: str, user: User = Depends(get_current_user)):
    return await ms.get_order(user.id, order_id)


@router.get("/moysklad/counterparties")
async def moysklad_counterparties(q: str | None = None, offset: int = Query(0, ge=0),
                                  user: User = Depends(get_current_user)):
    return await ms.search_counterparties(user.id, q=(q or "").strip() or None, offset=offset)


@router.get("/moysklad/dashboard")
async def moysklad_dashboard(period: Literal["day", "week", "month"] = "day", user: User = Depends(get_current_user)):
    return await ms.dashboard(user.id, period)
