"""Telegram login (phone -> code -> 2FA password), logout, client cache and error mapping. No real MTProto."""

import asyncio

import pytest
from telethon import TelegramClient, errors

from app.config import settings
from app.integrations.errors import IntegrationError, NotConnected
from app.integrations.telegram import client as tg
from app.integrations.telegram import integration
from app.lib.user_data import _hooks
from tests.conftest import error_code

from .conftest import FakeClient, plain_session, reset_guardrails, row, store

BASE = "/api/v1/connectors/telegram"


# ----------------------------------------------------------------------------- integration object


def test_integration_contract():
    assert integration.id == "telegram" and integration.title.startswith("Telegram")
    for s in (integration.prompt_scope, integration.prompt_actions, integration.prompt_hint, integration.prompt_approval):
        assert s.strip()
    assert all(r.path.startswith(BASE) for r in integration.router.routes)
    assert integration.on_shutdown is tg.shutdown
    assert integration.demo_tool.tool == "telegram_get_me"
    assert integration.demo_approval.tool == "telegram_send_message"
    assert integration.demo_approval.args("") == {"chat": "me", "text": "Hello from forBusiness (fake mode)"}
    assert integration.demo_approval.args("yo") == {"chat": "me", "text": "yo"}
    assert tg._delete_user_data in _hooks


async def test_status(user):
    assert await integration.is_connected(user.id) is False
    assert integration.account_summary(user.id) is None
    store(user.id, authorized=False)
    assert await integration.is_connected(user.id) is False  # a pending login is not a connection
    assert integration.account_summary(user.id) is None


async def test_status_connected(connected):
    assert await integration.status(connected.id) is True
    assert integration.account_summary(connected.id) == {"id": 1000, "first_name": "Sardor"}


# ----------------------------------------------------------------------------- client factory


async def test_not_configured(authed, user):
    # the real factory: TELEGRAM_API_ID is empty in the test env
    assert not settings.TELEGRAM_API_ID
    r = await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    assert r.status_code == 503
    assert error_code(r) == "telegram_not_configured"
    assert row(user.id) is None


def test_real_factory_fails_fast(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_API_ID", "12345")
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "0123456789abcdef0123456789abcdef")
    client = tg._new_client()
    assert isinstance(client, TelegramClient)
    assert client.api_id == 12345
    assert client._timeout == 10
    assert client._connection_retries == 2
    assert client._request_retries == 2
    assert not client.is_connected()  # building it opens nothing


# ----------------------------------------------------------------------------- send code


async def test_send_code(authed, user, telegram):
    r = await authed.post(f"{BASE}/send-code", json={"phone": " +998 90 123 45 67 "})
    assert r.status_code == 200, r.text
    assert r.json() == {"phone_code_hash": "hash-1"}
    assert ("send_code_request", ("+998901234567",), {}) in telegram.calls
    stored = row(user.id)
    assert stored.phone == "+998901234567"
    assert stored.phone_code_hash == "hash-1"
    assert stored.authorized is False and stored.account is None
    assert plain_session(stored) == "session-1"  # persisted right away: survives a restart before sign-in
    assert tg._clients[user.id] is telegram.created[0]


async def test_send_code_requires_phone(authed, telegram):
    r = await authed.post(f"{BASE}/send-code", json={"phone": "   "})
    assert r.status_code == 400
    assert error_code(r) == "telegram_phone_required"
    assert telegram.created == []


@pytest.mark.parametrize("exc, status, code", [
    (errors.FloodWaitError(request=None, capture=42), 429, "telegram_rate_limited"),
    (errors.PhoneNumberInvalidError(request=None), 400, "telegram_invalid_phone"),
    (errors.PhoneNumberBannedError(request=None), 400, "telegram_phone_banned"),
    (errors.ApiIdInvalidError(request=None), 503, "telegram_not_configured"),
    (ConnectionError("no route"), 503, "telegram_unavailable"),
    (asyncio.TimeoutError(), 503, "telegram_unavailable"),
])
async def test_send_code_errors(authed, user, telegram, exc, status, code):
    telegram.fail["send_code_request"] = exc
    r = await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    assert r.status_code == status
    assert error_code(r) == code
    assert telegram.created[0].disconnected  # the half-open client is closed
    assert user.id not in tg._clients
    assert row(user.id) is None


