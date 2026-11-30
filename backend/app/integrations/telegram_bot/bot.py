"""aiogram Dispatcher of the business bot: handlers, and the webhook lifecycle (updates arrive only by
webhook; for local development expose the backend through an https tunnel, see .env.example).

The bot talks only to the owner, in its own private chat (/start, /help, /status, /language and
connection notices). Business messages from customers are stored, never answered automatically.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BotCommand,
    BusinessConnection,
    BusinessMessagesDeleted,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
)

from app.config import settings
from app.integrations.errors import IntegrationError
from app.integrations.telegram_bot import client
from app.integrations.telegram_bot.i18n import LANGUAGES, t

log = logging.getLogger("integrations.telegram_bot")

RETENTION_INTERVAL_SECONDS = 6 * 3600
LANGUAGE_NAMES = {"en": "English", "ru": "Русский", "uz": "O'zbekcha"}
COMMANDS = ("start", "help", "status", "language")

router = Router(name="telegram_bot")
private = F.chat.type == "private"


def _lang(user: Any) -> str:
    return client.language_for(user.id, getattr(user, "language_code", None))


async def _status_text(tg_user_id: int, lang: str) -> str:
    link = client.get_link_by_tg(tg_user_id)
    if link is None:
        return t("status.not_linked", lang)
    conn = client.user_connection(link.user_id)
    if conn is None:
        username = await client.bot_username(optional=True) or "bot"
        return t("status.linked", lang, bot_username=username)
    if not conn.is_enabled:
        return t("status.disabled", lang)
    reply = t("status.can_reply", lang) if client.can_reply_rights(conn) else t("status.no_reply", lang)
    return f"{t('status.connected', lang)}\n{reply}"


# --------------------------------------------------------------------------- owner chat commands


@router.message(CommandStart(), private)
async def on_start(message: Message, command: CommandObject) -> None:
    user = message.from_user
    lang = _lang(user)
    arg = (command.args or "").strip()
    if arg.startswith("bizChat"):  # "Manage Bot" from a business chat
        await message.answer(t("start.manage", lang))
        return
    if not arg:
        if client.get_link_by_tg(user.id) is not None:
            await message.answer(await _status_text(user.id, lang))
        else:
            await message.answer(t("start.no_token", lang))
        return
    user_id = client.consume_link_token(arg)
    if user_id is None:
        await message.answer(t("start.invalid_token", lang))
        return
    client.link_account(user_id, user, language=client.saved_language(user.id))
    username = await client.bot_username(optional=True) or "bot"
    await message.answer(f"{t('start.linked', lang)}\n\n{t('start.how_to', lang, bot_username=username)}")
    conn = client.user_connection(user_id)
    if conn is not None:  # the bot was added in Telegram Business before linking
        await message.answer(await _status_text(user.id, lang))


@router.message(Command("help"), private)
async def on_help(message: Message) -> None:
    await message.answer(t("help.text", _lang(message.from_user)))


@router.message(Command("status"), private)
async def on_status(message: Message) -> None:
    user = message.from_user
    await message.answer(await _status_text(user.id, _lang(user)))


def _language_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=LANGUAGE_NAMES[code], callback_data=f"lang:{code}") for code in LANGUAGES
    ]])


@router.message(Command("language"), private)
async def on_language(message: Message) -> None:
    await message.answer(t("language.choose", _lang(message.from_user)), reply_markup=_language_keyboard())


@router.callback_query(F.data.startswith("lang:"))
async def on_language_chosen(query: CallbackQuery) -> None:
    lang = client.save_language(query.from_user.id, (query.data or "").split(":", 1)[1])
    await query.answer()
    if query.message is not None and hasattr(query.message, "edit_text"):
        try:
            await query.message.edit_text(t("language.saved", lang))
        except Exception as e:  # noqa: BLE001  (message too old to edit etc.)
            log.info("edit language message: %s", e)


@router.message(private)
async def on_other(message: Message) -> None:
    await message.answer(t("fallback.text", _lang(message.from_user)))


# --------------------------------------------------------------------------- business updates


@router.business_connection()
async def on_business_connection(bc: BusinessConnection) -> None:
    row = client.save_connection(bc)
    lang = client.language_for(bc.user.id, getattr(bc.user, "language_code", None))
    if row.user_id is None:
        if bc.is_enabled:
            await client.notify_owner(bc.user_chat_id, t("connection.not_linked", lang))
        return
    if not bc.is_enabled:
        text = t("connection.disabled", lang)
    elif client.can_reply_rights(row):
        text = t("connection.connected", lang)
    else:
        text = t("connection.no_reply_right", lang)
    await client.notify_owner(bc.user_chat_id, text)


@router.business_message()
async def on_business_message(message: Message) -> None:
    conn = await client.resolve_connection(message.business_connection_id)
    if conn is None:
        return  # owner not linked (or unlinked): drop, don't store
    client.store_message(conn, message)


@router.edited_business_message()
async def on_edited_business_message(message: Message) -> None:
    conn = await client.resolve_connection(message.business_connection_id)
    if conn is None:
        return
    client.store_message(conn, message, edited=True)


@router.deleted_business_messages()
async def on_deleted_business_messages(event: BusinessMessagesDeleted) -> None:
    conn = await client.resolve_connection(event.business_connection_id)
    if conn is None:
        return
    client.mark_deleted(conn, event.chat.id, list(event.message_ids))


# --------------------------------------------------------------------------- dispatcher

_dispatcher: Dispatcher | None = None


def get_dispatcher() -> Dispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = Dispatcher()
        _dispatcher.include_router(router)
    return _dispatcher


async def feed_update(data: dict) -> None:
    """Process one raw update (webhook). Handler errors are logged, never raised: Telegram would
    otherwise redeliver the same update again and again."""
    bot = client.get_bot()
    try:
        update = Update.model_validate(data, context={"bot": bot})
        await get_dispatcher().feed_update(bot, update)
    except Exception:  # noqa: BLE001
        log.exception("telegram_bot: failed to handle update %s", data.get("update_id") if isinstance(data, dict) else "?")


# --------------------------------------------------------------------------- lifecycle

_tasks: list[asyncio.Task] = []


async def set_commands(bot: Bot) -> None:
    for lang in (None, *LANGUAGES):
        commands = [BotCommand(command=c, description=t(f"commands.{c}", lang or "en")) for c in COMMANDS]
        await client.api_call(bot.set_my_commands(commands, language_code=lang))


def webhook_url() -> str:
    base = settings.TELEGRAM_BOT_PUBLIC_URL or settings.BACKEND_PUBLIC_URL
    return f"{base.rstrip('/')}/api/v1/connectors/telegram_bot/webhook"


def webhook_secret() -> str:
    """The secret Telegram echoes in X-Telegram-Bot-Api-Secret-Token. Explicit setting, or derived from
    the bot token (only whoever knows the token can compute it; hex fits Telegram's A-Za-z0-9_- rule)."""
    if settings.TELEGRAM_BOT_WEBHOOK_SECRET:
        return settings.TELEGRAM_BOT_WEBHOOK_SECRET
    if not settings.TELEGRAM_BOT_TOKEN:
        return ""
    return hashlib.sha256(f"forbusiness-webhook:{settings.TELEGRAM_BOT_TOKEN}".encode()).hexdigest()


def webhook_config_error() -> str | None:
    if not webhook_url().startswith("https://"):
        return "the webhook URL must be https (set TELEGRAM_BOT_PUBLIC_URL or BACKEND_PUBLIC_URL)"
    return None


async def _setup_webhook(bot: Bot) -> None:
    try:
        await client.api_call(bot.set_webhook(
            webhook_url(), secret_token=webhook_secret(),
            allowed_updates=client.ALLOWED_UPDATES,
        ))
        await client.bot_username()
        await set_commands(bot)
        log.info("telegram_bot: webhook set to %s", webhook_url())
    except IntegrationError as e:
        log.warning("telegram_bot: can't set webhook: %s", e)


async def _retention_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(client.purge_old_data)
        except Exception:  # noqa: BLE001
            log.exception("telegram_bot retention failed")
        await asyncio.sleep(RETENTION_INTERVAL_SECONDS)


async def start() -> None:
    """on_startup: never blocks the app and never raises for a bad token or an unreachable Telegram."""
    _tasks.append(asyncio.create_task(_retention_loop(), name="telegram_bot-retention"))
    client.set_runtime_off(False)
    if not settings.TELEGRAM_BOT_TOKEN:
        log.info("telegram_bot: TELEGRAM_BOT_TOKEN is empty, the bot is off")
        return
    problem = webhook_config_error()
    if problem:
        log.error("telegram_bot: can't set the webhook (%s); the bot is off", problem)
        client.set_runtime_off(True)
        return
    _tasks.append(asyncio.create_task(_setup_webhook(client.get_bot()), name="telegram_bot-webhook"))


async def stop() -> None:
    for task in _tasks:
        task.cancel()
    for task in _tasks:
        try:
            await asyncio.wait_for(task, timeout=5)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
        except Exception as e:  # noqa: BLE001
            log.info("telegram_bot task ended with %s", e)
    _tasks.clear()
    await client.close_bot()
