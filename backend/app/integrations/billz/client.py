"""BILLZ (retail POS and inventory, Uzbekistan) over its public REST API.

Docs (checked 2026-11-30): https://docs.billz.io/en/
- Auth: https://docs.billz.io/en/concepts/auth/ · login
  https://docs.billz.io/en/reference/api/operations/post_v1_auth_login/ · refresh
  https://docs.billz.io/en/reference/api/operations/post_v2_auth_refresh/
- Errors and limits: https://docs.billz.io/en/reference/errors/

The user creates an integration key (Settings → Company → Integration keys → New key) and pastes it.
We exchange it for a token pair: `POST /v1/auth/login {"secret_token"}` →
`{code, message, error, data: {access_token, refresh_token, token_type, expires_in}}`
(access ≈ 15 days, refresh ≈ 30 days). Every call sends `Authorization: Bearer <access>` and the
static integration `platform-id` header (required for refresh, optional elsewhere).

The refresh token is ONE-TIME: `POST /v2/auth/refresh {"refresh_token"}` rotates the pair, and
reusing a spent refresh token revokes the whole session family (400 invalid_grant "token reuse
detected"). So refreshing runs under a per-user lock, the new pair is committed to the database
before anything uses it, and when a refresh fails we log in again with the stored key instead of
retrying the refresh. The lock is per process: run one backend worker per user, or move it to the
database before scaling out.

Limits: about 2 requests per second per IP, shared by all clients of the platform; 429 means
"back off exponentially". Errors come as `{code, message, error, data}`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.base import UserLocks, http_client
from app.integrations.billz.models import BillzConnection
from app.integrations.billz.schemas import RANGE_MAX_DAYS, SHOP_IDS_MAX, UUID_RE
from app.integrations.errors import IntegrationError, NotConnected, common_messages, register_messages

log = logging.getLogger("integrations.billz")

ID = "billz"
TITLE = "BILLZ"
NOT_CONNECTED = "BILLZ is not connected"
BASE_URL = "https://api-admin.billz.ai"
# Documented static platform id for integrations (same value in every operation's header table).
PLATFORM_ID = "7d4a4c38-dd84-4902-b744-0488b80a4c01"
TIMEOUT = 10.0
PAGE = 30
# Uzbekistan has no DST: "today" for the user is UTC+5.
TZ = timezone(timedelta(hours=5))
# Refresh a little before the access token actually expires.
EXPIRY_MARGIN = timedelta(minutes=5)
# low_stock scans pages of 100 products; never more than this many per call.
MAX_SCAN_PAGES = 20

register_messages({
    **common_messages(ID, TITLE),
    "billz_invalid_key": "BILLZ didn't accept this integration key",
    "billz_key_disabled": "This BILLZ integration key is disabled or expired",
    "billz_company_blocked": "The company is blocked in BILLZ",
})

_locks = UserLocks()

# ~2 requests/s per IP, shared by everything this server sends to BILLZ.
_MIN_INTERVAL = 0.5
_throttle_lock = asyncio.Lock()
_last_call = 0.0


def _err(status_code: int, code: str, message: str) -> IntegrationError:
    return IntegrationError(status_code, f"{ID}_{code}", message)


async def _throttle() -> None:
    global _last_call
    async with _throttle_lock:
        wait = _last_call + _MIN_INTERVAL - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _last_call = time.monotonic()


def _headers(token: str | None = None) -> dict[str, str]:
    h = {"platform-id": PLATFORM_ID, "Accept": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _body(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {"data": data}


def _error_text(data: dict, r: httpx.Response) -> str:
    """`{code, message, error}` or `{error: {code, message}}` → one readable line."""
    err = data.get("error")
    if isinstance(err, dict):
        err = err.get("message") or err.get("code")
    parts = [str(x) for x in (data.get("message"), err) if x not in (None, "", 0)]
    return " — ".join(dict.fromkeys(parts)) or f"HTTP {r.status_code}"


async def _send(method: str, path: str, *, token: str | None = None, params: dict | None = None,
                json: dict | None = None, retry_5xx: bool = True) -> httpx.Response:
    """One HTTP call with throttling and backoff on 429 / 5xx. Returns the final response.

    `retry_5xx=False` for calls that must not be sent twice: after a 5xx BILLZ may already
    have processed the request (a 429 is a refusal before processing, so it is always safe)."""
    clean = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    for attempt in range(3):
        await _throttle()
        try:
            async with http_client(TIMEOUT) as http:
                r = await http.request(method, f"{BASE_URL}{path}", params=clean, json=json, headers=_headers(token))
        except httpx.TimeoutException as e:
            raise _err(504, "unavailable", "BILLZ did not answer in time") from e
        except httpx.HTTPError as e:
            raise _err(502, "unavailable", f"BILLZ is unreachable: {type(e).__name__}") from e
        if r.status_code == 429 and attempt < 2:
            await asyncio.sleep(1.0 * (2**attempt))
            continue
        if r.status_code >= 500 and attempt < 1 and retry_5xx:
            await asyncio.sleep(1.0)
            continue
        return r
    return r


def _raise_for(r: httpx.Response, data: dict, what: str) -> None:
    """Map a BILLZ error answer to an IntegrationError (401 is handled by the caller)."""
    text = _error_text(data, r)
    low = text.lower()
    if r.status_code == 429:
        raise _err(429, "rate_limited", "BILLZ rate limit, try again in a few seconds")
    if r.status_code == 403:
        if "blocked" in low:
            raise _err(403, "company_blocked", f"The company is blocked in BILLZ ({text})")
        raise _err(403, "forbidden",
                   f"The BILLZ integration key has no permission for {what}. Enable it in BILLZ: "
                   f"Settings → Company → Integration keys → the key's role. ({text})")
    if r.status_code == 404:
        raise _err(404, "not_found", f"Not found in BILLZ: {what}")
    if r.status_code in (400, 422):
        raise _err(400, "invalid_request", f"BILLZ rejected {what}: {text}")
    if r.status_code >= 500:
        raise _err(502, "unavailable", f"BILLZ failed on {what}: {text}")
    raise _err(502, "unavailable", f"BILLZ {what}: {text}")


# ----------------------------------------------------------------------------- storage


def _row(user_id: int) -> BillzConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(BillzConnection).where(BillzConnection.user_id == user_id))


def _aware(dt: datetime | None) -> datetime | None:
    # SQLite gives naive datetimes back; everything we store is UTC.
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def is_connected(user_id: int) -> bool:
    return _row(user_id) is not None


def account_summary(user_id: int) -> dict | None:
    row = _row(user_id)
    return row.account if row else None


def _save_tokens(user_id: int, pair: dict, *, secret: str | None = None, account: dict | None = None) -> None:
    """Persist a fresh token pair (and on connect the key and account) in one commit."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        row = db.scalar(select(BillzConnection).where(BillzConnection.user_id == user_id))
        if row is None:
            if secret is None:
                raise NotConnected(ID, NOT_CONNECTED)  # disconnected while we were refreshing
            row = BillzConnection(user_id=user_id, secret_token=secret)
            db.add(row)
        if secret is not None:
            row.secret_token = secret
        if account is not None:
            row.account = account
        row.access_token = pair["access_token"]
        row.refresh_token = pair.get("refresh_token") or None
        row.access_expires_at = now + timedelta(seconds=int(pair.get("expires_in") or 15 * 86400))
        # The login answer has no refresh lifetime; the docs give 30 days.
        row.refresh_expires_at = now + timedelta(seconds=int(pair.get("refresh_expires_in") or 30 * 86400))
        db.commit()


