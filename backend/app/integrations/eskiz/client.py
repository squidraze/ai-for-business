"""Eskiz.uz SMS gateway client (https://notify.eskiz.uz/api).

Official docs: the Postman collection "СМС шлюз от Eskiz.uz"
(https://documenter.getpostman.com/view/663428/RzfmES4z). The user connects with the
email and password of their Eskiz cabinet:

- `POST /auth/login` (form: email, password) → `{"message": "token_generated", "data": {"token"}}`;
  the token lives 30 days and is sent as `Authorization: Bearer <token>`.
- `PATCH /auth/refresh` → a new token in the same shape.

When a call answers 401 we refresh the token, and if that fails log in again with the stored
password — under a per-user lock, so parallel requests don't log in twice. Nothing in .env.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.base import UserLocks, http_client, utcnow
from app.integrations.eskiz.models import EskizConnection
from app.integrations.errors import IntegrationError, NotConnected, common_messages, register_messages

log = logging.getLogger("integrations.eskiz")

ID = "eskiz"
TITLE = "Eskiz SMS"
NOT_CONNECTED = "Eskiz SMS is not connected"
BASE_URL = "https://notify.eskiz.uz/api"
TIMEOUT = 15
# Documented token lifetime is 30 days; refresh a bit earlier so a call rarely meets an expired one.
TOKEN_REFRESH_AFTER = timedelta(days=25)
# Eskiz's own default sender id; every account can send from it (the docs' examples use it).
DEFAULT_SENDER = "4546"
# The only texts a test (not yet activated) account may send — from the collection description.
TEST_TEXTS = ("Это тест от Eskiz", "Bu Eskiz dan test", "This is test from Eskiz")
MAX_BATCH = 100
MAX_TEXT = 1000  # our own sanity cap: ~15 SMS parts in Cyrillic
HISTORY_PAGE = 20  # the API allows page_size 20..200
MAX_PAGE = 1000  # our cap on the history page number (schemas.PAGE_MAX)
# Eskiz dates are local Tashkent time (UTC+5, no DST).
# TODO(verify): the docs show "%Y-%m-%d %H:%M" for start_date / to_date but not the timezone.
TASHKENT = timezone(timedelta(hours=5))

# TODO(verify): the docs don't state a rate limit; keep this process polite.
_sem = asyncio.Semaphore(4)
_locks = UserLocks()

register_messages({
    **common_messages(ID, TITLE),
    "eskiz_invalid_credentials": "Eskiz didn't accept this email and password",
    "eskiz_invalid_phone": "This is not a valid Uzbek mobile number (expected 998XXXXXXXXX)",
    "eskiz_too_many_recipients": f"Too many recipients: at most {MAX_BATCH} per batch",
    "eskiz_empty_message": "The SMS text is empty",
    "eskiz_message_too_long": f"The SMS text is too long (max {MAX_TEXT} characters)",
    "eskiz_send_failed": "Eskiz refused to send the SMS",
    "eskiz_unknown_sender": "This sender name is not registered on the Eskiz account",
    "eskiz_invalid_sms_id": "Expected an Eskiz SMS id (digits) or a request id (UUID)",
})


def _err(status_code: int, code: str, message: str | None = None) -> IntegrationError:
    return IntegrationError(status_code, f"{ID}_{code}", message)


# ----------------------------------------------------------------------------- storage


def _row(user_id: int) -> EskizConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(EskizConnection).where(EskizConnection.user_id == user_id))


def _require(user_id: int) -> EskizConnection:
    row = _row(user_id)
    if row is None or not row.email or not row.password:
        raise NotConnected(ID, NOT_CONNECTED)
    return row


def _save_token(user_id: int, token: str) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(EskizConnection).where(EskizConnection.user_id == user_id))
        if row is not None:
            row.token = token
            row.token_issued_at = utcnow()
            db.commit()


def _update_account(user_id: int, **fields: Any) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(EskizConnection).where(EskizConnection.user_id == user_id))
        if row is not None:
            row.account = {**(row.account or {}), **fields}
            db.commit()


async def is_connected(user_id: int) -> bool:
    return _row(user_id) is not None


def account_summary(user_id: int) -> dict | None:
    """{email, name, balance} — the balance as of the last time we read it (connect / balance call)."""
    row = _row(user_id)
    return row.account if row else None


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)  # SQLite drops the tz


# ----------------------------------------------------------------------------- transport


def _message(r: httpx.Response) -> str:
    """The provider's own error text. TODO(verify): the docs don't describe the error shape;
    Eskiz answers JSON with `message` (sometimes `data`/`errors`) as far as we can tell."""
    try:
        data = r.json()
    except ValueError:
        return (r.text or "")[:200] or f"HTTP {r.status_code}"
    if isinstance(data, dict):
        for key in ("message", "error", "errors", "data"):
            value = data.get(key)
            if value:
                return str(value)[:300]
    return str(data)[:300]


async def _raw(method: str, path: str, token: str | None = None, **kwargs: Any) -> httpx.Response:
    """One HTTP call with 429 retries; network errors and timeouts become `eskiz_unavailable`."""
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with _sem:
        for attempt in range(3):
            try:
                async with http_client(TIMEOUT) as http:
                    r = await http.request(method, f"{BASE_URL}{path}", headers=headers, **kwargs)
            except httpx.HTTPError as e:
                raise _err(502, "unavailable", f"Eskiz is unreachable: {type(e).__name__}") from e
            if r.status_code == 429 and attempt < 2:
                await asyncio.sleep(1.0 + attempt)
                continue
            if r.status_code == 429:
                raise _err(429, "rate_limited")
            if r.status_code >= 500:
                raise _err(502, "unavailable", f"Eskiz error (HTTP {r.status_code}): {_message(r)}")
            return r
    raise _err(429, "rate_limited")  # pragma: no cover


def _token_from(r: httpx.Response) -> str | None:
    try:
        data = r.json()
    except ValueError:
        return None
    token = ((data or {}).get("data") or {}).get("token") if isinstance(data, dict) else None
    return token if isinstance(token, str) and token else None


async def _login(email: str, password: str) -> str:
    r = await _raw("POST", "/auth/login", data={"email": email, "password": password})
    token = _token_from(r) if r.status_code < 400 else None
    if token is None:
        # TODO(verify): wrong credentials come back as 401 (sometimes 400/422) with a `message`.
        if r.status_code < 400 or r.status_code in (400, 401, 403, 404, 422):
            raise _err(400, "invalid_credentials", f"Eskiz rejected the login: {_message(r)}")
        raise _err(400, "invalid_request", f"Eskiz login: {_message(r)}")
    return token


async def _refresh(token: str) -> str | None:
    try:
        r = await _raw("PATCH", "/auth/refresh", token=token)
    except IntegrationError:
        return None
    return _token_from(r) if r.status_code < 400 else None


async def _fresh_token(user_id: int, stale: str | None) -> str:
    """A working token: refresh `stale` or log in again. Runs under the user's lock; if another
    request already replaced the token meanwhile, that one is used."""
    async with _locks(user_id):
        row = _require(user_id)
        if row.token and row.token != stale:
            return row.token
        token = await _refresh(stale) if stale else None
        if token is None:
            try:
                token = await _login(row.email, row.password)
            except IntegrationError as e:
                if e.code == f"{ID}_invalid_credentials":
                    # the password was changed in the cabinet: the connection is dead
                    raise NotConnected(ID, "Eskiz no longer accepts the saved password — reconnect Eskiz SMS") from e
                raise
        _save_token(user_id, token)
        return token


async def _call(user_id: int, method: str, path: str, **kwargs: Any) -> Any:
    row = _require(user_id)
    token = row.token
    issued = _aware(row.token_issued_at)
    if not token or (issued and utcnow() - issued > TOKEN_REFRESH_AFTER):
        token = await _fresh_token(user_id, token)
    r = await _raw(method, path, token=token, **kwargs)
    if r.status_code == 401:
        token = await _fresh_token(user_id, token)
        r = await _raw(method, path, token=token, **kwargs)
        if r.status_code == 401:
            raise NotConnected(ID, "Eskiz rejected the saved credentials — reconnect Eskiz SMS")
    if r.status_code == 403:
        raise _err(403, "forbidden", f"Eskiz refused access: {_message(r)}")
    if r.status_code == 404:
        raise _err(404, "not_found", f"Eskiz: {_message(r)}")
    if r.status_code >= 400:
        raise _err(400, "invalid_request", f"Eskiz: {_message(r)}")
    try:
        return r.json()
    except ValueError as e:
        raise _err(502, "unavailable", "Eskiz answered with something that is not JSON") from e


# ----------------------------------------------------------------------------- connect


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


async def connect(user_id: int, email: str, password: str) -> dict:
    email = (email or "").strip()
    if not email or not password:
        raise _err(400, "invalid_credentials", "Enter the email and password of your Eskiz account")
    token = await _login(email, password)
    r = await _raw("GET", "/auth/user", token=token)
    data = {}
    if r.status_code < 400:
        try:
            data = (r.json() or {}).get("data") or {}
        except ValueError:
            data = {}
    account = {
        "email": data.get("email") or email,
        "name": data.get("name") or None,
        "status": data.get("status") or None,
        "balance": _num(data.get("balance")),
    }
    with SessionLocal() as db:
        row = db.scalar(select(EskizConnection).where(EskizConnection.user_id == user_id))
        if row is None:
            row = EskizConnection(user_id=user_id, email=email, password=password)
            db.add(row)
        row.email = email
        row.password = password
        row.token = token
        row.token_issued_at = utcnow()
        row.account = account
        db.commit()
    return {"status": "ok", "account": account}


async def disconnect(user_id: int) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(EskizConnection).where(EskizConnection.user_id == user_id))
        if row is not None:
            db.delete(row)
            db.commit()


# ----------------------------------------------------------------------------- reads


async def get_user(user_id: int) -> dict:
    data = (await _call(user_id, "GET", "/auth/user") or {}).get("data") or {}
    out = {
        "id": data.get("id"),
        "email": data.get("email"),
        "name": data.get("name"),
        "status": data.get("status"),  # "active" once the account is activated
        "is_vip": data.get("is_vip"),
        "balance": _num(data.get("balance")),
        "created_at": data.get("created_at"),
    }
    _update_account(user_id, email=out["email"] or None, name=out["name"], status=out["status"], balance=out["balance"])
    return out


async def get_balance(user_id: int) -> dict:
    data = await _call(user_id, "GET", "/user/get-limit")
    balance = _num(((data or {}).get("data") or {}).get("balance"))
    _update_account(user_id, balance=balance)
    # TODO(verify): the docs don't name the unit; the cabinet shows the balance in UZS (so'm).
    return {"balance": balance, "currency": "UZS"}


async def list_nicks(user_id: int) -> list[str]:
    data = await _call(user_id, "GET", "/nick/me")
    if isinstance(data, list):
        return [str(n) for n in data if n]
    # TODO(verify): the docs show a bare list; tolerate a wrapped one too
    inner = (data or {}).get("data") if isinstance(data, dict) else None
    return [str(n) for n in inner or [] if n] if isinstance(inner, list) else []


TEMPLATE_STATUS = {
    "moderation": "on moderation",
    "inproccess": "in review",
    "service": "approved (service)",
    "reklama": "approved (advertising)",
    "rejected": "rejected",
}


async def list_templates(user_id: int) -> list[dict]:
    data = await _call(user_id, "GET", "/user/templates")
    rows = (data or {}).get("result") if isinstance(data, dict) else None
    out = []
    for t in rows or []:
        if not isinstance(t, dict):
            continue
        text = t.get("original_text") or t.get("template") or ""
        out.append({
            "id": t.get("id"),
            "text": text[:500],
            "status": t.get("status"),
            "status_text": TEMPLATE_STATUS.get(t.get("status") or "", t.get("status")),
        })
    return out


def _period(days: int | None, start: str | None, end: str | None) -> tuple[str, str]:
    """`%Y-%m-%d %H:%M` bounds in Tashkent time. `start`/`end` accept YYYY-MM-DD or YYYY-MM-DD HH:MM."""

    def parse(value: str, end_of_day: bool) -> datetime:
        value = value.strip()
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(value[:16] if "%H" in fmt else value[:10], fmt)
                if fmt == "%Y-%m-%d" and end_of_day:
                    dt = dt.replace(hour=23, minute=59)
                return dt
            except ValueError:
                continue
        raise _err(400, "invalid_request", f"Bad date '{value}', expected YYYY-MM-DD")

    now = datetime.now(TASHKENT).replace(tzinfo=None)
    to_dt = parse(end, True) if end else now
    from_dt = parse(start, False) if start else to_dt - timedelta(days=max(1, min(int(days or 30), 366)))
    if from_dt > to_dt:
        raise _err(400, "invalid_request", "The start date must be before the end date")
    return from_dt.strftime("%Y-%m-%d %H:%M"), to_dt.strftime("%Y-%m-%d %H:%M")


def _message_view(m: dict, text_limit: int | None = None) -> dict:
    text = m.get("message") or ""
    if text_limit and len(text) > text_limit:
        text = text[:text_limit] + "…"
    price = _num(m.get("price"))
    parts = m.get("parts_count")
    total = _num(m.get("total_price"))
    if total is None and price is not None and isinstance(parts, int):
        total = price * parts  # docs: full cost = price * parts_count
    return {
        "id": str(m.get("id") or m.get("request_id") or ""),
        "request_id": m.get("request_id"),
        "to": str(m.get("to") or ""),
        "text": text,
        "status": m.get("status") or None,  # NEW / ACCEPTED / DELIVERED / REJECTED ...
        "sender": m.get("nick") or None,
        "parts": parts,
        "cost": total,
        "is_ad": m.get("is_ad"),
        "sent_at": m.get("sent_at") or m.get("created_at"),
        "delivered_at": m.get("delivery_sm_at"),
    }


async def history(
    user_id: int,
    days: int | None = 30,
    start: str | None = None,
    end: str | None = None,
    page: int = 1,
    page_size: int = HISTORY_PAGE,
    status: str | None = None,
    text_limit: int | None = None,
) -> dict:
    """Sent SMS for a period, newest first as Eskiz returns them, paged (`next` = next page or null)."""
    start_date, to_date = _period(days, start, end)
    params: dict[str, Any] = {"page": max(1, min(int(page or 1), MAX_PAGE))}
    if status:
        params["status"] = status  # TODO(verify): the `status` query filter's accepted values aren't documented
    data = await _call(
        user_id,
        "POST",
        "/message/sms/get-user-messages",
        params=params,
        data={
            "start_date": start_date,
            "to_date": to_date,
            "page_size": str(max(20, min(int(page_size or HISTORY_PAGE), 200))),
            "count": "0",
        },
    )
    body = (data or {}).get("data") if isinstance(data, dict) else None
    body = body if isinstance(body, dict) else {}
    rows = body.get("result") or []
    items = [_message_view(m, text_limit) for m in rows if isinstance(m, dict)]
    current = body.get("current_page") or params["page"]
    has_next = bool(body.get("next_page_url")) or (
        isinstance(body.get("last_page"), int) and current < body["last_page"]
    )
    return {
        "items": items,
        "next": current + 1 if has_next else None,
        "total": body.get("total"),
        "start_date": start_date,
        "to_date": to_date,
    }


async def message_status(user_id: int, message_id: str) -> dict:
    """One SMS by its Eskiz id or by the request UUID returned by send (UUIDs: last 30 days)."""
    message_id = str(message_id or "").strip()
    if not _SMS_ID.match(message_id):  # it goes into the URL path: nothing like '../' or '?x='
        raise _err(400, "invalid_sms_id")
    data = await _call(user_id, "GET", f"/message/sms/status_by_id/{message_id}")
    m = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(m, dict) or not m:
        raise _err(404, "not_found", f"SMS {message_id} not found")
    return _message_view(m)


# ----------------------------------------------------------------------------- phones & sending

_UZ_MOBILE = re.compile(r"^998\d{9}$")
_SMS_ID = re.compile(r"^(?:[0-9]{1,20}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$")
_USER_SMS_ID = re.compile(r"^[A-Za-z0-9_-]{1,12}$")  # docs: user_sms_id max 12 characters
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")  # control characters except \n
_PHONE_CHARS = re.compile(r"^[\d\s()+\-.]*$")


def normalize_phone(raw: Any) -> str:
    """'+998 (90) 123-45-67', '90 123 45 67', '998901234567' → '998901234567'; anything else raises."""
    text = str(raw or "").strip()
    digits = re.sub(r"\D", "", text)
    if not _PHONE_CHARS.match(text):
        digits = ""  # letters or other junk: never guess a number out of what is left
    elif "+" in text:
        pass  # an explicit international form must already carry 998
    elif len(digits) == 9:  # local number without the country code
        digits = "998" + digits
    elif len(digits) == 14 and digits.startswith("00998"):
        digits = digits[2:]
    if not _UZ_MOBILE.match(digits):
        raise _err(400, "invalid_phone", f"'{raw}' is not a valid Uzbek mobile number (expected 998XXXXXXXXX)")
    return digits


def normalize_phones(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = re.split(r"[,;\n]+", raw)
    if not isinstance(raw, list):
        raise _err(400, "invalid_request", "phones must be a list of numbers")
    out: list[str] = []
    bad: list[str] = []
    for p in raw:
        if not str(p or "").strip():
            continue
        try:
            n = normalize_phone(p)
        except IntegrationError:
            bad.append(str(p))
            continue
        if n not in out:
            out.append(n)
    if bad:
        raise _err(400, "invalid_phone", f"Not valid Uzbek mobile numbers (expected 998XXXXXXXXX): {', '.join(bad[:10])}")
    if not out:
        raise _err(400, "invalid_request", "No phone numbers given")
    if len(out) > MAX_BATCH:
        raise _err(400, "too_many_recipients", f"{len(out)} recipients; at most {MAX_BATCH} per batch")
    return out


def check_text(text: Any) -> str:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise _err(400, "empty_message")
    if len(text) > MAX_TEXT:
        raise _err(400, "message_too_long")
    if _CONTROL.search(text):
        raise _err(400, "invalid_request", "The SMS text contains control characters")
    return text


async def _sender(user_id: int, sender: str | None) -> str:
    """The `from` of a send. An explicit sender must be Eskiz's default or one of the account's
    registered nicks (checked against /nick/me, before anything is sent); none → the first nick."""
    sender = (sender or "").strip()
    if sender == DEFAULT_SENDER:
        return sender
    if sender:
        nicks = await list_nicks(user_id)  # provider errors propagate: never send from a guessed name
        for nick in nicks:
            if nick == sender or nick.casefold() == sender.casefold():
                return nick
        allowed = ", ".join([*nicks[:10], DEFAULT_SENDER])
        raise IntegrationError(
            400, f"{ID}_unknown_sender",
            f"'{sender[:20]}' is not a sender name of this Eskiz account (allowed: {allowed})",
            field="sender",
        )
    try:
        nicks = await list_nicks(user_id)
    except IntegrationError:
        nicks = []
    return nicks[0] if nicks else DEFAULT_SENDER


def _send_error(e: IntegrationError) -> IntegrationError:
    hint = (
        " Eskiz sends only texts that match an approved template; a test account can send only "
        f"the fixed test texts ({' / '.join(TEST_TEXTS)})."
    )
    return _err(400, "send_failed", f"{e.message}.{hint}")


async def send_sms(user_id: int, phone: str, text: str, sender: str | None = None) -> dict:
    to = normalize_phone(phone)
    text = check_text(text)
    nick = await _sender(user_id, sender)
    try:
        data = await _call(
            user_id, "POST", "/message/sms/send", data={"mobile_phone": to, "message": text, "from": nick}
        )
    except IntegrationError as e:
        if e.code == f"{ID}_invalid_request":
            raise _send_error(e) from e
        raise
    data = data if isinstance(data, dict) else {}
    return {"request_id": data.get("id"), "status": data.get("status"), "message": data.get("message"),
            "to": to, "sender": nick}


async def send_batch(user_id: int, phones: Any, text: str, sender: str | None = None) -> dict:
    numbers = normalize_phones(phones)
    text = check_text(text)
    nick = await _sender(user_id, sender)
    dispatch_id = int(time.time() * 1000) % 2_000_000_000 or 1
    payload = {
        # user_sms_id: max 12 characters per the docs
        "messages": [{"user_sms_id": f"fb{i}", "to": int(n), "text": text} for i, n in enumerate(numbers)],
        "from": nick,
        "dispatch_id": dispatch_id,
    }
    # defensive: the ids are ours, but a bad one would make Eskiz drop the whole batch
    if not all(_USER_SMS_ID.match(m["user_sms_id"]) for m in payload["messages"]) or not 0 < dispatch_id < 2**31:
        raise _err(400, "invalid_request", "Bad dispatch_id / user_sms_id")  # pragma: no cover
    try:
        data = await _call(user_id, "POST", "/message/sms/send-batch", json=payload)
    except IntegrationError as e:
        if e.code == f"{ID}_invalid_request":
            raise _send_error(e) from e
        raise
    data = data if isinstance(data, dict) else {}
    return {"request_id": data.get("id"), "dispatch_id": dispatch_id, "status": data.get("message"),
            "recipients": len(numbers), "sender": nick}
