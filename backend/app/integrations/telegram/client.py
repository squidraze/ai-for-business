"""Telegram integration client: a real user account over MTProto (Telethon).

One connected TelegramClient per user is cached in memory. The same instance is used between
send_code and sign_in (Telegram ties the phone_code_hash to the auth key), and the
StringSession is also persisted right after send_code, so a backend restart in between still
works. All public functions take `user_id` and return plain JSON-able dicts/lists.

This is the opt-in "full account access" mode. Telegram puts accounts that log in through
unofficial clients under observation and bans them for flooding/spam, so this module keeps the
account's footprint small: it honours FLOOD_WAIT without retrying early, only replies to people
who wrote first, paces and caps sends, and limits login code requests. The StringSession (full
access to the account) is encrypted at rest with app.lib.secrets.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import random
import re
import time
from collections import OrderedDict, deque
from typing import Any

from sqlalchemy import select
from telethon import TelegramClient, errors as tg_errors, utils as tg_utils
from telethon.sessions import StringSession
from telethon.tl import types as tl

from app.config import settings
from app.db import SessionLocal
from app.integrations.base import UserLocks
from app.integrations.errors import IntegrationError, NotConnected, common_messages, register_messages
from app.integrations.telegram.models import TelegramSession
from app.lib.secrets import SecretDecryptError, decrypt_secret, encrypt_secret, encryption_enabled, is_encrypted
from app.lib.user_data import on_user_delete

log = logging.getLogger("integrations.telegram")

ID = "telegram"
NOT_CONNECTED = "Telegram is not connected"

MSG_SPAM_LIMITED = ("Telegram has temporarily restricted sending messages from this account (spam suspicion). "
                    "Wait a while; you can check the account status with @SpamBot in Telegram")
MSG_FROZEN = "Telegram has frozen this account; open Telegram to see the details"
MSG_FIRST_CONTACT = ("To keep your account safe, the assistant only replies to people who wrote to you first")
MSG_THROTTLED = "Messages are sent with a pause between them to keep your account safe, try again shortly"
MSG_SEND_LIMIT = "Too many messages sent from this account recently, try again later"
MSG_DUPLICATE = "The same text was already sent to many chats recently; Telegram treats this as spam"
MSG_CODE_LIMIT = "Too many login code requests, try again later"

register_messages({
    **common_messages(ID, "Telegram"),
    "telegram_invalid_code": "Invalid code",
    "telegram_code_expired": "The code has expired, request a new one",
    "telegram_invalid_phone": "Invalid phone number",
    "telegram_phone_banned": "This phone number is banned by Telegram",
    "telegram_wrong_password": "Wrong password",
    "telegram_chat_not_found": "Chat not found or not accessible",
    "telegram_phone_required": "Phone is required",
    "telegram_code_required": "Code is required",
    "telegram_code_not_requested": "Request a code first",
    "telegram_password_missing": "Password is required",
    "telegram_empty_message": "Message text is empty",
    "telegram_empty_query": "Search query is empty",
    "telegram_spam_limited": MSG_SPAM_LIMITED,
    "telegram_account_frozen": MSG_FROZEN,
    "telegram_first_contact_blocked": MSG_FIRST_CONTACT,
    "telegram_send_throttled": MSG_THROTTLED,
    "telegram_send_limit_reached": MSG_SEND_LIMIT,
    "telegram_duplicate_text_limited": MSG_DUPLICATE,
    "telegram_code_rate_limited": MSG_CODE_LIMIT,
})

# ---- anti-ban guardrails (constants, not env: they protect the user's account, not a deploy knob)
# Telethon sleeps by itself only on FLOOD_WAIT up to this many seconds; longer waits are raised
# and remembered (see _flood_until), so a request never sleeps past the 30 s request ceiling.
FLOOD_SLEEP_THRESHOLD_SECONDS = 5
# replies only: a private chat must have an incoming message among its last N messages
FIRST_CONTACT_HISTORY = 50
# pacing between two sends of one user: minimum gap plus random jitter (humans don't send on a timer)
SEND_MIN_INTERVAL_SECONDS = 3.0
SEND_JITTER_SECONDS = 2.0
# a send that would have to wait longer than this for its slot is refused instead of waiting
SEND_MAX_WAIT_SECONDS = 10.0
# rolling caps per user
SEND_MAX_PER_HOUR = 30
SEND_MAX_PER_DAY = 200
# the exact same text (normalised) to more than N different chats within an hour is a spam pattern;
# very short texts ("Thanks!", "Ok") are exempt — they are normal replies, not broadcasts
DUPLICATE_TEXT_MAX_CHATS = 5
DUPLICATE_TEXT_WINDOW_SECONDS = 3600
DUPLICATE_TEXT_MIN_LENGTH = 20
# login codes: per user and per phone (Telegram limits login attempts per phone per day)
CODE_MIN_INTERVAL_SECONDS = 60
CODE_MAX_PER_DAY = 5

HOUR = 3600
DAY = 24 * 3600


def _err(status_code: int, code: str, message: str, **extra) -> IntegrationError:
    return IntegrationError(status_code, f"{ID}_{code}", message, **extra)


def _not_connected() -> NotConnected:
    return NotConnected(ID, NOT_CONNECTED)


# The connected clients live in this process's memory. That requires exactly ONE backend process
# (one worker): two processes would use the same auth key from two connections, which Telegram
# answers with AUTH_KEY_DUPLICATED and kills the session. The guardrail state below (flood waits,
# send pacing and caps, code limits) is also in memory per process for the same reason.
_clients: dict[int, TelegramClient] = {}
_lock = UserLocks()
# user_id -> monotonic time until which Telegram asked us to wait (FLOOD_WAIT_X)
_flood_until: dict[int, float] = {}
# user_id -> monotonic time of the next free send slot (pacing)
_next_send_slot: dict[int, float] = {}
# user_id -> monotonic times of sends in the last day (rolling caps)
_send_times: dict[int, deque] = {}
# user_id -> (monotonic time, normalised text, chat id) of sends in the last hour (duplicate texts)
_text_sends: dict[int, deque] = {}
# ("user", id) / ("phone", number) -> monotonic times of code requests in the last day
_code_requests: dict[tuple[str, Any], deque] = {}
# user_id -> {dialog_id: (title, entity)} — filled by list_dialogs, used to resolve chat ids/names
_dialogs: dict[int, dict[int, tuple[str, Any]]] = {}
# user_id -> last StringSession written to the db (skips a db read on every request)
_saved_sessions: dict[int, str] = {}
# Avatars: the chat list asks for ~50 at once and re-asks on every poll/re-render.
# Downloads are capped per user and the bytes (or "no photo") are cached in memory.
PHOTO_CONCURRENCY = 4
PHOTO_TIMEOUT_SECONDS = 10
PHOTO_CACHE_TTL_SECONDS = 3600
PHOTO_CACHE_MAX = 500
_photo_slots: dict[int, asyncio.Semaphore] = {}
_photos: dict[int, "OrderedDict[str, tuple[float, bytes | None]]"] = {}
# one dialog reload at a time per user (concurrent avatar requests would each call get_dialogs(200))
_dialogs_lock = UserLocks()


# --------------------------------------------------------------------------- db helpers


def _row(user_id: int) -> TelegramSession | None:
    with SessionLocal() as db:
        return db.scalar(select(TelegramSession).where(TelegramSession.user_id == user_id))


def _upsert(user_id: int, **fields) -> None:
    """Insert/update the row. `session` is given in plaintext and always stored encrypted."""
    if "session" in fields:
        fields["session"] = encrypt_secret(fields["session"] or "")
    with SessionLocal() as db:
        row = db.scalar(select(TelegramSession).where(TelegramSession.user_id == user_id))
        if row is None:
            row = TelegramSession(user_id=user_id)
            db.add(row)
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()


def _delete_row(user_id: int) -> None:
    with SessionLocal() as db:
        row = db.scalar(select(TelegramSession).where(TelegramSession.user_id == user_id))
        if row is not None:
            db.delete(row)
            db.commit()


def _stored_session(row: TelegramSession | None) -> str:
    """Plaintext StringSession of a row ("" when there is none). A session that can't be decrypted
    (key removed or changed) counts as not connected, but the row is KEPT: a wrong key after a bad
    deploy must not wipe every user's session — restoring the key brings them back. A new login
    overwrites the row."""
    if row is None or not row.session:
        return ""
    try:
        return decrypt_secret(row.session)
    except SecretDecryptError as e:
        log.warning("telegram session of user %s can't be decrypted (%s); check SECRETS_ENCRYPTION_KEY",
                    row.user_id, e)
        return ""


# --------------------------------------------------------------------------- time helpers (patched in tests)


def _now() -> float:
    return time.monotonic()


def _jitter() -> float:
    return random.uniform(0, SEND_JITTER_SECONDS)


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


def _retry_after(seconds: float) -> int:
    return max(1, math.ceil(seconds))


# --------------------------------------------------------------------------- flood waits


def _note_flood(user_id: int | None, e: Exception) -> None:
    """Remember a FLOOD_WAIT so nothing is sent to Telegram for this user until it passes."""
    if user_id is None:
        return
    if isinstance(e, (tg_errors.FloodWaitError, tg_errors.FloodPremiumWaitError)):
        seconds = max(int(getattr(e, "seconds", 0) or 0), 1)
        _flood_until[user_id] = max(_flood_until.get(user_id, 0.0), _now() + seconds)
        log.warning("telegram FLOOD_WAIT %ss for user %s", seconds, user_id)


def _check_flood(user_id: int) -> None:
    """Short-circuit while a FLOOD_WAIT is running: repeating early makes Telegram's waits longer."""
    until = _flood_until.get(user_id)
    if until is None:
        return
    left = until - _now()
    if left <= 0:
        _flood_until.pop(user_id, None)
        return
    wait = _retry_after(left)
    raise _err(429, "rate_limited", f"Too many requests to Telegram, wait {wait} seconds", retry_after=wait)


