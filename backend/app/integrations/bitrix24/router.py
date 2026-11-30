"""HTTP endpoints /api/v1/connectors/bitrix24/..."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from pydantic import AfterValidator

from app.auth import User, get_current_user
from app.integrations.bitrix24 import client as bitrix
from app.integrations.bitrix24.schemas import BitrixConnectIn, CommentIn, check_entity_id, check_query, check_start
from app.integrations.errors import IntegrationError

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])

_ENTITY = {"deals": "deal", "leads": "lead"}

SearchQ = Annotated[str | None, Query(), AfterValidator(check_query)]
StartQ = Annotated[int, Query(), AfterValidator(check_start)]
DealId = Annotated[str, Path(), AfterValidator(check_entity_id)]
LeadId = Annotated[str, Path(), AfterValidator(check_entity_id)]
EntityId = Annotated[str, Path(), AfterValidator(check_entity_id)]


@router.post("/bitrix24/connect")
async def bitrix_connect(body: BitrixConnectIn, user: User = Depends(get_current_user)):
    return await bitrix.connect(user.id, body.webhook_url)


@router.post("/bitrix24/disconnect")
async def bitrix_disconnect(user: User = Depends(get_current_user)):
    await bitrix.disconnect(user.id)
    return {"status": "ok"}


@router.get("/bitrix24/deals")
async def bitrix_deals(q: SearchQ = None, start: StartQ = 0, user: User = Depends(get_current_user)):
    return await bitrix.list_deals(user.id, q=q, start=start)


@router.get("/bitrix24/deals/{deal_id}")
async def bitrix_deal(deal_id: DealId, user: User = Depends(get_current_user)):
    return await bitrix.get_deal(user.id, deal_id)


@router.get("/bitrix24/leads")
async def bitrix_leads(q: SearchQ = None, start: StartQ = 0, user: User = Depends(get_current_user)):
    return await bitrix.list_leads(user.id, q=q, start=start)


@router.get("/bitrix24/leads/{lead_id}")
async def bitrix_lead(lead_id: LeadId, user: User = Depends(get_current_user)):
    return await bitrix.get_lead(user.id, lead_id)


@router.post("/bitrix24/{entity}/{entity_id}/comments")
async def bitrix_comment(entity: str, entity_id: EntityId, body: CommentIn, user: User = Depends(get_current_user)):
    if entity not in _ENTITY:
        raise IntegrationError(404, f"{bitrix.ID}_not_found", "Unknown entity")
    return await bitrix.add_comment(user.id, _ENTITY[entity], entity_id, body.text)
