"""HTTP API: chats, messages, sending, webhook, disconnect, account deletion and retention."""

from datetime import timedelta

from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage
from sqlalchemy import select, update

from app.db import SessionLocal
from app.integrations.telegram_bot import client
from app.integrations.telegram_bot.models import (
    TelegramBotChat,
    TelegramBotConnection,
    TelegramBotLink,
    TelegramBotMessage,
)
from tests.conftest import error_code
from tests.integrations.telegram_bot.conftest import (
    CUSTOMER_ID,
    OWNER_ID,
    SECRET,
    business_message,
    command_update,
    connect,
    feed,
    hours_ago,
    link,
    new_tg_id,
)

BASE = "/api/v1/connectors/telegram_bot"


async def test_chats_not_connected_is_409(authed, user):
    r = await authed.get(f"{BASE}/chats")
    assert r.status_code == 409 and error_code(r) == "telegram_bot_not_connected"
    link(user.id, new_tg_id())  # linked, but the bot isn't added in Telegram Business
    r = await authed.get(f"{BASE}/chats")
    assert r.status_code == 409 and error_code(r) == "telegram_bot_not_connected"


async def test_chats_empty_is_200(authed, user):
    await connect(user.id)
    r = await authed.get(f"{BASE}/chats")
    assert r.status_code == 200 and r.json() == {"items": []}


async def test_chats_list_shape_and_unread(authed, user):
    await connect(user.id)
    await feed(business_message(message_id=1, text="hi"))
    await feed(business_message(message_id=2, text="hello", from_id=OWNER_ID))
    await feed(business_message(message_id=3, text="price?"))
    await feed(business_message(message_id=4, text="and delivery?"))
    await feed(business_message(chat_id=CUSTOMER_ID + 1, from_id=CUSTOMER_ID + 1, message_id=1, text="old",
                                customer_name="Bek", customer_username=None, date=hours_ago(30)))
    r = await authed.get(f"{BASE}/chats")
    assert r.status_code == 200
    items = r.json()["items"]
    assert [c["title"] for c in items] == ["Ali", "Bek"]  # newest first
    ali, bek = items
    assert ali["id"] == str(CUSTOMER_ID) and ali["username"] == "ali_shop"
    assert ali["unread_count"] == 2  # incoming after the last outgoing one
    assert ali["last_message"]["text"] == "and delivery?" and ali["last_message"]["out"] is False
    assert ali["can_reply"] is True and ali["last_incoming_at"]
    assert bek["can_reply"] is False  # last incoming message is older than 24 hours
    assert bek["username"] is None and bek["unread_count"] == 1

    r = await authed.get(f"{BASE}/chats", params={"q": "be"})
    assert [c["title"] for c in r.json()["items"]] == ["Bek"]
    r = await authed.get(f"{BASE}/chats", params={"q": "nobody"})
    assert r.status_code == 200 and r.json() == {"items": []}


async def test_messages_endpoint(authed, user):
    await connect(user.id)
    for i in range(1, 6):
        await feed(business_message(message_id=i, text=f"m{i}"))
    await feed(business_message(message_id=6, text="hidden"))
    await feed({"update_id": 99, "deleted_business_messages": {
        "business_connection_id": "bc-1", "chat": {"id": CUSTOMER_ID, "type": "private", "first_name": "Ali"},
        "message_ids": [6]}})
    r = await authed.get(f"{BASE}/chats/{CUSTOMER_ID}/messages", params={"limit": 2})
    assert r.status_code == 200
    items = r.json()["items"]
    assert [m["id"] for m in items] == [5, 4]
    assert set(items[0]) == {"id", "text", "date", "out", "sender_name", "reply_to_id", "media", "edited"}
    r = await authed.get(f"{BASE}/chats/{CUSTOMER_ID}/messages", params={"before_id": 4})
    assert [m["id"] for m in r.json()["items"]] == [3, 2, 1]


async def test_messages_unknown_chat_is_404(authed, user):
    await connect(user.id)
    for chat in ("424242", "not-a-number"):
        r = await authed.get(f"{BASE}/chats/{chat}/messages")
        assert r.status_code == 404 and error_code(r) == "telegram_bot_chat_not_found"


