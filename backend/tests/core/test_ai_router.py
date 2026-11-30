"""/api/v1/ai endpoints: conversations, branches, approvals over HTTP, attachments."""

import json

import pytest
from sqlalchemy import select

from app.ai import llm, runner, service
from app.ai.models import Attachment, Conversation, Message, PendingAction, Run, ToolPermission
from app.db import SessionLocal
from tests.conftest import make_user
from tests.core.test_runner import ScriptedLLM

BASE = "/api/v1/ai"


@pytest.fixture
def model(monkeypatch) -> ScriptedLLM:
    m = ScriptedLLM()
    monkeypatch.setattr(llm, "step", m.step)
    return m


async def _start(authed, content="hello", **extra):
    r = await authed.post(f"{BASE}/messages", json={"content": content, **extra})
    assert r.status_code == 202, r.text
    return r.json()


async def _run(spawned, model, *replies):
    """Run what the last request spawned, with the given scripted replies."""
    for text in replies:
        model.reply(text) if isinstance(text, str) else model.reply(*text)
    run_uuid, resume = spawned[-1]
    await runner._run_task(run_uuid, resume)
    return run_uuid


async def test_requires_auth(api):
    r = await api.get(f"{BASE}/conversations")
    assert r.status_code == 401


async def test_start_message_and_history(authed, user, spawned, published, model):
    body = await _start(authed, "hello", disabled_connectors=["b", "a", "a"], model="m1")
    assert body["status"] == "accepted" and body["created_conversation"] is True
    assert body["channel"] == f"ai:user-{user.id}"
    assert spawned[-1] == (body["run_uuid"], None)
    await _run(spawned, model, "Hi!")

    conv_uuid = body["conversation_uuid"]
    r = await authed.get(f"{BASE}/conversations/{conv_uuid}")
    assert r.json()["disabled_connectors"] == ["a", "b"] and r.json()["model"] == "m1"
    assert r.json()["source"] == "chat" and r.json()["title"] == "hello"

    h = (await authed.get(f"{BASE}/conversations/{conv_uuid}/messages/history")).json()
    assert [m["role"] for m in h["items"]] == ["user", "assistant"]
    assert h["meta"]["has_more"] is False and h["meta"]["oldest"] == body["message_uuid"]

    lst = (await authed.get(f"{BASE}/conversations")).json()
    assert lst["total"] == 1 and lst["items"][0]["preview"] == "Hi!"

    # follow-up in the same conversation
    r = await authed.post(f"{BASE}/conversations/{conv_uuid}/messages", json={"content": "more"})
    assert r.status_code == 202 and r.json()["created_conversation"] is False
    await _run(spawned, model, "Sure")
    h = (await authed.get(f"{BASE}/conversations/{conv_uuid}/messages/history?limit=2")).json()
    assert h["meta"]["has_more"] is True and len(h["items"]) == 2
    items = (await authed.get(f"{BASE}/conversations/{conv_uuid}/messages/history")).json()["items"]
    before = (await authed.get(f"{BASE}/conversations/{conv_uuid}/messages/history?before={items[2]['uuid']}")).json()
    assert len(before["items"]) == 2
    after = (await authed.get(f"{BASE}/conversations/{conv_uuid}/messages/history?after={items[1]['uuid']}")).json()
    assert [m["content"] for m in after["items"]] == ["more", "Sure"]


async def test_empty_list_and_empty_message(authed):
    r = await authed.get(f"{BASE}/conversations")
    assert r.status_code == 200 and r.json() == {"items": [], "total": 0}
    r = await authed.post(f"{BASE}/messages", json={"content": "   "})
    assert r.status_code == 422


async def test_other_users_conversation_is_404(authed, api, spawned):
    other = make_user()
    with SessionLocal() as db:
        conv = Conversation(user_id=other.id)
        db.add(conv)
        db.commit()
    assert (await authed.get(f"{BASE}/conversations/{conv.uuid}")).status_code == 404
    r = await authed.post(f"{BASE}/messages", json={"content": "x", "conversation_uuid": conv.uuid})
    assert r.status_code == 404


async def test_update_and_delete_conversation(authed, spawned, published, model):
    body = await _start(authed)
    cu = body["conversation_uuid"]
    r = await authed.patch(f"{BASE}/conversations/{cu}", json={"title": "  New  ", "model": "", "disabled_connectors": ["x"]})
    assert r.json()["title"] == "New" and r.json()["model"] is None and r.json()["disabled_connectors"] == ["x"]
    r = await authed.patch(f"{BASE}/conversations/{cu}", json={"title": "   "})
    assert r.json()["title"] == "New"
    assert (await authed.delete(f"{BASE}/conversations/{cu}")).status_code == 204
    assert (await authed.get(f"{BASE}/conversations/{cu}")).status_code == 404
    assert (await authed.get(f"{BASE}/conversations")).json()["total"] == 0


