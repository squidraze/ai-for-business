"""app/ai/tools.py: execution helper, result text, truncation, gating, filtering."""

import pytest

from app.ai import tools
from app.ai.tools import EMPTY_RESULT, MAX_RESULT_CHARS, Tool, fn_schema
from app.integrations.errors import IntegrationError, NotConnected
from app.lib.errors import ApiError


def _tool(impl, name="kit_tool", connector="kit", **kw) -> Tool:
    return Tool(connector, fn_schema(name, "d", {"q": {"type": "string"}}, []), impl, **kw)


@pytest.fixture
def provide(monkeypatch):
    """Offer the given tools through a provider for the duration of a test."""

    def _provide(*ts):
        monkeypatch.setattr(tools, "_PROVIDERS", list(tools._PROVIDERS) + [lambda uid: list(ts)])

    return _provide


def test_fn_schema_shape():
    s = fn_schema("n", "desc", {"a": {"type": "string"}}, ["a"])
    assert s == {
        "type": "function",
        "function": {
            "name": "n",
            "description": "desc",
            "parameters": {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]},
        },
    }


def test_describe_uses_summary_and_falls_back_on_error():
    t = _tool(None, summarize=lambda a: ("Title", 42))
    assert t.describe({}) == ("Title", "42")

    def broken(a):
        raise KeyError("to")

    t = _tool(None, summarize=broken)
    title, detail = t.describe({"to": None, "text": "x" * 5000})
    assert title == "kit_tool" and len(detail) == 2000
    assert _tool(None).describe({"q": "hi"}) == ("kit_tool", '{"q": "hi"}')


async def test_execute_unknown_tool(user):
    assert await tools.execute(user.id, "nope_tool", {}) == "Error: unknown tool 'nope_tool'."


async def test_execute_returns_json_text(user, provide):
    async def impl(uid, args):
        assert uid == user.id
        return {"echo": args["q"], "uz": "Салом"}

    provide(_tool(impl))
    assert await tools.execute(user.id, "kit_tool", {"q": "x"}) == '{"echo": "x", "uz": "Салом"}'


@pytest.mark.parametrize("result, expected", [
    ([], EMPTY_RESULT),
    ({"items": [], "next": None}, EMPTY_RESULT),
    (None, "ok"),
    ("plain text", "plain text"),
    ({"items": [1]}, '{"items": [1]}'),
])
async def test_execute_empty_and_plain(user, provide, result, expected):
    async def impl(uid, args):
        return result

    provide(_tool(impl))
    assert await tools.execute(user.id, "kit_tool", None) == expected


async def test_execute_truncates_long_results(user, provide):
    async def impl(uid, args):
        return "a" * (MAX_RESULT_CHARS + 500)

    provide(_tool(impl))
    out = await tools.execute(user.id, "kit_tool", {})
    assert out == "a" * MAX_RESULT_CHARS + "\n…[truncated]"


async def test_execute_exactly_at_limit_is_not_truncated(user, provide):
    async def impl(uid, args):
        return "b" * MAX_RESULT_CHARS

    provide(_tool(impl))
    assert await tools.execute(user.id, "kit_tool", {}) == "b" * MAX_RESULT_CHARS


async def test_execute_not_connected_is_explicit_text(user, provide):
    async def impl(uid, args):
        raise NotConnected("kit")

    provide(_tool(impl))
    out = await tools.execute(user.id, "kit_tool", {})
    assert out.startswith("Error: kit is not connected.") and "Connectors screen" in out


async def test_execute_not_connected_uses_integration_title(user):
    """For a registry integration the model reads its title, e.g. 'Telegram is not connected'."""
    from app.integrations import INTEGRATIONS

    integ = next(i for i in INTEGRATIONS if i.tools)
    tool = integ.tools[0]
    original = tool.impl

    async def impl(uid, args):
        raise NotConnected(integ.id)

    tool.impl = impl
    try:
        out = await tools.execute(user.id, tool.name, {})
    finally:
        tool.impl = original
    assert out.startswith(f"Error: {integ.title} is not connected.")


