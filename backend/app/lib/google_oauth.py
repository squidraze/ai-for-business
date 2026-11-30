"""Google OAuth 2 (web server flow) helpers shared by every Google integration.

Plain OAuth 2 / OpenID endpoints over httpx — no Google client libraries. An
integration keeps its own token table and its own error codes; this module only
talks to Google and raises `GoogleOAuthError` with a `kind` the integration maps
to `<id>_<kind>` (unavailable, auth_failed, invalid_grant, state_expired,
invalid_state, not_configured).

Endpoints are the ones Google publishes in
https://accounts.google.com/.well-known/openid-configuration.
"""

from __future__ import annotations

import html
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import jwt
from fastapi.responses import HTMLResponse

from app.config import settings

log = logging.getLogger("app.google_oauth")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
STATE_TTL = timedelta(minutes=15)
TIMEOUT = 15.0


class GoogleOAuthError(Exception):
    """`kind`: not_configured | unavailable | auth_failed | invalid_grant | state_expired | invalid_state."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


def is_configured() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def require_config() -> None:
    if not is_configured():
        raise GoogleOAuthError(
            "not_configured", "Google OAuth is not configured on the server (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)"
        )


def redirect_uri(path: str) -> str:
    """Absolute callback URL for `path` (e.g. "/api/v1/connectors/google_sheets/callback")."""
    base = (getattr(settings, "BACKEND_PUBLIC_URL", "") or "http://localhost:8000").rstrip("/")
    return f"{base}{path}"


# --------------------------------------------------------------------------- state


def make_state(user_id: int, purpose: str) -> str:
    """A short-lived signed `state` that carries the user id through the browser round trip."""
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": str(user_id), "purpose": purpose, "iat": now, "exp": now + STATE_TTL},
        settings.JWT_SECRET,
        algorithm="HS256",
    )


def read_state(state: str, purpose: str) -> int:
    try:
        payload = jwt.decode(state, settings.JWT_SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as e:
        raise GoogleOAuthError("state_expired", "The sign-in link has expired, start again from the app") from e
    except jwt.PyJWTError as e:
        raise GoogleOAuthError("invalid_state", "Invalid OAuth state") from e
    if payload.get("purpose") != purpose:
        raise GoogleOAuthError("invalid_state", "Invalid OAuth state")
    return int(payload["sub"])


# --------------------------------------------------------------------------- flow


def auth_url(scopes: list[str], redirect: str, state: str) -> str:
    require_config()
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": " ".join(scopes),
        "access_type": "offline",  # we need a refresh_token
        "prompt": "consent",  # ...and Google only re-issues it on a fresh consent
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def granted_scopes(token: dict) -> set[str]:
    return set(str(token.get("scope") or "").split())


def error_text(r: httpx.Response) -> str:
    """Google's error message from a token or API response."""
    try:
        data = r.json()
    except ValueError:
        return r.text[:200] or f"HTTP {r.status_code}"
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return err.get("message") or str(err.get("status") or r.status_code)
    return (data.get("error_description") if isinstance(data, dict) else None) or str(err or r.status_code)


def _token(data: dict) -> dict:
    return {
        "access_token": data.get("access_token"),
        "refresh_token": data.get("refresh_token"),
        "expires_at": int(time.time()) + int(data.get("expires_in") or 3600),
        "scope": data.get("scope"),
        "token_type": data.get("token_type"),
    }


async def _post_token(form: dict) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as http:
            return await http.post(TOKEN_URL, data=form)
    except httpx.HTTPError as e:
        raise GoogleOAuthError("unavailable", "Can't reach Google, try again") from e


async def exchange_code(code: str, redirect: str) -> dict:
    """Authorization code → {access_token, refresh_token, expires_at, scope, token_type}."""
    require_config()
    r = await _post_token({
        "code": code,
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "redirect_uri": redirect,
        "grant_type": "authorization_code",
    })
    if r.status_code != 200:
        log.warning("google token exchange failed: %s %s", r.status_code, r.text[:500])
        raise GoogleOAuthError("auth_failed", f"Google refused the sign-in: {error_text(r)}")
    return _token(r.json())


async def refresh(refresh_token: str) -> dict:
    """A new access token. `invalid_grant` (revoked / expired refresh token) means reconnect."""
    require_config()
    r = await _post_token({
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    })
    if r.status_code in (400, 401):
        log.warning("google refresh rejected: %s %s", r.status_code, r.text[:300])
        raise GoogleOAuthError("invalid_grant", "Google revoked access, connect again")
    if r.status_code != 200:
        raise GoogleOAuthError("unavailable", "Can't reach Google, try again")
    return _token(r.json())


async def revoke(token: str) -> None:
    """Best effort: a failure here must not block disconnecting."""
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            await http.post(REVOKE_URL, data={"token": token})
    except httpx.HTTPError:
        pass


async def userinfo_email(access_token: str) -> str | None:
    """The account email (needs the `openid email` scopes); None if Google doesn't answer."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as http:
            r = await http.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
        return r.json().get("email") if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


# --------------------------------------------------------------------------- callback page


def callback_page(*, ok: bool, title: str, message: str, app_redirect: str, query_key: str) -> HTMLResponse:
    """The page Google redirects the browser to: a short note that bounces back into the app
    (`<app_redirect>?<query_key>=connected|error&message=...`)."""
    target = f"{app_redirect}?{urlencode({query_key: 'connected' if ok else 'error'})}"
    if not ok:
        target += "&" + urlencode({"message": message})
    t = html.escape(target, quote=True)
    js_target = json.dumps(target).replace("<", "\\u003c")
    page = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  body{{font-family:-apple-system,system-ui,sans-serif;margin:0;min-height:100vh;display:flex;align-items:center;
       justify-content:center;background:#f4f4f5;color:#18181b;text-align:center;padding:24px;box-sizing:border-box}}
  @media (prefers-color-scheme:dark){{body{{background:#18181b;color:#fafafa}}}}
  a{{display:inline-block;margin-top:20px;padding:12px 22px;border-radius:12px;background:#1f7bd1;color:#fff;
     text-decoration:none;font-weight:600}}
</style></head>
<body><div>
  <h2>{html.escape(title)}</h2>
  <p>{html.escape(message)}</p>
  <a href="{t}">Return to the app</a>
</div>
<script>setTimeout(function(){{window.location.href={js_target};}},300);</script>
</body></html>"""
    return HTMLResponse(page, status_code=200 if ok else 400)
