"""Input validation at the Gmail boundary: path/query params, send/reply bodies, the OAuth
callback and the AI tool arguments. Every invalid value is refused before Gmail is called."""

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations.gmail import client as gm
from app.integrations.gmail import schemas

from .conftest import TOKEN_URL, message
from .test_api import decode_raw

BASE = "/api/v1/connectors/gmail"
HEX = "18c2f0a1b2c3d4e5"


def fields(r: httpx.Response) -> dict:
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "validation_error"
    return detail["fields"]


def ok_send(gmail_api):
    return gmail_api("POST", "/messages/send").mock(return_value=httpx.Response(200, json={"id": "s1", "threadId": "a1"}))


# ----------------------------------------------------------------------------- thread id (path)


@pytest.mark.parametrize("tid", [
    "t1", "zz", "xyz123", "a" * 33, "a1%3Fx%3D1", "a1%20", "%20a1", "a1%0A", "%00", "-1", "a1.b2", "a1;drop",
])
@pytest.mark.parametrize("method, suffix, body", [
    ("get", "", None), ("post", "/reply", {"body": "hi"}), ("post", "/read", None),
])
async def test_bad_thread_id_is_422_without_calls(authed, connected, respx_mock, tid, method, suffix, body):
    kwargs = {"json": body} if body is not None else {}
    r = await getattr(authed, method)(f"{BASE}/threads/{tid}{suffix}", **kwargs)
    assert fields(r) == {"thread_id": "gmail_invalid_id"}
    assert not respx_mock.calls


@pytest.mark.parametrize("tid", ["a1%2F..%2Fprofile", "..%2F..%2Fprofile", "a1%2Fmodify"])
async def test_slash_in_thread_id_never_reaches_gmail(authed, connected, respx_mock, tid):
    r = await authed.get(f"{BASE}/threads/{tid}")
    assert r.status_code in (404, 422)  # the router never matches a decoded "/"
    assert not respx_mock.calls


@pytest.mark.parametrize("tid", ["a", HEX, HEX.upper(), "f" * 32])
async def test_good_thread_ids_reach_gmail(authed, connected, gmail_api, tid):
    route = gmail_api("GET", f"/threads/{tid}").mock(return_value=httpx.Response(200, json={"id": tid, "messages": []}))
    r = await authed.get(f"{BASE}/threads/{tid}")
    assert r.status_code == 200 and route.called


async def test_client_refuses_bad_id_for_direct_callers(connected, respx_mock):
    for call in (gm.get_thread(connected.id, "../profile"), gm.mark_read(connected.id, "a/b"),
                 gm.reply(connected.id, "x?y", "hi")):
        with pytest.raises(gm.IntegrationError) as e:
            await call
        assert e.value.code == "gmail_invalid_request"
    assert not respx_mock.calls


async def test_list_skips_non_hex_ids_returned_by_provider(connected, gmail_api, respx_mock):
    gmail_api("GET", "/threads").mock(return_value=httpx.Response(200, json={"threads": [{"id": "../x"}, {"id": "a1"}]}))
    one = gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json={"id": "a1", "messages": [message("m1")]}))
    data = await gm.list_threads(connected.id)
    assert [i["id"] for i in data["items"]] == ["a1"]
    assert one.call_count == 1 and len(respx_mock.calls) == 2


# ----------------------------------------------------------------------------- list / search params


@pytest.mark.parametrize("params, expected", [
    ({"q": "a\x00b"}, {"q": "control_chars"}),
    ({"q": "from:bob\nis:unread"}, {"q": "control_chars"}),
    ({"q": "x" * (schemas.QUERY_MAX + 1)}, {"q": "too_long"}),
    ({"page_token": "../etc"}, {"page_token": "invalid"}),
    ({"page_token": "a b"}, {"page_token": "invalid"}),
    ({"page_token": "1" * 257}, {"page_token": "too_long"}),
    ({"label": "IN BOX"}, {"label": "invalid"}),
    ({"label": "a/b"}, {"label": "invalid"}),
    ({"label": "L" * 101}, {"label": "too_long"}),
    ({"max_results": 0}, {"max_results": "out_of_range"}),
    ({"max_results": 51}, {"max_results": "out_of_range"}),
    ({"max_results": -5}, {"max_results": "out_of_range"}),
    ({"max_results": "lots"}, {"max_results": "invalid"}),
    ({"max_results": "1.5"}, {"max_results": "invalid"}),
])
async def test_list_params_rejected(authed, connected, respx_mock, params, expected):
    r = await authed.get(f"{BASE}/threads", params=params)
    assert fields(r) == expected
    assert not respx_mock.calls


