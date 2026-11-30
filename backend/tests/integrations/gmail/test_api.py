"""Gmail endpoints: inbox list / search, thread read (MIME parsing), send, reply, mark read, error mapping."""

import base64
import json
from email import policy
from email.parser import BytesParser

import httpx
import pytest

from app.integrations.gmail import client as gm
from tests.conftest import error_code

from .conftest import HOST, PREFIX, message, part, store

BASE = "/api/v1/connectors/gmail"
SUMMARY_KEYS = {"id", "subject", "from", "snippet", "date", "unread", "message_count"}
MESSAGE_KEYS = {"id", "from", "to", "cc", "date", "subject", "body_text", "snippet", "unread", "attachments"}


def decode_raw(request: httpx.Request):
    body = json.loads(request.content)
    raw = body["raw"]
    data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    return body, data, BytesParser(policy=policy.default).parsebytes(data)


# ----------------------------------------------------------------------------- not connected


@pytest.mark.parametrize("method, path, body", [
    ("get", "/me", None),
    ("get", "/threads", None),
    ("get", "/threads/a1", None),
    ("post", "/send", {"to": "a@b.com", "subject": "s", "body": "b"}),
    ("post", "/threads/a1/reply", {"body": "hi"}),
    ("post", "/threads/a1/read", None),
])
async def test_not_connected_is_409(authed, respx_mock, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    r = await getattr(authed, method)(f"{BASE}{path}", **kwargs)
    assert r.status_code == 409
    assert error_code(r) == "gmail_not_connected"
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- list threads


def thread(tid, *msgs, snippet=""):
    return {"id": tid, "snippet": snippet, "messages": list(msgs)}


async def test_list_threads(authed, connected, gmail_api):
    lst = gmail_api("GET", "/threads").mock(return_value=httpx.Response(200, json={
        "threads": [{"id": "a1"}, {"id": "a2"}, {"id": "a3"}, {"id": "a4"}], "nextPageToken": "NEXT"}))
    a1 = thread("a1",
                message("m1", subject="Invoice", sender="Bob <bob@x.com>", labels=["INBOX"]),
                message("m2", subject="Re: Invoice", sender="Me <owner@gmail.com>", labels=["SENT"],
                        snippet="thanks &lt;3", internal_date="1764493200000"))
    a2 = thread("a2", message("m3", subject="", labels=["INBOX", "UNREAD"], internal_date=None, Date="Mon, 1 Dec 2025 10:00:00 +0500"))
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json=a1))
    gmail_api("GET", "/threads/a2").mock(return_value=httpx.Response(200, json=a2))
    gmail_api("GET", "/threads/a3").mock(return_value=httpx.Response(404, json={}))  # vanished: skipped
    gmail_api("GET", "/threads/a4").mock(return_value=httpx.Response(200, json={"id": "a4", "messages": []}))

    r = await authed.get(f"{BASE}/threads", params={"q": "from:bob", "page_token": "P1", "max_results": 5})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["next_page_token"] == "NEXT"
    assert [i["id"] for i in data["items"]] == ["a1", "a2"]
    first, second = data["items"]
    assert set(first) == SUMMARY_KEYS
    assert first == {"id": "a1", "subject": "Invoice", "from": "Bob <bob@x.com>", "snippet": "thanks <3",
                     "date": "2025-11-30T09:00:00+00:00", "unread": False, "message_count": 2}
    assert second["subject"] == "(no subject)"
    assert second["unread"] is True
    assert second["date"] == "2025-12-01T10:00:00+05:00"
    params = lst.calls[0].request.url.params
    assert params["q"] == "from:bob" and params["pageToken"] == "P1" and params["maxResults"] == "5"
    assert params["labelIds"] == "INBOX"
    assert lst.calls[0].request.headers["Authorization"] == "Bearer at-1"


async def test_list_threads_only_sent_messages_shows_last_from(connected, gmail_api):
    gmail_api("GET", "/threads").mock(return_value=httpx.Response(200, json={"threads": [{"id": "a1"}]}))
    meta = gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json=thread(
        "a1", message("m1", sender="Me <owner@gmail.com>", labels=["SENT"], snippet="", internal_date=None, Date="bad date"),
        snippet="thread snippet")))
    data = await gm.list_threads(connected.id, label=None)
    assert data["items"][0]["from"] == "Me <owner@gmail.com>"
    assert data["items"][0]["snippet"] == "thread snippet"
    assert data["items"][0]["date"] is None
    assert meta.calls[0].request.url.params["format"] == "metadata"
    assert meta.calls[0].request.url.params.get_list("metadataHeaders") == ["Subject", "From", "To", "Date"]


