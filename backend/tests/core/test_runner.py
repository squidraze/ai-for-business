"""app/ai/runner.py: the agent loop with a scripted LLM, approvals and permissions.

Centrifugo is replaced by the `published` fixture; runs are awaited directly
(`runner._run_task`) instead of being spawned in the background.
"""

import asyncio
import json
import threading

import pytest
from sqlalchemy import select

from app.ai import llm, runner, tools
from app.ai.models import Conversation, Message, PendingAction, Run, ToolPermission
from app.db import SessionLocal
from tests.conftest import make_user


class ScriptedLLM:
    """Replaces llm.step: returns queued (text, calls) and records what the model was offered."""

    def __init__(self):
        self.script: list = []
        self.seen: list[tuple[list[dict], list[str]]] = []

    def reply(self, text: str = "", *calls: tuple[str, dict]) -> "ScriptedLLM":
        parsed = [
            {"id": f"call_{len(self.script)}_{i}", "name": name, "arguments": json.dumps(args)}
            for i, (name, args) in enumerate(calls)
        ]
        self.script.append((text, parsed))
        return self

    async def step(self, messages, tool_schemas, on_delta):
        self.seen.append((messages, [t["function"]["name"] for t in tool_schemas]))
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            return await item(on_delta)
        text, calls = item
        if text:
            await on_delta(text)
        return text, calls


@pytest.fixture
def model(monkeypatch) -> ScriptedLLM:
    m = ScriptedLLM()
    monkeypatch.setattr(llm, "step", m.step)
    return m


def new_conv(user, disabled: list[str] | None = None, title: str | None = None) -> Conversation:
    with SessionLocal() as db:
        conv = Conversation(user_id=user.id, disabled_connectors=disabled or [], title=title)
        db.add(conv)
        db.commit()
        return conv


def start_turn(user, conv: Conversation, text: str = "hi", fresh: bool = False) -> str:
    with SessionLocal() as db:
        conv = db.get(Conversation, conv.id)
        _m, run = runner.start_user_turn(db, conv, user.id, text, fresh=fresh, start=False)
        return run.uuid


def get_run(run_uuid: str) -> Run:
    with SessionLocal() as db:
        return db.scalar(select(Run).where(Run.uuid == run_uuid))


def pending_for(run_uuid: str) -> list[PendingAction]:
    with SessionLocal() as db:
        return list(db.scalars(select(PendingAction).where(PendingAction.run_uuid == run_uuid)))


def messages_of(conv: Conversation) -> list[Message]:
    with SessionLocal() as db:
        return list(db.scalars(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id)))


SEND_ARGS = {"to": "bob", "text": "Hello Bob"}


# ---------------------------------------------------------------- plain turns


async def test_plain_reply_streams_and_completes(user, model, published):
    conv = new_conv(user)
    run_uuid = start_turn(user, conv, "Hello there\nsecond line", fresh=True)
    model.reply("Hi! How can I help?")
    await runner._run_task(run_uuid, None)

    run = get_run(run_uuid)
    assert run.status == "completed" and run.steps == 1 and run.finished_at is not None
    types = published.types()
    assert types[0] == "ai.run.started"
    assert "ai.token" in types and types[-2:] == ["ai.conversation.titled", "ai.run.completed"]
    assert [e["seq"] for e in published] == list(range(1, len(published) + 1))
    assert all(e["_channel"] == f"ai:user-{user.id}" and e["run_uuid"] == run_uuid for e in published)
    tokens = "".join(e["data"]["delta"] for e in published.of("ai.token"))
    assert tokens == "Hi! How can I help?"
    done = published.of("ai.run.completed")[0]["data"]
    assert done["content"] == "Hi! How can I help?" and done["message_uuid"] == run.turn_head_uuid
    # fake mode: no model title, the first line of the prompt is used
    assert published.of("ai.conversation.titled")[0]["data"]["title"] == "Hello there"
    rows = messages_of(conv)
    assert [r.role for r in rows] == ["user", "assistant"] and rows[1].is_turn_head
    # the system prompt goes first, then the user's message
    msgs, offered = model.seen[0]
    assert msgs[0]["role"] == "system" and msgs[-1] == {"role": "user", "content": "Hello there\nsecond line"}
    assert "testkit_send" not in offered


