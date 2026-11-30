"""Fixtures for the core (non-integration) tests: no Centrifugo, no background runs."""

import pytest

from app.ai import runner, tools
from app.ai.tools import Tool, fn_schema


class Published(list):
    """Envelopes the runner published, in order."""

    def types(self) -> list[str]:
        return [e["event_type"] for e in self]

    def of(self, event_type: str) -> list[dict]:
        return [e for e in self if e["event_type"] == event_type]


@pytest.fixture
def published(monkeypatch) -> Published:
    """Swap Centrifugo publishing in the runner for an in-memory list (no network)."""
    out = Published()

    async def fake_publish(channel: str, data: dict) -> bool:
        out.append({**data, "_channel": channel})
        return True

    monkeypatch.setattr(runner, "publish", fake_publish)
    return out


@pytest.fixture
def spawned(monkeypatch) -> list:
    """Record runner.spawn calls instead of starting background tasks."""
    calls: list = []

    def fake_spawn(run_uuid: str, resume: dict | None = None) -> None:
        calls.append((run_uuid, resume))

    monkeypatch.setattr(runner, "spawn", fake_spawn)
    return calls


class FakeTools:
    """A tool provider with one read tool and one gated tool that count their executions."""

    CONNECTOR = "testkit"

    def __init__(self):
        self.read_calls: list[dict] = []
        self.write_calls: list[dict] = []

        async def read_impl(uid, args):
            self.read_calls.append(args)
            return {"items": [{"id": 1, "text": "hello"}]}

        async def write_impl(uid, args):
            self.write_calls.append(args)
            return {"sent": True, "to": args.get("to")}

        self.read = Tool(
            self.CONNECTOR,
            fn_schema("testkit_read", "Read test items.", {}, []),
            read_impl,
        )
        self.write = Tool(
            self.CONNECTOR,
            fn_schema(
                "testkit_send",
                "Send a test message.",
                {"to": {"type": "string"}, "text": {"type": "string"}},
                ["to", "text"],
            ),
            write_impl,
            gated=True,
            summarize=lambda a: (f"Send to {a['to']}", a["text"]),
        )

    def provider(self, user_id: int):
        return [self.read, self.write]


@pytest.fixture
def fake_tools(monkeypatch) -> FakeTools:
    kit = FakeTools()
    monkeypatch.setattr(tools, "_PROVIDERS", list(tools._PROVIDERS) + [kit.provider])
    return kit
