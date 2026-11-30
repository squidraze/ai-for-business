"""The integration contract, checked for EVERY integration in the registry."""

import ast
import re
from pathlib import Path

import pytest

from app.ai import tools as ai_tools
from app.integrations import INTEGRATIONS
from app.integrations.base import Integration
from app.lib.errors import MESSAGES

APP_DIR = Path(__file__).resolve().parents[2] / "app"
INTEGRATIONS_DIR = APP_DIR / "integrations"
IDS = [i.id for i in INTEGRATIONS]
PACKAGES = sorted(p.name for p in INTEGRATIONS_DIR.iterdir() if p.is_dir() and (p / "__init__.py").exists())
ALL_TOOLS = [(i.id, t) for i in INTEGRATIONS for t in i.tools]
GATED = [(cid, t) for cid, t in ALL_TOOLS if t.gated]
NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_WRITE_VERBS = ("send", "create", "update", "delete", "reply", "add", "move", "change", "set", "append", "write", "remove")


def _tid(param):
    if isinstance(param, tuple):
        return f"{param[0]}:{param[1].name}"
    return getattr(param, "id", None) or str(param)


# ---------------------------------------------------------------- registry shape


def test_registry_ids_are_unique_and_non_empty():
    assert IDS, "the registry is empty"
    assert len(IDS) == len(set(IDS)), f"duplicate integration ids: {IDS}"
    assert all(re.fullmatch(r"[a-z0-9_]+", i) for i in IDS)


def test_every_integration_package_is_registered():
    """A package that exists but is not in the registry is dead code (or a forgotten line)."""
    assert sorted(PACKAGES) == sorted(IDS)


def test_tool_names_unique_across_all_integrations():
    names = [t.name for _, t in ALL_TOOLS]
    assert len(names) == len(set(names)), sorted(n for n in names if names.count(n) > 1)


async def test_provided_tool_names_do_not_clash_with_integration_tools(user):
    provided = [t.name for t in await ai_tools.provided_tools(user.id)]
    assert len(provided) == len(set(provided))
    assert not set(provided) & {t.name for _, t in ALL_TOOLS}


@pytest.mark.parametrize("integration", INTEGRATIONS, ids=_tid)
def test_integration_object_contract(integration: Integration):
    assert isinstance(integration, Integration)
    assert integration.title.strip()
    assert callable(integration.is_connected) and callable(integration.account_summary)
    for t in integration.tools:
        assert t.connector == integration.id, f"{t.name} belongs to {t.connector}, not {integration.id}"
    if integration.tools:
        assert integration.prompt_scope.strip(), "an integration with tools describes what the AI can read"
    if any(t.gated for t in integration.tools):
        assert integration.prompt_approval.strip(), "gated tools need a prompt_approval snippet"
        assert integration.prompt_actions.strip()


@pytest.mark.parametrize("integration", INTEGRATIONS, ids=_tid)
def test_router_prefix(integration: Integration):
    assert integration.router is not None
    prefix = f"/api/v1/connectors/{integration.id}"
    paths = [r.path for r in integration.router.routes]
    assert paths
    bad = [p for p in paths if not (p == prefix or p.startswith(prefix + "/"))]
    assert not bad, bad


@pytest.mark.parametrize("integration", INTEGRATIONS, ids=_tid)
def test_common_error_messages_registered(integration: Integration):
    assert f"{integration.id}_not_connected" in MESSAGES


@pytest.mark.parametrize("integration", INTEGRATIONS, ids=_tid)
async def test_fresh_user_is_not_connected(integration: Integration, user):
    assert await integration.is_connected(user.id) is False
    assert await integration.status(user.id) is False
    assert integration.account_summary(user.id) is None


# ---------------------------------------------------------------- tool schemas


@pytest.mark.parametrize("pair", ALL_TOOLS, ids=_tid)
def test_tool_schema_is_valid_openai_function(pair):
    _, tool = pair
    s = tool.schema
    assert s["type"] == "function"
    fn = s["function"]
    assert NAME_RE.match(fn["name"]) and fn["name"] == tool.name
    assert fn.get("description", "").strip()
    params = fn["parameters"]
    assert params["type"] == "object"
    props = params.get("properties")
    assert isinstance(props, dict)
    required = params.get("required", [])
    assert isinstance(required, list)
    assert set(required) <= set(props), f"required not in properties: {set(required) - set(props)}"
    for pname, p in props.items():
        assert isinstance(p, dict), pname
        assert "type" in p or "anyOf" in p or "oneOf" in p or "enum" in p, f"{pname} has no type"
        if p.get("type") == "array":
            assert "items" in p, f"array property {pname} needs `items` (Gemini rejects it otherwise)"


