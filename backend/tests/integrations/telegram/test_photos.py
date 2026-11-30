"""Telegram avatars and the db-pool fix of 5390d9f.

A burst of ~50 avatar requests must not hold pooled DB connections (get_current_user hands its
connection back right away), must not read the db on every request (the session is persisted only
when it changed), and must not start more than PHOTO_CONCURRENCY downloads per user or reload the
dialogs once per request.
"""

import asyncio

import pytest
from telethon import errors

from app.db import engine
from app.integrations.telegram import client as tg
from tests.conftest import error_code

from .conftest import ALI, GROUP, dialog, row, store

BASE = "/api/v1/connectors/telegram"


async def test_photo_endpoint(authed, connected, telegram):
    telegram.photos[5] = b"\xff\xd8jpeg"
    r = await authed.get(f"{BASE}/dialogs/5/photo")
    assert r.status_code == 200
    assert r.content == b"\xff\xd8jpeg"
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "private, max-age=3600"
    call = next(c for c in telegram.calls if c[0] == "download_profile_photo")
    assert call[1] == (ALI,) and call[2] == {"file": bytes, "download_big": False}


async def test_no_photo_is_404_and_cached(authed, connected, telegram):
    r = await authed.get(f"{BASE}/dialogs/5/photo")
    assert r.status_code == 404 and error_code(r) == "telegram_not_found"
    r = await authed.get(f"{BASE}/dialogs/5/photo")
    assert r.status_code == 404
    assert telegram.count("download_profile_photo") == 1  # "no photo" is remembered too


async def test_photo_cached_bytes(connected, telegram):
    telegram.photos[5] = b"img"
    assert await tg.get_photo(connected.id, "5") == b"img"
    telegram.photos[5] = b"changed"
    assert await tg.get_photo(connected.id, "5") == b"img"
    assert telegram.count("download_profile_photo") == 1


async def test_photo_cache_ttl(connected, telegram, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(tg.time, "monotonic", lambda: clock[0])
    telegram.photos[5] = b"v1"
    assert await tg.get_photo(connected.id, "5") == b"v1"
    telegram.photos[5] = b"v2"
    clock[0] += tg.PHOTO_CACHE_TTL_SECONDS - 1
    assert await tg.get_photo(connected.id, "5") == b"v1"
    clock[0] += 2
    assert await tg.get_photo(connected.id, "5") == b"v2"


async def test_photo_cache_is_bounded_lru(connected, telegram, monkeypatch):
    monkeypatch.setattr(tg, "PHOTO_CACHE_MAX", 2)
    telegram.photos.update({5: b"a", 6: b"b", 1000: b"c"})
    await tg.get_photo(connected.id, "5")
    await tg.get_photo(connected.id, "6")
    await tg.get_photo(connected.id, "5")  # touch: 6 is now the oldest
    await tg.get_photo(connected.id, "me")
    assert list(tg._photos[connected.id]) == ["5", "me"]


async def test_photo_timeout_not_cached(connected, telegram, monkeypatch):
    monkeypatch.setattr(tg, "PHOTO_TIMEOUT_SECONDS", 0.01)
    telegram.photos[5] = b"img"

    async def slow(_entity):
        await asyncio.sleep(1)

    telegram.photo_hook = slow
    assert await tg.get_photo(connected.id, "5") is None
    telegram.photo_hook = None
    assert await tg.get_photo(connected.id, "5") == b"img"  # a slow DC isn't "no photo"


async def test_photo_download_error_is_none_not_cached(connected, telegram):
    telegram.photos[5] = b"img"
    telegram.fail["download_profile_photo"] = RuntimeError("file reference expired")
    assert await tg.get_photo(connected.id, "5") is None
    assert await tg.get_photo(connected.id, "5") == b"img"


async def test_photo_flood_wait(authed, connected, telegram):
    telegram.fail["download_profile_photo"] = errors.FloodWaitError(request=None, capture=20)
    r = await authed.get(f"{BASE}/dialogs/5/photo")
    assert r.status_code == 429 and error_code(r) == "telegram_rate_limited"


async def test_photo_unknown_chat(authed, connected, telegram):
    r = await authed.get(f"{BASE}/dialogs/999999/photo")
    assert r.status_code == 404 and error_code(r) == "telegram_chat_not_found"


async def test_logout_forgets_photos(connected, telegram):
    telegram.photos[5] = b"img"
    await tg.get_photo(connected.id, "5")
    await tg.logout(connected.id)
    assert connected.id not in tg._photos


# ----------------------------------------------------------------------------- burst behaviour (5390d9f)


def _many_dialogs(n: int):
    from telethon.tl import types as tl
    users = [tl.User(id=10_000 + i, first_name=f"Client {i}") for i in range(n)]
    return users, [dialog(u, f"Client {i}") for i, u in enumerate(users)]


async def test_burst_caps_concurrency_and_loads_dialogs_once(connected, telegram):
    users, telegram.dialogs = _many_dialogs(50)
    telegram.photos.update({u.id: f"img{u.id}".encode() for u in users})
    running = 0
    peak = 0

    async def hook(_entity):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.005)
        running -= 1

    telegram.photo_hook = hook
    results = await asyncio.gather(*(tg.get_photo(connected.id, str(u.id)) for u in users))
    assert results == [f"img{u.id}".encode() for u in users]
    assert peak == tg.PHOTO_CONCURRENCY
    assert telegram.count("get_dialogs") == 1  # resolved under the per-user dialogs lock
    assert len(telegram.created) == 1