async def test_send_code_flood_wait_has_retry_after(authed, telegram):
    telegram.fail["send_code_request"] = errors.FloodWaitError(request=None, capture=42)
    r = await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    assert r.json()["detail"]["retry_after"] == 42
    assert "42 seconds" in r.json()["detail"]["message"]


async def test_send_code_unknown_error_propagates(user, telegram):
    telegram.fail["send_code_request"] = RuntimeError("bug")
    telegram.fail["disconnect"] = RuntimeError("also broken")
    with pytest.raises(RuntimeError, match="bug"):
        await tg.send_code(user.id, "+998901234567")


async def test_send_code_again_replaces_previous_client(authed, user, telegram):
    await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    first = telegram.created[0]
    reset_guardrails()  # a second code right away is otherwise refused by the code limits
    telegram.fail["disconnect"] = RuntimeError("ignored")
    await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    assert tg._clients[user.id] is telegram.created[1]
    assert ("disconnect", (), {}) in telegram.calls
    assert first is not telegram.created[1]


# ----------------------------------------------------------------------------- sign in / 2FA


async def test_sign_in_without_code_request(authed, telegram):
    r = await authed.post(f"{BASE}/sign-in", json={"phone": "+998901234567", "code": "12345"})
    assert r.status_code == 400
    assert error_code(r) == "telegram_code_not_requested"


async def test_sign_in_ok(authed, user, telegram):
    await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    r = await authed.post(f"{BASE}/sign-in", json={"code": " 12345 "})
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ok", "account": {
        "id": 1000, "first_name": "Sardor", "last_name": "A", "username": "sardor", "phone": "998901234567"}}
    sign_in = next(c for c in telegram.calls if c[0] == "sign_in")
    # phone and hash default to what send-code stored
    assert sign_in[2] == {"phone": "+998901234567", "code": "12345", "phone_code_hash": "hash-1", "password": None}
    stored = row(user.id)
    assert stored.authorized is True and stored.phone_code_hash is None
    assert plain_session(stored) == "session-authorized"
    assert stored.account["username"] == "sardor"
    assert await integration.is_connected(user.id) is True


async def test_sign_in_empty_code(authed, telegram):
    await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    r = await authed.post(f"{BASE}/sign-in", json={"code": "  "})
    assert r.status_code == 400 and error_code(r) == "telegram_code_required"


@pytest.mark.parametrize("exc, code", [
    (errors.PhoneCodeInvalidError(request=None), "telegram_invalid_code"),
    (errors.PhoneCodeEmptyError(request=None), "telegram_invalid_code"),
    (errors.PhoneCodeExpiredError(request=None), "telegram_code_expired"),
    (errors.FloodWaitError(request=None, capture=5), "telegram_rate_limited"),
])
async def test_sign_in_errors(authed, user, telegram, exc, code):
    await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    telegram.fail["sign_in"] = exc
    r = await authed.post(f"{BASE}/sign-in", json={"code": "00000"})
    assert error_code(r) == code
    assert row(user.id).authorized is False


async def test_sign_in_unknown_error_propagates(user, telegram):
    store(user.id, authorized=False, phone_code_hash="h")
    telegram.fail["sign_in"] = RuntimeError("bug")
    with pytest.raises(RuntimeError):
        await tg.sign_in(user.id, "", "1")


async def test_sign_in_after_restart_uses_stored_session(authed, user, telegram):
    store(user.id, session="session-pending", authorized=False, phone_code_hash="hash-x")
    r = await authed.post(f"{BASE}/sign-in", json={"phone": "", "code": "12345", "phone_code_hash": "hash-y"})
    assert r.json()["status"] == "ok"
    assert telegram.created[0].session.value == "session-authorized"
    sign_in = next(c for c in telegram.calls if c[0] == "sign_in")
    assert sign_in[2]["phone_code_hash"] == "hash-y" and sign_in[2]["phone"] == "+998901234567"
    assert not any(c[0] == "is_user_authorized" for c in telegram.calls)  # a pending login isn't checked