@pytest.mark.parametrize("pair", ALL_TOOLS, ids=_tid)
def test_write_looking_tools_are_gated(pair):
    """A tool whose name says it changes something must be gated (approval card)."""
    _, tool = pair
    words = tool.name.split("_")[1:]
    if any(w in _WRITE_VERBS for w in words):
        assert tool.gated, f"{tool.name} looks like a write tool but is not gated"


@pytest.mark.parametrize("pair", GATED, ids=_tid)
def test_gated_tool_has_summary(pair):
    _, tool = pair
    assert tool.summarize is not None, f"{tool.name} is gated but has no summary for the approval card"


def _garbage_args(tool) -> list:
    props = tool.schema["function"]["parameters"].get("properties", {})
    wrong = {}
    for k, p in props.items():
        wrong[k] = 12345 if p.get("type") in ("string", "array", "object", None) else "not-a-number"
    return [
        {},
        None,
        {k: None for k in props},
        wrong,
        {k: [] for k in props},
        {k: {"nested": True} for k in props},
        {"unexpected": object()},
    ]


@pytest.mark.parametrize("pair", ALL_TOOLS, ids=_tid)
def test_describe_never_raises_on_garbage(pair, user):
    _, tool = pair
    for args in _garbage_args(tool):
        title, detail = tool.describe(args)
        assert isinstance(title, str) and isinstance(detail, str)
        assert title


@pytest.mark.parametrize("pair", GATED, ids=_tid)
def test_gated_summary_on_valid_args(pair):
    """With plausible args the summary itself (not the fallback) produces the card."""
    _, tool = pair
    props = tool.schema["function"]["parameters"].get("properties", {})
    sample = {"string": "test", "integer": 1, "number": 1, "boolean": True, "array": ["1"], "object": {}}
    args = {k: sample.get(p.get("type"), "test") for k, p in props.items()}
    result = tool.summarize(args)
    assert isinstance(result, tuple) and len(result) == 2
    assert str(result[0]).strip()


async def test_provided_tools_contract(user):
    for t in await ai_tools.provided_tools(user.id):
        params = t.schema["function"]["parameters"]
        assert set(params.get("required", [])) <= set(params["properties"])
        if t.gated:
            assert t.summarize is not None
        for args in _garbage_args(t):
            title, detail = t.describe(args)
            assert isinstance(title, str) and isinstance(detail, str)


# ---------------------------------------------------------------- modularity (static)


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    pkg_parts = path.relative_to(APP_DIR.parent).with_suffix("").parts[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = list(pkg_parts[: len(pkg_parts) - node.level + 1])
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            out.append(mod)
            out += [f"{mod}.{a.name}" for a in node.names]
    return out


@pytest.mark.parametrize("package", PACKAGES)
def test_integration_does_not_import_another_integration(package):
    others = set(PACKAGES) - {package}
    bad = []
    for f in (INTEGRATIONS_DIR / package).rglob("*.py"):
        for mod in _imports(f):
            parts = mod.split(".")
            if parts[:2] == ["app", "integrations"] and len(parts) > 2 and parts[2] in others:
                bad.append(f"{f.name}: {mod}")
    assert not bad, bad


def test_ai_package_knows_no_integration():
    """app/ai/ reads integrations only through the registry: no ids, titles or imports."""
    words = set()
    for i in INTEGRATIONS:
        words.add(i.id.lower())
        words.add(i.title.lower())
    bad = []
    for f in (APP_DIR / "ai").rglob("*.py"):
        text = f.read_text(encoding="utf-8").lower()
        for w in words:
            if re.search(rf"(?<![a-z0-9_]){re.escape(w)}(?![a-z0-9_])", text):
                bad.append(f"{f.name}: {w}")
        for mod in _imports(f):
            parts = mod.split(".")
            if parts[:2] == ["app", "integrations"] and len(parts) > 2 and parts[2] in PACKAGES:
                bad.append(f"{f.name}: imports {mod}")
    assert not bad, bad


def test_main_and_db_reach_integrations_only_through_registry():
    for name in ("main.py", "db.py"):
        for mod in _imports(APP_DIR / name):
            parts = mod.split(".")
            assert not (parts[:2] == ["app", "integrations"] and len(parts) > 2 and parts[2] in PACKAGES), (name, mod)


def test_every_integration_router_is_mounted():
    from app.main import app

    paths = {getattr(r, "path", "") for r in app.routes}
    for i in INTEGRATIONS:
        for r in i.router.routes:
            assert r.path in paths, f"{i.id}: {r.path} not mounted"
