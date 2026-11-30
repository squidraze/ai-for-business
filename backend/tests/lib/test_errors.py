"""app/lib/errors.py: ApiError shape, MESSAGES and the global handlers."""

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.integrations.errors import IntegrationError, NotConnected, common_messages, register_messages
from app.lib import errors
from app.lib.errors import MESSAGES, ApiError, install_error_handlers


def test_api_error_detail_shape_and_default_message():
    e = ApiError(409, "email_taken", field="email")
    assert e.status_code == 409
    assert e.detail() == {"code": "email_taken", "message": MESSAGES["email_taken"], "field": "email"}
    assert str(e) == "email_taken"


def test_api_error_custom_message_and_extra():
    e = ApiError(429, "resend_cooldown", "wait", retry_after=30)
    assert e.detail() == {"code": "resend_cooldown", "message": "wait", "field": None, "retry_after": 30}


def test_api_error_unknown_code_gets_readable_fallback():
    assert ApiError(400, "some_new_code").message == "Some new code"


def test_every_message_is_non_empty_text():
    assert all(isinstance(v, str) and v.strip() for v in MESSAGES.values())
    assert all(isinstance(v, str) and v.strip() for v in errors.FIELD_MESSAGES.values())


def test_integration_errors():
    e = NotConnected("foo")
    assert e.status_code == 409 and e.code == "foo_not_connected" and e.not_connected is True
    assert e.integration_id == "foo"
    assert isinstance(e, ApiError)
    ie = IntegrationError(502, "foo_unavailable", "Can't reach")
    assert str(ie) == "Can't reach"


def test_common_and_registered_messages():
    msgs = common_messages("zzz", "Zed")
    assert set(msgs) == {
        f"zzz_{s}"
        for s in ("not_connected", "unavailable", "not_configured", "rate_limited", "not_found", "forbidden", "invalid_request")
    }
    try:
        register_messages(msgs)
        assert ApiError(409, "zzz_not_connected").message == "Zed is not connected"
        assert str(NotConnected("zzz")) == "Zed is not connected"
    finally:
        for k in msgs:
            MESSAGES.pop(k, None)


# ---------------------------------------------------------------- handlers over a tiny app


class Body(BaseModel):
    name: str = Field(min_length=1)
    age: int
    nested: dict[str, int] = {}


def _app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/api-error")
    def api_error():
        raise ApiError(404, "thing_not_found", "No thing", field="id", hint="x")

    @app.get("/http-exception")
    def http_exc():
        raise HTTPException(418, "teapot")

    @app.get("/boom")
    def boom():
        raise RuntimeError("secret stacktrace detail")

    @app.post("/body")
    def body(b: Body):
        return b.model_dump()

    @app.get("/query")
    def query(limit: int):
        return {"limit": limit}

    return app


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


async def test_api_error_handler(client):
    r = await client.get("/api-error")
    assert r.status_code == 404
    assert r.json() == {"detail": {"code": "thing_not_found", "message": "No thing", "field": "id", "hint": "x"}}


async def test_http_exception_keeps_default_shape(client):
    r = await client.get("/http-exception")
    assert r.status_code == 418 and r.json() == {"detail": "teapot"}


async def test_unhandled_error_is_generic_500_without_stacktrace(client):
    r = await client.get("/boom")
    assert r.status_code == 500
    assert r.json() == {"detail": {"code": "internal_error", "message": MESSAGES["internal_error"]}}
    assert "secret" not in r.text


async def test_validation_missing_fields(client):
    r = await client.post("/body", json={})
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["code"] == "validation_error"
    assert d["fields"] == {"name": "required", "age": "required"}
    assert d["field"] == "name"
    assert d["message"] == errors.FIELD_MESSAGES["required"]


async def test_validation_empty_string_counts_as_required(client):
    r = await client.post("/body", json={"name": "", "age": 1})
    assert r.json()["detail"]["fields"] == {"name": "required"}


async def test_validation_invalid_type_uses_pydantic_message(client):
    r = await client.post("/body", json={"name": "a", "age": "x"})
    d = r.json()["detail"]
    assert d["fields"] == {"age": "invalid"}
    assert d["message"] and d["message"] != MESSAGES["validation_error"]


async def test_validation_nested_field_name_is_last_string_part(client):
    r = await client.post("/body", json={"name": "a", "age": 1, "nested": {"k": "v"}})
    assert r.json()["detail"]["fields"] == {"k": "invalid"}


async def test_validation_query_param(client):
    r = await client.get("/query")
    d = r.json()["detail"]
    assert r.status_code == 422 and d["fields"] == {"limit": "required"}


async def test_validation_whole_body_not_json(client):
    r = await client.post("/body", content=b"not json", headers={"content-type": "application/json"})
    d = r.json()["detail"]
    assert r.status_code == 422 and d["code"] == "validation_error"


def test_field_helpers():
    assert errors._field_name({"ctx": {"field": "password"}, "loc": ("body", "x")}) == "password"
    assert errors._field_name({"loc": ("body",)}) is None
    assert errors._field_name({"loc": ("body", "items", 0)}) == "items"
    assert errors._field_code({"type": "invalid_email"}) == "invalid_email"
    assert errors._field_code({"type": "missing"}) == "required"
    assert errors._field_code({"type": "int_parsing"}) == "invalid"


async def test_custom_field_code_from_app_validation(api):
    """The real app: auth rules raise their own codes and the handler keeps them."""
    r = await api.post("/api/v1/auth/register", json={"email": "bad", "password": "short", "name": ""})
    d = r.json()["detail"]
    assert r.status_code == 422
    assert d["fields"] == {"email": "invalid_email", "password": "password_too_short", "name": "required"}
    assert d["message"] == errors.FIELD_MESSAGES["invalid_email"]


def test_field_named_body_keeps_its_name():
    from app.lib.errors import _field_name

    assert _field_name({"loc": ("body", "body"), "type": "missing"}) == "body"
    assert _field_name({"loc": ("query", "query"), "type": "missing"}) == "query"
    assert _field_name({"loc": ("body", "items", 0, "name"), "type": "missing"}) == "name"
    assert _field_name({"loc": ("body",), "type": "missing"}) is None
