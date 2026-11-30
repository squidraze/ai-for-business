"""RetailCRM (API v5) over a user's API key.

The user enters their system address (`https://<name>.retailcrm.ru` or a custom domain) and an API key
created in Settings → Integration → API keys. Facts from the official OpenAPI spec of
https://rest-api-docs.retailcrm.ru/v5/ and the API rules page (docs.simla.com, the same platform):

- the key goes in the `X-API-KEY` header (the spec's only security scheme; `apiKey` query param also works);
- GET parameters are query strings (`filter[name]=…`, arrays as `filter[numbers][]=…`), POST bodies are
  `application/x-www-form-urlencoded` with nested entities as a JSON string (`order={…}`, `customer={…}`);
- answers are `{success: true, …}` or `{success: false, errorMsg, errors}`;
- lists take `limit` ∈ {20, 50, 100} and `page` ≥ 1 and answer `pagination{limit, totalCount, currentPage, totalPageCount}`;
- at most 10 requests/s per IP; over the limit the API answers 503;
- `GET /api/credentials` validates a key: `{success, scopes[], siteAccess, sitesAvailable[]}`;
- dates are `Y-m-d H:i:s` in the system's time zone.

Nothing in .env: everything comes from the user.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.base import http_client
from app.integrations.errors import IntegrationError, NotConnected, common_messages, register_messages
from app.integrations.retailcrm import schemas
from app.integrations.retailcrm.models import RetailcrmConnection
from app.lib.url_guard import UnsafeUrl, ensure_public_host, parse_public_url

log = logging.getLogger("integrations.retailcrm")

ID = "retailcrm"
TITLE = "RetailCRM"
NOT_CONNECTED = "RetailCRM is not connected"
PAGE = 20  # one of the allowed limits 20 / 50 / 100
TIMEOUT = 15.0
TEXT_LIMIT = 500  # trim long free text for the AI and the list screens

register_messages({
    **common_messages(ID, TITLE),
    f"{ID}_invalid_url": "This doesn't look like a RetailCRM address. Expected https://<name>.retailcrm.ru",
    f"{ID}_invalid_key": "RetailCRM rejected the API key",
    f"{ID}_missing_scopes": "The API key has no access to orders or customers",
})


def _err(status_code: int, code: str, message: str) -> IntegrationError:
    return IntegrationError(status_code, f"{ID}_{code}", message)


# ----------------------------------------------------------------------------- URL validation (SSRF guard)
# The address comes from the user and the server calls it: the shared guard (app/lib/url_guard.py) keeps it
# off localhost, the private network and metadata endpoints. Here its errors become `retailcrm_invalid_url`.


def normalize_url(raw: str | None) -> str:
    """`name.retailcrm.ru`, `https://name.retailcrm.ru/orders/` … → `https://name.retailcrm.ru`."""
    try:
        return parse_public_url(raw).origin
    except UnsafeUrl as e:
        message = "Enter your RetailCRM address" if e.reason == "empty" else e.message
        raise _err(400, "invalid_url", message) from None


async def _check_host(host: str) -> None:
    """The host must resolve to public addresses only (re-checked every few minutes against DNS rebinding)."""
    try:
        await ensure_public_host(host)
    except UnsafeUrl as e:
        raise _err(400, "invalid_url", e.message) from None


# ----------------------------------------------------------------------------- rate limiting


class _HostLimiter:
    """At most `rate` requests per second and `concurrency` in flight per RetailCRM system.

    The API allows 10 requests/s per IP and all users share this server's IP, so stay below it."""

    def __init__(self, rate: int = 8, concurrency: int = 4) -> None:
        self.rate = rate
        self.sem = asyncio.Semaphore(concurrency)
        self.stamps: deque[float] = deque()
        self.lock = asyncio.Lock()

    async def slot(self) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                while self.stamps and now - self.stamps[0] >= 1.0:
                    self.stamps.popleft()
                if len(self.stamps) < self.rate:
                    self.stamps.append(now)
                    return
                await asyncio.sleep(1.0 - (now - self.stamps[0]) + 0.01)