# ----------------------------------------------------------------------------- auth


async def _login(secret: str) -> dict:
    r = await _send("POST", "/v1/auth/login", json={"secret_token": secret})
    data = _body(r)
    if r.status_code < 400:
        pair = data.get("data") if isinstance(data.get("data"), dict) else data
        if pair.get("access_token"):
            return pair
        raise _err(502, "unavailable", "BILLZ login answered without a token")
    text = _error_text(data, r)
    if r.status_code == 401 and ("not active" in text.lower() or "expired" in text.lower()):
        raise _err(400, "key_disabled", f"This BILLZ integration key is disabled or expired ({text})")
    if r.status_code in (400, 401, 403, 404):
        if "blocked" in text.lower():
            raise _err(403, "company_blocked", f"The company is blocked in BILLZ ({text})")
        raise _err(400, "invalid_key", f"BILLZ didn't accept the integration key ({text})")
    _raise_for(r, data, "login")
    raise AssertionError("unreachable")


async def _refresh(refresh_token: str) -> dict | None:
    """Rotate the pair. None when the refresh token is unusable (spent, revoked, expired)."""
    # never resend a one-time token after a 5xx: BILLZ may have rotated the pair already,
    # and reuse revokes the session. A failed refresh falls back to logging in with the key.
    r = await _send("POST", "/v2/auth/refresh", json={"refresh_token": refresh_token}, retry_5xx=False)
    data = _body(r)
    if r.status_code < 400:
        pair = data.get("data") if isinstance(data.get("data"), dict) else data
        return pair if pair.get("access_token") else None
    if r.status_code in (400, 401, 403):
        log.info("billz refresh rejected: %s", _error_text(data, r))
        return None
    _raise_for(r, data, "token refresh")
    return None


