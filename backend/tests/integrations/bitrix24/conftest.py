"""Fixtures for the Bitrix24 tests: a stored webhook connection, a fake portal, instant backoff."""

import json
import socket

import httpx
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.bitrix24 import client as bx
from app.integrations.bitrix24.models import BitrixConnection
from app.lib import url_guard

PORTAL = "https://acme.bitrix24.ru"
WEBHOOK = f"{PORTAL}/rest/7/secrettoken123/"


def store(user_id: int, url: str = WEBHOOK, account: dict | None = None) -> None:
    with SessionLocal() as db:
        db.add(BitrixConnection(user_id=user_id, webhook_url=url,
                                account=account if account is not None else {"portal": "acme.bitrix24.ru", "user_name": "Ali Valiev", "user_id": "7"}))
        db.commit()


def row(user_id: int) -> BitrixConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(BitrixConnection).where(BitrixConnection.user_id == user_id))


@pytest.fixture(autouse=True)
def _clear_caches():
    bx._dict_cache.clear()
    bx._user_cache.clear()
    yield
    bx._dict_cache.clear()
    bx._user_cache.clear()


# public DNS for the fake portals; anything else is unresolvable unless a test adds it
DNS: dict[str, list[str]] = {"acme.bitrix24.ru": ["93.184.216.34"], "old.bitrix24.ru": ["93.184.216.35"],
                             "crm.example.uz": ["93.184.216.36"]}


@pytest.fixture(autouse=True)
def dns(monkeypatch):
    """Fake resolver behind the SSRF guard. Returns the mapping so a test can point a host elsewhere."""
    mapping = {k: list(v) for k, v in DNS.items()}
    lookups: list[str] = []

    def getaddrinfo(host, port, *args, **kwargs):
        lookups.append(host)
        if host not in mapping:
            raise socket.gaierror("not found")
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
                for ip in mapping[host]]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    url_guard.forget_host()
    mapping["_lookups"] = lookups  # type: ignore[assignment]
    yield mapping
    url_guard.forget_host()


@pytest.fixture
def sleeps(monkeypatch):
    calls: list[float] = []

    async def fake_sleep(seconds):
        calls.append(seconds)

    monkeypatch.setattr(bx.asyncio, "sleep", fake_sleep)
    return calls


@pytest.fixture
def connected(user):
    store(user.id)
    return user


class Portal:
    """A fake Bitrix24 portal behind respx: `portal.on(method, result=...)` / `portal.on(method, response=...)`.

    Every call is recorded in `portal.calls` as (method, json body). Unknown methods fail the test."""

    def __init__(self, respx_mock, base: str = WEBHOOK):
        self.base = base
        self.handlers: dict[str, list] = {}
        self.calls: list[tuple[str, dict]] = []
        respx_mock.post(url__startswith=base).mock(side_effect=self._handle)

    def on(self, method: str, result=None, *, response: httpx.Response | None = None, fn=None, **extra) -> "Portal":
        """Queue answers for a method. The last one repeats."""
        if fn is not None:
            item = fn
        elif response is not None:
            item = response
        else:
            item = httpx.Response(200, json={"result": result, **extra})
        self.handlers.setdefault(method, []).append(item)
        return self

    def methods(self) -> list[str]:
        return [m for m, _ in self.calls]

    def body(self, method: str) -> dict:
        return next(b for m, b in self.calls if m == method)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        method = str(request.url)[len(self.base):].removesuffix(".json")
        body = json.loads(request.content or b"{}")
        self.calls.append((method, body))
        queue = self.handlers.get(method)
        if not queue:
            raise AssertionError(f"unexpected Bitrix24 call {method} {body}")
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if callable(item):
            return item(body)
        # a fresh copy each time: a Response object must not be handed out twice
        return httpx.Response(item.status_code, content=item.content, headers=item.headers)


@pytest.fixture
def portal(respx_mock):
    return Portal(respx_mock)


# httpx builds a fresh SSL context (~200 ms of blocking CPU on Windows) for every AsyncClient, and
# the integration opens one client per call. Tests reuse one context so the folder runs in seconds.
_SSL = httpx.create_ssl_context()


@pytest.fixture(autouse=True)
def _fast_http_client(monkeypatch):
    monkeypatch.setattr(bx, "http_client", lambda timeout: httpx.AsyncClient(timeout=timeout, verify=_SSL))
