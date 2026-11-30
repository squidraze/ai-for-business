"""Telegram read/send endpoints: dialogs, messages, chat resolution, send, mark read, search."""

import pytest
from telethon import errors
from telethon.tl import types as tl

from app.integrations.telegram import client as tg
from tests.conftest import error_code

from .conftest import ALI, CHANNEL, GROUP, ME, NOW, msg, row

BASE = "/api/v1/connectors/telegram"
DIALOG_KEYS = {"id", "title", "type", "unread_count", "pinned", "last_message"}
MESSAGE_KEYS = {"id", "text", "date", "out", "sender_id", "sender_name", "reply_to_id", "media"}


# ----------------------------------------------------------------------------- not connected


@pytest.mark.parametrize("method, path, body", [
    ("get", "/me", None),
    ("get", "/dialogs", None),
    ("get", "/dialogs/5/messages", None),
    ("post", "/dialogs/5/messages", {"text": "hi"}),
    ("post", "/dialogs/5/read", None),
    ("get", "/dialogs/5/photo", None),
    ("get", "/search?q=hi", None),
])
async def test_not_connected_is_409(authed, telegram, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    r = await getattr(authed, method)(f"{BASE}{path}", **kwargs)
    assert r.status_code == 409
    assert error_code(r) == "telegram_not_connected"
    assert telegram.created == []


async def test_pending_login_is_not_connected(authed, user, telegram):
    from .conftest import store
    store(user.id, authorized=False)
    r = await authed.get(f"{BASE}/dialogs")
    assert r.status_code == 409


async def test_revoked_mid_request_drops_session(authed, connected, telegram):
    telegram.fail["get_dialogs"] = errors.AuthKeyUnregisteredError(request=None)
    r = await authed.get(f"{BASE}/dialogs")
    assert r.status_code == 409 and error_code(r) == "telegram_not_connected"
    assert row(connected.id) is None


# ----------------------------------------------------------------------------- me


async def test_me(authed, connected, telegram):
    r = await authed.get(f"{BASE}/me")
    assert r.status_code == 200
    assert r.json() == {"id": 1000, "first_name": "Sardor", "last_name": "A", "username": "sardor", "phone": "998901234567"}
    assert row(connected.id).account["username"] == "sardor"


# ----------------------------------------------------------------------------- dialogs


async def test_dialogs(authed, connected, telegram):
    r = await authed.get(f"{BASE}/dialogs")
    assert r.status_code == 200, r.text
    items = r.json()
    assert [d["title"] for d in items] == ["Ali Valiev", "Shop team", "News", "ShopBot", "Family"]
    assert all(set(d) == DIALOG_KEYS for d in items)
    ali, group, news, bot, family = items
    assert ali == {"id": "5", "title": "Ali Valiev", "type": "user", "unread_count": 2, "pinned": True,
                   "last_message": {"id": 10, "text": "salom", "date": NOW.isoformat(), "out": False}}
    assert group["id"] == "-1000000000100" and group["type"] == "group"
    assert group["last_message"]["text"] == "[photo]"
    assert news["type"] == "channel" and news["last_message"]["text"] == ""
    assert bot["type"] == "bot" and bot["last_message"] is None
    assert family["type"] == "group" and family["id"] == "-7" and family["last_message"]["out"] is True
    assert telegram.calls[-1] == ("get_dialogs", (), {"limit": 50})


async def test_dialogs_limit_clamped(authed, connected, telegram):
    r = await authed.get(f"{BASE}/dialogs", params={"limit": 2})
    assert len(r.json()) == 2
    await authed.get(f"{BASE}/dialogs", params={"limit": 5000})
    assert telegram.calls[-1][2] == {"limit": 200}
    await authed.get(f"{BASE}/dialogs", params={"limit": 0})
    assert telegram.calls[-1][2] == {"limit": 50}


@pytest.mark.parametrize("q, titles", [
    ("shop", ["Shop team", "ShopBot"]),
    ("@news_uz", ["News"]),
    ("ALI", ["Ali Valiev"]),
    ("nothing-like-this", []),
])
async def test_dialogs_search(authed, connected, telegram, q, titles):
    r = await authed.get(f"{BASE}/dialogs", params={"q": q})
    assert r.status_code == 200
    assert [d["title"] for d in r.json()] == titles
    assert telegram.calls[-1][2] == {"limit": 200}  # a search scans more dialogs


async def test_dialogs_search_respects_limit(authed, connected, telegram):
    r = await authed.get(f"{BASE}/dialogs", params={"q": "shop", "limit": 1})
    assert [d["title"] for d in r.json()] == ["Shop team"]


async def test_dialogs_empty(authed, connected, telegram):
    telegram.dialogs = []
    r = await authed.get(f"{BASE}/dialogs")
    assert r.status_code == 200 and r.json() == []


async def test_dialogs_flood_wait(authed, connected, telegram):
    telegram.fail["get_dialogs"] = errors.FloodWaitError(request=None, capture=30)
    r = await authed.get(f"{BASE}/dialogs")
    assert r.status_code == 429
    assert error_code(r) == "telegram_rate_limited"
    assert r.json()["detail"]["retry_after"] == 30


async def test_dialogs_network_error(authed, connected, telegram):
    telegram.fail["get_dialogs"] = ConnectionError("reset")
    r = await authed.get(f"{BASE}/dialogs")
    assert r.status_code == 503 and error_code(r) == "telegram_unavailable"


# ----------------------------------------------------------------------------- messages & chat resolution


async def test_messages(authed, connected, telegram):
    r = await authed.get(f"{BASE}/dialogs/5/messages", params={"limit": 10, "offset_id": 77})
    assert r.status_code == 200, r.text
    items = r.json()
    assert all(set(m) == MESSAGE_KEYS for m in items)
    assert items[0] == {"id": 2, "text": "second", "date": NOW.isoformat(), "out": False, "sender_id": 5,
                        "sender_name": "Ali Valiev", "reply_to_id": 1, "media": None}
    assert items[1]["out"] is True and items[1]["sender_name"] == "Sardor A"
    call = telegram.calls[-1]
    assert call[0] == "get_messages" and call[1] == (ALI,)
    assert call[2]["limit"] == 10 and call[2]["offset_id"] == 77


async def test_messages_empty(authed, connected, telegram):
    telegram.messages = []
    r = await authed.get(f"{BASE}/dialogs/5/messages")
    assert r.status_code == 200 and r.json() == []


async def test_message_serialisation_variants(connected, telegram):
    service = tl.MessageService(id=3, peer_id=tl.PeerChannel(100), date=NOW,
                                action=tl.MessageActionChatAddUser(users=[1]))
    telegram.messages = [
        msg(9, "", media="voice", chat=GROUP, date=None),
        msg(8, "", media="sticker"),
        msg(7, "", media="video_note"),
        msg(6, "", media="audio"),
        msg(5, "caption", media="document"),
        service,
    ]
    out = await tg.get_messages(connected.id, "Shop team", limit=500)
    assert [m["media"] for m in out] == ["voice", "sticker", "video", "document", "document", None]
    assert out[0]["sender_name"] == "Shop team" and out[0]["date"] is None  # no sender: the chat's name
    assert out[1]["sender_name"] == "Shop team"  # no sender and no chat: the resolved title
    assert out[5]["text"] == "[ChatAddUser]"
    assert telegram.calls[-1][2]["limit"] == 200


def test_media_kind_and_last_message_edge_cases():
    assert tg._media_kind(None) is None
    unknown = msg(1, "", media="photo")
    unknown.photo = None  # media of a kind we don't label (a poll, a location)
    assert tg._media_kind(unknown) is None
    assert tg._last_message(unknown) == {"id": 1, "text": "", "date": NOW.isoformat(), "out": False}
    assert tg._last_message(None) is None


async def test_resolve_by_cached_id_makes_one_dialog_load(connected, telegram):
    await tg.get_messages(connected.id, "5")
    await tg.get_messages(connected.id, "-1000000000100")
    assert telegram.count("get_dialogs") == 1


async def test_resolve_unknown_id_falls_back_to_get_entity(connected, telegram):
    telegram.entities[555] = tl.User(id=555, first_name="Stranger")
    out = await tg.get_messages(connected.id, "555")
    assert telegram.calls[-1][1] == (telegram.entities[555],)
    assert out[0]["sender_name"] == "Ali Valiev"
    assert telegram.count("get_dialogs") == 1


async def test_resolve_unknown_id_not_found(authed, connected, telegram):
    r = await authed.get(f"{BASE}/dialogs/424242/messages")
    assert r.status_code == 404 and error_code(r) == "telegram_chat_not_found"


async def test_resolve_username(connected, telegram):
    out = await tg.get_messages(connected.id, "@ali_v")
    assert telegram.calls[-1][1] == (ALI,)
    assert out[0]["sender_name"] == "Ali Valiev"


async def test_resolve_unknown_username(authed, connected, telegram):
    r = await authed.get(f"{BASE}/dialogs/@nobody/messages")
    assert r.status_code == 404 and error_code(r) == "telegram_chat_not_found"


async def test_resolve_username_flood_wait(authed, connected, telegram):
    telegram.fail["get_entity"] = errors.FloodWaitError(request=None, capture=12)
    r = await authed.get(f"{BASE}/dialogs/@ali_v/messages")
    assert r.status_code == 429 and error_code(r) == "telegram_rate_limited"


@pytest.mark.parametrize("name", ["me", "Saved Messages", "SELF"])
async def test_resolve_saved_messages(connected, telegram, name):
    await tg.mark_read(connected.id, name)
    assert telegram.calls[-1] == ("send_read_acknowledge", (ME,), {})


@pytest.mark.parametrize("name, entity", [
    ("ali valiev", ALI),      # exact title, any case
    ("@NEWS_UZ", CHANNEL),    # username without the resolver (cache match)
    ("team", GROUP),          # title fragment
])
async def test_resolve_by_title(connected, telegram, name, entity):
    await tg.list_dialogs(connected.id)  # fills the cache
    await tg.mark_read(connected.id, name if not name.startswith("@") else name.lstrip("@"))
    assert telegram.calls[-1] == ("send_read_acknowledge", (entity,), {})


async def test_resolve_title_loads_dialogs_when_cache_empty(connected, telegram):
    await tg.mark_read(connected.id, "Family")
    assert telegram.count("get_dialogs") == 1


async def test_resolve_unknown_title(authed, connected, telegram):
    r = await authed.post(f"{BASE}/dialogs/Nobody%20Here/read")
    assert r.status_code == 404 and error_code(r) == "telegram_chat_not_found"


async def test_resolve_empty_chat(connected, telegram):
    with pytest.raises(tg.IntegrationError) as e:
        await tg.mark_read(connected.id, "  ")
    assert e.value.code == "telegram_invalid_request"


async def test_mark_read_endpoint(authed, connected, telegram):
    r = await authed.post(f"{BASE}/dialogs/5/read")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert telegram.calls[-1] == ("send_read_acknowledge", (ALI,), {})


# ----------------------------------------------------------------------------- send


async def test_send_message(authed, connected, telegram):
    r = await authed.post(f"{BASE}/dialogs/5/messages", json={"text": "Assalomu alaykum!", "reply_to_id": 2})
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data) == MESSAGE_KEYS | {"chat_id", "chat_title"}
    assert data["text"] == "Assalomu alaykum!" and data["out"] is True
    assert data["chat_id"] == "5" and data["chat_title"] == "Ali Valiev"
    assert data["reply_to_id"] == 2
    send = next(c for c in telegram.calls if c[0] == "send_message")
    assert send == ("send_message", (ALI, "Assalomu alaykum!"), {"reply_to": 2})