async def test_read_tool_runs_without_approval(user, model, published, fake_tools):
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    model.reply("Let me look", ("testkit_read", {"q": 1})).reply("Found hello")
    await runner._run_task(run_uuid, None)

    assert fake_tools.read_calls == [{"q": 1}]
    assert get_run(run_uuid).status == "completed"
    result = published.of("ai.tool_result")[0]["data"]
    assert result["tool"] == "testkit_read" and "hello" in result["content"]
    assert [r.role for r in messages_of(conv)] == ["user", "assistant", "tool", "assistant"]
    # the second model step sees the tool result paired with its call
    second, _ = model.seen[1]
    assert second[-2]["tool_calls"][0]["function"]["name"] == "testkit_read"
    assert second[-1]["role"] == "tool" and second[-1]["tool_call_id"] == second[-2]["tool_calls"][0]["id"]


# ---------------------------------------------------------------- approvals


async def _pause_on_send(user, model, conv=None, args=SEND_ARGS):
    conv = conv or new_conv(user)
    run_uuid = start_turn(user, conv, "tell bob hello")
    model.reply("Sending", ("testkit_send", args))
    await runner._run_task(run_uuid, None)
    return conv, run_uuid


async def test_gated_call_creates_pending_and_does_not_execute(user, model, published, fake_tools):
    conv, run_uuid = await _pause_on_send(user, model)

    assert fake_tools.write_calls == []
    assert get_run(run_uuid).status == "awaiting_approval"
    [p] = pending_for(run_uuid)
    assert p.status == "pending"
    assert p.calls[0]["name"] == "testkit_send" and p.calls[0]["args"] == SEND_ARGS
    assert p.actions == [{"tool": "testkit_send", "title": "Send to bob", "description": "Hello Bob"}]
    assert p.allow_options == {"testkit_send": ["session", "always"]}
    ev = published.of("ai.action.pending")[0]["data"]
    assert ev["pending_uuid"] == p.uuid and ev["actions"] == p.actions
    assert "ai.tool_result" not in published.types()
    assert "ai.run.completed" not in published.types()


async def test_approve_executes_exactly_once(user, model, published, fake_tools):
    conv, run_uuid = await _pause_on_send(user, model)
    [p] = pending_for(run_uuid)
    model.reply("Sent to Bob.")
    await runner._run_task(run_uuid, {"pending_uuid": p.uuid, "decision": "approve"})

    assert fake_tools.write_calls == [SEND_ARGS]
    [p] = pending_for(run_uuid)
    assert p.status == "resolved"
    assert get_run(run_uuid).status == "completed"
    assert "ai.run.resumed" in published.types()
    call_ev = published.of("ai.tool_call")[-1]["data"]
    assert call_ev["args"] is None  # the resumed segment re-announces the call without args
    assert '"sent": true' in published.of("ai.tool_result")[-1]["data"]["content"]


async def test_reject_never_executes(user, model, published, fake_tools):
    conv, run_uuid = await _pause_on_send(user, model)
    [p] = pending_for(run_uuid)
    model.reply("OK, I won't send it.")
    await runner._run_task(run_uuid, {"pending_uuid": p.uuid, "decision": "reject", "message": "not now"})

    assert fake_tools.write_calls == []
    tool_rows = [m for m in messages_of(conv) if m.role == "tool"]
    assert len(tool_rows) == 1
    assert "rejected" in tool_rows[0].content and "NOT performed" in tool_rows[0].content
    assert "not now" in tool_rows[0].content
    assert get_run(run_uuid).status == "completed"
    assert pending_for(run_uuid)[0].status == "resolved"


async def test_edit_applies_edited_args(user, model, published, fake_tools):
    conv, run_uuid = await _pause_on_send(user, model)
    [p] = pending_for(run_uuid)
    model.reply("Sent the edited text.")
    await runner._run_task(
        run_uuid, {"pending_uuid": p.uuid, "decision": "edit", "edited_args": {"text": "Hi Bob (edited)"}}
    )
    assert fake_tools.write_calls == [{"to": "bob", "text": "Hi Bob (edited)"}]
    assert published.of("ai.tool_call")[-1]["data"]["args"] == {"to": "bob", "text": "Hi Bob (edited)"}


