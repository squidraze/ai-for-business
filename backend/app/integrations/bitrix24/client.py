"""Bitrix24 CRM integration client over an *incoming webhook*.

The user creates "Inbound webhook" in their portal (Developer resources → Other) and pastes the
URL `https://<portal>/rest/<user_id>/<token>/`. Every REST method is then
`POST {webhook_url}{method}.json` with a JSON body; the answer is
`{result, next?, total?}` or `{error, error_description}`. No OAuth, nothing in .env.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.base import http_client
from app.integrations.bitrix24.models import BitrixConnection
from app.integrations.bitrix24.schemas import ID_RE, parse_webhook
from app.integrations.errors import IntegrationError, NotConnected, common_messages, register_messages
from app.lib.url_guard import UnsafeUrl, ensure_public_host

log = logging.getLogger("integrations.bitrix24")

ID = "bitrix24"
NOT_CONNECTED = "Bitrix24 is not connected"
PAGE = 50

# Bitrix allows ~2 requests/s per portal; keep this process polite.
_sem = asyncio.Semaphore(2)
# stage/status names change rarely — cache per portal
_dict_cache: dict[tuple[str, str], dict[str, str]] = {}
_user_cache: dict[tuple[str, str], str] = {}

register_messages({
    **common_messages(ID, "Bitrix24"),
    "bitrix24_invalid_webhook": "This doesn't look like a working Bitrix24 webhook URL",
    "bitrix24_crm_not_allowed": "The webhook has no CRM permission",
})


def _err(status_code: int, code: str, message: str) -> IntegrationError:
    return IntegrationError(status_code, f"{ID}_{code}", message)


# ----------------------------------------------------------------------------- storage


def _row(user_id: int) -> BitrixConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(BitrixConnection).where(BitrixConnection.user_id == user_id))


def _stored_url(row: BitrixConnection | None) -> str | None:
    """The stored webhook if it still passes the static SSRF rules, else None.

    A webhook saved before the rules existed (http://, an IP, a sub-path) counts as
    "not connected": the user reconnects with a proper one."""
    if row is None or not row.webhook_url:
        return None
    try:
        return parse_webhook(row.webhook_url)
    except UnsafeUrl:
        log.warning("stored Bitrix24 webhook of user %s fails the URL rules", row.user_id)
        return None


def _base(user_id: int) -> str:
    url = _stored_url(_row(user_id))
    if url is None:
        raise NotConnected(ID, NOT_CONNECTED)
    return url


def _portal(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


async def is_connected(user_id: int) -> bool:
    return _stored_url(_row(user_id)) is not None


def account_summary(user_id: int) -> dict | None:
    row = _row(user_id)
    return row.account if row else None


# ----------------------------------------------------------------------------- transport


async def _ensure_public(base: str, *, field: str | None = None) -> None:
    """SSRF guard before every request: the portal host must resolve to public addresses only.

    A private address is a bad webhook (400 invalid_webhook). An unresolvable host is a typo
    while connecting (`field` set → 400 on the field) and a transient outage for a stored one (502)."""
    host = urlparse(base).hostname or ""
    try:
        await ensure_public_host(host)
    except UnsafeUrl as e:
        if e.reason == "unresolvable" and field is None:
            raise _err(502, "unavailable", e.message) from None
        raise IntegrationError(400, f"{ID}_invalid_webhook", e.message, field=field) from None


async def _call_url(base: str, method: str, params: dict | None = None) -> dict:
    if not re.fullmatch(r"[a-z][a-z0-9_.]{1,80}", method):
        raise _err(400, "invalid_request", "Invalid Bitrix24 method name")
    url = f"{base}{method}.json"
    await _ensure_public(base)
    async with _sem:
        for attempt in range(3):
            try:
                async with http_client(15) as http:
                    # never follow redirects: a public portal could bounce us to an internal address
                    r = await http.post(url, json=params or {}, follow_redirects=False)
            except httpx.HTTPError as e:
                raise _err(502, "unavailable", f"Bitrix24 is unreachable: {type(e).__name__}") from e
            if 300 <= r.status_code < 400:
                raise _err(400, "invalid_webhook", "The portal redirected the request — check the webhook address")
            try:
                data = r.json()
            except ValueError:
                if r.status_code >= 500:
                    raise _err(502, "unavailable", f"Bitrix24 is unavailable (HTTP {r.status_code})")
                # not the REST API at all (wrong host, portal gone, a proxy page)
                raise _err(
                    400, "invalid_webhook", f"The portal answered HTTP {r.status_code}, not Bitrix24 REST — check the webhook address"
                )
            if not isinstance(data, dict):
                raise _err(400, "invalid_webhook", "The portal did not answer like Bitrix24 REST — check the webhook address")
            err = data.get("error")
            if err == "QUERY_LIMIT_EXCEEDED":
                if attempt < 2:
                    await asyncio.sleep(1.0 + attempt)
                    continue
                break
            if r.status_code >= 500:
                raise _err(502, "unavailable", f"Bitrix24 is unavailable (HTTP {r.status_code})")
            if err or r.status_code >= 400:
                desc = data.get("error_description") or err or r.text[:200]
                if r.status_code == 401 or err in ("INVALID_CREDENTIALS", "NO_AUTH_FOUND", "expired_token"):
                    raise _err(400, "invalid_webhook", f"Bitrix24 rejected the webhook: {desc}")
                if err == "insufficient_scope" or r.status_code == 403:
                    raise _err(403, "forbidden", f"The webhook lacks a permission (scope) for {method}: {desc}")
                if r.status_code == 404 and not err:
                    raise _err(400, "invalid_webhook", "That URL is not a Bitrix24 webhook (404)")
                raise _err(400, "invalid_request", f"Bitrix24 {method}: {desc}")
            return data
    raise _err(429, "rate_limited", "Bitrix24 rate limit, try again in a few seconds")


async def _call(user_id: int, method: str, params: dict | None = None) -> dict:
    return await _call_url(_base(user_id), method, params)


# ----------------------------------------------------------------------------- connect


def _normalize(url: str) -> str:
    """Canonical webhook URL (same rules as the request schema), or 400 invalid_webhook."""
    try:
        return parse_webhook(url)
    except UnsafeUrl as e:
        raise IntegrationError(400, f"{ID}_invalid_webhook", e.message, field="webhook_url") from None


def _check_id(value: Any, what: str = "id") -> str:
    s = str(value).strip()
    if isinstance(value, bool) or not ID_RE.match(s):
        raise _err(400, "invalid_request", f"{what} must be a positive number")
    return s


async def connect(user_id: int, webhook_url: str) -> dict:
    url = _normalize(webhook_url)
    await _ensure_public(url, field="webhook_url")
    data = await _call_url(url, "profile")
    p = data.get("result") or {}
    name = " ".join(x for x in (p.get("NAME"), p.get("LAST_NAME")) if x) or p.get("EMAIL") or "Bitrix24 user"
    account = {"portal": urlparse(url).netloc, "user_name": name, "user_id": str(p.get("ID") or "")}
    # the webhook must be able to read the CRM, or nothing else will work
    try:
        await _call_url(url, "crm.deal.list", {"select": ["ID"], "start": 0})
    except IntegrationError as e:
        if e.code in (f"{ID}_unavailable", f"{ID}_rate_limited"):
            raise
        raise _err(400, "crm_not_allowed", f"Connected, but the CRM is not available — tick the CRM permission on the webhook. ({e})")
    with SessionLocal() as db:
        row = db.scalar(select(BitrixConnection).where(BitrixConnection.user_id == user_id))
        if row is None:
            row = BitrixConnection(user_id=user_id, webhook_url=url)
            db.add(row)
        row.webhook_url = url
        row.account = account
        db.commit()
    return {"status": "ok", "account": account}


async def disconnect(user_id: int) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(BitrixConnection).where(BitrixConnection.user_id == user_id))
        if row is not None:
            db.delete(row)
            db.commit()


# ----------------------------------------------------------------------------- lookups


async def _statuses(user_id: int, entity_id: str) -> dict[str, str]:
    base = _base(user_id)
    key = (base, entity_id)
    if key not in _dict_cache:
        try:
            data = await _call_url(base, "crm.status.list", {"filter": {"ENTITY_ID": entity_id}})
        except IntegrationError:
            return {}  # not cached: a transient failure must not hide stage names until restart
        _dict_cache[key] = {s["STATUS_ID"]: s["NAME"] for s in data.get("result") or []}
    return _dict_cache[key]


async def _stage_name(user_id: int, stage_id: str | None, category_id: Any) -> str:
    if not stage_id:
        return ""
    cat = str(category_id or "0")
    names = await _statuses(user_id, "DEAL_STAGE" if cat == "0" else f"DEAL_STAGE_{cat}")
    return names.get(stage_id) or stage_id


async def _user_name(user_id: int, uid: Any) -> str | None:
    if not uid:
        return None
    base = _base(user_id)
    key = (base, str(uid))
    if key not in _user_cache:
        try:
            data = await _call_url(base, "user.get", {"ID": str(uid)})
            u = (data.get("result") or [{}])[0]
            _user_cache[key] = " ".join(x for x in (u.get("NAME"), u.get("LAST_NAME")) if x) or f"User {uid}"
        except IntegrationError:
            _user_cache[key] = f"User {uid}"
    return _user_cache[key]


async def _contact_name(user_id: int, cid: Any) -> str | None:
    if not cid or str(cid) == "0":
        return None
    try:
        c = (await _call(user_id, "crm.contact.get", {"id": cid})).get("result") or {}
        return " ".join(x for x in (c.get("NAME"), c.get("LAST_NAME")) if x) or None
    except IntegrationError:
        return None


async def _company_title(user_id: int, cid: Any) -> str | None:
    if not cid or str(cid) == "0":
        return None
    try:
        return ((await _call(user_id, "crm.company.get", {"id": cid})).get("result") or {}).get("TITLE")
    except IntegrationError:
        return None


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _first_multi(v) -> str | None:
    # PHONE / EMAIL come as [{VALUE, VALUE_TYPE}]
    if isinstance(v, list) and v:
        return v[0].get("VALUE")
    return None


# ----------------------------------------------------------------------------- deals & leads

DEAL_SELECT = ["ID", "TITLE", "STAGE_ID", "CATEGORY_ID", "OPPORTUNITY", "CURRENCY_ID", "CONTACT_ID",
               "COMPANY_ID", "ASSIGNED_BY_ID", "DATE_CREATE", "DATE_MODIFY", "COMMENTS"]
LEAD_SELECT = ["ID", "TITLE", "STATUS_ID", "NAME", "LAST_NAME", "PHONE", "EMAIL", "OPPORTUNITY", "CURRENCY_ID",
               "ASSIGNED_BY_ID", "SOURCE_ID", "DATE_CREATE", "DATE_MODIFY", "COMMENTS"]


async def _deal_view(user_id: int, d: dict, full: bool = False) -> dict:
    base = _base(user_id)
    out = {
        "id": str(d.get("ID")),
        "title": d.get("TITLE") or "",
        "stage_id": d.get("STAGE_ID") or "",
        "stage_name": await _stage_name(user_id, d.get("STAGE_ID"), d.get("CATEGORY_ID")),
        "opportunity": _num(d.get("OPPORTUNITY")),
        "currency": d.get("CURRENCY_ID"),
        "contact_name": None,
        "company_title": None,
        "assigned_name": await _user_name(user_id, d.get("ASSIGNED_BY_ID")),
        "date_create": d.get("DATE_CREATE"),
        "date_modify": d.get("DATE_MODIFY"),
        "comments_text": d.get("COMMENTS") or None,
        "url": f"{_portal(base)}/crm/deal/details/{d.get('ID')}/",
    }
    if full:
        out["contact_name"] = await _contact_name(user_id, d.get("CONTACT_ID"))
        out["company_title"] = await _company_title(user_id, d.get("COMPANY_ID"))
    return out


async def _lead_view(user_id: int, d: dict) -> dict:
    base = _base(user_id)
    statuses = await _statuses(user_id, "STATUS")
    sources = await _statuses(user_id, "SOURCE")
    return {
        "id": str(d.get("ID")),
        "title": d.get("TITLE") or "",
        "status_id": d.get("STATUS_ID") or "",
        "status_name": statuses.get(d.get("STATUS_ID") or "") or d.get("STATUS_ID") or "",
        "name": " ".join(x for x in (d.get("NAME"), d.get("LAST_NAME")) if x) or None,
        "phone": _first_multi(d.get("PHONE")),
        "email": _first_multi(d.get("EMAIL")),
        "opportunity": _num(d.get("OPPORTUNITY")),
        "currency": d.get("CURRENCY_ID"),
        "assigned_name": await _user_name(user_id, d.get("ASSIGNED_BY_ID")),
        "source": sources.get(d.get("SOURCE_ID") or "") or d.get("SOURCE_ID"),
        "date_create": d.get("DATE_CREATE"),
        "date_modify": d.get("DATE_MODIFY"),
        "comments_text": d.get("COMMENTS") or None,
        "url": f"{_portal(base)}/crm/lead/details/{d.get('ID')}/",
    }


async def list_deals(user_id: int, q: str | None = None, start: int = 0, stage: str | None = None) -> dict:
    flt: dict = {}
    if q:
        flt["%TITLE"] = q
    if stage:
        flt["STAGE_ID"] = stage
    data = await _call(user_id, "crm.deal.list",
                       {"order": {"DATE_MODIFY": "DESC"}, "filter": flt, "select": DEAL_SELECT, "start": start})
    items = [await _deal_view(user_id, d) for d in data.get("result") or []]
    return {"items": items, "next": data.get("next"), "total": data.get("total")}


async def list_leads(user_id: int, q: str | None = None, start: int = 0) -> dict:
    flt = {"%TITLE": q} if q else {}
    data = await _call(user_id, "crm.lead.list",
                       {"order": {"DATE_MODIFY": "DESC"}, "filter": flt, "select": LEAD_SELECT, "start": start})
    items = [await _lead_view(user_id, d) for d in data.get("result") or []]
    return {"items": items, "next": data.get("next"), "total": data.get("total")}


async def comments(user_id: int, entity: str, entity_id: str) -> list[dict]:
    data = await _call(user_id, "crm.timeline.comment.list", {
        "filter": {"ENTITY_ID": entity_id, "ENTITY_TYPE": entity},
        "select": ["ID", "COMMENT", "AUTHOR_ID", "CREATED"],
        "order": {"CREATED": "DESC"},
    })
    out = []
    for c in data.get("result") or []:
        text = re.sub(r"\[/?[a-zA-Z]+[^\]]*\]", "", c.get("COMMENT") or "")  # strip BB-code
        out.append({"id": str(c.get("ID")), "text": text, "author_name": await _user_name(user_id, c.get("AUTHOR_ID")),
                    "created": c.get("CREATED")})
    return out


async def get_deal(user_id: int, deal_id: str) -> dict:
    deal_id = _check_id(deal_id, "deal_id")
    d = (await _call(user_id, "crm.deal.get", {"id": deal_id})).get("result")
    if not d:
        raise _err(404, "not_found", f"Deal {deal_id} not found")
    view = await _deal_view(user_id, d, full=True)
    view["comments"] = await comments(user_id, "deal", view["id"])
    return view


async def get_lead(user_id: int, lead_id: str) -> dict:
    lead_id = _check_id(lead_id, "lead_id")
    d = (await _call(user_id, "crm.lead.get", {"id": lead_id})).get("result")
    if not d:
        raise _err(404, "not_found", f"Lead {lead_id} not found")
    view = await _lead_view(user_id, d)
    view["comments"] = await comments(user_id, "lead", view["id"])
    return view


async def add_comment(user_id: int, entity: str, entity_id: str, text: str) -> dict:
    if entity not in ("deal", "lead", "contact", "company"):
        raise _err(400, "invalid_request", "entity must be deal, lead, contact or company")
    entity_id = _check_id(entity_id, "entity_id")
    data = await _call(user_id, "crm.timeline.comment.add",
                       {"fields": {"ENTITY_ID": int(entity_id), "ENTITY_TYPE": entity, "COMMENT": text}})
    return {"id": str(data.get("result"))}


# ----------------------------------------------------------------------------- AI-facing helpers


async def deal_stages(user_id: int, category_id: str = "0") -> list[dict]:
    names = await _statuses(user_id, "DEAL_STAGE" if str(category_id) == "0" else f"DEAL_STAGE_{category_id}")
    return [{"id": k, "name": v} for k, v in names.items()]


async def search_contacts(user_id: int, q: str) -> list[dict]:
    seen: dict[str, dict] = {}
    select_ = ["ID", "NAME", "LAST_NAME", "PHONE", "EMAIL", "COMPANY_ID", "POST"]
    filters = [{"%LAST_NAME": q}, {"%NAME": q}]
    if "@" in q:
        filters = [{"EMAIL": q}]
    elif re.fullmatch(r"[+\d\s()-]{5,}", q):
        filters = [{"PHONE": q}]
    for flt in filters:
        data = await _call(user_id, "crm.contact.list", {"filter": flt, "select": select_})
        for c in data.get("result") or []:
            seen[str(c["ID"])] = {
                "id": str(c["ID"]),
                "name": " ".join(x for x in (c.get("NAME"), c.get("LAST_NAME")) if x),
                "phone": _first_multi(c.get("PHONE")),
                "email": _first_multi(c.get("EMAIL")),
                "position": c.get("POST"),
                "company": await _company_title(user_id, c.get("COMPANY_ID")),
                "url": f"{_portal(_base(user_id))}/crm/contact/details/{c['ID']}/",
            }
    return list(seen.values())[:PAGE]


async def search_companies(user_id: int, q: str) -> list[dict]:
    data = await _call(user_id, "crm.company.list",
                       {"filter": {"%TITLE": q}, "select": ["ID", "TITLE", "PHONE", "EMAIL", "INDUSTRY"]})
    return [{"id": str(c["ID"]), "title": c.get("TITLE"), "phone": _first_multi(c.get("PHONE")),
             "email": _first_multi(c.get("EMAIL")), "industry": c.get("INDUSTRY"),
             "url": f"{_portal(_base(user_id))}/crm/company/details/{c['ID']}/"} for c in data.get("result") or []]


async def create_lead(user_id: int, title: str, name: str | None = None, phone: str | None = None,
                      email: str | None = None, comments: str | None = None, opportunity: float | None = None) -> dict:
    fields: dict = {"TITLE": title}
    if name:
        parts = name.split(" ", 1)
        fields["NAME"] = parts[0]
        if len(parts) > 1:
            fields["LAST_NAME"] = parts[1]
    if phone:
        fields["PHONE"] = [{"VALUE": phone, "VALUE_TYPE": "WORK"}]
    if email:
        fields["EMAIL"] = [{"VALUE": email, "VALUE_TYPE": "WORK"}]
    if comments:
        fields["COMMENTS"] = comments
    if opportunity is not None:
        fields["OPPORTUNITY"] = opportunity
    lead_id = (await _call(user_id, "crm.lead.add", {"fields": fields})).get("result")
    return {"id": str(lead_id), "url": f"{_portal(_base(user_id))}/crm/lead/details/{lead_id}/"}


async def create_deal(user_id: int, title: str, opportunity: float | None = None, currency: str | None = None,
                      stage_id: str | None = None, contact_id: str | None = None, company_id: str | None = None,
                      comments: str | None = None) -> dict:
    fields: dict = {"TITLE": title}
    for k, v in (("OPPORTUNITY", opportunity), ("CURRENCY_ID", currency), ("STAGE_ID", stage_id),
                 ("CONTACT_ID", contact_id), ("COMPANY_ID", company_id), ("COMMENTS", comments)):
        if v not in (None, ""):
            fields[k] = v
    deal_id = (await _call(user_id, "crm.deal.add", {"fields": fields})).get("result")
    return {"id": str(deal_id), "url": f"{_portal(_base(user_id))}/crm/deal/details/{deal_id}/"}


async def update_deal(user_id: int, deal_id: str, fields: dict) -> dict:
    allowed = {"title": "TITLE", "stage_id": "STAGE_ID", "opportunity": "OPPORTUNITY", "currency": "CURRENCY_ID",
               "comments": "COMMENTS", "assigned_by_id": "ASSIGNED_BY_ID"}
    payload = {allowed[k]: v for k, v in (fields or {}).items() if k in allowed and v not in (None, "")}
    if not payload:
        raise _err(400, "invalid_request", f"Nothing to update; allowed fields: {', '.join(allowed)}")
    deal_id = _check_id(deal_id, "deal_id")
    await _call(user_id, "crm.deal.update", {"id": deal_id, "fields": payload})
    return {"id": str(deal_id), "updated": list(payload)}


async def list_tasks(user_id: int, q: str | None = None, only_mine: bool = True) -> list[dict]:
    flt: dict = {"!STATUS": 5}  # 5 = completed
    if q:
        flt["%TITLE"] = q
    if only_mine:
        acc = account_summary(user_id) or {}
        if acc.get("user_id"):
            flt["RESPONSIBLE_ID"] = acc["user_id"]
    data = await _call(user_id, "tasks.task.list", {
        "filter": flt, "order": {"DEADLINE": "ASC"},
        "select": ["ID", "TITLE", "STATUS", "DEADLINE", "RESPONSIBLE_ID", "CREATED_DATE"],
    })
    tasks = (data.get("result") or {}).get("tasks") or []
    return [{"id": str(t.get("id")), "title": t.get("title"), "status": t.get("status"),
             "deadline": t.get("deadline"), "responsible_id": t.get("responsibleId")} for t in tasks]


async def create_task(user_id: int, title: str, description: str | None = None, deadline: str | None = None,
                      responsible_id: str | None = None) -> dict:
    acc = account_summary(user_id) or {}
    fields: dict = {"TITLE": title, "RESPONSIBLE_ID": responsible_id or acc.get("user_id") or 1}
    if description:
        fields["DESCRIPTION"] = description
    if deadline:
        fields["DEADLINE"] = deadline
    data = await _call(user_id, "tasks.task.add", {"fields": fields})
    task = (data.get("result") or {}).get("task") or {}
    return {"id": str(task.get("id")), "title": task.get("title")}
