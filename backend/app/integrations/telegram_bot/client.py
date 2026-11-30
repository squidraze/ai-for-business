"""Telegram Business bot: storage of links, business connections and messages, plus Bot API calls.

The user adds our bot in Telegram -> Settings -> Telegram Business -> Chatbots. Telegram then
delivers that account's private-chat messages to the bot, and the bot may reply on the account's
behalf. This module never replies by itself: `send_message` is called only from the HTTP API
(the user typed it in the app) or from the gated AI tool (the user approved the card).

Verified against the official docs (November 2026):

- BusinessConnection has `id`, `user` (the business account owner), `user_chat_id` (the private
  chat of that owner with the bot), `date`, `rights` (BusinessBotRights) and `is_enabled`
  ("True, if the connection is active"). The old top-level `can_reply` is gone; it lives in
  `rights`. https://core.telegram.org/bots/api#businessconnection
- BusinessBotRights.can_reply: "True, if the bot can send and edit messages in the private chats
  that had incoming messages in the last 24 hours". So a reply needs: connection enabled,
  rights.can_reply, and an incoming message in that chat within the last 24 hours.
  https://core.telegram.org/bots/api#businessbotrights and
  https://core.telegram.org/bots/features#bots-for-business
- Updates: `business_connection` ("The bot was connected to or disconnected from a business
  account, or a user edited an existing connection with the bot"), `business_message`,
  `edited_business_message`, `deleted_business_messages` (BusinessMessagesDeleted:
  business_connection_id, chat, message_ids). https://core.telegram.org/bots/api#update
- Outgoing messages: the docs don't say in so many words that the owner's own messages arrive as
  `business_message`, but Message.sender_business_bot is "available only for outgoing messages
  sent on behalf of the connected business account", i.e. outgoing messages of the business chat
  are delivered too. We treat a message as outgoing when its sender is the connection owner
  (`from_user.id == connection.user.id`) or it has `sender_business_bot`. In a business private
  chat `chat.id` is the customer. https://core.telegram.org/bots/api#message
- Sending: sendMessage with `business_connection_id` sends on behalf of the business account.
  https://core.telegram.org/bots/api#sendmessage
- @BotFather: the mode must be enabled ("Enable Secretary Mode for your bot in @BotFather"; older
  BotFather menus called it Business Mode), otherwise the bot can't be added in Telegram Business.
  https://core.telegram.org/bots/features#bots-for-business and
  https://core.telegram.org/api/bots/connected-business-bots
- There is no Bot API method for the bot to remove itself from a business account; only the user
  can (MTProto account.updateConnectedBot with `deleted`, i.e. the Telegram settings screen).
  Our /disconnect therefore forgets the data and tells the user to remove the bot in Telegram;
  later updates for an unlinked owner are dropped.
  https://core.telegram.org/api/bots/connected-business-bots
- "Manage Bot" in a business chat opens the bot with `/start bizChat<user_chat_id>`.
  https://core.telegram.org/bots/features#bots-for-business
- Webhook secret: setWebhook `secret_token` (1-256 chars, A-Z a-z 0-9 _ -) is sent back in the
  `X-Telegram-Bot-Api-Secret-Token` header. https://core.telegram.org/bots/api#setwebhook
- Limits: about one message per second per chat, about 30 messages per second overall.
  https://core.telegram.org/bots/faq#my-bot-is-hitting-limits-how-do-i-avoid-this
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)
from aiogram.types import ReplyParameters
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.integrations.errors import IntegrationError, NotConnected, common_messages, register_messages
from app.integrations.telegram_bot import i18n
from app.integrations.telegram_bot.models import (
    TelegramBotChat,
    TelegramBotConnection,
    TelegramBotLink,
    TelegramBotLinkToken,
    TelegramBotMessage,
    TelegramBotPrefs,
)
from app.lib.user_data import on_user_delete

log = logging.getLogger("integrations.telegram_bot")

ID = "telegram_bot"
TITLE = "Telegram"

# Every Bot API call: short explicit timeout (aiohttp total timeout per request).
BOT_API_TIMEOUT_SECONDS = 10
LINK_TOKEN_TTL = timedelta(minutes=10)
REPLY_WINDOW = timedelta(hours=24)
MAX_TEXT_LENGTH = 4096  # Telegram's limit for one text message
MAX_LIMIT = 100

register_messages({
    **common_messages(ID, TITLE),
    f"{ID}_not_connected": "The Telegram bot is not connected to your business account",
    f"{ID}_not_configured": "The Telegram bot is not configured on the server",
    f"{ID}_chat_not_found": "Chat not found",
    f"{ID}_ambiguous_chat": "Several chats match, be more specific",
    f"{ID}_empty_message": "Message text is empty",
    f"{ID}_message_too_long": "The message is too long for Telegram (4096 characters max)",
    f"{ID}_empty_query": "Search query is empty",
    f"{ID}_reply_window_closed": "The customer hasn't written in the last 24 hours, so the bot can't reply in this chat",
    f"{ID}_no_reply_right": "The bot isn't allowed to reply. Give it the reply permission in Telegram Settings → "
    "Telegram Business → Chatbots",
    f"{ID}_invalid_secret": "Invalid webhook secret",
})

ALLOWED_UPDATES = [
    "message",
    "callback_query",
    "business_connection",
    "business_message",
    "edited_business_message",
    "deleted_business_messages",
]


def _err(status_code: int, code: str, message: str | None = None, **extra) -> IntegrationError:
    return IntegrationError(status_code, f"{ID}_{code}", message, **extra)


def _not_connected() -> NotConnected:
    return NotConnected(ID)


# --------------------------------------------------------------------------- time helpers
# SQLite drops tzinfo, so everything is stored as naive UTC.


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def naive_utc(dt: datetime | int | None) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, (int, float)):  # aiogram keeps some dates (Message.edit_date) as Unix time
        return datetime.fromtimestamp(dt, timezone.utc).replace(tzinfo=None)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def iso(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=timezone.utc).isoformat() if dt else None


# --------------------------------------------------------------------------- bot runtime

_bot: Bot | None = None
_bot_username: str | None = None
# set by bot.py when the configuration is unusable (webhook mode without secret / https)
_runtime_off = False


def configured() -> bool:
    return bool(settings.TELEGRAM_BOT_TOKEN) and not _runtime_off


def set_runtime_off(off: bool) -> None:
    global _runtime_off
    _runtime_off = off


def require_configured() -> None:
    if not configured():
        raise _err(503, "not_configured")


def get_bot() -> Bot:
    """The process-wide Bot (lazily created). Raises 503 when no token is configured."""
    global _bot
    require_configured()
    if _bot is None:
        _bot = Bot(settings.TELEGRAM_BOT_TOKEN, session=AiohttpSession(timeout=BOT_API_TIMEOUT_SECONDS))
    return _bot


def set_bot(bot: Bot | None) -> None:
    """Swap the Bot (tests use one with a fake session)."""
    global _bot, _bot_username
    _bot = bot
    _bot_username = None


async def close_bot() -> None:
    global _bot
    if _bot is not None:
        try:
            await _bot.session.close()
        except Exception as e:  # noqa: BLE001
            log.warning("closing bot session: %s", e)
        _bot = None


async def api_call(coro):
    """Await a Bot API call and turn aiogram/aiohttp errors into IntegrationError."""
    try:
        return await coro
    except TelegramRetryAfter as e:
        raise _err(429, "rate_limited", retry_after=int(e.retry_after)) from e
    except TelegramUnauthorizedError as e:
        log.error("Telegram rejected the bot token")
        raise _err(503, "not_configured", "The bot token was rejected by Telegram") from e
    except TelegramForbiddenError as e:
        raise _err(403, "forbidden", f"Telegram refused: {e.message}") from e
    except TelegramBadRequest as e:
        raise _err(400, "invalid_request", f"Telegram rejected the request: {e.message}") from e
    except (TelegramNetworkError, asyncio.TimeoutError, aiohttp.ClientError) as e:
        raise _err(503, "unavailable") from e
    except TelegramAPIError as e:  # server errors, conflicts, migrations...
        log.warning("Bot API error: %s", e)
        raise _err(503, "unavailable") from e


async def bot_username(optional: bool = False) -> str | None:
    """@username of the bot (from getMe, cached). With `optional`, errors give None instead of raising."""
    global _bot_username
    if _bot_username:
        return _bot_username
    try:
        me = await api_call(get_bot().get_me())
    except IntegrationError:
        if optional:
            return None
        raise
    _bot_username = me.username
    return _bot_username


# --------------------------------------------------------------------------- link tokens


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_link_token(user_id: int) -> tuple[str, datetime]:
    """A new one-time token for /start (replaces the user's previous one). Returns (token, expires_at)."""
    token = secrets.token_urlsafe(24)
    expires_at = now() + LINK_TOKEN_TTL
    with SessionLocal() as db:
        db.execute(delete(TelegramBotLinkToken).where(TelegramBotLinkToken.user_id == user_id))
        db.add(TelegramBotLinkToken(user_id=user_id, token_hash=_hash(token), expires_at=expires_at))
        db.commit()
    return token, expires_at


def consume_link_token(token: str) -> int | None:
    """The user id of a valid token, deleting it (single use). None for unknown or expired tokens."""
    if not token:
        return None
    with SessionLocal() as db:
        row = db.scalar(select(TelegramBotLinkToken).where(TelegramBotLinkToken.token_hash == _hash(token)))
        if row is None:
            return None
        db.delete(row)
        db.commit()
        if row.expires_at <= now():
            return None
        return row.user_id


async def create_link(user_id: int) -> dict:
    require_configured()
    username = await bot_username()
    token, expires_at = create_link_token(user_id)
    return {"url": f"https://t.me/{username}?start={token}", "bot_username": username, "expires_at": iso(expires_at)}


# --------------------------------------------------------------------------- language


def saved_language(tg_user_id: int) -> str | None:
    with SessionLocal() as db:
        row = db.get(TelegramBotPrefs, tg_user_id)
        return row.language if row else None


def language_for(tg_user_id: int, language_code: str | None) -> str:
    """Saved /language choice, else the Telegram app language mapped to en/ru/uz."""
    return saved_language(tg_user_id) or i18n.normalize(language_code)


def save_language(tg_user_id: int, lang: str) -> str:
    lang = lang if lang in i18n.LANGUAGES else i18n.DEFAULT_LANGUAGE
    with SessionLocal() as db:
        row = db.get(TelegramBotPrefs, tg_user_id)
        if row is None:
            db.add(TelegramBotPrefs(tg_user_id=tg_user_id, language=lang))
        else:
            row.language = lang
        db.execute(update(TelegramBotLink).where(TelegramBotLink.tg_user_id == tg_user_id).values(language=lang))
        db.commit()
    return lang


# --------------------------------------------------------------------------- links


def account_dict(tg_user: Any) -> dict:
    return {
        "id": tg_user.id,
        "first_name": getattr(tg_user, "first_name", None),
        "last_name": getattr(tg_user, "last_name", None),
        "username": getattr(tg_user, "username", None),
    }


def _purge_user(db: Session, user_id: int) -> None:
    """Forget everything stored for this app user (no commit)."""
    link = db.scalar(select(TelegramBotLink).where(TelegramBotLink.user_id == user_id))
    conn_filter = TelegramBotConnection.user_id == user_id
    if link is not None:  # orphans of the same Telegram account too
        conn_filter = or_(conn_filter, TelegramBotConnection.tg_user_id == link.tg_user_id)
    db.execute(delete(TelegramBotConnection).where(conn_filter))
    db.execute(delete(TelegramBotMessage).where(TelegramBotMessage.user_id == user_id))
    db.execute(delete(TelegramBotChat).where(TelegramBotChat.user_id == user_id))
    db.execute(delete(TelegramBotLinkToken).where(TelegramBotLinkToken.user_id == user_id))
    db.execute(delete(TelegramBotLink).where(TelegramBotLink.user_id == user_id))


def link_account(user_id: int, tg_user: Any, language: str | None = None) -> None:
    """Link a Telegram account to an app user. One account <-> one user: an older link of either side
    is dropped together with its stored chats; business connections of this account (orphans or the
    previous user's) move to `user_id`."""
    tg_id = int(tg_user.id)
    with SessionLocal() as db:
        mine = db.scalar(select(TelegramBotLink).where(TelegramBotLink.user_id == user_id))
        if mine is not None and mine.tg_user_id != tg_id:
            _purge_user(db, user_id)  # the user switches to another Telegram account
        theirs = db.scalar(select(TelegramBotLink).where(TelegramBotLink.tg_user_id == tg_id))
        if theirs is not None and theirs.user_id != user_id:
            old = theirs.user_id  # the account moves to this user; the old user's copy goes
            db.execute(delete(TelegramBotMessage).where(TelegramBotMessage.user_id == old))
            db.execute(delete(TelegramBotChat).where(TelegramBotChat.user_id == old))
            db.delete(theirs)
        db.flush()
        link = db.scalar(select(TelegramBotLink).where(TelegramBotLink.user_id == user_id))
        if link is None:
            link = TelegramBotLink(user_id=user_id, tg_user_id=tg_id, linked_at=now())
            db.add(link)
        link.account = account_dict(tg_user)
        link.language = language
        link.linked_at = now()
        db.execute(
            update(TelegramBotConnection).where(TelegramBotConnection.tg_user_id == tg_id).values(user_id=user_id)
        )
        db.commit()


def get_link(user_id: int) -> TelegramBotLink | None:
    with SessionLocal() as db:
        return db.scalar(select(TelegramBotLink).where(TelegramBotLink.user_id == user_id))


def get_link_by_tg(tg_user_id: int) -> TelegramBotLink | None:
    with SessionLocal() as db:
        return db.scalar(select(TelegramBotLink).where(TelegramBotLink.tg_user_id == tg_user_id))


def unlink(user_id: int) -> int | None:
    """Delete everything of this user. Returns the Telegram chat id of the owner (to say goodbye) or None."""
    with SessionLocal() as db:
        link = db.scalar(select(TelegramBotLink).where(TelegramBotLink.user_id == user_id))
        tg_id = link.tg_user_id if link else None
        _purge_user(db, user_id)
        db.commit()
    return tg_id


@on_user_delete
def _delete_user_data(user_id: int) -> None:
    unlink(user_id)


# --------------------------------------------------------------------------- connections


def rights_dict(rights: Any) -> dict:
    if rights is None:
        return {}
    data = rights.model_dump(exclude_none=True) if hasattr(rights, "model_dump") else dict(rights)
    return {k: bool(v) for k, v in data.items() if v}


def save_connection(bc: Any) -> TelegramBotConnection:
    """Insert or update a BusinessConnection; attaches it to the owner's app user when linked."""
    owner_id = int(bc.user.id)
    with SessionLocal() as db:
        link = db.scalar(select(TelegramBotLink).where(TelegramBotLink.tg_user_id == owner_id))
        row = db.scalar(
            select(TelegramBotConnection).where(TelegramBotConnection.business_connection_id == bc.id)
        )
        if row is None:
            row = TelegramBotConnection(business_connection_id=bc.id)
            db.add(row)
        row.tg_user_id = owner_id
        row.user_id = link.user_id if link else None
        row.user_chat_id = int(bc.user_chat_id)
        row.is_enabled = bool(bc.is_enabled)
        row.rights = rights_dict(getattr(bc, "rights", None))
        row.connected_at = naive_utc(bc.date) or now()
        row.updated_at = now()
        if row.user_id is None and not row.is_enabled:  # a disabled orphan has nothing to attach later
            if row in db.new:
                db.expunge(row)
            else:
                db.delete(row)
        db.commit()
        return row


def connection_by_id(business_connection_id: str) -> TelegramBotConnection | None:
    with SessionLocal() as db:
        return db.scalar(
            select(TelegramBotConnection).where(
                TelegramBotConnection.business_connection_id == business_connection_id
            )
        )


def user_connection(user_id: int) -> TelegramBotConnection | None:
    """The user's current connection: an enabled one first, then the most recently updated."""
    with SessionLocal() as db:
        return db.scalar(
            select(TelegramBotConnection)
            .where(TelegramBotConnection.user_id == user_id)
            .order_by(TelegramBotConnection.is_enabled.desc(), TelegramBotConnection.updated_at.desc())
            .limit(1)
        )


async def resolve_connection(business_connection_id: str | None) -> TelegramBotConnection | None:
    """A stored connection, or fetched from Telegram (getBusinessConnection) when we haven't seen it,
    e.g. the owner linked again after /disconnect. None when the owner isn't linked."""
    if not business_connection_id:
        return None
    row = connection_by_id(business_connection_id)
    if row is None:
        try:
            bc = await api_call(get_bot().get_business_connection(business_connection_id=business_connection_id))
        except IntegrationError as e:
            log.warning("getBusinessConnection %s: %s", business_connection_id, e)
            return None
        row = save_connection(bc)
    return row if row.user_id is not None else None


def can_reply_rights(conn: TelegramBotConnection | None) -> bool:
    return bool(conn and conn.is_enabled and (conn.rights or {}).get("can_reply"))


def window_open(last_incoming_at: datetime | None) -> bool:
    return bool(last_incoming_at and now() - last_incoming_at < REPLY_WINDOW)


# --------------------------------------------------------------------------- incoming updates


def media_kind(msg: Any) -> str | None:
    for kind in ("photo", "video", "video_note", "voice", "audio", "animation", "document", "sticker",
                 "location", "venue", "contact", "poll", "dice"):
        if getattr(msg, kind, None):
            return {"video_note": "video", "animation": "video", "venue": "location"}.get(kind, kind)
    return None


def message_text(msg: Any) -> str:
    return (getattr(msg, "text", None) or getattr(msg, "caption", None) or "").strip()


def _full_name(u: Any) -> str | None:
    if u is None:
        return None
    name = " ".join(p for p in (getattr(u, "first_name", None), getattr(u, "last_name", None)) if p)
    return name or getattr(u, "username", None)


def _chat_title(chat: Any) -> str:
    return (_full_name(chat) or getattr(chat, "title", None) or (f"@{chat.username}" if getattr(chat, "username", None)
                                                                  else str(chat.id)))[:255]


def store_message(conn: TelegramBotConnection, msg: Any, out: bool | None = None, edited: bool = False) -> bool:
    """Store (or update) one business message for the connection's user. Returns False when skipped."""
    if conn.user_id is None:
        return False
    text = message_text(msg)
    kind = media_kind(msg)
    if not text and kind is None:
        return False  # service messages
    if out is None:
        sender = getattr(msg, "from_user", None)
        out = bool(getattr(msg, "sender_business_bot", None)) or bool(sender and sender.id == conn.tg_user_id)
    chat = msg.chat
    date = naive_utc(msg.date) or now()
    reply = getattr(msg, "reply_to_message", None)
    with SessionLocal() as db:
        row = db.scalar(select(TelegramBotMessage).where(
            TelegramBotMessage.user_id == conn.user_id,
            TelegramBotMessage.chat_id == chat.id,
            TelegramBotMessage.message_id == msg.message_id,
        ))
        if row is None:
            row = TelegramBotMessage(user_id=conn.user_id, chat_id=chat.id, message_id=msg.message_id, date=date)
            db.add(row)
        row.business_connection_id = conn.business_connection_id
        row.out = out
        row.text = text
        row.media = kind
        row.sender_name = _full_name(getattr(msg, "from_user", None))
        row.reply_to_id = reply.message_id if reply else row.reply_to_id
        if edited:
            row.edited_at = naive_utc(getattr(msg, "edit_date", None)) or now()

        chat_row = db.scalar(select(TelegramBotChat).where(
            TelegramBotChat.user_id == conn.user_id, TelegramBotChat.chat_id == chat.id
        ))
        if chat_row is None:
            chat_row = TelegramBotChat(user_id=conn.user_id, chat_id=chat.id)
            db.add(chat_row)
        if not out or not chat_row.title:  # the customer's own chat object names the chat
            chat_row.title = _chat_title(chat)
            chat_row.username = getattr(chat, "username", None)
        if chat_row.last_message_at is None or date > chat_row.last_message_at:
            chat_row.last_message_at = date
        if not out and (chat_row.last_incoming_at is None or date > chat_row.last_incoming_at):
            chat_row.last_incoming_at = date
        try:
            db.commit()
        except IntegrityError:  # the same update delivered twice at once
            db.rollback()
            return False
    return True


def mark_deleted(conn: TelegramBotConnection, chat_id: int, message_ids: list[int]) -> int:
    if conn.user_id is None or not message_ids:
        return 0
    with SessionLocal() as db:
        result = db.execute(
            update(TelegramBotMessage)
            .where(
                TelegramBotMessage.user_id == conn.user_id,
                TelegramBotMessage.chat_id == chat_id,
                TelegramBotMessage.message_id.in_(message_ids),
            )
            .values(deleted=True, text="")
        )
        db.commit()
        return result.rowcount or 0


# --------------------------------------------------------------------------- status


def account_summary(user_id: int) -> dict | None:
    if not configured():
        return None
    link = get_link(user_id)
    return dict(link.account) if link else None


async def is_connected(user_id: int) -> bool:
    if not configured():
        return False
    conn = user_connection(user_id)
    return bool(conn and conn.is_enabled)


async def status(user_id: int) -> dict:
    out = {"state": "not_configured", "bot_username": None, "account": None, "can_reply": False,
           "connected_at": None}
    if not configured():
        return out
    out["bot_username"] = await bot_username(optional=True)
    link = get_link(user_id)
    if link is None:
        out["state"] = "not_linked"
        return out
    out["account"] = dict(link.account)
    conn = user_connection(user_id)
    if conn is None:
        out["state"] = "linked"
    elif not conn.is_enabled:
        out["state"] = "disabled"
        out["connected_at"] = iso(conn.connected_at)
    else:
        out["state"] = "connected"
        out["can_reply"] = can_reply_rights(conn)
        out["connected_at"] = iso(conn.connected_at)
    return out


# --------------------------------------------------------------------------- reads


def _require_connection(user_id: int) -> TelegramBotConnection:
    """Reads work while a connection exists (also a disabled one: the history stays readable)."""
    require_configured()
    if get_link(user_id) is None:
        raise _not_connected()
    conn = user_connection(user_id)
    if conn is None:
        raise _not_connected()
    return conn


def _clamp(limit: Any, default: int = 50) -> int:
    try:
        n = int(limit)
    except (TypeError, ValueError):
        n = default
    return max(1, min(n, MAX_LIMIT))


def _message_out(m: TelegramBotMessage) -> dict:
    return {
        "id": m.message_id,
        "text": m.text or "",
        "date": iso(m.date),
        "out": bool(m.out),
        "sender_name": m.sender_name,
        "reply_to_id": m.reply_to_id,
        "media": m.media,
        "edited": m.edited_at is not None,
    }


def _alive(user_id: int, chat_id: int):
    return (
        TelegramBotMessage.user_id == user_id,
        TelegramBotMessage.chat_id == chat_id,
        TelegramBotMessage.deleted.is_(False),
    )


def _chat_out(db: Session, chat: TelegramBotChat, conn: TelegramBotConnection) -> dict:
    last = db.scalar(
        select(TelegramBotMessage).where(*_alive(chat.user_id, chat.chat_id))
        .order_by(TelegramBotMessage.date.desc(), TelegramBotMessage.message_id.desc()).limit(1)
    )
    last_out_id = db.scalar(
        select(func.max(TelegramBotMessage.message_id)).where(
            *_alive(chat.user_id, chat.chat_id), TelegramBotMessage.out.is_(True)
        )
    )
    unread_q = select(func.count()).select_from(TelegramBotMessage).where(
        *_alive(chat.user_id, chat.chat_id), TelegramBotMessage.out.is_(False)
    )
    if last_out_id is not None:
        unread_q = unread_q.where(TelegramBotMessage.message_id > last_out_id)
    return {
        "id": str(chat.chat_id),
        "title": chat.title or str(chat.chat_id),
        "username": chat.username,
        "last_message": (
            {"id": last.message_id, "text": last.text or "", "date": iso(last.date), "out": bool(last.out)}
            if last else None
        ),
        "unread_count": int(db.scalar(unread_q) or 0),
        "can_reply": can_reply_rights(conn) and window_open(chat.last_incoming_at),
        "last_incoming_at": iso(chat.last_incoming_at),
    }


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def list_chats(user_id: int, query: str | None = None, limit: Any = 50) -> dict:
    conn = _require_connection(user_id)
    with SessionLocal() as db:
        stmt = select(TelegramBotChat).where(TelegramBotChat.user_id == user_id)
        q = (query or "").strip().lstrip("@")
        if q:
            pattern = _like(q)
            stmt = stmt.where(or_(TelegramBotChat.title.ilike(pattern, escape="\\"),
                                  TelegramBotChat.username.ilike(pattern, escape="\\")))
        stmt = stmt.order_by(TelegramBotChat.last_message_at.desc().nullslast()).limit(_clamp(limit))
        return {"items": [_chat_out(db, c, conn) for c in db.scalars(stmt)]}


def _chat_row(db: Session, user_id: int, chat_id: Any) -> TelegramBotChat:
    try:
        cid = int(str(chat_id).strip())
    except (TypeError, ValueError):
        raise _err(404, "chat_not_found") from None
    row = db.scalar(select(TelegramBotChat).where(TelegramBotChat.user_id == user_id, TelegramBotChat.chat_id == cid))
    if row is None:
        raise _err(404, "chat_not_found")
    return row


def get_messages(user_id: int, chat_id: Any, limit: Any = 50, before_id: Any = None) -> dict:
    _require_connection(user_id)
    with SessionLocal() as db:
        chat = _chat_row(db, user_id, chat_id)
        stmt = select(TelegramBotMessage).where(*_alive(user_id, chat.chat_id))
        if before_id not in (None, ""):
            try:
                stmt = stmt.where(TelegramBotMessage.message_id < int(before_id))
            except (TypeError, ValueError):
                raise _err(400, "invalid_request", "before_id must be a message id") from None
        stmt = stmt.order_by(TelegramBotMessage.date.desc(), TelegramBotMessage.message_id.desc()).limit(_clamp(limit))
        return {"items": [_message_out(m) for m in db.scalars(stmt)]}


def search_messages(user_id: int, query: str, chat_id: Any = None, limit: Any = 30) -> dict:
    _require_connection(user_id)
    q = (query or "").strip()
    if not q:
        raise _err(400, "empty_query")
    with SessionLocal() as db:
        stmt = (
            select(TelegramBotMessage, TelegramBotChat.title)
            .join(TelegramBotChat, (TelegramBotChat.user_id == TelegramBotMessage.user_id)
                  & (TelegramBotChat.chat_id == TelegramBotMessage.chat_id))
            .where(TelegramBotMessage.user_id == user_id, TelegramBotMessage.deleted.is_(False),
                   TelegramBotMessage.text.ilike(_like(q), escape="\\"))
        )
        if chat_id is not None:
            stmt = stmt.where(TelegramBotMessage.chat_id == _chat_row(db, user_id, chat_id).chat_id)
        stmt = stmt.order_by(TelegramBotMessage.date.desc()).limit(_clamp(limit, 30))
        items = []
        for m, title in db.execute(stmt):
            items.append({**_message_out(m), "chat_id": str(m.chat_id), "chat_title": title})
        return {"items": items}


def resolve_chat(user_id: int, chat: Any) -> TelegramBotChat:
    """A stored chat by numeric id, @username, or a title fragment (an exact title wins)."""
    ref = str(chat if chat is not None else "").strip()
    if not ref:
        raise _err(404, "chat_not_found")
    with SessionLocal() as db:
        if ref.lstrip("-").isdigit():
            return _chat_row(db, user_id, ref)
        base = select(TelegramBotChat).where(TelegramBotChat.user_id == user_id)
        if ref.startswith("@"):
            row = db.scalar(base.where(func.lower(TelegramBotChat.username) == ref[1:].lower()))
            if row is not None:
                return row
            ref = ref[1:]
        exact = list(db.scalars(base.where(or_(func.lower(TelegramBotChat.title) == ref.lower(),
                                                 func.lower(TelegramBotChat.username) == ref.lower()))))
        if len(exact) == 1:
            return exact[0]
        pattern = _like(ref)
        found = exact or list(db.scalars(
            base.where(or_(TelegramBotChat.title.ilike(pattern, escape="\\"),
                           TelegramBotChat.username.ilike(pattern, escape="\\")))
            .order_by(TelegramBotChat.last_message_at.desc().nullslast()).limit(6)
        ))
        if not found:
            raise _err(404, "chat_not_found", f"No chat matches '{ref}'")
        if len(found) > 1:
            names = ", ".join(f"{c.title} (id {c.chat_id})" for c in found[:5])
            raise _err(409, "ambiguous_chat", f"Several chats match '{ref}': {names}. Pass the chat id.")
        return found[0]


# --------------------------------------------------------------------------- sending


async def send_message(user_id: int, chat_id: Any, text: str, reply_to_id: int | None = None) -> dict:
    """Reply in a customer chat on behalf of the business account. Called only after the user asked
    for it (app) or approved it (AI approval card)."""
    require_configured()
    text = (text or "").strip()
    if not text:
        raise _err(400, "empty_message", field="text")
    if len(text) > MAX_TEXT_LENGTH:
        raise _err(400, "message_too_long", field="text")
    conn = _require_connection(user_id)
    with SessionLocal() as db:
        chat = _chat_row(db, user_id, chat_id)
    if not conn.is_enabled:
        raise _err(409, "not_connected", "The bot is turned off in your Telegram Business settings")
    if not (conn.rights or {}).get("can_reply"):
        raise _err(403, "no_reply_right")
    if not window_open(chat.last_incoming_at):
        raise _err(409, "reply_window_closed")
    reply = ReplyParameters(message_id=int(reply_to_id), allow_sending_without_reply=True) if reply_to_id else None
    sent = await api_call(get_bot().send_message(
        chat_id=chat.chat_id, text=text, business_connection_id=conn.business_connection_id,
        reply_parameters=reply,
    ))
    store_message(conn, sent, out=True)
    with SessionLocal() as db:
        row = db.scalar(select(TelegramBotMessage).where(
            TelegramBotMessage.user_id == user_id, TelegramBotMessage.chat_id == chat.chat_id,
            TelegramBotMessage.message_id == sent.message_id,
        ))
    if row is None:  # store_message skipped it (shouldn't happen): answer from the Telegram object
        return {"id": sent.message_id, "text": text, "date": iso(naive_utc(sent.date)), "out": True,
                "sender_name": None, "reply_to_id": reply_to_id, "media": None, "edited": False}
    return _message_out(row)


async def notify_owner(chat_id: int, text: str, **kwargs) -> bool:
    """A message to the owner in the bot's own private chat. Best effort: errors are logged."""
    try:
        await api_call(get_bot().send_message(chat_id=chat_id, text=text, **kwargs))
        return True
    except IntegrationError as e:
        log.info("can't message owner chat %s: %s", chat_id, e)
        return False


# --------------------------------------------------------------------------- retention


def purge_old_data() -> int:
    """Delete messages (and chats without recent activity) older than the retention period, and
    expired link tokens. Returns the number of deleted messages."""
    days = max(1, int(settings.TELEGRAM_BOT_MESSAGE_RETENTION_DAYS))
    cutoff = now() - timedelta(days=days)
    with SessionLocal() as db:
        n = db.execute(delete(TelegramBotMessage).where(TelegramBotMessage.date < cutoff)).rowcount or 0
        db.execute(delete(TelegramBotChat).where(
            or_(TelegramBotChat.last_message_at < cutoff, TelegramBotChat.last_message_at.is_(None))
        ))
        db.execute(delete(TelegramBotLinkToken).where(TelegramBotLinkToken.expires_at <= now()))
        db.commit()
    if n:
        log.info("telegram_bot retention: deleted %s messages older than %s days", n, days)
    return n
