"""app/lib/timeouts.py: 504 request_timeout after the limit, exemptions, pass-through."""

import asyncio

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from app.config import settings
from app.lib import timeouts
from app.lib.errors import MESSAGES, install_error_handlers
from app.lib.timeouts import EXEMPT_PREFIXES, RequestTimeoutMiddleware, install_request_timeout

LIMIT = 0.05


def _app() -> FastAPI:
    app = FastAPI()
    install_request_timeout(app)
    install_error_handlers(app)
    app.state.cancelled = False

    @app.get("/fast")
    async def fast():
        return {"ok": True}

    @app.get("/slow")
    async def slow():
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            app.state.cancelled = True
            raise
        return {"ok": True}

    @app.get(EXEMPT_PREFIXES[0] + "/upload")
    async def upload():
        await asyncio.sleep(LIMIT * 4)
        return {"uploaded": True}

    @app.get("/stream")
    async def stream():
        async def body():
            yield b"start "
            await asyncio.sleep(LIMIT * 3)
            yield b"end"

        return StreamingResponse(body())

    @app.get("/raises")
    async def raises():
        raise ValueError("boom")

    return app


@pytest.fixture
def app_():
    return _app()


@pytest.fixture
async def client(app_, monkeypatch):
    monkeypatch.setattr(settings, "REQUEST_TIMEOUT_SECONDS", LIMIT)
    transport = httpx.ASGITransport(app=app_, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


async def test_fast_request_passes(client):
    r = await client.get("/fast")
    assert r.status_code == 200 and r.json() == {"ok": True}


async def test_slow_request_gets_504_and_endpoint_is_cancelled(client, app_):
    r = await client.get("/slow")
    assert r.status_code == 504
    assert r.json() == {"detail": {"code": "request_timeout", "message": MESSAGES["request_timeout"], "field": None}}
    assert r.headers["content-type"] == "application/json"
    await asyncio.sleep(0)
    assert app_.state.cancelled is True


async def test_exempt_prefix_is_not_cut(client):
    assert EXEMPT_PREFIXES == ("/api/v1/ai/attachments",)
    r = await client.get(EXEMPT_PREFIXES[0] + "/upload")
    assert r.status_code == 200 and r.json() == {"uploaded": True}


async def test_started_stream_is_left_to_finish(client):
    r = await client.get("/stream")
    assert r.status_code == 200 and r.text == "start end"


async def test_app_exception_still_reaches_error_handler(client):
    r = await client.get("/raises")
    assert r.status_code == 500 and r.json()["detail"]["code"] == "internal_error"


async def test_limit_zero_disables_the_guard(client, monkeypatch):
    monkeypatch.setattr(settings, "REQUEST_TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(timeouts, "EXEMPT_PREFIXES", ())
    task = asyncio.ensure_future(client.get("/slow"))
    await asyncio.sleep(LIMIT * 3)
    assert not task.done()  # no 504: the request is still running
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_non_http_scope_passes_through():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    await RequestTimeoutMiddleware(inner)({"type": "lifespan"}, None, None)
    assert seen == ["lifespan"]


def test_real_app_installs_the_middleware():
    from app.main import app

    assert any(m.cls is RequestTimeoutMiddleware for m in app.user_middleware)
    assert settings.REQUEST_TIMEOUT_SECONDS == 30