_limiters: dict[str, _HostLimiter] = {}


def _limiter(host: str) -> _HostLimiter:
    lim = _limiters.get(host)
    if lim is None:
        lim = _limiters[host] = _HostLimiter()
    return lim


# ----------------------------------------------------------------------------- storage


def _row(user_id: int) -> RetailcrmConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(RetailcrmConnection).where(RetailcrmConnection.user_id == user_id))


def _creds(user_id: int) -> tuple[str, str, dict]:
    row = _row(user_id)
    if row is None or not row.base_url or not row.api_key:
        raise NotConnected(ID, NOT_CONNECTED)
    return row.base_url, row.api_key, row.account or {}


async def is_connected(user_id: int) -> bool:
    return _row(user_id) is not None


def account_summary(user_id: int) -> dict | None:
    row = _row(user_id)
    if row is None:
        return None
    acc = row.account or {}
    return {"host": acc.get("host") or urlsplit(row.base_url).hostname, "sites": acc.get("sites") or []}


# ----------------------------------------------------------------------------- transport


def _error_text(data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    parts = [str(data.get("errorMsg") or "")]
    errors = data.get("errors")
    if isinstance(errors, dict):
        parts += [f"{k}: {v}" if not str(k).isdigit() else str(v) for k, v in list(errors.items())[:5]]
    elif isinstance(errors, list):
        parts += [str(e) for e in errors[:5]]
    return "; ".join(p for p in parts if p)[:500]


async def _request(base: str, key: str, method: str, path: str, *, params: dict | None = None,
                   data: dict | None = None) -> dict:
    host = urlsplit(base).hostname or ""
    await _check_host(host)
    lim = _limiter(host)
    async with lim.sem:
        for attempt in range(3):
            await lim.slot()
            try:
                async with http_client(TIMEOUT) as http:  # redirects are not followed (httpx default)
                    r = await http.request(method, f"{base}{path}", params=params, data=data,
                                           headers={"X-API-KEY": key, "Accept": "application/json"})
            except httpx.TimeoutException as e:
                raise _err(504, "unavailable", "RetailCRM did not answer in time") from e
            except httpx.HTTPError as e:
                raise _err(502, "unavailable", f"RetailCRM is unreachable: {type(e).__name__}") from e
            if r.status_code in (429, 503) and attempt < 2:
                await asyncio.sleep(1.0 + attempt)
                continue
            if 300 <= r.status_code < 400:  # never followed, and never an API answer
                raise _err(400, "invalid_url", f"The address redirects (HTTP {r.status_code}) — enter the system's own address")
            try:
                body = r.json()
            except ValueError:
                if r.status_code >= 500:
                    raise _err(502, "unavailable", f"RetailCRM answered HTTP {r.status_code}")
                raise _err(400, "invalid_url", f"The address answered HTTP {r.status_code}, not the RetailCRM API — check it")
            if r.status_code in (429, 503):
                raise _err(429, "rate_limited", "RetailCRM rate limit, try again in a few seconds")
            ok = r.status_code < 400 and not (isinstance(body, dict) and body.get("success") is False)
            if ok and isinstance(body, dict):
                return body
            msg = _error_text(body) or f"HTTP {r.status_code}"
            low = msg.lower()
            # TODO(verify): the docs only say a wrong key "reports an error"; in practice it is 401/403 with
            # errorMsg mentioning "apiKey". Treat both as an invalid key, other 403s as a missing permission.
            if r.status_code == 401 or (r.status_code == 403 and ("apikey" in low or "api key" in low)):
                raise _err(400, "invalid_key", f"RetailCRM rejected the API key: {msg}")
            if r.status_code == 403:
                raise _err(403, "forbidden", f"The API key has no access to {path}: {msg}")
            if r.status_code == 404:
                raise _err(404, "not_found", msg)
            if r.status_code >= 500:
                raise _err(502, "unavailable", f"RetailCRM error: {msg}")
            raise _err(400, "invalid_request", f"RetailCRM: {msg}")
    raise _err(429, "rate_limited", "RetailCRM rate limit, try again in a few seconds")


async def _get(user_id: int, path: str, params: dict | None = None) -> dict:
    base, key, _ = _creds(user_id)
    return await _request(base, key, "GET", path, params=params)


async def _post(user_id: int, path: str, data: dict) -> dict:
    base, key, _ = _creds(user_id)
    return await _request(base, key, "POST", path, data=data)


# ----------------------------------------------------------------------------- connect


async def connect(user_id: int, url: str, api_key: str) -> dict:
    base = normalize_url(url)
    key = (api_key or "").strip()
    if not schemas.KEY_RE.match(key):  # the schema checks it too; never echo the key back
        raise _err(400, "invalid_key", "Paste the API key from RetailCRM: Settings → Integration → API keys")
    cred = await _request(base, key, "GET", "/api/credentials")
    raw_scopes = cred.get("scopes")
    scopes = [str(s) for s in raw_scopes] if isinstance(raw_scopes, list) else []
    sites = [str(s) for s in cred.get("sitesAvailable") or [] if isinstance(s, (str, int))]
    # the key must at least read orders, or the integration is useless. `scopes` lists the key's permissions;
    # when the answer has no such list (an older system), the orders probe below decides.
    if isinstance(raw_scopes, list) and "order_read" not in scopes:
        raise _err(400, "missing_scopes", "The API key can't read orders — allow order_read for it in RetailCRM")
    try:
        await _request(base, key, "GET", "/api/v5/orders", params={"limit": PAGE, "page": 1})
    except IntegrationError as e:
        if e.code in (f"{ID}_forbidden", f"{ID}_invalid_request"):
            raise _err(400, "missing_scopes", f"Connected, but the key can't read orders — allow order_read for it. ({e})")
        raise
    account = {"host": urlsplit(base).hostname, "sites": sites, "scopes": scopes}
    with SessionLocal() as db:
        row = db.scalar(select(RetailcrmConnection).where(RetailcrmConnection.user_id == user_id))
        if row is None:
            row = RetailcrmConnection(user_id=user_id, base_url=base, api_key=key)
            db.add(row)
        row.base_url = base
        row.api_key = key
        row.account = account
        db.commit()
    return {"status": "ok", "account": {"host": account["host"], "sites": sites}}


async def disconnect(user_id: int) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(RetailcrmConnection).where(RetailcrmConnection.user_id == user_id))
        if row is not None:
            db.delete(row)
            db.commit()


