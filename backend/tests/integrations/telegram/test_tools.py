"""Telegram AI tools, run the way the runner runs them (app.ai.tools.execute)."""

import json

import pytest

from app.ai import tools as ai_tools
from app.integrations.telegram import integration

from .conftest import ALI, ME

TOOLS = {t.name: t for t in integration.tools}
ARGS = {
    "telegram_get_me": {},
    "telegram_list_chats": {},
    "telegram_read_messages": {"chat": "5"},
    "telegram_search_messages": {"query": "hi"},
    "telegram_send_message": {"chat": "me", "text": "hi"},
}


def run(user, name, args):
    return ai_tools.execute(user.id, name, args)


def test_tool_set_and_gating():
    assert set(TOOLS) == set(ARGS)
    assert all(t.connector == "telegram" for t in TOOLS.values())
    for name, tool in TOOLS.items():
        assert tool.gated is (name == "telegram_send_message"), name
    assert TOOLS["telegram_send_message"].summarize is not None


def test_send_summary():
    title, detail = TOOLS["telegram_send_message"].describe({"chat": "Ali Valiev", "text": "Ertaga keling"})
    assert title == "Send a Telegram message to Ali Valiev"
    assert detail == "Ertaga keling"
    assert TOOLS["telegram_send_message"].describe({})[0] == "Send a Telegram message to ?"


@pytest.mark.parametrize("garbage", [None, "x", [1], {"chat": {"a": 1}, "text": None}])
def test_describe_never_raises(garbage):
    title, detail = TOOLS["telegram_send_message"].describe(garbage)
    assert isinstance(title, str) and title and isinstance(detail, str)


@pytest.mark.parametrize("name", list(ARGS))
async def test_not_connected_text(user, telegram, name):
    out = await run(user, name, ARGS[name])
    assert out.startswith(f"Error: {integration.title} is not connected")
    assert telegram.created == []


async def test_get_me_tool(connected, telegram):
    out = json.loads(await run(connected, "telegram_get_me", {}))
    assert out["username"] == "sardor"


async def test_list_chats_tool(connected, telegram):
    out = json.loads(await run(connected, "telegram_list_chats", {"query": "ali", "limit": "5"}))
    assert [c["title"] for c in out] == ["Ali Valiev"]
    assert telegram.calls[-1] == ("get_dialogs", (), {"limit": 200})
    await run(connected, "telegram_list_chats", {})
    assert telegram.calls[-1] == ("get_dialogs", (), {"limit": 30})


async def test_list_chats_tool_empty(connected, telegram):
    telegram.dialogs = []
    assert await run(connected, "telegram_list_chats", {}) == ai_tools.EMPTY_RESULT


async def test_read_messages_tool(connected, telegram):
    out = json.loads(await run(connected, "telegram_read_messages", {"chat": 5, "limit": 2, "offset_id": 9}))
    assert [m["text"] for m in out] == ["second", "first"]
    call = telegram.calls[-1]
    assert call[1] == (ALI,) and call[2]["limit"] == 2 and call[2]["offset_id"] == 9


async def test_read_messages_tool_errors(connected, telegram):
    assert await run(connected, "telegram_read_messages", {}) == "Error: missing required argument 'chat'."
    out = await run(connected, "telegram_read_messages", {"chat": "Nobody"})
    assert out.startswith("Error: telegram_read_messages failed: Chat 'Nobody' not found")
    telegram.messages = []
    assert await run(connected, "telegram_read_messages", {"chat": "5"}) == ai_tools.EMPTY_RESULT


async def test_search_tool(connected, telegram):
    out = json.loads(await run(connected, "telegram_search_messages", {"query": "first", "chat": "5"}))
    assert out[0]["chat_title"] == "Ali Valiev"
    assert await run(connected, "telegram_search_messages", {"query": "zzz"}) == ai_tools.EMPTY_RESULT
    out = await run(connected, "telegram_search_messages", {"query": " "})
    assert out == "Error: telegram_search_messages failed: Search query is empty"


async def test_send_tool_executes_with_payload(connected, telegram):
    out = json.loads(await run(connected, "telegram_send_message", {"chat": "me", "text": "note", "reply_to_id": "3"}))
    assert out["chat_title"] == "Saved Messages" and out["chat_id"] == str(ME.id)
    send = next(c for c in telegram.calls if c[0] == "send_message")
    assert send == ("send_message", (ME, "note"), {"reply_to": 3})


async def test_send_tool_empty_text(connected, telegram):
    out = await run(connected, "telegram_send_message", {"chat": "me", "text": ""})
    assert out == "Error: telegram_send_message failed: Message text is empty"
    assert telegram.count("send_message") == 0
