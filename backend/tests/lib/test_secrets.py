"""app/lib/secrets.py: Fernet encryption of connector secrets at rest."""

import logging

import pytest
from cryptography.fernet import Fernet

from app.config import settings
from app.lib import secrets
from app.lib.secrets import PREFIX, SecretDecryptError, SecretKeyError, decrypt_secret, encrypt_secret


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(secrets, "_cache", None)
    monkeypatch.setattr(secrets, "_warned_dev", False)


@pytest.fixture
def key(monkeypatch):
    k = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", k)
    return k


def test_round_trip(key):
    stored = encrypt_secret("1Aabc-session-ü")
    assert stored.startswith(PREFIX)
    assert "session" not in stored
    assert decrypt_secret(stored) == "1Aabc-session-ü"
    assert encrypt_secret("1Aabc-session-ü") != stored  # random IV: never the same ciphertext
    assert secrets.is_encrypted(stored) and secrets.encryption_enabled()


def test_empty_stays_empty(key):
    assert encrypt_secret("") == ""
    assert decrypt_secret("") == ""


def test_legacy_plaintext_is_returned_as_is(key):
    assert decrypt_secret("1BVtsOKABu-old-plain-session") == "1BVtsOKABu-old-plain-session"


def test_wrong_key_raises(key, monkeypatch):
    stored = encrypt_secret("secret")
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with pytest.raises(SecretDecryptError):
        decrypt_secret(stored)


def test_encrypted_value_without_key_raises(key, monkeypatch):
    stored = encrypt_secret("secret")
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", "")
    with pytest.raises(SecretDecryptError):
        decrypt_secret(stored)


def test_corrupted_token_raises(key):
    with pytest.raises(SecretDecryptError):
        decrypt_secret(PREFIX + "not-a-token")


def test_dev_mode_stores_as_is_and_warns_once(monkeypatch, caplog):
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", "")
    with caplog.at_level(logging.WARNING, logger="app.secrets"):
        assert encrypt_secret("plain") == "plain"
        assert decrypt_secret("plain") == "plain"
        assert encrypt_secret("again") == "again"
    warnings = [r for r in caplog.records if r.name == "app.secrets"]
    assert len(warnings) == 1
    assert not secrets.encryption_enabled()


def test_invalid_key_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(settings, "SECRETS_ENCRYPTION_KEY", "too-short")
    with pytest.raises(SecretKeyError, match="SECRETS_ENCRYPTION_KEY"):
        encrypt_secret("x")