# --------------------------------------------------------------------------- error mapping


def _is_frozen(e: Exception) -> bool:
    # Telethon 1.38.1 has no class for FROZEN_METHOD_INVALID: it arrives as a plain RPCError
    # (FloodError, code 420) whose .message is the RPC error string
    return isinstance(e, tg_errors.RPCError) and "FROZEN_METHOD_INVALID" in str(getattr(e, "message", "") or "")


def _map_error(e: Exception, user_id: int | None = None) -> Exception:
    if isinstance(e, IntegrationError):
        return e
    if _is_frozen(e):
        return _err(403, "account_frozen", MSG_FROZEN)
    if isinstance(e, (tg_errors.FloodWaitError, tg_errors.FloodPremiumWaitError)):
        _note_flood(user_id, e)
        return _err(429, "rate_limited", f"Too many requests to Telegram, wait {e.seconds} seconds",
                    retry_after=max(int(e.seconds or 0), 1))
    if isinstance(e, tg_errors.PeerFloodError):
        return _err(429, "spam_limited", MSG_SPAM_LIMITED)
    if isinstance(e, (tg_errors.PhoneCodeInvalidError, tg_errors.PhoneCodeEmptyError)):
        return _err(400, "invalid_code", "Invalid code")
    if isinstance(e, tg_errors.PhoneCodeExpiredError):
        return _err(400, "code_expired", "The code has expired, request a new one")
    if isinstance(e, (tg_errors.PhoneNumberInvalidError, tg_errors.PhoneNumberUnoccupiedError)):
        return _err(400, "invalid_phone", "Invalid phone number")
    if isinstance(e, tg_errors.PhoneNumberBannedError):
        return _err(400, "phone_banned", "This phone number is banned by Telegram")
    if isinstance(e, tg_errors.PasswordHashInvalidError):
        return _err(400, "wrong_password", "Wrong password")
    if isinstance(e, (tg_errors.AuthKeyUnregisteredError, tg_errors.SessionRevokedError,
                      tg_errors.UserDeactivatedError, tg_errors.AuthKeyDuplicatedError)):
        return _not_connected()
    if isinstance(e, (tg_errors.ChatWriteForbiddenError, tg_errors.ChatAdminRequiredError,
                      tg_errors.UserBannedInChannelError)):
        return _err(403, "forbidden", "You can't write to this chat")
    if isinstance(e, tg_errors.MessageIdInvalidError):
        return _err(400, "invalid_request", "Invalid message id")
    if isinstance(e, tg_errors.SearchQueryEmptyError):
        return _err(400, "empty_query", "Search query is empty")
    if isinstance(e, (tg_errors.PeerIdInvalidError, tg_errors.ChannelPrivateError)):
        return _err(404, "chat_not_found", "Chat not found or not accessible")
    if isinstance(e, tg_errors.ApiIdInvalidError):
        return _err(503, "not_configured", "TELEGRAM_API_ID / TELEGRAM_API_HASH are invalid (check my.telegram.org)")
    if isinstance(e, tg_errors.RPCError):
        name = type(e).__name__
        if name.endswith("Error") and name not in ("RPCError", "BadRequestError"):
            name = name[:-5]
        else:
            name = e.message or name
        return _err(400, "invalid_request", f"Telegram error: {name}")
    if isinstance(e, (ConnectionError, OSError, asyncio.TimeoutError)):
        return _err(503, "unavailable", "Can't reach Telegram, try again")
    return e


