"""Fixtures for the Telegram tests.

Telegram runs over MTProto (Telethon), not HTTP, so nothing here touches the network: the client
factory `client._new_client` is replaced with `FakeClient`, a stand-in for `TelegramClient` with
the handful of coroutine methods the integration uses. All fake clients of a test share one
`Telegram` controller that holds the fake account (dialogs, messages, errors to raise).
"""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from telethon.tl import types as tl

from app.db import SessionLocal
from app.integrations.telegram import client as tg
from app.integrations.telegram.models import TelegramSession

NOW = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)

ME = tl.User(id=1000, first_name="Sardor", last_name="A", username="sardor", phone="998901234567", bot=False)
ALI = tl.User(id=5, first_name="Ali", last_name="Valiev", username="ali_v", bot=False)
BOT = tl.User(id=6, first_name="ShopBot", username="shop_bot", bot=True)
GROUP = tl.Channel(id=100, title="Shop team", photo=tl.ChatPhotoEmpty(), date=NOW, megagroup=True)
CHANNEL = tl.Channel(id=200, title="News", photo=tl.ChatPhotoEmpty(), date=NOW, broadcast=True, username="news_uz")
OLD_GROUP = tl.Chat(id=7, title="Family", photo=tl.ChatPhotoEmpty(), participants_count=3, date=NOW, version=1)


def msg(mid=1, text="hello", *, out=False, sender=None, chat=None, media=None, reply_to=None, chat_id=5, date=NOW):
    """A Telethon-like message (only the attributes the integration reads)."""
    kinds = dict(photo=None, sticker=None, voice=None, video=None, video_note=None, gif=None, document=None, audio=None)
    if media:
        kinds[media] = object()
    return SimpleNamespace(
        id=mid, message=text, date=date, out=out, sender=sender, sender_id=getattr(sender, "id", None), chat=chat,
        chat_id=chat_id, reply_to=SimpleNamespace(reply_to_msg_id=reply_to) if reply_to else None,
        media=object() if media else None, **kinds,
    )


def dialog(entity, name, *, unread=0, pinned=False, message=None):
    from telethon import utils
    return SimpleNamespace(id=utils.get_peer_id(entity), name=name, entity=entity, unread_count=unread, pinned=pinned,
                           message=message)


class FakeSession:
    def __init__(self, value: str):
        self.value = value

    def save(self) -> str:
        return self.value


class Telegram:
    """Shared state of the fake Telegram account for one test."""

    def __init__(self):
        self.created: list["FakeClient"] = []
        self.fail: dict[str, BaseException] = {}  # method name -> exception to raise (once)
        self.fail_always: dict[str, BaseException] = {}
        self.me = ME
        self.dialogs = [
            dialog(ALI, "Ali Valiev", unread=2, pinned=True, message=msg(10, "salom", sender=ALI)),
            dialog(GROUP, "Shop team", message=msg(11, "", media="photo")),
            dialog(CHANNEL, "News", message=msg(12, "", media=None)),
            dialog(BOT, "ShopBot", message=None),
            dialog(OLD_GROUP, "Family", message=msg(13, "hi all", out=True)),
        ]
        self.messages = [msg(2, "second", sender=ALI, reply_to=1), msg(1, "first", out=True, sender=ME)]
        self.entities = {"@ali_v": ALI, "@news_uz": CHANNEL}
        self.photos: dict[int, bytes | None] = {}
        self.authorized = True
        self.password_required = False
        self.calls: list[tuple] = []

    def raise_for(self, name: str):
        if name in self.fail_always:
            raise self.fail_always[name]
        if name in self.fail:
            raise self.fail.pop(name)

    def count(self, name: str) -> int:
        return sum(1 for c in self.calls if c[0] == name)