async def test_schedule_conversations_are_not_listed(authed, user):
    with SessionLocal() as db:
        db.add(Conversation(user_id=user.id, source="schedule"))
        db.commit()
    assert (await authed.get(f"{BASE}/conversations")).json()["total"] == 0


async def test_regenerate_edit_siblings_select_branch(authed, spawned, published, model):
    body = await _start(authed, "question")
    cu = body["conversation_uuid"]
    await _run(spawned, model, "answer 1")
    items = (await authed.get(f"{BASE}/conversations/{cu}/messages/history")).json()["items"]
    user_msg, a1 = items

    r = await authed.post(f"{BASE}/conversations/{cu}/messages/{a1['uuid']}/regenerate")
    assert r.status_code == 202 and r.json()["message_uuid"] is None
    await _run(spawned, model, "answer 2")
    items = (await authed.get(f"{BASE}/conversations/{cu}/messages/history")).json()["items"]
    assert items[-1]["content"] == "answer 2" and items[-1]["sibling_count"] == 2

    sib = (await authed.get(f"{BASE}/conversations/{cu}/messages/{a1['uuid']}/siblings")).json()
    assert [s["content"] for s in sib] == ["answer 1", "answer 2"]

    r = await authed.post(f"{BASE}/conversations/{cu}/messages/{a1['uuid']}/select-branch")
    assert r.json()["active_leaf_message_uuid"] == a1["uuid"]
    items = (await authed.get(f"{BASE}/conversations/{cu}/messages/history")).json()["items"]
    assert items[-1]["content"] == "answer 1"

    # regenerate from the user message itself
    r = await authed.post(f"{BASE}/conversations/{cu}/messages/{user_msg['uuid']}/regenerate")
    assert r.status_code == 202
    await _run(spawned, model, "answer 3")

    # edit: a sibling user message
    r = await authed.post(f"{BASE}/conversations/{cu}/messages/{user_msg['uuid']}/edit", json={"content": "question v2"})
    assert r.status_code == 202
    await _run(spawned, model, "answer v2")
    items = (await authed.get(f"{BASE}/conversations/{cu}/messages/history")).json()["items"]
    assert items[0]["content"] == "question v2" and items[0]["sibling_count"] == 2
    r = await authed.post(f"{BASE}/conversations/{cu}/messages/{items[1]['uuid']}/edit", json={"content": "x"})
    assert r.status_code == 422  # only user messages
    assert (await authed.post(f"{BASE}/conversations/{cu}/messages/nope/regenerate")).status_code == 404


async def test_feedback_and_delete_message(authed, spawned, published, model, fake_tools):
    body = await _start(authed)
    cu = body["conversation_uuid"]
    await _run(spawned, model, ("", ("testkit_read", {})), "final")
    items = (await authed.get(f"{BASE}/conversations/{cu}/messages/history")).json()["items"]
    last = items[-1]
    r = await authed.post(f"{BASE}/conversations/{cu}/messages/{last['uuid']}/feedback", json={"rating": "bad", "comment": "c" * 3000})
    assert r.json()["feedback_rating"] == "bad" and len(r.json()["feedback_comment"]) == 2000
    r = await authed.post(f"{BASE}/conversations/{cu}/messages/{last['uuid']}/feedback", json={"rating": None, "comment": "x"})
    assert r.json() == {"message_uuid": last["uuid"], "feedback_rating": None, "feedback_comment": None}

    first_assistant = items[1]
    assert (await authed.delete(f"{BASE}/conversations/{cu}/messages/{first_assistant['uuid']}")).status_code == 204
    items = (await authed.get(f"{BASE}/conversations/{cu}/messages/history")).json()["items"]
    assert [m["role"] for m in items] == ["user"]  # the whole assistant turn went, tool rows included
    assert (await authed.delete(f"{BASE}/conversations/{cu}/messages/{first_assistant['uuid']}")).status_code == 404


