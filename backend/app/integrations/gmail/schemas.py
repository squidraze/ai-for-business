"""Gmail request schemas: the validation boundary for the router and the AI tools.

Every value that reaches Gmail goes through these rules first (the mobile app mirrors
them in gmail.validation.ts). Field errors are `PydanticCustomError(<code>)`; the 422
handler turns them into `fields[<name>] = <code>`. Generic codes (`required`, `too_long`,
`control_chars`, `invalid_email`...) are shared; Gmail-only ones start with `gmail_`.
"""

from __future__ import annotations

import re
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.utils import getaddresses
from typing import Annotated, Any

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.integrations.errors import IntegrationError, register_field_messages
from app.lib.errors import FIELD_MESSAGES

# Gmail message/thread ids are lowercase hex (16 chars today); 32 leaves headroom. They go
# into the provider URL path, so nothing but hex may pass (no `/`, `..`, `?`, `%`).
ID_PATTERN = r"^[0-9a-fA-F]{1,32}$"
ID_MAX = 32
# Gmail page tokens are opaque digits/letters; label ids are INBOX, SENT, CATEGORY_SOCIAL, Label_12...
PAGE_TOKEN_PATTERN = r"^[A-Za-z0-9_-]{1,256}$"
LABEL_PATTERN = r"^[A-Za-z0-9_-]{1,100}$"
QUERY_MAX = 500
MAX_RESULTS_MAX = 50

EMAIL_MAX = 254  # RFC 5321 path limit
DISPLAY_NAME_MAX = 100
RECIPIENTS_MAX = 50  # to + cc + bcc together, after de-duplication
ADDRESS_FIELD_MAX = 10_000  # raw text of one of to / cc / bcc
# RFC 5322 caps a line at 998 chars including "Subject: "; an unbreakable ASCII run is not
# folded, so leave room for the header name.
SUBJECT_MAX = 900
BODY_MAX_BYTES = 1_000_000  # 1 MB of UTF-8 text

# OAuth callback (Google -> our server)
OAUTH_CODE_MAX = 2048
OAUTH_STATE_MAX = 2048
OAUTH_CODE_RE = re.compile(r"^[A-Za-z0-9/._~%+-]{1,2048}$")
OAUTH_STATE_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
OAUTH_ERROR_RE = re.compile(r"^[a-z0-9_]{1,64}$")

_ID_RE = re.compile(ID_PATTERN)
_PAGE_TOKEN_RE = re.compile(PAGE_TOKEN_PATTERN)
_LABEL_RE = re.compile(LABEL_PATTERN)
# Any C0 control char, DEL and C1 controls. Body text additionally allows \t \n \r.
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_BODY_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

register_field_messages({
    "gmail_invalid_id": "Invalid Gmail id",
    "gmail_too_many_recipients": f"At most {RECIPIENTS_MAX} recipients per email",
})


def fail(code: str, field: str | None = None) -> PydanticCustomError:
    return PydanticCustomError(code, FIELD_MESSAGES.get(code, code), {"field": field} if field else None)


def _as_str(v: Any) -> str:
    if v is None:
        raise fail("required")
    if not isinstance(v, str):
        raise fail("invalid")
    return v


# --------------------------------------------------------------------------- single fields


def check_id(v: Any) -> str:
    v = _as_str(v)  # not stripped: "a1 " is not an id
    if not v:
        raise fail("required")
    if len(v) > ID_MAX or not _ID_RE.fullmatch(v):
        raise fail("gmail_invalid_id")
    return v


def _optional_token(v: Any, regex: re.Pattern, max_len: int) -> str | None:
    if v is None:
        return None
    v = _as_str(v).strip()
    if not v:
        return None
    if len(v) > max_len:
        raise fail("too_long")
    if not regex.fullmatch(v):
        raise fail("invalid")
    return v