@pytest.mark.parametrize("params, sent", [
    ({"q": 'from:bob "big order" -is:spam {a b} (c OR d) newer_than:7d'},
     {"q": 'from:bob "big order" -is:spam {a b} (c OR d) newer_than:7d'}),
    ({"q": "  Счёт  "}, {"q": "Счёт"}),
    ({"q": "x" * schemas.QUERY_MAX}, {"q": "x" * schemas.QUERY_MAX}),
    ({"q": "   "}, {}),
    ({"max_results": 1}, {"maxResults": "1"}),
    ({"max_results": 50}, {"maxResults": "50"}),
    ({"page_token": "09876543210_-abc"}, {"pageToken": "09876543210_-abc"}),
    ({"label": "Label_12"}, {"labelIds": "Label_12"}),
    ({"label": "CATEGORY_SOCIAL", "unknown": "ignored"}, {"labelIds": "CATEGORY_SOCIAL"}),
])
async def test_list_params_accepted(authed, connected, gmail_api, params, sent):
    lst = gmail_api("GET", "/threads").mock(return_value=httpx.Response(200, json={}))
    r = await authed.get(f"{BASE}/threads", params=params)
    assert r.status_code == 200, r.text
    got = lst.calls[0].request.url.params
    for k, v in sent.items():
        assert got[k] == v
    if "q" not in sent:
        assert "q" not in got


# ----------------------------------------------------------------------------- send


def recipients(n: int, domain="x.com") -> list[str]:
    return [f"user{i}@{domain}" for i in range(n)]


@pytest.mark.parametrize("payload, expected", [
    ({"to": "a@", "body": "b"}, {"to": "invalid_email"}),
    ({"to": "@x.com", "body": "b"}, {"to": "invalid_email"}),
    ({"to": "a@x", "body": "b"}, {"to": "invalid_email"}),
    ({"to": "a b@x.com", "body": "b"}, {"to": "invalid_email"}),
    ({"to": "a@x.com b@x.com", "body": "b"}, {"to": "invalid_email"}),
    ({"to": "a@x.com, oops", "body": "b"}, {"to": "invalid_email"}),
    ({"to": "a@x.com\r\nBcc: evil@x.com", "body": "b"}, {"to": "control_chars"}),
    ({"to": ["a@x.com", 5], "body": "b"}, {"to": "invalid"}),
    ({"to": {"a": "b"}, "body": "b"}, {"to": "invalid"}),
    ({"to": "x" * 300 + "@x.com", "body": "b"}, {"to": "invalid_email"}),
    ({"to": "a@x.com", "cc": "nope", "body": "b"}, {"cc": "invalid_email"}),
    ({"to": "a@x.com", "bcc": ["b@x.com\nX: y"], "body": "b"}, {"bcc": "control_chars"}),
    ({"to": recipients(51), "body": "b"}, {"to": "gmail_too_many_recipients"}),
    ({"to": ", ".join(recipients(51)), "body": "b"}, {"to": "gmail_too_many_recipients"}),
    ({"to": recipients(20), "cc": recipients(20, "y.com"), "bcc": recipients(11, "z.com"), "body": "b"},
     {"to": "gmail_too_many_recipients"}),
    ({"to": "a@x.com", "subject": "x" * (schemas.SUBJECT_MAX + 1), "body": "b"}, {"subject": "too_long"}),
    ({"to": "a@x.com", "subject": "Hi\r\nBcc: evil@x.com", "body": "b"}, {"subject": "control_chars"}),
    ({"to": "a@x.com", "subject": "Hi\nthere", "body": "b"}, {"subject": "control_chars"}),
    ({"to": "a@x.com", "subject": "a\x00", "body": "b"}, {"subject": "control_chars"}),
    ({"to": "a@x.com", "subject": "a\tb", "body": "b"}, {"subject": "control_chars"}),
    ({"to": "a@x.com", "subject": 5, "body": "b"}, {"subject": "invalid"}),
    ({"to": "a@x.com"}, {"body": "required"}),
    ({"to": "a@x.com", "body": None}, {"body": "required"}),
    ({"to": "a@x.com", "body": " \n\t "}, {"body": "required"}),
    ({"to": "a@x.com", "body": "a\x00b"}, {"body": "control_chars"}),
    ({"to": "a@x.com", "body": "я" * 500_001}, {"body": "too_long"}),  # 1 000 002 bytes, 500 001 chars
    ({"to": "a@x.com", "body": ["b"]}, {"body": "invalid"}),
    ({"to": "a@x.com", "body": "b", "from": "ceo@x.com"}, {"from": "invalid"}),
    ({"body": "b"}, {"to": "required"}),
])
async def test_send_rejected(authed, connected, respx_mock, payload, expected):
    r = await authed.post(f"{BASE}/send", json=payload)
    assert fields(r) == expected
    assert not respx_mock.calls


