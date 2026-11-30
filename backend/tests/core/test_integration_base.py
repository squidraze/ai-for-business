"""app/integrations/base.py helpers and the GET /api/v1/connectors summary."""

import asyncio

import httpx
from fastapi import FastAPI

from app.integrations.base import Integration, UserLocks, http_client, summary_router, utcnow
from app.lib.errors import install_error_handlers
from tests.conftest import error_code


def test_utcnow_is_aware():
    assert utcnow().tzinfo is not None


async def test_user_locks_one_per_user():
    locks = UserLocks()
    assert locks(1) is locks(1) and locks(1) is not locks(2)
    assert isinstance(locks(3), asyncio.Lock)


async def test_http_client_requires_timeout():
    async with http_client(7.5) as c:
        assert c.timeout.read == 7.5 and c.timeout.connect == 7.5


async def test_summary_router_reports_each_integration(auth_headers, user):
    async def yes(uid):
        return True

    async def no(uid):
        return False

    integrations = [
        Integration(id="a", title="A", is_connected=yes, account_summary=lambda uid: {"name": f"acc-{uid}"}),
        Integration(id="b", title="B", is_connected=no, account_summary=lambda uid: None),
    ]
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(summary_router(integrations))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/v1/connectors", headers=auth_headers)
        assert r.json() == [
            {"id": "a", "connected": True, "account": {"name": f"acc-{user.id}"}},
            {"id": "b", "connected": False, "account": None},
        ]
        r = await c.get("/api/v1/connectors")
        assert r.status_code == 401 and error_code(r) == "not_authenticated"
    assert await integrations[0].status(user.id) is True
