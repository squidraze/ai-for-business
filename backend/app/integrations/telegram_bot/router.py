"""HTTP endpoints /api/v1/connectors/telegram_bot/..."""

import asyncio
import hmac
import logging

from fastapi import APIRouter, Depends, Header, Request

from app.auth import User, get_current_user
from app.integrations.telegram_bot import bot as tg_bot
from app.integrations.telegram_bot import client
from app.integrations.telegram_bot.i18n import t
from app.integrations.telegram_bot.schemas import SendMessageIn

log = logging.getLogger("integrations.telegram_bot")

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])

# fire-and-forget goodbye messages (kept referenced so they aren't garbage-collected mid-flight)
_background: set[asyncio.Task] = set()


@router.get("/telegram_bot/status")
async def telegram_bot_status(user: User = Depends(get_current_user)):
    return await client.status(user.id)


@router.post("/telegram_bot/link")
async def telegram_bot_link(user: User = Depends(get_current_user)):
    return await client.create_link(user.id)


@router.post("/telegram_bot/disconnect")
async def telegram_bot_disconnect(user: User = Depends(get_current_user)):
    client.require_configured()
    link = client.get_link(user.id)
    lang = (link.language if link else None) or (
        client.saved_language(link.tg_user_id) if link else None
    )
    tg_id = client.unlink(user.id)
    if tg_id is not None:
        # The bot can't remove itself from the user's Telegram Business settings: say so in Telegram.
        task = asyncio.create_task(client.notify_owner(tg_id, t("disconnect.done", lang)))
        _background.add(task)
        task.add_done_callback(_background.discard)
    return {"status": "ok"}


@router.get("/telegram_bot/chats")
async def telegram_bot_chats(q: str | None = None, limit: int = 50, user: User = Depends(get_current_user)):
    return client.list_chats(user.id, query=q, limit=limit)


@router.get("/telegram_bot/chats/{chat_id}/messages")
async def telegram_bot_messages(chat_id: str, limit: int = 50, before_id: int | None = None,
                                user: User = Depends(get_current_user)):
    return client.get_messages(user.id, chat_id, limit=limit, before_id=before_id)


@router.post("/telegram_bot/chats/{chat_id}/messages")
async def telegram_bot_send(chat_id: str, body: SendMessageIn, user: User = Depends(get_current_user)):
    return await client.send_message(user.id, chat_id, body.text, body.reply_to_id)


@router.post("/telegram_bot/webhook")
async def telegram_bot_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    """Updates from Telegram (webhook mode). No user auth: the shared secret proves the sender."""
    client.require_configured()
    secret = tg_bot.webhook_secret()
    if not secret:
        raise client._err(503, "not_configured", "The webhook secret is not configured")
    given = x_telegram_bot_api_secret_token or ""
    if not hmac.compare_digest(given.encode("utf-8"), secret.encode("utf-8")):
        raise client._err(401, "invalid_secret")
    try:
        data = await request.json()
    except ValueError:
        log.warning("telegram_bot webhook: body is not JSON")
        return {"ok": True}
    await tg_bot.feed_update(data)
    return {"ok": True}