async def test_list_threads_empty(authed, connected, gmail_api):
    lst = gmail_api("GET", "/threads").mock(return_value=httpx.Response(200, json={"resultSizeEstimate": 0}))
    r = await authed.get(f"{BASE}/threads", params={"label": ""})
    assert r.status_code == 200
    assert r.json() == {"items": [], "next_page_token": None}
    assert "labelIds" not in lst.calls[0].request.url.params
    assert lst.calls[0].request.url.params["maxResults"] == "20"


@pytest.mark.parametrize("value", [0, 51])
async def test_list_threads_max_results_bounds(authed, connected, value):
    r = await authed.get(f"{BASE}/threads", params={"max_results": value})
    assert r.status_code == 422


async def test_list_threads_clamps_max_results(connected, gmail_api):
    lst = gmail_api("GET", "/threads").mock(return_value=httpx.Response(200, json={}))
    await gm.list_threads(connected.id, max_results=500)
    assert lst.calls[0].request.url.params["maxResults"] == "50"


async def test_list_threads_revoked_mid_way_is_not_connected(connected, gmail_api, respx_mock):
    gmail_api("GET", "/threads").mock(return_value=httpx.Response(200, json={"threads": [{"id": "a1"}]}))
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(401))
    respx_mock.post(gm.TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
    with pytest.raises(gm.NotConnected):
        await gm.list_threads(connected.id)


# ----------------------------------------------------------------------------- error mapping


@pytest.mark.parametrize("response, status, code", [
    (httpx.Response(400, json={"error": {"message": "Invalid query"}}), 400, "gmail_invalid_request"),
    (httpx.Response(403, json={"error": {"message": "Insufficient Permission"}}), 403, "gmail_forbidden"),
    (httpx.Response(404, json={"error": {"message": "Not Found"}}), 404, "gmail_not_found"),
    (httpx.Response(429, json={"error": {"message": "Rate Limit Exceeded"}}), 429, "gmail_rate_limited"),
    (httpx.Response(500, text="backend error"), 502, "gmail_unavailable"),
    (httpx.Response(503, json={"error": {"message": "Unavailable"}}), 502, "gmail_unavailable"),
])
async def test_error_mapping(authed, connected, gmail_api, response, status, code):
    gmail_api("GET", "/threads/a1").mock(return_value=response)
    r = await authed.get(f"{BASE}/threads/a1")
    assert r.status_code == status
    assert error_code(r) == code
    assert r.json()["detail"]["message"]


@pytest.mark.parametrize("exc", [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t"), httpx.ConnectError("x")])
async def test_network_error_is_unavailable(authed, connected, gmail_api, exc):
    gmail_api("GET", "/threads").mock(side_effect=exc)
    r = await authed.get(f"{BASE}/threads")
    assert r.status_code == 503
    assert error_code(r) == "gmail_unavailable"


async def test_empty_success_body(connected, gmail_api):
    gmail_api("POST", "/threads/a1/modify").mock(return_value=httpx.Response(204))
    assert await gm._api(connected.id, "POST", "/threads/a1/modify", json={}) == {}


# ----------------------------------------------------------------------------- read thread / MIME


async def read(authed, gmail_api, *msgs, tid="a1"):
    route = gmail_api("GET", f"/threads/{tid}").mock(return_value=httpx.Response(200, json={"id": tid, "messages": list(msgs)}))
    r = await authed.get(f"{BASE}/threads/{tid}")
    assert r.status_code == 200, r.text
    assert route.calls[0].request.url.params["format"] == "full"
    return r.json()


async def test_read_plain(authed, connected, gmail_api):
    data = await read(authed, gmail_api, message("m1", subject="Привет", Cc="c@x.com",
                                                 payload=part("text/plain", "Салом, дунё!\r\nLine 2", charset="UTF-8")))
    assert data["id"] == "a1" and data["subject"] == "Привет"
    m = data["messages"][0]
    assert set(m) == MESSAGE_KEYS
    assert m["body_text"] == "Салом, дунё!\r\nLine 2"
    assert m["cc"] == "c@x.com"
    assert m["snippet"] == "hi & bye"
    assert m["unread"] is False
    assert m["attachments"] == []
    assert m["date"] == "2025-11-30T08:00:00+00:00"


async def test_read_html_only_is_stripped(authed, connected, gmail_api):
    html = ("<html><head><title>x</title><style>p{color:red}</style></head><body>"
            "<script>alert(1)</script><p>Hello&nbsp;<b>Bob</b></p><div>Price: 5 &lt; 6 &amp; ok</div>"
            "line<br>break<br/>end<table><tr><td>a</td></tr></table></body></html>")
    data = await read(authed, gmail_api, message("m1", payload=part("text/html", html)))
    body = data["messages"][0]["body_text"]
    assert "alert" not in body and "color:red" not in body and "<" not in body.replace("5 < 6", "")
    assert "Hello\xa0Bob" in body
    assert "Price: 5 < 6 & ok" in body
    assert "line\nbreak\nend" in body


async def test_read_multipart_alternative_prefers_plain(authed, connected, gmail_api):
    payload = {"mimeType": "multipart/alternative", "parts": [
        part("text/plain", "plain version"), part("text/html", "<p>html version</p>")]}
    data = await read(authed, gmail_api, message("m1", payload=payload))
    assert data["messages"][0]["body_text"] == "plain version"


async def test_read_blank_plain_falls_back_to_html(authed, connected, gmail_api):
    payload = {"mimeType": "multipart/alternative", "parts": [part("text/plain", "  \n"), part("text/html", "<p>real</p>")]}
    data = await read(authed, gmail_api, message("m1", payload=payload))
    assert data["messages"][0]["body_text"] == "real"


async def test_read_nested_multipart_with_attachments(authed, connected, gmail_api):
    payload = {"mimeType": "multipart/mixed", "parts": [
        {"mimeType": "multipart/alternative", "parts": [part("text/plain", "see attached"), part("text/html", "<b>see</b>")]},
        part("application/pdf", filename="invoice.pdf"),
        part("text/plain", filename="notes.txt"),  # a text attachment is not the body
        {"mimeType": "multipart/related", "parts": [part("image/png", filename="logo.png")]},
    ]}
    data = await read(authed, gmail_api, message("m1", payload=payload))
    m = data["messages"][0]
    assert m["body_text"] == "see attached"
    assert m["attachments"] == [
        {"filename": "invoice.pdf", "mime_type": "application/pdf", "size": 1234},
        {"filename": "notes.txt", "mime_type": "text/plain", "size": 1234},
        {"filename": "logo.png", "mime_type": "image/png", "size": 1234},
    ]


@pytest.mark.parametrize("charset, text", [
    ("windows-1251", "Привет, мир"),
    ("koi8-r", "Счёт на оплату"),
    ("iso-8859-1", "Café déjà vu"),
    ("utf-8", "O'zbekiston — ўзбек"),
])
async def test_read_non_utf8_charsets(authed, connected, gmail_api, charset, text):
    data = await read(authed, gmail_api, message("m1", payload=part("text/plain", text, charset=charset, encoding=charset)))
    assert data["messages"][0]["body_text"] == text


async def test_read_unknown_charset_falls_back_to_utf8(authed, connected, gmail_api):
    data = await read(authed, gmail_api, message("m1", payload=part("text/plain", "ok ✓", charset="x-made-up")))
    assert data["messages"][0]["body_text"] == "ok ✓"


async def test_read_invalid_bytes_are_replaced(authed, connected, gmail_api):
    p = part("text/plain", b"bad \xff\xfe bytes")
    data = await read(authed, gmail_api, message("m1", payload=p))
    assert data["messages"][0]["body_text"].startswith("bad ")
    assert "�" in data["messages"][0]["body_text"]


def test_b64decode_handles_urlsafe_without_padding():
    raw = bytes(range(250, 256)) + b"??>>"
    enc = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    assert "-" in enc or "_" in enc
    assert gm._b64decode(enc) == raw


async def test_read_part_without_data_and_no_body(authed, connected, gmail_api):
    data = await read(authed, gmail_api, message("m1", payload={"mimeType": "text/plain", "body": {"size": 0}}),
                      message("m2", payload={"mimeType": "image/png", "body": {"size": 0}}))
    assert [m["body_text"] for m in data["messages"]] == ["", ""]


async def test_read_empty_thread(authed, connected, gmail_api):
    gmail_api("GET", "/threads/a9").mock(return_value=httpx.Response(200, json={}))
    r = await authed.get(f"{BASE}/threads/a9")
    assert r.json() == {"id": "a9", "subject": "(no subject)", "messages": []}


async def test_read_thread_404(authed, connected, gmail_api):
    gmail_api("GET", "/threads/dead").mock(return_value=httpx.Response(404, json={"error": {"code": 404}}))
    r = await authed.get(f"{BASE}/threads/dead")
    assert r.status_code == 404 and error_code(r) == "gmail_not_found"


# ----------------------------------------------------------------------------- send


async def test_send_email(authed, connected, gmail_api):
    route = gmail_api("POST", "/messages/send").mock(return_value=httpx.Response(200, json={"id": "s1", "threadId": "th1"}))
    r = await authed.post(f"{BASE}/send", json={"to": ["a@x.com", "b@x.com"], "cc": "c@x.com",
                                                 "subject": "Счёт №5 — оплата", "body": "Салом!\nТўлов қилинг."})
    assert r.status_code == 200
    assert r.json() == {"id": "s1", "thread_id": "th1"}
    body, data, msg = decode_raw(route.calls[0].request)
    assert set(body) == {"raw"}
    assert not body["raw"].endswith("=")
    head = data.replace(b"\r\n", b"\n").split(b"\n\n", 1)[0]
    head.decode("ascii")  # non-ASCII headers are RFC 2047-encoded on the wire
    assert b"=?utf-8?" in head.lower()
    assert msg.get_content_charset() == "utf-8"
    assert msg["To"] == "a@x.com, b@x.com"
    assert msg["Cc"] == "c@x.com"
    assert msg["From"] == "owner@gmail.com"
    assert str(msg["Subject"]) == "Счёт №5 — оплата"
    assert msg.get_content().strip() == "Салом!\nТўлов қилинг."


async def test_send_email_without_cc_and_profile_email(authed, user, gmail_api):
    store(user.id, email=None)
    route = gmail_api("POST", "/messages/send").mock(return_value=httpx.Response(200, json={"id": "s1"}))
    r = await authed.post(f"{BASE}/send", json={"to": "a@x.com", "body": "hi"})
    assert r.json() == {"id": "s1", "thread_id": None}
    _, _, msg = decode_raw(route.calls[0].request)
    assert msg["Cc"] is None and msg["From"] is None
    assert msg["Subject"] == ""


@pytest.mark.parametrize("to, code", [("", "required"), ("   ", "required"), ([], "required"),
                                      ("not-an-address", "invalid_email")])
async def test_send_requires_recipient(authed, connected, respx_mock, to, code):
    r = await authed.post(f"{BASE}/send", json={"to": to, "subject": "s", "body": "b"})
    assert r.status_code == 422
    assert r.json()["detail"]["fields"] == {"to": code}
    assert not respx_mock.calls


async def test_client_still_refuses_missing_recipient(connected, respx_mock):
    with pytest.raises(gm.IntegrationError) as e:
        await gm.send_email(connected.id, "", "s", "b")
    assert e.value.code == "gmail_recipient_required"
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- reply


def meta_thread(*msgs, tid="a1"):
    return {"id": tid, "messages": list(msgs)}


async def test_reply_builds_threading_headers(authed, connected, gmail_api):
    meta = gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json=meta_thread(
        message("m1", subject="Заказ 15", sender="Bob <bob@x.com>", Message_ID="<a@x.com>"),
        message("m2", subject="Re: Заказ 15", sender="Bob <bob@x.com>", Reply_To="sales@x.com",
                Message_ID="<b@x.com>", References="<a@x.com>"),
    )))
    send = gmail_api("POST", "/messages/send").mock(return_value=httpx.Response(200, json={"id": "r1", "threadId": "a1"}))
    r = await authed.post(f"{BASE}/threads/a1/reply", json={"body": "Rahmat, buyurtma tayyor."})
    assert r.status_code == 200 and r.json() == {"id": "r1", "thread_id": "a1"}
    assert meta.calls[0].request.url.params["format"] == "metadata"
    assert "Message-ID" in meta.calls[0].request.url.params.get_list("metadataHeaders")
    body, _, msg = decode_raw(send.calls[0].request)
    assert body["threadId"] == "a1"
    assert msg["To"] == "sales@x.com"  # Reply-To wins over From
    assert msg["From"] == "owner@gmail.com"
    assert str(msg["Subject"]) == "Re: Заказ 15"
    assert msg["In-Reply-To"] == "<b@x.com>"
    assert msg["References"] == "<a@x.com> <b@x.com>"
    assert msg.get_content().strip() == "Rahmat, buyurtma tayyor."


async def test_reply_subject_not_doubled_and_refs_kept(connected, gmail_api):
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json=meta_thread(
        message("m1", subject="RE: price", sender="bob@x.com", Message_ID="<b@x.com>", References="<a@x.com> <b@x.com>"))))
    send = gmail_api("POST", "/messages/send").mock(return_value=httpx.Response(200, json={"id": "r1"}))
    await gm.reply(connected.id, "a1", "ok")
    _, _, msg = decode_raw(send.calls[0].request)
    assert msg["Subject"] == "RE: price"
    assert msg["To"] == "bob@x.com"
    assert msg["References"] == "<a@x.com> <b@x.com>"