# ----------------------------------------------------------------------------- helpers

_status_cache: dict[str, tuple[float, list[dict]]] = {}
_STATUS_TTL = 600.0


def _dt(v: Any) -> str | None:
    """`2024-03-21 05:14:07` → `2024-03-21T05:14:07` (parseable by the app; the system's local time)."""
    if not isinstance(v, str) or not v:
        return None
    return v.replace(" ", "T", 1) if re.match(r"^\d{4}-\d{2}-\d{2} \d", v) else v


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _trim(v: Any, limit: int = TEXT_LIMIT) -> str | None:
    if not isinstance(v, str) or not v.strip():
        return None
    v = re.sub(r"<[^>]+>", "", v).strip()  # notes may carry simple HTML
    return v if len(v) <= limit else v[:limit] + "…"


def _name(o: dict) -> str | None:
    return " ".join(x for x in (o.get("firstName"), o.get("lastName")) if isinstance(x, str) and x) or None


def _id(value: Any, what: str) -> str:
    """Ids go into URL paths: digits only (the schemas check this at the boundary, this is the last line)."""
    s = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    if not re.fullmatch(r"[1-9][0-9]{0,%d}" % (schemas.ID_MAX_DIGITS - 1), s):
        raise _err(400, "invalid_request", f"{what} must be the numeric internal id")
    return s