async def _guard(user_id: int, coro):
    """Await a Telethon coroutine, turning its errors into clean IntegrationErrors.
    A revoked session drops the cached client and the db row."""
    try:
        return await coro
    except Exception as e:  # noqa: BLE001
        mapped = _map_error(e, user_id)
        if isinstance(mapped, NotConnected):
            await _drop(user_id, delete=True)
        if mapped is e:
            raise
        raise mapped from e


# --------------------------------------------------------------------------- clients


def _new_client(session: str = "") -> TelegramClient:
    if not settings.TELEGRAM_API_ID or not settings.TELEGRAM_API_HASH:
        raise _err(503, "not_configured", "Telegram API credentials are not configured on the server "
                                          "(TELEGRAM_API_ID / TELEGRAM_API_HASH)")
    return TelegramClient(
        StringSession(session or None),
        int(settings.TELEGRAM_API_ID),
        settings.TELEGRAM_API_HASH,
        device_model="forBusiness",
        system_version="server",
        app_version="0.1",
        lang_code="en",
        system_lang_code="en",
        # fail fast instead of Telethon's default 5 reconnect attempts (~a minute of a hung screen)
        timeout=10,
        connection_retries=2,
        retry_delay=1,
        request_retries=2,
        # Telethon's default is 60 s of silent sleeping; longer waits must surface as 429 instead
        flood_sleep_threshold=FLOOD_SLEEP_THRESHOLD_SECONDS,
    )