async def test_approval_flow_over_http(authed, user, spawned, published, model, fake_tools):
    body = await _start(authed, "send bob hi")
    cu = body["conversation_uuid"]
    await _run(spawned, model, ("", ("testkit_send", {"to": "bob", "text": "hi"})))
    assert fake_tools.write_calls == []

    runs = (await authed.get(f"{BASE}/conversations/{cu}/runs")).json()
    assert [r["status"] for r in runs] == ["awaiting_approval"]
    pend = (await authed.get(f"{BASE}/conversations/{cu}/pending")).json()
    assert len(pend) == 1 and pend[0]["action"][0]["title"] == "Send to bob"
    pu = pend[0]["uuid"]

    r = await authed.post(f"{BASE}/conversations/{cu}/pending/{pu}/resume", json={"decision": "approve", "allow": "session"})
    assert r.status_code == 200
    assert r.json()["allowed"] == {"testkit_send": "session"} and r.json()["status"] == "resuming"
    # a second decision on the same card is refused, nothing runs twice
    r2 = await authed.post(f"{BASE}/conversations/{cu}/pending/{pu}/resume", json={"decision": "approve"})
    assert r2.status_code == 409
    await _run(spawned, model, "Sent")
    assert fake_tools.write_calls == [{"to": "bob", "text": "hi"}]
    with SessionLocal() as db:
        perm = db.scalar(select(ToolPermission).where(ToolPermission.user_id == user.id))
        assert perm.scope == "session" and perm.conversation_id is not None

    assert (await authed.get(f"{BASE}/conversations/{cu}/pending")).json() == []
    r = await authed.post(f"{BASE}/conversations/{cu}/pending/nope/resume", json={"decision": "reject"})
    assert r.status_code == 404
    r = await authed.post(f"{BASE}/conversations/{cu}/pending/{pu}/resume", json={"decision": "maybe"})
    assert r.status_code == 422


async def test_resume_when_run_no_longer_waiting(authed, spawned, published, model, fake_tools):
    body = await _start(authed)
    cu = body["conversation_uuid"]
    run_uuid = await _run(spawned, model, ("", ("testkit_send", {"to": "a", "text": "b"})))
    with SessionLocal() as db:
        db.scalar(select(Run).where(Run.uuid == run_uuid)).status = "error"
        db.commit()
    pu = (await authed.get(f"{BASE}/conversations/{cu}/pending")).json()[0]["uuid"]
    r = await authed.post(f"{BASE}/conversations/{cu}/pending/{pu}/resume", json={"decision": "approve"})
    assert r.status_code == 409
    assert fake_tools.write_calls == []


async def test_cancel_and_release(authed, spawned, published, model, fake_tools):
    body = await _start(authed)
    cu = body["conversation_uuid"]
    run_uuid = await _run(spawned, model, ("", ("testkit_send", {"to": "a", "text": "b"})))
    pu = (await authed.get(f"{BASE}/conversations/{cu}/pending")).json()[0]["uuid"]

    # not stranded yet
    assert (await authed.post(f"{BASE}/conversations/{cu}/pending/{pu}/release")).status_code == 409
    # a server restart in the middle of resolving strands it
    with SessionLocal() as db:
        db.scalar(select(PendingAction).where(PendingAction.uuid == pu)).status = "resolving"
        db.scalar(select(Run).where(Run.uuid == run_uuid)).status = "error"
        db.commit()
    assert (await authed.post(f"{BASE}/conversations/{cu}/pending/{pu}/release")).status_code == 204
    with SessionLocal() as db:
        assert db.scalar(select(Run).where(Run.uuid == run_uuid)).status == "awaiting_approval"
    assert (await authed.post(f"{BASE}/conversations/{cu}/pending/nope/release")).status_code == 404

    assert (await authed.post(f"{BASE}/conversations/{cu}/runs/{run_uuid}/cancel")).status_code == 204
    assert (await authed.get(f"{BASE}/conversations/{cu}/runs")).json() == []
    assert (await authed.post(f"{BASE}/conversations/{cu}/runs/nope/cancel")).status_code == 404
    assert fake_tools.write_calls == []


async def test_attachments_upload_download_and_context(authed, user, spawned, published, model):
    files = [
        ("files", ("notes.txt", b"secret notes", "text/plain")),
        ("files", ("../evil?.png", b"\x89PNG....", "image/png")),
        ("files", ("blob.bin", b"\x00\x01", "application/octet-stream")),
    ]
    r = await authed.post(f"{BASE}/attachments", files=files)
    assert r.status_code == 200
    up = r.json()["files"]
    assert [f["content_type"] for f in up] == ["text/plain", "image/png", "application/octet-stream"]
    uuids = [f["uuid"] for f in up]

    with SessionLocal() as db:
        att = db.scalar(select(Attachment).where(Attachment.uuid == uuids[1]))
        from pathlib import Path

        stored = Path(att.path)
        assert stored.parent.name == str(user.id) and stored.parent.parent.name == "attachments"
        assert "?" not in stored.name and ".." not in stored.name and stored.name.endswith("_evil_.png")
        url = service.download_url(att)
    path = url.split("testserver")[1]
    r = await authed.get(path)
    assert r.status_code == 200 and r.content == b"\x89PNG...."
    assert (await authed.get(f"{BASE}/files/{uuids[1]}?sig=bad")).status_code == 403
    assert (await authed.get(f"{BASE}/files/missing?sig={service.file_signature('missing')}")).status_code == 404

    other = make_user()
    with SessionLocal() as db:
        db.add(Attachment(uuid="foreign-file", user_id=other.id, filename="x", path="x"))
        db.commit()
    body = await _start(authed, "", file_uuids=uuids + ["foreign-file"])
    await _run(spawned, model, "seen")
    msgs, _ = model.seen[-1]
    content = msgs[-1]["content"]
    assert isinstance(content, list)
    assert '<attachment name="notes.txt">\nsecret notes\n</attachment>' in content[0]["text"]
    assert "content not readable" in content[0]["text"]
    assert content[1]["type"] == "image_url" and content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    h = (await authed.get(f"{BASE}/conversations/{body['conversation_uuid']}/messages/history")).json()["items"]
    assert len(h[0]["attachments"]) == 3  # the other user's file was dropped
    assert h[0]["attachments"][1]["modality"] == "image"