def check_query(v: Any) -> str | None:
    """Gmail search syntax passes through as is (from:, is:unread, "quotes", -x, OR...)."""
    if v is None:
        return None
    v = _as_str(v)
    if _CTRL_RE.search(v):
        raise fail("control_chars")
    v = v.strip()
    if not v:
        return None
    if len(v) > QUERY_MAX:
        raise fail("too_long")
    return v


def check_subject(v: Any) -> str:
    if v is None:
        return ""
    v = _as_str(v)
    if _CTRL_RE.search(v):  # CR/LF here would inject headers
        raise fail("control_chars")
    v = v.strip()
    if len(v) > SUBJECT_MAX:
        raise fail("too_long")
    return v


def check_body(v: Any) -> str:
    """Plain text, line breaks kept. Must have something besides whitespace.

    Errors name the field explicitly: the 422 handler drops "body" from error locations
    (it is also the request-body marker), so a field called `body` would vanish otherwise."""
    if v is None:
        raise fail("required", "body")
    if not isinstance(v, str):
        raise fail("invalid", "body")
    if not v.strip():
        raise fail("required", "body")
    if _BODY_CTRL_RE.search(v):
        raise fail("control_chars", "body")
    if len(v.encode("utf-8", errors="replace")) > BODY_MAX_BYTES:
        raise fail("too_long", "body")
    return v.strip("\r\n")


def _format(name: str, addr: str) -> str:
    try:
        return str(Address(display_name=name, addr_spec=addr)) if name else addr
    except (ValueError, IndexError, HeaderParseError):
        raise fail("invalid_email")


def _one_address(name: str, addr: str) -> tuple[str, str]:
    """One parsed (name, address) pair -> normalised (header text, lowercase key)."""
    addr = addr.strip()
    if not addr or len(addr) > EMAIL_MAX:
        raise fail("invalid_email")
    try:
        addr = validate_email(addr, check_deliverability=False).normalized
    except EmailNotValidError:
        raise fail("invalid_email")
    name = name.strip()
    if len(name) > DISPLAY_NAME_MAX:
        raise fail("too_long")
    return _format(name, addr), addr.lower()


_EMPTY_SEGMENTS = re.compile(r"^[\s,]+|[\s,]+$|,(?=\s*,)")


def _parse_addresses(v: Any) -> list[tuple[str, str]]:
    """A comma/semicolon separated string, or a list of such strings -> (name, address) pairs."""
    if v is None:
        return []
    if isinstance(v, str):
        items = [v]
    elif isinstance(v, (list, tuple)):
        if len(v) > RECIPIENTS_MAX:
            raise fail("gmail_too_many_recipients")
        items = list(v)
    else:
        raise fail("invalid")
    out: list[tuple[str, str]] = []
    for item in items:
        if not isinstance(item, str):
            raise fail("invalid")
        if len(item) > ADDRESS_FIELD_MAX:
            raise fail("too_long")
        if _CTRL_RE.search(item):  # CR/LF would inject headers
            raise fail("control_chars")
        text = _EMPTY_SEGMENTS.sub("", item.replace(";", ","))
        if not text:
            continue
        # getaddresses keeps "Doe, J" <j@x.com> together; on any syntax error it returns ('', '')
        pairs = getaddresses([text])
        if any(not addr for _, addr in pairs):
            raise fail("invalid_email")
        out.extend(pairs)
        if len(out) > RECIPIENTS_MAX:
            raise fail("gmail_too_many_recipients")
    return out


def check_addresses(v: Any) -> list[str]:
    """Validated, normalised, de-duplicated header values ('a@x.com', 'Bob <b@x.com>')."""
    out: list[str] = []
    seen: set[str] = set()
    for name, addr in _parse_addresses(v):
        text, key = _one_address(name, addr)
        if key not in seen:
            seen.add(key)
            out.append(text)
    return out


def bare(address: str) -> str:
    """Lowercase address of a header value made by check_addresses."""
    return getaddresses([address])[0][1].lower()


# --------------------------------------------------------------------------- models

def check_page_token(v: Any) -> str | None:
    return _optional_token(v, _PAGE_TOKEN_RE, 256)


