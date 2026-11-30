"""Fixtures for the Gmail tests: stored credentials, Gmail API message builders."""

import base64
import time

import httpx
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.gmail import client as gm
from app.integrations.gmail.models import GmailCredential

TOKEN_URL = gm.TOKEN_URL
REVOKE_URL = gm.REVOKE_URL
HOST = "gmail.googleapis.com"
PREFIX = "/gmail/v1/users/me"


def store(user_id: int, *, access_token="at-1", refresh_token="rt-1", expires_in=3600, email="owner@gmail.com"):
    token = {"access_token": access_token, "expires_at": int(time.time()) + expires_in, "token_type": "Bearer"}
    if refresh_token:
        token["refresh_token"] = refresh_token
    with SessionLocal() as db:
        db.add(GmailCredential(user_id=user_id, token=token, email=email))
        db.commit()


def row(user_id: int) -> GmailCredential | None:
    with SessionLocal() as db:
        return db.scalar(select(GmailCredential).where(GmailCredential.user_id == user_id))


def b64(data: str | bytes, encoding: str = "utf-8") -> str:
    raw = data if isinstance(data, bytes) else data.encode(encoding)
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def headers(**h) -> list[dict]:
    return [{"name": k.replace("_", "-"), "value": v} for k, v in h.items()]


def part(mime: str, text: str | bytes = "", *, charset: str | None = None, filename: str = "", encoding="utf-8") -> dict:
    ct = mime + (f'; charset="{charset}"' if charset else "")
    p = {"mimeType": mime, "filename": filename, "headers": [{"name": "Content-Type", "value": ct}],
         "body": {"size": len(text)}}
    if text:
        p["body"]["data"] = b64(text, encoding)
    if filename:
        p["body"] = {"attachmentId": "att-1", "size": 1234}
    return p


def message(mid: str, *, subject="Hello", sender="Bob <bob@example.com>", to="owner@gmail.com", labels=("INBOX",),
            payload: dict | None = None, snippet="hi &amp; bye", internal_date="1764489600000", **extra_headers) -> dict:
    hdrs = headers(Subject=subject, From=sender, To=to, **extra_headers)
    p = payload or part("text/plain", "plain body")
    p = {**p, "headers": hdrs + (p.get("headers") or [])}
    return {"id": mid, "threadId": "a1", "labelIds": list(labels), "snippet": snippet, "internalDate": internal_date,
            "payload": p}


@pytest.fixture
def connected(user):
    store(user.id)
    return user


@pytest.fixture
def gmail_api(respx_mock):
    """Route helper: gmail_api(method, path_suffix) -> respx route (query ignored)."""

    def route(method: str, suffix: str):
        return respx_mock.route(method=method, host=HOST, path=f"{PREFIX}{suffix}")

    return route


# httpx builds a fresh SSL context (~200 ms of blocking CPU on Windows) for every AsyncClient, and
# the integration opens one client per call. Tests reuse one context so the folder runs in seconds.
_SSL = httpx.create_ssl_context()


@pytest.fixture(autouse=True)
def _fast_http_client(monkeypatch):
    monkeypatch.setattr(gm, "http_client", lambda timeout: httpx.AsyncClient(timeout=timeout, verify=_SSL))
