"""/api/v1/auth: email + password with codes, JWT, Google / Apple sign-in, account deletion."""

import smtplib
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select, update

from app.auth import apple, emails, google, mailer, security
from app.auth.models import EmailCode, User
from app.config import settings
from app.db import SessionLocal
from app.lib.errors import ApiError
from tests.conftest import error_code, make_user

A = "/api/v1/auth"
PASSWORD = "secret123"


@pytest.fixture(autouse=True)
def fast_hash(monkeypatch):
    monkeypatch.setattr(security, "_ITER", 1000)


@pytest.fixture
def mail(monkeypatch) -> list[dict]:
    """Capture codes the service sends instead of logging them."""
    sent: list[dict] = []

    def fake_send(to, purpose, code, lang="en"):
        sent.append({"to": to, "purpose": purpose, "code": code, "lang": lang})

    monkeypatch.setattr(mailer, "send_code_email", fake_send)
    return sent


def _email() -> str:
    import uuid

    return f"a-{uuid.uuid4().hex[:10]}@example.com"


def _age_codes(email: str, seconds: int) -> None:
    """Move the user's codes into the past (cooldown / expiry) without waiting."""
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        delta = timedelta(seconds=seconds)
        for row in db.scalars(select(EmailCode).where(EmailCode.user_id == uid)):
            row.created_at = row.created_at - delta
            row.expires_at = row.expires_at - delta
        db.commit()


async def _register(api, mail, email=None, lang=None):
    email = email or _email()
    headers = {"Accept-Language": lang} if lang else {}
    r = await api.post(f"{A}/register", json={"email": f"  {email.upper()} ", "password": PASSWORD, "name": " Ann "}, headers=headers)
    assert r.status_code == 201, r.text
    return email, r.json()


# ---------------------------------------------------------------- register / verify / login


async def test_register_verify_login(api, mail):
    email, body = await _register(api, mail, lang="ru-RU,ru;q=0.9")
    assert body == {"email": email, "resend_in": settings.EMAIL_CODE_RESEND_SECONDS, "expires_in": settings.EMAIL_CODE_TTL_MINUTES * 60}
    assert mail[-1]["to"] == email and mail[-1]["purpose"] == "verify" and mail[-1]["lang"] == "ru"

    r = await api.post(f"{A}/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 403 and error_code(r) == "email_not_verified"
    assert r.json()["detail"]["email"] == email and r.json()["detail"]["resend_in"] > 0

    r = await api.post(f"{A}/verify-email", json={"email": email, "code": mail[-1]["code"]})
    assert r.status_code == 200
    tok = r.json()["access_token"]
    assert r.json()["user"]["email_verified"] is True and r.json()["user"]["name"] == "Ann"
    assert r.json()["user"]["providers"] == ["password"] and r.json()["user"]["has_password"] is True

    me = await api.get(f"{A}/me", headers={"Authorization": f"Bearer {tok}"})
    assert me.status_code == 200 and me.json()["email"] == email

    r = await api.post(f"{A}/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200 and r.json()["token_type"] == "bearer"
    r = await api.post(f"{A}/verify-email", json={"email": email, "code": "000000"})
    assert r.status_code == 409 and error_code(r) == "already_verified"


async def test_login_wrong_password_or_unknown_email(api, mail):
    email, _ = await _register(api, mail)
    for body in ({"email": email, "password": "wrong-pass1"}, {"email": _email(), "password": PASSWORD}):
        r = await api.post(f"{A}/login", json=body)
        assert r.status_code == 401 and error_code(r) == "invalid_credentials"


async def test_social_only_account_cannot_password_login(api):
    u = make_user(email=_email())
    r = await api.post(f"{A}/login", json={"email": u.email, "password": PASSWORD})
    assert r.status_code == 401 and error_code(r) == "invalid_credentials"


async def test_register_taken_email(api, mail):
    user = make_user(email=_email())
    r = await api.post(f"{A}/register", json={"email": user.email, "password": PASSWORD, "name": "X"})
    assert r.status_code == 409 and error_code(r) == "email_taken" and r.json()["detail"]["field"] == "email"


async def test_register_again_while_unverified_respects_cooldown(api, mail):
    email, _ = await _register(api, mail)
    r = await api.post(f"{A}/register", json={"email": email, "password": "another123", "name": "Bo"})
    assert r.status_code == 201 and len(mail) == 1  # cooldown: no second email
    assert 0 < r.json()["resend_in"] <= settings.EMAIL_CODE_RESEND_SECONDS and r.json()["expires_in"] > 0
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email))
        assert u.name == "Bo" and security.verify_password("another123", u.password_hash)
    _age_codes(email, settings.EMAIL_CODE_RESEND_SECONDS + 1)
    r = await api.post(f"{A}/register", json={"email": email, "password": "another123", "name": "Bo"})
    assert len(mail) == 2