async def _access_token(user_id: int, failed: str | None = None) -> str:
    """A valid access token for the user. `failed` = a token BILLZ just rejected with 401.

    Runs under the user's lock, so the one-time refresh token is never spent twice."""
    async with _locks(user_id):
        row = _row(user_id)
        if row is None or not row.secret_token:
            raise NotConnected(ID, NOT_CONNECTED)
        now = datetime.now(timezone.utc)
        access_exp = _aware(row.access_expires_at)
        if row.access_token and row.access_token != failed and access_exp and access_exp - EXPIRY_MARGIN > now:
            return row.access_token
        if failed and row.access_token and row.access_token != failed:
            return row.access_token  # someone else refreshed while we waited for the lock

        pair = None
        refresh_exp = _aware(row.refresh_expires_at)
        if row.refresh_token and (refresh_exp is None or refresh_exp > now):
            try:
                pair = await _refresh(row.refresh_token)
            except IntegrationError as e:
                # A network error after BILLZ may have rotated the pair: that token is now unsafe to reuse.
                log.info("billz refresh failed (%s), logging in again", e)
                pair = None
        if pair is None:
            try:
                pair = await _login(row.secret_token)
            except IntegrationError as e:
                if e.code in (f"{ID}_invalid_key", f"{ID}_key_disabled"):
                    raise NotConnected(ID, f"{NOT_CONNECTED}: the integration key no longer works ({e}). "
                                           "Connect BILLZ again with a new key.") from e
                raise
        _save_tokens(user_id, pair)
        return pair["access_token"]


async def _call(user_id: int, method: str, path: str, *, params: dict | None = None, json: dict | None = None,
                what: str | None = None) -> Any:
    """An authorised call; refreshes once on 401. Returns the JSON body."""
    what = what or path
    token = await _access_token(user_id)
    for attempt in range(2):
        r = await _send(method, path, token=token, params=params, json=json)
        data = _body(r)
        if r.status_code == 401 and attempt == 0:
            token = await _access_token(user_id, failed=token)
            continue
        if r.status_code == 401:
            raise NotConnected(ID, f"{NOT_CONNECTED}: BILLZ rejected the session ({_error_text(data, r)})")
        if r.status_code >= 400:
            _raise_for(r, data, what)
        return data
    raise AssertionError("unreachable")


# ----------------------------------------------------------------------------- connect


