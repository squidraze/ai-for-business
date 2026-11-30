"""Building blocks for input validation: HTTP bodies, query/path params and AI tool arguments.

Each integration keeps its own `schemas.py` (its limits, its formats, its `<id>_…` codes); the pieces
that mean the same thing everywhere live here, so they are written and tested once:

- `field_error` — the `PydanticCustomError` every rule raises. The 422 handler (app.lib.errors) turns
  it into `fields[<name>] = <code>`; `field=` names the field for model-level checks.
- text: `require_str`, `clean_text`, the control-character patterns and `has_unicode_control`;
- `check_email`, `phone_digits`, `PHONE_CHARS_RE`, `normalize_uuid`, `numeric_id_re`;
- numbers: `check_int` / `int_in` (page, offset, limit bounds), `parse_number`;
- dates: `parse_iso_day`, `check_date_order`, `check_max_span`;
- turning a `ValidationError` into text for the model: `error_loc`, `error_field`, `error_message`,
  `describe_errors`.

Only generic codes are raised here (`required`, `invalid`, `too_long`, `out_of_range`, `invalid_phone`,
`invalid_email`, `control_chars`; see FIELD_MESSAGES). Integration codes are passed in by the caller,
and so is every limit: nothing here knows a provider. The tool-argument entry points that raise
`IntegrationError` live in app.integrations.base (`validate_tool_args`, `make_tool_validator`), because
app.lib must not import app.integrations.
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Any, Callable, Literal

from email_validator import EmailNotValidError, validate_email
from pydantic import ValidationError
from pydantic_core import PydanticCustomError

from app.lib.errors import FIELD_MESSAGES

EMAIL_MAX = 254  # RFC 5321 path limit

# C0 controls and DEL. The multiline variant lets \t \n \r through (message text, comments, cells).
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
CONTROL_CHARS_MULTILINE_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# what people type in a phone number: an optional leading +, digits, spaces, ( ) - .
PHONE_CHARS_RE = re.compile(r"^\+?[0-9 ().-]+$")
# any 8-4-4-4-12 hex string (not only RFC 4122 versioned ones)
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
# an integer as a string (query params, models that send "5"); 9 digits keep it far from overflow
INT_STRING_RE = re.compile(r"\s*-?\d{1,9}\s*")

_NO_DEFAULT: Any = object()


def field_error(code: str, message: str | None = None, *, field: str | None = None) -> PydanticCustomError:
    """The error a rule raises. `message` defaults to FIELD_MESSAGES[code] (or the code itself);
    `field` goes to ctx.field, which the 422 handler and `error_field` prefer over the location."""
    return PydanticCustomError(code, message or FIELD_MESSAGES.get(code, code), {"field": field} if field else None)


# ----------------------------------------------------------------------------- text


def require_str(v: Any) -> str:
    """`v` itself when it is a string; None → `required`, anything else → `invalid`. Not stripped."""
    if v is None:
        raise field_error("required")
    if not isinstance(v, str):
        raise field_error("invalid")
    return v


def has_unicode_control(v: str, *, categories: tuple[str, ...] = ("Cc",), allow: str = "") -> bool:
    """Any character of the given Unicode categories (Cc = controls incl. C1, Cf = format, e.g.
    zero-width and bidi marks), except those in `allow`."""
    return any(ch not in allow and unicodedata.category(ch) in categories for ch in v)


def clean_text(
    v: Any,
    max_len: int,
    *,
    required: bool = False,
    multiline: bool = False,
    numbers: bool = False,
    type_message: str | None = "Must be a string",
) -> str | None:
    """Free text: strip; empty → None (or `required`); no control characters (`multiline` allows
    \\t \\n \\r); at most `max_len` characters ("At most N characters").

    `numbers=True` also accepts ints and floats (as their `str`). Any other type → `invalid` with
    `type_message` (None → the generic message)."""
    if v is None:
        if required:
            raise field_error("required")
        return None
    if numbers and isinstance(v, (int, float)) and not isinstance(v, bool):
        v = str(v)
    if not isinstance(v, str):
        raise field_error("invalid", type_message)
    v = v.strip()
    if not v:
        if required:
            raise field_error("required")
        return None
    if (CONTROL_CHARS_MULTILINE_RE if multiline else CONTROL_CHARS_RE).search(v):
        raise field_error("control_chars")
    if len(v) > max_len:
        raise field_error("too_long", f"At most {max_len} characters")
    return v


# ----------------------------------------------------------------------------- formats


def check_email(v: str, *, normalize: bool = False) -> str:
    """Syntax only (no DNS). Returns `v` as given, or the normalised address with `normalize=True`.
    The caller strips it and checks the length first (see EMAIL_MAX)."""
    try:
        result = validate_email(v, check_deliverability=False)
    except EmailNotValidError:
        raise field_error("invalid_email") from None
    return result.normalized if normalize else v


def phone_digits(v: str, *, min_digits: int, max_digits: int) -> str:
    """The digits of a typed phone number (`+998 (90) 123-45-67` → `998901234567`).

    Only PHONE_CHARS_RE characters are allowed, and min_digits…max_digits digits; else `invalid_phone`."""
    digits = re.sub(r"\D", "", v)
    if not PHONE_CHARS_RE.match(v) or not min_digits <= len(digits) <= max_digits:
        raise field_error("invalid_phone")
    return digits


def normalize_uuid(v: Any, invalid_code: str) -> str:
    """A UUID string (any 8-4-4-4-12 hex) → stripped and lower-cased; anything else → `invalid_code`."""
    if not isinstance(v, str) or not UUID_RE.match(v.strip()):
        raise field_error(invalid_code)
    return v.strip().lower()


def numeric_id_re(max_digits: int) -> re.Pattern[str]:
    """A positive integer id without leading zeros, at most `max_digits` digits. Ids go into URL
    paths, so a full match means nothing like `../` or `?x=` can get in."""
    return re.compile(rf"^[1-9][0-9]{{0,{max_digits - 1}}}$")


# ----------------------------------------------------------------------------- numbers


def check_int(
    v: Any,
    lo: int,
    hi: int,
    *,
    default: Any = _NO_DEFAULT,
    invalid_message: str | None = None,
    range_message: str | None = None,
) -> int:
    """An integer lo…hi. Ints, whole floats and digit strings (≤ 9 digits) pass; bools don't.

    With `default`, None and "" return it; without, they are `invalid`. Not an integer → `invalid`
    (`invalid_message`), outside the bounds → `out_of_range` (`range_message`)."""
    if default is not _NO_DEFAULT and (v is None or v == ""):
        return default
    if isinstance(v, bool):
        raise field_error("invalid", invalid_message)
    if isinstance(v, str) and INT_STRING_RE.fullmatch(v):
        v = int(v)
    elif isinstance(v, float) and v.is_integer():
        v = int(v)
    if not isinstance(v, int):
        raise field_error("invalid", invalid_message)
    if not lo <= v <= hi:
        raise field_error("out_of_range", range_message)
    return v


def int_in(lo: int, hi: int, **kwargs: Any) -> Callable[[Any], int]:
    """`check_int` as a one-argument validator (for `BeforeValidator`): `int_in(1, 100, default=1)`."""
    return lambda v: check_int(v, lo, hi, **kwargs)


def parse_number(
    v: Any,
    *,
    decimal_comma: bool = False,
    invalid_message: str | None = None,
    nonfinite_message: str | None = None,
) -> float:
    """A finite number from an int, a float or a numeric string (`decimal_comma`: "2,5" → 2.5).

    Bools, other types and non-numbers → `invalid` (`invalid_message`); NaN / ±inf → `invalid`
    (`nonfinite_message`, defaults to `invalid_message`). The range is the caller's."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise field_error("invalid", invalid_message)
    if isinstance(v, str):
        v = v.strip()
        if decimal_comma:
            v = v.replace(",", ".")
    try:
        f = float(v)
    except (ValueError, OverflowError):
        raise field_error("invalid", invalid_message) from None
    if not math.isfinite(f):
        raise field_error("invalid", nonfinite_message or invalid_message)
    return f