async def test_reply_to_our_own_last_message_goes_to_its_recipient(connected, gmail_api):
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json=meta_thread(
        message("m1", subject="", sender="Owner <OWNER@gmail.com>", to="client@x.com", labels=["INBOX"]))))
    send = gmail_api("POST", "/messages/send").mock(return_value=httpx.Response(200, json={"id": "r1"}))
    await gm.reply(connected.id, "a1", "follow-up")
    _, _, msg = decode_raw(send.calls[0].request)
    assert msg["To"] == "client@x.com"
    assert msg["Subject"] == "Re:"
    assert msg["In-Reply-To"] is None and msg["References"] is None


async def test_reply_sent_label_counts_as_ours(user, gmail_api):
    store(user.id, email=None)
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json=meta_thread(
        message("m1", sender="someone@x.com", to="client@x.com", labels=["SENT"]))))
    send = gmail_api("POST", "/messages/send").mock(return_value=httpx.Response(200, json={"id": "r1"}))
    await gm.reply(user.id, "a1", "hi")
    _, _, msg = decode_raw(send.calls[0].request)
    assert msg["To"] == "client@x.com"
    assert msg["From"] is None


async def test_reply_empty_body(authed, connected, respx_mock):
    r = await authed.post(f"{BASE}/threads/a1/reply", json={"body": "   "})
    assert r.status_code == 422
    assert r.json()["detail"]["fields"] == {"body": "required"}
    assert not respx_mock.calls
    with pytest.raises(gm.IntegrationError) as e:  # direct callers still get the client check
        await gm.reply(connected.id, "a1", "  ")
    assert e.value.code == "gmail_empty_message"


