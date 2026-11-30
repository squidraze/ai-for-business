"""Google Sheets integration client: Google OAuth 2 + Sheets API v4 + Drive API v3 (listing only).

Docs (checked 2026-11-30):
- Sheets REST: https://developers.google.com/workspace/sheets/api/reference/rest
- Drive files.list: https://developers.google.com/workspace/drive/api/reference/rest/v3/files/list
- Drive search syntax: https://developers.google.com/workspace/drive/api/guides/search-files
- Sheets limits (60 read + 60 write requests / min / user, 429 when exceeded, exponential backoff):
  https://developers.google.com/workspace/sheets/api/limits

Scopes — why these (https://developers.google.com/workspace/sheets/api/scopes and
https://developers.google.com/workspace/drive/api/guides/api-specific-auth):
- `spreadsheets` (SENSITIVE): read + write values, create spreadsheets. `spreadsheets.readonly` would
  not allow the gated writes; `drive.file` (non-sensitive) only reaches files the app created or the
  user opened through Google Picker, so the user could not ask about the sheets they already have.
- `drive.metadata.readonly` (RESTRICTED): the only way to *list / search by name* the user's existing
  spreadsheets — the Sheets API has no "list" method. It gives file names and dates, not contents.
  Restricted ⇒ the production OAuth app needs Google verification + an annual CASA security
  assessment (Gmail's `gmail.modify` already requires the same, so it adds no new process).
  Narrower alternative for later: `drive.file` + Google Picker (non-sensitive, no CASA) — but it needs
  a picker UI in the app and the AI then sees only the sheets the user picked.
- `openid email`: the account email for the Connectors card.

Tokens (incl. refresh_token) live in GoogleSheetsConnection.token and are refreshed on use.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.base import UserLocks, http_client
from app.integrations.errors import IntegrationError, NotConnected, common_messages, register_messages
from app.integrations.google_sheets.models import GoogleSheetsConnection
from app.lib import google_oauth
from app.lib.google_oauth import GoogleOAuthError

log = logging.getLogger("integrations.google_sheets")

ID = "google_sheets"
TITLE = "Google Sheets"
NOT_CONNECTED = "Google Sheets is not connected"
CALLBACK_PATH = "/api/v1/connectors/google_sheets/callback"
APP_REDIRECT = "forbusiness://connectors"
STATE_PURPOSE = "google_sheets_oauth"

SCOPE_SHEETS = "https://www.googleapis.com/auth/spreadsheets"
SCOPE_DRIVE_META = "https://www.googleapis.com/auth/drive.metadata.readonly"
SCOPES = ["openid", "email", SCOPE_SHEETS, SCOPE_DRIVE_META]

SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"
DRIVE_FILES = "https://www.googleapis.com/drive/v3/files"
SPREADSHEET_MIME = "application/vnd.google-apps.spreadsheet"

TIMEOUT = 12.0  # x up to 3 attempts stays near the 30 s server ceiling
MAX_RETRIES = 2  # on 429 / rate-limit 403
MAX_CELL_CHARS = 200
MAX_READ_ROWS = 500
MAX_READ_COLS = 50
MAX_WRITE_ROWS = 1000

# 60 requests / min / user is Google's quota; keep concurrency from this process low.
_sem = asyncio.Semaphore(4)
_lock = UserLocks()

register_messages({
    **common_messages(ID, TITLE),
    "google_sheets_state_expired": "The sign-in link has expired, start again from the app",
    "google_sheets_invalid_state": "Invalid OAuth state",
    "google_sheets_auth_failed": "Google refused the sign-in",
    "google_sheets_missing_scopes": "Allow access to spreadsheets and the Drive file list when signing in",
    "google_sheets_invalid_range": "Google Sheets could not understand that range",
    "google_sheets_empty_rows": "There are no rows to write",
})


def _err(status_code: int, code: str, message: str) -> IntegrationError:
    return IntegrationError(status_code, f"{ID}_{code}", message)


def _not_connected() -> NotConnected:
    return NotConnected(ID, NOT_CONNECTED)


def _oauth_error(e: GoogleOAuthError) -> IntegrationError:
    status = {"not_configured": 503, "unavailable": 503}.get(e.kind, 400)
    if e.kind == "invalid_grant":
        return _not_connected()
    return _err(status, e.kind, e.message)


def redirect_uri() -> str:
    return google_oauth.redirect_uri(CALLBACK_PATH)


# --------------------------------------------------------------------------- db


def _row(user_id: int) -> GoogleSheetsConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(GoogleSheetsConnection).where(GoogleSheetsConnection.user_id == user_id))


def _save(user_id: int, token: dict, email: str | None = None) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(GoogleSheetsConnection).where(GoogleSheetsConnection.user_id == user_id))
        if row is None:
            row = GoogleSheetsConnection(user_id=user_id, token={})
            db.add(row)
        merged = dict(row.token or {})
        merged.update({k: v for k, v in token.items() if v is not None})
        row.token = merged
        if email:
            row.email = email
        db.commit()


def _delete(user_id: int) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(GoogleSheetsConnection).where(GoogleSheetsConnection.user_id == user_id))
        if row is not None:
            db.delete(row)
            db.commit()


# --------------------------------------------------------------------------- OAuth


def auth_url(user_id: int) -> str:
    try:
        return google_oauth.auth_url(SCOPES, redirect_uri(), google_oauth.make_state(user_id, STATE_PURPOSE))
    except GoogleOAuthError as e:
        raise _oauth_error(e) from e


async def handle_callback(code: str, state: str) -> int:
    """Exchange the code, check the granted scopes, store tokens and the email. Returns the user id."""
    try:
        user_id = google_oauth.read_state(state, STATE_PURPOSE)
        token = await google_oauth.exchange_code(code, redirect_uri())
    except GoogleOAuthError as e:
        raise _oauth_error(e) from e
    # Google's consent screen lets the user untick scopes; without these two nothing works.
    granted = google_oauth.granted_scopes(token)
    if token.get("scope") and not {SCOPE_SHEETS, SCOPE_DRIVE_META} <= granted:
        if token.get("access_token"):
            await google_oauth.revoke(token["access_token"])
        raise _err(400, "missing_scopes", "Allow access to spreadsheets and the Drive file list when signing in")
    if not token.get("refresh_token"):
        log.warning("google_sheets: no refresh_token returned for user %s", user_id)
    email = await google_oauth.userinfo_email(token["access_token"])
    _save(user_id, token, email)
    return user_id


async def _access_token(user_id: int, force_refresh: bool = False) -> str:
    async with _lock(user_id):
        row = _row(user_id)
        if row is None or not (row.token or {}).get("access_token"):
            raise _not_connected()
        token = dict(row.token)
        if not force_refresh and int(token.get("expires_at") or 0) - 60 > time.time():
            return token["access_token"]
        if not token.get("refresh_token"):
            if force_refresh:
                _delete(user_id)
                raise _not_connected()
            return token["access_token"]
        try:
            new = await google_oauth.refresh(token["refresh_token"])
        except GoogleOAuthError as e:
            if e.kind == "invalid_grant":
                _delete(user_id)
            raise _oauth_error(e) from e
        _save(user_id, new)
        return new["access_token"]


def _error_reason(r: httpx.Response) -> str:
    """`error.errors[0].reason` (Drive) or `error.status` (Sheets), lowercase."""
    try:
        body = r.json()
    except ValueError:
        return ""
    err = (body.get("error") if isinstance(body, dict) else None) or {}
    if not isinstance(err, dict):
        return str(err).lower()
    errors = err.get("errors") or []
    reason = errors[0].get("reason") if errors and isinstance(errors[0], dict) else None
    return str(reason or err.get("status") or "").lower()


async def _api(user_id: int, method: str, url: str, *, params: dict | None = None, json: Any = None) -> dict:
    async with _sem, http_client(TIMEOUT) as http:
        refreshed = False
        attempt = 0
        while True:
            token = await _access_token(user_id, force_refresh=refreshed)
            try:
                r = await http.request(method, url, params=params, json=json,
                                       headers={"Authorization": f"Bearer {token}"})
            except httpx.HTTPError as e:
                raise _err(503, "unavailable", f"Can't reach {TITLE}, try again") from e
            if r.status_code == 401:
                if not refreshed:
                    refreshed = True
                    continue
                _delete(user_id)
                raise _not_connected()
            reason = _error_reason(r) if r.status_code >= 400 else ""
            rate_limited = r.status_code == 429 or (
                r.status_code == 403 and reason in ("ratelimitexceeded", "userratelimitexceeded"))
            if rate_limited:
                if attempt < MAX_RETRIES:
                    # truncated exponential backoff with jitter, as the limits page recommends
                    await asyncio.sleep(min(2 ** attempt + random.random(), 4))
                    attempt += 1
                    continue
                raise _err(429, "rate_limited", f"Too many requests to {TITLE}, try again in a minute")
            if r.status_code == 403:
                if reason in ("insufficientpermissions", "permission_denied") and "scope" in google_oauth.error_text(r).lower():
                    raise _err(403, "missing_scopes", "Reconnect Google Sheets and allow all requested access")
                raise _err(403, "forbidden", f"{TITLE} refused access: {google_oauth.error_text(r)}")
            if r.status_code == 404:
                raise _err(404, "not_found", "Spreadsheet not found or not shared with this account")
            if r.status_code == 400:
                text = google_oauth.error_text(r)
                if "parse range" in text.lower():
                    raise _err(400, "invalid_range", f"Google Sheets could not understand that range: {text}")
                raise _err(400, "invalid_request", f"{TITLE} rejected the request: {text}")
            if r.status_code >= 400:
                raise _err(502, "unavailable", f"{TITLE} error: {google_oauth.error_text(r)}")
            if not r.content:
                return {}
            try:
                data = r.json()
            except ValueError as e:
                raise _err(502, "unavailable", f"{TITLE} returned an unreadable response") from e
            if not isinstance(data, dict):
                raise _err(502, "unavailable", f"{TITLE} returned an unexpected response")
            return data


# --------------------------------------------------------------------------- connection


async def is_connected(user_id: int) -> bool:
    row = _row(user_id)
    return bool(row and (row.token or {}).get("access_token"))


def account_summary(user_id: int) -> dict | None:
    row = _row(user_id)
    if row and (row.token or {}).get("access_token"):
        return {"email": row.email}
    return None


async def get_profile(user_id: int) -> dict:
    row = _row(user_id)
    if row is None:
        raise _not_connected()
    if row.email:
        return {"email": row.email}
    email = await google_oauth.userinfo_email(await _access_token(user_id))
    if email:
        _save(user_id, {}, email)
    return {"email": email}


async def disconnect(user_id: int) -> None:
    row = _row(user_id)
    if row is None:
        return
    tok = (row.token or {}).get("refresh_token") or (row.token or {}).get("access_token")
    if tok:
        await google_oauth.revoke(tok)
    _delete(user_id)


# --------------------------------------------------------------------------- helpers


def sheet_ref(title: str) -> str:
    """A sheet title as an A1 range prefix: quoted, with single quotes doubled ('Jon''s data')."""
    return "'" + str(title).replace("'", "''") + "'"


_CELLS_ONLY = re.compile(r"^\$?[A-Za-z]{0,3}\$?\d*(:\$?[A-Za-z]{0,3}\$?\d*)?$")


def _norm_range(a1: str) -> str:
    """`Sales 2026` (a bare tab name, maybe with spaces) → `'Sales 2026'`; ranges with `!`, quoted names
    and plain cell ranges (`A1:C5`, applied to the first tab) pass unchanged."""
    a1 = (a1 or "").strip()
    cells_only = bool(_CELLS_ONLY.match(a1)) and (":" in a1 or any(ch.isdigit() for ch in a1))
    if not a1 or "!" in a1 or a1.startswith("'") or cells_only:
        return a1
    return sheet_ref(a1)


def _drive_literal(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


def _cell(v: Any) -> str:
    s = "" if v is None else str(v)
    return s if len(s) <= MAX_CELL_CHARS else s[: MAX_CELL_CHARS - 1] + "…"


_ID_CHARS = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


def _sid(spreadsheet_id: str) -> str:
    """Defensive check of an id that goes into the URL path (the strict 20..100 rule is in schemas.py)."""
    sid = str(spreadsheet_id or "").strip()
    if not _ID_CHARS.match(sid):
        raise _err(400, "invalid_request", "Invalid spreadsheet id")
    return sid


def _values_url(spreadsheet_id: str, a1: str, suffix: str = "") -> str:
    return f"{SHEETS_API}/{_sid(spreadsheet_id)}/values/{quote(a1, safe='')}{suffix}"


def _rows_arg(rows: Any) -> list[list[Any]]:
    """Validate the rows the model or the app passed: a list of lists of scalars."""
    if not isinstance(rows, list) or not rows:
        raise _err(400, "empty_rows", "There are no rows to write")
    if len(rows) > MAX_WRITE_ROWS:
        raise _err(400, "invalid_request", f"At most {MAX_WRITE_ROWS} rows per call")
    out: list[list[Any]] = []
    for row in rows:
        if not isinstance(row, list):
            row = [row]
        out.append([v if isinstance(v, (int, float, bool)) or v is None else str(v) for v in row])
    return out


def _value_input(value: str | None) -> str:
    # USER_ENTERED parses numbers, dates and formulas as if typed in the UI (=IMPORTXML(...) would run), so it
    # is opt-in only; RAW (the default, also for anything unknown) stores values as given.
    return "USER_ENTERED" if str(value or "").strip().upper() == "USER_ENTERED" else "RAW"


def _url(spreadsheet_id: str) -> str:
    return f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"


# --------------------------------------------------------------------------- read


async def list_spreadsheets(user_id: int, q: str | None = None, page_token: str | None = None,
                            page_size: int = 30) -> dict:
    """The user's spreadsheets (own and shared with them), most recently modified first."""
    query = f"mimeType = '{SPREADSHEET_MIME}' and trashed = false"
    if q and q.strip():
        query += f" and name contains '{_drive_literal(q.strip())}'"
    params = {
        "q": query,
        "pageSize": max(1, min(int(page_size or 30), 100)),
        "orderBy": "modifiedTime desc",
        "fields": "nextPageToken,files(id,name,modifiedTime,webViewLink,owners(displayName,emailAddress))",
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
    }
    if page_token:
        params["pageToken"] = page_token
    data = await _api(user_id, "GET", DRIVE_FILES, params=params)
    items = []
    for f in data.get("files") or []:
        owner = (f.get("owners") or [{}])[0] or {}
        items.append({
            "id": f.get("id"),
            "name": f.get("name") or "",
            "modified_time": f.get("modifiedTime"),
            "url": f.get("webViewLink") or _url(f.get("id", "")),
            "owner": owner.get("displayName") or owner.get("emailAddress"),
        })
    return {"items": items, "next_page_token": data.get("nextPageToken")}