@pytest.mark.parametrize("body, fields", [
    ({}, {"email": "required", "password": "required", "name": "required"}),
    ({"email": "x@y.z", "password": "abcdefgh", "name": "a"}, {"password": "password_needs_digit"}),
    ({"email": "x@y.z", "password": "12345678", "name": "a"}, {"password": "password_needs_letter"}),
    ({"email": "x@y.z", "password": " abc12345", "name": "a"}, {"password": "password_whitespace"}),
    ({"email": "x@y.z", "password": "a1" * 65, "name": "a"}, {"password": "password_too_long"}),
    ({"email": "x@y.z", "password": "a1234567", "name": "n" * 101}, {"name": "name_too_long"}),
    ({"email": 5, "password": None, "name": "a"}, {"email": "invalid", "password": "required"}),
    ({"email": "e" * 250 + "@y.z", "password": "a1234567", "name": "a"}, {"email": "invalid_email"}),
    ({"email": "ab1234567@x.io", "password": "AB1234567@x.io", "name": "a"}, {"password": "password_equals_email"}),
])
async def test_register_validation(api, body, fields):
    r = await api.post(f"{A}/register", json=body)
    assert r.status_code == 422 and r.json()["detail"]["fields"] == fields


async def test_verify_code_errors_and_attempts(api, mail, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_CODE_MAX_ATTEMPTS", 3)
    email, _ = await _register(api, mail)
    good = mail[-1]["code"]
    bad = "000000" if good != "000000" else "111111"

    r = await api.post(f"{A}/verify-email", json={"email": email, "code": "12ab"})
    assert r.status_code == 422 and r.json()["detail"]["fields"] == {"code": "invalid_code_format"}

    r = await api.post(f"{A}/verify-email", json={"email": email, "code": bad})
    assert r.status_code == 400 and error_code(r) == "invalid_code" and r.json()["detail"]["attempts_left"] == 2
    r = await api.post(f"{A}/verify-email", json={"email": email, "code": bad})
    assert r.json()["detail"]["attempts_left"] == 1
    r = await api.post(f"{A}/verify-email", json={"email": email, "code": bad})
    assert r.status_code == 429 and error_code(r) == "too_many_attempts"
    # even the right code is refused now
    r = await api.post(f"{A}/verify-email", json={"email": email, "code": good})
    assert r.status_code == 429 and error_code(r) == "too_many_attempts"

    r = await api.post(f"{A}/verify-email", json={"email": _email(), "code": good})
    assert r.status_code == 400 and error_code(r) == "invalid_code"


async def test_expired_code(api, mail):
    email, _ = await _register(api, mail)
    _age_codes(email, settings.EMAIL_CODE_TTL_MINUTES * 60 + 5)
    r = await api.post(f"{A}/verify-email", json={"email": email, "code": mail[-1]["code"]})
    assert r.status_code == 400 and error_code(r) == "code_expired"


async def test_used_code_cannot_be_reused(api, mail):
    email, _ = await _register(api, mail)
    code = mail[-1]["code"]
    assert (await api.post(f"{A}/verify-email", json={"email": email, "code": code})).status_code == 200
    with SessionLocal() as db:  # pretend the account were unverified again
        db.execute(update(User).where(User.email == email).values(email_verified=False))
        db.commit()
    r = await api.post(f"{A}/verify-email", json={"email": email, "code": code})
    assert r.status_code == 400 and error_code(r) == "code_expired"


async def test_resend_code(api, mail):
    email, _ = await _register(api, mail)
    r = await api.post(f"{A}/resend-code", json={"email": email, "purpose": "verify"})
    assert r.status_code == 429 and error_code(r) == "resend_cooldown" and r.json()["detail"]["retry_after"] > 0
    _age_codes(email, settings.EMAIL_CODE_RESEND_SECONDS + 1)
    old = mail[-1]["code"]
    r = await api.post(f"{A}/resend-code", json={"email": email, "purpose": "verify"})
    assert r.status_code == 200 and len(mail) == 2
    # the older code no longer works
    if old != mail[-1]["code"]:
        r = await api.post(f"{A}/verify-email", json={"email": email, "code": old})
        assert error_code(r) == "invalid_code"
    # unknown email: same answer, nothing sent (no account enumeration)
    r = await api.post(f"{A}/resend-code", json={"email": _email(), "purpose": "verify"})
    assert r.status_code == 200 and len(mail) == 2
    r = await api.post(f"{A}/resend-code", json={"email": email, "purpose": "other"})
    assert r.status_code == 422


async def test_failed_email_does_not_hold_cooldown(api, monkeypatch):
    def fail(*a, **k):
        raise ApiError(502, "email_send_failed")

    monkeypatch.setattr(mailer, "send_code_email", fail)
    email = _email()
    r = await api.post(f"{A}/register", json={"email": email, "password": PASSWORD, "name": "A"})
    assert r.status_code == 502 and error_code(r) == "email_send_failed"
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        assert db.scalar(select(EmailCode).where(EmailCode.user_id == uid)) is None
    # login of the unverified account still answers 403 even if the code can't be sent
    r = await api.post(f"{A}/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 403 and r.json()["detail"]["resend_in"] == 0


async def test_forgot_and_reset_password(api, mail):
    email, _ = await _register(api, mail)
    r = await api.post(f"{A}/password/forgot", json={"email": email})
    assert r.status_code == 200 and mail[-1]["purpose"] == "reset"
    code = mail[-1]["code"]
    r = await api.post(f"{A}/password/forgot", json={"email": email})  # cooldown: silent
    assert r.status_code == 200 and len([m for m in mail if m["purpose"] == "reset"]) == 1
    r = await api.post(f"{A}/password/forgot", json={"email": _email()})
    assert r.status_code == 200

    r = await api.post(f"{A}/password/reset", json={"email": email, "code": code, "password": "newpass99"})
    assert r.status_code == 200 and r.json()["user"]["email_verified"] is True  # proved the inbox
    assert (await api.post(f"{A}/login", json={"email": email, "password": PASSWORD})).status_code == 401
    assert (await api.post(f"{A}/login", json={"email": email, "password": "newpass99"})).status_code == 200
    r = await api.post(f"{A}/password/reset", json={"email": _email(), "code": code, "password": "newpass99"})
    assert error_code(r) == "invalid_code"


# ---------------------------------------------------------------- JWT / get_current_user


async def test_missing_and_bad_tokens(api, user):
    r = await api.get(f"{A}/me")
    assert r.status_code == 401 and error_code(r) == "not_authenticated"
    for header in ("Bearer garbage", "Bearer " + jwt.encode({"sub": str(user.id)}, "other-secret", algorithm="HS256")):
        r = await api.get(f"{A}/me", headers={"Authorization": header})
        assert r.status_code == 401 and error_code(r) == "invalid_token"
    no_sub = jwt.encode({"x": 1}, settings.JWT_SECRET, algorithm="HS256")
    r = await api.get(f"{A}/me", headers={"Authorization": f"Bearer {no_sub}"})
    assert error_code(r) == "invalid_token"
    ghost = jwt.encode({"sub": "99999999"}, settings.JWT_SECRET, algorithm="HS256")
    r = await api.get(f"{A}/me", headers={"Authorization": f"Bearer {ghost}"})
    assert r.status_code == 401 and error_code(r) == "invalid_token"


async def test_expired_token(api, user):
    past = datetime.now(timezone.utc) - timedelta(days=1)
    tok = jwt.encode({"sub": str(user.id), "iat": past - timedelta(days=30), "exp": past}, settings.JWT_SECRET, algorithm="HS256")
    r = await api.get(f"{A}/me", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 401 and error_code(r) == "invalid_token"


async def test_token_ttl_and_query_param(api, user):
    tok = security.create_access_token(user)
    claims = jwt.decode(tok, settings.JWT_SECRET, algorithms=["HS256"])
    assert claims["sub"] == str(user.id) and claims["uuid"] == user.uuid
    assert claims["exp"] - claims["iat"] == settings.JWT_TTL_DAYS * 86400
    r = await api.get(f"{A}/me?access_token={tok}")
    assert r.status_code == 200


async def test_unverified_user_is_403(api):
    u = make_user(verified=False)
    r = await api.get(f"{A}/me", headers={"Authorization": f"Bearer {security.create_access_token(u)}"})
    assert r.status_code == 403 and error_code(r) == "email_not_verified" and r.json()["detail"]["email"] == u.email


async def test_me_context(authed, user):
    r = await authed.get(f"{A}/me/context")
    assert r.json()["user"]["id"] == user.id and r.json()["memberships"][0]["company_id"] == "1"


def test_password_hash_roundtrip():
    h = security.hash_password("pw1")
    assert h.startswith("pbkdf2$") and security.verify_password("pw1", h)
    assert not security.verify_password("pw2", h)
    assert not security.verify_password("pw1", "") and not security.verify_password("pw1", "garbage")
    assert len(security.generate_code()) == 6 and security.generate_code().isdigit()


# ---------------------------------------------------------------- Google


@pytest.fixture
def google_claims(monkeypatch):
    holder = {"claims": None, "exc": None}

    def fake_verify(token, request, audience=None, clock_skew_in_seconds=0):
        if holder["exc"]:
            raise holder["exc"]
        return holder["claims"]

    monkeypatch.setattr(google.google.oauth2.id_token, "verify_oauth2_token", fake_verify)
    return holder


def _gclaims(**kw):
    base = {"aud": settings.GOOGLE_CLIENT_ID, "iss": "https://accounts.google.com", "sub": "g-" + _email(),
            "email": _email(), "email_verified": True, "name": "G User"}
    base.update(kw)
    return base


async def test_google_new_user_then_same_sub(api, google_claims):
    google_claims["claims"] = c = _gclaims(email="  NEW@Example.com".replace("NEW", _email().split("@")[0]))
    r = await api.post(f"{A}/google", json={"id_token": "tok"})
    assert r.status_code == 200
    u = r.json()["user"]
    assert u["providers"] == ["google"] and u["has_password"] is False and u["name"] == "G User"
    assert u["email"] == c["email"].strip().lower()
    r2 = await api.post(f"{A}/google", json={"id_token": "tok"})
    assert r2.json()["user"]["id"] == u["id"]


async def test_google_links_existing_unverified_account_and_drops_password(api, mail, google_claims):
    email, _ = await _register(api, mail)
    google_claims["claims"] = _gclaims(email=email, name="")
    r = await api.post(f"{A}/google", json={"id_token": "tok"})
    u = r.json()["user"]
    assert u["email_verified"] is True and u["providers"] == ["google"]  # the squatter's password is gone


async def test_google_links_verified_account_keeps_password(api, mail, google_claims):
    email, _ = await _register(api, mail)
    await api.post(f"{A}/verify-email", json={"email": email, "code": mail[-1]["code"]})
    google_claims["claims"] = _gclaims(email=email)
    u = (await api.post(f"{A}/google", json={"id_token": "tok"})).json()["user"]
    assert u["providers"] == ["password", "google"]


async def test_google_errors(api, google_claims, monkeypatch):
    import google.auth.exceptions as gexc

    google_claims["claims"] = _gclaims(email_verified=False)
    r = await api.post(f"{A}/google", json={"id_token": "tok"})
    assert r.status_code == 400 and error_code(r) == "google_email_unverified"

    for bad in (_gclaims(aud="someone-else"), _gclaims(iss="evil.com"), _gclaims(sub="")):
        google_claims["claims"] = bad
        r = await api.post(f"{A}/google", json={"id_token": "tok"})
        assert r.status_code == 401 and error_code(r) == "invalid_google_token"

    google_claims["exc"] = ValueError("bad signature")
    r = await api.post(f"{A}/google", json={"id_token": "tok"})
    assert r.status_code == 401 and error_code(r) == "invalid_google_token"

    google_claims["exc"] = gexc.TransportError("down")
    r = await api.post(f"{A}/google", json={"id_token": "tok"})
    assert r.status_code == 502 and error_code(r) == "google_unavailable"

    r = await api.post(f"{A}/google", json={"id_token": ""})
    assert r.status_code == 422

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    monkeypatch.setattr(settings, "GOOGLE_SIGNIN_CLIENT_IDS", "")
    r = await api.post(f"{A}/google", json={"id_token": "tok"})
    assert r.status_code == 503 and error_code(r) == "google_not_configured"


def test_google_audiences(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_SIGNIN_CLIENT_IDS", " a , b ,")
    assert settings.google_signin_audiences == ["a", "b"]


async def test_google_reverifies_unverified_sub_owner(api, google_claims):
    u = make_user(verified=False)
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == u.id).values(google_sub="g-fixed"))
        db.commit()
    google_claims["claims"] = _gclaims(sub="g-fixed", email=u.email)
    r = await api.post(f"{A}/google", json={"id_token": "tok"})
    assert r.json()["user"]["id"] == u.id and r.json()["user"]["email_verified"] is True


# ---------------------------------------------------------------- Apple (real RS256 verification)


@pytest.fixture(scope="module")
def apple_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def apple_token(apple_key, monkeypatch):
    monkeypatch.setattr(apple._jwks, "get_signing_key_from_jwt", lambda token: SimpleNamespace(key=apple_key.public_key()))

    def make(**claims):
        now = int(time.time())
        base = {"iss": apple.APPLE_ISSUER, "aud": settings.APPLE_BUNDLE_ID, "sub": "apple-" + _email(),
                "iat": now, "exp": now + 600, "email": _email()}
        base.update(claims)
        base = {k: v for k, v in base.items() if v is not None}
        return jwt.encode(base, apple_key, algorithm="RS256")

    return make


async def test_apple_new_user_name_and_repeat_without_email(api, apple_token):
    tok = apple_token(sub="apple-fixed-1")
    r = await api.post(f"{A}/apple", json={"identity_token": tok, "given_name": " Ali ", "family_name": "Valiyev"})
    assert r.status_code == 200
    u = r.json()["user"]
    assert u["name"] == "Ali Valiyev" and u["providers"] == ["apple"]
    # later sign-ins carry no email: found by sub
    r = await api.post(f"{A}/apple", json={"identity_token": apple_token(sub="apple-fixed-1", email=None)})
    assert r.json()["user"]["id"] == u["id"]


async def test_apple_links_existing_and_errors(api, apple_token, user, monkeypatch):
    r = await api.post(f"{A}/apple", json={"identity_token": apple_token(email=user.email.upper())})
    assert r.json()["user"]["id"] == user.id and "apple" in r.json()["user"]["providers"]

    r = await api.post(f"{A}/apple", json={"identity_token": apple_token(email=None)})
    assert r.status_code == 400 and error_code(r) == "apple_email_missing"

    for bad in (apple_token(aud="com.other.app"), apple_token(iss="https://evil"), apple_token(exp=int(time.time()) - 3600)):
        r = await api.post(f"{A}/apple", json={"identity_token": bad})
        assert r.status_code == 401 and error_code(r) == "invalid_apple_token"

    r = await api.post(f"{A}/apple", json={"identity_token": "x", "given_name": 5})
    assert r.status_code == 422


async def test_apple_key_errors(api, monkeypatch):
    def conn_err(token):
        raise jwt.PyJWKClientConnectionError("down")

    monkeypatch.setattr(apple._jwks, "get_signing_key_from_jwt", conn_err)
    r = await api.post(f"{A}/apple", json={"identity_token": "x"})
    assert r.status_code == 502 and error_code(r) == "apple_unavailable"

    def bad(token):
        raise jwt.DecodeError("garbage")

    monkeypatch.setattr(apple._jwks, "get_signing_key_from_jwt", bad)
    r = await api.post(f"{A}/apple", json={"identity_token": "x"})
    assert r.status_code == 401 and error_code(r) == "invalid_apple_token"

    monkeypatch.setattr(settings, "APPLE_BUNDLE_ID", "")
    r = await api.post(f"{A}/apple", json={"identity_token": "x"})
    assert r.status_code == 503 and error_code(r) == "apple_not_configured"


async def test_apple_existing_unnamed_user_gets_name(api, apple_token):
    u = make_user()
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == u.id).values(name="", apple_sub=None, email_verified=False))
        db.commit()
    r = await api.post(f"{A}/apple", json={"identity_token": apple_token(email=u.email), "given_name": "Zara"})
    assert r.json()["user"]["name"] == "Zara" and r.json()["user"]["email_verified"] is True
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == u.id).values(email_verified=False))
        sub = db.scalar(select(User.apple_sub).where(User.id == u.id))
        db.commit()
    r = await api.post(f"{A}/apple", json={"identity_token": apple_token(sub=sub, email=None)})
    assert r.json()["user"]["email_verified"] is True