class FakeClient:
    def __init__(self, ctl: Telegram, session: str = ""):
        self.ctl = ctl
        self.session = FakeSession(session or f"session-{len(ctl.created) + 1}")
        self._connected = False
        self.disconnected = False
        ctl.created.append(self)

    def _call(self, name, *args, **kwargs):
        self.ctl.calls.append((name, args, kwargs))
        self.ctl.raise_for(name)

    def is_connected(self) -> bool:
        return self._connected

    async def connect(self):
        self._call("connect")
        self._connected = True

    async def disconnect(self):
        self._call("disconnect")
        self._connected = False
        self.disconnected = True

    async def is_user_authorized(self) -> bool:
        self._call("is_user_authorized")
        return self.ctl.authorized

    async def send_code_request(self, phone):
        self._call("send_code_request", phone)
        return SimpleNamespace(phone_code_hash="hash-1")

    async def sign_in(self, phone=None, code=None, phone_code_hash=None, password=None):
        self._call("sign_in", phone=phone, code=code, phone_code_hash=phone_code_hash, password=password)
        if password is None and self.ctl.password_required:
            from telethon import errors
            raise errors.SessionPasswordNeededError(request=None)
        self.session.value = "session-authorized"
        return self.ctl.me

    async def get_me(self):
        self._call("get_me")
        return self.ctl.me

    async def log_out(self):
        self._call("log_out")
        return True

    async def get_dialogs(self, limit=None):
        self._call("get_dialogs", limit=limit)
        return list(self.ctl.dialogs)[:limit]

    async def get_messages(self, entity, limit=None, offset_id=0, search=None):
        self._call("get_messages", entity, limit=limit, offset_id=offset_id, search=search)
        msgs = self.ctl.messages
        if search:
            msgs = [m for m in msgs if search.lower() in (m.message or "").lower()]
        return msgs[:limit]

    async def send_message(self, entity, text, reply_to=None):
        self._call("send_message", entity, text, reply_to=reply_to)
        return msg(99, text, out=True, sender=self.ctl.me, reply_to=reply_to)

    async def send_read_acknowledge(self, entity):
        self._call("send_read_acknowledge", entity)

    async def get_entity(self, key):
        self._call("get_entity", key)
        if key in self.ctl.entities:
            return self.ctl.entities[key]
        raise ValueError(f"Cannot find any entity corresponding to {key!r}")

    async def download_profile_photo(self, entity, file=None, download_big=True):
        self._call("download_profile_photo", entity, file=file, download_big=download_big)
        hook = getattr(self.ctl, "photo_hook", None)
        if hook is not None:
            await hook(entity)
        return self.ctl.photos.get(entity.id)


def reset_guardrails() -> None:
    """Forget in-memory anti-ban state (code limits, send pacing, flood waits) when the module has it."""
    reset = getattr(tg, "_reset_guardrails", None)
    if reset is not None:
        reset()


def plain_session(r: TelegramSession) -> str:
    """The stored StringSession in plaintext (the module may encrypt it at rest)."""
    read = getattr(tg, "_stored_session", None)
    return read(r) if read is not None else r.session


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    def clear():
        tg._clients.clear()
        tg._dialogs.clear()
        tg._saved_sessions.clear()
        tg._photos.clear()
        tg._photo_slots.clear()
        reset_guardrails()

    async def no_sleep(_seconds):
        return None

    # send pacing must not slow the suite down
    if hasattr(tg, "_sleep"):
        monkeypatch.setattr(tg, "_sleep", no_sleep)
    if hasattr(tg, "_jitter"):
        monkeypatch.setattr(tg, "_jitter", lambda: 0.0)
    clear()
    yield
    clear()


@pytest.fixture
def telegram(monkeypatch) -> Telegram:
    ctl = Telegram()
    monkeypatch.setattr(tg, "_new_client", lambda session="": FakeClient(ctl, session))
    return ctl


def store(user_id: int, *, session="session-stored", authorized=True, phone="+998901234567", phone_code_hash=None,
          account=None):
    with SessionLocal() as db:
        db.add(TelegramSession(user_id=user_id, session=session, authorized=authorized, phone=phone,
                               phone_code_hash=phone_code_hash,
                               account=account if account is not None else {"id": 1000, "first_name": "Sardor"}))
        db.commit()


def row(user_id: int) -> TelegramSession | None:
    with SessionLocal() as db:
        return db.scalar(select(TelegramSession).where(TelegramSession.user_id == user_id))


@pytest.fixture
def connected(user, telegram):
    store(user.id)
    return user


async def gather(*coros):
    return await asyncio.gather(*coros)
