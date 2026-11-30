"""Encryption of connector secrets at rest (Fernet, key from settings.SECRETS_ENCRYPTION_KEY).

Generic: any integration stores `encrypt_secret(value)` and reads `decrypt_secret(row.value)`.

Stored format: "enc:v1:<fernet token>". A value without the prefix is legacy plaintext and is
returned as is, so old rows keep working and get encrypted on their next write. An empty key is
dev mode: values are stored as is (one warning in the log).
"""

from __future__ import annotations

import logging

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings

log = logging.getLogger("app.secrets")

PREFIX = "enc:v1:"


class SecretDecryptError(Exception):
    """An encrypted value can't be decrypted: no key configured, or a different key."""


class SecretKeyError(RuntimeError):
    """SECRETS_ENCRYPTION_KEY is set but is not a valid Fernet key (a server misconfiguration)."""


_cache: tuple[str, Fernet | None] | None = None
_warned_dev = False


def _fernet() -> Fernet | None:
    """The Fernet for the current key (None in dev mode). Re-read on every call, cached per key."""
    global _cache, _warned_dev
    key = (settings.SECRETS_ENCRYPTION_KEY or "").strip()
    if _cache is not None and _cache[0] == key:
        return _cache[1]
    if not key:
        if not _warned_dev:
            log.warning("SECRETS_ENCRYPTION_KEY is empty: connector secrets are stored unencrypted (dev mode only)")
            _warned_dev = True
        f = None
    else:
        try:
            f = Fernet(key.encode())
        except (ValueError, TypeError) as e:
            raise SecretKeyError(
                "SECRETS_ENCRYPTION_KEY is not a valid Fernet key (urlsafe base64 of 32 bytes); generate one with "
                "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
            ) from e
    _cache = (key, f)
    return f


def encryption_enabled() -> bool:
    return _fernet() is not None


def is_encrypted(stored: str | None) -> bool:
    return bool(stored) and stored.startswith(PREFIX)


def encrypt_secret(plain: str) -> str:
    """Value to store in the db. Empty stays empty; dev mode (no key) stores it as is."""
    if not plain:
        return plain
    f = _fernet()
    if f is None:
        return plain
    return PREFIX + f.encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_secret(stored: str) -> str:
    """Plain value from the db. Raises SecretDecryptError when an encrypted value can't be read."""
    if not stored or not stored.startswith(PREFIX):
        return stored  # empty or legacy plaintext
    f = _fernet()
    if f is None:
        raise SecretDecryptError("the value is encrypted but SECRETS_ENCRYPTION_KEY is empty")
    try:
        return f.decrypt(stored[len(PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError) as e:
        raise SecretDecryptError("the value was encrypted with a different SECRETS_ENCRYPTION_KEY") from e
