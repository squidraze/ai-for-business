"""HTTP endpoints /api/v1/connectors/google_sheets/... (incl. the OAuth callback page)."""

import logging

from fastapi import APIRouter, Depends, Query

from app.auth import User, get_current_user
from app.integrations.errors import IntegrationError
from app.integrations.google_sheets import client as sheets
from app.integrations.google_sheets.schemas import AccountOut, AuthUrlOut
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
async def sheets_callback(code: str | None = None, state: str | None = None, error: str | None = None):
    if error:
        return _page(False, f"Google returned: {error}")
    if not code or not state:
        return _page(False, "Missing code or state")
    try:
        await sheets.handle_callback(code, state)
    except IntegrationError as e:
        return _page(False, str(e))
    except Exception as e:  # noqa: BLE001
        log.exception("google_sheets callback failed")
        return _page(False, f"Unexpected error: {e}")
    return _page(True, "Google Sheets connected — return to the app.")


@router.get("/google_sheets/me", response_model=AccountOut)
async def sheets_me(user: User = Depends(get_current_user)):
    return await sheets.get_profile(user.id)


@router.post("/google_sheets/disconnect")
async def sheets_disconnect(user: User = Depends(get_current_user)):
    await sheets.disconnect(user.id)
    return {"status": "ok"}


@router.get("/google_sheets/spreadsheets")
async def sheets_list(q: str | None = None, page_token: str | None = None,
                      page_size: int = Query(30, ge=1, le=100), user: User = Depends(get_current_user)):
    return await sheets.list_spreadsheets(user.id, q=q or None, page_token=page_token or None, page_size=page_size)


@router.get("/google_sheets/spreadsheets/{spreadsheet_id}")
async def sheets_get(spreadsheet_id: str, user: User = Depends(get_current_user)):
    return await sheets.get_spreadsheet(user.id, spreadsheet_id)


@router.get("/google_sheets/spreadsheets/{spreadsheet_id}/preview")
async def sheets_preview(spreadsheet_id: str, sheet: str = Query(..., min_length=1),
                         rows: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user)):
    """The first `rows` rows of the tab titled `sheet`: {range, items: [[cell…]…], row_count, column_count}."""
    return await sheets.preview(user.id, spreadsheet_id, sheet, rows)
