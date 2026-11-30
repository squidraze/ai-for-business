"""Outgoing HTTP helpers shared by the whole backend."""

import ssl
from functools import lru_cache

import httpx


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    """One verified TLS context for the process.

    httpx builds a fresh context (and reloads the CA bundle) for every new
    AsyncClient, which costs ~0.2–0.5 s on Windows. Clients are short-lived
    here (one per provider call), so they all share this one instead.
    """
    return httpx.create_ssl_context()


def http_client(timeout: float | httpx.Timeout) -> httpx.AsyncClient:
    """An httpx client for an external API. `timeout` is required: no external call may hang."""
    return httpx.AsyncClient(timeout=timeout, verify=ssl_context())