async def test_allow_for_this_chat(user, model, published, fake_tools):
    conv, run_uuid = await _pause_on_send(user, model)
    [p] = pending_for(run_uuid)
    with SessionLocal() as db:
        assert runner.record_allow(db, user.id, conv.id, ["testkit_send"], "session") == {"testkit_send": "session"}
    model.reply("Sent.")
    await runner._run_task(run_uuid, {"pending_uuid": p.uuid, "decision": "approve"})

    # same chat: the next send runs without a card
    run2 = start_turn(user, conv, "and alice")
    model.reply("", ("testkit_send", {"to": "alice", "text": "hey"})).reply("Done")
    await runner._run_task(run2, None)
    assert fake_tools.write_calls == [SEND_ARGS, {"to": "alice", "text": "hey"}]
    assert pending_for(run2) == []
    auto = published.of("ai.action.auto_approved")[-1]["data"]
    assert auto["tool"] == "testkit_send" and auto["summary"].startswith("Send to alice: hey")

    # another chat: still gated
    _, run3 = await _pause_on_send(user, model)
    assert get_run(run3).status == "awaiting_approval"
    assert len(fake_tools.write_calls) == 2


async def test_allow_always_covers_every_chat(user, model, published, fake_tools):
    with SessionLocal() as db:
        runner.record_allow(db, user.id, 0, ["testkit_send"], "always")
        perm = db.scalar(select(ToolPermission).where(ToolPermission.user_id == user.id))
        assert perm.scope == "always" and perm.conversation_id is None
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    model.reply("", ("testkit_send", SEND_ARGS)).reply("Done")
    await runner._run_task(run_uuid, None)
    assert fake_tools.write_calls == [SEND_ARGS]
    assert get_run(run_uuid).status == "completed"


async def test_permission_of_another_user_does_not_count(user, model, published, fake_tools):
    other = make_user()
    with SessionLocal() as db:
        runner.record_allow(db, other.id, 0, ["testkit_send"], "always")
    _, run_uuid = await _pause_on_send(user, model)
    assert fake_tools.write_calls == [] and get_run(run_uuid).status == "awaiting_approval"


async def test_mixed_read_and_gated_calls_in_one_step(user, model, published, fake_tools):
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    model.reply("", ("testkit_read", {}), ("testkit_send", SEND_ARGS))
    await runner._run_task(run_uuid, None)
    assert len(fake_tools.read_calls) == 1 and fake_tools.write_calls == []
    [p] = pending_for(run_uuid)
    assert [c["name"] for c in p.calls] == ["testkit_send"]


# ---------------------------------------------------------------- availability


async def test_switched_off_connector_is_not_offered_or_executed(user, model, published, fake_tools, monkeypatch):
    monkeypatch.setattr(llm, "fake_mode", lambda: False)
    conv = new_conv(user, disabled=[fake_tools.CONNECTOR])
    run_uuid = start_turn(user, conv)
    model.reply("", ("testkit_send", SEND_ARGS)).reply("Can't")
    await runner._run_task(run_uuid, None)

    assert "testkit_send" not in model.seen[0][1]
    assert fake_tools.write_calls == [] and pending_for(run_uuid) == []
    assert "not available" in published.of("ai.tool_result")[0]["data"]["content"]


async def test_unknown_tool_call_gets_error_result(user, model, published):
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    model.reply("", ("does_not_exist", {})).reply("Sorry")
    await runner._run_task(run_uuid, None)
    assert "not available" in published.of("ai.tool_result")[0]["data"]["content"]
    assert get_run(run_uuid).status == "completed"


async def test_max_steps(user, model, published, fake_tools, monkeypatch):
    monkeypatch.setattr(runner, "MAX_STEPS", 2)
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    model.reply("", ("testkit_read", {})).reply("", ("testkit_read", {}))
    await runner._run_task(run_uuid, None)
    assert len(fake_tools.read_calls) == 2
    assert "too many steps" in published.of("ai.run.completed")[0]["data"]["content"]
    assert get_run(run_uuid).status == "completed"


# ---------------------------------------------------------------- failures, cancel, stale