async def test_upload_too_large(authed, monkeypatch):
    from app.ai import router as ai_router

    monkeypatch.setattr(ai_router, "MAX_UPLOAD_BYTES", 3)
    r = await authed.post(f"{BASE}/attachments", files=[("files", ("a.txt", b"1234", "text/plain"))])
    assert r.status_code == 413


async def test_attention_and_connections(authed):
    assert (await authed.get(f"{BASE}/attention")).json() == {"items": [], "meta": {"total": 0}}
    from app.integrations import INTEGRATIONS

    r = (await authed.get("/api/v1/integrations/connections")).json()["items"]
    assert [i["provider_key"] for i in r] == [i.id for i in INTEGRATIONS]
    assert all(i["status"] == "disconnected" for i in r)
    assert (await authed.get("/api/v1/integrations/connections?status=active")).json() == {"items": []}


async def test_model_context_drops_unanswered_calls(user):
    with SessionLocal() as db:
        conv = Conversation(user_id=user.id)
        db.add(conv)
        db.flush()
        u = service.add_message(db, conv, role="user", content="q")
        u.model_note = "[note]"
        a = service.add_message(
            db, conv, parent_uuid=u.uuid, role="assistant", content="",
            tool_calls=[{"id": "c1", "type": "function", "function": {"name": "x", "arguments": "{}"}},
                        {"id": "c2", "type": "function", "function": {"name": "y", "arguments": "{}"}}],
        )
        t = service.add_message(db, conv, parent_uuid=a.uuid, role="tool", content="r1", tool_call_id="c1")
        orphan = service.add_message(db, conv, parent_uuid=t.uuid, role="tool", content="r?", tool_call_id="zz")
        empty = service.add_message(db, conv, parent_uuid=orphan.uuid, role="assistant", content="")
        db.commit()
        ctx = service.model_context(db, conv, empty.uuid)
    assert ctx[0] == {"role": "user", "content": "[note]\n\nq"}
    assert [c["id"] for c in ctx[1]["tool_calls"]] == ["c1"]
    assert ctx[2] == {"role": "tool", "tool_call_id": "c1", "content": "r1"}
    assert len(ctx) == 3  # orphan tool row and the empty assistant row are dropped


def test_service_helpers():
    assert service.parse_args({"a": 1}) == {"a": 1}
    assert service.parse_args('{"a": 1}') == {"a": 1}
    assert service.parse_args("[1]") == {} and service.parse_args("{bad") == {} and service.parse_args(None) == {}
    assert service.iso(None) is None
    from datetime import datetime, timezone

    assert service.iso(datetime(2026, 1, 1, 12, 0)) == "2026-01-01T12:00:00Z"
    assert service.iso(datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)) == "2026-01-01T12:00:00Z"


def test_missing_attachment_file_in_context(user):
    with SessionLocal() as db:
        conv = Conversation(user_id=user.id)
        db.add(conv)
        db.add(Attachment(uuid="gone-file", user_id=user.id, filename="gone.txt", content_type="text/plain", path="/no/such/file"))
        db.flush()
        m = service.add_message(db, conv, role="user", content="", attachment_uuids=["gone-file"])
        m.model_note = "note"
        db.commit()
        ctx = service.model_context(db, conv, m.uuid)
        assert service.message_count(db, conv) == 1
        assert service.preview_text(db, conv) is None
        assert service.chain(db, conv, None) == []
    assert ctx[0]["content"][0]["text"] == "note\n\n[attachment gone.txt: file missing]"


async def test_user_delete_hook_removes_chat_data(user, spawned, published, model, authed):
    body = await _start(authed, "", file_uuids=[
        (await authed.post(f"{BASE}/attachments", files=[("files", ("a.txt", b"x", "text/plain"))])).json()["files"][0]["uuid"]
    ])
    await _run(spawned, model, "ok")
    service.delete_user_data(user.id)
    with SessionLocal() as db:
        assert db.scalar(select(Conversation).where(Conversation.user_id == user.id)) is None
        assert db.scalar(select(Attachment).where(Attachment.user_id == user.id)) is None
        assert db.scalar(select(Message).where(Message.content == "ok", Message.run_uuid == body["run_uuid"])) is None
