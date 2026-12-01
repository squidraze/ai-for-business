import io
import sys
import uuid

import pytest

from app.auth.security import verify_password
from app.auth.service import get_by_email
from app.db import SessionLocal
from app.scripts import create_user as cu


def email() -> str:
    return f"demo-{uuid.uuid4().hex[:8]}@example.com"


def stored(addr: str):
    with SessionLocal() as db:
        return get_by_email(db, addr)


def test_generated_password_meets_the_rules():
    for _ in range(50):
        pw = cu.generate_password()
        assert len(pw) == 16 and any(c.isalpha() for c in pw) and any(c.isdigit() for c in pw)


def test_creates_a_verified_user_and_prints_the_password_once(capsys):
    addr = email()
    assert cu.main(["--email", addr.upper(), "--name", "Demo Reviewer"]) == 0
    out = capsys.readouterr().out
    pw = out.split("password: ")[1].split()[0]
    u = stored(addr)
    assert u is not None and u.email_verified and u.name == "Demo Reviewer"
    assert verify_password(pw, u.password_hash)
    assert out.count(pw) == 1


async def test_the_new_user_can_log_in(api):
    addr = email()
    cu.create_user(addr, "Review1234", "Demo")
    r = await api.post("/api/v1/auth/login", json={"email": addr, "password": "Review1234"})
    assert r.status_code == 200, r.text
    assert r.json().get("access_token")


def test_password_from_stdin(monkeypatch, capsys):
    addr = email()
    monkeypatch.setattr(sys, "stdin", io.StringIO("Stdin-pass9\n"))
    assert cu.main(["--email", addr, "--password-stdin"]) == 0
    out = capsys.readouterr().out
    assert "password:" not in out and "Stdin-pass9" not in out
    assert verify_password("Stdin-pass9", stored(addr).password_hash)


def test_existing_user_is_kept_without_reset(capsys):
    addr = email()
    cu.create_user(addr, "First1234", "")
    assert cu.main(["--email", addr]) == 1
    assert "already exists" in capsys.readouterr().err
    assert verify_password("First1234", stored(addr).password_hash)


def test_reset_replaces_password_and_verifies():
    addr = email()
    with SessionLocal() as db:
        from app.auth.models import User
        db.add(User(email=addr, name="", password_hash="", email_verified=False))
        db.commit()
    user, created = cu.create_user(addr, "Second1234", "New Name", reset=True)
    assert created is False and user.email_verified and user.name == "New Name"
    assert verify_password("Second1234", stored(addr).password_hash)


@pytest.mark.parametrize("addr,pw,code", [
    ("not-an-email", "Valid1234", "invalid_email"),
    ("ok@example.com", "short1", "password_too_short"),
    ("ok@example.com", "nodigitshere", "password_needs_digit"),
    ("ok@example.com", "12345678", "password_needs_letter"),
])
def test_signup_rules_apply(addr, pw, code):
    with pytest.raises(cu.UserScriptError, match=code):
        cu.create_user(addr, pw)