async def test_send_normalises_and_dedupes(authed, connected, gmail_api):
    route = ok_send(gmail_api)
    r = await authed.post(f"{BASE}/send", json={
        "to": ' A@X.com ; a@x.com, "Doe, J" <j@x.com>, ',
        "cc": ["a@X.COM", "c@x.com", "C@x.com"],
        "bcc": "j@x.com, b@x.com",
        "subject": "  Счёт  ",
        "body": "\nLine 1\n  indented\n",
    })
    assert r.status_code == 200, r.text
    body, _, msg = decode_raw(route.calls[0].request)
    assert msg["To"] == 'A@x.com, "Doe, J" <j@x.com>'
    assert msg["Cc"] == "c@x.com"
    assert msg["Bcc"] == "b@x.com"
    assert str(msg["Subject"]) == "Счёт"
    assert msg.get_content() == "Line 1\n  indented\n"


async def test_send_edge_values_pass(authed, connected, gmail_api):
    route = ok_send(gmail_api)
    r = await authed.post(f"{BASE}/send", json={
        "to": recipients(30), "cc": recipients(10, "y.com"), "bcc": recipients(10, "z.com"),
        "subject": "s" * schemas.SUBJECT_MAX, "body": "b" * 1000,
    })
    assert r.status_code == 200, r.text
    _, raw, msg = decode_raw(route.calls[0].request)
    assert len(msg["To"].addresses) == 30 and len(msg["Bcc"].addresses) == 10
    assert all(len(line.rstrip(b"\r")) <= 998 for line in raw.split(b"\n"))
    r = await authed.post(f"{BASE}/send", json={"to": "Боб <bob@пример.рф>", "body": "ok"})
    assert r.status_code == 200, r.text


async def test_client_refuses_header_injection_for_direct_callers(connected, respx_mock):
    with pytest.raises(gm.IntegrationError) as e:
        await gm.send_email(connected.id, "a@x.com", "Hi\r\nBcc: evil@x.com", "body")
    assert e.value.code == "gmail_invalid_request"
    with pytest.raises(gm.IntegrationError) as e:
        await gm.send_email(connected.id, "a@x.com", "Hi", "  ")
    assert e.value.code == "gmail_empty_message"
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- reply


@pytest.mark.parametrize("payload, expected", [
    ({}, {"body": "required"}),
    ({"body": ""}, {"body": "required"}),
    ({"body": "a\x07b"}, {"body": "control_chars"}),
    ({"body": "x" * (schemas.BODY_MAX_BYTES + 1)}, {"body": "too_long"}),
    ({"body": "hi", "to": "evil@x.com"}, {"to": "invalid"}),
])
async def test_reply_rejected(authed, connected, respx_mock, payload, expected):
    r = await authed.post(f"{BASE}/threads/a1/reply", json=payload)
    assert fields(r) == expected
    assert not respx_mock.calls


async def test_reply_to_foreign_thread_is_404_and_sends_nothing(authed, connected, gmail_api):
    # Gmail scopes /users/me/threads/{id} to the connected account: someone else's id is a 404.
    gmail_api("GET", f"/threads/{HEX}").mock(return_value=httpx.Response(404, json={"error": {"code": 404}}))
    send = ok_send(gmail_api)
    r = await authed.post(f"{BASE}/threads/{HEX}/reply", json={"body": "hi"})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "gmail_not_found"
    assert not send.called


