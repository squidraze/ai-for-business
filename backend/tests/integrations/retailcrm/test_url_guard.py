"""SSRF guard of the user-supplied system address (the shared app/lib/url_guard.py as RetailCRM uses it):
normalize_url, the DNS check and its TTL, no redirects."""

import socket
import time

import httpx
import pytest

from app.integrations.errors import IntegrationError
from app.integrations.retailcrm import client as crm
from app.lib import url_guard

from .conftest import BASE, HOST, KEY


# ----------------------------------------------------------------------------- normalize_url: accepted


@pytest.mark.parametrize(
    "raw",
    [
        "https://shop.retailcrm.ru",
        "shop.retailcrm.ru",
        "  https://shop.retailcrm.ru/  ",
        "https://shop.retailcrm.ru/orders/123/edit?x=1#frag",
        "HTTPS://SHOP.RetailCRM.ru",
        "https://shop.retailcrm.ru.",
        "https://shop.retailcrm.ru:443",
    ],
)
def test_normalize_accepts_public_host(raw):
    assert crm.normalize_url(raw) == BASE


def test_normalize_accepts_custom_domain():
    assert crm.normalize_url("crm.my-shop.uz") == "https://crm.my-shop.uz"


# ----------------------------------------------------------------------------- normalize_url: rejected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        None,
        "http://shop.retailcrm.ru",  # not https
        "ftp://shop.retailcrm.ru",
        "file:///etc/passwd",
        "gopher://shop.retailcrm.ru",
        # IP literals
        "https://127.0.0.1",
        "https://10.0.0.5",
        "https://169.254.169.254",
        "https://8.8.8.8",  # even a public IP: a domain name is required
        "https://[::1]",
        "https://[::ffff:127.0.0.1]",
        "https://[fe80::1]",
        "127.0.0.1",
        # other numeric forms that some resolvers treat as IPs
        "https://0x7f000001",
        "https://2130706433",
        "https://0177.0.0.1",
        "https://127.1",
        "https://0x7f.0.0.1",
        # userinfo
        "https://user@shop.retailcrm.ru",
        "https://user:pass@shop.retailcrm.ru",
        "https://shop.retailcrm.ru@evil.example.com",
        # ports
        "https://shop.retailcrm.ru:8443",
        "https://shop.retailcrm.ru:80",
        "https://shop.retailcrm.ru:22",
        "https://shop.retailcrm.ru:99999",  # invalid port → ValueError in urlsplit
        "https://shop.retailcrm.ru:abc",
        # internal names
        "https://localhost",
        "https://printer.local",
        "https://app.localhost",
        "https://metadata.google.internal",
        "https://intranet",  # no dot
        "https://-bad-.example.com",
        "https://exa_mple.com",
        "https://a.b",  # too short
    ],
)
def test_normalize_rejects(raw):
    with pytest.raises(IntegrationError) as ei:
        crm.normalize_url(raw)
    assert ei.value.code == "retailcrm_invalid_url"
    assert ei.value.status_code == 400


# ----------------------------------------------------------------------------- DNS check


async def test_check_host_public_ok_and_cached(dns):
    await crm._check_host(HOST)
    await crm._check_host(HOST)
    assert dns.calls == [HOST]  # second call served from the cache


@pytest.mark.parametrize(
    "ips",
    [
        ["127.0.0.1"],
        ["10.1.2.3"],
        ["172.16.0.1"],
        ["192.168.1.1"],
        ["169.254.169.254"],  # cloud metadata, link-local
        ["100.64.0.1"],  # carrier-grade NAT
        ["0.0.0.0"],
        ["::1"],
        ["fe80::1"],
        ["fc00::1"],
        ["::ffff:127.0.0.1"],  # IPv4-mapped loopback
        ["93.184.216.34", "10.0.0.1"],  # one private address among public ones is enough to refuse
    ],
)
async def test_check_host_rejects_private_resolution(dns, ips):
    dns.table[HOST] = ips
    with pytest.raises(IntegrationError) as ei:
        await crm._check_host(HOST)
    assert ei.value.code == "retailcrm_invalid_url"
    assert HOST not in url_guard._host_ok