def _warn_if_multiple_workers() -> None:
    """The client cache needs one process (see _clients). A cheap check of the usual env knobs;
    `uvicorn --workers N` on the command line is not visible here."""
    for name in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
        raw = (os.environ.get(name) or "").strip()
        if raw.isdigit() and int(raw) > 1:
            log.warning("%s=%s: the Telegram integration needs exactly one backend process, otherwise "
                        "sessions break with AUTH_KEY_DUPLICATED", name, raw)


async def startup() -> None:
    """The integration's on_startup hook."""
    _warn_if_multiple_workers()


async def _drop(user_id: int, delete: bool = False) -> None:
    client = _clients.pop(user_id, None)
    _dialogs.pop(user_id, None)
    _saved_sessions.pop(user_id, None)
    _photos.pop(user_id, None)
    if client is not None:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass
    if delete:
        _delete_row(user_id)


def _persist_session(user_id: int, client: TelegramClient) -> None:
    """Save the StringSession when it changed. Runs on every request, so it compares with the
    last saved value in memory and touches the (sync, event-loop-blocking) db only on a change."""
    try:
        s = client.session.save()
    except Exception:  # noqa: BLE001
        return
    if not s or _saved_sessions.get(user_id) == s:
        return
    row = _row(user_id)
    if row is not None:
        try:
            stored = decrypt_secret(row.session) if row.session else ""
        except SecretDecryptError:
            stored = None  # unreadable: overwrite it with the live session
        # also re-encrypts a legacy plaintext row once a key is configured
        if stored != s or (encryption_enabled() and not is_encrypted(row.session)):
            _upsert(user_id, session=s)
    _saved_sessions[user_id] = s


async def _get_client(user_id: int, authorized: bool = True) -> TelegramClient:
    """Return the cached connected client, creating it from the stored StringSession."""
    _check_flood(user_id)
    async with _lock(user_id):
        client = _clients.get(user_id)
        if client is not None and not client.is_connected():
            try:
                await client.connect()
            except Exception as e:  # noqa: BLE001
                raise _map_error(e, user_id) from e
        if client is None:
            row = _row(user_id)
            session = _stored_session(row)
            if not session or (authorized and not row.authorized):
                raise _not_connected()
            client = _new_client(session)
            try:
                await client.connect()
            except Exception as e:  # noqa: BLE001
                raise _map_error(e, user_id) from e
            _clients[user_id] = client
        if authorized:
            try:
                ok = await client.is_user_authorized()
            except Exception as e:  # noqa: BLE001
                raise _map_error(e, user_id) from e
            if not ok:
                await _drop(user_id, delete=True)
                raise _not_connected()
            _persist_session(user_id, client)
        return client


def _account(me: Any) -> dict:
    return {
        "id": me.id,
        "first_name": getattr(me, "first_name", None),
        "last_name": getattr(me, "last_name", None),
        "username": getattr(me, "username", None),
        "phone": getattr(me, "phone", None),
    }


async def _finish_login(user_id: int, client: TelegramClient) -> dict:
    me = await client.get_me()
    account = _account(me)
    _upsert(user_id, session=client.session.save(), authorized=True, phone_code_hash=None,
            account=account, phone=account.get("phone"))
    return account


# --------------------------------------------------------------------------- login flow


