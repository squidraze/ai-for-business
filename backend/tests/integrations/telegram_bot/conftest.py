"""Fixtures for the Telegram Business bot tests.

Nothing reaches Telegram: the Bot runs on `FakeSession`, which records every Bot API method and
answers it locally (or raises an error a test put in `session.errors`). Updates are fed straight
into the aiogram Dispatcher as raw dicts, the same JSON Telegram would deliver.
"""

import itertools
from datetime import datetime, timedelta, timezone

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageText,
    GetBusinessConnection,
    GetMe,
    SendMessage,
)
from aiogram.types import BusinessConnection, Chat, Message, Update, User

from app.config import settings
from app.integrations.telegram_bot import bot as tg_bot
from app.integrations.telegram_bot import client

TOKEN = "123456:TEST-token"
BOT_USERNAME = "fb_test_bot"
SECRET = "test-webhook-secret"
OWNER_ID = 5550001
CUSTOMER_ID = 7770001

_ids = itertools.count(1000)
_tg_ids = itertools.count(8_000_000)


def new_tg_id() -> int:
    """A Telegram user id no other test uses (links and connections persist across tests)."""
    return next(_tg_ids)


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls: list = []
        self.errors: dict[type, Exception] = {}
        self.business_connections: dict[str, dict] = {}
        self._message_ids = itertools.count(90000)

    def of(self, method_type: type) -> list:
        return [c for c in self.calls if isinstance(c, method_type)]

    def sent_texts(self, chat_id: int | None = None) -> list[str]:
        return [c.text for c in self.of(SendMessage) if chat_id is None or c.chat_id == chat_id]

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        err = self.errors.get(type(method))
        if err is not None:
            raise err
        if isinstance(method, GetMe):
            return User(id=123456, is_bot=True, first_name="forBusiness", username=BOT_USERNAME)
        if isinstance(method, SendMessage):
            return Message(
                message_id=next(self._message_ids),
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type="private"),
                text=method.text,
                business_connection_id=method.business_connection_id,
            )
        if isinstance(method, GetBusinessConnection):
            data = self.business_connections.get(method.business_connection_id)
            if data is None:
                from aiogram.exceptions import TelegramBadRequest

                raise TelegramBadRequest(method, "Bad Request: business connection not found")
            return BusinessConnection.model_validate(data)
        if isinstance(method, (AnswerCallbackQuery, EditMessageText)):
            return True
        return True  # setMyCommands, setWebhook, deleteWebhook...

    async def close(self):
        pass

    async def stream_content(self, *a, **k):  # pragma: no cover - not used
        yield b""


@pytest.fixture(autouse=True)
def fake_bot(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "TELEGRAM_BOT_WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr(settings, "TELEGRAM_BOT_PUBLIC_URL", "")
    client.set_runtime_off(False)
    session = FakeSession()
    client.set_bot(Bot(TOKEN, session=session))
    yield session
    client.set_bot(None)
    client.set_runtime_off(False)


@pytest.fixture
def session(fake_bot) -> FakeSession:
    return fake_bot


# --------------------------------------------------------------------------- update builders


def ts(dt: datetime | None = None) -> int:
    return int((dt or datetime.now(timezone.utc)).timestamp())


def tg_user(uid: int = OWNER_ID, first_name: str = "Owner", username: str | None = "owner", lang: str = "en") -> dict:
    out = {"id": uid, "is_bot": False, "first_name": first_name, "language_code": lang}
    if username:
        out["username"] = username
    return out


def private_chat(uid: int, first_name: str = "Owner", username: str | None = None) -> dict:
    out = {"id": uid, "type": "private", "first_name": first_name}
    if username:
        out["username"] = username
    return out


def command_update(text: str, uid: int = OWNER_ID, lang: str = "en") -> dict:
    return {
        "update_id": next(_ids),
        "message": {
            "message_id": next(_ids),
            "date": ts(),
            "chat": private_chat(uid),
            "from": tg_user(uid, lang=lang),
            "text": text,
            "entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}],
        },
    }


def connection_data(conn_id: str = "bc-1", owner: int = OWNER_ID, enabled: bool = True,
                    can_reply: bool = True, lang: str = "en") -> dict:
    rights = {"can_read_messages": True}
    if can_reply:
        rights["can_reply"] = True
    return {
        "id": conn_id,
        "user": tg_user(owner, lang=lang),
        "user_chat_id": owner,
        "date": ts(),
        "rights": rights,
        "is_enabled": enabled,
    }


def connection_update(**kw) -> dict:
    return {"update_id": next(_ids), "business_connection": connection_data(**kw)}


def business_message(conn_id: str = "bc-1", message_id: int | None = None, text: str | None = "Hello",
                     from_id: int = CUSTOMER_ID, chat_id: int = CUSTOMER_ID, date: datetime | None = None,
                     customer_name: str = "Ali", customer_username: str | None = "ali_shop",
                     extra: dict | None = None, kind: str = "business_message") -> dict:
    sender = tg_user(from_id, first_name="Owner" if from_id == OWNER_ID else customer_name,
                     username="owner" if from_id == OWNER_ID else customer_username)
    msg = {
        "message_id": message_id if message_id is not None else next(_ids),
        "business_connection_id": conn_id,
        "date": ts(date),
        "chat": private_chat(chat_id, first_name=customer_name, username=customer_username),
        "from": sender,
    }
    if text is not None:
        msg["text"] = text
    if extra:
        msg.update(extra)
    return {"update_id": next(_ids), kind: msg}


def deleted_update(conn_id: str, chat_id: int, message_ids: list[int]) -> dict:
    return {
        "update_id": next(_ids),
        "deleted_business_messages": {
            "business_connection_id": conn_id,
            "chat": private_chat(chat_id, first_name="Ali"),
            "message_ids": message_ids,
        },
    }


async def feed(data: dict) -> None:
    """Run one update through the dispatcher; handler errors propagate (unlike the webhook path)."""
    bot = client.get_bot()
    await tg_bot.get_dispatcher().feed_update(bot, Update.model_validate(data, context={"bot": bot}))


# --------------------------------------------------------------------------- state helpers


def link(user_id: int, tg_id: int = OWNER_ID) -> None:
    client.link_account(user_id, User(id=tg_id, is_bot=False, first_name="Owner", username="owner"))


async def connect(user_id: int, conn_id: str = "bc-1", tg_id: int = OWNER_ID, **kw) -> None:
    """A linked user with a business connection (enabled + can_reply by default)."""
    link(user_id, tg_id)
    await feed(connection_update(conn_id=conn_id, owner=tg_id, **kw))


def hours_ago(h: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=h)