async def test_send_success(authed, user, session):
    await connect(user.id)
    await feed(business_message(message_id=1, text="hi"))
    r = await authed.post(f"{BASE}/chats/{CUSTOMER_ID}/messages", json={"text": " Hello! ", "reply_to_id": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["out"] is True and body["text"] == "Hello!" and body["edited"] is False
    call = session.of(SendMessage)[-1]
    assert call.chat_id == CUSTOMER_ID and call.business_connection_id == "bc-1"
    assert call.reply_parameters.message_id == 1
    r = await authed.get(f"{BASE}/chats/{CUSTOMER_ID}/messages")
    assert r.json()["items"][0]["id"] == body["id"]
    r = await authed.get(f"{BASE}/chats")
    assert r.json()["items"][0]["unread_count"] == 0


async def test_send_empty_text_is_400(authed, user):
    await connect(user.id)
    r = await authed.post(f"{BASE}/chats/{CUSTOMER_ID}/messages", json={"text": "   "})
    assert r.status_code == 400 and error_code(r) == "telegram_bot_empty_message"


async def test_send_window_closed_is_409(authed, user, session):
    await connect(user.id)
    await feed(business_message(message_id=1, text="hi", date=hours_ago(25)))
    r = await authed.post(f"{BASE}/chats/{CUSTOMER_ID}/messages", json={"text": "late"})
    assert r.status_code == 409 and error_code(r) == "telegram_bot_reply_window_closed"
    assert not session.of(SendMessage) or session.of(SendMessage)[-1].chat_id != CUSTOMER_ID


async def test_send_without_reply_right_is_403(authed, user, session):
    await connect(user.id, can_reply=False)
    await feed(business_message(message_id=1, text="hi"))
    r = await authed.post(f"{BASE}/chats/{CUSTOMER_ID}/messages", json={"text": "hey"})
    assert r.status_code == 403 and error_code(r) == "telegram_bot_no_reply_right"


async def test_send_rate_limited_is_429(authed, user, session):
    await connect(user.id)
    await feed(business_message(message_id=1, text="hi"))
    session.errors[SendMessage] = TelegramRetryAfter(SendMessage(chat_id=1, text="x"), "Too Many Requests", 7)
    r = await authed.post(f"{BASE}/chats/{CUSTOMER_ID}/messages", json={"text": "hey"})
    assert r.status_code == 429 and error_code(r) == "telegram_bot_rate_limited"
    assert r.json()["detail"]["retry_after"] == 7


async def test_endpoints_not_configured_are_503(authed, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "")
    for method, path in (("get", "/chats"), ("get", "/chats/1/messages"), ("post", "/disconnect")):
        r = await getattr(authed, method)(f"{BASE}{path}")
        assert r.status_code == 503 and error_code(r) == "telegram_bot_not_configured", path
    r = await authed.post(f"{BASE}/chats/1/messages", json={"text": "x"})
    assert r.status_code == 503


# --------------------------------------------------------------------------- webhook


async def test_webhook_rejects_wrong_secret(api):
    r = await api.post(f"{BASE}/webhook", json={"update_id": 1})
    assert r.status_code == 401 and error_code(r) == "telegram_bot_invalid_secret"
    r = await api.post(f"{BASE}/webhook", json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": "nope"})
    assert r.status_code == 401


async def test_webhook_feeds_dispatcher(api, session):
    tg = new_tg_id()
    r = await api.post(f"{BASE}/webhook", json=command_update("/help", uid=tg),
                       headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
    assert r.status_code == 200
    assert "forBusiness app" in session.sent_texts(tg)[-1]


async def test_webhook_handler_error_still_200(api, session):
    session.errors[SendMessage] = RuntimeError("boom")
    r = await api.post(f"{BASE}/webhook", json=command_update("/help", uid=new_tg_id()),
                       headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
    assert r.status_code == 200
    r = await api.post(f"{BASE}/webhook", json={"garbage": True}, headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
    assert r.status_code == 200


async def test_webhook_secret_is_derived_from_the_token_when_not_set(api, monkeypatch):
    from app.config import settings
    from app.integrations.telegram_bot import bot as tg_bot

    monkeypatch.setattr(settings, "TELEGRAM_BOT_WEBHOOK_SECRET", "")
    derived = tg_bot.webhook_secret()
    assert derived and derived != SECRET
    r = await api.post(f"{BASE}/webhook", json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": ""})
    assert r.status_code == 401
    r = await api.post(f"{BASE}/webhook", json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": derived})
    assert r.status_code == 200


# --------------------------------------------------------------------------- cleanup


def _rows(user_id: int) -> dict[str, int]:
    with SessionLocal() as db:
        return {
            m.__tablename__: len(list(db.scalars(select(m).where(m.user_id == user_id))))
            for m in (TelegramBotLink, TelegramBotConnection, TelegramBotChat, TelegramBotMessage)
        }


async def test_disconnect_deletes_everything_and_drops_later_messages(authed, user, session):
    await connect(user.id)
    await feed(business_message(message_id=1, text="hi"))
    assert all(_rows(user.id).values())
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert not any(_rows(user.id).values())
    assert client.connection_by_id("bc-1") is None
    # the bot can't leave the Telegram Business settings by itself: later updates are dropped
    await feed(business_message(message_id=2, text="still here?"))
    assert not any(_rows(user.id).values())
    s = (await authed.get(f"{BASE}/status")).json()
    assert s["state"] == "not_linked"


async def test_account_deletion_cleans_up(authed, user):
    await connect(user.id)
    await feed(business_message(message_id=1, text="hi"))
    client.create_link_token(user.id)
    r = await authed.delete("/api/v1/auth/me")
    assert r.status_code == 204
    assert not any(_rows(user.id).values())


async def test_retention_purges_old_messages(user, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "TELEGRAM_BOT_MESSAGE_RETENTION_DAYS", 90)
    await connect(user.id)
    await feed(business_message(message_id=1, text="fresh"))
    await feed(business_message(chat_id=CUSTOMER_ID + 9, from_id=CUSTOMER_ID + 9, message_id=1, text="ancient"))
    old = client.now() - timedelta(days=91)
    with SessionLocal() as db:
        db.execute(update(TelegramBotMessage).where(TelegramBotMessage.user_id == user.id,
                                                    TelegramBotMessage.chat_id == CUSTOMER_ID + 9).values(date=old))
        db.execute(update(TelegramBotChat).where(TelegramBotChat.user_id == user.id,
                                                 TelegramBotChat.chat_id == CUSTOMER_ID + 9).values(last_message_at=old))
        db.commit()
    assert client.purge_old_data() >= 1
    with SessionLocal() as db:
        texts = [m.text for m in db.scalars(select(TelegramBotMessage).where(TelegramBotMessage.user_id == user.id))]
        chats = [c.chat_id for c in db.scalars(select(TelegramBotChat).where(TelegramBotChat.user_id == user.id))]
    assert texts == ["fresh"] and chats == [CUSTOMER_ID]