def _take_code_slot(user_id: int, phone: str) -> None:
    """At most one code per CODE_MIN_INTERVAL_SECONDS and CODE_MAX_PER_DAY per day, counted both per
    user and per phone. Every attempt counts (Telegram counts failed ones too)."""
    now = _now()
    keys = [("user", user_id), ("phone", phone)]
    wait = 0.0
    for key in keys:
        times = _code_requests.setdefault(key, deque())
        while times and now - times[0] >= DAY:
            times.popleft()
        if times and now - times[-1] < CODE_MIN_INTERVAL_SECONDS:
            wait = max(wait, times[-1] + CODE_MIN_INTERVAL_SECONDS - now)
        if len(times) >= CODE_MAX_PER_DAY:
            wait = max(wait, times[0] + DAY - now)
    if wait > 0:
        raise _err(429, "code_rate_limited", MSG_CODE_LIMIT, retry_after=_retry_after(wait))
    for key in keys:
        _code_requests[key].append(now)


async def send_code(user_id: int, phone: str) -> dict:
    phone = (phone or "").strip().replace(" ", "")
    if not phone:
        raise _err(400, "phone_required", "Phone is required")
    _check_flood(user_id)
    _take_code_slot(user_id, phone)
    async with _lock(user_id):
        # a new login always starts from a clean session (drop any previous client; we don't
        # log the old one out — sign_in will replace it)
        old = _clients.pop(user_id, None)
        _dialogs.pop(user_id, None)
        _saved_sessions.pop(user_id, None)
        _photos.pop(user_id, None)
        if old is not None:
            try:
                await old.disconnect()
            except Exception:  # noqa: BLE001
                pass
        client = _new_client()
        try:
            await client.connect()
            sent = await client.send_code_request(phone)
        except Exception as e:  # noqa: BLE001
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            mapped = _map_error(e, user_id)
            if mapped is e:
                raise
            raise mapped from e
        _clients[user_id] = client
        _upsert(user_id, session=client.session.save(), phone=phone,
                phone_code_hash=sent.phone_code_hash, authorized=False, account=None)
        return {"phone_code_hash": sent.phone_code_hash}


async def sign_in(user_id: int, phone: str, code: str, phone_code_hash: str | None = None) -> dict:
    row = _row(user_id)
    if not _stored_session(row):
        raise _err(400, "code_not_requested", "Request a code first")
    phone = (phone or row.phone or "").strip().replace(" ", "")
    phone_code_hash = phone_code_hash or row.phone_code_hash
    code = (code or "").strip()
    if not code:
        raise _err(400, "code_required", "Code is required")
    client = await _get_client(user_id, authorized=False)
    try:
        await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
    except tg_errors.SessionPasswordNeededError:
        _upsert(user_id, session=client.session.save())
        return {"status": "password_required"}
    except Exception as e:  # noqa: BLE001
        mapped = _map_error(e, user_id)
        if mapped is e:
            raise
        raise mapped from e
    account = await _guard(user_id, _finish_login(user_id, client))
    return {"status": "ok", "account": account}


async def check_password(user_id: int, password: str) -> dict:
    if not password:
        raise _err(400, "password_missing", "Password is required")
    row = _row(user_id)
    if not _stored_session(row):
        raise _err(400, "code_not_requested", "Request a code first")
    client = await _get_client(user_id, authorized=False)
    try:
        await client.sign_in(password=password)
    except Exception as e:  # noqa: BLE001
        mapped = _map_error(e, user_id)
        if mapped is e:
            raise
        raise mapped from e
    account = await _guard(user_id, _finish_login(user_id, client))
    return {"status": "ok", "account": account}


async def logout(user_id: int) -> None:
    row = _row(user_id)
    if row is None:
        return
    client = _clients.get(user_id)
    session = _stored_session(row) if client is None else ""
    try:
        if client is None and session:
            client = _new_client(session)
            await client.connect()
        if client is not None and await client.is_user_authorized():
            await client.log_out()
    except Exception as e:  # noqa: BLE001
        log.warning("telegram logout for user %s failed: %s", user_id, e)
    await _drop(user_id, delete=True)


@on_user_delete
async def _delete_user_data(user_id: int) -> None:
    """Account deletion: log the session out of Telegram and drop it (best effort)."""
    await logout(user_id)


# --------------------------------------------------------------------------- read API


async def is_connected(user_id: int) -> bool:
    row = _row(user_id)
    return bool(row and row.authorized and _stored_session(row))


def account_summary(user_id: int) -> dict | None:
    row = _row(user_id)
    if row and row.authorized:
        return row.account
    return None


async def get_me(user_id: int) -> dict:
    client = await _get_client(user_id)
    me = await _guard(user_id, client.get_me())
    account = _account(me)
    _upsert(user_id, account=account)
    return account


