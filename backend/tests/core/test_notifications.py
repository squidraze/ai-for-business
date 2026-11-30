"""Push devices, FCM HTTP v1 (mocked with respx), dev mode, fan-out and dead tokens."""

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.notifications import fcm, last_device_timezone, notify_user, service
from app.notifications.models import PushDevice
from tests.conftest import make_user

N = "/api/v1/notifications/devices"
FCM_URL = "https://fcm.googleapis.com/v1/projects/test-proj/messages:send"


def _tok() -> str:
    return "tok-" + uuid.uuid4().hex


def _devices(user_id):
    with SessionLocal() as db:
        return list(db.scalars(select(PushDevice).where(PushDevice.user_id == user_id)))


@pytest.fixture
def fcm_on(monkeypatch):
    monkeypatch.setattr(settings, "FCM_PROJECT_ID", "test-proj")
    monkeypatch.setattr(settings, "FCM_SERVICE_ACCOUNT_FILE", "sa.json")
    monkeypatch.setattr(fcm, "_access_token", lambda: "access-123")


async def test_register_update_and_move_device(authed, user):
    tok = _tok()
    r = await authed.post(N, json={"token": tok, "platform": "android", "locale": "ru-RU", "timezone": "Asia/Tashkent"})
    assert r.status_code == 204
    [d] = _devices(user.id)
    assert d.platform == "android" and d.locale == "ru-RU" and d.timezone == "Asia/Tashkent"
    assert last_device_timezone(user.id) == "Asia/Tashkent"

    # same token again: updated, a bad zone keeps the old one, empty locale -> en
    r = await authed.post(N, json={"token": tok, "platform": "ios", "locale": "  ", "timezone": "Not/AZone"})
    [d] = _devices(user.id)
    assert d.platform == "ios" and d.locale == "en" and d.timezone == "Asia/Tashkent"

    # another account signs in on the device: the token moves
    other = make_user()
    from app.auth import create_access_token

    r = await authed.post(N, json={"token": tok, "platform": "ios"}, headers={"Authorization": f"Bearer {create_access_token(other)}"})
    assert r.status_code == 204
    assert _devices(user.id) == [] and len(_devices(other.id)) == 1


async def test_register_validation_and_auth(authed):
    r = await authed.post(N, json={"token": "x", "platform": "android"}, headers={"Authorization": ""})
    assert r.status_code == 401
    for body in ({"token": "", "platform": "android"}, {"token": "x", "platform": "web"}, {"token": "x" * 4097, "platform": "ios"}):
        assert (await authed.post(N, json=body)).status_code == 422


async def test_delete_device_only_own(authed, user):
    tok = _tok()
    await authed.post(N, json={"token": tok, "platform": "android"})
    other = make_user()
    with SessionLocal() as db:
        db.add(PushDevice(user_id=other.id, token="other-" + tok, platform="ios"))
        db.commit()
    r = await authed.request("DELETE", N, json={"token": "other-" + tok})
    assert r.status_code == 204 and len(_devices(other.id)) == 1
    r = await authed.request("DELETE", N, json={"token": tok})
    assert r.status_code == 204 and _devices(user.id) == []


def test_language():
    assert service.language("ru-RU") == "ru" and service.language("uz_Latn") == "uz"
    assert service.language(None) == "en" and service.language("de") == "en"


def test_build_message_stringifies_data():
    m = fcm.build_message("t", "Title", "Body", {"a": 1, "b": None, "c": "x"}, "schedules")["message"]
    assert m["data"] == {"a": "1", "b": "", "c": "x"}
    assert m["android"] == {"priority": "HIGH", "notification": {"channel_id": "schedules"}}
    assert m["notification"] == {"title": "Title", "body": "Body"}


def test_configured(monkeypatch):
    assert fcm.configured() is False
    monkeypatch.setattr(settings, "FCM_PROJECT_ID", "p")
    monkeypatch.setattr(settings, "FCM_SERVICE_ACCOUNT_FILE", "f.json")
    assert fcm.configured() is True
    assert settings.fcm_service_account_path.name == "f.json" and settings.fcm_service_account_path.is_absolute()


async def test_send_ok(fcm_on, respx_mock):
    route = respx_mock.post(FCM_URL).mock(return_value=httpx.Response(200, json={"name": "m/1"}))
    assert await fcm.send("tok", "T", "B", {"k": 1}, "default") == "ok"
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer access-123"
    assert b'"token":"tok"' in req.content.replace(b" ", b"")