async def test_execute_api_error_message(user, provide):
    async def impl(uid, args):
        raise IntegrationError(502, "kit_unavailable", "Can't reach Kit, try again")

    provide(_tool(impl))
    assert await tools.execute(user.id, "kit_tool", {}) == "Error: kit_tool failed: Can't reach Kit, try again"


async def test_execute_plain_api_error(user, provide):
    async def impl(uid, args):
        raise ApiError(404, "kit_not_found")

    provide(_tool(impl))
    assert await tools.execute(user.id, "kit_tool", {}) == "Error: kit_tool failed: Kit not found"


async def test_execute_key_error_is_missing_argument(user, provide):
    async def impl(uid, args):
        return args["chat_id"]

    provide(_tool(impl))
    assert await tools.execute(user.id, "kit_tool", {}) == "Error: missing required argument 'chat_id'."


async def test_execute_other_exceptions(user, provide):
    class WithDetail(Exception):
        detail = "detailed"

    async def a(uid, args):
        raise WithDetail()

    async def b(uid, args):
        raise RuntimeError()

    provide(_tool(a, name="kit_a"), _tool(b, name="kit_b"))
    assert await tools.execute(user.id, "kit_a", {}) == "Error: kit_a failed: detailed"
    assert await tools.execute(user.id, "kit_b", {}) == "Error: kit_b failed: RuntimeError"


async def test_provider_failures_are_isolated(user, monkeypatch):
    async def async_provider(uid):
        return [_tool(None, name="kit_async")]

    def broken(uid):
        raise RuntimeError("provider down")

    monkeypatch.setattr(tools, "_PROVIDERS", [broken, async_provider, lambda uid: None])
    assert [t.name for t in await tools.provided_tools(user.id)] == ["kit_async"]


def test_register_tool_provider_is_idempotent(monkeypatch):
    monkeypatch.setattr(tools, "_PROVIDERS", [])

    def p(uid):
        return []

    assert tools.register_tool_provider(p) is p
    tools.register_tool_provider(p)
    assert tools._PROVIDERS == [p]


async def test_get_tool_finds_integration_and_provided_tools(user, provide):
    provide(_tool(None, name="kit_x"))
    first_integration_tool = tools.all_tools()[0]
    assert await tools.get_tool(user.id, first_integration_tool.name) is first_integration_tool
    assert (await tools.get_tool(user.id, "kit_x")).name == "kit_x"
    assert await tools.get_tool(user.id, "missing") is None


async def test_connector_status_treats_exceptions_as_disconnected(user, monkeypatch):
    class Boom:
        id = "boom"
        title = "Boom"
        tools: list = []

        async def status(self, uid):
            raise RuntimeError("provider unreachable")

    class Ok:
        id = "ok"
        title = "Ok"
        tools = [_tool(None, name="ok_read", connector="ok")]

        async def status(self, uid):
            return True

    monkeypatch.setattr(tools, "integrations", lambda: [Boom(), Ok()])
    assert await tools.connector_status(user.id) == {"boom": False, "ok": True}
    assert tools.connector_titles() == {"boom": "Boom", "ok": "Ok"}


async def test_available_tools_filters_disconnected_and_disabled(user, monkeypatch):
    on_tool = _tool(None, name="on_read", connector="on")
    off_tool = _tool(None, name="off_read", connector="off")
    prov_tool = _tool(None, name="prov_read", connector="prov")

    class I:
        def __init__(self, id_, connected, ts):
            self.id, self.title, self._c, self.tools = id_, id_, connected, ts

        async def status(self, uid):
            return self._c

    monkeypatch.setattr(tools, "integrations", lambda: [I("on", True, [on_tool]), I("off", False, [off_tool])])
    monkeypatch.setattr(tools, "_PROVIDERS", [lambda uid: [prov_tool]])

    offered, status = await tools.available_tools(user.id, None)
    assert [t.name for t in offered] == ["on_read", "prov_read"]
    assert status == {"on": True, "off": False}

    offered, _ = await tools.available_tools(user.id, ["on", "prov"])
    assert offered == []


async def test_fresh_user_gets_no_integration_tools(user):
    offered, status = await tools.available_tools(user.id, [])
    assert not any(status.values())
    assert all(t.connector == "schedules" for t in offered)
    assert {t.name for t in offered} >= {"schedule_list", "schedule_create"}
