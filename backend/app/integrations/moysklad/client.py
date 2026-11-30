"""МойСклад (MoySklad) over JSON API 1.2 with a user's access token.

The user creates a token in МойСклад (Settings → Tokens) and pastes it. Every call is
`{BASE_URL}/<path>` with `Authorization: Bearer <token>` and `Accept-Encoding: gzip` (the API
answers 415 without gzip). Errors come as `{"errors": [{"error", "code", "moreInfo"...}]}`.
Money is in minor units (kopecks / tiyins): divided by 100 here. Docs: https://dev.moysklad.ru/doc/api/remap/1.2/
(source: github.com/moysklad/api-remap-1.2-doc, md/_general.md, md/_restrictions.md).

Limits (md/_restrictions.md): 5 parallel requests per user; 45 "units" per 3 s per user, and a
user-token request weighs 4 units from 2026-12-01 (= 11 requests / 3 s); report/stock/all weighs 5.
So: a small per-token semaphore, one request per screen where possible, retry 429 after
X-Lognex-Retry-After.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.base import http_client
from app.integrations.errors import IntegrationError, NotConnected, common_messages, register_messages
from app.integrations.moysklad.models import MoySkladConnection

log = logging.getLogger("integrations.moysklad")

ID = "moysklad"
TITLE = "МойСклад"
NOT_CONNECTED = "МойСклад is not connected"
BASE_URL = "https://api.moysklad.ru/api/remap/1.2"
TIMEOUT = 15.0
PAGE = 25
MAX_RETRY_WAIT = 3.0
_PARALLEL = 4  # the API allows 5 parallel requests per user; keep one spare for the web app
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._\-]{20,256}$")  # mirrors schemas.check_token
_ASSORTMENT_TYPES = ("product", "variant", "service", "bundle")
_COMPANY_TYPES = ("legal", "entrepreneur", "individual", "legalUZ", "entrepreneurUZ", "individualUZ")

_MSK = timezone(timedelta(hours=3))  # API date-times are Moscow time (md/_general.md)

_sems: dict[str, asyncio.Semaphore] = {}

register_messages({
    **common_messages(ID, TITLE),
    "moysklad_invalid_token": "МойСклад rejected this token. Create a new one in Settings → Tokens",
})


def _err(status_code: int, code: str, message: str) -> IntegrationError:
    return IntegrationError(status_code, f"{ID}_{code}", message)


# ----------------------------------------------------------------------------- storage


def _row(user_id: int) -> MoySkladConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(MoySkladConnection).where(MoySkladConnection.user_id == user_id))


def _token(user_id: int) -> str:
    row = _row(user_id)
    if row is None or not row.token:
        raise NotConnected(ID, NOT_CONNECTED)
    return row.token


async def is_connected(user_id: int) -> bool:
    return _row(user_id) is not None


def account_summary(user_id: int) -> dict | None:
    row = _row(user_id)
    if row is None:
        return None
    acc = dict(row.account or {})
    acc.pop("organization_href", None)  # internal
    return acc


def _account(user_id: int) -> dict:
    row = _row(user_id)
    return dict(row.account or {}) if row else {}


# ----------------------------------------------------------------------------- transport


def _sem(token: str) -> asyncio.Semaphore:
    sem = _sems.get(token)
    if sem is None:
        sem = _sems[token] = asyncio.Semaphore(_PARALLEL)
    return sem


def _error_text(r: httpx.Response) -> str:
    try:
        data = r.json()
    except ValueError:
        return f"HTTP {r.status_code}"
    errors = data.get("errors") if isinstance(data, dict) else None
    if isinstance(errors, list) and errors:
        first = errors[0] if isinstance(errors[0], dict) else {}
        return str(first.get("error") or first.get("error_message") or f"HTTP {r.status_code}")[:300]
    return f"HTTP {r.status_code}"


def _retry_after(r: httpx.Response, attempt: int) -> float:
    raw = r.headers.get("X-Lognex-Retry-After") or r.headers.get("X-Lognex-Reset")
    try:
        wait = float(raw) / 1000.0 if raw else 1.0 + attempt
    except ValueError:
        wait = 1.0 + attempt
    return min(max(wait, 0.3), MAX_RETRY_WAIT)


async def _request(token: str, method: str, path: str, *, params: dict | None = None, body: Any = None,
                   stored: bool = True) -> Any:
    """One API call. `stored`: the token comes from the db (a 401 then means it was revoked)."""
    headers = {"Authorization": f"Bearer {token}", "Accept-Encoding": "gzip"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    url = f"{BASE_URL}/{path.lstrip('/')}"
    async with _sem(token):
        for attempt in range(3):
            try:
                async with http_client(TIMEOUT) as http:
                    r = await http.request(method, url, params=params, json=body, headers=headers)
            except httpx.TimeoutException as e:
                raise _err(502, "unavailable", "МойСклад did not answer in time") from e
            except httpx.HTTPError as e:
                raise _err(502, "unavailable", f"МойСклад is unreachable: {type(e).__name__}") from e
            if r.status_code == 429 and attempt < 2:
                await asyncio.sleep(_retry_after(r, attempt))
                continue
            if r.status_code < 400:
                try:
                    return r.json()
                except ValueError as e:
                    raise _err(502, "unavailable", "МойСклад sent an unreadable answer") from e
            desc = _error_text(r)
            if r.status_code == 401:
                if stored:
                    raise NotConnected(ID, f"МойСклад rejected the saved token ({desc}); connect it again")
                raise _err(400, "invalid_token", f"МойСклад rejected the token: {desc}")
            if r.status_code == 403:
                raise _err(403, "forbidden", f"МойСклад refused access: {desc}")
            if r.status_code == 404:
                raise _err(404, "not_found", f"Not found in МойСклад: {desc}")
            if r.status_code == 429:
                raise _err(429, "rate_limited", "Too many requests to МойСклад, try again in a few seconds")
            if r.status_code >= 500:
                raise _err(502, "unavailable", f"МойСклад error {r.status_code}: {desc}")
            raise _err(400, "invalid_request", f"МойСклад rejected the request: {desc}")
    raise _err(429, "rate_limited", "Too many requests to МойСклад, try again in a few seconds")


async def _get(user_id: int, path: str, params: dict | None = None) -> Any:
    return await _request(_token(user_id), "GET", path, params=params)


async def _post(user_id: int, path: str, body: Any) -> Any:
    return await _request(_token(user_id), "POST", path, body=body)


# ----------------------------------------------------------------------------- helpers


def _money(v: Any) -> float | None:
    """Minor units → major units (the API keeps money in kopecks / tiyins)."""
    try:
        return round(float(v) / 100.0, 2) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _id_from_href(href: str | None) -> str:
    if not href:
        return ""
    return href.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]


def _meta(obj: Any) -> dict:
    return (obj or {}).get("meta") or {} if isinstance(obj, dict) else {}


def _trim(text: Any, n: int = 500) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    text = text.strip()
    return text if len(text) <= n else text[:n] + "…"


def _check_uuid(value: str, what: str) -> str:
    value = (value or "").strip()
    if not _UUID_RE.match(value):
        raise _err(400, "invalid_request", f"{what} must be a МойСклад id (UUID), got {value!r}")
    return value


def _escape_filter(value: str) -> str:
    # `;` separates filter conditions; a literal one is written `\;` (md/_general.md, "Фильтрация выборки")
    return value.replace(";", "\\;")


def _moment(value: str | None, end: bool = False) -> str | None:
    """'2026-11-01' or an ISO date-time → 'YYYY-MM-DD HH:MM:SS' (the API's format)."""
    if not value:
        return None
    value = str(value).strip()
    try:
        if len(value) == 10:
            d = date.fromisoformat(value)
            return f"{d.isoformat()} {'23:59:59' if end else '00:00:00'}"
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is not None:  # the API reads moments as Moscow time
            dt = dt.astimezone(_MSK)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise _err(400, "invalid_request", f"Bad date {value!r}, expected YYYY-MM-DD")


def _iso(value: Any) -> str | None:
    """API date-time 'YYYY-MM-DD HH:MM:SS.mmm' (Moscow time, md/_general.md) → ISO 8601 with +03:00."""
    if not isinstance(value, str) or len(value) < 16:
        return None
    return value[:19].replace(" ", "T") + "+03:00"


def _next(meta: dict, offset: int, count: int) -> int | None:
    size = meta.get("size")
    nxt = offset + count
    if isinstance(size, int):
        return nxt if nxt < size else None
    return nxt if meta.get("nextHref") else None


# ----------------------------------------------------------------------------- connect


def _normalize_token(token: str) -> str:
    token = (token or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not _TOKEN_RE.match(token):
        raise _err(400, "invalid_token", "This doesn't look like a МойСклад access token")
    return token


def _first_row(data: Any) -> dict:
    rows = data.get("rows") if isinstance(data, dict) else None
    first = rows[0] if isinstance(rows, list) and rows else None
    return first if isinstance(first, dict) else {}


async def connect(user_id: int, token: str) -> dict:
    token = _normalize_token(token)
    me = await _request(token, "GET", "context/employee", stored=False)
    if not isinstance(me, dict):
        raise _err(502, "unavailable", "МойСклад sent an unreadable answer")
    org_name = org_href = currency = None
    try:
        orgs = await _request(token, "GET", "entity/organization", params={"limit": 1}, stored=False)
        first = _first_row(orgs)
        org_name = first.get("name")
        org_href = _meta(first).get("href")
    except IntegrationError as e:  # no right to see legal entities: still usable for reading
        log.info("moysklad: organizations not readable: %s", e)
    try:
        cur = await _request(token, "GET", "entity/currency", params={"filter": "default=true", "limit": 1},
                             stored=False)
        currency = _first_row(cur).get("isoCode")
    except IntegrationError as e:
        log.info("moysklad: currency not readable: %s", e)
    account = {
        "organization": org_name,
        "login": me.get("uid"),
        "user_name": me.get("fullName") or me.get("name") or me.get("uid") or "МойСклад user",
        "currency": currency,
        "organization_href": org_href,
    }
    with SessionLocal() as db:
        row = db.scalar(select(MoySkladConnection).where(MoySkladConnection.user_id == user_id))
        if row is None:
            row = MoySkladConnection(user_id=user_id, token=token)
            db.add(row)
        row.token = token
        row.account = account
        db.commit()
    return {"status": "ok", "account": account_summary(user_id)}


async def disconnect(user_id: int) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(MoySkladConnection).where(MoySkladConnection.user_id == user_id))
        if row is not None:
            _sems.pop(row.token, None)
            db.delete(row)
            db.commit()


# ----------------------------------------------------------------------------- stock


def _stock_view(r: dict, currency: str | None) -> dict:
    meta = _meta(r)
    return {
        "id": _id_from_href(meta.get("href")),
        "type": meta.get("type"),
        "name": r.get("name") or "",
        "code": r.get("code"),
        "article": r.get("article"),
        "stock": _num(r.get("stock")),
        "reserve": _num(r.get("reserve")),
        "in_transit": _num(r.get("inTransit")),
        "quantity": _num(r.get("quantity")),
        "uom": (r.get("uom") or {}).get("name"),
        # TODO(verify): the docs state kopecks for `price`, not explicitly for `salePrice`; treated alike
        "sale_price": _money(r.get("salePrice")),
        "cost": _money(r.get("price")),
        "folder": (r.get("folder") or {}).get("name"),
        "currency": currency,
    }


async def list_stock(user_id: int, q: str | None = None, offset: int = 0, limit: int = PAGE,
                     only_in_stock: bool = False) -> dict:
    """Extended stock report: goods with stock, reserve, available and prices, searched by name."""
    conds = [f"stockMode={'positiveOnly' if only_in_stock else 'all'}", "quantityMode=all"]
    if q:
        conds.append(f"search={_escape_filter(q)}")
    data = await _get(user_id, "report/stock/all",
                      {"limit": limit, "offset": offset, "filter": ";".join(conds)})
    rows = (data or {}).get("rows") or []
    cur = _account(user_id).get("currency")
    items = [_stock_view(r, cur) for r in rows]
    return {"items": items, "next": _next((data or {}).get("meta") or {}, offset, len(rows))}


# ----------------------------------------------------------------------------- counterparties


def _counterparty_view(c: dict) -> dict:
    return {
        "id": c.get("id"),
        "name": c.get("name") or "",
        "phone": c.get("phone"),
        "email": c.get("email"),
        "inn": c.get("inn"),
        "company_type": c.get("companyType"),
        "address": c.get("actualAddress"),
        "tags": c.get("tags") or [],
        "sales_amount": _money(c.get("salesAmount")),
        "description": _trim(c.get("description"), 300),
        "url": _meta(c).get("uuidHref"),
    }


async def search_counterparties(user_id: int, q: str | None = None, offset: int = 0, limit: int = PAGE) -> dict:
    params: dict = {"limit": limit, "offset": offset}
    if q:
        params["search"] = q
    else:
        params["order"] = "updated,desc"
    data = await _get(user_id, "entity/counterparty", params)
    rows = (data or {}).get("rows") or []
    return {"items": [_counterparty_view(c) for c in rows],
            "next": _next((data or {}).get("meta") or {}, offset, len(rows))}


# ----------------------------------------------------------------------------- customer orders


def _state(obj: Any) -> tuple[str | None, str | None]:
    if not isinstance(obj, dict):
        return None, None
    color = obj.get("color")
    hex_color = f"#{int(color):06x}" if isinstance(color, int) else None
    return obj.get("name"), hex_color


def _order_view(o: dict, currency: str | None) -> dict:
    agent = o.get("agent") if isinstance(o.get("agent"), dict) else {}
    state_name, state_color = _state(o.get("state"))
    return {
        "id": o.get("id"),
        "name": o.get("name") or "",
        "moment": _iso(o.get("moment")),
        "sum": _money(o.get("sum")),
        "payed_sum": _money(o.get("payedSum")),
        "shipped_sum": _money(o.get("shippedSum")),
        "currency": currency,
        "state": state_name,
        "state_color": state_color,
        "agent_id": agent.get("id") or _id_from_href(_meta(agent).get("href")) or None,
        "agent_name": agent.get("name"),
        "description": _trim(o.get("description"), 300),
        "url": _meta(o).get("uuidHref"),
    }


async def list_orders(user_id: int, q: str | None = None, offset: int = 0, limit: int = PAGE,
                      date_from: str | None = None, date_to: str | None = None) -> dict:
    """Customer orders, newest first. `expand` works only with limit ≤ 100 (md/_general.md)."""
    params: dict = {"limit": min(limit, 100), "offset": offset, "order": "moment,desc", "expand": "agent,state"}
    if q:
        params["search"] = q
    conds = []
    if date_from:
        conds.append(f"moment>={_moment(date_from)}")
    if date_to:
        conds.append(f"moment<={_moment(date_to, end=True)}")
    if conds:
        params["filter"] = ";".join(conds)
    data = await _get(user_id, "entity/customerorder", params)
    rows = (data or {}).get("rows") or []
    cur = _account(user_id).get("currency")
    return {"items": [_order_view(o, cur) for o in rows],
            "next": _next((data or {}).get("meta") or {}, offset, len(rows))}


async def get_order(user_id: int, order_id: str) -> dict:
    order_id = _check_uuid(order_id, "order_id")
    o = await _get(user_id, f"entity/customerorder/{order_id}", {"expand": "agent,state,positions.assortment"})
    cur = _account(user_id).get("currency")
    view = _order_view(o or {}, cur)
    agent = (o or {}).get("agent") if isinstance((o or {}).get("agent"), dict) else {}
    view["agent_phone"] = agent.get("phone")
    view["agent_email"] = agent.get("email")
    view["shipment_address"] = (o or {}).get("shipmentAddress")
    view["description"] = _trim((o or {}).get("description"), 2000)
    positions = []
    for p in (((o or {}).get("positions") or {}).get("rows") or []):
        a = p.get("assortment") if isinstance(p.get("assortment"), dict) else {}
        qty = _num(p.get("quantity")) or 0.0
        price = _money(p.get("price")) or 0.0
        discount = _num(p.get("discount")) or 0.0
        positions.append({
            "id": p.get("id"),
            "assortment_id": a.get("id") or _id_from_href(_meta(a).get("href")),
            "name": a.get("name") or "",
            "code": a.get("code"),
            "quantity": qty,
            "price": price,
            "discount": discount,
            "sum": round(qty * price * (1 - discount / 100.0), 2),
            "shipped": _num(p.get("shipped")),
            "reserve": _num(p.get("reserve")),
        })
    view["positions"] = positions
    return view


# ----------------------------------------------------------------------------- reports


async def sales_report(user_id: int, date_from: str | None = None, date_to: str | None = None,
                       top: int = 15) -> dict:
    """Profitability by product for a period: totals and the best sellers."""
    today = date.today()
    start = _moment(date_from) or _moment((today - timedelta(days=30)).isoformat())
    end = _moment(date_to, end=True) or _moment(today.isoformat(), end=True)
    rows: list[dict] = []
    offset, complete = 0, False
    for _ in range(3):  # at most 3 pages of 100: the request budget is small
        data = await _get(user_id, "report/profit/byproduct",
                          {"momentFrom": start, "momentTo": end, "limit": 100, "offset": offset})
        page = (data or {}).get("rows") or []
        rows.extend(page)
        offset += len(page)
        if _next((data or {}).get("meta") or {}, offset - len(page), len(page)) is None:
            complete = True
            break
    # TODO(verify): sums in this report are treated as kopecks like the rest of the API
    items = [{
        "name": (r.get("assortment") or {}).get("name") or "",
        "code": (r.get("assortment") or {}).get("code"),
        "sold_quantity": _num(r.get("sellQuantity")) or 0.0,
        "sales_sum": _money(r.get("sellSum")) or 0.0,
        "cost_sum": _money(r.get("sellCostSum")) or 0.0,
        "profit": _money(r.get("profit")) or 0.0,
        "returns_sum": _money(r.get("returnSum")) or 0.0,
    } for r in rows]
    totals = {k: round(sum(i[k] for i in items), 2)
              for k in ("sold_quantity", "sales_sum", "cost_sum", "profit", "returns_sum")}
    items.sort(key=lambda i: i["sales_sum"], reverse=True)
    return {
        "period": {"from": start, "to": end},
        "currency": _account(user_id).get("currency"),
        "products_counted": len(items),
        "complete": complete,
        "totals": totals,
        "top_products": items[:top],
    }


async def dashboard(user_id: int, period: str = "day") -> dict:
    if period not in ("day", "week", "month"):
        raise _err(400, "invalid_request", "period must be day, week or month")
    d = await _get(user_id, f"report/dashboard/{period}") or {}
    sales, orders, money = d.get("sales") or {}, d.get("orders") or {}, d.get("money") or {}
    # TODO(verify): dashboard amounts are treated as kopecks like the rest of the API
    return {
        "period": period,
        "currency": _account(user_id).get("currency"),
        "sales": {"count": sales.get("count"), "amount": _money(sales.get("amount")),
                  "change_vs_previous": _money(sales.get("movementAmount"))},
        "orders": {"count": orders.get("count"), "amount": _money(orders.get("amount")),
                   "change_vs_previous": _money(orders.get("movementAmount"))},
        "money": {"income": _money(money.get("income")), "outcome": _money(money.get("outcome")),
                  "balance": _money(money.get("balance")), "change_today": _money(money.get("todayMovement")),
                  "change_period": _money(money.get("movement"))},
    }


# ----------------------------------------------------------------------------- writes (gated in tools.py)


def _ref(kind: str, obj_id: str) -> dict:
    return {"meta": {"href": f"{BASE_URL}/entity/{kind}/{obj_id}", "type": kind, "mediaType": "application/json"}}


async def create_counterparty(user_id: int, name: str, phone: str | None = None, email: str | None = None,
                              inn: str | None = None, company_type: str | None = None,
                              address: str | None = None, description: str | None = None) -> dict:
    name = (name or "").strip()
    if not name:
        raise _err(400, "invalid_request", "name is required")
    body: dict = {"name": name[:255]}
    for key, value, limit in (("phone", phone, 255), ("email", email, 255), ("actualAddress", address, 255),
                              ("description", description, 4096)):
        if value not in (None, ""):
            body[key] = str(value)[:limit]
    if company_type:
        if company_type not in _COMPANY_TYPES:
            raise _err(400, "invalid_request", f"company_type must be one of {', '.join(_COMPANY_TYPES)}")
        body["companyType"] = company_type
    if inn not in (None, ""):
        inn = str(inn)
        if company_type and company_type.endswith("UZ"):
            # Uzbek types keep tax ids in mod__requisites__uz: STIR (9 digits) as `inn`, PINFL (14) as `pinfl`;
            # the top-level `inn` is for RU types only (dictionaries/_counterparty.md, "Реквизиты Узбекистана").
            body["mod__requisites__uz"] = {"pinfl" if len(inn) == 14 else "inn": inn[:20]}
        else:
            body["inn"] = inn[:255]
    c = await _post(user_id, "entity/counterparty", body)
    return {"id": (c or {}).get("id"), "name": (c or {}).get("name"), "url": _meta(c).get("uuidHref")}


async def _organization_href(user_id: int) -> str:
    href = _account(user_id).get("organization_href")
    if href:
        return href
    orgs = await _get(user_id, "entity/organization", {"limit": 1})
    first = ((orgs or {}).get("rows") or [None])[0] or {}
    href = _meta(first).get("href")
    if not href:
        raise _err(400, "invalid_request", "No legal entity (organization) found in МойСклад to put on the order")
    return href


async def _default_price(user_id: int, kind: str, obj_id: str) -> float | None:
    """The first sale price of a product, in minor units; None if it has none."""
    try:
        item = await _get(user_id, f"entity/{kind}/{obj_id}")
    except IntegrationError:
        return None
    prices = (item or {}).get("salePrices") or []
    value = prices[0].get("value") if prices and isinstance(prices[0], dict) else None
    return float(value) if value not in (None, "") else None


async def create_order(user_id: int, agent_id: str, positions: list[dict], description: str | None = None) -> dict:
    agent_id = _check_uuid(agent_id, "agent_id")
    if not isinstance(positions, list) or not positions:
        raise _err(400, "invalid_request", "positions must be a non-empty list")
    if len(positions) > 100:
        raise _err(400, "invalid_request", "At most 100 positions per order")
    body_positions = []
    for i, p in enumerate(positions):
        if not isinstance(p, dict):
            raise _err(400, "invalid_request", f"positions[{i}] must be an object")
        kind = str(p.get("type") or "product")
        if kind not in _ASSORTMENT_TYPES:
            raise _err(400, "invalid_request", f"positions[{i}].type must be one of {', '.join(_ASSORTMENT_TYPES)}")
        pid = _check_uuid(str(p.get("id") or ""), f"positions[{i}].id")
        qty = _num(p.get("quantity"))
        if not qty or qty <= 0:
            raise _err(400, "invalid_request", f"positions[{i}].quantity must be positive")
        price = _num(p.get("price"))
        minor = round(price * 100) if price is not None else await _default_price(user_id, kind, pid)
        pos: dict = {"quantity": qty, "assortment": _ref(kind, pid)}
        if minor is not None:
            pos["price"] = minor
        body_positions.append(pos)
    org_href = await _organization_href(user_id)
    body: dict = {
        "organization": {"meta": {"href": org_href, "type": "organization", "mediaType": "application/json"}},
        "agent": _ref("counterparty", agent_id),
        "positions": body_positions,
    }
    if description:
        body["description"] = str(description)[:4096]
    o = await _post(user_id, "entity/customerorder", body)
    return {"id": (o or {}).get("id"), "name": (o or {}).get("name"), "sum": _money((o or {}).get("sum")),
            "currency": _account(user_id).get("currency"), "url": _meta(o).get("uuidHref")}