async def test_check_host_unresolvable(dns):
    dns.table[HOST] = socket.gaierror(socket.EAI_NONAME, "not found")
    with pytest.raises(IntegrationError) as ei:
        await crm._check_host(HOST)
    assert ei.value.code == "retailcrm_invalid_url"
    assert HOST in ei.value.message


async def test_check_host_rechecked_after_ttl(dns):
    """DNS rebinding: after the TTL the host is resolved again, and a now-private answer is refused."""
    await crm._check_host(HOST)
    assert dns.calls == [HOST]
    # still inside the TTL: no new lookup even if DNS changed
    dns.table[HOST] = ["127.0.0.1"]
    await crm._check_host(HOST)
    assert dns.calls == [HOST]
    # age the cache entry past the TTL
    url_guard._host_ok[HOST] = time.monotonic() - url_guard.HOST_OK_TTL - 1
    with pytest.raises(IntegrationError) as ei:
        await crm._check_host(HOST)
    assert ei.value.code == "retailcrm_invalid_url"
    assert dns.calls == [HOST, HOST]


async def test_request_to_private_host_never_sends_http(dns, respx_mock):
    dns.table[HOST] = ["192.168.0.10"]
    route = respx_mock.get(f"{BASE}/api/credentials").mock(return_value=httpx.Response(200, json={"success": True}))
    with pytest.raises(IntegrationError):
        await crm._request(BASE, KEY, "GET", "/api/credentials")
    assert not route.called


# ----------------------------------------------------------------------------- through the API


async def test_connect_rejects_private_host_over_api(authed, dns, respx_mock):
    dns.table["evil.example.com"] = ["127.0.0.1"]
    r = await authed.post("/api/v1/connectors/retailcrm/connect",
                          json={"url": "https://evil.example.com", "api_key": KEY})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "retailcrm_invalid_url"
    assert len(respx_mock.calls) == 0


@pytest.mark.parametrize("url", ["http://shop.retailcrm.ru", "https://127.0.0.1", "https://0x7f000001",
                                 "https://u:p@shop.retailcrm.ru", "https://shop.retailcrm.ru:8080",
                                 "https://router.local"])
async def test_connect_rejects_bad_urls_over_api(authed, url, respx_mock, dns):
    """Static checks run in the request schema: a 422 with the field code, before any DNS lookup or call."""
    r = await authed.post("/api/v1/connectors/retailcrm/connect", json={"url": url, "api_key": KEY})
    assert r.status_code == 422
    assert r.json()["detail"]["fields"] == {"url": "retailcrm_invalid_url"}
    assert dns.calls == []
    assert len(respx_mock.calls) == 0


async def test_redirects_are_not_followed(respx_mock):
    """A 3xx to an internal address must not be followed; it is reported as a wrong address."""
    first = respx_mock.get(f"{BASE}/api/credentials").mock(
        return_value=httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"}))
    target = respx_mock.get("http://169.254.169.254/latest/meta-data/").mock(return_value=httpx.Response(200, json={}))
    with pytest.raises(IntegrationError) as ei:
        await crm._request(BASE, KEY, "GET", "/api/credentials")
    assert first.called
    assert not target.called
    assert ei.value.code == "retailcrm_invalid_url"


async def test_redirect_with_json_body_is_not_success(respx_mock):
    """Even a 3xx carrying a JSON body is not followed and not taken as a success."""
    respx_mock.get(f"{BASE}/api/credentials").mock(
        return_value=httpx.Response(301, headers={"Location": "https://other.example.com/"}, json={"success": True}))
    target = respx_mock.get("https://other.example.com/").mock(return_value=httpx.Response(200, json={}))
    with pytest.raises(IntegrationError) as ei:
        await crm._request(BASE, KEY, "GET", "/api/credentials")
    assert ei.value.code == "retailcrm_invalid_url"
    assert not target.called
