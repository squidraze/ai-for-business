"""Input rules for BILLZ: the connect body, router query/path params and the AI tool arguments.

Everything that enters from outside is checked here, before any call to BILLZ. Field errors are
`PydanticCustomError(<code>)`; the global 422 handler turns them into `fields[<name>] = <code>`
(app/lib/errors.py). The mobile app mirrors these rules in `billz.validation.ts` — change both.

Formats, per https://docs.billz.io/en/ (checked 2026-11-30):
- customer and shop ids are UUIDs ("must be a valid UUID", invalid `shop_ids` element → 400);
  the generated examples are not always RFC-4122 versioned, so any 8-4-4-4-12 hex string passes;
- report dates are `YYYY-MM-DD` (no time); `date_of_birth` is `YYYY-MM-DD`;
- `POST /v1/client`: first_name, last_name, phone_number ("+998000000000"), gender 1 = male, 2 = female;
- the integration key format, page-size maximum and report range maximum are not documented, so the
  bounds below are ours.
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from app.integrations.errors import IntegrationError, register_field_messages
from app.lib.errors import FIELD_MESSAGES

SECRET_MIN = 8
SECRET_MAX = 4096
SEARCH_MAX = 100
SHOP_NAME_MAX = 100
NAME_MAX = 100
PHONE_RAW_MAX = 32
PAGE_MAX = 1000
SHOP_IDS_MAX = 50
RANGE_MAX_DAYS = 366
REPORT_MIN_DATE = date(2000, 1, 1)
BIRTH_MIN_DATE = date(1900, 1, 1)
THRESHOLD_MAX = 100_000
PRODUCT_SALES_MAX = 100
UZ_PREFIX = "998"

_TZ = timezone(timedelta(hours=5))  # Tashkent, no DST (same as client.TZ)
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[T ][0-9:.]{0,15}(?:Z|[+-]\d{2}:?\d{2})?)?$")
_PHONE_CHARS_RE = re.compile(r"^\+?[0-9 ()\-.]+$")
_SECRET_RE = re.compile(r"^[\x21-\x7e]+$")  # printable ASCII, no spaces
# letters of any script, combining marks, spaces and the punctuation real names use
# (Uzbek Latin writes oʻ/gʻ with ʻ ʼ ' ’ or `).
_NAME_EXTRA = set(" -.'’ʻʼ`")

register_field_messages({
    "billz_invalid_key": "The key may contain only Latin letters, digits and symbols, without spaces",
    "billz_invalid_id": "Invalid BILLZ id",
    "billz_invalid_name": "Use letters, spaces, apostrophes or hyphens",
    "billz_invalid_range": "The start date must be on or before the end date",
    "billz_range_too_long": f"The period can be at most {RANGE_MAX_DAYS} days",
    "billz_invalid_currency": "Use a three-letter currency code, e.g. UZS",
})


def fail(code: str, field: str | None = None) -> PydanticCustomError:
    return PydanticCustomError(code, FIELD_MESSAGES.get(code, code), {"field": field} if field else None)


def today() -> date:
    return datetime.now(_TZ).date()


def _has_control(v: str) -> bool:
    return any(unicodedata.category(ch) in ("Cc", "Cf") for ch in v)


def _text(v: Any, max_len: int) -> str | None:
    """Optional free text: strip, empty → None, no control characters, at most `max_len`."""
    if v is None:
        return None
    if not isinstance(v, str):
        raise fail("invalid")
    if _has_control(v):
        raise fail("control_chars")
    v = v.strip()
    if len(v) > max_len:
        raise fail("too_long")
    return v or None


# ----------------------------------------------------------------------------- single values


def check_secret(v: Any) -> str:
    if v is None:
        raise fail("required")
    if not isinstance(v, str):
        raise fail("invalid")
    v = v.strip()
    if not v:
        raise fail("required")
    if _has_control(v):
        raise fail("control_chars")
    if len(v) > SECRET_MAX:
        raise fail("too_long")
    if not _SECRET_RE.match(v):
        raise fail("billz_invalid_key")
    if len(v) < SECRET_MIN:
        raise fail("too_short")
    return v


def check_uuid(v: Any) -> str:
    if v is None or v == "":
        raise fail("required")
    if not isinstance(v, str):
        raise fail("billz_invalid_id")
    v = v.strip()
    if not UUID_RE.fullmatch(v):
        raise fail("billz_invalid_id")
    return v.lower()


def search(v: Any) -> str | None:
    return _text(v, SEARCH_MAX)


def shop_name(v: Any) -> str | None:
    return _text(v, SHOP_NAME_MAX)


def _parse_date(v: Any) -> date | None:
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise fail("invalid_date")
    m = _DATE_RE.match(v.strip())
    if not m:
        raise fail("invalid_date")
    try:
        return date.fromisoformat(m.group(1))
    except ValueError:
        raise fail("invalid_date")


def report_date(v: Any) -> date | None:
    """`YYYY-MM-DD` (a trailing ISO time is tolerated and dropped), 2000-01-01 … tomorrow."""
    d = _parse_date(v)
    if d is not None and (d < REPORT_MIN_DATE or d > today() + timedelta(days=1)):
        raise fail("out_of_range")
    return d


def birth_date(v: Any) -> str | None:
    """`YYYY-MM-DD`, 1900-01-01 … today."""
    d = _parse_date(v)
    if d is not None and (d < BIRTH_MIN_DATE or d > today()):
        raise fail("out_of_range")
    return d.isoformat() if d else None


def int_in(lo: int, hi: int, default: int):
    """An integer lo…hi (empty → default); digit strings and whole floats pass, bools don't."""
    def check(v: Any) -> int:
        if v is None or v == "":
            return default
        if isinstance(v, bool):
            raise fail("invalid")
        if isinstance(v, str) and re.fullmatch(r"\s*-?\d{1,9}\s*", v):
            v = int(v)
        elif isinstance(v, float) and v.is_integer():
            v = int(v)
        if not isinstance(v, int):
            raise fail("invalid")
        if not lo <= v <= hi:
            raise fail("out_of_range")
        return v
    return check


