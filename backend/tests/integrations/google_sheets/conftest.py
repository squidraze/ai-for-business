"""Fixtures for the Google Sheets tests: a stored connection row and instant backoff."""

import time

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.google_sheets import client as gs
from app.integrations.google_sheets.models import GoogleSheetsConnection

TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"
DRIVE_FILES = "https://www.googleapis.com/drive/v3/files"
# a spreadsheet id in Google's format (the API boundary accepts only [A-Za-z0-9_-]{20,100})
SID = "1AbCdEfGhIjKlMnOpQrStUvWxYz-0123456789_ab"


def store(user_id: int, *, access_token="at-1", refresh_token="rt-1", expires_in=3600, email="owner@gmail.com"):
    token = {"access_token": access_token, "expires_at": int(time.time()) + expires_in,
             "scope": " ".join(gs.SCOPES), "token_type": "Bearer"}
    if refresh_token:
        token["refresh_token"] = refresh_token
    with SessionLocal() as db:
        db.add(GoogleSheetsConnection(user_id=user_id, token=token, email=email))
        db.commit()


def row(user_id: int) -> GoogleSheetsConnection | None:
    with SessionLocal() as db:
        return db.scalar(select(GoogleSheetsConnection).where(GoogleSheetsConnection.user_id == user_id))


@pytest.fixture
def connected(user):
    """`user` with a valid (not expired) Google Sheets token."""
    store(user.id)
    return user


@pytest.fixture
def sleeps(monkeypatch):
    """Backoff sleeps recorded instead of awaited."""
    calls: list[float] = []

    async def fake_sleep(seconds):
        calls.append(seconds)

    monkeypatch.setattr(gs.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(gs.random, "random", lambda: 0.5)
    return calls



import httpx._transports.default as _transport  # noqa: E402

_real_ssl = _transport.create_ssl_context
_shared_ssl = None


def _fast_create_ssl_context(verify=True, cert=None, trust_env=True):
    """httpx builds a fresh SSL context (~0.2 s on Windows) for every AsyncClient, and the code under test
    opens one per call. All HTTP is mocked by respx, so one shared default context is enough."""
    global _shared_ssl
    if verify is True and cert is None:
        if _shared_ssl is None:
            _shared_ssl = _real_ssl()
        return _shared_ssl
    return _real_ssl(verify=verify, cert=cert, trust_env=trust_env)


@pytest.fixture(autouse=True)
def _fast_ssl(monkeypatch):
    monkeypatch.setattr(_transport, "create_ssl_context", _fast_create_ssl_context)
