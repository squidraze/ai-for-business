"""Input rules for Bitrix24: HTTP bodies, query/path params and AI tool arguments.

Everything that comes from outside (the app, the model) is checked here before a single
request goes to the portal. Field errors are `PydanticCustomError(<code>, <message>)`; the
global 422 handler turns them into `fields[<name>] = <code>`. The mobile app mirrors the
same limits in `bitrix24.validation.ts`.

Limits: Bitrix24 does not document most of them; TITLE / NAME are varchar(255) in the CRM
tables, comments are TEXT. Ours are tighter so the model can't send megabytes.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Annotated, Any, Literal

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from app.integrations.errors import register_field_messages
from app.lib.errors import FIELD_MESSAGES
from app.lib.url_guard import UnsafeUrl, parse_public_url

TITLE_MAX = 255
NAME_MAX = 100
QUERY_MAX = 100
COMMENT_MAX = 10_000  # timeline comments and COMMENTS / DESCRIPTION fields
EMAIL_MAX = 254
START_MAX = 1_000_000  # paging offset; Bitrix pages by 50
AMOUNT_MAX = 1e13  # 10 trillion: enough for UZS
ID_RE = re.compile(r"^[1-9][0-9]{0,17}$")
CATEGORY_RE = re.compile(r"^[0-9]{1,9}$")
STAGE_RE = re.compile(r"^[A-Za-z0-9_:-]{1,50}$")  # NEW, C3:PREPARATION, C1:UC_AB12CD
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")  # ISO 4217
PHONE_RE = re.compile(r"^\+?[0-9]{7,15}$")  # E.164: at most 15 digits
# Inbound webhook: https://<portal>/rest/<user id>/<secret>/. Portals issue 16 lowercase alnum chars;
# be lenient within the URL-safe charset.
WEBHOOK_PATH_RE = re.compile(r"^/rest/([1-9][0-9]{0,9})/([A-Za-z0-9_-]{8,64})/?$")
# the sample call people paste whole: .../rest/1/abc/profile.json?x=1 → .../rest/1/abc/
_METHOD_SUFFIX_RE = re.compile(r"(/rest/[0-9]+/[A-Za-z0-9_-]+)/[A-Za-z0-9_.]+\.json(\?[^#]*)?$", re.I)
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_CTRL_MULTILINE_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # keeps \t \n \r

FIELD_CODES = {
    "bitrix24_invalid_webhook": "Paste the inbound webhook address: https://<portal>/rest/<id>/<code>/",
    "bitrix24_invalid_id": "Must be a positive whole number",
    "bitrix24_invalid_stage": "Not a valid stage id (letters, digits, _ : -)",
    "bitrix24_invalid_currency": "Use a 3-letter currency code, e.g. UZS or USD",
}
register_field_messages(FIELD_CODES)


def fail(code: str, message: str | None = None) -> PydanticCustomError:
    return PydanticCustomError(code, message or FIELD_MESSAGES.get(code, code))


# ----------------------------------------------------------------------------- webhook URL


def parse_webhook(raw: Any) -> str:
    """Canonical `https://host/rest/<id>/<token>/`. Raises UnsafeUrl (reason + human message).

    Static checks only; the caller still runs `ensure_public_host` before every request."""
    if raw is not None and not isinstance(raw, str):
        raise UnsafeUrl("malformed", "Paste the webhook address as text")
    s = (raw or "").strip()
    s = _METHOD_SUFFIX_RE.sub(r"\1/", s)
    if "#" in s:
        raise UnsafeUrl("malformed", "The address must not contain #")
    url = parse_public_url(s)  # https only, public domain, no userinfo / port / IP literal
    if url.query:
        raise UnsafeUrl("malformed", "The webhook address must not contain ?…")
    m = WEBHOOK_PATH_RE.match(url.path)
    if not m:
        raise UnsafeUrl("path", "Expected https://<portal>/rest/<id>/<code>/ — copy it from the portal's inbound webhook")
    return f"{url.origin}/rest/{m.group(1)}/{m.group(2)}/"


def _webhook(v: Any) -> str:
    try:
        return parse_webhook(v)
    except UnsafeUrl as e:
        if e.reason == "empty":
            raise fail("required")
        raise fail("bitrix24_invalid_webhook", e.message)


# ----------------------------------------------------------------------------- field helpers


def _text(v: Any, *, max_len: int, required: bool, multiline: bool = False) -> str | None:
    if v is None:
        if required:
            raise fail("required")
        return None
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        raise fail("invalid")
    s = str(v).strip()
    if not s:
        if required:
            raise fail("required")
        return None
    if (_CTRL_MULTILINE_RE if multiline else _CTRL_RE).search(s):
        raise fail("control_chars")
    if len(s) > max_len:
        raise fail("too_long", f"At most {max_len} characters")
    return s


def text(max_len: int, *, required: bool = False, multiline: bool = False):
    return BeforeValidator(lambda v: _text(v, max_len=max_len, required=required, multiline=multiline))


def _entity_id(v: Any, required: bool = True) -> str | None:
    if v is None or v == "":
        if required:
            raise fail("required")
        return None
    if isinstance(v, bool):
        raise fail("bitrix24_invalid_id")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    if not ID_RE.match(s):
        raise fail("bitrix24_invalid_id")
    return s


def _category(v: Any) -> str:
    if v is None or v == "":
        return "0"
    if isinstance(v, bool):
        raise fail("bitrix24_invalid_id")
    s = str(v).strip()
    if not CATEGORY_RE.match(s):
        raise fail("bitrix24_invalid_id")
    return str(int(s))


def _stage(v: Any) -> str | None:
    if v is None or v == "":
        return None
    if not isinstance(v, str) or not STAGE_RE.match(v.strip()):
        raise fail("bitrix24_invalid_stage")
    return v.strip()


def _currency(v: Any) -> str | None:
    if v is None or v == "":
        return None
    if not isinstance(v, str) or not CURRENCY_RE.match(v.strip().upper()):
        raise fail("bitrix24_invalid_currency")
    return v.strip().upper()


def _amount(v: Any) -> float | int | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise fail("invalid")
    if isinstance(v, str):
        try:
            v = float(v.strip().replace(" ", "").replace(",", "."))
        except ValueError:
            raise fail("invalid")
    if not isinstance(v, (int, float)) or not math.isfinite(v):
        raise fail("invalid")
    if v < 0 or v > AMOUNT_MAX:
        raise fail("out_of_range", f"Must be between 0 and {AMOUNT_MAX:.0f}")
    return v


def _phone(v: Any) -> str | None:
    s = _text(v, max_len=32, required=False)
    if s is None:
        return None
    compact = re.sub(r"[\s().-]", "", s)
    if not PHONE_RE.match(compact):
        raise fail("invalid_phone")
    return compact


def _email(v: Any) -> str | None:
    s = _text(v, max_len=EMAIL_MAX, required=False)
    if s is None:
        return None
    try:
        validate_email(s, check_deliverability=False)
    except EmailNotValidError:
        raise fail("invalid_email")
    return s


def _deadline(v: Any) -> str | None:
    s = _text(v, max_len=40, required=False)
    if s is None:
        return None
    try:
        parsed: date | datetime = date.fromisoformat(s) if len(s) == 10 else datetime.fromisoformat(s)
    except ValueError:
        raise fail("invalid_date", "Use an ISO 8601 date-time, e.g. 2026-11-25T18:00:00+05:00")
    if not 2000 <= parsed.year <= 2100:
        raise fail("invalid_date", "The date must be between 2000 and 2100")
    return s  # Bitrix reads ISO 8601 as is; keep the offset the model gave


def _start(v: Any) -> int:
    if v is None or v == "":
        return 0
    if isinstance(v, bool):
        raise fail("invalid")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    try:
        n = v if isinstance(v, int) else int(str(v).strip())
    except ValueError:
        raise fail("invalid")
    if not 0 <= n <= START_MAX:
        raise fail("out_of_range", f"Must be between 0 and {START_MAX}")
    return n


def _flag(v: Any, default: bool) -> bool:
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("true", "false", "1", "0", "yes", "no"):
        return v.strip().lower() in ("true", "1", "yes")
    if isinstance(v, int) and v in (0, 1):
        return bool(v)
    raise fail("invalid")


EntityId = Annotated[str, BeforeValidator(_entity_id)]
OptEntityId = Annotated[str | None, BeforeValidator(lambda v: _entity_id(v, required=False))]
Title = Annotated[str, text(TITLE_MAX, required=True)]
OptTitle = Annotated[str | None, text(TITLE_MAX)]
QueryText = Annotated[str | None, text(QUERY_MAX)]
SearchQuery = Annotated[str, text(QUERY_MAX, required=True)]
LongText = Annotated[str | None, text(COMMENT_MAX, multiline=True)]
CommentText = Annotated[str, text(COMMENT_MAX, required=True, multiline=True)]
PersonName = Annotated[str | None, text(NAME_MAX)]
Stage = Annotated[str | None, BeforeValidator(_stage)]
Currency = Annotated[str | None, BeforeValidator(_currency)]
Amount = Annotated[float | int | None, BeforeValidator(_amount)]
Phone = Annotated[str | None, BeforeValidator(_phone)]
Email = Annotated[str | None, BeforeValidator(_email)]
Deadline = Annotated[str | None, BeforeValidator(_deadline)]
Start = Annotated[int, BeforeValidator(_start)]
Category = Annotated[str, BeforeValidator(_category)]


def check_query(v: str | None) -> str | None:
    """For `?q=` query params (FastAPI AfterValidator)."""
    return _text(v, max_len=QUERY_MAX, required=False)


def check_start(v: int) -> int:
    """For `?start=` (FastAPI AfterValidator)."""
    return _start(v)


def check_entity_id(v: str) -> str:
    """For `{deal_id}` path params: digits only, nothing like `../` or `?x=` reaches the portal."""
    return _entity_id(v)  # type: ignore[return-value]


# ----------------------------------------------------------------------------- HTTP bodies


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BitrixConnectIn(_Body):
    webhook_url: Annotated[str, BeforeValidator(_webhook)]


class CommentIn(_Body):
    text: CommentText


# ----------------------------------------------------------------------------- AI tool arguments
# Extra keys are ignored (models often add harmless ones); every known key is checked.


class _Args(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ListDealsArgs(_Args):
    query: QueryText = None
    stage_id: Stage = None
    start: Start = 0


class GetDealArgs(_Args):
    deal_id: EntityId


class ListLeadsArgs(_Args):
    query: QueryText = None
    start: Start = 0


class GetLeadArgs(_Args):
    lead_id: EntityId


class SearchArgs(_Args):
    query: SearchQuery


class DealStagesArgs(_Args):
    category_id: Category = "0"


class ListTasksArgs(_Args):
    query: QueryText = None
    only_mine: Annotated[bool, BeforeValidator(lambda v: _flag(v, True))] = True


class CreateLeadArgs(_Args):
    title: Title
    name: PersonName = None
    phone: Phone = None
    email: Email = None
    comments: LongText = None
    opportunity: Amount = None


class CreateDealArgs(_Args):
    title: Title
    opportunity: Amount = None
    currency: Currency = None
    stage_id: Stage = None
    contact_id: OptEntityId = None
    company_id: OptEntityId = None
    comments: LongText = None


UPDATABLE = ("title", "stage_id", "opportunity", "currency", "comments")


class UpdateDealArgs(_Args):
    deal_id: EntityId
    title: OptTitle = None
    stage_id: Stage = None
    opportunity: Amount = None
    currency: Currency = None
    comments: LongText = None

    @model_validator(mode="after")
    def _something_to_change(self):
        if all(getattr(self, k) is None for k in UPDATABLE):
            raise fail("invalid", f"Nothing to update; allowed fields: {', '.join(UPDATABLE)}")
        return self


class AddCommentArgs(_Args):
    entity: Literal["deal", "lead", "contact", "company"]
    entity_id: EntityId
    text: CommentText


class CreateTaskArgs(_Args):
    title: Title
    description: LongText = None
    deadline: Deadline = None


def describe_errors(e: ValidationError) -> str:
    """`field: message; field: message` for the model (never echoes the raw value)."""
    parts = []
    for err in e.errors(include_input=False):
        loc = ".".join(str(p) for p in err.get("loc", ()))
        t = err.get("type", "")
        if t == "missing":
            msg = FIELD_MESSAGES["required"]
        elif t == "literal_error":
            msg = err.get("msg", "Invalid value")
        else:
            msg = err.get("msg") or FIELD_MESSAGES.get(t, "Invalid value")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "Invalid arguments"

