"""Input validation at the Telegram boundary: request bodies, query/path params and AI tool args.

Valid edge values pass; every invalid class answers 422 with the right `fields` code (or, for tools,
an error text) and makes no Telethon call."""

import json

import pytest

from app.ai import tools as ai_tools
from app.integrations.telegram import schemas

from .conftest import ME, store

BASE = "/api/v1/connectors/telegram"
TELETHON_ACTIONS = {"send_code_request", "sign_in", "get_dialogs", "get_messages", "send_message",
                    "send_read_acknowledge", "get_entity", "download_profile_photo", "get_me"}


def fields(r) -> dict:
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "validation_error"
    return detail["fields"]


def no_calls(telegram) -> None:
    assert not [c for c in telegram.calls if c[0] in TELETHON_ACTIONS], telegram.calls


# ----------------------------------------------------------------------------- phone


@pytest.mark.parametrize("raw, normalised", [
    ("+998901234567", "+998901234567"),
    ("998901234567", "+998901234567"),
    ("+998 (90) 123-45.67", "+998901234567"),
    ("+1234567", "+1234567"),               # 7 digits
    ("+123456789012345", "+123456789012345"),  # 15 digits
])
async def test_phone_normalised(authed, telegram, raw, normalised):
    r = await authed.post(f"{BASE}/send-code", json={"phone": raw})
    assert r.status_code == 200, r.text
    assert ("send_code_request", (normalised,), {}) in telegram.calls


@pytest.mark.parametrize("raw, code", [
    ("+123456", "invalid_phone"),            # 6 digits
    ("+1234567890123456", "invalid_phone"),  # 16 digits
    ("+99890abc4567", "invalid_phone"),
    ("+0998901234567", "invalid_phone"),
    ("++998901234567", "invalid_phone"),
    ("+", "invalid_phone"),
    ("+٩٩٨٩٠١٢٣٤٥٦٧", "invalid_phone"),       # non-ASCII digits
    (998901234567, "invalid"),
    (None, "required"),
])
async def test_phone_invalid(authed, telegram, raw, code):
    r = await authed.post(f"{BASE}/send-code", json={"phone": raw})
    assert fields(r) == {"phone": code}
    assert telegram.created == []


async def test_send_code_extra_field_rejected(authed, telegram):
    r = await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567", "admin": True})
    assert "admin" in fields(r)
    assert telegram.created == []


# ----------------------------------------------------------------------------- login code, hash, password


@pytest.mark.parametrize("code", ["12345", "123456", " 54321 "])
async def test_code_valid(authed, telegram, code):
    await authed.post(f"{BASE}/send-code", json={"phone": "+998901234567"})
    r = await authed.post(f"{BASE}/sign-in", json={"code": code})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("body, field, code", [
    ({"code": "1234"}, "code", "telegram_invalid_code_format"),
    ({"code": "1234567"}, "code", "telegram_invalid_code_format"),
    ({"code": "12a45"}, "code", "telegram_invalid_code_format"),
    ({"code": 12345}, "code", "invalid"),
    ({}, "code", "required"),
    ({"code": "12345", "phone": "12"}, "phone", "invalid_phone"),
    ({"code": "12345", "phone_code_hash": "../etc"}, "phone_code_hash", "telegram_invalid_phone_code_hash"),
    ({"code": "12345", "phone_code_hash": "x" * 129}, "phone_code_hash", "telegram_invalid_phone_code_hash"),
])
async def test_sign_in_invalid(authed, user, telegram, body, field, code):
    store(user.id, authorized=False, phone_code_hash="h")
    r = await authed.post(f"{BASE}/sign-in", json=body)
    assert fields(r) == {field: code}
    no_calls(telegram)


async def test_password_not_trimmed(authed, user, telegram):
    store(user.id, authorized=False)
    r = await authed.post(f"{BASE}/password", json={"password": " pass word "})
    assert r.status_code == 200, r.text
    sign_in = next(c for c in telegram.calls if c[0] == "sign_in")
    assert sign_in[2]["password"] == " pass word "


async def test_password_max_length_passes(authed, user, telegram):
    store(user.id, authorized=False)
    r = await authed.post(f"{BASE}/password", json={"password": "p" * schemas.PASSWORD_MAX})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("password, code", [
    ("p" * (schemas.PASSWORD_MAX + 1), "too_long"),
    ("pass\x00word", "control_chars"),
    (123456, "invalid"),
    (None, "required"),
])
async def test_password_invalid(authed, user, telegram, password, code):
    store(user.id, authorized=False)
    r = await authed.post(f"{BASE}/password", json={"password": password})
    assert fields(r) == {"password": code}
    assert password is None or not isinstance(password, str) or password not in r.text  # never echoed
    no_calls(telegram)