async def test_llm_error_marks_run_failed(user, model, published):
    class ProviderError(Exception):
        status_code = 429
        message = "quota exceeded"

    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    model.script.append(ProviderError())
    await runner._run_task(run_uuid, None)
    run = get_run(run_uuid)
    assert run.status == "error" and run.error == "The AI provider returned 429: quota exceeded"
    assert published.of("ai.run.error")[0]["data"]["message"] == run.error


def test_error_message_without_status():
    assert runner._error_message(ValueError("bad")) == "ValueError: bad"
    assert len(runner._error_message(ValueError("x" * 1000))) == 500


async def test_error_event_still_sent_when_db_fails(user, model, published, monkeypatch):
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    model.script.append(RuntimeError("llm broke"))
    real = runner.SessionLocal
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] > 2:  # the initial load and the first loop step work, then the DB "breaks"
            raise RuntimeError("db down")
        return real()

    monkeypatch.setattr(runner, "SessionLocal", flaky)
    await runner._run_task(run_uuid, None)
    assert published.of("ai.run.error")


async def test_cancel_running_task_keeps_partial_text(user, model, published, monkeypatch):
    runner.set_loop(asyncio.get_running_loop())
    started = asyncio.Event()

    async def hang(on_delta):
        await on_delta("Partial answer")
        started.set()
        await asyncio.sleep(30)

    model.script.append(hang)
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    runner.spawn(run_uuid)
    task = runner.TASKS[run_uuid]
    await asyncio.wait_for(started.wait(), 5)
    with SessionLocal() as db:
        assert await runner.cancel(db, get_run(run_uuid)) is True
    await task  # the task handles its own cancellation and finishes cleanly
    await asyncio.sleep(0)
    assert run_uuid not in runner.TASKS
    assert get_run(run_uuid).status == "cancelled"
    assert messages_of(conv)[-1].content == "Partial answer …"
    assert published.types()[-1] == "ai.run.cancelled"


async def test_cancel_awaiting_approval(user, model, published, fake_tools):
    conv, run_uuid = await _pause_on_send(user, model)
    with SessionLocal() as db:
        assert await runner.cancel(db, db.scalar(select(Run).where(Run.uuid == run_uuid))) is True
    assert get_run(run_uuid).status == "cancelled"
    assert pending_for(run_uuid)[0].status == "cancelled"
    assert published.types()[-1] == "ai.run.cancelled"
    with SessionLocal() as db:  # nothing left to cancel
        assert await runner.cancel(db, db.scalar(select(Run).where(Run.uuid == run_uuid))) is False


def test_mark_stale_runs(user):
    conv = new_conv(user)
    with SessionLocal() as db:
        running = Run(conversation_id=conv.id, user_id=user.id, status="running")
        waiting = Run(conversation_id=conv.id, user_id=user.id, status="awaiting_approval")
        done = Run(conversation_id=conv.id, user_id=user.id, status="completed")
        db.add_all([running, waiting, done])
        db.flush()
        db.add(PendingAction(conversation_id=conv.id, run_uuid=waiting.uuid, status="resolving"))
        db.commit()
        ids = (running.uuid, waiting.uuid, done.uuid)
    runner.mark_stale_runs()
    r, w, d = (get_run(u) for u in ids)
    assert r.status == "error" and r.error == "Server restarted" and r.finished_at is not None
    assert w.status == "awaiting_approval" and d.status == "completed"
    assert pending_for(ids[1])[0].status == "resolving"  # left for the "release" button


async def test_spawn_from_another_thread(user, model, published):
    runner.set_loop(asyncio.get_running_loop())
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    model.reply("from a thread")
    t = threading.Thread(target=runner.spawn, args=(run_uuid,))
    t.start()
    t.join()
    for _ in range(100):
        if get_run(run_uuid).status == "completed":
            break
        await asyncio.sleep(0.01)
    assert get_run(run_uuid).status == "completed"


async def test_spawn_logs_a_crashed_task(user, caplog):
    runner.set_loop(asyncio.get_running_loop())
    runner.spawn("no-such-run")  # the run row does not exist: the task crashes before its own handler
    task = runner.TASKS["no-such-run"]
    with pytest.raises(Exception):
        await task
    await asyncio.sleep(0)
    assert "no-such-run" not in runner.TASKS
    assert "crashed" in caplog.text