def _dialog_type(entity: Any) -> str:
    if isinstance(entity, tl.User):
        return "bot" if entity.bot else "user"
    if isinstance(entity, tl.Channel):
        return "group" if entity.megagroup or entity.gigagroup else "channel"
    return "group"


def _media_kind(msg: Any) -> str | None:
    if msg is None or not getattr(msg, "media", None):
        return None
    if msg.photo:
        return "photo"
    if msg.sticker:
        return "sticker"
    if msg.voice:
        return "voice"
    if msg.video or msg.video_note or msg.gif:
        return "video"
    if msg.document or msg.audio:
        return "document"
    return None


def _message_text(msg: Any) -> str:
    text = getattr(msg, "message", None) or ""
    if not text and isinstance(msg, tl.MessageService):
        text = f"[{type(msg.action).__name__.replace('MessageAction', '')}]"
    return text


def _message(msg: Any, chat_title: str | None = None) -> dict:
    sender = getattr(msg, "sender", None)
    sender_name = tg_utils.get_display_name(sender) if sender is not None else None
    if not sender_name:
        chat = getattr(msg, "chat", None)
        sender_name = (tg_utils.get_display_name(chat) if chat is not None else None) or chat_title
    reply_to = getattr(msg, "reply_to", None)
    return {
        "id": msg.id,
        "text": _message_text(msg),
        "date": msg.date.isoformat() if msg.date else None,
        "out": bool(msg.out),
        "sender_id": msg.sender_id,
        "sender_name": sender_name,
        "reply_to_id": getattr(reply_to, "reply_to_msg_id", None) if reply_to else None,
        "media": _media_kind(msg),
    }


def _last_message(msg: Any) -> dict | None:
    if msg is None:
        return None
    text = _message_text(msg)
    if not text:
        kind = _media_kind(msg)
        text = f"[{kind}]" if kind else ""
    return {"id": msg.id, "text": text, "date": msg.date.isoformat() if msg.date else None,
            "out": bool(msg.out)}


async def _load_dialogs(user_id: int, client: TelegramClient, limit: int) -> list[Any]:
    dialogs = await _guard(user_id, client.get_dialogs(limit=limit))
    cache = _dialogs.setdefault(user_id, {})
    for d in dialogs:
        cache[d.id] = (d.name or "", d.entity)
    return dialogs


async def list_dialogs(user_id: int, limit: int = 50, query: str | None = None) -> list[dict]:
    client = await _get_client(user_id)
    limit = max(1, min(int(limit or 50), 200))
    q = (query or "").strip().lower()
    dialogs = await _load_dialogs(user_id, client, 200 if q else limit)
    out = []
    for d in dialogs:
        if q:
            uname = (getattr(d.entity, "username", None) or "").lower()
            if q not in (d.name or "").lower() and q.lstrip("@") not in uname:
                continue
        out.append({
            "id": str(d.id),
            "title": d.name or "",
            "type": _dialog_type(d.entity),
            "unread_count": d.unread_count or 0,
            "pinned": bool(d.pinned),
            "last_message": _last_message(d.message),
        })
        if len(out) >= limit:
            break
    return out


def _match_title(cache: dict[int, tuple[str, Any]], name: str) -> Any | None:
    n = name.strip().lower()
    for title, entity in cache.values():
        if title.lower() == n:
            return entity
    for title, entity in cache.values():
        if (getattr(entity, "username", None) or "").lower() == n.lstrip("@"):
            return entity
    for title, entity in cache.values():
        if n in title.lower():
            return entity
    return None


async def _resolve(user_id: int, client: TelegramClient, chat_id: str) -> tuple[Any, str]:
    """chat_id: numeric (marked) id string, '@username', 'me', or a dialog title (fragment)."""
    raw = str(chat_id or "").strip()
    if not raw:
        raise _err(400, "invalid_request", "chat_id is required")
    if raw.lower() in ("me", "self", "saved", "saved messages"):
        me = await _guard(user_id, client.get_me())
        return me, "Saved Messages"
    cache = _dialogs.get(user_id)

    if raw.lstrip("-").isdigit():
        pid = int(raw)
        if not cache or pid not in cache:
            async with _dialogs_lock(user_id):
                cache = _dialogs.get(user_id)
                if not cache or pid not in cache:  # another request may have just reloaded
                    await _load_dialogs(user_id, client, 200)
            cache = _dialogs.get(user_id) or {}
        if pid in cache:
            return cache[pid][1], cache[pid][0]
        try:
            entity = await client.get_entity(pid)
        except (tg_errors.FloodWaitError, tg_errors.FloodPremiumWaitError) as e:
            raise _map_error(e, user_id) from e
        except Exception as e:  # noqa: BLE001
            raise _err(404, "chat_not_found", f"Chat {raw} not found") from e
        return entity, tg_utils.get_display_name(entity)

    if raw.startswith("@"):
        try:
            entity = await client.get_entity(raw)
        except (tg_errors.FloodWaitError, tg_errors.FloodPremiumWaitError) as e:
            raise _map_error(e, user_id) from e
        except Exception as e:  # noqa: BLE001
            raise _err(404, "chat_not_found", f"Chat {raw} not found") from e
        return entity, tg_utils.get_display_name(entity)

    entity = _match_title(cache, raw) if cache else None
    if entity is None:
        await _load_dialogs(user_id, client, 200)
        entity = _match_title(_dialogs.get(user_id) or {}, raw)
    if entity is None:
        raise _err(404, "chat_not_found", f"Chat '{raw}' not found")
    return entity, tg_utils.get_display_name(entity)


