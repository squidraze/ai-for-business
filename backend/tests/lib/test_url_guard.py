import socket

import pytest

from app.lib import url_guard as ug
from app.lib.url_guard import UnsafeUrl, ensure_public_host, parse_public_url


@pytest.fixture(autouse=True)
def _fresh_cache():
    ug.forget_host()
    yield
    ug.forget_host()


def fake_dns(monkeypatch, mapping):
    calls = []

    def getaddrinfo(host, port, *args, **kwargs):
        calls.append(host)
        if host not in mapping:
            raise socket.gaierror("not found")
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
                for ip in mapping[host]]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return calls


@pytest.mark.parametrize("raw,host,path", [
    ("name.retailcrm.ru", "name.retailcrm.ru", ""),
    ("https://Name.RetailCRM.ru/", "name.retailcrm.ru", "/"),
    ("https://b24-abc.bitrix24.kz/rest/1/tok3n/", "b24-abc.bitrix24.kz", "/rest/1/tok3n/"),
    ("https://crm.example.com:443/x", "crm.example.com", "/x"),
    ("https://crm.example.com./", "crm.example.com", "/"),
    ("https://магазин.рф/", "xn--80aairftm.xn--p1ai", "/"),
])
def test_accepts_public_https(raw, host, path):
    u = parse_public_url(raw)
    assert (u.host, u.path) == (host, path)
    assert u.origin == f"https://{host}"


@pytest.mark.parametrize("raw,reason", [
    ("", "empty"), ("   ", "empty"), (None, "empty"),
    ("https://a.com/" + "x" * 3000, "too_long"),
    ("https://exa mple.com", "malformed"), (r"https://example.com\@evil.com", "malformed"),
    ("https://example.com\n.evil", "malformed"),
    ("http://example.com", "scheme"), ("ftp://example.com", "scheme"), ("file:///etc/passwd", "scheme"),
    ("gopher://example.com", "scheme"), ("javascript://alert(1)", "scheme"),
    ("https://user:pw@example.com", "userinfo"), ("https://user@example.com", "userinfo"),
    ("https://example.com:8080", "port"), ("https://example.com:22", "port"), ("https://example.com:99999", "malformed"),
    ("https://127.0.0.1", "ip_literal"), ("https://10.0.0.5/rest/1/x/", "ip_literal"),
    ("https://[::1]", "ip_literal"), ("https://[::ffff:127.0.0.1]", "ip_literal"),
    ("https://169.254.169.254", "ip_literal"), ("https://2130706433", "ip_literal"),
    ("https://0x7f000001", "ip_literal"), ("https://0177.0.0.1", "ip_literal"), ("https://127.1", "ip_literal"),
    ("https://0x7f.0.0.1", "ip_literal"),
    ("https://localhost", "host"), ("https://localhost/rest/1/x/", "host"), ("https://intranet", "host"),
    ("https://crm.local", "host"), ("https://a.localhost", "host"), ("https://svc.internal", "host"),
    ("https://router.lan", "host"), ("https://1.0.0.127.in-addr.arpa", "host"),
    ("https://-bad-.com", "host"), ("https://a..com", "host"), ("https://", "host"),
])
def test_rejects_unsafe(raw, reason):
    with pytest.raises(UnsafeUrl) as e:
        parse_public_url(raw)
    assert e.value.reason == reason


def test_without_add_scheme_bare_host_is_rejected():
    with pytest.raises(UnsafeUrl) as e:
        parse_public_url("example.com", add_scheme=False)
    assert e.value.reason in ("scheme", "host", "malformed")


async def test_public_host_passes_and_is_cached(monkeypatch):
    calls = fake_dns(monkeypatch, {"crm.example.com": ["93.184.216.34"]})
    await ensure_public_host("crm.example.com")
    await ensure_public_host("crm.example.com")
    assert calls == ["crm.example.com"]


@pytest.mark.parametrize("ips", [
    ["127.0.0.1"], ["10.1.2.3"], ["192.168.0.10"], ["172.16.5.5"], ["169.254.169.254"], ["100.64.0.1"],
    ["0.0.0.0"], ["::1"], ["fe80::1"], ["fc00::1"], ["::ffff:127.0.0.1"], ["93.184.216.34", "10.0.0.1"],
])
async def test_private_resolution_is_refused(monkeypatch, ips):
    fake_dns(monkeypatch, {"evil.example.com": ips})
    with pytest.raises(UnsafeUrl) as e:
        await ensure_public_host("evil.example.com")
    assert e.value.reason == "private"


async def test_unresolvable(monkeypatch):
    fake_dns(monkeypatch, {})
    with pytest.raises(UnsafeUrl) as e:
        await ensure_public_host("nope.example.com")
    assert e.value.reason == "unresolvable"


async def test_rebinding_is_caught_after_ttl(monkeypatch):
    mapping = {"flip.example.com": ["93.184.216.34"]}
    fake_dns(monkeypatch, mapping)
    clock = [1000.0]
    monkeypatch.setattr(ug.time, "monotonic", lambda: clock[0])
    await ensure_public_host("flip.example.com")
    mapping["flip.example.com"] = ["127.0.0.1"]
    clock[0] += ug.HOST_OK_TTL - 1
    await ensure_public_host("flip.example.com")  # still cached
    clock[0] += 2
    with pytest.raises(UnsafeUrl):
        await ensure_public_host("flip.example.com")