async def test_two_factor_flow(authed, user, telegram):
    telegram.password_required = True
    await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    r = await authed.post(f"{BASE}/sign-in", json={"code": "12345"})
    assert r.status_code == 200
    assert r.json() == {"status": "password_required"}
    assert row(user.id).authorized is False

    telegram.fail["sign_in"] = errors.PasswordHashInvalidError(request=None)
    r = await authed.post(f"{BASE}/password", json={"password": "wrong"})
    assert r.status_code == 400 and error_code(r) == "telegram_wrong_password"

    r = await authed.post(f"{BASE}/password", json={"password": "s3cret"})
    assert r.status_code == 200
    assert r.json()["status"] == "ok" and r.json()["account"]["id"] == 1000
    assert telegram.calls[-2][0] == "sign_in" and telegram.calls[-2][2]["password"] == "s3cret"
    assert row(user.id).authorized is True


async def test_password_validation(authed, telegram):
    r = await authed.post(f"{BASE}/password", json={"password": ""})
    assert r.status_code == 400 and error_code(r) == "telegram_password_missing"
    r = await authed.post(f"{BASE}/password", json={"password": "x"})
    assert r.status_code == 400 and error_code(r) == "telegram_code_not_requested"


async def test_password_unknown_error_propagates(user, telegram):
    store(user.id, authorized=False)
    telegram.fail["sign_in"] = RuntimeError("bug")
    with pytest.raises(RuntimeError):
        await tg.check_password(user.id, "x")


async def test_finish_login_revoked_drops_session(authed, user, telegram):
    await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    telegram.fail["get_me"] = errors.AuthKeyUnregisteredError(request=None)
    r = await authed.post(f"{BASE}/sign-in", json={"code": "12345"})
    assert r.status_code == 409 and error_code(r) == "telegram_not_connected"
    assert row(user.id) is None
    assert user.id not in tg._clients


# ----------------------------------------------------------------------------- client cache


async def test_cached_client_reused_and_reconnected(connected, telegram):
    c1 = await tg._get_client(connected.id)
    c1._connected = False  # dropped by the network
    c2 = await tg._get_client(connected.id)
    assert c1 is c2 and c2.is_connected()
    assert len(telegram.created) == 1


async def test_reconnect_failure_is_unavailable(connected, telegram):
    c1 = await tg._get_client(connected.id)
    c1._connected = False
    telegram.fail["connect"] = OSError("network down")
    with pytest.raises(IntegrationError) as e:
        await tg._get_client(connected.id)
    assert e.value.code == "telegram_unavailable"


async def test_first_connect_failure_is_unavailable(authed, connected, telegram):
    telegram.fail["connect"] = ConnectionError("x")
    r = await authed.get(f"{BASE}/me")
    assert r.status_code == 503 and error_code(r) == "telegram_unavailable"
    assert connected.id not in tg._clients


async def test_authorization_check_failure(connected, telegram):
    telegram.fail["is_user_authorized"] = asyncio.TimeoutError()
    with pytest.raises(IntegrationError) as e:
        await tg._get_client(connected.id)
    assert e.value.code == "telegram_unavailable"


async def test_unauthorized_session_is_dropped(authed, connected, telegram):
    telegram.authorized = False  # the user terminated the session from their phone
    r = await authed.get(f"{BASE}/me")
    assert r.status_code == 409 and error_code(r) == "telegram_not_connected"
    assert row(connected.id) is None


async def test_persist_session_handles_broken_session(connected, telegram):
    client = await tg._get_client(connected.id)

    def boom():
        raise RuntimeError("x")

    client.session.save = boom
    tg._persist_session(connected.id, client)  # no exception


# ----------------------------------------------------------------------------- logout & shutdown


async def test_logout(authed, connected, telegram):
    await tg._get_client(connected.id)
    r = await authed.post(f"{BASE}/logout")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert telegram.count("log_out") == 1
    assert row(connected.id) is None and connected.id not in tg._clients


