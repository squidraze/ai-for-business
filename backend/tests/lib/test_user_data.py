"""app/lib/user_data.py: deletion hooks and the user_id sweep."""

from sqlalchemy import select

from app.ai.models import Conversation, ToolPermission
from app.auth import User
from app.db import SessionLocal
from app.lib import user_data
from app.lib.user_data import on_user_delete, purge_user_rows, run_user_delete_hooks
from tests.conftest import make_user


async def test_hooks_sync_async_and_failures(monkeypatch):
    monkeypatch.setattr(user_data, "_hooks", [])
    calls = []

    def sync_hook(uid):
        calls.append(("sync", uid))

    async def async_hook(uid):
        calls.append(("async", uid))

    def broken(uid):
        raise RuntimeError("best effort")

    on_user_delete(sync_hook)
    on_user_delete(sync_hook)  # registering twice is a no-op
    on_user_delete(broken)
    assert on_user_delete(async_hook) is async_hook
    await run_user_delete_hooks(7)
    assert calls == [("sync", 7), ("async", 7)]


def test_purge_removes_only_that_users_rows():
    a, b = make_user(), make_user()
    with SessionLocal() as db:
        db.add_all([
            ToolPermission(user_id=a.id, tool="x", scope="always"),
            ToolPermission(user_id=b.id, tool="x", scope="always"),
        ])
        db.add_all([Conversation(user_id=a.id), Conversation(user_id=b.id)])
        db.commit()
        purge_user_rows(db, a.id)
        db.commit()
        assert db.scalars(select(ToolPermission.user_id).where(ToolPermission.user_id.in_([a.id, b.id]))).all() == [b.id]
        assert db.scalars(select(Conversation.user_id).where(Conversation.user_id.in_([a.id, b.id]))).all() == [b.id]
        assert db.get(User, a.id) is not None  # the users table itself is the caller's job
