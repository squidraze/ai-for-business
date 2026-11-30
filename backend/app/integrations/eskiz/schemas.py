"""Input rules for Eskiz SMS: the connect form, the history query and every AI tool's arguments.

Each rule raises `PydanticCustomError(<code>, <English message>)`; the global 422
handler (app.lib.errors) turns it into `fields[<name>] = <code>`. The AI tools parse
their arguments through the same models (`parse_args`), so a bad argument comes back
to the model as text and never reaches Eskiz. The mobile app mirrors these limits in
`eskiz.validation.ts`.

Provider limits (Postman collection "СМС шлюз от Eskiz.uz"): `user_sms_id` max 12
characters; history `page_size` 20..200; `status_by_id` takes an INT (Eskiz SMS id) or a
UUID (the request id of a send). No text length limit is documented; MAX_TEXT is ours
(≈15 parts in Cyrillic, 70/67 characters per part; ≈7 parts in Latin, 160/153).
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from app.integrations.errors import IntegrationError, register_field_messages
from app.integrations.eskiz.client import (
    ID,
    MAX_BATCH,
    MAX_TEXT,
    TASHKENT,
    normalize_phone,
)
from app.lib.errors import FIELD_MESSAGES

EMAIL_MAX = 254
PASSWORD_MAX = 256  # Eskiz documents no rule; generous, but bounded
PHONE_MAX = 32  # "+998 (90) 123-45-67" and friends fit easily
PHONES_RAW_MAX = 500  # entries before de-duplication (the distinct cap is MAX_BATCH)
PHONES_TEXT_MAX = 8000  # a comma/newline separated string of numbers
SENDER_MAX = 20
DAYS_MAX = 366
PAGE_MAX = 1000
RANGE_MAX = timedelta(days=366)
EARLIEST = datetime(2015, 1, 1)  # Eskiz history never goes back further than this
SMS_ID_MAX = 20

# A registered nick: letters/digits plus a few separators. Which nicks are allowed for the
# account is checked against Eskiz (/nick/me) right before sending.
_SENDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._&'-]*$")
_SMS_ID_RE = re.compile(rf"^[0-9]{{1,{SMS_ID_MAX}}}$")
_DATE_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d")

register_field_messages({
    "eskiz_too_many_recipients": f"Too many recipients: at most {MAX_BATCH} numbers per batch",
    "eskiz_invalid_sender": "This is not a valid sender name",
    "eskiz_unknown_sender": "This sender name is not registered on the Eskiz account",
    "eskiz_invalid_sms_id": "Expected an Eskiz SMS id (digits) or a request id (UUID)",
    "eskiz_date_range": "The start date must be before the end date",
    "eskiz_range_too_long": f"The period can be at most {DAYS_MAX} days",
})


def fail(code: str, message: str | None = None, field: str | None = None) -> PydanticCustomError:
    ctx = {"field": field} if field else None
    return PydanticCustomError(code, message or FIELD_MESSAGES.get(code, code), ctx)


def _has_control(value: str, allow_newline: bool = False) -> bool:
    for ch in value:
        if allow_newline and ch == "\n":
            continue
        if unicodedata.category(ch) == "Cc":
            return True
    return False


def _string(v: Any) -> str:
    if v is None:
        raise fail("required")
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        raise fail("invalid")
    return str(v)


# ----------------------------------------------------------------------------- field rules


def check_email(v: Any) -> str:
    """Stripped, not lower-cased: the login is sent to Eskiz as the user typed it."""
    if v is None:
        raise fail("required")
    if not isinstance(v, str):
        raise fail("invalid")
    v = v.strip()
    if not v:
        raise fail("required")
    if len(v) > EMAIL_MAX or _has_control(v):
        raise fail("invalid_email")
    try:
        validate_email(v, check_deliverability=False)
    except EmailNotValidError:
        raise fail("invalid_email")
    return v


def check_password(v: Any) -> str:
    """Not trimmed: the password goes to Eskiz exactly as typed. Never echoed in a message."""
    if v is None:
        raise fail("required")
    if not isinstance(v, str):
        raise fail("invalid")
    if not v:
        raise fail("required")
    if len(v) > PASSWORD_MAX:
        raise fail("too_long", f"The password is too long (max {PASSWORD_MAX} characters)")
    if _has_control(v):
        raise fail("control_chars", "The password contains invalid characters")
    return v


def check_phone(v: Any) -> str:
    """One Uzbek mobile number → '998XXXXXXXXX' (the rules of client.normalize_phone)."""
    text = _string(v).strip()
    if not text:
        raise fail("required")
    if len(text) > PHONE_MAX:
        raise fail("invalid_phone", "This is not a valid Uzbek mobile number (expected 998XXXXXXXXX)")
    try:
        return normalize_phone(text)
    except IntegrationError:
        raise fail("invalid_phone", f"'{text}' is not a valid Uzbek mobile number (expected 998XXXXXXXXX)")


def check_phones(v: Any) -> list[str]:
    """A list (or a comma/semicolon/newline separated string) of numbers → distinct '998…'.
    Blank entries are skipped; duplicates in any spelling count once."""
    if v is None:
        raise fail("required")
    if isinstance(v, str):
        if len(v) > PHONES_TEXT_MAX:
            raise fail("eskiz_too_many_recipients")
        v = re.split(r"[,;\n]+", v)
    if not isinstance(v, list):
        raise fail("invalid", "phones must be a list of numbers")
    if len(v) > PHONES_RAW_MAX:
        raise fail("eskiz_too_many_recipients")
    out: list[str] = []
    bad: list[str] = []
    for p in v:
        if p is None or (isinstance(p, str) and not p.strip()):
            continue
        if isinstance(p, bool) or not isinstance(p, (str, int)):
            bad.append(str(p)[:PHONE_MAX])
            continue
        try:
            n = check_phone(p)
        except PydanticCustomError:
            bad.append(str(p).strip()[:PHONE_MAX])
            continue
        if n not in out:
            out.append(n)
    if bad:
        raise fail(
            "invalid_phone",
            f"Not valid Uzbek mobile numbers (expected 998XXXXXXXXX): {', '.join(bad[:10])}",
        )
    if not out:
        raise fail("required", "No phone numbers given")
    if len(out) > MAX_BATCH:
        raise fail("eskiz_too_many_recipients", f"Too many recipients: {len(out)}, at most {MAX_BATCH} per batch")
    return out


def check_text(v: Any) -> str:
    """SMS text: trimmed, CRLF → LF, 1..MAX_TEXT characters, no control characters but newlines."""
    text = _string(v).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise fail("required", "The SMS text is empty")
    if len(text) > MAX_TEXT:
        raise fail("too_long", f"The SMS text is too long ({len(text)} characters, max {MAX_TEXT})")
    if _has_control(text, allow_newline=True):
        raise fail("control_chars", "The SMS text contains control characters")
    return text


def check_sender(v: Any) -> str | None:
    """Format only; whether the nick belongs to the account is checked right before sending."""
    if v is None:
        return None
    text = _string(v).strip()
    if not text:
        return None
    if len(text) > SENDER_MAX or _has_control(text) or not _SENDER_RE.match(text):
        raise fail("eskiz_invalid_sender", f"'{text[:SENDER_MAX]}' is not a valid sender name")
    return text


def check_sms_id(v: Any) -> str:
    """An Eskiz SMS id (digits) or a send's request id (UUID, canonical form). Goes into a URL path."""
    text = _string(v).strip()
    if not text:
        raise fail("required")
    if _SMS_ID_RE.match(text):
        return text
    try:
        parsed = uuid.UUID(text)
    except ValueError:
        raise fail("eskiz_invalid_sms_id")
    if str(parsed) != text.lower():  # no braces, urn: prefixes or missing dashes
        raise fail("eskiz_invalid_sms_id")
    return str(parsed)


