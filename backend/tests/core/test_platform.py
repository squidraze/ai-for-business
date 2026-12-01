"""realtime.py (Centrifugo, mocked), db.py migrations on an old schema, main.py startup/shutdown."""

import sqlite3
from types import SimpleNamespace

import httpx
import jwt
import pytest
from sqlalchemy import create_engine, text

from app import db as app_db
from app import main, realtime
from app.config import settings

PUBLISH_URL = settings.CENTRIFUGO_API_URL.rstrip("/") + "/publish"


# ---------------------------------------------------------------- realtime


@pytest.fixture
def fresh_client(monkeypatch):
    monkeypatch.setattr(realtime, "_http", None)
    yield
    realtime._http = None


async def test_publish_ok(fresh_client, respx_mock):
    route = respx_mock.post(PUBLISH_URL).mock(return_value=httpx.Response(200, json={"result": {}}))
    assert await realtime.publish("ai:user-1", {"x": 1}) is True
    req = route.calls.last.request
    assert req.headers["X-API-Key"] == settings.CENTRIFUGO_API_KEY
    assert b'"channel":"ai:user-1"' in req.content.replace(b" ", b"")


@pytest.mark.parametrize("response", [
    httpx.Response(500, text="oops"),
    httpx.Response(200, json={"error": {"code": 102, "message": "unknown channel"}}),
])
async def test_publish_failures_return_false(fresh_client, respx_mock, response):
    respx_mock.post(PUBLISH_URL).mock(return_value=response)
    assert await realtime.publish("c", {}) is False


async def test_publish_network_error_returns_false(fresh_client, respx_mock):
    respx_mock.post(PUBLISH_URL).mock(side_effect=httpx.ConnectTimeout("down"))
    assert await realtime.publish("c", {}) is False


def test_client_has_timeout(fresh_client):
    c = realtime._client()
    assert c is realtime._client() and c.timeout.read == 5.0


async def test_connection_token(authed, user):
    r = await authed.get("/api/v1/realtime/connection-token")
    body = r.json()
    assert body["channels"] == [f"ai:user-{user.id}"] and body["url"] == settings.CENTRIFUGO_PUBLIC_URL
    claims = jwt.decode(body["token"], settings.CENTRIFUGO_TOKEN_HMAC_SECRET_KEY, algorithms=["HS256"])
    assert claims["sub"] == str(user.id) and claims["channels"] == body["channels"]
    assert claims["exp"] - claims["iat"] == 24 * 3600


async def test_connection_token_requires_auth(api):
    assert (await api.get("/api/v1/realtime/connection-token")).status_code == 401


# ---------------------------------------------------------------- db migrations