async def test_send_to_group(authed, connected, telegram):
    r = await authed.post(f"{BASE}/dialogs/-1000000000100/messages", json={"text": "Team, meeting at 5"})
    assert r.status_code == 200
    assert r.json()["chat_title"] == "Shop team"


@pytest.mark.parametrize("text", ["", "   \n"])
async def test_send_empty_text(authed, connected, telegram, text):
    r = await authed.post(f"{BASE}/dialogs/5/messages", json={"text": text})
    assert r.status_code == 400 and error_code(r) == "telegram_empty_message"
    assert telegram.count("send_message") == 0


async def test_send_forbidden(authed, connected, telegram):
    telegram.fail["send_message"] = errors.ChatWriteForbiddenError(request=None)
    r = await authed.post(f"{BASE}/dialogs/-1000000000100/messages", json={"text": "hi"})
    assert r.status_code == 403 and error_code(r) == "telegram_forbidden"


async def test_send_missing_text_field(authed, connected):
    r = await authed.post(f"{BASE}/dialogs/5/messages", json={})
    assert r.status_code == 422


# ----------------------------------------------------------------------------- search


async def test_search_global(authed, connected, telegram):
    telegram.messages = [msg(4, "price list", sender=ALI, chat=ALI, chat_id=5),
                         msg(3, "new price", chat=None, chat_id=-100)]
    r = await authed.get(f"{BASE}/search", params={"q": " price ", "limit": 500})
    assert r.status_code == 200
    items = r.json()
    assert [(m["id"], m["chat_id"], m["chat_title"]) for m in items] == [(4, "5", "Ali Valiev"), (3, "-100", "")]
    call = telegram.calls[-1]
    assert call[1] == (None,) and call[2]["search"] == "price" and call[2]["limit"] == 100


async def test_search_in_chat(authed, connected, telegram):
    r = await authed.get(f"{BASE}/search", params={"q": "first", "chat_id": "5"})
    items = r.json()
    assert [m["text"] for m in items] == ["first"]
    assert items[0]["chat_id"] == "5" and items[0]["chat_title"] == "Ali Valiev"
    assert telegram.calls[-1][1] == (ALI,)


async def test_search_empty_query(authed, connected, telegram):
    r = await authed.get(f"{BASE}/search", params={"q": "  "})
    assert r.status_code == 400 and error_code(r) == "telegram_empty_query"
    assert telegram.created == []


async def test_search_no_results(authed, connected, telegram):
    r = await authed.get(f"{BASE}/search", params={"q": "zzz"})
    assert r.status_code == 200 and r.json() == []