async def _fetch_account(token: str) -> dict:
    """Company name and shop count. Both routes may be off for the key's role — that's not fatal."""
    account: dict = {"company_name": None, "shops_count": None}
    r = await _send("GET", "/v1/company", token=token)
    if r.status_code < 400:
        c = _body(r)
        c = c.get("data") if isinstance(c.get("data"), dict) else c
        account["company_name"] = c.get("name") or c.get("legal_name")
        if isinstance(c.get("shops_count"), int):
            account["shops_count"] = c["shops_count"]
    if account["shops_count"] is None:
        r = await _send("GET", "/v1/shop", token=token, params={"page": 1, "limit": 1})
        if r.status_code < 400:
            count = _body(r).get("count")
            account["shops_count"] = count if isinstance(count, int) else None
    return account


async def connect(user_id: int, secret_key: str) -> dict:
    secret = (secret_key or "").strip()
    if not secret or len(secret) > 4096 or any(ch.isspace() for ch in secret):
        raise _err(400, "invalid_key", "Paste the BILLZ integration key (Settings → Company → Integration keys)")
    async with _locks(user_id):
        pair = await _login(secret)  # a real call: the key works or we stop here
        account = await _fetch_account(pair["access_token"])
        _save_tokens(user_id, pair, secret=secret, account=account)
    return {"status": "ok", "account": account}


async def disconnect(user_id: int) -> None:
    async with _locks(user_id):
        with SessionLocal() as db:
            row = db.scalar(select(BillzConnection).where(BillzConnection.user_id == user_id))
            if row is not None:
                db.delete(row)
                db.commit()


# ----------------------------------------------------------------------------- helpers


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _name(first: Any, last: Any, fallback: Any = None) -> str | None:
    return " ".join(str(x) for x in (first, last) if x) or (str(fallback) if fallback else None)


def _uuid(value: Any, what: str) -> str:
    """Ids go into URLs: only a strict UUID passes (the schemas check first; this is the backstop)."""
    if not isinstance(value, str) or not UUID_RE.fullmatch(value.strip()):
        raise _err(400, "invalid_request", f"{what} must be a BILLZ id (UUID)")
    return value.strip().lower()


def _ids(shop_ids: list[str] | None) -> str | None:
    # TODO(verify): the docs' curl samples send arrays as one comma-separated value
    # (shop_ids=a%2Cb); the schema calls it an array. Test repeated keys if this is rejected.
    ids = list(dict.fromkeys(_uuid(s, "shop_ids") for s in (shop_ids or []) if s))
    if len(ids) > SHOP_IDS_MAX:
        raise _err(400, "invalid_request", f"At most {SHOP_IDS_MAX} shops at once")
    return ",".join(ids) if ids else None


def _day(value: str | None, default: date) -> str:
    if value:
        try:
            return date.fromisoformat(str(value)[:10]).isoformat()
        except ValueError:
            raise _err(400, "invalid_request", f"Bad date {value!r}, expected YYYY-MM-DD")
    return default.isoformat()


def today() -> date:
    return datetime.now(TZ).date()


def _page(items: list, count: Any, page: int, limit: int) -> dict:
    total = count if isinstance(count, (int, float)) else None
    more = (page * limit < total) if total is not None else len(items) >= limit
    return {"items": items, "next": page + 1 if more and items else None, "total": total}


# ----------------------------------------------------------------------------- shops


async def list_shops(user_id: int) -> list[dict]:
    """GET /v1/shop → {count, shops: [{id, name, address, phone_numbers, ...}]}."""
    data = await _call(user_id, "GET", "/v1/shop", params={"page": 1, "limit": 100}, what="the shop list")
    return [{"id": s.get("id"), "name": s.get("name"), "address": s.get("address") or None,
             "phones": _list(s.get("phone_numbers"))[:3]}
            for s in _list(data.get("shops")) if isinstance(s, dict) and not s.get("deleted_at")]


async def _shop_ids(user_id: int) -> list[str]:
    return [s["id"] for s in await list_shops(user_id) if s.get("id")]