OLD_SCHEMA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY, uuid VARCHAR(36), email VARCHAR(255) UNIQUE, name VARCHAR(255),
    password_hash VARCHAR(255), created_at DATETIME
);
CREATE TABLE ai_conversations (id INTEGER PRIMARY KEY, uuid VARCHAR(36), user_id INTEGER, title VARCHAR(255));
CREATE TABLE ai_messages (id INTEGER PRIMARY KEY, uuid VARCHAR(36), conversation_id INTEGER, role VARCHAR(20), content TEXT);
INSERT INTO users (id, uuid, email, name, password_hash, created_at) VALUES (1, 'u1', 'old@x.io', 'Old', 'h', '2025-01-01 00:00:00');
INSERT INTO ai_conversations (id, uuid, user_id, title) VALUES (1, 'c1', 1, 'old chat');
"""


def _cols(conn, table):
    return {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}


def test_migrate_old_schema_is_idempotent(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(OLD_SCHEMA)
    con.close()
    engine = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(app_db, "engine", engine)

    app_db._migrate()
    app_db._migrate()  # second run must be a no-op, not "duplicate column"

    with engine.connect() as conn:
        assert {"email_verified", "google_sub", "apple_sub", "updated_at"} <= _cols(conn, "users")
        assert "model_note" in _cols(conn, "ai_messages")
        assert "source" in _cols(conn, "ai_conversations")
        row = conn.execute(text("SELECT email_verified, updated_at, created_at FROM users WHERE id = 1")).one()
        assert row[0] == 1  # accounts from before verification count as verified
        assert row[1] == row[2]
        assert conn.execute(text("SELECT source FROM ai_conversations WHERE id = 1")).scalar() == "chat"
        indexes = {r[1] for r in conn.execute(text("PRAGMA index_list(users)"))}
        assert {"ix_users_google_sub", "ix_users_apple_sub"} <= indexes
        conn.execute(text("UPDATE users SET google_sub = 'g' WHERE id = 1"))
        conn.execute(text("INSERT INTO users (id, email, google_sub, email_verified) VALUES (2, 'n@x.io', 'n', 1)"))
        with pytest.raises(Exception):  # the unique index really is unique
            conn.execute(text("INSERT INTO users (id, email, google_sub, email_verified) VALUES (3, 'm@x.io', 'g', 1)"))
    engine.dispose()


def test_create_all_on_current_db_is_idempotent():
    app_db.create_all()
    app_db.create_all()


def test_get_db_closes_session():
    gen = app_db.get_db()
    session = next(gen)
    assert session.execute(text("SELECT 1")).scalar() == 1
    with pytest.raises(StopIteration):
        next(gen)


def test_sqlite_pragmas():
    with app_db.engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert conn.execute(text("PRAGMA journal_mode")).scalar().lower() == "wal"


# ---------------------------------------------------------------- main.py lifecycle


async def test_startup_and_shutdown_survive_a_broken_integration(monkeypatch):
    calls = []

    async def ok_start():
        calls.append("ok_start")

    async def bad(*a):
        raise RuntimeError("integration down")

    async def ok_stop():
        calls.append("ok_stop")

    fakes = [
        SimpleNamespace(id="bad", on_startup=bad, on_shutdown=bad),
        SimpleNamespace(id="ok", on_startup=ok_start, on_shutdown=ok_stop),
        SimpleNamespace(id="none", on_startup=None, on_shutdown=None),
    ]
    monkeypatch.setattr(main, "INTEGRATIONS", fakes)
    monkeypatch.setattr(main.schedules, "start_scheduler", lambda: calls.append("scheduler_start"))

    async def stop_scheduler():
        calls.append("scheduler_stop")

    monkeypatch.setattr(main.schedules, "stop_scheduler", stop_scheduler)
    monkeypatch.setattr(main.runner, "mark_stale_runs", lambda: calls.append("stale"))

    await main._startup()
    assert calls == ["stale", "scheduler_start", "ok_start"]
    assert main.runner.LOOP is not None
    await main._shutdown()
    assert calls[-2:] == ["scheduler_stop", "ok_stop"]


async def test_health_and_cors(api):
    r = await api.get("/health", headers={"Origin": "http://example.com"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert r.headers.get("access-control-allow-origin") == "*"


async def test_504_carries_cors_headers(api, monkeypatch):
    """The timeout middleware sits inside CORS, so the app can read the 504 body."""
    import asyncio

    from app.lib import timeouts

    monkeypatch.setattr(settings, "REQUEST_TIMEOUT_SECONDS", 0.05)

    real_init = timeouts.RequestTimeoutMiddleware.__call__

    async def slow_app(scope, receive, send):
        await asyncio.sleep(5)

    async def patched(self, scope, receive, send):
        if scope.get("path") == "/health":
            self = timeouts.RequestTimeoutMiddleware(slow_app)
        return await real_init(self, scope, receive, send)

    monkeypatch.setattr(timeouts.RequestTimeoutMiddleware, "__call__", patched)
    main.app.middleware_stack = None  # rebuild with the patched class method
    try:
        r = await api.get("/health", headers={"Origin": "http://example.com"})
    finally:
        main.app.middleware_stack = None
    assert r.status_code == 504 and r.json()["detail"]["code"] == "request_timeout"
    assert r.headers.get("access-control-allow-origin") == "*"


def test_empty_smtp_host_and_port_in_env_fall_back_to_defaults(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("SMTP_PORT", "")
    monkeypatch.setenv("SMTP_FROM_NAME", "")
    s = Settings()
    assert s.SMTP_HOST == "smtp.gmail.com" and s.SMTP_PORT == 587 and s.SMTP_FROM_NAME == "forBusiness"
