"""Shared test setup.

- A throwaway SQLite database in a temp DATA_DIR, created once per run.
- Settings are pinned through env vars (they win over the repo .env), so a
  developer's real keys are never used and no test talks to a real provider.
- `api` is an httpx.AsyncClient over the ASGI app (no startup hooks: no
  scheduler, no Telethon). It runs on the same event loop as the tests, which
  matters because integration clients keep module-level asyncio primitives.
- Outgoing HTTP is mocked with respx (`respx_mock` fixture from the respx
  plugin). Any request that isn't mocked fails the test.
"""

import os
import tempfile
import uuid

_DATA_DIR = tempfile.mkdtemp(prefix="forbusiness-tests-")
os.environ.update(
    {
        "DATA_DIR": _DATA_DIR,
        "JWT_SECRET": "test-secret",
        "AI_FAKE": "1",
        "OPENAI_API_KEY": "",
        "OPENAI_BASE_URL": "",
        "GOOGLE_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
        "GOOGLE_CLIENT_SECRET": "test-client-secret",
        "BACKEND_PUBLIC_URL": "http://testserver",
        "TELEGRAM_API_ID": "",
        "TELEGRAM_API_HASH": "",
        "SMTP_USER": "",
        "SMTP_PASSWORD": "",
        "FCM_PROJECT_ID": "",
        "REQUEST_TIMEOUT_SECONDS": "30",
    }
)

import httpx  # noqa: E402
import pytest  # noqa: E402

from app.auth import User, create_access_token  # noqa: E402
from app.db import SessionLocal, create_all  # noqa: E402
from app.main import app  # noqa: E402

create_all()


def make_user(email: str | None = None, verified: bool = True) -> User:
    with SessionLocal() as db:
        user = User(email=email or f"u-{uuid.uuid4().hex[:12]}@test.local", name="Test User", email_verified=verified)
        db.add(user)
        db.commit()
        db.refresh(user)
        return user


@pytest.fixture
def user() -> User:
    """A fresh verified user per test, so tests never share connection rows."""
    return make_user()


@pytest.fixture
def auth_headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user)}"}


@pytest.fixture
async def api():
    """Unauthenticated client over the app. Add `headers=auth_headers` per call."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.fixture
async def authed(api: httpx.AsyncClient, auth_headers: dict[str, str]):
    """`api` with the test user's bearer token already set."""
    api.headers.update(auth_headers)
    yield api


@pytest.fixture(autouse=True)
def _no_real_http(respx_mock):
    """Every test runs inside respx: an unmocked outgoing request raises."""
    yield respx_mock


def error_code(response: httpx.Response) -> str:
    """`detail.code` of an ApiError response (the shape the app always uses)."""
    body = response.json()
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail.get("code", "") if isinstance(detail, dict) else ""
