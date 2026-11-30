"""HTTP endpoints /api/v1/connectors/eskiz/..."""

from fastapi import APIRouter, Depends, Query
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.auth import User, get_current_user
from app.integrations.eskiz import client as eskiz
from app.integrations.eskiz.schemas import EskizConnectIn, HistoryQuery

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


def _history_query(
    # raw strings: the rules (and their field codes) live in HistoryQuery
    days: str | None = Query(None, max_length=200),
    start_date: str | None = Query(None, max_length=200),
    end_date: str | None = Query(None, max_length=200),
    page: str | None = Query(None, max_length=200),
) -> HistoryQuery:
    raw = {"days": days, "start_date": start_date, "end_date": end_date, "page": page}
    try:
        return HistoryQuery.model_validate({k: v for k, v in raw.items() if v is not None})
    except ValidationError as e:
        raise RequestValidationError(e.errors()) from e


@router.get("/eskiz/messages")
async def eskiz_messages(q: HistoryQuery = Depends(_history_query), user: User = Depends(get_current_user)):
    return await eskiz.history(
        user.id, days=q.days or 30, start=q.start_date, end=q.end_date, page=q.page
    )


@router.get("/eskiz/nicks")
async def eskiz_nicks(user: User = Depends(get_current_user)):
    return {"items": await eskiz.list_nicks(user.id)}


@router.get("/eskiz/templates")
async def eskiz_templates(user: User = Depends(get_current_user)):
    return {"items": await eskiz.list_templates(user.id)}