# ----------------------------------------------------------------------------- products


def _product_view(p: dict) -> dict:
    stocks = [{"shop_id": s.get("shop_id"), "shop_name": s.get("shop_name"),
               "qty": _num(s.get("active_measurement_value")) or 0.0}
              for s in _list(p.get("shop_measurement_values")) if isinstance(s, dict)]
    prices = [{"shop_id": s.get("shop_id"), "shop_name": s.get("shop_name"),
               "price": _num(s.get("retail_price")), "currency": s.get("retail_currency") or None,
               "promo_price": _num(s.get("promo_price")) or None}
              for s in _list(p.get("shop_prices")) if isinstance(s, dict)]
    unit = p.get("measurement_unit") if isinstance(p.get("measurement_unit"), dict) else {}
    first_price = next((x for x in prices if x["price"]), None)
    return {
        "id": p.get("id"),
        "name": p.get("name") or "",
        "sku": p.get("sku") or None,
        "barcode": p.get("barcode") or None,
        "brand": p.get("brand_name") or None,
        "categories": [c.get("name") for c in _list(p.get("categories")) if isinstance(c, dict) and c.get("name")][:3],
        "unit": unit.get("short_name") or unit.get("name") or None,
        "image_url": p.get("main_image_url") or None,
        "price": first_price["price"] if first_price else None,
        "currency": first_price["currency"] if first_price else None,
        "total_stock": sum(s["qty"] for s in stocks),
        "stocks": stocks,
        "prices": prices,
    }


async def list_products(user_id: int, q: str | None = None, page: int = 1, limit: int = PAGE,
                        include_empty: bool = True) -> dict:
    """GET /v2/products → {count, products: [...]} with stock and price per shop."""
    params: dict = {"page": page, "limit": limit, "search": (q or "").strip()[:100] or None}
    if include_empty:
        params["include_empty_stocks"] = "true"
    data = await _call(user_id, "GET", "/v2/products", params=params, what="products")
    items = [_product_view(p) for p in _list(data.get("products")) if isinstance(p, dict)]
    return _page(items, data.get("count"), page, limit)


async def low_stock(user_id: int, threshold: float = 3, shop_name: str | None = None, max_pages: int = 5) -> dict:
    """Products whose stock (in one shop, or in total) is at or below `threshold`.

    The API has no stock filter, so this scans up to `max_pages` × 100 products (1…MAX_SCAN_PAGES)."""
    max_pages = max(1, min(int(max_pages), MAX_SCAN_PAGES))
    found: list[dict] = []
    scanned = 0
    for page in range(1, max_pages + 1):
        res = await list_products(user_id, page=page, limit=100)
        for p in res["items"]:
            scanned += 1
            if shop_name:
                stocks = [s for s in p["stocks"] if shop_name.lower() in str(s.get("shop_name") or "").lower()]
                low = [s for s in stocks if s["qty"] <= threshold]
                if low:
                    found.append({"name": p["name"], "sku": p["sku"], "low": low})
            elif p["total_stock"] <= threshold:
                found.append({"name": p["name"], "sku": p["sku"], "total_stock": p["total_stock"],
                              "stocks": p["stocks"]})
        if not res["next"]:
            break
    return {"items": found[:100], "scanned": scanned, "complete": scanned < max_pages * 100}


# ----------------------------------------------------------------------------- clients


def _client_view(c: dict) -> dict:
    return {
        "id": c.get("id"),
        "name": _name(c.get("first_name"), c.get("last_name"), c.get("company_name")) or "",
        "phones": [x for x in _list(c.get("phone_numbers")) if isinstance(x, str)][:3],
        "balance": _num(c.get("balance")),  # cashback balance
        "first_purchase": c.get("first_transaction_date") or None,
        "last_purchase": c.get("last_transaction_date") or None,
        "created_at": c.get("created_at") or None,
    }


