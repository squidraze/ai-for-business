"""Telegram (full account) hardening: session encryption, FLOOD_WAIT memory, anti-spam send
guardrails and login code limits. Telethon is fully faked: nothing talks to Telegram.

Self-contained (own fixtures, distinct names) so it doesn't depend on the folder's conftest:
- every `_new_client` returns one `HardeningClient`;
- `clock` drives the module's `_now`, `sleeps` records `_sleep`, jitter is 0;
- guardrail state is reset per test and a random SECRETS_ENCRYPTION_KEY is set.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from telethon import errors as tg_errors
from telethon import utils as tg_utils
from telethon.tl import types as tl

from app.config import settings
from app.db import SessionLocal
from app.integrations.errors import IntegrationError, NotConnected
from app.integrations.telegram import client as tg
from app.integrations.telegram.models import TelegramSession
from app.lib import secrets
from app.lib.errors import MESSAGES
from app.lib.secrets import PREFIX, decrypt_secret, encrypt_secret
from tests.conftest import error_code, make_user

SESSION = "1BVtsOFAKE-plain-string-session"
_REAL_NEW_CLIENT = tg._new_client  # captured before the fixtures replace it


def msg(id=1, text="hi", out=False):
    return SimpleNamespace(id=id, message=text, date=datetime(2026, 11, 30, tzinfo=timezone.utc), out=out,
                           sender_id=None, sender=None, chat=None, reply_to=None, media=None)


def person(id=42, name="Ann"):
    return tl.User(id=id, first_name=name)


def group(id=7, title="Shop team"):
    return tl.Chat(id=id, title=title, photo=tl.ChatPhotoEmpty(), participants_count=3, date=None, version=1)


class HardeningClient:
    def __init__(self):
        self.session = SimpleNamespace(save=lambda: self.session_value)
        self.session_value = SESSION
        self.created_with: list[str] = []
        self.history = [msg(1, "hello, do you have it in stock?", out=False)]
        self.sent: list[tuple] = []
        self.calls: list[str] = []
        self.fail: dict[str, Exception] = {}
        self.me = tl.User(id=1, first_name="Me", is_self=True, phone="998901112233")

    def _call(self, name):
        self.calls.append(name)
        if name in self.fail:
            raise self.fail[name]

    async def connect(self):
        self._call("connect")

    def is_connected(self):
        return True

    async def disconnect(self):
        pass

    async def is_user_authorized(self):
        self._call("is_user_authorized")
        return True

    async def send_code_request(self, phone):
        self._call("send_code_request")
        return SimpleNamespace(phone_code_hash="hash-1")

    async def sign_in(self, **kw):
        self._call("sign_in")

    async def get_me(self):
        self._call("get_me")
        return self.me

    async def get_dialogs(self, limit=50):
        self._call("get_dialogs")
        return []

    async def get_messages(self, entity, limit=50, **kw):
        self._call("get_messages")
        return list(self.history)

    async def send_message(self, entity, text, reply_to=None):
        self._call("send_message")
        self.sent.append((entity, text))
        return msg(100 + len(self.sent), text, out=True)

    async def log_out(self):
        self._call("log_out")


class Clock:
    def __init__(self):
        self.t = 100_000.0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


@pytest.fixture(autouse=True)
def key(monkeypatch):
    k = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", k)
    monkeypatch.setattr(secrets, "_cache", None)
    return k


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    client = HardeningClient()

    def new_client(session=""):
        client.created_with.append(session)
        return client

    monkeypatch.setattr(tg, "_new_client", new_client)
    for store in (tg._clients, tg._dialogs, tg._saved_sessions, tg._photos):
        store.clear()
    tg._reset_guardrails()
    yield client
    for store in (tg._clients, tg._dialogs, tg._saved_sessions, tg._photos):
        store.clear()
    tg._reset_guardrails()


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(tg, "_now", c)
    monkeypatch.setattr(tg, "_jitter", lambda: 0.0)
    return c


@pytest.fixture(autouse=True)
def sleeps(monkeypatch, clock):
    recorded: list[float] = []

    async def fake_sleep(seconds):
        recorded.append(seconds)
        clock.advance(seconds)

    monkeypatch.setattr(tg, "_sleep", fake_sleep)
    return recorded


@pytest.fixture
def tg_user(user):
    """`user` with an authorized, encrypted session row."""
    with SessionLocal() as db:
        db.add(TelegramSession(user_id=user.id, session=encrypt_secret(SESSION), authorized=True,
                               account={"id": 1, "first_name": "Me"}))
        db.commit()
    return user


def add_chats(user_id, *entities):
    """Put entities into the dialog cache so numeric chat ids resolve without get_dialogs."""
    cache = tg._dialogs.setdefault(user_id, {})
    for e in entities:
        cache[tg_utils.get_peer_id(e)] = (tg_utils.get_display_name(e), e)


def stored_session(user_id):
    with SessionLocal() as db:
        row = db.query(TelegramSession).filter_by(user_id=user_id).one_or_none()
        return None if row is None else row.session


def rpc(code: int, message: str) -> Exception:
    """The exception Telethon itself raises for this RPC error."""
    return tg_errors.rpc_message_to_error(tl.RpcError(code, message), None)


async def raises_code(coro, code: str) -> IntegrationError:
    with pytest.raises(IntegrationError) as ei:
        await coro
    assert ei.value.code == code, ei.value.code
    return ei.value


# ---------------------------------------------------------------- error codes


NEW_CODES = [
    "telegram_spam_limited", "telegram_account_frozen", "telegram_first_contact_blocked",
    "telegram_send_throttled", "telegram_send_limit_reached", "telegram_duplicate_text_limited",
    "telegram_code_rate_limited", "telegram_rate_limited",
]


def test_new_error_codes_are_registered():
    for code in NEW_CODES:
        assert MESSAGES.get(code, "").strip(), code


def test_title_and_prompt_hint():
    from app.integrations.telegram import integration

    assert integration.id == "telegram"
    assert integration.title == "Telegram (full account)"
    assert "wrote to the user first" in integration.prompt_hint
    assert {t.name for t in integration.tools} >= {"telegram_send_message", "telegram_list_chats"}


def test_real_client_gets_short_flood_sleep_threshold(monkeypatch):
    from telethon import TelegramClient

    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 12345)
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "0123456789abcdef0123456789abcdef")
    client = _REAL_NEW_CLIENT()
    assert isinstance(client, TelegramClient)
    assert client.flood_sleep_threshold == tg.FLOOD_SLEEP_THRESHOLD_SECONDS == 5


def test_error_mapping():
    e = tg._map_error(rpc(400, "PEER_FLOOD"))
    assert (e.status_code, e.code) == (429, "telegram_spam_limited") and "@SpamBot" in e.message
    e = tg._map_error(rpc(420, "FROZEN_METHOD_INVALID"))
    assert (e.status_code, e.code) == (403, "telegram_account_frozen")
    e = tg._map_error(rpc(420, "FLOOD_PREMIUM_WAIT_7"))
    assert (e.status_code, e.code, e.extra["retry_after"]) == (429, "telegram_rate_limited", 7)


def test_multiple_workers_warning(monkeypatch, caplog):
    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    with caplog.at_level("WARNING", logger="integrations.telegram"):
        tg._warn_if_multiple_workers()
    assert "AUTH_KEY_DUPLICATED" in caplog.text


# ---------------------------------------------------------------- session at rest


async def test_login_stores_the_session_encrypted(user, fake):
    await tg.send_code(user.id, "+998 90 111 22 33")
    stored = stored_session(user.id)
    assert stored.startswith(PREFIX) and SESSION not in stored
    assert decrypt_secret(stored) == SESSION

    tg._clients.clear()  # as after a restart: sign_in rebuilds the client from the db
    fake.session_value = SESSION + "-authorized"
    res = await tg.sign_in(user.id, "", "12345")
    assert res["status"] == "ok"
    assert fake.created_with[-1] == SESSION  # decrypted before use
    stored = stored_session(user.id)
    assert stored.startswith(PREFIX) and decrypt_secret(stored) == SESSION + "-authorized"
    assert await tg.is_connected(user.id)


async def test_encrypted_row_is_decrypted_for_the_client(tg_user, fake):
    await tg.list_dialogs(tg_user.id)
    assert fake.created_with == [SESSION]


async def test_legacy_plaintext_row_works_and_gets_encrypted(user, fake):
    with SessionLocal() as db:
        db.add(TelegramSession(user_id=user.id, session=SESSION, authorized=True))
        db.commit()
    await tg.list_dialogs(user.id)
    assert fake.created_with == [SESSION]
    stored = stored_session(user.id)
    assert stored.startswith(PREFIX) and decrypt_secret(stored) == SESSION


async def test_undecryptable_session_means_not_connected(tg_user, fake, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with pytest.raises(NotConnected):
        await tg.list_dialogs(tg_user.id)
    assert stored_session(tg_user.id)  # kept: restoring the right key brings the session back
    assert not await tg.is_connected(tg_user.id)
    assert fake.created_with == []


# ---------------------------------------------------------------- FLOOD_WAIT


async def test_flood_wait_short_circuits_until_it_passes(tg_user, fake, clock):
    fake.fail["get_dialogs"] = rpc(420, "FLOOD_WAIT_120")
    err = await raises_code(tg.list_dialogs(tg_user.id), "telegram_rate_limited")
    assert err.status_code == 429 and err.extra["retry_after"] == 120

    del fake.fail["get_dialogs"]
    fake.calls.clear()
    clock.advance(30)
    err = await raises_code(tg.list_dialogs(tg_user.id), "telegram_rate_limited")
    assert err.extra["retry_after"] == 90
    err = await raises_code(tg.send_message(tg_user.id, "42", "hi"), "telegram_rate_limited")
    err = await raises_code(tg.send_code(tg_user.id, "+998901112233"), "telegram_rate_limited")
    assert fake.calls == []  # Telegram was not contacted at all

    clock.advance(91)
    assert await tg.list_dialogs(tg_user.id) == []
    assert "get_dialogs" in fake.calls


async def test_flood_premium_wait_is_remembered_too(tg_user, fake):
    fake.fail["get_dialogs"] = rpc(420, "FLOOD_PREMIUM_WAIT_40")
    await raises_code(tg.list_dialogs(tg_user.id), "telegram_rate_limited")
    assert tg._flood_until[tg_user.id] > tg._now()


async def test_flood_wait_over_http(tg_user, fake, api):
    from app.auth import create_access_token

    fake.fail["get_dialogs"] = rpc(420, "FLOOD_WAIT_60")
    headers = {"Authorization": f"Bearer {create_access_token(tg_user)}"}
    for _ in range(2):
        r = await api.get("/api/v1/connectors/telegram/dialogs", headers=headers)
        assert r.status_code == 429 and error_code(r) == "telegram_rate_limited"
        assert r.json()["detail"]["retry_after"] == 60
    assert fake.calls.count("get_dialogs") == 1


# ---------------------------------------------------------------- sending


async def test_peer_flood_and_frozen_on_send(tg_user, fake):
    add_chats(tg_user.id, person())
    fake.fail["send_message"] = rpc(400, "PEER_FLOOD")
    err = await raises_code(tg.send_message(tg_user.id, "42", "hello there"), "telegram_spam_limited")
    assert err.status_code == 429
    fake.fail["send_message"] = rpc(420, "FROZEN_METHOD_INVALID")
    err = await raises_code(tg.send_message(tg_user.id, "42", "hello there"), "telegram_account_frozen")
    assert err.status_code == 403


async def test_first_contact_is_blocked(tg_user, fake):
    add_chats(tg_user.id, person())
    fake.history = [msg(1, "my earlier message", out=True)]
    err = await raises_code(tg.send_message(tg_user.id, "42", "Hi!"), "telegram_first_contact_blocked")
    assert err.status_code == 409
    fake.history = []
    await raises_code(tg.send_message(tg_user.id, "42", "Hi!"), "telegram_first_contact_blocked")
    assert fake.sent == []


async def test_reply_to_someone_who_wrote_is_sent(tg_user, fake):
    add_chats(tg_user.id, person())
    fake.history = [msg(2, "ok", out=True), msg(1, "price?", out=False)]
    out = await tg.send_message(tg_user.id, "42", "It is 100 000 sum")
    assert out["chat_id"] == "42" and out["text"] == "It is 100 000 sum"
    assert len(fake.sent) == 1


async def test_groups_and_saved_messages_skip_the_first_contact_check(tg_user, fake):
    add_chats(tg_user.id, group())
    fake.history = []
    await tg.send_message(tg_user.id, "-7", "Team: stock arrived")
    await tg.send_message(tg_user.id, "me", "note to self")
    assert len(fake.sent) == 2
    assert "get_messages" not in fake.calls


async def test_pacing_waits_between_sends(tg_user, fake, sleeps, clock):
    add_chats(tg_user.id, person())
    await tg.send_message(tg_user.id, "42", "first answer")
    await tg.send_message(tg_user.id, "42", "second answer")
    assert sleeps == [tg.SEND_MIN_INTERVAL_SECONDS]
    clock.advance(60)
    await tg.send_message(tg_user.id, "42", "third answer")
    assert sleeps == [tg.SEND_MIN_INTERVAL_SECONDS]  # no wait after a pause


async def test_pacing_refuses_a_long_wait(tg_user, fake, clock):
    add_chats(tg_user.id, person())
    tg._next_send_slot[tg_user.id] = clock() + 25
    err = await raises_code(tg.send_message(tg_user.id, "42", "answer"), "telegram_send_throttled")
    assert err.status_code == 429 and err.extra["retry_after"] == 25
    assert fake.sent == []


async def test_hourly_cap(tg_user, fake, clock):
    add_chats(tg_user.id, person())
    for i in range(tg.SEND_MAX_PER_HOUR):
        await tg.send_message(tg_user.id, "42", f"answer number {i}")
        clock.advance(10)
    err = await raises_code(tg.send_message(tg_user.id, "42", "one more"), "telegram_send_limit_reached")
    assert err.status_code == 429 and 0 < err.extra["retry_after"] <= 3600
    clock.advance(3600)
    await tg.send_message(tg_user.id, "42", "after an hour")


async def test_daily_cap(tg_user, fake, clock):
    from collections import deque

    add_chats(tg_user.id, person())
    # 200 sends spread over the last ~20 hours: under the hourly cap, at the daily one
    now = clock()
    tg._send_times[tg_user.id] = deque(now - 72_000 + i * 360 for i in range(tg.SEND_MAX_PER_DAY))
    err = await raises_code(tg.send_message(tg_user.id, "42", "answer"), "telegram_send_limit_reached")
    assert err.extra["retry_after"] > 3600


async def test_failed_send_does_not_count(tg_user, fake):
    add_chats(tg_user.id, person())
    fake.fail["send_message"] = ConnectionError("down")
    await raises_code(tg.send_message(tg_user.id, "42", "answer"), "telegram_unavailable")
    assert not tg._send_times.get(tg_user.id)
    assert not tg._text_sends.get(tg_user.id)


async def test_same_text_to_many_chats_is_refused(tg_user, fake, clock):
    people = [person(100 + i, f"Client {i}") for i in range(7)]
    add_chats(tg_user.id, *people)
    text = "Big sale today: 50% off everything in our shop!"
    for p in people[:5]:
        await tg.send_message(tg_user.id, str(p.id), text)
        clock.advance(10)
    await tg.send_message(tg_user.id, str(people[0].id), "  BIG sale today:   50% off everything in our shop! ")
    err = await raises_code(tg.send_message(tg_user.id, str(people[5].id), text.upper()),
                            "telegram_duplicate_text_limited")
    assert err.status_code == 429
    # short replies are normal, not a broadcast
    for p in people:
        clock.advance(10)
        await tg.send_message(tg_user.id, str(p.id), "Thank you!")
    # after the window the text can go out again
    clock.advance(3600)
    await tg.send_message(tg_user.id, str(people[6].id), text)


# ---------------------------------------------------------------- login codes


async def test_send_code_rate_limits(user, fake, clock):
    await tg.send_code(user.id, "+998901112233")
    err = await raises_code(tg.send_code(user.id, "+998901112233"), "telegram_code_rate_limited")
    assert err.status_code == 429 and err.extra["retry_after"] == 60

    # the same phone from another account is limited too
    other = make_user()
    await raises_code(tg.send_code(other.id, "+998901112233"), "telegram_code_rate_limited")
    # ...and the same account with another phone
    await raises_code(tg.send_code(user.id, "+998907778899"), "telegram_code_rate_limited")

    for _ in range(tg.CODE_MAX_PER_DAY - 1):
        clock.advance(61)
        await tg.send_code(user.id, "+998901112233")
    clock.advance(61)
    err = await raises_code(tg.send_code(user.id, "+998901112233"), "telegram_code_rate_limited")
    assert err.extra["retry_after"] > 3600
    assert fake.calls.count("send_code_request") == tg.CODE_MAX_PER_DAY

    clock.advance(24 * 3600)
    await tg.send_code(user.id, "+998901112233")
