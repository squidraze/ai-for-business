"""Fixtures for the RetailCRM tests: fake DNS, clean module caches, instant retries, a connected user."""

import socket

import pytest

from app.db import SessionLocal
from app.integrations.retailcrm import client as crm
from app.integrations.retailcrm.models import RetailcrmConnection
from app.lib import url_guard

HOST = "shop.retailcrm.ru"
BASE = f"https://{HOST}"
KEY = "testApiKey1234567890abcdefXYZ12"  # RetailCRM keys: letters and digits


class FakeDNS:
    """Replaces socket.getaddrinfo (what loop.getaddrinfo calls in the executor). No real DNS in tests."""

    def __init__(self) -> None:
        self.table: dict[str, list[str] | Exception] = {}
        self.calls: list[str] = []
        self.default = ["93.184.216.34"]  # a public address

    def __call__(self, host, port, family=0, type=0, proto=0, flags=0):
        self.calls.append(host)
        value = self.table.get(host, self.default)
        if isinstance(value, Exception):
            raise value
        out = []
        for ip in value:
            fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
            sockaddr = (ip, port, 0, 0) if fam == socket.AF_INET6 else (ip, port)
            out.append((fam, socket.SOCK_STREAM, 6, "", sockaddr))
        return out


@pytest.fixture(autouse=True)
def dns(monkeypatch) -> FakeDNS:
    fake = FakeDNS()
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    return fake


@pytest.fixture(autouse=True)
def _clean_caches(monkeypatch):
    url_guard.forget_host()  # the shared SSRF guard's DNS verdict cache
    crm._status_cache.clear()
    crm._limiters.clear()
    yield
    url_guard.forget_host()
    crm._status_cache.clear()
    crm._limiters.clear()


@pytest.fixture(autouse=True)
def sleeps(monkeypatch) -> list[float]:
    """asyncio.sleep in the client returns at once and records the delays (retry backoff)."""
    recorded: list[float] = []

    async def fake_sleep(delay, *args, **kwargs):
        recorded.append(delay)

    monkeypatch.setattr(crm.asyncio, "sleep", fake_sleep)
    # Without real sleeping the limiter's wait loop could spin, so give tests a generous rate.
    monkeypatch.setattr(crm, "_limiter", lambda host: crm._limiters.setdefault(host, crm._HostLimiter(rate=10_000)))
    return recorded


def connect_row(user_id: int, sites: list[str] | None = None, base: str = BASE, key: str = KEY) -> None:
    with SessionLocal() as db:
        db.add(RetailcrmConnection(user_id=user_id, base_url=base, api_key=key,
                                   account={"host": base.removeprefix("https://"), "sites": sites or [],
                                            "scopes": ["order_read"]}))
        db.commit()


@pytest.fixture
def connected(user):
    connect_row(user.id, sites=["main"])
    return user