def _int_in(v: Any, lo: int, hi: int) -> int:
    if isinstance(v, bool):
        raise fail("invalid")
    if isinstance(v, str) and re.fullmatch(r"\s*-?\d{1,9}\s*", v):
        v = int(v)
    elif isinstance(v, float) and v.is_integer():
        v = int(v)
    if not isinstance(v, int):
        raise fail("invalid")
    if not lo <= v <= hi:
        raise fail("out_of_range", f"Must be between {lo} and {hi}")
    return v


def check_days(v: Any) -> int | None:
    return None if v is None or v == "" else _int_in(v, 1, DAYS_MAX)


def check_page(v: Any) -> int:
    return 1 if v is None or v == "" else _int_in(v, 1, PAGE_MAX)


def parse_date(v: Any) -> str | None:
    """YYYY-MM-DD or YYYY-MM-DD HH:MM (also with a 'T'), Tashkent time → the same canonical string."""
    if v is None:
        return None
    if not isinstance(v, str):
        raise fail("invalid_date")
    text = v.strip()
    if not text:
        return None
    if len(text) > 16:
        raise fail("invalid_date", "Bad date, expected YYYY-MM-DD")
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if dt < EARLIEST or dt.year > 2100:
            raise fail("invalid_date", f"Date '{text}' is out of range")
        return dt.strftime("%Y-%m-%d") if fmt == "%Y-%m-%d" else dt.strftime("%Y-%m-%d %H:%M")
    raise fail("invalid_date", f"Bad date '{text}', expected YYYY-MM-DD")


