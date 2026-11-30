"""SSRF guard for addresses that users type in and the server then calls.

A user-supplied URL (a Bitrix24 webhook, a RetailCRM system address…) must not
let anyone make our server talk to localhost, the private network or a cloud
metadata endpoint. Two layers:

1. `parse_public_url` — static checks: https only, a real domain name (no IP
   literals in any notation, no userinfo, default port), no internal suffixes.
2. `ensure_public_host` — the host must resolve to public (global) addresses
   only. Re-checked every few minutes, so a domain that later starts pointing
   inside (DNS rebinding) is refused again. Call it right before every request.

Callers also must not follow redirects (httpx doesn't by default): a public
host could redirect to an internal one.

Errors are `UnsafeUrl` with a stable `reason`; each integration maps it to its
own ApiError code (`retailcrm_invalid_url`, `bitrix24_invalid_webhook`…).
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

# a DNS name with at least one dot and an alphabetic TLD (punycode allowed): 4–253 chars, labels ≤ 63
_HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$")
_INTERNAL_SUFFIXES = (".local", ".localhost", ".internal", ".intranet", ".lan", ".home", ".corp", ".arpa")
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)
MAX_URL_LENGTH = 2048
DNS_TIMEOUT = 5.0
HOST_OK_TTL = 300.0

_host_ok: dict[str, float] = {}  # host -> monotonic time it last resolved to public addresses only


class UnsafeUrl(ValueError):
    """`reason` is one of: empty, too_long, malformed, scheme, userinfo, port, ip_literal, host,
    unresolvable, private."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass(frozen=True)
class PublicUrl:
    host: str  # lower-case, no trailing dot
    path: str  # as typed, "" or starting with "/"
    query: str

    @property
    def origin(self) -> str:
        return f"https://{self.host}"

    @property
    def url(self) -> str:
        return f"{self.origin}{self.path}" + (f"?{self.query}" if self.query else "")


def parse_public_url(raw: str | None, *, add_scheme: bool = True) -> PublicUrl:
    """Static validation. `add_scheme`: a bare `name.example.com` gets `https://` in front."""
    s = (raw or "").strip()
    if not s:
        raise UnsafeUrl("empty", "Enter the address")
    if len(s) > MAX_URL_LENGTH:
        raise UnsafeUrl("too_long", "The address is too long")
    if any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in s):
        raise UnsafeUrl("malformed", "The address contains spaces or invalid characters")
    if add_scheme and not _SCHEME_RE.match(s):
        s = "https://" + s
    try:
        p: SplitResult = urlsplit(s)
        port = p.port
    except ValueError:
        raise UnsafeUrl("malformed", "This doesn't look like a web address") from None
    if p.scheme.lower() != "https":
        raise UnsafeUrl("scheme", "The address must start with https://")
    if p.username is not None or p.password is not None or "@" in p.netloc:
        raise UnsafeUrl("userinfo", "The address must not contain a user name or password")
    if port not in (None, 443):
        raise UnsafeUrl("port", "The address must not contain a port")
    host = (p.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeUrl("host", "The address has no domain name")
    if _is_ip_literal(host):
        raise UnsafeUrl("ip_literal", "Enter a domain name, not an IP address")
    try:
        host = host.encode("idna").decode("ascii")  # кириллические домены → punycode
    except UnicodeError:
        raise UnsafeUrl("host", "This domain name is not valid") from None
    if not _HOST_RE.match(host) or host == "localhost" or host.endswith(_INTERNAL_SUFFIXES):
        raise UnsafeUrl("host", "This domain name can't be used")
    return PublicUrl(host=host, path=p.path or "", query=p.query or "")


def _is_ip_literal(host: str) -> bool:
    """IPv4/IPv6 in any notation libc would accept: dotted, decimal, hex, octal, short forms."""
    h = host.strip("[]")
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    # inet_aton accepts 127.1, 0x7f.0.0.1, 2130706433, 0177.0.0.1 …
    if re.fullmatch(r"[0-9a-fx.]+", h, re.I) and not re.search(r"[g-wyz]", h, re.I):
        try:
            socket.inet_aton(h)
            return True
        except OSError:
            return False
    return False


async def ensure_public_host(host: str, port: int = 443) -> None:
    """The host must resolve, and only to global addresses. Cached for HOST_OK_TTL seconds."""
    now = time.monotonic()
    if now - _host_ok.get(host, -HOST_OK_TTL - 1) < HOST_OK_TTL:
        return
    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(loop.getaddrinfo(host, port, type=socket.SOCK_STREAM), timeout=DNS_TIMEOUT)
    except (socket.gaierror, asyncio.TimeoutError, OSError, UnicodeError):
        raise UnsafeUrl("unresolvable", f"Can't find {host}, check the address") from None
    if not infos:
        raise UnsafeUrl("unresolvable", f"Can't find {host}, check the address")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        mapped = getattr(ip, "ipv4_mapped", None)
        if not ip.is_global or (mapped is not None and not mapped.is_global):
            raise UnsafeUrl("private", "This address points to a private network")
    _host_ok[host] = now


def forget_host(host: str | None = None) -> None:
    """Drop the DNS verdict cache (one host or all). For tests and after a disconnect."""
    if host is None:
        _host_ok.clear()
    else:
        _host_ok.pop(host, None)
