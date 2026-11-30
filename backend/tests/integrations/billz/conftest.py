"""Fixtures for the BILLZ tests.

- The 0.5 s server-wide spacing and the 429/5xx backoff sleeps are patched out (sleeps are recorded instead),
  so the whole folder runs in a couple of seconds. `test_throttle.py` checks the spacing itself.
- Module-level state (last call time, per-user locks) is reset per test.
- `connected` inserts a ready connection row with a valid access token.
"""

import asyncio
import types
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.base import UserLocks
from app.integrations.billz import client as bz
from app.integrations.billz.models import BillzConnection

BASE = bz.BASE_URL
SECRET = "billz-secret-key-123"
# BILLZ ids are UUIDs (examples from docs.billz.io).
C1 = "622c8993-9f82-45ae-a69d-63103d8506d5"
S1 = "09737a5c-19ee-4eb2-af02-4bdabf8a15e5"
S2 = "b03661ba-731a-4e50-8f37-d220b89d718e"


@pytest.fixture(autouse=True)
def fast_billz(monkeypatch):
    """No real waiting: record every sleep the client asks for, keep yielding to the loop."""
    sleeps: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds, *a, **k):
        sleeps.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(bz, "asyncio", types.SimpleNamespace(sleep=fake_sleep, Lock=asyncio.Lock))

    # A new httpx client per call loads the CA bundle each time (~0.1 s on Windows); respx never opens a socket,
    # so skip that. The timeout is still required and checked.
    def cheap_client(timeout):
        assert timeout == bz.TIMEOUT
        return httpx.AsyncClient(timeout=timeout, verify=False)

    monkeypatch.setattr(bz, "http_client", cheap_client)
    monkeypatch.setattr(bz, "_MIN_INTERVAL", 0.0)
    monkeypatch.setattr(bz, "_last_call", 0.0)
    monkeypatch.setattr(bz, "_locks", UserLocks())
    return sleeps


def pair(access="acc-1", refresh="ref-1", expires_in=15 * 86400) -> dict:
    return {"access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": expires_in}


def wrapped(data, status=200) -> httpx.Response:
    """BILLZ's `{code, message, error, data}` envelope."""
    return httpx.Response(status, json={"code": status, "message": "success", "error": None, "data": data})


def billz_error(status: int, message: str, error=None) -> httpx.Response:
    return httpx.Response(status, json={"code": status, "message": message, "error": error, "data": None})


def insert_connection(user_id: int, *, access="acc-1", refresh="ref-1", access_in=timedelta(days=10),
                      refresh_in=timedelta(days=20), secret=SECRET, account=None) -> None:
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(BillzConnection(
            user_id=user_id, secret_token=secret, access_token=access, refresh_token=refresh,
            access_expires_at=now + access_in if access_in is not None else None,
            refresh_expires_at=now + refresh_in if refresh_in is not None else None,
            account=account if account is not None else {"company_name": "Shop LLC", "shops_count": 2},
        ))
        db.commit()


def get_row(user_id: int) -> BillzConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(BillzConnection).where(BillzConnection.user_id == user_id))


@pytest.fixture
def connected(user):
    insert_connection(user.id)
    return user