def to_datetime(value: str, end_of_day: bool) -> datetime:
    """A canonical string from parse_date → datetime; a bare end date means 23:59 of that day."""
    if len(value) == 10:
        dt = datetime.strptime(value, "%Y-%m-%d")
        return dt.replace(hour=23, minute=59) if end_of_day else dt
    return datetime.strptime(value, "%Y-%m-%d %H:%M")


Email = Annotated[str, BeforeValidator(check_email)]
Password = Annotated[str, BeforeValidator(check_password)]
Phone = Annotated[str, BeforeValidator(check_phone)]
Phones = Annotated[list[str], BeforeValidator(check_phones)]
SmsText = Annotated[str, BeforeValidator(check_text)]
Sender = Annotated[str | None, BeforeValidator(check_sender)]
SmsId = Annotated[str, BeforeValidator(check_sms_id)]
Days = Annotated[int | None, BeforeValidator(check_days)]
Page = Annotated[int, BeforeValidator(check_page)]
DateArg = Annotated[str | None, BeforeValidator(parse_date)]


# ----------------------------------------------------------------------------- HTTP bodies / queries


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EskizConnectIn(_Strict):
    email: Email
    password: Password


class HistoryQuery(_Strict):
    """GET /eskiz/messages and the eskiz_sms_history tool."""

    days: Days = None
    start_date: DateArg = None
    end_date: DateArg = None
    page: Page = 1

    @model_validator(mode="after")
    def _range(self) -> "HistoryQuery":
        if self.start_date is None:
            return self
        start = to_datetime(self.start_date, end_of_day=False)
        if self.end_date is not None:
            end = to_datetime(self.end_date, end_of_day=True)
        else:
            end = datetime.now(TASHKENT).replace(tzinfo=None)
        if start > end:
            raise fail("eskiz_date_range", field="start_date")
        if end - start > RANGE_MAX:
            raise fail("eskiz_range_too_long", field="start_date")
        return self


# ----------------------------------------------------------------------------- AI tool arguments


class NoArgs(_Strict):
    pass


class HistoryArgs(HistoryQuery):
    pass


class StatusArgs(_Strict):
    message_id: SmsId


class SendArgs(_Strict):
    phone: Phone
    text: SmsText
    sender: Sender = None


class SendBatchArgs(_Strict):
    phones: Phones
    text: SmsText
    sender: Sender = None


def describe_errors(e: ValidationError) -> str:
    """'phone: '12345' is not a valid Uzbek mobile number…; text: …' — for the model."""
    parts = []
    for err in e.errors():
        ctx_field = (err.get("ctx") or {}).get("field")
        loc = ctx_field or ".".join(str(p) for p in err.get("loc", ())) or "arguments"
        if err.get("type") == "extra_forbidden":
            parts.append(f"{loc}: unexpected argument")
        elif err.get("type") == "missing":
            parts.append(f"{loc}: required")
        else:
            parts.append(f"{loc}: {err.get('msg')}")
    return "; ".join(parts[:10])


def parse_args(model: type[BaseModel], args: Any):
    """Validate a tool's arguments; a failure is an IntegrationError whose text the model sees."""
    if not isinstance(args, dict):
        raise IntegrationError(400, f"{ID}_invalid_request", "Invalid arguments: expected an object")
    try:
        return model.model_validate(args)
    except ValidationError as e:
        raise IntegrationError(400, f"{ID}_invalid_request", f"Invalid arguments: {describe_errors(e)}") from e


def validator(model: type[BaseModel]):
    """`Tool(validate=...)`: the model's args → normalised args (phones as 998XXXXXXXXX, text
    trimmed, defaults dropped). Raises IntegrationError('<field>: <reason>') when invalid."""

    def validate(args: dict) -> dict:
        if not isinstance(args, dict):
            raise IntegrationError(400, f"{ID}_invalid_request", "expected an object")
        try:
            parsed = model.model_validate(args)
        except ValidationError as e:
            raise IntegrationError(400, f"{ID}_invalid_request", describe_errors(e)) from e
        return parsed.model_dump(exclude_none=True)

    return validate