async def test_logout_without_cached_client(connected, telegram):
    await tg.logout(connected.id)
    assert telegram.created[0].session.value == "session-stored"
    assert telegram.count("log_out") == 1
    assert row(connected.id) is None


async def test_logout_failure_still_drops(connected, telegram):
    telegram.fail["log_out"] = ConnectionError("x")
    await tg.logout(connected.id)
    assert row(connected.id) is None


async def test_logout_unauthorized_skips_log_out(connected, telegram):
    telegram.authorized = False
    await tg.logout(connected.id)
    assert telegram.count("log_out") == 0
    assert row(connected.id) is None


async def test_logout_not_connected(authed, telegram):
    r = await authed.post(f"{BASE}/logout")
    assert r.status_code == 200
    assert telegram.created == []


async def test_user_delete_hook_logs_out(connected, telegram):
    await tg._delete_user_data(connected.id)
    assert telegram.count("log_out") == 1
    assert row(connected.id) is None


async def test_shutdown_disconnects_all(connected, telegram, user):
    from tests.conftest import make_user
    other = make_user()
    store(other.id)
    await tg._get_client(connected.id)
    await tg._get_client(other.id)
    await tg.shutdown()
    assert tg._clients == {}
    assert all(c.disconnected for c in telegram.created)
    assert row(connected.id) is not None  # shutdown keeps the sessions


# ----------------------------------------------------------------------------- error mapping


@pytest.mark.parametrize("exc, status, code", [
    (errors.SessionRevokedError(request=None), 409, "telegram_not_connected"),
    (errors.UserDeactivatedError(request=None), 409, "telegram_not_connected"),
    (errors.AuthKeyDuplicatedError(request=None), 409, "telegram_not_connected"),
    (errors.ChatWriteForbiddenError(request=None), 403, "telegram_forbidden"),
    (errors.ChatAdminRequiredError(request=None), 403, "telegram_forbidden"),
    (errors.UserBannedInChannelError(request=None), 403, "telegram_forbidden"),
    (errors.MessageIdInvalidError(request=None), 400, "telegram_invalid_request"),
    (errors.SearchQueryEmptyError(request=None), 400, "telegram_empty_query"),
    (errors.PeerIdInvalidError(request=None), 404, "telegram_chat_not_found"),
    (errors.ChannelPrivateError(request=None), 404, "telegram_chat_not_found"),
    (errors.PhoneNumberUnoccupiedError(request=None), 400, "telegram_invalid_phone"),
    (errors.MessageTooLongError(request=None), 400, "telegram_invalid_request"),
    (errors.RPCError(request=None, message="WEIRD_THING"), 400, "telegram_invalid_request"),
    (OSError("reset"), 503, "telegram_unavailable"),
])
def test_map_error(exc, status, code):
    mapped = tg._map_error(exc)
    assert isinstance(mapped, IntegrationError)
    assert (mapped.status_code, mapped.code) == (status, code)
    assert mapped.status_code != 401


def test_map_error_messages():
    assert str(tg._map_error(errors.MessageTooLongError(request=None))) == "Telegram error: MessageTooLong"
    assert str(tg._map_error(errors.RPCError(request=None, message="WEIRD_THING"))) == "Telegram error: WEIRD_THING"
    already = tg._err(400, "x", "y")
    assert tg._map_error(already) is already
    other = KeyError("x")
    assert tg._map_error(other) is other


async def test_guard_passes_unknown_errors(connected, telegram):
    async def bad():
        raise KeyError("k")

    with pytest.raises(KeyError):
        await tg._guard(connected.id, bad())


async def test_guard_not_connected_drops_row(connected, telegram):
    await tg._get_client(connected.id)

    async def revoked():
        raise errors.AuthKeyUnregisteredError(request=None)

    with pytest.raises(NotConnected):
        await tg._guard(connected.id, revoked())
    assert row(connected.id) is None and connected.id not in tg._clients
    assert telegram.created[0].disconnected


def test_fake_client_is_used(telegram):
    assert isinstance(tg._new_client("s"), FakeClient)
