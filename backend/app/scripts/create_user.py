"""Create (or reset) an email/password account with the email already verified.

For demo and store-review accounts: no email code is needed, so it works even
when SMTP is not configured. Run it where the backend's database lives:

    docker compose exec backend python -m app.scripts.create_user --email demo@example.com --name "Demo"

The password is generated and printed once unless you pass one through
stdin (`--password-stdin`), so it never ends up in shell history:

    printf '%s' 'S3cret-pass' | docker compose exec -T backend \
        python -m app.scripts.create_user --email demo@example.com --password-stdin

An existing account is left alone unless `--reset` is given: then its
password is replaced and the email is marked verified.
"""

from __future__ import annotations

import argparse
import secrets
import string
import sys

from pydantic_core import PydanticCustomError

from app.auth.models import User
from app.auth.security import hash_password
from app.auth.service import get_by_email
from app.auth.validation import check_password, check_password_not_email, normalize_email, normalize_name
from app.db import SessionLocal, create_all

_ALPHABET = string.ascii_letters + string.digits


def generate_password(length: int = 16) -> str:
    """Letters and digits, always at least one of each (the sign-up password rules)."""
    while True:
        pw = "".join(secrets.choice(_ALPHABET) for _ in range(length))
        if any(c.isalpha() for c in pw) and any(c.isdigit() for c in pw):
            return pw


class UserScriptError(Exception):
    pass


def create_user(email: str, password: str, name: str = "", reset: bool = False) -> tuple[User, bool]:
    """(user, created). Applies the same rules as sign-up. Raises UserScriptError."""
    try:
        email = normalize_email(email)
        password = check_password(password)
        check_password_not_email(password, email)
        name = normalize_name(name) if (name or "").strip() else ""
    except PydanticCustomError as e:
        raise UserScriptError(f"{e.type}: {e.message()}") from None

    with SessionLocal() as db:
        user = get_by_email(db, email)
        if user is not None:
            if not reset:
                raise UserScriptError(f"{email} already exists (id {user.id}); pass --reset to replace its password")
            user.password_hash = hash_password(password)
            user.email_verified = True
            if name:
                user.name = name
            db.commit()
            db.refresh(user)
            return user, False
        user = User(email=email, name=name, password_hash=hash_password(password), email_verified=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        return user, True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create an account with a verified email (demo / store review).")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default="")
    parser.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    parser.add_argument("--reset", action="store_true", help="if the account exists, replace its password")
    args = parser.parse_args(argv)

    generated = not args.password_stdin
    password = generate_password() if generated else sys.stdin.read().rstrip("\r\n")

    create_all()  # no-op on an existing database; makes a fresh one usable
    try:
        user, created = create_user(args.email, password, args.name, reset=args.reset)
    except UserScriptError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    print(f"{'created' if created else 'reset'}: id={user.id} email={user.email} verified=yes")
    if generated:
        print(f"password: {password}")
        print("(shown once, save it now)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