async def test_reply_empty_thread_is_404(authed, connected, gmail_api):
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json={"id": "a1", "messages": []}))
    r = await authed.post(f"{BASE}/threads/a1/reply", json={"body": "hi"})
    assert r.status_code == 404 and error_code(r) == "gmail_not_found"


async def test_reply_without_recipient(authed, connected, gmail_api):
    msg = message("m1")
    msg["payload"]["headers"] = [{"name": "Subject", "value": "x"}]
    gmail_api("GET", "/threads/a1").mock(return_value=httpx.Response(200, json=meta_thread(msg)))
    r = await authed.post(f"{BASE}/threads/a1/reply", json={"body": "hi"})
    assert r.status_code == 400 and error_code(r) == "gmail_invalid_request"


# ----------------------------------------------------------------------------- mark read & helpers


async def test_mark_read(authed, connected, gmail_api):
    route = gmail_api("POST", "/threads/a1/read".replace("/read", "/modify")).mock(return_value=httpx.Response(200, json={"id": "a1"}))
    r = await authed.post(f"{BASE}/threads/a1/read")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert json.loads(route.calls[0].request.content) == {"removeLabelIds": ["UNREAD"]}


def test_recipients_helper():
    assert gm.recipients('Bob <bob@x.com>, "Doe, J" <j@x.com>, plain@x.com') == ["bob@x.com", "j@x.com", "plain@x.com"]
    assert gm.recipients("") == []
    assert gm.recipients(None) == []


def test_norm_addrs():
    assert gm._norm_addrs(None) == ""
    assert gm._norm_addrs(["a@x.com", "", "b@x.com"]) == "a@x.com, b@x.com"
    assert gm._norm_addrs("  a@x.com ") == "a@x.com"
