"""app/ai/llm.py: streaming tool-call assembly (OpenAI and Gemini shapes) and the fake model."""

import json
from types import SimpleNamespace as NS

import pytest

from app.ai import llm
from app.config import settings
from app.integrations.base import DemoCall


def chunk(content=None, tool_calls=None, empty=False, no_delta=False):
    if empty:
        return NS(choices=[])
    if no_delta:
        return NS(choices=[NS(delta=None)])
    return NS(choices=[NS(delta=NS(content=content, tool_calls=tool_calls))])


def tc(index=0, id=None, name=None, args=None, extra=None):
    fn = NS(name=name, arguments=args) if (name or args) else None
    return NS(index=index, id=id, function=fn, model_extra={"extra_content": extra} if extra else {})


class FakeOpenAI:
    def __init__(self, chunks=None, text=None):
        self.kwargs = None
        self._chunks = chunks or []
        self._text = text
        self.chat = NS(completions=NS(create=self.create))

    async def create(self, **kwargs):
        self.kwargs = kwargs
        if not kwargs.get("stream"):
            return NS(choices=[NS(message=NS(content=self._text))])

        async def gen():
            for c in self._chunks:
                yield c

        return gen()


@pytest.fixture
def real_mode(monkeypatch):
    monkeypatch.setattr(settings, "AI_FAKE", False)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(settings, "AI_MODEL", "test-model")


@pytest.fixture
def no_sleep(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr(llm.asyncio, "sleep", instant)


def test_mode_and_model_name(monkeypatch):
    assert llm.fake_mode() is True and llm.model_name() == "fake"
    monkeypatch.setattr(settings, "AI_FAKE", False)
    assert llm.fake_mode() is True  # still no key
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "k")
    monkeypatch.setattr(settings, "AI_MODEL", "m")
    assert llm.fake_mode() is False and llm.model_name() == "m"


async def test_openai_parallel_calls_by_index(real_mode, monkeypatch):
    fake = FakeOpenAI([
        chunk(empty=True),
        chunk(no_delta=True),
        chunk(content="Hel"),
        chunk(content="lo"),
        chunk(tool_calls=[tc(0, "call_a", "tg_send", '{"to":'), tc(1, "call_b", "tg_read", "{}")]),
        chunk(tool_calls=[tc(0, None, None, '"bob"}')]),
    ])
    monkeypatch.setattr(llm, "_openai", lambda: fake)
    deltas = []

    async def on_delta(d):
        deltas.append(d)

    text, calls = await llm.step([{"role": "user", "content": "x"}], [{"type": "function"}], on_delta)
    assert text == "Hello" and deltas == ["Hel", "lo"]
    assert calls == [
        {"id": "call_a", "name": "tg_send", "arguments": '{"to":"bob"}'},
        {"id": "call_b", "name": "tg_read", "arguments": "{}"},
    ]
    assert fake.kwargs["model"] == "test-model" and fake.kwargs["tool_choice"] == "auto" and fake.kwargs["stream"]


async def test_gemini_parallel_calls_at_index_zero_with_signature(real_mode, monkeypatch):
    sig = {"google": {"thought_signature": "abc"}}
    fake = FakeOpenAI([
        chunk(tool_calls=[tc(None, "g1", "a_tool", "{}", extra=sig)]),
        chunk(tool_calls=[tc(None, "g2", "b_tool", None)]),
        chunk(tool_calls=[tc(None, None, None, None)]),  # nameless garbage is dropped
    ])
    monkeypatch.setattr(llm, "_openai", lambda: fake)

    async def on_delta(d):
        pass

    text, calls = await llm.step([], [], on_delta)
    assert text == ""
    assert calls == [
        {"id": "g1", "name": "a_tool", "arguments": "{}", "extra_content": sig},
        {"id": "g2", "name": "b_tool", "arguments": "{}"},
    ]
    assert "tools" not in fake.kwargs


async def test_call_without_id_gets_one(real_mode, monkeypatch):
    fake = FakeOpenAI([chunk(tool_calls=[tc(0, None, "x_tool", "{}")])])
    monkeypatch.setattr(llm, "_openai", lambda: fake)

    async def on_delta(d):
        pass

    _, calls = await llm.step([], [], on_delta)
    assert calls == [{"id": "call_0", "name": "x_tool", "arguments": "{}"}]


async def test_complete_text(real_mode, monkeypatch):
    fake = FakeOpenAI(text="  A title  ")
    monkeypatch.setattr(llm, "_openai", lambda: fake)
    assert await llm.complete_text([{"role": "user", "content": "x"}]) == "A title"
    assert fake.kwargs["max_tokens"] == 30
    fake._text = None
    assert await llm.complete_text([]) == ""


async def test_complete_text_fake_mode():
    assert await llm.complete_text([]) == ""


def test_openai_client_has_short_timeout(real_mode, monkeypatch):
    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(settings, "OPENAI_BASE_URL", "https://example.invalid/v1")
    client = llm._openai()
    assert llm._openai() is client
    assert client.max_retries == 1
    assert client.timeout.read == 120.0 and client.timeout.connect == 15.0
    assert str(client.base_url).startswith("https://example.invalid/v1")
    monkeypatch.setattr(llm, "_client", None)


# ---------------------------------------------------------------- fake model


async def _collect(messages):
    deltas = []

    async def on_delta(d):
        deltas.append(d)

    text, calls = await llm.step(messages, [], on_delta)
    return text, calls, "".join(deltas)


async def test_fake_canned_reply(no_sleep):
    text, calls, streamed = await _collect([{"role": "user", "content": "hello"}])
    assert calls == [] and text == streamed and text.endswith("You wrote: hello")
    assert "/tool" in text and "/hitl" in text


async def test_fake_hitl_and_tool_commands(no_sleep):
    demo_tool, demo_approval = llm._demo_calls()
    assert demo_tool is not None and demo_approval is not None
    text, calls, _ = await _collect([{"role": "user", "content": "/hitl hi there"}])
    assert text == demo_approval.intro and calls[0]["name"] == demo_approval.tool
    assert json.loads(calls[0]["arguments"]) == demo_approval.args("hi there")
    _, calls, _ = await _collect([{"role": "user", "content": [{"type": "text", "text": "/tool"}, {"type": "image_url"}]}])
    assert calls[0]["name"] == demo_tool.tool


async def test_fake_after_tool_result(no_sleep):
    text, calls, _ = await _collect([{"role": "user", "content": "/tool"}, {"role": "tool", "content": "R" * 500}])
    assert calls == [] and text.startswith("Tool finished.") and "R" * 300 in text and "R" * 301 not in text


async def test_fake_without_demo_calls(no_sleep, monkeypatch):
    monkeypatch.setattr(llm, "_demo_calls", lambda: (None, None))
    text, calls, _ = await _collect([])
    assert calls == [] and "/tool" not in text and text.endswith("You wrote: ")


async def test_fake_with_only_tool_demo(no_sleep, monkeypatch):
    monkeypatch.setattr(llm, "_demo_calls", lambda: (DemoCall("intro", "t_read"), None))
    text, _, _ = await _collect([{"role": "user", "content": "/hitl"}])
    assert "/tool" in text and "/hitl" not in text.split("You wrote")[0]
