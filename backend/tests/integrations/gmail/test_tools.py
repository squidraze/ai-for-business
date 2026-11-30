"""Gmail AI tools, run the way the runner runs them (app.ai.tools.execute)."""

import json

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations.gmail import integration

from .conftest import message

TOOLS = {t.name: t for t in integration.tools}


def run(user, name, args):
    return ai_tools.execute(user.id, name, args)


def test_gating():
    assert TOOLS["gmail_list_threads"].gated is False
    assert TOOLS["gmail_read_thread"].gated is False
    for name in ("gmail_send_email", "gmail_reply"):
        assert TOOLS[name].gated is True
        assert TOOLS[name].summarize is not None
        assert all(t.connector == "gmail" for t in TOOLS.values())


def test_summaries():
    title, detail = TOOLS["gmail_send_email"].describe({"to": "a@x.com", "cc": "c@x.com", "subject": "Hi", "body": "Text"})
    assert title == "Send an email"
    assert detail == "To: a@x.com\nCc: c@x.com\nSubject: Hi\n\nText"
    title, detail = TOOLS["gmail_send_email"].describe({"to": "a@x.com", "subject": "Hi", "body": "Text"})
    assert "Cc:" not in detail
    title, detail = TOOLS["gmail_reply"].describe({"thread_id": "a1", "body": "Thanks"})
    assert title == "Reply to an email thread"
    assert detail == "Thread: a1\n\nThanks"


@pytest.mark.parametrize("name", ["gmail_send_email", "gmail_reply"])
@pytest.mark.parametrize("garbage", [{}, None, "x", [1], {"to": {"a": 1}, "body": None}])
def test_describe_never_raises(name, garbage):
    title, detail = TOOLS[name].describe(garbage)
    assert isinstance(title, str) and title and isinstance(detail, str)


@pytest.mark.parametrize("name, args", [
    ("gmail_list_threads", {}),
    ("gmail_read_thread", {"thread_id": "a1"}),
    ("gmail_send_email", {"to": "a@x.com", "subject": "s", "body": "b"}),
    ("gmail_reply", {"thread_id": "a1", "body": "b"}),
])
async def test_not_connected_text(user, respx_mock, name, args):
    out = await run(user, name, args)
    assert out.startswith("Error: Gmail is not connected")
    assert not respx_mock.calls


async def test_list_threads_tool_inbox_by_default(connected, gmail_api):
    lst = gmail_api("GET", "/threads").mock(return_value=httpx.Response(200, json={}))
    out = await run(connected, "gmail_list_threads", {})
    assert out == ai_tools.EMPTY_RESULT
    params = lst.calls[0].request.url.params
    assert params["labelIds"] == "INBOX" and params["maxResults"] == "15"


async def test_list_threads_tool_search_all_mail(connected, gmail_api):
    lst = gmail_api("GET", "/threads").mock(return_value=httpx.Response(200, json={"threads": [{"id": "a1"}]}))
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json={"id": "a1", "messages": [message("m1")]}))
    out = json.loads(await run(connected, "gmail_list_threads", {"query": "is:unread", "max_results": 3, "page_token": "P"}))
    assert out["items"][0]["id"] == "a1"
    params = lst.calls[0].request.url.params
    assert "labelIds" not in params
    assert params["q"] == "is:unread" and params["maxResults"] == "3" and params["pageToken"] == "P"


async def test_read_thread_tool(connected, gmail_api):
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json={"id": "a1", "messages": [message("m1")]}))
    out = json.loads(await run(connected, "gmail_read_thread", {"thread_id": "a1"}))
    assert out["messages"][0]["body_text"] == "plain body"
    assert await run(connected, "gmail_read_thread", {}) == (
        "Error: invalid arguments for gmail_read_thread: thread_id: This field is required. Fix them and call the tool again.")


async def test_send_tool_executes_with_payload(connected, gmail_api):
    from .test_api import decode_raw

    route = gmail_api("POST", "/messages/send").mock(return_value=httpx.Response(200, json={"id": "s1", "threadId": "a9"}))
    out = json.loads(await run(connected, "gmail_send_email", {"to": "a@x.com", "subject": "Hi", "body": "Text", "cc": ""}))
    assert out == {"id": "s1", "thread_id": "a9"}
    _, _, msg = decode_raw(route.calls[0].request)
    assert msg["To"] == "a@x.com" and msg["Subject"] == "Hi" and msg["Cc"] is None


async def test_send_tool_bad_recipient_text(connected, respx_mock):
    out = await run(connected, "gmail_send_email", {"to": "nobody", "subject": "s", "body": "b"})
    assert out == ("Error: invalid arguments for gmail_send_email: to: Enter a valid email address. "
                   "Fix them and call the tool again.")
    assert not respx_mock.calls


async def test_reply_tool(connected, gmail_api):
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json={"id": "a1", "messages": [message("m1")]}))
    send = gmail_api("POST", "/messages/send").mock(return_value=httpx.Response(200, json={"id": "r1", "threadId": "a1"}))
    out = json.loads(await run(connected, "gmail_reply", {"thread_id": "a1", "body": "ok"}))
    assert out == {"id": "r1", "thread_id": "a1"}
    assert send.called


async def test_tool_provider_error_text(connected, gmail_api):
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(404, json={}))
    out = await run(connected, "gmail_read_thread", {"thread_id": "a1"})
    assert out == "Error: gmail_read_thread failed: Not found in Gmail"