async def test_reply_unfolds_provider_headers(connected, gmail_api):
    msg = message("m1", sender="bob@x.com", Message_ID="<b@x.com>")
    msg["payload"]["headers"] = [
        {"name": "From", "value": "bob@x.com\r\nBcc: evil@x.com"},
        {"name": "Subject", "value": "Hi\r\n there"},
        {"name": "Message-ID", "value": "<b@x.com>\n"},
    ]
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json={"id": "a1", "messages": [msg]}))
    send = ok_send(gmail_api)
    await gm.reply(connected.id, "a1", "ok")
    _, raw, out = decode_raw(send.calls[0].request)
    assert out["Bcc"] is None
    assert b"\nBcc:" not in raw
    assert out["In-Reply-To"] == "<b@x.com>"


# ----------------------------------------------------------------------------- OAuth callback


@pytest.mark.parametrize("params", [
    {"code": "has space", "state": "a.b.c"},
    {"code": "c" * 2049, "state": "a.b.c"},
    {"code": "c<script>", "state": "a.b.c"},
    {"code": "4/0AX", "state": "not-a-jwt"},
    {"code": "4/0AX", "state": "a.b.c\n"},
    {"code": "4/0AX", "state": "a." + "b" * 2050 + ".c"},
])
async def test_callback_malformed_params(api, respx_mock, params):
    token = respx_mock.post(TOKEN_URL)
    r = await api.get(f"{BASE}/callback", params=params)
    assert r.status_code == 400
    assert "Invalid sign-in response" in r.text
    assert "<script>" not in r.text.split("<script>setTimeout")[0]
    assert not token.called


async def test_callback_long_error_is_not_echoed(api, respx_mock):
    r = await api.get(f"{BASE}/callback", params={"error": "x" * 5000})
    assert r.status_code == 400
    assert "x" * 100 not in r.text
    assert not respx_mock.calls


async def test_callback_unexpected_error_hides_details(api, user, monkeypatch):
    async def boom(code, state):
        raise RuntimeError("secret internals")

    monkeypatch.setattr(gm, "handle_callback", boom)
    r = await api.get(f"{BASE}/callback", params={"code": "4/0AX", "state": gm.make_state(user.id)})
    assert r.status_code == 400
    assert "secret internals" not in r.text


# ----------------------------------------------------------------------------- AI tools


@pytest.mark.parametrize("name, args, reason", [
    ("gmail_read_thread", {"thread_id": "../../profile"}, "thread_id: Invalid Gmail id"),
    ("gmail_read_thread", {"thread_id": 12345}, "thread_id: Invalid value"),
    ("gmail_read_thread", {"thread_id": "a1", "extra": 1}, "extra: unknown argument"),
    ("gmail_list_threads", {"query": "a\nb"}, "query: This value contains invalid characters"),
    ("gmail_list_threads", {"query": "q" * 600}, "query: This value is too long"),
    ("gmail_list_threads", {"max_results": 1000}, "max_results: This value is out of range"),
    ("gmail_list_threads", {"max_results": -1}, "max_results: This value is out of range"),
    ("gmail_list_threads", {"max_results": "lots"}, "max_results: Invalid value"),
    ("gmail_list_threads", {"max_results": True}, "max_results: Invalid value"),
    ("gmail_list_threads", {"page_token": "a&b=c"}, "page_token: Invalid value"),
    ("gmail_list_threads", {"label": ["INBOX"]}, "label: Invalid value"),
    ("gmail_send_email", {"to": "x", "subject": "s", "body": "b"}, "to: Enter a valid email address"),
    ("gmail_send_email", {"to": "a@x.com", "subject": "s\r\nBcc: e@x.com", "body": "b"},
     "subject: This value contains invalid characters"),
    ("gmail_send_email", {"to": "a@x.com", "subject": "s", "body": ""}, "body: This field is required"),
    ("gmail_send_email", {"to": "a@x.com", "subject": "s"}, "body: This field is required"),
    ("gmail_send_email", {"to": ", ".join(recipients(60)), "subject": "s", "body": "b"},
     "to: At most 50 recipients per email"),
    ("gmail_send_email", {"to": "a@x.com", "subject": "s", "body": "b", "from": "ceo@x.com"},
     "from: unknown argument"),
    ("gmail_reply", {"thread_id": "a1", "body": "   "}, "body: This field is required"),
    ("gmail_reply", {"thread_id": "a1?x=1", "body": "hi"}, "thread_id: Invalid Gmail id"),
    ("gmail_reply", {"body": "hi"}, "thread_id: This field is required"),
])
async def test_tool_garbage_args_return_text_without_calls(connected, respx_mock, name, args, reason):
    out = await ai_tools.execute(connected.id, name, args)
    assert out.startswith(f"Error: invalid arguments for {name}: ")
    assert reason in out
    assert not respx_mock.calls