def _page_info(data: dict, page: int) -> dict:
    p = data.get("pagination") or {}
    total_pages = int(p.get("totalPageCount") or 0)
    current = int(p.get("currentPage") or page)
    return {"next": current + 1 if current < total_pages else None, "total": p.get("totalCount")}


def _host(user_id: int) -> str:
    return _creds(user_id)[0]


# ----------------------------------------------------------------------------- statuses


async def list_statuses(user_id: int) -> list[dict]:
    """Order statuses, active ones, in the system's order: [{code, name, group}]."""
    base = _host(user_id)
    cached = _status_cache.get(base)
    if cached and time.monotonic() - cached[0] < _STATUS_TTL:
        return cached[1]
    data = await _get(user_id, "/api/v5/reference/statuses")
    raw = data.get("statuses") or {}
    items = list(raw.values()) if isinstance(raw, dict) else list(raw)
    items = [s for s in items if isinstance(s, dict) and s.get("active", True)]
    items.sort(key=lambda s: (s.get("ordering") or 0))
    out = [{"code": s.get("code"), "name": s.get("name") or s.get("code"), "group": s.get("group")} for s in items]
    _status_cache[base] = (time.monotonic(), out)
    return out


async def _status_names(user_id: int) -> dict[str, str]:
    try:
        return {s["code"]: s["name"] for s in await list_statuses(user_id) if s.get("code")}
    except IntegrationError:  # the key may lack reference_read: show codes then
        return {}


