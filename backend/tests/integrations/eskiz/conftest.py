"""Fixtures for the Eskiz SMS tests: a stored connection, fresh locks, instant backoff."""

from datetime import datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest

from app.db import SessionLocal
from app.integrations.base import UserLocks, utcnow
from app.integrations.eskiz import client as eskiz
from app.integrations.eskiz.models import EskizConnection

BASE = eskiz.BASE_URL
EMAIL = "owner@shop.uz"
PASSWORD = "s3cret-pass"


def token_body(token: str) -> dict:
    return {"message": "token_generated", "data": {"token": token}}


def form(request: httpx.Request) -> dict[str, str]:
    """A form-encoded request body as a flat dict."""
    return {k: v[0] for k, v in parse_qs(request.content.decode(), keep_blank_values=True).items()}


def bearer(request: httpx.Request) -> str:
    return request.headers.get("Authorization", "")


def make_connection(
    user_id: int,
    token: str | None = "tok-1",
    issued_at: datetime | None = None,
    account: dict | None = None,
) -> None:
    with SessionLocal() as db:
        db.add(
            EskizConnection(
                user_id=user_id,
                email=EMAIL,
                password=PASSWORD,
                token=token,
                token_issued_at=issued_at or utcnow(),
                account=account if account is not None else {"email": EMAIL, "name": "Shop", "balance": 100.0},
            )
        )
        db.commit()


def stored(user_id: int) -> EskizConnection | None:
    return eskiz._row(user_id)


def days_ago(n: float) -> datetime:
    return utcnow() - timedelta(days=n)


@pytest.fixture(autouse=True)
def _fresh_locks(monkeypatch):
    # per-user locks are module level; a new registry per test keeps tests independent
    monkeypatch.setattr(eskiz, "_locks", UserLocks())


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    """Make the 429 backoff instant and record the delays it asked for."""
    calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        calls.append(seconds)

    monkeypatch.setattr(eskiz.asyncio, "sleep", fake_sleep)
    return calls


@pytest.fixture
def connected(user):
    """`user` with an Eskiz connection and a fresh token `tok-1`."""
    make_connection(user.id)
    return user