async def get_spreadsheet(user_id: int, spreadsheet_id: str) -> dict:
    """Title, link and the tabs (sheets) with their size."""
    data = await _api(user_id, "GET", f"{SHEETS_API}/{_sid(spreadsheet_id)}", params={
        "fields": "spreadsheetId,spreadsheetUrl,properties(title,locale,timeZone),"
                  "sheets(properties(sheetId,title,index,sheetType,gridProperties(rowCount,columnCount)))",
    })
    sheets = []
    for s in data.get("sheets") or []:
        p = s.get("properties") or {}
        grid = p.get("gridProperties") or {}
        sheets.append({
            "id": p.get("sheetId"),
            "title": p.get("title") or "",
            "index": p.get("index"),
            "type": p.get("sheetType"),
            "row_count": grid.get("rowCount"),
            "column_count": grid.get("columnCount"),
        })
    props = data.get("properties") or {}
    return {
        "id": data.get("spreadsheetId") or spreadsheet_id,
        "title": props.get("title") or "",
        "url": data.get("spreadsheetUrl") or _url(spreadsheet_id),
        "time_zone": props.get("timeZone"),
        "sheets": sheets,
    }


async def read_range(user_id: int, spreadsheet_id: str, a1: str, max_rows: int = 100) -> dict:
    """Cell values of an A1 range (`'Sheet 1'!A1:F20`, `Sheet1`, `Sheet1!1:50`), as displayed in the UI,
    trimmed to `max_rows` rows, MAX_READ_COLS columns and MAX_CELL_CHARS per cell."""
    if not (a1 or "").strip():
        raise _err(400, "invalid_range", "A range is required, e.g. Sheet1!A1:D20")
    max_rows = max(1, min(int(max_rows or 100), MAX_READ_ROWS))
    data = await _api(user_id, "GET", _values_url(spreadsheet_id, _norm_range(a1)), params={
        "majorDimension": "ROWS",
        "valueRenderOption": "FORMATTED_VALUE",
    })
    values = data.get("values") or []
    rows = [[_cell(v) for v in (row or [])[:MAX_READ_COLS]] for row in values[:max_rows]]
    width = max((len(r) for r in rows), default=0)
    return {
        "range": data.get("range") or a1,
        "items": rows,
        "row_count": len(values),
        "column_count": width,
        "truncated": len(values) > max_rows or any(len(r or []) > MAX_READ_COLS for r in values[:max_rows]),
    }