async def list_clients(user_id: int, q: str | None = None, page: int = 1, limit: int = PAGE) -> dict:
    """GET /v1/client → {count, clients: [...]}; `search` matches name / phone."""
    q = (q or "").strip()
    data = await _call(user_id, "GET", "/v1/client",
                       params={"page": page, "limit": limit, "search": q[:100] or None}, what="customers")
    items = [_client_view(c) for c in _list(data.get("clients")) if isinstance(c, dict)]
    return _page(items, data.get("count"), page, limit)


def _debt_view(d: dict) -> dict:
    cust = d.get("customer") if isinstance(d.get("customer"), dict) else {}
    shop = d.get("shop") if isinstance(d.get("shop"), dict) else {}
    amount = _num(d.get("amount"))
    paid = _num(d.get("paid_amount"))
    return {
        "id": d.get("id"),
        "order_number": d.get("order_number") or None,
        "customer_id": cust.get("id"),
        "customer_name": cust.get("name") or _name(cust.get("first_name"), cust.get("last_name")),
        "phones": [x for x in _list(d.get("contact_phones")) if isinstance(x, str)][:2],
        "amount": amount,
        "paid_amount": paid,
        "left": (amount - (paid or 0)) if amount is not None else None,
        "status": d.get("status"),
        "repayment_date": d.get("repayment_date") or None,
        "created_at": d.get("created_at") or None,
        "shop_name": shop.get("name"),
        "comment": (d.get("comment") or "")[:200] or None,
    }


async def list_debts(user_id: int, status: str | None = None, q: str | None = None, customer_id: str | None = None,
                     page: int = 1, limit: int = PAGE) -> dict:
    """GET /v1/debt → {count, data: [...]}."""
    if status and status not in ("fully_paid", "unpaid", "overdue", "partial_paid"):
        raise _err(400, "invalid_request", "status must be unpaid, overdue, partial_paid or fully_paid")
    data = await _call(user_id, "GET", "/v1/debt", what="debts", params={
        "page": page, "limit": limit, "status": status, "search": (q or "").strip()[:100] or None,
        "customer_id": customer_id})
    items = [_debt_view(d) for d in _list(data.get("data")) if isinstance(d, dict)]
    return _page(items, data.get("count"), page, limit)


async def debt_stats(user_id: int) -> dict:
    """GET /v1/debt-stats → totals over all debts."""
    data = await _call(user_id, "GET", "/v1/debt-stats", what="debt totals")
    keys = ("total_debt_amount", "total_unpaid_amount", "total_paid_amount", "number_of_debtors",
            "number_of_overdue_debtors", "number_of_debts", "number_of_unpaid_debts", "number_of_overdue_debts",
            "number_of_partially_paid_debts")
    return {k: data.get(k) for k in keys if data.get(k) is not None}


async def get_client(user_id: int, client_id: str) -> dict:
    """GET /v1/customer/{id} (+ that customer's open debts when the key may read debts)."""
    client_id = _uuid(client_id, "client_id")
    c = await _call(user_id, "GET", f"/v1/customer/{client_id}", what=f"customer {client_id}")
    if not isinstance(c, dict) or not c.get("id"):
        raise _err(404, "not_found", f"Customer {client_id} not found")
    shop = c.get("registered_shop") if isinstance(c.get("registered_shop"), dict) else {}
    out = {
        **_client_view({**c, "first_transaction_date": c.get("first_purchase_date"),
                        "last_transaction_date": c.get("last_purchase_date")}),
        "birth_date": c.get("date_of_birth") or None,
        "registered_shop": c.get("registered_shop_name") or shop.get("name"),
        "purchase_amount": _num(c.get("purchase_amount")),
        "debt_amount": _num(c.get("debt_amount")),
        "average_purchase": _num(c.get("average_purchase_amount")),
        "visits_count": c.get("visits_count") if isinstance(c.get("visits_count"), int) else None,
        "groups": [g for g in _list(c.get("group_names")) if isinstance(g, str)][:5],
        "tags": [g for g in _list(c.get("tag_names")) if isinstance(g, str)][:5],
        "notes": [str(n.get("value"))[:300] for n in _list(c.get("notes")) if isinstance(n, dict) and n.get("value")][:5],
        "debts": [],
        "debts_available": True,
    }
    try:
        out["debts"] = (await list_debts(user_id, customer_id=str(c["id"]), limit=20))["items"]
    except IntegrationError as e:
        if e.code != f"{ID}_forbidden":
            raise
        out["debts_available"] = False  # the key's role can't read debts
    return out


