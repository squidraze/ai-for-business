"""HTTP endpoints /api/v1/connectors/retailcrm/..."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BeforeValidator

from app.auth import User, get_current_user
from app.integrations.retailcrm import client as crm
from app.integrations.retailcrm import schemas
from app.integrations.retailcrm.schemas import NoteIn, RetailcrmConnectIn

router = APIRouter(prefix="/api/v1/connectors/retailcrm", tags=["connectors"])

# query / path params go through the same rules as the bodies and the AI tools (schemas.py)
SearchQ = Annotated[str | None, Query(), BeforeValidator(schemas.check_query)]
PageQ = Annotated[int, Query(), BeforeValidator(schemas.check_page)]
OrderIdP = Annotated[str, Path(), BeforeValidator(schemas.check_id)]
CustomerIdP = Annotated[str, Path(), BeforeValidator(schemas.check_id)]


@router.post("/connect")
async def retailcrm_connect(body: RetailcrmConnectIn, user: User = Depends(get_current_user)):
    return await crm.connect(user.id, body.url, body.api_key)


@router.post("/disconnect")
async def retailcrm_disconnect(user: User = Depends(get_current_user)):
    await crm.disconnect(user.id)
    return {"status": "ok"}


@router.get("/orders")
async def retailcrm_orders(q: SearchQ = None, page: PageQ = 1, user: User = Depends(get_current_user)):
    return await crm.list_orders(user.id, q=q, page=page)


@router.get("/orders/{order_id}")
async def retailcrm_order(order_id: OrderIdP, user: User = Depends(get_current_user)):
    return await crm.get_order(user.id, order_id)


@router.get("/customers")
async def retailcrm_customers(q: SearchQ = None, page: PageQ = 1, user: User = Depends(get_current_user)):
    return await crm.search_customers(user.id, q=q, page=page)


@router.get("/customers/{customer_id}")
async def retailcrm_customer(customer_id: CustomerIdP, user: User = Depends(get_current_user)):
    return await crm.get_customer(user.id, customer_id)


@router.post("/customers/{customer_id}/notes")
async def retailcrm_add_note(customer_id: CustomerIdP, body: NoteIn, user: User = Depends(get_current_user)):
    return await crm.add_customer_note(user.id, customer_id, body.text)


@router.get("/statuses")
async def retailcrm_statuses(user: User = Depends(get_current_user)):
    return {"items": await crm.list_statuses(user.id)}
