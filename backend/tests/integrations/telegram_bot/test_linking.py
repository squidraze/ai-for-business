"""Linking an app user to a Telegram account: one-time tokens, /start, re-linking."""

from datetime import timedelta

from sqlalchemy import select, update

from app.db import SessionLocal
from app.integrations.telegram_bot import client
from app.integrations.telegram_bot.models import TelegramBotLinkToken
from tests.conftest import error_code, make_user
from tests.integrations.telegram_bot.conftest import (
    BOT_USERNAME,
    OWNER_ID,
    command_update,
    connection_update,
    feed,
    link,
    new_tg_id,
)


def _token_from(url: str) -> str:
    return url.split("?start=", 1)[1]


async def test_link_endpoint_returns_deep_link(authed, user):
    r = await authed.post("/api/v1/connectors/telegram_bot/link")
    assert r.status_code == 200
    body = r.json()
    assert body["bot_username"] == BOT_USERNAME
    assert body["url"].startswith(f"https://t.me/{BOT_USERNAME}?start=")
    assert body["expires_at"].endswith("+00:00")
    token = _token_from(body["url"])
    with SessionLocal() as db:
        rows = list(db.scalars(select(TelegramBotLinkToken).where(TelegramBotLinkToken.user_id == user.id)))
    assert len(rows) == 1
    assert rows[0].token_hash != token and len(rows[0].token_hash) == 64  # only the hash is stored


async def test_new_token_replaces_previous(user):
    first, _ = client.create_link_token(user.id)
    second, _ = client.create_link_token(user.id)
    assert client.consume_link_token(first) is None
    assert client.consume_link_token(second) == user.id


async def test_token_is_single_use(user):
    token, _ = client.create_link_token(user.id)
    assert client.consume_link_token(token) == user.id
    assert client.consume_link_token(token) is None


async def test_expired_token_is_rejected_and_removed(user):
    token, _ = client.create_link_token(user.id)
    with SessionLocal() as db:
        db.execute(update(TelegramBotLinkToken).where(TelegramBotLinkToken.user_id == user.id)
                   .values(expires_at=client.now() - timedelta(seconds=1)))
        db.commit()
    assert client.consume_link_token(token) is None
    with SessionLocal() as db:
        assert db.scalar(select(TelegramBotLinkToken).where(TelegramBotLinkToken.user_id == user.id)) is None


async def test_link_without_token_configured_is_503(authed, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "")
    r = await authed.post("/api/v1/connectors/telegram_bot/link")
    assert r.status_code == 503
    assert error_code(r) == "telegram_bot_not_configured"


async def test_start_with_token_links_and_explains_setup(user, session):
    tg = new_tg_id()
    token, _ = client.create_link_token(user.id)
    await feed(command_update(f"/start {token}", uid=tg, lang="ru"))
    found = client.get_link(user.id)
    assert found is not None and found.tg_user_id == tg
    assert found.account == {"id": tg, "first_name": "Owner", "last_name": None, "username": "owner"}
    [text] = session.sent_texts(tg)
    assert "Telegram для бизнеса" in text and f"@{BOT_USERNAME}" in text  # Russian, from language_code


async def test_start_with_bad_token(user, session):
    tg = new_tg_id()
    await feed(command_update("/start not-a-real-token", uid=tg))
    assert client.get_link_by_tg(tg) is None and client.get_link(user.id) is None
    assert "invalid or has expired" in session.sent_texts(tg)[-1]


async def test_start_without_token_points_to_the_app(session):
    await feed(command_update("/start", uid=4440001, lang="uz"))
    assert "Ulash" in session.sent_texts(4440001)[-1]


async def test_start_biz_chat_deep_link_is_not_a_token(session):
    await feed(command_update("/start bizChat777", uid=4440002))
    assert "handled by forBusiness" in session.sent_texts(4440002)[-1]


async def test_relinking_moves_account_to_new_user(user):
    other = make_user()
    tg = new_tg_id()
    link(user.id, tg)
    await feed(connection_update(conn_id="bc-move", owner=tg))
    assert client.user_connection(user.id) is not None
    link(other.id, tg)
    assert client.get_link(user.id) is None
    assert client.get_link(other.id).tg_user_id == tg
    assert client.user_connection(user.id) is None
    assert client.user_connection(other.id).business_connection_id == "bc-move"


async def test_orphan_connection_attaches_on_link(user, session):
    orphan_tg = new_tg_id()
    await feed(connection_update(conn_id="bc-orphan", owner=orphan_tg))
    assert client.connection_by_id("bc-orphan").user_id is None
    assert "isn't linked to forBusiness yet" in session.sent_texts(orphan_tg)[-1]
    token, _ = client.create_link_token(user.id)
    await feed(command_update(f"/start {token}", uid=orphan_tg))
    assert client.connection_by_id("bc-orphan").user_id == user.id
    assert "Connected" in session.sent_texts(orphan_tg)[-1]  # status follows the setup text


async def test_language_command_persists_choice(session):
    from aiogram.methods import SendMessage

    uid = 4440003
    await feed(command_update("/language", uid=uid))
    markup = session.of(SendMessage)[-1].reply_markup
    assert [b.callback_data for b in markup.inline_keyboard[0]] == ["lang:en", "lang:ru", "lang:uz"]
    await feed({
        "update_id": 1,
        "callback_query": {
            "id": "cb1", "chat_instance": "x", "data": "lang:uz",
            "from": {"id": uid, "is_bot": False, "first_name": "U", "language_code": "en"},
        },
    })
    assert client.saved_language(uid) == "uz"
    await feed(command_update("/help", uid=uid, lang="en"))
    assert "Ilovada" in session.sent_texts(uid)[-1]  # saved choice beats Telegram's language_code
