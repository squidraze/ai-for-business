"""Texts the bot sends in its own private chat with the owner (en is the reference, plus ru and uz Latin).

`t(key, lang, **kw)` looks the key up in locales/<lang>.json (nested keys with
dots: "status.connected"), falls back to English for an unknown language or a
missing key, and fills `{placeholders}`.
"""

import json
import logging
from functools import lru_cache
from pathlib import Path

log = logging.getLogger("integrations.telegram_bot")

LANGUAGES = ("en", "ru", "uz")
DEFAULT_LANGUAGE = "en"
LOCALES_DIR = Path(__file__).resolve().parent / "locales"


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in data.items():
        full = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(_flatten(value, f"{full}."))
        else:
            out[full] = str(value)
    return out


@lru_cache(maxsize=None)
def catalog(lang: str) -> dict[str, str]:
    """All texts of one language as a flat {"a.b": text} dict."""
    path = LOCALES_DIR / f"{lang}.json"
    return _flatten(json.loads(path.read_text(encoding="utf-8")))


def normalize(language_code: str | None) -> str:
    """Telegram's IETF language_code ("ru", "uz-Latn", "en-US"...) -> en / ru / uz; anything else -> en."""
    code = (language_code or "").lower().split("-")[0].split("_")[0]
    return code if code in LANGUAGES else DEFAULT_LANGUAGE


def t(key: str, lang: str | None = None, **kw) -> str:
    lang = lang if lang in LANGUAGES else DEFAULT_LANGUAGE
    text = catalog(lang).get(key)
    if text is None:
        text = catalog(DEFAULT_LANGUAGE).get(key, key)
    try:
        return text.format(**kw)
    except (KeyError, IndexError, ValueError):
        log.warning("bad placeholders for text %s (%s)", key, lang)
        return text
