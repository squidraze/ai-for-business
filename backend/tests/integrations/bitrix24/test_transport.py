"""Bitrix24 transport: webhook URL validation, retries on QUERY_LIMIT_EXCEEDED and error mapping."""

import httpx
import pytest

from app.integrations.bitrix24 import client as bx
from app.integrations.errors import IntegrationError

from .conftest import WEBHOOK


# ----------------------------------------------------------------------------- webhook URL


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("https://acme.bitrix24.ru/rest/7/secrettoken123/", "https://acme.bitrix24.ru/rest/7/secrettoken123/"),
        ("https://acme.bitrix24.ru/rest/7/secrettoken123", "https://acme.bitrix24.ru/rest/7/secrettoken123/"),
        ("  https://acme.bitrix24.ru/rest/7/secrettoken123/  ", "https://acme.bitrix24.ru/rest/7/secrettoken123/"),
        # the sample call from the portal UI, pasted whole
        ("https://acme.bitrix24.ru/rest/7/secrettoken123/profile.json", "https://acme.bitrix24.ru/rest/7/secrettoken123/"),
        ("https://acme.bitrix24.ru/rest/7/secrettoken123/crm.deal.list.json?start=0",
         "https://acme.bitrix24.ru/rest/7/secrettoken123/"),
        ("https://acme.bitrix24.ru/rest/7/secrettoken123/PROFILE.JSON", "https://acme.bitrix24.ru/rest/7/secrettoken123/"),
        # self-hosted box on its own domain; default port; upper-case host; no scheme → https
        ("https://crm.example.uz/rest/1/a_b-C9xyz/", "https://crm.example.uz/rest/1/a_b-C9xyz/"),
        ("https://CRM.Example.UZ:443/rest/1/a_b-C9xyz", "https://crm.example.uz/rest/1/a_b-C9xyz/"),
        ("acme.bitrix24.ru/rest/7/secrettoken123/", "https://acme.bitrix24.ru/rest/7/secrettoken123/"),
        ("https://acme.bitrix24.kz/rest/1/" + "a" * 64 + "/", "https://acme.bitrix24.kz/rest/1/" + "a" * 64 + "/"),
    ],
)
def test_normalize_accepts_webhook_forms(raw, expected):
    assert bx._normalize(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        None,
        "   ",
        "http://acme.bitrix24.ru/rest/7/secrettoken123/",  # https only
        "https://crm.example.uz:8443/rest/1/secrettoken123/",  # no ports
        "https://example.uz/bitrix/rest/12/secrettoken123/",  # path must be exactly /rest/<id>/<token>/
        "https://crm.local/rest/1/secrettoken123/",
        "https://localhost/rest/1/secrettoken123/",
        "http://localhost/rest/1/x/",
        "https://127.0.0.1/rest/1/secrettoken123/",
        "https://2130706433/rest/1/secrettoken123/",
        "https://[::1]/rest/1/secrettoken123/",
        "https://user:pw@acme.bitrix24.ru/rest/1/secrettoken123/",
        "https://acme.bitrix24.ru/rest/1/secrettoken123/?x=1",
        "https://acme.bitrix24.ru/rest/1/secrettoken123/#frag",
        "https://acme.bitrix24.ru/rest/1/short/",  # token < 8
        "https://acme.bitrix24.ru/rest/1/" + "a" * 65 + "/",
        "https://acme.bitrix24.ru/rest/0/secrettoken123/",
        "https://acme.bitrix24.ru/rest/1/secret%2e%2e/",
        "https://acme.bitrix24.ru/rest/1/../secrettoken123/",
        "ftp://acme.bitrix24.ru/rest/7/token/",
        "https://acme.bitrix24.ru/",
        "https://acme.bitrix24.ru/rest/",
        "https://acme.bitrix24.ru/rest/7/",  # no token
        "https://acme.bitrix24.ru/rest/abc/secrettoken/",  # user id not numeric
        "https://acme.bitrix24.ru/rest/7/secret token/",  # whitespace in token
        "https://acme.bitrix24.ru/rest/7/secret$token/",
        "https://acme.bitrix24.ru/rest/7/secrettoken/extra/",
        "https:///rest/7/token/",  # no host
        "javascript:alert(1)//rest/7/token/",
        "https://acme.bitrix24.ru/oauth/7/token/",
    ],
)
def test_normalize_rejects_bad_urls(raw):
    with pytest.raises(IntegrationError) as e:
        bx._normalize(raw)
    assert e.value.code == "bitrix24_invalid_webhook"
    assert e.value.status_code == 400


# ----------------------------------------------------------------------------- transport


async def test_call_posts_json_to_method_url(portal):
    portal.on("crm.deal.get", {"ID": "1"})
    data = await bx._call_url(WEBHOOK, "crm.deal.get", {"id": "1"})
    assert data == {"result": {"ID": "1"}}
    assert portal.calls == [("crm.deal.get", {"id": "1"})]


