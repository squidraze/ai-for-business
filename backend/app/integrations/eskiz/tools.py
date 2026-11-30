"""AI tools over Eskiz SMS. Reads are free; every send is gated: the user approves it first."""

import re

from app.ai.tools import Tool, fn_schema
from app.integrations.eskiz import client as eskiz
from app.integrations.eskiz.client import ID, MAX_BATCH


async def _balance(uid: int, a: dict):
    return await eskiz.get_balance(uid)


async def _account(uid: int, a: dict):
    return await eskiz.get_user(uid)


async def _history(uid: int, a: dict):
    result = await eskiz.history(
        uid,
        days=a.get("days") or 7,
        start=a.get("start_date") or None,
        end=a.get("end_date") or None,
        page=int(a.get("page") or 1),
        page_size=50,
        text_limit=200,
    )
    if not result["items"]:
        return f"No SMS were sent between {result['start_date']} and {result['to_date']} (Tashkent time)."
    return result


async def _nicks(uid: int, a: dict):
    nicks = await eskiz.list_nicks(uid)
    if not nicks:
        return f"No sender names are registered; SMS go from Eskiz's default sender {eskiz.DEFAULT_SENDER}."
    return nicks


async def _templates(uid: int, a: dict):
    templates = await eskiz.list_templates(uid)
    if not templates:
        return "No SMS templates on this Eskiz account yet. Templates are added and moderated in the Eskiz cabinet."
    return templates


async def _status(uid: int, a: dict):
    return await eskiz.message_status(uid, str(a["message_id"]))


async def _send(uid: int, a: dict):
    return await eskiz.send_sms(uid, str(a["phone"]), str(a["text"]), sender=a.get("sender") or None)


async def _send_batch(uid: int, a: dict):
    return await eskiz.send_batch(uid, a.get("phones") or [], str(a["text"]), sender=a.get("sender") or None)


def _phone(raw) -> str:
    try:
        return "+" + eskiz.normalize_phone(raw)
    except Exception:
        return f"{raw} (invalid number)"


def _sender_line(a: dict) -> str:
    return f"From: {a.get('sender') or 'default sender'}"


def _summarize_send(a: dict) -> tuple[str, str]:
    lines = [f"To: {_phone(a.get('phone'))}", _sender_line(a), "", str(a.get("text") or "")]
    return "Send an SMS via Eskiz", "\n".join(lines)


def _summarize_batch(a: dict) -> tuple[str, str]:
    raw = a.get("phones") or []
    if isinstance(raw, str):
        raw = re.split(r"[,;\n]+", raw)  # the same split as normalize_phones
    if not isinstance(raw, list):
        raw = [raw]
    # what send_batch will really send to: blanks skipped, duplicates (in any spelling) once
    phones: list[str] = []
    for p in raw:
        if str(p or "").strip() and _phone(p) not in phones:
            phones.append(_phone(p))
    shown = ", ".join(phones[:20])
    more = f" and {len(phones) - 20} more" if len(phones) > 20 else ""
    lines = [f"To ({len(phones)}): {shown}{more}", _sender_line(a), "", str(a.get("text") or "")]
    return f"Send an SMS to {len(phones)} numbers via Eskiz", "\n".join(lines)


_SENDER = {
    "type": "string",
    "description": "Optional sender name (nick) from eskiz_sender_names; default: the account's first one.",
}
_TEXT = {"type": "string", "description": "SMS text; must match a template approved by Eskiz moderation."}

TOOLS: list[Tool] = [
    Tool(ID, fn_schema("eskiz_balance", "Current Eskiz SMS balance of the user's account (in UZS).", {}, []), _balance),
    Tool(ID, fn_schema(
        "eskiz_account", "The connected Eskiz account: email, name, status and balance.", {}, []), _account),
    Tool(ID, fn_schema(
        "eskiz_sms_history",
        "SMS sent from the user's Eskiz account for a period (50 per page): recipient, text, delivery status "
        "(DELIVERED, ACCEPTED, REJECTED...) and cost. Default: the last 7 days.",
        {"days": {"type": "integer", "description": "Look back this many days (ignored when start_date is given)."},
         "start_date": {"type": "string", "description": "YYYY-MM-DD, Tashkent time."},
         "end_date": {"type": "string", "description": "YYYY-MM-DD, inclusive; default now."},
         "page": {"type": "integer", "description": "The `next` value of the previous page."}}, []),
        _history),
    Tool(ID, fn_schema("eskiz_sender_names", "Sender names (nicks) registered on the Eskiz account.", {}, []), _nicks),
    Tool(ID, fn_schema(
        "eskiz_templates",
        "SMS templates of the Eskiz account with their moderation status (moderation, inproccess, service, "
        "reklama, rejected). Only texts matching an approved (service/reklama) template are delivered.", {}, []),
        _templates),
    Tool(ID, fn_schema(
        "eskiz_sms_status", "Delivery status of one SMS by the request id returned when it was sent.",
        {"message_id": {"type": "string"}}, ["message_id"]), _status),
    Tool(ID, fn_schema(
        "eskiz_send_sms",
        "Send one SMS to an Uzbek mobile number via Eskiz. The user is asked to approve it first.",
        {"phone": {"type": "string", "description": "Uzbek mobile number, e.g. +998901234567."},
         "text": _TEXT, "sender": _SENDER}, ["phone", "text"]),
        _send, gated=True, summarize=_summarize_send),
    Tool(ID, fn_schema(
        "eskiz_send_batch",
        f"Send the same SMS to several Uzbek mobile numbers (at most {MAX_BATCH}) via Eskiz. Approval required.",
        {"phones": {"type": "array", "items": {"type": "string"}, "description": "Uzbek mobile numbers."},
         "text": _TEXT, "sender": _SENDER}, ["phones", "text"]),
        _send_batch, gated=True, summarize=_summarize_batch),
]