async def get_messages(user_id: int, chat_id: str, limit: int = 50, offset_id: int | None = None) -> list[dict]:
    client = await _get_client(user_id)
    entity, title = await _resolve(user_id, client, chat_id)
    limit = max(1, min(int(limit or 50), 200))
    msgs = await _guard(user_id, client.get_messages(entity, limit=limit, offset_id=int(offset_id or 0)))
    return [_message(m, title) for m in msgs]


def _check_send_caps(user_id: int) -> None:
    """Rolling caps: SEND_MAX_PER_HOUR and SEND_MAX_PER_DAY sends per user."""
    now = _now()
    times = _send_times.setdefault(user_id, deque())
    while times and now - times[0] >= DAY:
        times.popleft()
    wait = 0.0
    if len(times) >= SEND_MAX_PER_DAY:
        wait = times[0] + DAY - now
    hour = [t for t in times if now - t < HOUR]
    if len(hour) >= SEND_MAX_PER_HOUR:
        wait = max(wait, hour[0] + HOUR - now)
    if wait > 0:
        raise _err(429, "send_limit_reached", MSG_SEND_LIMIT, retry_after=_retry_after(wait))


def _normalise_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _check_duplicate_text(user_id: int, chat_key: str, norm: str) -> None:
    """The same text to more than DUPLICATE_TEXT_MAX_CHATS different chats within the window is refused."""
    now = _now()
    sends = _text_sends.setdefault(user_id, deque())
    while sends and now - sends[0][0] >= DUPLICATE_TEXT_WINDOW_SECONDS:
        sends.popleft()
    if len(norm) < DUPLICATE_TEXT_MIN_LENGTH:
        return
    chats = {c for _, t, c in sends if t == norm}
    if chat_key not in chats and len(chats) >= DUPLICATE_TEXT_MAX_CHATS:
        first = min(ts for ts, t, _ in sends if t == norm)
        raise _err(429, "duplicate_text_limited", MSG_DUPLICATE,
                   retry_after=_retry_after(first + DUPLICATE_TEXT_WINDOW_SECONDS - now))


async def _check_first_contact(user_id: int, client: TelegramClient, entity: Any) -> None:
    """Replies only: in a private chat with a person there must be an incoming message among the
    recent ones. Groups, channels, bots and Saved Messages are not checked."""
    if not isinstance(entity, tl.User) or entity.is_self or entity.bot:
        return
    recent = await _guard(user_id, client.get_messages(entity, limit=FIRST_CONTACT_HISTORY))
    if not any(not getattr(m, "out", False) for m in recent or []):
        raise _err(409, "first_contact_blocked", MSG_FIRST_CONTACT)


def _reserve_send_slot(user_id: int) -> float:
    """Pacing: book the next send slot and return how long to wait for it. No await between the read
    and the write, so concurrent sends of one user get consecutive slots."""
    now = _now()
    slot = max(now, _next_send_slot.get(user_id, 0.0))
    wait = slot - now
    if wait > SEND_MAX_WAIT_SECONDS:
        raise _err(429, "send_throttled", MSG_THROTTLED, retry_after=_retry_after(wait))
    _next_send_slot[user_id] = slot + SEND_MIN_INTERVAL_SECONDS + _jitter()
    return wait


