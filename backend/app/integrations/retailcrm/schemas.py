"""Input rules for RetailCRM: HTTP bodies, query/path params and AI tool arguments.

Everything that comes from outside (the app, the model) passes through these types before the client
builds a provider request. Field errors are `PydanticCustomError(<code>, <English message>)`; the 422
handler (app/lib/errors.py) turns them into `fields[<name>] = <code>`, and the AI tools turn them into
text for the model (`tool_args_error`). The mobile app mirrors the limits in `retailcrm.validation.ts`.

Limits from the API v5 docs where they exist (a note is 1–2000 characters, list `limit` ∈ {20, 50, 100},
`page` ≥ 1); the rest are our caps so nothing unbounded reaches RetailCRM.
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Annotated, Any

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from app.integrations.errors import register_field_messages
from app.lib.errors import FIELD_MESSAGES
from app.lib.url_guard import UnsafeUrl, parse_public_url

URL_MAX = 300
KEY_MIN = 16
KEY_MAX = 128
ID_MAX_DIGITS = 12
NUMBER_MAX = 40
CODE_MAX = 64  # status / site codes
QUERY_MAX = 255
NAME_MAX = 100
EMAIL_MAX = 254
PHONE_RAW_MAX = 32
PHONE_DIGITS_MIN = 5
PHONE_DIGITS_MAX = 15  # E.164
NOTE_MAX = 2000  # documented: 1–2000 characters
COMMENT_MAX = 2000
PRODUCT_NAME_MAX = 255
ITEMS_MAX = 50
STATUSES_MAX = 20
QTY_MAX = 100_000
PRICE_MAX = 1_000_000_000_000
PAGE_MAX = 1000

# RetailCRM generates keys of letters and digits; allow `_` / `-` too, never spaces or other symbols.
KEY_RE = re.compile(rf"^[A-Za-z0-9_-]{{{KEY_MIN},{KEY_MAX}}}$")
_ID_RE = re.compile(rf"^[1-9][0-9]{{0,{ID_MAX_DIGITS - 1}}}$")
_CODE_RE = re.compile(rf"^[A-Za-z0-9_-]{{1,{CODE_MAX}}}$")
_NUMBER_RE = re.compile(rf"^[0-9A-Za-zА-Яа-яЁё_./#-]{{1,{NUMBER_MAX}}}$")
_PHONE_RE = re.compile(r"^\+?[0-9 ().-]+$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_CTRL_MULTILINE_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # keeps \t \n \r

register_field_messages({
    "retailcrm_invalid_url": "Enter your RetailCRM address, e.g. https://name.retailcrm.ru",
    "retailcrm_invalid_key": "Paste the API key from RetailCRM: Settings → Integration → API keys",
    "retailcrm_invalid_id": "Must be a numeric internal id",
    "retailcrm_invalid_number": "Not a valid order number",
    "retailcrm_invalid_code": "Use a code of letters, digits, - or _",
    "retailcrm_item_needs_product": "Give offer_id or product_name for each item",
    "retailcrm_nothing_to_create": "Give a customer (customer_id or name / phone) and/or items",
})


def fail(code: str, message: str | None = None, field: str | None = None) -> PydanticCustomError:
    return PydanticCustomError(code, message or FIELD_MESSAGES.get(code, code), {"field": field} if field else None)


# ----------------------------------------------------------------------------- scalar rules


def _text(v: Any, max_len: int, *, required: bool = False, multiline: bool = False) -> str | None:
    """Strip; empty → None (or `required`); no control characters; at most `max_len` characters."""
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
    if (_CTRL_MULTILINE_RE if multiline else _CTRL_RE).search(v):
        raise fail("control_chars")
    if len(v) > max_len:
        raise fail("too_long", f"At most {max_len} characters")
    return v


def check_id(v: Any) -> str:
    """Internal RetailCRM ids go into URL paths: digits only, so nothing like `../` or `?x=` gets in."""
    if isinstance(v, bool):
        raise fail("retailcrm_invalid_id")
    if isinstance(v, int):
        v = str(v)
    if v is None or (isinstance(v, str) and not v.strip()):
        raise fail("required")
    if not isinstance(v, str) or not _ID_RE.match(v.strip()):
        raise fail("retailcrm_invalid_id")
    return v.strip()


def _opt_id(v: Any) -> str | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    return check_id(v)


def check_number(v: Any) -> str | None:
    """An order number as people see it: `1234`, `1234A`, `A-100/2`."""
    if isinstance(v, int) and not isinstance(v, bool):
        v = str(v)
    v = _text(v, NUMBER_MAX)
    if v is not None and not _NUMBER_RE.match(v):
        raise fail("retailcrm_invalid_number")
    return v


def check_code(v: Any) -> str | None:
    v = _text(v, CODE_MAX)
    if v is not None and not _CODE_RE.match(v):
        raise fail("retailcrm_invalid_code")
    return v


def _required_code(v: Any) -> str:
    v = check_code(v)
    if v is None:
        raise fail("required")
    return v


def check_phone(v: Any) -> str | None:
    """`+998 (90) 123-45-67` → `+998901234567`; 5–15 digits."""
    if isinstance(v, int) and not isinstance(v, bool):
        v = str(v)
    v = _text(v, PHONE_RAW_MAX)
    if v is None:
        return None
    if not _PHONE_RE.match(v):
        raise fail("invalid_phone")
    digits = re.sub(r"\D", "", v)
    if not PHONE_DIGITS_MIN <= len(digits) <= PHONE_DIGITS_MAX:
        raise fail("invalid_phone")
    return ("+" if v.startswith("+") else "") + digits


def check_email(v: Any) -> str | None:
    v = _text(v, EMAIL_MAX)
    if v is None:
        return None
    try:
        validate_email(v, check_deliverability=False)
    except EmailNotValidError:
        raise fail("invalid_email") from None
    return v


def check_date(v: Any) -> str | None:
    """`YYYY-MM-DD` (a datetime is cut to its date) → a real calendar date."""
    v = _text(v, 40)
    if v is None:
        return None
    if not re.match(r"^\d{4}-\d{2}-\d{2}([T ].*)?$", v):
        raise fail("invalid_date", "Use YYYY-MM-DD")
    try:
        return date.fromisoformat(v[:10]).isoformat()
    except ValueError:
        raise fail("invalid_date", "Use YYYY-MM-DD") from None


def _number(v: Any) -> float:
    if isinstance(v, bool):
        raise fail("invalid", "Must be a number")
    if isinstance(v, str):
        v = v.strip().replace(",", ".")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise fail("invalid", "Must be a number") from None
    if not math.isfinite(f):
        raise fail("invalid", "Must be a finite number")
    return f


def check_quantity(v: Any) -> float:
    if v is None or v == "":
        return 1.0
    f = _number(v)
    if not 0 < f <= QTY_MAX:
        raise fail("out_of_range", f"Quantity must be more than 0 and at most {QTY_MAX}")
    return f


def check_price(v: Any) -> float | None:
    if v is None or v == "":
        return None
    f = _number(v)
    if not 0 <= f <= PRICE_MAX:
        raise fail("out_of_range", "Price must be 0 or more")
    return f


def check_page(v: Any) -> int:
    if v is None or v == "":
        return 1
    if isinstance(v, bool):
        raise fail("invalid", "Must be a whole number")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, str) and re.fullmatch(r"\s*-?\d{1,9}\s*", v):
        v = int(v)
    if not isinstance(v, int):
        raise fail("invalid", "Must be a whole number")
    if not 1 <= v <= PAGE_MAX:
        raise fail("out_of_range", f"Page must be 1 to {PAGE_MAX}")
    return v


def check_statuses(v: Any) -> list[str] | None:
    """One status code or a list of them (group codes end with `-group`)."""
    if v is None or v == "" or v == []:
        return None
    values = [v] if isinstance(v, str) else v
    if not isinstance(values, list):
        raise fail("invalid", "Must be a status code or a list of codes")
    if len(values) > STATUSES_MAX:
        raise fail("too_long", f"At most {STATUSES_MAX} statuses")
    out = [c for c in (check_code(x) for x in values) if c]
    return out or None


def check_query(v: Any) -> str | None:
    return _text(v, QUERY_MAX)


def _name(v: Any) -> str | None:
    return _text(v, NAME_MAX)


def _required_name(v: Any) -> str:
    return _text(v, NAME_MAX, required=True)  # type: ignore[return-value]


def _comment(v: Any) -> str | None:
    return _text(v, COMMENT_MAX, multiline=True)


def _note(v: Any) -> str:
    return _text(v, NOTE_MAX, required=True, multiline=True)  # type: ignore[return-value]


Id = Annotated[str, BeforeValidator(check_id)]
OptId = Annotated[str | None, BeforeValidator(_opt_id)]
OrderNumber = Annotated[str | None, BeforeValidator(check_number)]
Code = Annotated[str | None, BeforeValidator(check_code)]
RequiredCode = Annotated[str, BeforeValidator(_required_code)]
Statuses = Annotated[list[str] | None, BeforeValidator(check_statuses)]
SearchText = Annotated[str | None, BeforeValidator(check_query)]
Name = Annotated[str | None, BeforeValidator(_name)]
RequiredName = Annotated[str, BeforeValidator(_required_name)]
Phone = Annotated[str | None, BeforeValidator(check_phone)]
Email = Annotated[str | None, BeforeValidator(check_email)]
Day = Annotated[str | None, BeforeValidator(check_date)]
Comment = Annotated[str | None, BeforeValidator(_comment)]
NoteText = Annotated[str, BeforeValidator(_note)]
Page = Annotated[int, BeforeValidator(check_page)]
Quantity = Annotated[float, BeforeValidator(check_quantity)]
Price = Annotated[float | None, BeforeValidator(check_price)]


def check_url(v: Any) -> str:
    """The system address → `https://<host>` through the shared SSRF guard (static checks only)."""
    if v is None:
        raise fail("required")
    if not isinstance(v, str):
        raise fail("invalid", "Must be a string")
    if len(v.strip()) > URL_MAX:
        raise fail("too_long", f"At most {URL_MAX} characters")
    try:
        return parse_public_url(v).origin
    except UnsafeUrl as e:
        if e.reason == "empty":
            raise fail("required") from None
        raise fail("retailcrm_invalid_url", e.message) from None


def check_api_key(v: Any) -> str:
    """Never echoed back: the messages don't contain the value."""
    if v is None:
        raise fail("required")
    if not isinstance(v, str):
        raise fail("invalid", "Must be a string")
    v = v.strip()
    if not v:
        raise fail("required")
    if len(v) > KEY_MAX:
        raise fail("too_long", f"At most {KEY_MAX} characters")
    if not KEY_RE.match(v):
        raise fail("retailcrm_invalid_key")
    return v


