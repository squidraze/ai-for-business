"""Business updates: connection state, storing incoming/outgoing messages, edits and deletions."""

from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.telegram_bot import client
from app.integrations.telegram_bot.models import TelegramBotChat, TelegramBotMessage
from tests.integrations.telegram_bot.conftest import (
    CUSTOMER_ID,
    OWNER_ID,
    business_message,
    connect,
    connection_data,
    connection_update,
    deleted_update,
    feed,
    link,
    new_tg_id,
)


def _messages(user_id: int) -> list[TelegramBotMessage]:
    with SessionLocal() as db:
        return list(db.scalars(select(TelegramBotMessage).where(TelegramBotMessage.user_id == user_id)
                               .order_by(TelegramBotMessage.message_id)))


def _chat(user_id: int, chat_id: int = CUSTOMER_ID) -> TelegramBotChat | None:
    with SessionLocal() as db:
        return db.scalar(select(TelegramBotChat).where(TelegramBotChat.user_id == user_id,
                                                       TelegramBotChat.chat_id == chat_id))


async def _state(authed) -> dict:
    r = await authed.get("/api/v1/connectors/telegram_bot/status")
    assert r.status_code == 200
    return r.json()


async def test_state_transitions(authed, user, session):
    tg = new_tg_id()
    s = await _state(authed)
    assert s == {"state": "not_linked", "bot_username": "fb_test_bot", "account": None, "can_reply": False,
                 "connected_at": None}

    link(user.id, tg)
    s = await _state(authed)
    assert s["state"] == "linked" and s["account"]["id"] == tg

    await feed(connection_update(conn_id=f"bc-{tg}", owner=tg, can_reply=False))
    s = await _state(authed)
    assert s["state"] == "connected" and s["can_reply"] is False and s["connected_at"]
    assert "not allowed to reply" in session.sent_texts(tg)[-1]

    await feed(connection_update(conn_id=f"bc-{tg}", owner=tg, can_reply=True))
    s = await _state(authed)
    assert s["state"] == "connected" and s["can_reply"] is True
    assert "Connected to your business chats" in session.sent_texts(tg)[-1]
    assert await client.is_connected(user.id) is True

    await feed(connection_update(conn_id=f"bc-{tg}", owner=tg, enabled=False))
    s = await _state(authed)
    assert s["state"] == "disabled" and s["can_reply"] is False
    assert "disconnected from your business chats" in session.sent_texts(tg)[-1]
    assert await client.is_connected(user.id) is False


async def test_status_not_configured(authed, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "")
    s = await _state(authed)
    assert s == {"state": "not_configured", "bot_username": None, "account": None, "can_reply": False,
                 "connected_at": None}


async def test_incoming_and_outgoing_messages_are_stored(user):
    await connect(user.id)
    await feed(business_message(message_id=1, text="Do you have size M?"))
    await feed(business_message(message_id=2, text="Yes, we do", from_id=OWNER_ID))
    msgs = _messages(user.id)
    assert [(m.message_id, m.out, m.text) for m in msgs] == [(1, False, "Do you have size M?"), (2, True, "Yes, we do")]
    assert msgs[0].sender_name == "Ali"
    chat = _chat(user.id)
    assert chat.title == "Ali" and chat.username == "ali_shop"
    assert chat.last_incoming_at is not None and chat.last_message_at >= chat.last_incoming_at


async def test_media_is_stored_as_kind_with_caption(user):
    await connect(user.id)
    photo = [{"file_id": "f", "file_unique_id": "u", "width": 1, "height": 1}]
    await feed(business_message(message_id=3, text=None, extra={"photo": photo, "caption": "this one"}))
    await feed(business_message(message_id=4, text=None,
                                extra={"voice": {"file_id": "v", "file_unique_id": "vu", "duration": 3}}))
    msgs = _messages(user.id)
    assert [(m.media, m.text) for m in msgs] == [("photo", "this one"), ("voice", "")]


async def test_reply_to_is_kept(user):
    await connect(user.id)
    original = business_message(message_id=10, text="Price?")["business_message"]
    await feed(business_message(message_id=11, text="100k", from_id=OWNER_ID, extra={"reply_to_message": original}))
    assert _messages(user.id)[-1].reply_to_id == 10


async def test_edit_updates_text_and_sets_edited(user):
    await connect(user.id)
    await feed(business_message(message_id=20, text="Helo"))
    edited = business_message(message_id=20, text="Hello", kind="edited_business_message")
    edited["edited_business_message"]["edit_date"] = edited["edited_business_message"]["date"]
    await feed(edited)
    [m] = _messages(user.id)
    assert m.text == "Hello" and m.edited_at is not None


async def test_delete_marks_messages_deleted(user):
    await connect(user.id)
    await feed(business_message(message_id=30, text="one"))
    await feed(business_message(message_id=31, text="two"))
    await feed(deleted_update("bc-1", CUSTOMER_ID, [30]))
    msgs = {m.message_id: m for m in _messages(user.id)}
    assert msgs[30].deleted is True and msgs[30].text == ""
    assert msgs[31].deleted is False


async def test_duplicate_delivery_is_idempotent(user):
    await connect(user.id)
    upd = business_message(message_id=40, text="same")
    await feed(upd)
    await feed(upd)
    assert len(_messages(user.id)) == 1


async def test_messages_for_unlinked_owner_are_dropped(user, session):
    await feed(connection_update(conn_id="bc-unlinked", owner=OWNER_ID + 100))
    await feed(business_message(conn_id="bc-unlinked", message_id=50, text="hi"))
    with SessionLocal() as db:
        assert db.scalar(select(TelegramBotMessage).where(TelegramBotMessage.business_connection_id == "bc-unlinked")) is None


async def test_unknown_connection_is_fetched_from_telegram(user, session):
    """After /disconnect + link again Telegram sends no new business_connection; the bot asks for it."""
    from aiogram.methods import GetBusinessConnection

    tg_id = OWNER_ID + 200
    link(user.id, tg_id)
    session.business_connections["bc-fetched"] = connection_data(conn_id="bc-fetched", owner=tg_id)
    await feed(business_message(conn_id="bc-fetched", message_id=60, text="hi again"))
    assert session.of(GetBusinessConnection)
    assert client.connection_by_id("bc-fetched").user_id == user.id
    assert [m.text for m in _messages(user.id)] == ["hi again"]


async def test_disabled_orphan_is_not_kept(session):
    await feed(connection_update(conn_id="bc-gone", owner=OWNER_ID + 300, enabled=False))
    assert client.connection_by_id("bc-gone") is None
    assert session.sent_texts(OWNER_ID + 300) == []  # nothing to say to a stranger who removed the bot