async def _ensure_status(user_id: int, status: str) -> dict[str, str]:
    """The status code must exist in the system's reference. When the key can't read the reference
    (no reference_read), only the code's format is checked and RetailCRM itself refuses an unknown one."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,%d}" % schemas.CODE_MAX, status):
        raise _err(400, "invalid_request", "status must be a code from retailcrm_order_statuses")
    known = await _status_names(user_id)
    if known and status not in known:
        raise _err(400, "invalid_request", f"Unknown status '{status}'; use a code from retailcrm_order_statuses")
    return known


# ----------------------------------------------------------------------------- orders


def _order_view(base: str, o: dict, names: dict[str, str], full: bool = False) -> dict:
    items = [i for i in o.get("items") or [] if isinstance(i, dict)]
    customer = o.get("customer") if isinstance(o.get("customer"), dict) else {}
    status = o.get("status") or ""
    out = {
        "id": str(o.get("id") or ""),
        "number": o.get("number") or str(o.get("id") or ""),
        "status": status,
        "status_name": names.get(status) or status,
        "total": _num(o.get("totalSumm")),
        "currency": o.get("currency"),
        "customer_name": _name(o) or _name(customer),
        "phone": o.get("phone"),
        "email": o.get("email"),
        "created_at": _dt(o.get("createdAt")),
        "items_count": sum(1 for i in items if not i.get("isCanceled")),
        "site": o.get("site"),
        # TODO(verify): the web UI path of an order; not part of the API docs.
        "url": f"{base}/orders/{o.get('id')}/edit",
    }
    if full:
        delivery = o.get("delivery") if isinstance(o.get("delivery"), dict) else {}
        address = delivery.get("address") if isinstance(delivery.get("address"), dict) else {}
        out.update({
            "customer_id": str(customer.get("id")) if customer.get("id") else None,
            "items": [{
                "name": ((i.get("offer") or {}).get("displayName") or (i.get("offer") or {}).get("name")
                         or i.get("productName") or ""),
                "article": (i.get("offer") or {}).get("article"),
                "quantity": _num(i.get("quantity")),
                "price": _num(i.get("initialPrice")),
                "canceled": bool(i.get("isCanceled")),
            } for i in items],
            "subtotal": _num(o.get("summ")),
            "prepaid": _num(o.get("prepaySum")),
            "delivery_cost": _num(delivery.get("cost")),
            "delivery_address": _trim(address.get("text")),
            "customer_comment": _trim(o.get("customerComment")),
            "manager_comment": _trim(o.get("managerComment")),
            "status_comment": _trim(o.get("statusComment")),
            "status_updated_at": _dt(o.get("statusUpdatedAt")),
            "paid_at": _dt(o.get("fullPaidAt")),
        })
    return out


_NUMBER_RE = re.compile(r"^\d{1,7}[A-Za-z]{0,3}$")


async def list_orders(user_id: int, q: str | None = None, page: int = 1, number: str | None = None,
                      customer: str | None = None, statuses: list[str] | None = None,
                      created_from: str | None = None, created_to: str | None = None,
                      customer_id: str | None = None) -> dict:
    """Orders matching the filters. `q` is an order number (`1234`, `1234A`) or a customer name / phone."""
    params: dict[str, Any] = {"limit": PAGE, "page": max(1, int(page or 1))}
    q = (q or "").strip()
    if q:
        if _NUMBER_RE.match(q):
            number = number or q
        else:
            customer = customer or q
    if number:
        params["filter[numbers][]"] = [str(number).strip()]
    if customer:
        params["filter[customer]"] = str(customer).strip()[:255]
    if statuses:
        params["filter[extendedStatus][]"] = [str(s) for s in statuses if s]
    if created_from:
        params["filter[createdAtFrom]"] = str(created_from)[:10]
    if created_to:
        params["filter[createdAtTo]"] = str(created_to)[:10]
    if customer_id:
        params["filter[customerId]"] = _id(customer_id, "customer_id")
    data = await _get(user_id, "/api/v5/orders", params)
    names = await _status_names(user_id)
    base = _host(user_id)
    items = [_order_view(base, o, names) for o in data.get("orders") or [] if isinstance(o, dict)]
    return {"items": items, **_page_info(data, params["page"])}


async def _raw_order(user_id: int, order_id: str) -> dict:
    data = await _get(user_id, f"/api/v5/orders/{_id(order_id, 'order_id')}", {"by": "id"})
    o = data.get("order")
    if not isinstance(o, dict):
        raise _err(404, "not_found", f"Order {order_id} not found")
    return o


async def get_order(user_id: int, order_id: str) -> dict:
    o = await _raw_order(user_id, order_id)
    return _order_view(_host(user_id), o, await _status_names(user_id), full=True)


async def find_order_by_number(user_id: int, number: str) -> dict:
    page = await list_orders(user_id, number=number)
    if not page["items"]:
        raise _err(404, "not_found", f"Order №{number} not found")
    return await get_order(user_id, page["items"][0]["id"])


def _site_for_create(account: dict, site: str | None) -> str | None:
    sites = account.get("sites") or []
    if site:
        site = str(site).strip()
        if sites and site not in sites:
            raise _err(400, "invalid_request", f"Unknown store '{site[:64]}'; use one of: {', '.join(sites)}")
        return site
    if len(sites) == 1:
        return sites[0]
    if len(sites) > 1:
        raise _err(400, "invalid_request", f"This key has several stores; pass site, one of: {', '.join(sites)}")
    # TODO(verify): with access to all stores sitesAvailable may be empty; then let RetailCRM pick the default.
    return None


async def create_order(user_id: int, *, first_name: str | None = None, last_name: str | None = None,
                       phone: str | None = None, email: str | None = None, customer_id: str | None = None,
                       items: list[dict] | None = None, status: str | None = None,
                       customer_comment: str | None = None, manager_comment: str | None = None,
                       site: str | None = None) -> dict:
    if status:
        await _ensure_status(user_id, status)
    order: dict[str, Any] = {}
    for k, v in (("firstName", first_name), ("lastName", last_name), ("phone", phone), ("email", email),
                 ("status", status), ("customerComment", customer_comment), ("managerComment", manager_comment)):
        if v not in (None, ""):
            order[k] = v
    if customer_id:
        order["customer"] = {"id": int(_id(customer_id, "customer_id"))}
    lines = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        qty = _num(it.get("quantity"))
        if qty is not None and not 0 < qty <= schemas.QTY_MAX:
            raise _err(400, "invalid_request", "Item quantity must be more than 0")
        price = _num(it.get("price"))
        if price is not None and price < 0:
            raise _err(400, "invalid_request", "Item price must be 0 or more")
        line: dict[str, Any] = {"quantity": qty or 1}
        if it.get("offer_id"):
            line["offer"] = {"id": int(_id(it["offer_id"], "offer_id"))}
        elif it.get("product_name"):
            line["productName"] = str(it["product_name"])
        else:
            continue
        if price is not None:
            line["initialPrice"] = price
        lines.append(line)
    if len(lines) > schemas.ITEMS_MAX:
        raise _err(400, "invalid_request", f"At most {schemas.ITEMS_MAX} items in one order")
    if lines:
        order["items"] = lines
    if not order:
        raise _err(400, "invalid_request", "Nothing to create: give a customer and/or items")
    _, _, account = _creds(user_id)
    form = {"order": json.dumps(order, ensure_ascii=False)}
    site_code = _site_for_create(account, site)
    if site_code:
        form["site"] = site_code
    data = await _post(user_id, "/api/v5/orders/create", form)
    o = data.get("order") if isinstance(data.get("order"), dict) else {}
    oid = data.get("id") or o.get("id")
    return {"id": str(oid), "number": o.get("number"), "url": f"{_host(user_id)}/orders/{oid}/edit"}


async def change_order_status(user_id: int, order_id: str, status: str, comment: str | None = None) -> dict:
    status = (status or "").strip()
    if not status:
        raise _err(400, "invalid_request", "status is required (a code from retailcrm_order_statuses)")
    known = await _ensure_status(user_id, status)
    current = await _raw_order(user_id, order_id)
    patch: dict[str, Any] = {"status": status}
    if comment:
        patch["statusComment"] = comment
    form = {"by": "id", "order": json.dumps(patch, ensure_ascii=False)}
    if current.get("site"):
        form["site"] = str(current["site"])
    await _post(user_id, f"/api/v5/orders/{_id(order_id, 'order_id')}/edit", form)
    return {"id": str(order_id), "number": current.get("number"), "status": status,
            "status_name": known.get(status) or status, "previous_status": current.get("status")}


# ----------------------------------------------------------------------------- customers


def _customer_view(base: str, c: dict, full: bool = False) -> dict:
    phones = [p.get("number") for p in c.get("phones") or [] if isinstance(p, dict) and p.get("number")]
    out = {
        "id": str(c.get("id") or ""),
        "name": _name(c) or (" ".join(x for x in (c.get("lastName"), c.get("patronymic")) if x) or None),
        "phone": phones[0] if phones else None,
        "email": c.get("email"),
        "orders_count": c.get("ordersCount"),
        "total_spent": _num(c.get("totalSumm")),
        "average_check": _num(c.get("averageSumm")),
        "created_at": _dt(c.get("createdAt")),
        "vip": bool(c.get("vip")),
        "bad": bool(c.get("bad")),
        # TODO(verify): the web UI path of a customer; not part of the API docs.
        "url": f"{base}/customers/{c.get('id')}",
    }
    if full:
        address = c.get("address") if isinstance(c.get("address"), dict) else {}
        out.update({
            "phones": phones,
            "address": _trim(address.get("text")),
            "site": c.get("site"),
            "personal_discount": _num(c.get("personalDiscount")),
        })
    return out


async def search_customers(user_id: int, q: str | None = None, page: int = 1) -> dict:
    """Customers by name or phone (`filter[name]`), or all of them without a query."""
    params: dict[str, Any] = {"limit": PAGE, "page": max(1, int(page or 1))}
    if q and q.strip():
        params["filter[name]"] = q.strip()[:255]
    data = await _get(user_id, "/api/v5/customers", params)
    base = _host(user_id)
    items = [_customer_view(base, c) for c in data.get("customers") or [] if isinstance(c, dict)]
    return {"items": items, **_page_info(data, params["page"])}


async def customer_notes(user_id: int, customer_id: str) -> list[dict]:
    data = await _get(user_id, "/api/v5/customers/notes",
                      {"filter[customerIds][]": [_id(customer_id, "customer_id")], "limit": PAGE, "page": 1})
    return [{"id": str(n.get("id")), "text": _trim(n.get("text"), 2000) or "", "created_at": _dt(n.get("createdAt"))}
            for n in data.get("notes") or [] if isinstance(n, dict)]


async def get_customer(user_id: int, customer_id: str) -> dict:
    cid = _id(customer_id, "customer_id")
    data = await _get(user_id, f"/api/v5/customers/{cid}", {"by": "id"})
    c = data.get("customer")
    if not isinstance(c, dict):
        raise _err(404, "not_found", f"Customer {customer_id} not found")
    view = _customer_view(_host(user_id), c, full=True)
    try:
        view["notes"] = await customer_notes(user_id, cid)
    except IntegrationError as e:
        log.info("retailcrm notes unavailable: %s", e)
        view["notes"] = []
    try:
        view["orders"] = (await list_orders(user_id, customer_id=cid))["items"]
    except IntegrationError as e:
        log.info("retailcrm customer orders unavailable: %s", e)
        view["orders"] = []
    return view


async def add_customer_note(user_id: int, customer_id: str, text: str) -> dict:
    text = (text or "").strip()
    if not text or len(text) > 2000:  # the API allows 1–2000 characters
        raise _err(400, "invalid_request", "A note must be 1 to 2000 characters")
    note = {"text": text, "customer": {"id": int(_id(customer_id, "customer_id"))}}
    data = await _post(user_id, "/api/v5/customers/notes/create", {"note": json.dumps(note, ensure_ascii=False)})
    return {"id": str(data.get("id")), "customer_id": str(customer_id)}


async def create_customer(user_id: int, *, first_name: str, last_name: str | None = None,
                          phone: str | None = None, email: str | None = None, site: str | None = None) -> dict:
    if not (first_name or "").strip():
        raise _err(400, "invalid_request", "first_name is required")
    customer: dict[str, Any] = {"firstName": first_name.strip()}
    if last_name:
        customer["lastName"] = last_name
    if phone:
        customer["phones"] = [{"number": phone}]
    if email:
        customer["email"] = email
    _, _, account = _creds(user_id)
    form = {"customer": json.dumps(customer, ensure_ascii=False)}
    site_code = _site_for_create(account, site)
    if site_code:
        form["site"] = site_code
    data = await _post(user_id, "/api/v5/customers/create", form)
    cid = data.get("id")
    return {"id": str(cid), "url": f"{_host(user_id)}/customers/{cid}"}


# ----------------------------------------------------------------------------- products


async def search_products(user_id: int, q: str | None = None, page: int = 1) -> dict:
    """Catalogue products with stock and prices (`filter[name]` matches name or article)."""
    params: dict[str, Any] = {"limit": PAGE, "page": max(1, int(page or 1))}
    if q and q.strip():
        params["filter[name]"] = q.strip()[:255]
    data = await _get(user_id, "/api/v5/store/products", params)
    items = []
    for p in data.get("products") or []:
        if not isinstance(p, dict):
            continue
        offers = []
        for of in (p.get("offers") or [])[:10]:
            if not isinstance(of, dict):
                continue
            prices = [x for x in of.get("prices") or [] if isinstance(x, dict)]
            price = prices[0] if prices else {}
            offers.append({"offer_id": str(of.get("id")), "name": of.get("name"), "article": of.get("article"),
                           "price": _num(price.get("price")) if price else _num(of.get("price")),
                           "currency": price.get("currency"), "quantity": _num(of.get("quantity"))})
        items.append({"id": str(p.get("id")), "name": p.get("name"), "article": p.get("article"),
                      "active": p.get("active"), "quantity": _num(p.get("quantity")), "offers": offers})
    return {"items": items, **_page_info(data, params["page"])}