async def send_message(user_id: int, chat_id: str, text: str, reply_to_id: int | None = None) -> dict:
    if not (text or "").strip():
        raise _err(400, "empty_message", "Message text is empty")
    client = await _get_client(user_id)
    _check_send_caps(user_id)
    entity, title = await _resolve(user_id, client, chat_id)
    chat_key = str(tg_utils.get_peer_id(entity))
    await _check_first_contact(user_id, client, entity)
    norm = _normalise_text(text)
    _check_duplicate_text(user_id, chat_key, norm)
    wait = _reserve_send_slot(user_id)
    # counted up front so concurrent sends see each other; taken back if the send fails
    stamp = _now()
    record = (stamp, norm, chat_key)
    _send_times.setdefault(user_id, deque()).append(stamp)
    _text_sends.setdefault(user_id, deque()).append(record)
    try:
        if wait > 0:
            await _sleep(wait)
        _check_flood(user_id)  # a FLOOD_WAIT may have arrived while we waited
        msg = await _guard(user_id, client.send_message(entity, text,
                                                        reply_to=int(reply_to_id) if reply_to_id else None))
    except BaseException:
        for store, item in ((_send_times.get(user_id), stamp), (_text_sends.get(user_id), record)):
            try:
                store.remove(item)
            except (ValueError, AttributeError):
                pass
        raise
    out = _message(msg, title)
    out["chat_id"] = chat_key
    out["chat_title"] = title
    return out


async def mark_read(user_id: int, chat_id: str) -> None:
    client = await _get_client(user_id)
    entity, _ = await _resolve(user_id, client, chat_id)
    await _guard(user_id, client.send_read_acknowledge(entity))


async def search_messages(user_id: int, query: str, chat_id: str | None = None, limit: int = 30) -> list[dict]:
    q = (query or "").strip()
    if not q:
        raise _err(400, "empty_query", "Search query is empty")
    client = await _get_client(user_id)
    limit = max(1, min(int(limit or 30), 100))
    if chat_id:
        entity, title = await _resolve(user_id, client, chat_id)
        msgs = await _guard(user_id, client.get_messages(entity, search=q, limit=limit))
        cid = str(tg_utils.get_peer_id(entity))
        return [{**_message(m, title), "chat_id": cid, "chat_title": title} for m in msgs]

    msgs = await _guard(user_id, client.get_messages(None, search=q, limit=limit))
    out = []
    for m in msgs:
        chat = getattr(m, "chat", None)
        title = tg_utils.get_display_name(chat) if chat is not None else ""
        out.append({**_message(m, title), "chat_id": str(m.chat_id), "chat_title": title})
    return out


def _cached_photo(user_id: int, chat_id: str) -> tuple[bool, bytes | None]:
    cache = _photos.get(user_id)
    hit = cache.get(chat_id) if cache else None
    if hit is None or time.monotonic() - hit[0] > PHOTO_CACHE_TTL_SECONDS:
        return False, None
    cache.move_to_end(chat_id)
    return True, hit[1]


def _cache_photo(user_id: int, chat_id: str, data: bytes | None) -> None:
    cache = _photos.setdefault(user_id, OrderedDict())
    cache[chat_id] = (time.monotonic(), data)
    cache.move_to_end(chat_id)
    while len(cache) > PHOTO_CACHE_MAX:
        cache.popitem(last=False)


async def get_photo(user_id: int, chat_id: str) -> bytes | None:
    """Small avatar of a chat, or None when it has none. At most PHOTO_CONCURRENCY downloads per
    user run at once (the rest queue), each capped at PHOTO_TIMEOUT_SECONDS, results cached."""
    found, data = _cached_photo(user_id, chat_id)
    if found:
        return data
    slots = _photo_slots.get(user_id)
    if slots is None:
        slots = _photo_slots[user_id] = asyncio.Semaphore(PHOTO_CONCURRENCY)
    async with slots:
        found, data = _cached_photo(user_id, chat_id)  # filled while we queued
        if found:
            return data
        client = await _get_client(user_id)
        entity, _ = await _resolve(user_id, client, chat_id)
        try:
            data = await asyncio.wait_for(
                client.download_profile_photo(entity, file=bytes, download_big=False),
                timeout=PHOTO_TIMEOUT_SECONDS,
            )
        except (tg_errors.FloodWaitError, tg_errors.FloodPremiumWaitError) as e:
            raise _map_error(e, user_id) from e
        except asyncio.TimeoutError:
            # not cached: a slow DC now doesn't mean "no photo"; the app shows initials meanwhile
            log.info("telegram photo for %s timed out", chat_id)
            return None
        except Exception as e:  # noqa: BLE001
            log.info("telegram photo for %s failed: %s", chat_id, e)
            return None
        data = data or None
        _cache_photo(user_id, chat_id, data)
        return data


async def shutdown() -> None:
    """Disconnect every cached client (the integration's on_shutdown hook)."""
    for uid in list(_clients):
        await _drop(uid)


def _reset_guardrails() -> None:
    """Forget all in-memory guardrail state (tests)."""
    for store in (_flood_until, _next_send_slot, _send_times, _text_sends, _code_requests):
        store.clear()
