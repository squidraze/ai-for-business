"""Request models and field rules for the Telegram (full account) endpoints and AI tools.

Every value that comes from outside (the app, the AI model) goes through these rules before
anything reaches Telethon. The mobile app mirrors them in `telegram.validation.ts`.

A few empty values are let through on purpose (an empty phone, code, password or message text): the
client answers them with its own 400 codes (`telegram_phone_required`, `telegram_code_required`,
`telegram_password_missing`, `telegram_empty_message`) that the app already handles.
"""

import re
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError
from pydantic_core import PydanticCustomError

from app.integrations.errors import IntegrationError, register_field_messages
from app.lib.errors import FIELD_MESSAGES

ID = "telegram"

PHONE_MIN_DIGITS = 7
PHONE_MAX_DIGITS = 15  # E.164
CODE_RE = re.compile(r"^[0-9]{5,6}$")
PHONE_CODE_HASH_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
PASSWORD_MAX = 256
MESSAGE_MAX = 4096  # Telegram's limit for one text message (UTF-16 code units, like JS `length`)
DIALOG_QUERY_MAX = 128
SEARCH_QUERY_MAX = 256
CHAT_TITLE_MAX = 128
INT64_MIN, INT64_MAX = -(2**63), 2**63 - 1
MESSAGE_ID_MAX = 2**31 - 1  # message ids are int32 in MTProto
DIALOGS_LIMIT_DEFAULT, DIALOGS_LIMIT_MAX = 50, 200
MESSAGES_LIMIT_DEFAULT, MESSAGES_LIMIT_MAX = 50, 200
SEARCH_LIMIT_DEFAULT, SEARCH_LIMIT_MAX = 30, 100

# '@' + 4..32 chars: a letter first, then letters, digits, underscores (4-char collectible names exist)
USERNAME_RE = re.compile(r"^@[A-Za-z][A-Za-z0-9_]{3,31}$")
NUMERIC_RE = re.compile(r"^-?[0-9]+$")
SAVED_ALIASES = {"me", "self", "saved", "saved messages"}
_PHONE_SEPARATORS = re.compile(r"[\s\-().]")
# C0 controls and DEL; for message text \t \n \r are allowed
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_TEXT_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

register_field_messages({
    "telegram_invalid_code_format": "The code must be 5 or 6 digits",
    "telegram_invalid_chat": "Invalid chat id or @username",
    "telegram_invalid_phone_code_hash": "Invalid code request, request a new code",
})


def fail(code: str) -> PydanticCustomError:
    return PydanticCustomError(code, FIELD_MESSAGES.get(code, code))


def _str(v: Any) -> str:
    if v is None:
        raise fail("required")
    if not isinstance(v, str):
        raise fail("invalid")
    return v


# --------------------------------------------------------------------------- field rules


def normalize_phone(v: Any) -> str:
    """E.164: '+' and 7–15 digits. Spaces, dashes, dots and brackets are dropped. Empty stays empty."""
    v = _PHONE_SEPARATORS.sub("", _str(v))
    if not v:
        return ""
    digits = v[1:] if v.startswith("+") else v
    if not digits.isascii() or not digits.isdigit() or digits.startswith("0"):
        raise fail("invalid_phone")
    if not PHONE_MIN_DIGITS <= len(digits) <= PHONE_MAX_DIGITS:
        raise fail("invalid_phone")
    return "+" + digits


def check_code(v: Any) -> str:
    v = _str(v).strip()
    if v and not CODE_RE.match(v):
        raise fail("telegram_invalid_code_format")
    return v


def check_phone_code_hash(v: Any) -> str | None:
    if v is None:
        return None
    v = _str(v).strip()
    if not v:
        return None
    if not PHONE_CODE_HASH_RE.match(v):
        raise fail("telegram_invalid_phone_code_hash")
    return v


def check_password(v: Any) -> str:
    """2FA password: not trimmed (spaces may be part of it), at most 256 chars, no NUL."""
    v = _str(v)
    if utf16_len(v) > PASSWORD_MAX:  # UTF-16 units, like the app's JS `length`
        raise fail("too_long")
    if "\x00" in v:
        raise fail("control_chars")
    return v


def utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def check_text(v: Any) -> str:
    """Message text: kept as typed (no trimming), at most 4096 UTF-16 units, no control characters
    except tab and line breaks."""
    v = _str(v)
    if utf16_len(v) > MESSAGE_MAX:
        raise fail("too_long")
    if _TEXT_CONTROL_RE.search(v):
        raise fail("control_chars")
    return v


def _query(max_len: int):
    def check(v: Any) -> str:
        v = "" if v is None else _str(v).strip()
        if len(v) > max_len:
            raise fail("too_long")
        if _CONTROL_RE.search(v):
            raise fail("control_chars")
        return v
    return check


check_dialog_query = _query(DIALOG_QUERY_MAX)
check_search_query = _query(SEARCH_QUERY_MAX)


def _chat_ref(v: Any, *, allow_title: bool) -> str:
    if isinstance(v, int) and not isinstance(v, bool):
        v = str(v)
    v = _str(v).strip()
    if not v:
        raise fail("required")
    if NUMERIC_RE.match(v):
        if not INT64_MIN <= int(v) <= INT64_MAX:
            raise fail("out_of_range")
        return v
    if v.startswith("@"):
        if not USERNAME_RE.match(v):
            raise fail("telegram_invalid_chat")
        return v
    if v.lower() in SAVED_ALIASES:
        return v
    if not allow_title:
        raise fail("telegram_invalid_chat")
    if len(v) > CHAT_TITLE_MAX:
        raise fail("too_long")
    if _CONTROL_RE.search(v):
        raise fail("control_chars")
    return v