# ----------------------------------------------------------------------------- dates


def parse_iso_day(v: str) -> date:
    """`YYYY-MM-DD`, or an ISO 8601 date-time (offset or `Z` allowed) cut to its date.
    Raises ValueError: the caller picks the code and message."""
    if len(v) == 10:
        return date.fromisoformat(v)
    return datetime.fromisoformat(v).date()


def check_date_order(
    start: Any, end: Any, code: str, *, message: str | None = None, field: str | None = None
) -> None:
    """`code` when both ends are given and start > end (dates, datetimes or canonical ISO strings)."""
    if start is not None and end is not None and start > end:
        raise field_error(code, message, field=field)


def check_max_span(
    start: date | None,
    end: date | None,
    max_days: int,
    code: str,
    *,
    inclusive: bool = False,
    field: str | None = None,
) -> None:
    """`code` when start ≤ end and the period is longer than `max_days`.

    `end - start` is compared with `max_days` days; `inclusive=True` counts both ends
    (2026-01-01…2026-01-01 is one day), so the longest allowed period is exactly `max_days` days."""
    if start is None or end is None or start > end:
        return
    span = end - start
    if inclusive:
        span += timedelta(days=1)
    if span > timedelta(days=max_days):
        raise field_error(code, field=field)


# ----------------------------------------------------------------------------- errors as text