# ---------------------------------------------------------------- account deletion


async def test_delete_account(authed, user):
    from app.ai.models import Conversation

    with SessionLocal() as db:
        db.add(Conversation(user_id=user.id))
        db.add(EmailCode(user_id=user.id, purpose="verify", code_hash="x", expires_at=datetime.now(timezone.utc)))
        db.commit()
    r = await authed.delete(f"{A}/me")
    assert r.status_code == 204
    with SessionLocal() as db:
        assert db.get(User, user.id) is None
        assert db.scalar(select(Conversation).where(Conversation.user_id == user.id)) is None
    assert (await authed.get(f"{A}/me")).status_code == 401


# ---------------------------------------------------------------- mailer and templates


def test_pick_lang_and_templates():
    assert emails.pick_lang(None) == "en"
    assert emails.pick_lang("de-DE, uz;q=0.8") == "uz"
    assert emails.pick_lang("fr") == "en"
    for lang in (*emails.LANGS, "xx"):
        for purpose in ("verify", "reset"):
            subject, text, html = emails.render_code_email(purpose, "123456", 15, lang)
            assert "123456" in subject and "123456" in text and "123456" in html and "15" in text


def test_mailer_dev_mode_logs(caplog):
    mailer.send_code_email("a@b.c", "verify", "654321")
    assert "654321" in caplog.text


class FakeSMTP:
    instances: list = []
    fail = False

    def __init__(self, host, port, timeout):
        self.host, self.port, self.timeout = host, port, timeout
        self.sent = []
        self.login_args = None
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self):
        pass

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        if FakeSMTP.fail:
            raise smtplib.SMTPAuthenticationError(535, b"bad")
        self.login_args = (user, password)

    def send_message(self, msg):
        self.sent.append(msg)


def test_mailer_smtp(monkeypatch):
    monkeypatch.setattr(settings, "SMTP_USER", "bot@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    FakeSMTP.instances.clear()
    FakeSMTP.fail = False
    mailer.send_code_email("to@x.io", "reset", "111222", "ru")
    s = FakeSMTP.instances[-1]
    assert s.timeout == mailer.SMTP_TIMEOUT
    assert s.login_args == ("bot@gmail.com", "abcdefghijklmnop")
    msg = s.sent[0]
    assert msg["To"] == "to@x.io" and "111222" in msg["Subject"]

    FakeSMTP.fail = True
    with pytest.raises(ApiError) as e:
        mailer.send_code_email("to@x.io", "verify", "1", "en")
    assert e.value.code == "email_send_failed" and e.value.status_code == 502