async def preview(user_id: int, spreadsheet_id: str, sheet_title: str, rows: int = 50) -> dict:
    """The first `rows` rows of one tab, for the app's read-only table."""
    rows = max(1, min(int(rows or 50), 200))
    return await read_range(user_id, spreadsheet_id, f"{sheet_ref(sheet_title)}!1:{rows}", max_rows=rows)


# --------------------------------------------------------------------------- write (gated in tools.py)


async def append_rows(user_id: int, spreadsheet_id: str, a1: str, rows: Any, value_input: str | None = None) -> dict:
    """Add rows after the last row of the table found in `a1` (a sheet name is enough)."""
    values = _rows_arg(rows)
    if not (a1 or "").strip():
        raise _err(400, "invalid_range", "A range is required, e.g. Sheet1 or Sheet1!A1")
    data = await _api(
        user_id, "POST", _values_url(spreadsheet_id, _norm_range(a1), ":append"),
        params={"valueInputOption": _value_input(value_input), "insertDataOption": "INSERT_ROWS"},
        json={"majorDimension": "ROWS", "values": values},
    )
    upd = data.get("updates") or {}
    return {
        "status": "ok",
        "spreadsheet_id": spreadsheet_id,
        "updated_range": upd.get("updatedRange"),
        "updated_rows": upd.get("updatedRows"),
        "updated_cells": upd.get("updatedCells"),
        "url": _url(spreadsheet_id),
    }