def error_loc(err: dict, *, style: Literal["dotted", "first", "indexed"] = "dotted", strings_only: bool = False) -> str:
    """The location of one pydantic error as text: `dotted` → `items.0.price`, `indexed` →
    `items[0].price`, `first` → the first named part (`items`). `strings_only` drops list indexes."""
    parts = [p for p in err.get("loc", ()) if not strings_only or isinstance(p, str)]
    if style == "first":
        return next((str(p) for p in parts if isinstance(p, str)), "")
    if style == "indexed":
        out = ""
        for p in parts:
            out += f"[{p}]" if isinstance(p, int) else ("." if out else "") + str(p)
        return out
    return ".".join(str(p) for p in parts)


def error_field(
    err: dict,
    *,
    style: Literal["dotted", "first", "indexed"] = "first",
    strings_only: bool = False,
    ctx: Literal["first", "fallback", "never"] = "first",
    default: str = "arguments",
) -> str:
    """The field one error is about: ctx.field (set by `field_error(field=…)` in model validators)
    and/or the location (`error_loc`), else `default`. `ctx` says whether ctx.field wins over the
    location, is used only when the location is empty, or is ignored."""
    ctx_field = (err.get("ctx") or {}).get("field") if ctx != "never" else None
    if ctx == "first" and ctx_field:
        return str(ctx_field)
    loc = error_loc(err, style=style, strings_only=strings_only)
    if loc:
        return loc
    if ctx == "fallback" and ctx_field:
        return str(ctx_field)
    return default


def error_message(
    err: dict,
    *,
    missing: str | None = None,
    extra: str | None = None,
    code_first: bool = False,
    fallback: str | None = "invalid value",
) -> str:
    """The message of one error. `missing` / `extra` replace pydantic's text for missing and
    forbidden-extra keys. `code_first` prefers the generic FIELD_MESSAGES text of the code over the
    rule's own message. `fallback` is used when there is no message (None → the error type)."""
    t = err.get("type", "")
    if t == "missing" and missing is not None:
        return missing
    if t == "extra_forbidden" and extra is not None:
        return extra
    msg = err.get("msg")
    if code_first:
        msg = FIELD_MESSAGES.get(t) or msg
    return msg or (t if fallback is None else fallback)


def describe_errors(
    e: ValidationError,
    *,
    field: Callable[[dict], str] = error_field,
    message: Callable[[dict], str] = error_message,
    limit: int | None = None,
    dedupe: bool = False,
) -> str:
    """`field: message; field: message` for the model (or the user). Never echoes the input value.

    `field` / `message` format one error (see `error_field`, `error_message`; bind options with
    functools.partial); an empty field gives just the message. `limit` keeps the first N parts,
    after `dedupe` drops repeats."""
    parts: list[str] = []
    for err in e.errors(include_url=False, include_input=False):
        name, msg = field(err), message(err)
        part = f"{name}: {msg}" if name else msg
        if dedupe and part in parts:
            continue
        parts.append(part)
    return "; ".join(parts[:limit] if limit is not None else parts)