def check_chat(v: Any) -> str:
    """A chat: numeric (marked) id in int64 range, '@username', 'me', or a title (fragment)."""
    return _chat_ref(v, allow_title=True)


def check_chat_id(v: Any) -> str:
    """A chat for an avatar: numeric id, '@username' or 'me' — no title lookups."""
    return _chat_ref(v, allow_title=False)


def _int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise fail("invalid")
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str) and re.fullmatch(r"-?[0-9]{1,20}", v.strip()):
        return int(v.strip())
    raise fail("invalid")


def _limit(default: int, maximum: int):
    """Page size: missing or 0 means the default, more than the max is cut to the max, negative is an error."""
    def check(v: Any) -> int:
        n = _int(v)
        if n is None or n == 0:
            return default
        if n < 0:
            raise fail("out_of_range")
        return min(n, maximum)
    return check


dialogs_limit = _limit(DIALOGS_LIMIT_DEFAULT, DIALOGS_LIMIT_MAX)
messages_limit = _limit(MESSAGES_LIMIT_DEFAULT, MESSAGES_LIMIT_MAX)
search_limit = _limit(SEARCH_LIMIT_DEFAULT, SEARCH_LIMIT_MAX)


def check_message_id(v: Any) -> int | None:
    """A message id (offset, reply target): positive int32. 0 / missing means none."""
    n = _int(v)
    if not n:
        return None
    if not 1 <= n <= MESSAGE_ID_MAX:
        raise fail("out_of_range")
    return n


Phone = Annotated[str, BeforeValidator(normalize_phone)]
LoginCode = Annotated[str, BeforeValidator(check_code)]
PhoneCodeHash = Annotated[str | None, BeforeValidator(check_phone_code_hash)]
Password = Annotated[str, BeforeValidator(check_password)]
MessageText = Annotated[str, BeforeValidator(check_text)]
MessageId = Annotated[int | None, BeforeValidator(check_message_id)]
Chat = Annotated[str, BeforeValidator(check_chat)]
OptionalChat = Annotated[str | None, BeforeValidator(lambda v: None if v in (None, "") else check_chat(v))]
DialogQuery = Annotated[str, BeforeValidator(check_dialog_query)]
SearchQuery = Annotated[str, BeforeValidator(check_search_query)]
DialogsLimit = Annotated[int, BeforeValidator(dialogs_limit)]
MessagesLimit = Annotated[int, BeforeValidator(messages_limit)]
SearchLimit = Annotated[int, BeforeValidator(search_limit)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- HTTP bodies


class SendCodeIn(_In):
    phone: Phone


class SignInIn(_In):
    phone: Phone = ""
    code: LoginCode
    phone_code_hash: PhoneCodeHash = None


class PasswordIn(_In):
    password: Password


class SendMessageIn(_In):
    text: MessageText
    reply_to_id: MessageId = None


# --------------------------------------------------------------------------- query params


class DialogsQuery(_In):
    limit: DialogsLimit = DIALOGS_LIMIT_DEFAULT
    q: DialogQuery = ""


class MessagesQuery(_In):
    limit: MessagesLimit = MESSAGES_LIMIT_DEFAULT
    offset_id: MessageId = None


class SearchParams(_In):
    q: SearchQuery = ""
    chat_id: OptionalChat = None
    limit: SearchLimit = SEARCH_LIMIT_DEFAULT


# --------------------------------------------------------------------------- AI tool arguments
# The model may send ints as strings, unknown keys, nulls: unknown keys are ignored, the rest is checked.


class _ToolArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ListChatsArgs(_ToolArgs):
    query: DialogQuery = ""
    limit: Annotated[int, BeforeValidator(_limit(30, 100))] = 30


class ReadMessagesArgs(_ToolArgs):
    chat: Chat
    limit: Annotated[int, BeforeValidator(_limit(30, MESSAGES_LIMIT_MAX))] = 30
    offset_id: MessageId = None


class SearchMessagesArgs(_ToolArgs):
    query: SearchQuery
    chat: OptionalChat = None
    limit: SearchLimit = SEARCH_LIMIT_DEFAULT


class SendMessageArgs(_ToolArgs):
    chat: Chat
    text: MessageText
    reply_to_id: MessageId = None


def tool_args(model: type[BaseModel], args: Any, required: tuple[str, ...] = ()) -> Any:
    """Validate AI tool arguments. A missing required key raises KeyError (the runner's
    "missing required argument" text); any other problem raises a 400 IntegrationError whose
    message the model sees as "<field>: <reason>"."""
    if not isinstance(args, dict):
        raise IntegrationError(400, f"{ID}_invalid_request", "arguments must be an object")
    for key in required:
        if args.get(key) is None:
            raise KeyError(key)
    try:
        return model.model_validate(args)
    except ValidationError as e:
        parts = []
        for err in e.errors():
            field = ".".join(str(p) for p in err.get("loc", ())) or "arguments"
            parts.append(f"{field}: {err.get('msg', 'invalid value')}")
        raise IntegrationError(400, f"{ID}_invalid_request", "Invalid arguments — " + "; ".join(parts)) from None
