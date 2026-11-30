"""Fixtures for the МойСклад tests: a stored connection, provider routes, instant retry sleeps."""

import ssl

import httpx
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.moysklad import client as ms
from app.integrations.moysklad.models import MoySkladConnection

TOKEN = "tok_" + "a1b2c3d4" * 5
ORG_HREF = f"{ms.BASE_URL}/entity/organization/11111111-1111-1111-1111-111111111111"
ACCOUNT = {
    "organization": "OOO Test",
    "login": "admin@test",
    "user_name": "Admin Test",
    "currency": "UZS",
    "organization_href": ORG_HREF,
}
AGENT_ID = "22222222-2222-2222-2222-222222222222"
PRODUCT_ID = "33333333-3333-3333-3333-333333333333"
ORDER_ID = "44444444-4444-4444-4444-444444444444"


def store(user_id: int, token: str = TOKEN, account: dict | None = None) -> None:
    with SessionLocal() as db:
        db.add(MoySkladConnection(user_id=user_id, token=token, account=dict(ACCOUNT if account is None else account)))
        db.commit()


def stored_row(user_id: int) -> MoySkladConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(MoySkladConnection).where(MoySkladConnection.user_id == user_id))


_SSL = ssl.create_default_context()
CLIENT_TIMEOUTS: list[float] = []


@pytest.fixture(autouse=True)
def _fast_http_client(monkeypatch):
    """Same client as app.integrations.base.http_client, but with one shared SSL context: building a new
    context per request costs ~0.5 s on Windows. Records the timeout each client was made with."""
    CLIENT_TIMEOUTS.clear()

    def factory(timeout: float) -> httpx.AsyncClient:
        CLIENT_TIMEOUTS.append(timeout)
        return httpx.AsyncClient(timeout=timeout, verify=_SSL)

    monkeypatch.setattr(ms, "http_client", factory)


@pytest.fixture(autouse=True)
def _clear_semaphores():
    ms._sems.clear()
    yield
    ms._sems.clear()


@pytest.fixture
def sleeps(monkeypatch):
    """Make the 429 back-off instant and record the waits."""
    waits: list[float] = []

    async def fake_sleep(seconds, *a, **k):
        waits.append(seconds)

    monkeypatch.setattr(ms.asyncio, "sleep", fake_sleep)
    return waits


@pytest.fixture
def connected(user):
    store(user.id)
    return user


@pytest.fixture
def ms_route(respx_mock):
    """`ms_route("GET", "entity/counterparty")` matches that API path with any query string."""

    def make(method: str, path: str):
        return respx_mock.route(method=method, host="api.moysklad.ru", path=f"/api/remap/1.2/{path}")

    return make


def ok(json) -> httpx.Response:
    return httpx.Response(200, json=json)


def err(status: int, text: str = "boom", headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, json={"errors": [{"error": text, "code": 1000}]}, headers=headers)