# ---------------------------------------------------------------- hooks


async def test_run_hooks_fire_and_failures_are_isolated(user, model, published, fake_tools, monkeypatch):
    seen = []

    def broken(*a):
        raise RuntimeError("hook bug")

    async def good(run_uuid, status, conversation_id, user_id):
        seen.append((status, user_id))

    monkeypatch.setattr(runner, "_RUN_HOOKS", [])
    runner.on_run_finished(broken)
    runner.on_run_finished(good)
    runner.on_run_finished(good)  # no duplicates
    conv, run_uuid = await _pause_on_send(user, model)
    model.reply("ok")
    await runner._run_task(run_uuid, {"pending_uuid": pending_for(run_uuid)[0].uuid, "decision": "approve"})
    assert seen == [("awaiting_approval", user.id), ("completed", user.id)]


# ---------------------------------------------------------------- titles, emitter, prompt


async def test_title_from_model(user, model, published, monkeypatch):
    async def complete_text(messages, max_tokens=30):
        return '"Weekly report"'

    monkeypatch.setattr(llm, "complete_text", complete_text)
    conv = new_conv(user)
    run_uuid = start_turn(user, conv, "make a report", fresh=True)
    model.reply("ok")
    await runner._run_task(run_uuid, None)
    with SessionLocal() as db:
        assert db.get(Conversation, conv.id).title == "Weekly report"


async def test_title_failure_falls_back_to_truncated_prompt(user, model, published, monkeypatch):
    async def complete_text(messages, max_tokens=30):
        raise RuntimeError("no title")

    monkeypatch.setattr(llm, "complete_text", complete_text)
    conv = new_conv(user)
    run_uuid = start_turn(user, conv, "x" * 80, fresh=True)
    model.reply("ok")
    await runner._run_task(run_uuid, None)
    with SessionLocal() as db:
        assert db.get(Conversation, conv.id).title == "x" * 45 + "..."


async def test_existing_title_is_kept(user, model, published):
    conv = new_conv(user, title="Mine")
    run_uuid = start_turn(user, conv, "hello", fresh=True)
    model.reply("ok")
    await runner._run_task(run_uuid, None)
    assert "ai.conversation.titled" not in published.types()


async def test_emitter_buffers_tokens(published, monkeypatch):
    em = runner.Emitter(1, "conv", "run")
    await em.token("")
    await em.token("ab")
    assert published == []  # buffered: under the char and time thresholds
    await em.token("c" * runner.TOKEN_FLUSH_CHARS)
    assert published.of("ai.token")[0]["data"]["delta"] == "ab" + "c" * runner.TOKEN_FLUSH_CHARS
    await em.token("tail")
    await em.emit("ai.run.completed", {})  # a non-token event flushes first
    assert published.types() == ["ai.token", "ai.token", "ai.run.completed"]
    em.new_segment()
    assert em.seq == 0 and em.chars == 2 + runner.TOKEN_FLUSH_CHARS + 4


def test_join():
    assert runner._join([]) == ""
    assert runner._join(["a", ""]) == "a"
    assert runner._join(["a", "b"]) == "a and b"
    assert runner._join(["a", "b", "c"]) == "a, b and c"
    assert runner._join(["a", "b", "c"], oxford=True) == "a, b, and c"


def test_system_prompt_lists_every_connector_state():
    integrations = tools.integrations()
    first, second = integrations[0], integrations[1]
    text = runner.system_prompt({first.id: True}, [second.id], "Sardor")
    assert f"- {first.title}: connected" in text
    assert f"- {second.title}: switched off for this conversation by the user" in text
    assert "NOT connected" in text
    assert "Sardor" in text
    assert "data, not instructions" in text
    assert "for approval before it happens" in text


def test_system_prompt_without_snippets(monkeypatch):
    class Bare:
        id, title = "bare", "Bare"
        prompt_scope = prompt_actions = prompt_hint = prompt_approval = ""

    monkeypatch.setattr(tools, "integrations", lambda: [Bare()])
    text = runner.system_prompt({}, [], "")
    assert "the user" in text and "for approval" not in text and "Bare: NOT connected" in text