async def test_tool_send_uses_validated_values(connected, gmail_api):
    route = ok_send(gmail_api)
    out = await ai_tools.execute(connected.id, "gmail_send_email", {
        "to": "a@x.com; A@x.com", "cc": "a@x.com", "bcc": "b@x.com", "subject": " Hi ", "body": "Text"})
    assert '"id": "s1"' in out
    _, _, msg = decode_raw(route.calls[0].request)
    assert msg["To"] == "a@x.com" and msg["Cc"] is None and msg["Bcc"] == "b@x.com" and msg["Subject"] == "Hi"


async def test_tool_bcc_in_summary():
    from app.integrations.gmail import integration

    tool = {t.name: t for t in integration.tools}["gmail_send_email"]
    _, detail = tool.describe({"to": ["a@x.com"], "bcc": "b@x.com", "subject": "s", "body": "b"})
    assert "To: a@x.com" in detail and "Bcc: b@x.com" in detail


# ----------------------------------------------------------------------------- helpers


@pytest.mark.parametrize("value, expected", [
    (None, []),
    ("", []),
    (" , ; ", []),
    ("a@x.com,", ["a@x.com"]),
    ("a@x.com;;b@x.com", ["a@x.com", "b@x.com"]),
    ("<a@x.com>", ["a@x.com"]),
    ('"Doe, J" <j@x.com>, j@X.com', ['"Doe, J" <j@x.com>']),
    (["a@x.com, b@x.com", "c@x.com"], ["a@x.com", "b@x.com", "c@x.com"]),
])
def test_check_addresses(value, expected):
    assert schemas.check_addresses(value) == expected


# ----------------------------------------------------------------------------- validate= hook (before the card)


def _tool(name):
    from app.integrations.gmail import integration

    return {t.name: t for t in integration.tools}[name]


def test_every_tool_has_a_validator():
    from app.integrations.gmail import integration

    assert all(t.validate is not None for t in integration.tools)


@pytest.mark.parametrize("args, reason", [
    ({"to": "x", "subject": "s", "body": "b"}, "to: Enter a valid email address"),
    ({"to": "a@x.com", "subject": "Hi\r\nBcc: evil@x.com", "body": "b"}, "subject: This value contains invalid characters"),
    ({"to": "a@x.com", "subject": "s", "body": " "}, "body: This field is required"),
])
def test_gated_send_check_refuses_before_card(args, reason):
    _, err = _tool("gmail_send_email").check(args)
    assert err and err.startswith("Error: invalid arguments for gmail_send_email: ") and reason in err


def test_gated_send_check_normalises_for_card():
    tool = _tool("gmail_send_email")
    args, err = tool.check({"to": "A@X.com; a@x.com, b@x.com", "cc": "b@x.com, c@x.com", "subject": " Hi ", "body": "Text"})
    assert err is None
    assert args == {"to": ["A@x.com", "b@x.com"], "cc": ["c@x.com"], "bcc": [], "subject": "Hi", "body": "Text"}
    _, detail = tool.describe(args)
    assert detail == "To: A@x.com, b@x.com\nCc: c@x.com\nSubject: Hi\n\nText"
    assert tool.check(args) == (args, None)  # normalised args validate again unchanged


def test_gated_reply_check():
    tool = _tool("gmail_reply")
    assert tool.check({"thread_id": "A1", "body": "\nok\n"}) == ({"thread_id": "A1", "body": "ok"}, None)
    _, err = tool.check({"thread_id": "../x", "body": "ok"})
    assert "thread_id: Invalid Gmail id" in err