async def test_same_avatar_requested_concurrently_downloads_once(connected, telegram):
    telegram.photos[5] = b"img"

    async def hook(_entity):
        await asyncio.sleep(0.005)

    telegram.photo_hook = hook
    # more than the concurrency cap, so the late ones queue and then find the cached result
    results = await asyncio.gather(*(tg.get_photo(connected.id, "5") for _ in range(tg.PHOTO_CONCURRENCY + 4)))
    assert results == [b"img"] * (tg.PHOTO_CONCURRENCY + 4)
    assert telegram.count("download_profile_photo") <= tg.PHOTO_CONCURRENCY


async def test_session_persisted_only_when_changed(connected, telegram, monkeypatch):
    reads = []
    real_row = tg._row
    monkeypatch.setattr(tg, "_row", lambda uid: (reads.append(uid), real_row(uid))[1])
    client = await tg._get_client(connected.id)
    first = len(reads)
    assert first >= 1
    for _ in range(10):
        await tg._get_client(connected.id)
    assert len(reads) == first  # no db read per request once the session is known

    client.session.value = "session-rotated"  # Telethon updated the auth key / DC
    await tg._get_client(connected.id)
    from .conftest import plain_session
    assert plain_session(real_row(connected.id)) == "session-rotated"
    reads.clear()
    await tg._get_client(connected.id)
    assert reads == []


async def test_avatar_requests_hold_no_db_connection(authed, connected, telegram):
    """While avatars download, the request must not keep a pooled connection checked out
    (get_current_user commits right after loading the user)."""
    users, telegram.dialogs = _many_dialogs(12)
    telegram.photos.update({u.id: b"x" for u in users})
    await tg._get_client(connected.id)  # warm: the first request may legitimately touch the db
    seen: list[int] = []  # pool usage when each download starts (others may still be authenticating)
    release = asyncio.Event()

    async def hook(_entity):
        seen.append(engine.pool.checkedout())
        await release.wait()

    telegram.photo_hook = hook

    async def fetch(uid):
        return await authed.get(f"{BASE}/dialogs/{uid}/photo")

    tasks = [asyncio.ensure_future(fetch(u.id)) for u in users]
    for _ in range(200):
        if len(seen) >= tg.PHOTO_CONCURRENCY:
            break
        await asyncio.sleep(0.005)
    await asyncio.sleep(0.3)  # let every other request reach its parking spot (the avatar slot queue)
    in_flight = engine.pool.checkedout()
    release.set()
    responses = await asyncio.gather(*tasks)
    assert all(r.status_code == 200 for r in responses)
    assert len(seen) == len(users)
    # without the fix every parked request keeps its connection: 12 checked out (pool 5 + overflow 10)
    assert in_flight == 0, f"{in_flight} pooled connections held by parked avatar requests"


async def test_other_user_not_blocked_by_avatar_burst(authed, connected, telegram):
    """Avatar slots are per user: another user's request goes through while this one's are full."""
    from tests.conftest import make_user
    other = make_user()
    store(other.id)
    users, telegram.dialogs = _many_dialogs(tg.PHOTO_CONCURRENCY + 2)
    telegram.dialogs.append(dialog(GROUP, "Shop team"))
    telegram.photos.update({u.id: b"x" for u in users})
    telegram.photos[GROUP.id] = b"group"
    release = asyncio.Event()

    async def hook(entity):
        if entity is not GROUP:
            await release.wait()

    telegram.photo_hook = hook
    burst = [asyncio.ensure_future(tg.get_photo(connected.id, str(u.id))) for u in users]
    await asyncio.sleep(0.01)
    assert await asyncio.wait_for(tg.get_photo(other.id, "-1000000000100"), timeout=1) == b"group"
    release.set()
    await asyncio.gather(*burst)
    assert row(connected.id) is not None


@pytest.mark.parametrize("chat", ["5", "@ali_v"])
async def test_photo_resolves_like_messages(connected, telegram, chat):
    telegram.photos[5] = b"img"
    assert await tg.get_photo(connected.id, chat) == b"img"
