"""Tool.validate: invalid model args never reach an approval card or the provider."""

from app.ai import runner, tools
from tests.core.test_runner import get_run, messages_of, model, new_conv, pending_for, start_turn  # noqa: F401 (fixture)


def _validate(args: dict) -> dict:
    to = str(args["to"]).strip().lower()
    if not to.isalpha():
        raise ValueError("to: only letters")
    if len(str(args.get("text", ""))) > 10:
        raise ValueError("text: too long")
    return {**args, "to": to}


def _arm(fake_tools):
    fake_tools.write.validate = _validate
    fake_tools.read.validate = lambda a: (_ for _ in ()).throw(ValueError("q: bad")) if a.get("q") == "bad" else None


async def test_invalid_gated_args_create_no_pending_action(user, model, published, fake_tools):
    _arm(fake_tools)
    model.reply("", ("testkit_send", {"to": "b0b!", "text": "hi"})).reply("Sorry, fixed.")
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    await runner._run_task(run_uuid, None)

    assert pending_for(run_uuid) == []
    assert fake_tools.write_calls == []
    [res] = published.of("ai.tool_result")
    assert "invalid arguments for testkit_send" in res["data"]["content"] and "only letters" in res["data"]["content"]
    assert get_run(run_uuid).status == "completed"
    tool_msgs = [m for m in messages_of(conv) if m.role == "tool"]
    assert tool_msgs and "only letters" in tool_msgs[0].content


async def test_valid_args_are_normalised_before_the_card_and_execution(user, model, published, fake_tools, spawned):
    _arm(fake_tools)
    model.reply("", ("testkit_send", {"to": "  BOB ", "text": "hi"}))
    conv = new_conv(user)
    run_uuid = start_turn(user, conv)
    await runner._run_task(run_uuid, None)

    [p] = pending_for(run_uuid)
    assert p.calls[0]["args"]["to"] == "bob"
    assert p.actions[0]["title"] == "Send to bob"
    assert fake_tools.write_calls == []


async def test_missing_required_arg_is_reported(user, fake_tools):
    _arm(fake_tools)
    _, err = fake_tools.write.check({"text": "x"})
    assert err == "Error: missing required argument 'to'."


async def test_execute_validates_too(user, fake_tools):
    _arm(fake_tools)
    out = await tools.execute(user.id, "testkit_read", {"q": "bad"})
    assert out.startswith("Error: invalid arguments for testkit_read") and fake_tools.read_calls == []
    ok = await tools.execute(user.id, "testkit_read", {"q": "fine"})
    assert "hello" in ok and fake_tools.read_calls == [{"q": "fine"}]


def test_tool_without_validate_keeps_args(fake_tools):
    args = {"a": 1}
    assert fake_tools.read.check(args) == (args, None)


def test_telegram_send_is_validated_before_the_card():
    from app.integrations.telegram.tools import TOOLS

    send = next(t for t in TOOLS if t.name == "telegram_send_message")
    _, err = send.check({"chat": "@ali_v", "text": "x" * 5000})
    assert err and "too long" in err.lower()
    args, err = send.check({"chat": "@ali_v", "text": "Salom"})
    assert err is None and args["text"] == "Salom"


def test_non_object_args_are_refused_cleanly(fake_tools):
    _arm(fake_tools)
    for bad in ("text", ["a"], None, 5):
        _, err = fake_tools.write.check(bad)
        assert err == "Error: invalid arguments for testkit_send: arguments must be a JSON object."
