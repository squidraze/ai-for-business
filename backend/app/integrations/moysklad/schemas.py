"""Input rules for МойСклад: HTTP bodies and query/path params, and the AI tools' arguments.

Everything that enters from outside is checked here, before a provider call. Field errors are
`PydanticCustomError(<code>)`; the 422 handler (app.lib.errors) turns them into `fields[<name>] = <code>`.
The tools validate their arguments through the same rules (`parse_tool_args`) and get the error back as text.
The mobile app mirrors these limits in moysklad.validation.ts.

Provider limits (github.com/moysklad/api-remap-1.2-doc): counterparty name / phone / email / actualAddress are
String(255), descriptions String(4096); list pages hold at most 1000 rows (100 with `expand`); an access token
from POST /security/token is 40 lowercase hex characters (we accept a wider safe charset).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated, Any, Literal

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from app.integrations.errors import IntegrationError, register_field_messages
from app.lib.errors import FIELD_MESSAGES

ID = "moysklad"

TOKEN_MIN = 20
TOKEN_MAX = 256
SEARCH_MAX = 200
OFFSET_MAX = 100_000
NAME_MAX = 255
PHONE_MAX = 32
PHONE_DIGITS_MIN = 5
PHONE_DIGITS_MAX = 15
EMAIL_MAX = 254
ADDRESS_MAX = 255
DESCRIPTION_MAX = 4096
POSITIONS_MAX = 100
QUANTITY_MAX = 1_000_000
PRICE_MAX = 1_000_000_000_000  # major units; ×100 stays an exact float
REPORT_MAX_DAYS = 366
YEAR_MIN, YEAR_MAX = 2000, 2100

COMPANY_TYPES = ("legal", "entrepreneur", "individual", "legalUZ", "entrepreneurUZ", "individualUZ")
ASSORTMENT_TYPES = ("product", "variant", "service", "bundle")
PERIODS = ("day", "week", "month")

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
UUID_PATTERN = _UUID_RE.pattern
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._\-]+$")
_PHONE_RE = re.compile(r"^\+?[0-9 ()\-.]+$")
_DIGITS_RE = re.compile(r"^[0-9]+$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_CONTROL_MULTILINE_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # keeps \t \n \r

register_field_messages({
    f"{ID}_invalid_token": "This doesn't look like a МойСклад access token",
    f"{ID}_invalid_id": "This is not a МойСклад id (UUID)",
    f"{ID}_invalid_inn": "Check the tax id: 9 digits (STIR), 10 or 12 digits (INN) or 14 digits (PINFL)",
    f"{ID}_date_order": "The start date must be on or before the end date",
    f"{ID}_range_too_long": f"The period can be at most {REPORT_MAX_DAYS} days",
})


def fail(code: str, message: str | None = None) -> PydanticCustomError:
    return PydanticCustomError(code, message or FIELD_MESSAGES.get(code, code))


# ----------------------------------------------------------------------------- primitive rules


def _text(v: Any, max_len: int, *, required: bool = False, multiline: bool = False) -> str | None:
    """Strip; empty → None (or `required`); reject control characters and over-long values."""
    if v is None:
        if required:
            raise fail("required")
        return None
    if not isinstance(v, str):
        raise fail("invalid", "Must be a string")
    v = v.strip()
    if not v:
        if required:
            raise fail("required")
        return None
    if (_CONTROL_MULTILINE_RE if multiline else _CONTROL_RE).search(v):
        raise fail("control_chars")
    if len(v) > max_len:
        raise fail("too_long", f"At most {max_len} characters")
    return v


def check_token(v: Any) -> str:
    v = _text(v, TOKEN_MAX + 7, required=True)
    if v.lower().startswith("bearer "):  # pasted with the header prefix
        v = v[7:].strip()
    if not (TOKEN_MIN <= len(v) <= TOKEN_MAX) or not _TOKEN_RE.match(v):
        raise fail(f"{ID}_invalid_token")  # never echo the secret back
    return v


def check_uuid(v: Any) -> str:
    if not isinstance(v, str) or not _UUID_RE.match(v.strip()):
        raise fail(f"{ID}_invalid_id")
    return v.strip().lower()


def search_query(v: Any) -> str | None:
    return _text(v, SEARCH_MAX)


def check_name(v: Any) -> str:
    return _text(v, NAME_MAX, required=True)


def optional_name(v: Any) -> str | None:
    return _text(v, NAME_MAX)


def check_phone(v: Any) -> str | None:
    if isinstance(v, int) and not isinstance(v, bool):
        v = str(v)
    v = _text(v, PHONE_MAX)
    if v is None:
        return None
    digits = re.sub(r"\D", "", v)
    if not _PHONE_RE.match(v) or not (PHONE_DIGITS_MIN <= len(digits) <= PHONE_DIGITS_MAX):
        raise fail("invalid_phone")
    return v


def check_email(v: Any) -> str | None:
    v = _text(v, EMAIL_MAX)
    if v is None:
        return None
    try:
        return validate_email(v, check_deliverability=False).normalized
    except EmailNotValidError:
        raise fail("invalid_email")


def check_inn(v: Any) -> str | None:
    if isinstance(v, int) and not isinstance(v, bool):
        v = str(v)
    v = _text(v, 32)
    if v is None:
        return None
    v = re.sub(r"[\s\-]", "", v)
    if not _DIGITS_RE.match(v) or len(v) not in (9, 10, 12, 14):
        raise fail(f"{ID}_invalid_inn")
    return v


# Which tax-id lengths each company type takes. UZ: STIR (9) goes to mod__requisites__uz.inn, PINFL (14) to
# mod__requisites__uz.pinfl; individualUZ has only PINFL. RU types are also used by regions without their own
# types, so they take 9, 10 or 12 digits.
INN_LENGTHS: dict[str | None, tuple[int, ...]] = {
    None: (9, 10, 12),
    "legal": (9, 10, 12),
    "entrepreneur": (9, 10, 12),
    "individual": (9, 10, 12),
    "legalUZ": (9,),
    "entrepreneurUZ": (9, 14),
    "individualUZ": (14,),
}


def check_address(v: Any) -> str | None:
    return _text(v, ADDRESS_MAX, multiline=True)


def check_description(v: Any) -> str | None:
    return _text(v, DESCRIPTION_MAX, multiline=True)


def check_offset(v: Any) -> int:
    if v is None or v == "":
        return 0
    if isinstance(v, bool):
        raise fail("invalid", "Must be an integer")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, str) and v.strip().lstrip("-").isdigit():
        v = int(v.strip())
    if not isinstance(v, int):
        raise fail("invalid", "Must be an integer")
    if not 0 <= v <= OFFSET_MAX:
        raise fail("out_of_range", f"Must be between 0 and {OFFSET_MAX}")
    return v


def _number(v: Any) -> float:
    if isinstance(v, bool) or v is None:
        raise fail("invalid", "Must be a number")
    if isinstance(v, str):
        try:
            v = float(v.strip().replace(",", "."))
        except ValueError:
            raise fail("invalid", "Must be a number")
    if not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
        raise fail("invalid", "Must be a number")
    return float(v)


def check_quantity(v: Any) -> float:
    v = _number(v)
    if not 0 < v <= QUANTITY_MAX:
        raise fail("out_of_range", f"Must be more than 0 and at most {QUANTITY_MAX}")
    return v


def check_price(v: Any) -> float | None:
    if v is None or v == "":
        return None
    v = _number(v)
    if not 0 <= v <= PRICE_MAX:
        raise fail("out_of_range", f"Must be between 0 and {PRICE_MAX}")
    return round(v, 2)


def _parse_day(v: str) -> date:
    if len(v) == 10:
        return date.fromisoformat(v)
    return datetime.fromisoformat(v.replace("Z", "+00:00")).date()


def check_date(v: Any) -> str | None:
    """YYYY-MM-DD or an ISO date-time; kept as typed (the client converts it to Moscow time)."""
    v = _text(v, 40)
    if v is None:
        return None
    try:
        day = _parse_day(v)
    except ValueError:
        raise fail("invalid_date", "Expected a date YYYY-MM-DD")
    if not YEAR_MIN <= day.year <= YEAR_MAX:
        raise fail("invalid_date", f"The year must be between {YEAR_MIN} and {YEAR_MAX}")
    return v


def check_period(v: Any) -> str:
    if v is None or v == "":
        return "day"
    if v not in PERIODS:
        raise fail("invalid", "Must be day, week or month")
    return v


def _check_range(date_from: str | None, date_to: str | None, max_days: int | None) -> None:
    start = _parse_day(date_from) if date_from else None
    end = _parse_day(date_to) if date_to else None
    if start and end and start > end:
        raise fail(f"{ID}_date_order")
    if max_days is not None:
        start = start or (end or date.today())
        end = end or date.today()
        if start <= end and (end - start).days > max_days:
            raise fail(f"{ID}_range_too_long")


Token = Annotated[str, BeforeValidator(check_token)]
Uuid = Annotated[str, BeforeValidator(check_uuid)]
SearchQuery = Annotated[str | None, BeforeValidator(search_query)]
Offset = Annotated[int, BeforeValidator(check_offset)]
DateStr = Annotated[str | None, BeforeValidator(check_date)]

_HTTP = ConfigDict(extra="forbid", str_strip_whitespace=True)
# Tool arguments are written by the model: unknown keys are ignored (they are never sent anywhere),
# every known key is checked.
_TOOL = ConfigDict(extra="ignore", str_strip_whitespace=True)


# ----------------------------------------------------------------------------- HTTP


class MoySkladConnectIn(BaseModel):
    model_config = _HTTP
    token: Token


# ----------------------------------------------------------------------------- tool arguments


class StockArgs(BaseModel):
    model_config = _TOOL
    query: SearchQuery = None
    only_in_stock: Annotated[bool, BeforeValidator(lambda v: v is True)] = False
    offset: Offset = 0


class SearchArgs(BaseModel):
    model_config = _TOOL
    query: SearchQuery = None
    offset: Offset = 0


class ListOrdersArgs(BaseModel):
    model_config = _TOOL
    query: SearchQuery = None
    date_from: DateStr = None
    date_to: DateStr = None
    offset: Offset = 0

    @model_validator(mode="after")
    def _range(self):
        try:
            _check_range(self.date_from, self.date_to, None)
        except PydanticCustomError as e:
            raise _at("date_from", e)
        return self


class GetOrderArgs(BaseModel):
    model_config = _TOOL
    order_id: Uuid


class SalesReportArgs(BaseModel):
    model_config = _TOOL
    date_from: DateStr = None
    date_to: DateStr = None

    @model_validator(mode="after")
    def _range(self):
        try:
            _check_range(self.date_from, self.date_to, REPORT_MAX_DAYS)
        except PydanticCustomError as e:
            raise _at("date_from", e)
        return self


class DashboardArgs(BaseModel):
    model_config = _TOOL
    period: Annotated[Literal["day", "week", "month"], BeforeValidator(check_period)] = "day"


class CreateCounterpartyArgs(BaseModel):
    model_config = _TOOL
    name: Annotated[str, BeforeValidator(check_name)]
    phone: Annotated[str | None, BeforeValidator(check_phone)] = None
    email: Annotated[str | None, BeforeValidator(check_email)] = None
    inn: Annotated[str | None, BeforeValidator(check_inn)] = None
    company_type: Annotated[
        Literal["legal", "entrepreneur", "individual", "legalUZ", "entrepreneurUZ", "individualUZ"] | None,
        BeforeValidator(lambda v: None if v in (None, "") else v),
    ] = None
    address: Annotated[str | None, BeforeValidator(check_address)] = None
    description: Annotated[str | None, BeforeValidator(check_description)] = None

    @model_validator(mode="after")
    def _inn_fits_type(self):
        if self.inn and len(self.inn) not in INN_LENGTHS[self.company_type]:
            raise _at("inn", fail(f"{ID}_invalid_inn", "Tax id length "
                                  f"{len(self.inn)} does not fit company_type {self.company_type or 'legal'}: "
                                  f"expected {' or '.join(map(str, INN_LENGTHS[self.company_type]))} digits"))
        return self


class OrderPosition(BaseModel):
    model_config = _TOOL
    id: Uuid
    type: Annotated[Literal["product", "variant", "service", "bundle"],
                    BeforeValidator(lambda v: "product" if v in (None, "") else v)] = "product"
    name: Annotated[str | None, BeforeValidator(optional_name)] = None
    quantity: Annotated[float, BeforeValidator(check_quantity)]
    price: Annotated[float | None, BeforeValidator(check_price)] = None


def _check_positions(v: Any) -> Any:
    if v is None:
        raise fail("required")
    if not isinstance(v, list):
        raise fail("invalid", "Must be a list of positions")
    if not v:
        raise fail("too_short", "Add at least one position")
    if len(v) > POSITIONS_MAX:
        raise fail("too_long", f"At most {POSITIONS_MAX} positions per order")
    return v


class CreateOrderArgs(BaseModel):
    model_config = _TOOL
    agent_id: Uuid
    agent_name: Annotated[str | None, BeforeValidator(optional_name)] = None
    positions: Annotated[list[OrderPosition], BeforeValidator(_check_positions)]
    description: Annotated[str | None, BeforeValidator(check_description)] = None


# ----------------------------------------------------------------------------- helpers


def _at(field: str, err: PydanticCustomError) -> PydanticCustomError:
    """A model-level error reported on one field (the 422 handler reads ctx.field)."""
    return PydanticCustomError(err.type, err.message(), {"field": field})


def _loc(loc: tuple) -> str:
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += ("." if out else "") + str(part)
    return out


def parse_tool_args(model: type[BaseModel], args: Any) -> BaseModel:
    """Validate a tool's arguments; a bad one comes back to the model as text, with no provider call."""
    try:
        return model.model_validate(args if args is not None else {})
    except ValidationError as e:
        parts = []
        for err in e.errors(include_url=False)[:5]:
            field = (err.get("ctx") or {}).get("field") or _loc(tuple(err.get("loc") or ())) or "arguments"
            msg = err.get("msg") or "invalid"
            if err.get("type") == "missing":
                msg = "required"
            parts.append(f"{field}: {msg}")
        raise IntegrationError(400, f"{ID}_invalid_request", "; ".join(parts)) from None



def tool_validator(model: type[BaseModel]):
    """`Tool(validate=...)`: checks the model's args before the approval card / the call and returns them
    normalised (stripped, typed, defaults filled) so the card shows exactly what will be sent."""

    def validate(args: dict) -> dict:
        return parse_tool_args(model, args).model_dump(exclude_none=True)

    return validate