async def create_client(user_id: int, first_name: str, last_name: str | None = None, phone_number: str | None = None,
                        date_of_birth: str | None = None, gender: str | None = None) -> dict:
    """POST /v1/client → {id}. Synchronous per the docs."""
    body: dict = {"first_name": first_name.strip()}
    if last_name:
        body["last_name"] = last_name.strip()
    if phone_number:
        phone = "".join(ch for ch in phone_number if ch.isdigit() or ch == "+")
        body["phone_number"] = phone if phone.startswith("+") else f"+{phone}"
    if date_of_birth:
        body["date_of_birth"] = _day(date_of_birth, today())
    if gender in ("male", "female"):
        body["gender"] = 1 if gender == "male" else 2
    data = await _call(user_id, "POST", "/v1/client", json=body, what="creating a customer")
    return {"id": data.get("id"), "name": _name(body["first_name"], body.get("last_name"))}


# ----------------------------------------------------------------------------- sales


def _period(start: str | None, end: str | None, default_days: int = 1) -> tuple[str, str]:
    t = today()
    s = _day(start, t - timedelta(days=default_days - 1))
    e = _day(end, date.fromisoformat(s) if start and not end else t)
    if e < s:
        s, e = e, s
    if (date.fromisoformat(e) - date.fromisoformat(s)).days + 1 > RANGE_MAX_DAYS:
        raise _err(400, "invalid_request", f"The period can be at most {RANGE_MAX_DAYS} days")
    return s, e


def _sale_view(r: dict) -> dict:
    payments = [{"type": p.get("payment_type_name"), "sum": _num(p.get("sum"))}
                for p in _list(r.get("payments")) if isinstance(p, dict)]
    return {
        "id": r.get("row_id") or r.get("order_id"),
        "order_id": r.get("order_id"),
        "number": r.get("external_id") or None,
        "date": r.get("date") or None,
        "type": r.get("order_type") or None,  # SALE / RETURN / EXCHANGE
        "shop_name": r.get("shop_name") or None,
        "customer_name": r.get("customer_name") or None,
        "seller_names": [x for x in _list(r.get("seller_names")) if isinstance(x, str)],
        "cashier_name": r.get("cashier_name") or None,
        "items_sold": _num(r.get("sold_measurement_value")),
        "items_returned": _num(r.get("returned_measurement_value")),
        "total": _num(r.get("total_price")),
        "gross_sales": _num(r.get("gross_sales")),
        "discount_percent": _num(r.get("discount_percent")),
        "payments": payments,
    }


async def list_sales(user_id: int, start: str | None = None, end: str | None = None, shop_ids: list[str] | None = None,
                     order_type: str | None = None, page: int = 1, limit: int = PAGE) -> dict:
    """GET /v1/transaction-report-table: receipts (sales, returns, exchanges) in a period."""
    s, e = _period(start, end)
    if order_type and order_type not in ("SALE", "RETURN", "EXCHANGE"):
        raise _err(400, "invalid_request", "order_type must be SALE, RETURN or EXCHANGE")
    data = await _call(user_id, "GET", "/v1/transaction-report-table", what="the transactions report", params={
        "start_date": s, "end_date": e, "shop_ids": _ids(shop_ids), "order_types": order_type,
        "page": page, "limit": limit})
    items = [_sale_view(r) for r in _list(data.get("rows")) if isinstance(r, dict)]
    return {**_page(items, data.get("count"), page, limit), "start_date": s, "end_date": e}