async def test_query_limit_retried_then_success(portal, sleeps):
    limit = httpx.Response(503, json={"error": "QUERY_LIMIT_EXCEEDED", "error_description": "Too many requests"})
    portal.on("profile", response=limit).on("profile", response=limit).on("profile", {"ID": "7"})
    data = await bx._call_url(WEBHOOK, "profile")
    assert data["result"] == {"ID": "7"}
    assert portal.methods() == ["profile"] * 3
    assert sleeps == [1.0, 2.0]


async def test_query_limit_exhausted_is_rate_limited(portal, sleeps):
    portal.on("profile", response=httpx.Response(503, json={"error": "QUERY_LIMIT_EXCEEDED"}))
    with pytest.raises(IntegrationError) as e:
        await bx._call_url(WEBHOOK, "profile")
    assert e.value.code == "bitrix24_rate_limited"
    assert e.value.status_code == 429
    assert len(portal.calls) == 3
    assert len(sleeps) == 2


@pytest.mark.parametrize(
    "response, code, status",
    [
        (httpx.Response(401, json={"error": "INVALID_CREDENTIALS", "error_description": "Invalid request credentials"}),
         "bitrix24_invalid_webhook", 400),
        (httpx.Response(200, json={"error": "NO_AUTH_FOUND", "error_description": "Wrong authorization data"}),
         "bitrix24_invalid_webhook", 400),
        (httpx.Response(401, json={"error": "expired_token"}), "bitrix24_invalid_webhook", 400),
        (httpx.Response(401, text="<html>Unauthorized</html>"), "bitrix24_invalid_webhook", 400),
        (httpx.Response(403, json={"error": "insufficient_scope", "error_description": "The request requires higher privileges"}),
         "bitrix24_forbidden", 403),
        (httpx.Response(403, json={"error": "ACCESS_DENIED"}), "bitrix24_forbidden", 403),
        (httpx.Response(404, text="<html>Not Found</html>"), "bitrix24_invalid_webhook", 400),
        (httpx.Response(404, json={}), "bitrix24_invalid_webhook", 400),
        (httpx.Response(400, json={"error": "ERROR_CORE", "error_description": "Parameter 'fields' must be array"}),
         "bitrix24_invalid_request", 400),
        (httpx.Response(200, text="<html>proxy login page</html>"), "bitrix24_invalid_webhook", 400),
        (httpx.Response(200, json=["not", "an", "object"]), "bitrix24_invalid_webhook", 400),
        (httpx.Response(500, json={"error": "INTERNAL_SERVER_ERROR"}), "bitrix24_unavailable", 502),
        (httpx.Response(503, text="Service Unavailable"), "bitrix24_unavailable", 502),
        (httpx.Response(502, text="Bad gateway"), "bitrix24_unavailable", 502),
    ],
)
async def test_error_mapping(portal, response, code, status):
    portal.on("crm.deal.list", response=response)
    with pytest.raises(IntegrationError) as e:
        await bx._call_url(WEBHOOK, "crm.deal.list")
    assert e.value.code == code
    assert e.value.status_code == status
    assert e.value.status_code != 401  # never log the app user out
    assert str(e.value)  # a readable message for the model


@pytest.mark.parametrize("exc", [httpx.ConnectTimeout("boom"), httpx.ReadTimeout("slow"), httpx.ConnectError("dns")])
async def test_network_errors_are_unavailable(respx_mock, exc):
    respx_mock.post(url__startswith=WEBHOOK).mock(side_effect=exc)
    with pytest.raises(IntegrationError) as e:
        await bx._call_url(WEBHOOK, "profile")
    assert e.value.code == "bitrix24_unavailable"
    assert e.value.status_code == 502


async def test_http_client_has_a_timeout(monkeypatch, portal):
    seen = []
    real = bx.http_client

    def spy(timeout):
        seen.append(timeout)
        return real(timeout)

    monkeypatch.setattr(bx, "http_client", spy)
    portal.on("profile", {"ID": "1"})
    await bx._call_url(WEBHOOK, "profile")
    assert seen and all(0 < t <= 30 for t in seen)


def test_helpers():
    assert bx._num("12.5") == 12.5
    assert bx._num(None) is None
    assert bx._num("") is None
    assert bx._num("abc") is None
    assert bx._num([1]) is None
    assert bx._first_multi([{"VALUE": "+998901234567", "VALUE_TYPE": "WORK"}]) == "+998901234567"
    assert bx._first_multi([]) is None
    assert bx._first_multi(None) is None
    assert bx._portal("https://acme.bitrix24.ru/rest/1/x/") == "https://acme.bitrix24.ru"

