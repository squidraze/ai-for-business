"""HTTP endpoints /api/v1/connectors/google_sheets/... (incl. the OAuth callback page)."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import ValidationError

from app.auth import User, get_current_user
from app.integrations.errors import IntegrationError
from app.integrations.google_sheets import client as sheets
from app.integrations.google_sheets.schemas import (
    AccountOut, AuthUrlOut, CallbackParams, ListQuery, PreviewQuery, SpreadsheetId,
)
from app.lib import google_oauth

log = logging.getLogger("integrations.google_sheets")

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])


@router.get("/google_sheets/auth-url", response_model=AuthUrlOut)
async def sheets_auth_url(user: User = Depends(get_current_user)):
    return {"url": sheets.auth_url(user.id)}


def _page(ok: bool, message: str):
    return google_oauth.callback_page(
        ok=ok,
        title="Google Sheets connected" if ok else "Google Sheets connection failed",
        message=message,
        app_redirect=sheets.APP_REDIRECT,
        query_key=sheets.ID,
    )


@router.get("/google_sheets/callback", include_in_schema=False)
async def sheets_callback(request: Request):
    # A browser lands here, so bad params render the error page (not a 422), and nothing unchecked is echoed.
    try:
        params = CallbackParams.model_validate(dict(request.query_params))
    except ValidationError:
        return _page(False, "Invalid sign-in response, start again from the app")
    if params.error:
        return _page(False, f"Google returned: {params.error}")
    if not params.code or not params.state:
        return _page(False, "Missing code or state")
    try:
        await sheets.handle_callback(params.code, params.state)
    except IntegrationError as e:
        return _page(False, str(e))
    except Exception:  # noqa: BLE001
        log.exception("google_sheets callback failed")
        return _page(False, "Unexpected error, try again")
    return _page(True, "Google Sheets connected — return to the app.")


@router.get("/google_sheets/me", response_model=AccountOut)
async def sheets_me(user: User = Depends(get_current_user)):
    return await sheets.get_profile(user.id)


@router.post("/google_sheets/disconnect")
async def sheets_disconnect(user: User = Depends(get_current_user)):
    await sheets.disconnect(user.id)
    return {"status": "ok"}


@router.get("/google_sheets/spreadsheets")
async def sheets_list(query: Annotated[ListQuery, Query()], user: User = Depends(get_current_user)):
    return await sheets.list_spreadsheets(user.id, q=query.q or None, page_token=query.page_token or None,
                                          page_size=query.page_size)


SpreadsheetIdPath = Annotated[SpreadsheetId, Path()]


@router.get("/google_sheets/spreadsheets/{spreadsheet_id}")
async def sheets_get(spreadsheet_id: SpreadsheetIdPath, user: User = Depends(get_current_user)):
    return await sheets.get_spreadsheet(user.id, spreadsheet_id)


@router.get("/google_sheets/spreadsheets/{spreadsheet_id}/preview")
async def sheets_preview(spreadsheet_id: SpreadsheetIdPath, query: Annotated[PreviewQuery, Query()],
                         user: User = Depends(get_current_user)):
    """The first `rows` rows of the tab titled `sheet`: {range, items: [[cell…]…], row_count, column_count}."""
    return await sheets.preview(user.id, spreadsheet_id, query.sheet, query.rows)