async def sales_totals(user_id: int, start: str | None = None, end: str | None = None,
                       shop_ids: list[str] | None = None) -> dict:
    """GET /v1/transaction-report-totals: totals and money by payment type for a period."""
    s, e = _period(start, end)
    data = await _call(user_id, "GET", "/v1/transaction-report-totals", what="the transaction totals",
                       params={"start_date": s, "end_date": e, "shop_ids": _ids(shop_ids)})
    return {
        "start_date": s,
        "end_date": e,
        "gross_sales": _num(data.get("gross_sales")),
        "total": _num(data.get("total_price")),
        "items_sold": _num(data.get("sold_measurement_value")),
        "items_returned": _num(data.get("returned_measurement_value")),
        "discount_percent": _num(data.get("discount_percent")),
        "average_item_price": _num(data.get("average_product_price")),
        "payments": [{"type": p.get("payment_type_name"), "sum": _num(p.get("sum"))}
                     for p in _list(data.get("payments")) if isinstance(p, dict)],
    }


_SUMMARY_KEYS = ("gross_sales", "net_gross_sales", "gross_profit", "discount_sum", "orders_count", "returns_count",
                 "products_sold", "products_returned", "average_cheque", "transactions_count",
                 "left_products_end_date", "left_products_retail_price_end_date")


async def sales_by_shop(user_id: int, start: str | None = None, end: str | None = None,
                        detalization: str = "day", shop_ids: list[str] | None = None, currency: str | None = None) -> dict:
    """GET /v1/general-report-table: per shop and per day/week/month numbers (sales, profit, receipts)."""
    if detalization not in ("day", "week", "month", "year"):
        detalization = "day"
    s, e = _period(start, end)
    data = await _call(user_id, "GET", "/v1/general-report-table", what="the summary report", params={
        "start_date": s, "end_date": e, "detalization": detalization, "shop_ids": _ids(shop_ids),
        "currency": currency, "page": 1, "limit": 100})
    rows = []
    for r in _list(data.get("shop_stats_by_date")):
        if isinstance(r, dict):
            rows.append({"date": r.get("date"), "shop_name": r.get("shop_name"),
                         **{k: r.get(k) for k in _SUMMARY_KEYS if r.get(k) not in (None, 0, 0.0)}})
    return {"start_date": s, "end_date": e, "detalization": detalization, "items": rows, "total_rows": data.get("count")}


async def product_sales(user_id: int, start: str | None = None, end: str | None = None,
                        shop_ids: list[str] | None = None, limit: int = 30) -> dict:
    """GET /v1/product-general-table: sales by product (shop_ids is required by the API)."""
    s, e = _period(start, end)
    ids = shop_ids or await _shop_ids(user_id)
    if not ids:
        return {"start_date": s, "end_date": e, "items": []}
    data = await _call(user_id, "GET", "/v1/product-general-table", what="the sales-by-product report", params={
        "start_date": s, "end_date": e, "shop_ids": _ids(ids), "group_without_shops": "true",
        "sort_field": "net_sales", "sort_direction": "desc",  # TODO(verify): sort field names are undocumented
        "page": 1, "limit": max(1, min(limit, 100))})
    rows = []
    for r in _list(data.get("products_stats_by_date")):
        if isinstance(r, dict):
            rows.append({"product": r.get("product_name"), "sku": r.get("product_sku") or None,
                         "sold": _num(r.get("net_sold_measurement_value")), "net_sales": _num(r.get("net_sales")),
                         "net_profit": _num(r.get("net_profit")), "stock_left": _num(r.get("left_end_date"))})
    total = data.get("products_stats_total") if isinstance(data.get("products_stats_total"), dict) else {}
    return {"start_date": s, "end_date": e, "items": rows,
            "total": {k: _num(total.get(k)) for k in ("net_sold_measurement_value", "net_sales", "net_profit")}}