# ----------------------------------------------------------------------------- HTTP bodies


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RetailcrmConnectIn(_Body):
    url: Annotated[str, BeforeValidator(check_url)]
    api_key: Annotated[str, BeforeValidator(check_api_key)]


class NoteIn(_Body):
    text: NoteText


# ----------------------------------------------------------------------------- AI tool arguments
# Extra keys the model invents are ignored rather than refused; every known key is checked.


class _Args(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class ListOrdersArgs(_Args):
    query: SearchText = None
    number: OrderNumber = None
    customer: SearchText = None
    status: Statuses = None
    created_from: Day = None
    created_to: Day = None
    page: Page = 1

    @model_validator(mode="after")
    def _range(self):
        if self.created_from and self.created_to and self.created_from > self.created_to:
            raise fail("invalid_date", "created_from is after created_to", field="created_to")
        return self


class GetOrderArgs(_Args):
    order_id: OptId = None
    number: OrderNumber = None


class SearchArgs(_Args):
    query: SearchText = None
    page: Page = 1


class CustomerIdArgs(_Args):
    customer_id: Id


class OrderItemArgs(_Args):
    offer_id: OptId = None
    product_name: Annotated[str | None, BeforeValidator(lambda v: _text(v, PRODUCT_NAME_MAX))] = None
    quantity: Quantity = 1.0
    price: Price = None

    @model_validator(mode="after")
    def _product(self):
        if not self.offer_id and not self.product_name:
            raise fail("retailcrm_item_needs_product")
        return self


class CreateOrderArgs(_Args):
    customer_id: OptId = None
    first_name: Name = None
    last_name: Name = None
    phone: Phone = None
    email: Email = None
    items: Annotated[list[OrderItemArgs], Field(max_length=ITEMS_MAX)] = []
    status: Code = None
    customer_comment: Comment = None
    manager_comment: Comment = None
    site: Code = None

    @model_validator(mode="after")
    def _something(self):
        if not (self.customer_id or self.first_name or self.last_name or self.phone or self.email or self.items):
            raise fail("retailcrm_nothing_to_create")
        return self


class ChangeStatusArgs(_Args):
    order_id: Id
    status: RequiredCode
    comment: Comment = None


class NoteArgs(_Args):
    customer_id: Id
    text: NoteText


class CreateCustomerArgs(_Args):
    first_name: RequiredName
    last_name: Name = None
    phone: Phone = None
    email: Email = None
    site: Code = None


def _problems(e: ValidationError) -> tuple[list[str], list[str]]:
    """(missing argument names, "<loc>: <message>" parts). Never echoes the offending values."""
    errs = e.errors(include_input=False, include_url=False)
    missing = [".".join(str(p) for p in err["loc"]) for err in errs if err.get("type") == "missing"]
    parts = []
    for err in errs[:8]:
        loc = ".".join(str(p) for p in err.get("loc", ())) or "arguments"
        msg = err.get("msg") or "invalid value"
        if err.get("type") == "too_long" and isinstance(err.get("ctx"), dict) and "max_length" in err["ctx"]:
            msg = f"At most {err['ctx']['max_length']} entries"
        parts.append(f"{loc}: {msg}")
    return (missing if len(missing) == len(errs) else []), parts


def tool_args_error(e: ValidationError) -> str:
    """Validation errors as text for the model."""
    missing, parts = _problems(e)
    if missing:
        return f"Error: missing required argument {', '.join(missing)}."
    return ("Error: invalid arguments — " + "; ".join(parts) + ".")[:1500]


def validator_for(model: type[BaseModel]):
    """`Tool(validate=...)`: normalised args, or KeyError (missing) / ValueError (invalid) with a clear message.
    The runner calls it before the approval card is built, so a card always shows checked values."""

    def validate(args: dict) -> dict:
        try:
            return model.model_validate(args if isinstance(args, dict) else {}).model_dump(exclude_none=True)
        except ValidationError as e:
            missing, parts = _problems(e)
            if missing:
                raise KeyError(", ".join(missing)) from None
            raise ValueError("; ".join(parts)[:1400]) from None

    return validate