def number_in(lo: float, hi: float, default: float):
    """A finite number lo…hi (empty → default)."""
    def check(v: Any) -> float:
        if v is None or v == "":
            return default
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise fail("invalid")
        try:
            f = float(v)
        except ValueError:
            raise fail("invalid")
        if not math.isfinite(f):
            raise fail("invalid")
        if not lo <= f <= hi:
            raise fail("out_of_range")
        return f
    return check


def person_name(v: Any, *, required: bool) -> str | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise fail("required")
        return None
    v = _text(v, NAME_MAX)
    assert v is not None
    v = unicodedata.normalize("NFC", re.sub(r"\s+", " ", v))
    if not any(ch.isalpha() for ch in v):
        raise fail("billz_invalid_name")
    for ch in v:
        if not (ch.isalpha() or unicodedata.category(ch).startswith("M") or ch in _NAME_EXTRA):
            raise fail("billz_invalid_name")
    return v


def phone(v: Any) -> str | None:
    """→ E.164. A local Uzbek number (9 digits) gets +998; `998…` gets the plus.

    +998 numbers must have exactly 9 digits after the code; other countries 8–15 digits in total."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if not isinstance(v, str):
        raise fail("invalid_phone")
    raw = v.strip()
    if len(raw) > PHONE_RAW_MAX or not _PHONE_CHARS_RE.match(raw) or "+" in raw[1:]:
        raise fail("invalid_phone")
    digits = re.sub(r"\D", "", raw)
    if not raw.startswith("+"):
        if len(digits) == 9:
            digits = UZ_PREFIX + digits
        elif not (len(digits) == 12 and digits.startswith(UZ_PREFIX)):
            raise fail("invalid_phone")
    if digits.startswith(UZ_PREFIX):
        if len(digits) != 12 or digits[3] == "0":
            raise fail("invalid_phone")
    elif not 8 <= len(digits) <= 15 or digits[0] == "0":
        raise fail("invalid_phone")
    return "+" + digits


def currency(v: Any) -> str | None:
    if v is None or v == "":
        return None
    if not isinstance(v, str) or not re.fullmatch(r"[A-Za-z]{3}", v.strip()):
        raise fail("billz_invalid_currency")
    return v.strip().upper()


def shop_ids(v: Any) -> list[str] | None:
    """One id or a list of them; each a UUID, at most SHOP_IDS_MAX, duplicates dropped."""
    if v is None or v == "" or v == []:
        return None
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        raise fail("invalid")
    if len(v) > SHOP_IDS_MAX:
        raise fail("too_long")
    return list(dict.fromkeys(check_uuid(x) for x in v))


def _lower(v: Any) -> Any:
    return v.strip().lower() if isinstance(v, str) else v


def _upper(v: Any) -> Any:
    return v.strip().upper() if isinstance(v, str) else v


def _blank_none(v: Any) -> Any:
    return None if v == "" else v


# ----------------------------------------------------------------------------- types

Secret = Annotated[str, BeforeValidator(check_secret)]
BillzId = Annotated[str, BeforeValidator(check_uuid)]
Search = Annotated[str | None, BeforeValidator(search)]
ShopName = Annotated[str | None, BeforeValidator(shop_name)]
ReportDate = Annotated[date | None, BeforeValidator(report_date)]
ShopIds = Annotated[list[str] | None, BeforeValidator(shop_ids)]
Page = Annotated[int, BeforeValidator(int_in(1, PAGE_MAX, default=1))]
Currency = Annotated[str | None, BeforeValidator(currency)]
DebtStatus = Annotated[Literal["unpaid", "overdue", "partial_paid", "fully_paid"] | None,
                       BeforeValidator(lambda v: _blank_none(_lower(v)))]
OrderType = Annotated[Literal["SALE", "RETURN", "EXCHANGE"] | None, BeforeValidator(lambda v: _blank_none(_upper(v)))]
Detalization = Annotated[Literal["day", "week", "month", "year"], BeforeValidator(lambda v: _lower(v) or "day")]
Gender = Annotated[Literal["male", "female"] | None, BeforeValidator(lambda v: _blank_none(_lower(v)))]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Query(BaseModel):
    """Router query params: unknown params are ignored (cache busters etc.)."""
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class _Period(BaseModel):
    """start ≤ end and at most RANGE_MAX_DAYS. Missing ends are filled by the client (today)."""

    start_date: ReportDate = None
    end_date: ReportDate = None

    @model_validator(mode="after")
    def _check_period(self):
        s, e = self.start_date, self.end_date
        if s and e:
            if s > e:
                raise fail("billz_invalid_range", "end_date")
            if (e - s).days + 1 > RANGE_MAX_DAYS:
                raise fail("billz_range_too_long", "end_date")
        return self

    def period(self) -> tuple[str | None, str | None]:
        s, e = self.start_date, self.end_date
        return (s.isoformat() if s else None, e.isoformat() if e else None)


# ----------------------------------------------------------------------------- router bodies and queries


class BillzConnectIn(_In):
    secret_key: Secret


class ListQuery(_Query):
    q: Search = None
    page: Page = 1


class PeriodQuery(_Period):
    model_config = _Query.model_config


class SalesQuery(PeriodQuery):
    page: Page = 1


# ----------------------------------------------------------------------------- tool arguments


class SearchProductsArgs(_In):
    query: Search = None
    include_out_of_stock: Annotated[bool, BeforeValidator(lambda v: True if v is None else v)] = True
    page: Page = 1


class LowStockArgs(_In):
    threshold: Annotated[float, BeforeValidator(number_in(0, THRESHOLD_MAX, default=3))] = 3
    shop_name: ShopName = None


class SearchClientsArgs(_In):
    query: Search = None
    page: Page = 1


class GetClientArgs(_In):
    client_id: BillzId


class ListDebtsArgs(_In):
    status: DebtStatus = None
    query: Search = None
    page: Page = 1


class _PeriodArgs(_Period):
    model_config = _In.model_config

    shop_ids: ShopIds = None


class ListSalesArgs(_PeriodArgs):
    order_type: OrderType = None
    page: Page = 1


class SalesTotalsArgs(_PeriodArgs):
    pass


class SalesByShopArgs(_PeriodArgs):
    detalization: Detalization = "day"
    currency: Currency = None


class ProductSalesArgs(_PeriodArgs):
    limit: Annotated[int, BeforeValidator(int_in(1, PRODUCT_SALES_MAX, default=30))] = 30


class CreateClientArgs(_In):
    first_name: Annotated[str, BeforeValidator(lambda v: person_name(v, required=True))]
    last_name: Annotated[str | None, BeforeValidator(lambda v: person_name(v, required=False))] = None
    phone_number: Annotated[str | None, BeforeValidator(phone)] = None
    date_of_birth: Annotated[str | None, BeforeValidator(birth_date)] = None
    gender: Gender = None


class NoArgs(_In):
    pass


# ----------------------------------------------------------------------------- tool helper


def _field_of(err: dict) -> str:
    ctx_field = (err.get("ctx") or {}).get("field")
    if ctx_field:
        return str(ctx_field)
    loc = [str(p) for p in err.get("loc", ()) if isinstance(p, str)]
    return loc[0] if loc else "arguments"


def _message_of(err: dict) -> str:
    t = err.get("type", "")
    if t == "missing":
        return FIELD_MESSAGES["required"]
    if t == "extra_forbidden":
        return "unknown argument"
    return FIELD_MESSAGES.get(t) or err.get("msg") or "invalid value"


def parse_args(model: type[BaseModel], args: Any) -> Any:
    """Validate AI tool arguments; on failure an IntegrationError whose text names each bad field.

    Used as the tools' `validate=` hook (app.ai.tools.Tool.check), so the model gets
    "Error: invalid arguments for <tool>: phone_number: Enter a valid phone number. …"."""
    try:
        return model.model_validate(args if isinstance(args, dict) else {})
    except ValidationError as e:
        parts = []
        for err in e.errors():
            part = f"{_field_of(err)}: {_message_of(err)}"
            if part not in parts:
                parts.append(part)
        raise IntegrationError(400, "billz_invalid_request", "; ".join(parts[:5])) from None


def validator(model: type[BaseModel]):
    """`Tool(validate=...)`: the args checked and normalised (phone in E.164, ISO dates, lowercase ids)."""
    def validate(args: dict) -> dict:
        return parse_args(model, args).model_dump(mode="json", exclude_none=True)
    return validate