# ----------------------------------------------------------------------------- message text, reply id


@pytest.mark.parametrize("text", [
    "x" * schemas.MESSAGE_MAX,
    "line 1\nline 2\ttab\r\n",
    "😀" * (schemas.MESSAGE_MAX // 2),  # 2 UTF-16 units each
])
async def test_text_valid(authed, connected, telegram, text):
    r = await authed.post(f"{BASE}/dialogs/5/messages", json={"text": text})
    assert r.status_code == 200, r.text
    send = next(c for c in telegram.calls if c[0] == "send_message")
    assert send[1][1] == text  # sent as typed


@pytest.mark.parametrize("body, field, code", [
    ({"text": "x" * (schemas.MESSAGE_MAX + 1)}, "text", "too_long"),
    ({"text": "😀" * (schemas.MESSAGE_MAX // 2) + "x"}, "text", "too_long"),
    ({"text": "hi\x00"}, "text", "control_chars"),
    ({"text": "bell\x07"}, "text", "control_chars"),
    ({"text": ["hi"]}, "text", "invalid"),
    ({"text": "hi", "reply_to_id": -1}, "reply_to_id", "out_of_range"),
    ({"text": "hi", "reply_to_id": 2**31}, "reply_to_id", "out_of_range"),
    ({"text": "hi", "reply_to_id": "abc"}, "reply_to_id", "invalid"),
    ({"text": "hi", "silent": True}, "silent", "invalid"),
])
async def test_send_invalid(authed, connected, telegram, body, field, code):
    r = await authed.post(f"{BASE}/dialogs/5/messages", json=body)
    assert fields(r) == {field: code}
    no_calls(telegram)


# ----------------------------------------------------------------------------- chat ids in the path


@pytest.mark.parametrize("chat", ["5", "-1000000000100", "@ali_v", "me", "Ali Valiev"])
async def test_chat_path_valid(authed, connected, telegram, chat):
    r = await authed.get(f"{BASE}/dialogs/{chat}/messages")
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("chat, code", [
    ("9223372036854775808", "out_of_range"),    # int64 max + 1
    ("-9223372036854775809", "out_of_range"),
    ("@ab", "telegram_invalid_chat"),            # too short
    ("@" + "a" * 33, "telegram_invalid_chat"),
    ("@bad-name", "telegram_invalid_chat"),
    ("@1abc", "telegram_invalid_chat"),
    ("%20", "required"),
    ("t" * (schemas.CHAT_TITLE_MAX + 1), "too_long"),
    ("bad%01title", "control_chars"),
])
async def test_chat_path_invalid(authed, connected, telegram, chat, code):
    r = await authed.post(f"{BASE}/dialogs/{chat}/read")
    assert fields(r) == {"chat_id": code}
    no_calls(telegram)


@pytest.mark.parametrize("chat, status", [("5", 200), ("@ali_v", 200), ("me", 404)])  # 'me' has no photo
async def test_photo_path_valid(authed, connected, telegram, chat, status):
    telegram.photos[5] = b"img"
    r = await authed.get(f"{BASE}/dialogs/{chat}/photo")
    assert r.status_code == status, r.text


@pytest.mark.parametrize("chat, code", [
    ("Ali Valiev", "telegram_invalid_chat"),  # avatars take ids, not titles
    ("a..b", "telegram_invalid_chat"),
    ("me%3Fx%3D1", "telegram_invalid_chat"),
    ("99999999999999999999", "out_of_range"),
])
async def test_photo_path_invalid(authed, connected, telegram, chat, code):
    r = await authed.get(f"{BASE}/dialogs/{chat}/photo")
    assert fields(r) == {"chat_id": code}
    no_calls(telegram)


# ----------------------------------------------------------------------------- query params


@pytest.mark.parametrize("path, params, field, code", [
    ("/dialogs", {"limit": -1}, "limit", "out_of_range"),
    ("/dialogs", {"limit": "ten"}, "limit", "invalid"),
    ("/dialogs", {"q": "x" * (schemas.DIALOG_QUERY_MAX + 1)}, "q", "too_long"),
    ("/dialogs", {"q": "a\x00b"}, "q", "control_chars"),
    ("/dialogs/5/messages", {"limit": -5}, "limit", "out_of_range"),
    ("/dialogs/5/messages", {"offset_id": -1}, "offset_id", "out_of_range"),
    ("/dialogs/5/messages", {"offset_id": 2**31}, "offset_id", "out_of_range"),
    ("/dialogs/5/messages", {"offset_id": "1; drop"}, "offset_id", "invalid"),
    ("/search", {"q": "x" * (schemas.SEARCH_QUERY_MAX + 1)}, "q", "too_long"),
    ("/search", {"q": "hi", "chat_id": "@x"}, "chat_id", "telegram_invalid_chat"),
    ("/search", {"q": "hi", "limit": -1}, "limit", "out_of_range"),
    ("/search", {"q": "hi", "debug": "1"}, "debug", "invalid"),
])
async def test_query_invalid(authed, connected, telegram, path, params, field, code):
    r = await authed.get(f"{BASE}{path}", params=params)
    assert fields(r) == {field: code}
    no_calls(telegram)


async def test_query_edge_values_pass(authed, connected, telegram):
    r = await authed.get(f"{BASE}/dialogs", params={"q": "x" * schemas.DIALOG_QUERY_MAX, "limit": 200})
    assert r.status_code == 200
    r = await authed.get(f"{BASE}/dialogs/5/messages", params={"limit": 200, "offset_id": 2**31 - 1})
    assert r.status_code == 200
    assert telegram.calls[-1][2]["offset_id"] == 2**31 - 1
    r = await authed.get(f"{BASE}/search", params={"q": "x" * schemas.SEARCH_QUERY_MAX, "chat_id": "5"})
    assert r.status_code == 200


# ----------------------------------------------------------------------------- AI tool arguments


def run(user, name, args):
    return ai_tools.execute(user.id, name, args)


@pytest.mark.parametrize("name, args, expect", [
    ("telegram_list_chats", {"limit": -3}, "limit: This value is out of range"),
    ("telegram_list_chats", {"limit": "lots"}, "limit: Invalid value"),
    ("telegram_list_chats", {"query": "q" * 500}, "query: This value is too long"),
    ("telegram_read_messages", {"chat": {"id": 5}}, "chat: Invalid value"),
    ("telegram_read_messages", {"chat": "@a"}, "chat: Invalid chat id or @username"),
    ("telegram_read_messages", {"chat": "5", "offset_id": -1}, "offset_id: This value is out of range"),
    ("telegram_read_messages", {"chat": "1" * 25}, "chat:"),
    ("telegram_search_messages", {"query": ["a"]}, "query: Invalid value"),
    ("telegram_search_messages", {"query": "hi", "chat": "x\x00"}, "chat: This value contains invalid characters"),
    ("telegram_send_message", {"chat": "me", "text": "x" * 5000}, "text: This value is too long"),
    ("telegram_send_message", {"chat": "me", "text": "hi\x00"}, "text: This value contains invalid characters"),
    ("telegram_send_message", {"chat": "me", "text": "hi", "reply_to_id": 10**12},
     "reply_to_id: This value is out of range"),
    ("telegram_send_message", {"chat": True, "text": "hi"}, "chat: Invalid value"),
])
async def test_tool_garbage_args_text_no_call(connected, telegram, name, args, expect):
    out = await run(connected, name, args)
    # gated tools are checked by Tool.validate (before any approval card), the rest inside impl
    assert out.startswith((f"Error: invalid arguments for {name}:", f"Error: {name} failed: Invalid arguments")), out
    assert expect in out
    no_calls(telegram)


@pytest.mark.parametrize("name, args, key", [
    ("telegram_send_message", {"chat": "me"}, "text"),
    ("telegram_send_message", {"chat": None, "text": "hi"}, "chat"),
    ("telegram_search_messages", {}, "query"),
])
async def test_tool_missing_required(connected, telegram, name, args, key):
    assert await run(connected, name, args) == f"Error: missing required argument '{key}'."
    no_calls(telegram)


async def test_tool_limits_clamped_and_coerced(connected, telegram):
    await run(connected, "telegram_list_chats", {"limit": 10_000, "unknown": "ignored"})
    assert telegram.calls[-1] == ("get_dialogs", (), {"limit": 100})
    await run(connected, "telegram_read_messages", {"chat": 5, "limit": "999", "offset_id": 0})
    call = telegram.calls[-1]
    assert call[2]["limit"] == 200 and call[2]["offset_id"] == 0


async def test_tool_send_valid_edge(connected, telegram):
    out = json.loads(await run(connected, "telegram_send_message",
                               {"chat": "me", "text": "x" * schemas.MESSAGE_MAX, "reply_to_id": 2**31 - 1}))
    assert out["chat_id"] == str(ME.id)
    send = next(c for c in telegram.calls if c[0] == "send_message")
    assert send[2] == {"reply_to": 2**31 - 1}


# ----------------------------------------------------------------------------- pure rules


@pytest.mark.parametrize("v", ["5", "-1001234567890", "@abcd", "@" + "a" * 32, "me", "Saved Messages", "Shop team"])
def test_check_chat_valid(v):
    assert schemas.check_chat(v) == v


def test_utf16_len():
    assert schemas.utf16_len("abc") == 3
    assert schemas.utf16_len("😀") == 2