def check_label(v: Any) -> str | None:
    return _optional_token(v, _LABEL_RE, 100)


def _max_results(default: int):
    def check(v: Any) -> int:
        if v is None or v == "":
            return default
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise fail("invalid")
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise fail("invalid")
        if isinstance(v, float) and v != n:
            raise fail("invalid")
        if not 1 <= n <= MAX_RESULTS_MAX:
            raise fail("out_of_range")
        return n

    return check


GmailId = Annotated[str, BeforeValidator(check_id)]
Query_ = Annotated[str | None, BeforeValidator(check_query)]
PageToken = Annotated[str | None, BeforeValidator(check_page_token)]
Label = Annotated[str | None, BeforeValidator(check_label)]
Subject = Annotated[str, BeforeValidator(check_subject)]
Body = Annotated[str, BeforeValidator(check_body)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ThreadsQuery(BaseModel):
    """GET /gmail/threads query string (unknown query params are ignored)."""

    model_config = ConfigDict(extra="ignore")

    q: Query_ = None
    page_token: PageToken = None
    label: Label = "INBOX"  # "" = all mail
    max_results: Annotated[int, BeforeValidator(_max_results(20))] = 20


class SendEmailIn(_Strict):
    to: list[str]
    cc: list[str] = Field(default_factory=list)
    bcc: list[str] = Field(default_factory=list)
    subject: Subject = ""
    body: Body = Field(default=None, validate_default=True)  # missing -> fields.body = required

    @field_validator("to", mode="before")
    @classmethod
    def _to(cls, v):
        out = check_addresses(v)
        if not out:
            raise fail("required")
        return out

    @field_validator("cc", "bcc", mode="before")
    @classmethod
    def _copies(cls, v):
        return check_addresses(v)

    @model_validator(mode="after")
    def _across_fields(self):
        # one recipient appears once: To wins over Cc, Cc over Bcc
        seen = {bare(a) for a in self.to}
        self.cc = [a for a in self.cc if bare(a) not in seen]
        seen |= {bare(a) for a in self.cc}
        self.bcc = [a for a in self.bcc if bare(a) not in seen]
        if len(self.to) + len(self.cc) + len(self.bcc) > RECIPIENTS_MAX:
            raise PydanticCustomError("gmail_too_many_recipients", FIELD_MESSAGES["gmail_too_many_recipients"],
                                      {"field": "to"})
        return self


class ReplyIn(_Strict):
    body: Body = Field(default=None, validate_default=True)


class ThreadIdIn(_Strict):
    thread_id: GmailId


class ReplyToolIn(ReplyIn):
    thread_id: GmailId


class ListThreadsToolIn(_Strict):
    query: Query_ = None
    page_token: PageToken = None
    label: Label = None
    max_results: Annotated[int, BeforeValidator(_max_results(15))] = 15


# --------------------------------------------------------------------------- tool args


def tool_args(model: type[BaseModel], args: Any) -> BaseModel:
    """Validate AI tool arguments with the same rules as the API.

    A failure becomes `gmail_invalid_request` with "<field>: <reason>" text, which
    app.ai.tools.execute hands back to the model instead of calling Gmail."""
    if not isinstance(args, dict):
        raise IntegrationError(400, "gmail_invalid_request", "arguments must be a JSON object")
    try:
        return model.model_validate(args)
    except ValidationError as e:
        reasons = []
        for err in e.errors(include_url=False):
            field = (".".join(str(p) for p in err.get("loc", ()) if isinstance(p, str))
                     or (err.get("ctx") or {}).get("field") or "arguments")
            code = err.get("type", "")
            msg = FIELD_MESSAGES.get(code) or err.get("msg") or code
            if code == "extra_forbidden":
                msg = "unknown argument"
            elif code == "missing":
                msg = "This field is required"
            reasons.append(f"{field}: {msg}")
        raise IntegrationError(400, "gmail_invalid_request", "; ".join(reasons)) from None