async def update_range(user_id: int, spreadsheet_id: str, a1: str, rows: Any, value_input: str | None = None) -> dict:
    """Overwrite the cells of `a1` starting at its top-left cell."""
    values = _rows_arg(rows)
    if not (a1 or "").strip():
        raise _err(400, "invalid_range", "A range is required, e.g. Sheet1!B2")
    data = await _api(
        user_id, "PUT", _values_url(spreadsheet_id, _norm_range(a1)),
        params={"valueInputOption": _value_input(value_input)},
        json={"majorDimension": "ROWS", "values": values},
    )
    return {
        "status": "ok",
        "spreadsheet_id": spreadsheet_id,
        "updated_range": data.get("updatedRange"),
        "updated_rows": data.get("updatedRows"),
        "updated_cells": data.get("updatedCells"),
        "url": _url(spreadsheet_id),
    }


async def create_spreadsheet(user_id: int, title: str, sheet_title: str | None = None, rows: Any = None,
                             value_input: str | None = None) -> dict:
    """A new spreadsheet in the user's Drive, optionally filled with `rows` from A1 of its first tab."""
    title = (title or "").strip()[:255] or "Untitled spreadsheet"
    tab = (sheet_title or "").strip()[:100] or "Sheet1"
    values = _rows_arg(rows) if rows else None
    data = await _api(user_id, "POST", SHEETS_API, params={
        "fields": "spreadsheetId,spreadsheetUrl,properties(title),sheets(properties(title))",
    }, json={"properties": {"title": title}, "sheets": [{"properties": {"title": tab}}]})
    sid = data.get("spreadsheetId")
    if not sid:
        raise _err(502, "unavailable", f"{TITLE} did not return the new spreadsheet")
    tab = ((data.get("sheets") or [{}])[0].get("properties") or {}).get("title") or tab
    out = {
        "status": "ok",
        "id": sid,
        "title": (data.get("properties") or {}).get("title") or title,
        "url": data.get("spreadsheetUrl") or _url(sid),
        "sheet": tab,
    }
    if values:
        written = await update_range(user_id, sid, f"{sheet_ref(tab)}!A1", values, value_input)
        out["updated_range"] = written.get("updated_range")
        out["updated_rows"] = written.get("updated_rows")
    return out
