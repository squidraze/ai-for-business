"""HTTP endpoints /api/v1/connectors/eskiz/..."""

from fastapi import APIRouter, Depends, Query

from app.auth import User, get_current_user
from app.integrations.eskiz import client as eskiz
from app.integrations.eskiz.schemas import EskizConnectIn

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])


@router.post("/eskiz/connect")
async def eskiz_connect(body: EskizConnectIn, user: User = Depends(get_current_user)):
    return await eskiz.connect(user.id, body.email, body.password)


@router.post("/eskiz/disconnect")
async def eskiz_disconnect(user: User = Depends(get_current_user)):
    await eskiz.disconnect(user.id)
    return {"status": "ok"}


@router.get("/eskiz/balance")
async def eskiz_balance(user: User = Depends(get_current_user)):
    return await eskiz.get_balance(user.id)


@router.get("/eskiz/messages")
async def eskiz_messages(
    days: int = Query(30, ge=1, le=366),
    page: int = Query(1, ge=1),
    user: User = Depends(get_current_user),
):
    return await eskiz.history(user.id, days=days, page=page)


@router.get("/eskiz/nicks")
async def eskiz_nicks(user: User = Depends(get_current_user)):
    return {"items": await eskiz.list_nicks(user.id)}


@router.get("/eskiz/templates")
async def eskiz_templates(user: User = Depends(get_current_user)):
    return {"items": await eskiz.list_templates(user.id)}