@pytest.mark.parametrize("status, body, expected", [
    (404, {"error": {"status": "NOT_FOUND"}}, "dead_token"),
    (400, {"error": {"status": "INVALID_ARGUMENT"}}, "dead_token"),
    (400, {"error": {"status": "X", "details": [{"errorCode": "UNREGISTERED"}]}}, "dead_token"),
    (500, {"error": {"status": "INTERNAL"}}, "error"),
    (503, None, "error"),
])
async def test_send_errors(fcm_on, respx_mock, status, body, expected):
    resp = httpx.Response(status, json=body) if body is not None else httpx.Response(status, text="<html>")
    respx_mock.post(FCM_URL).mock(return_value=resp)
    assert await fcm.send("tok", "T", "B", {}, "default") == expected


async def test_send_timeout_and_token_failure(fcm_on, respx_mock, monkeypatch):
    respx_mock.post(FCM_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    assert await fcm.send("tok", "T", "B", {}, "default") == "error"

    def no_creds():
        raise FileNotFoundError("sa.json")

    monkeypatch.setattr(fcm, "_access_token", no_creds)
    assert await fcm.send("tok", "T", "B", {}, "default") == "error"


def test_error_code_parsing():
    assert fcm._error_code(httpx.Response(400, text="nope")) == "HTTP_400"
    assert fcm._error_code(httpx.Response(400, json={})) == "HTTP_400"


def test_access_token_caches_credentials(monkeypatch):
    class Creds:
        def __init__(self):
            self.valid = False
            self.token = None
            self.refreshes = 0

        def refresh(self, request):
            self.refreshes += 1
            self.valid, self.token = True, "fresh"

    made = []

    def from_file(path, scopes):
        assert scopes == [fcm.SCOPE]
        made.append(Creds())
        return made[-1]

    from google.oauth2 import service_account

    monkeypatch.setattr(service_account.Credentials, "from_service_account_file", from_file)
    monkeypatch.setattr(fcm, "_creds", None)
    assert fcm._access_token() == "fresh"
    assert fcm._access_token() == "fresh"
    assert len(made) == 1 and made[0].refreshes == 1
    monkeypatch.setattr(fcm, "_creds", None)


async def _drain():
    for _ in range(20):
        if not service._BACKGROUND:
            return
        await asyncio.sleep(0.01)


async def test_notify_user_dev_mode_logs(user, caplog):
    with SessionLocal() as db:
        db.add(PushDevice(user_id=user.id, token=_tok(), platform="android", locale="uz"))
        db.commit()
    notify_user(user.id, lambda lang: ("T-" + lang, "B"), {"x": 1})
    await _drain()
    assert "[dev push]" in caplog.text and "T-uz" in caplog.text


async def test_notify_user_fans_out_and_drops_dead_tokens(user, fcm_on, respx_mock):
    good, dead = _tok(), _tok()
    with SessionLocal() as db:
        db.add_all([
            PushDevice(user_id=user.id, token=good, platform="android", locale="ru"),
            PushDevice(user_id=user.id, token=dead, platform="ios", locale="en"),
        ])
        db.commit()

    def respond(request):
        return httpx.Response(200) if good.encode() in request.content else httpx.Response(404, json={"error": {"status": "NOT_FOUND"}})

    route = respx_mock.post(FCM_URL).mock(side_effect=respond)
    titles = []

    def texts(lang):
        titles.append(lang)
        return ("T", "B")

    notify_user(user.id, texts, {"type": "t"}, channel_id="schedules")
    await _drain()
    assert route.call_count == 2 and sorted(titles) == ["en", "ru"]
    assert [d.token for d in _devices(user.id)] == [good]


async def test_notify_user_failure_is_swallowed(user, monkeypatch, caplog):
    def broken(lang):
        raise RuntimeError("texts broke")

    notify_user(user.id, broken, {})
    await _drain()
    assert "push to user" in caplog.text


def test_notify_user_outside_loop_is_dropped(caplog):
    notify_user(1, lambda lang: ("a", "b"), {})
    assert "outside the event loop" in caplog.text


def test_delete_user_devices(user):
    with SessionLocal() as db:
        db.add(PushDevice(user_id=user.id, token=_tok(), platform="android"))
        db.commit()
    service.delete_user_devices(user.id)
    assert _devices(user.id) == []
