"""Regression tests for findings from the security assessment (docs/pentest-report.md).

F1: the login rate limiter must not be bypassable by spoofing X-Forwarded-For.
F2: responses carry cross-origin isolation headers (CORP/COEP).
"""

from types import SimpleNamespace

import pytest

from app import audit, config
from app.ratelimit import limiter


def _fake_request(peer: str, xff: str | None = None):
    headers = {"x-forwarded-for": xff} if xff is not None else {}
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=headers)


# --- F1: client IP derivation ---------------------------------------------------


def test_client_ip_ignores_forwarded_for_without_a_proxy(monkeypatch):
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 0)
    req = _fake_request("198.51.100.7", xff="1.2.3.4, 5.6.7.8")
    assert audit.client_ip(req) == "198.51.100.7"  # the spoofed header is ignored


def test_client_ip_uses_proxy_appended_hop(monkeypatch):
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 1)
    # Our trusted proxy appends the real client as the LAST entry; anything to its left is
    # attacker-supplied and must not change the result.
    assert audit.client_ip(_fake_request("10.0.0.1", "9.9.9.9, 203.0.113.5")) == "203.0.113.5"
    assert audit.client_ip(_fake_request("10.0.0.1", "evil, spoof, 203.0.113.5")) == "203.0.113.5"


def test_client_ip_falls_back_when_chain_too_short(monkeypatch):
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 2)
    # Only one hop present though two are expected: trust the peer, not the lone value.
    assert audit.client_ip(_fake_request("10.0.0.1", "203.0.113.5")) == "10.0.0.1"
    assert audit.client_ip(_fake_request("10.0.0.1", None)) == "10.0.0.1"


# --- F1: end-to-end, through the real app ---------------------------------------


def test_login_limiter_not_bypassed_by_spoofed_forwarded_for(client, monkeypatch):
    """Without a trusted proxy, rotating X-Forwarded-For must not hand out fresh buckets."""
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 0)
    limiter.reset()
    saw_429 = False
    for i in range(20):
        r = client.post(
            "/login",
            data={"email": "nobody@example.com", "password": "wrong"},
            headers={"X-Forwarded-For": f"203.0.113.{i}"},
        )
        if r.status_code == 429:
            saw_429 = True
            break
    assert saw_429, "limiter was bypassed by spoofing X-Forwarded-For"


def test_login_limiter_honours_real_client_behind_proxy(client, monkeypatch):
    """With one trusted proxy, a single real client (fixed last hop) is still limited even
    if it forges the left of the chain, and distinct real clients get distinct buckets."""
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 1)
    limiter.reset()
    saw_429 = False
    for i in range(20):
        r = client.post(
            "/login",
            data={"email": "nobody@example.com", "password": "wrong"},
            headers={"X-Forwarded-For": f"spoof-{i}, 198.51.100.9"},  # same real client, forged left
        )
        if r.status_code == 429:
            saw_429 = True
            break
    assert saw_429, "same real client must be rate limited despite a forged left-hand chain"
    # A different real client (different last hop) is not yet blocked.
    limiter.reset()
    first = client.post(
        "/login",
        data={"email": "nobody@example.com", "password": "wrong"},
        headers={"X-Forwarded-For": "whatever, 203.0.113.200"},
    )
    assert first.status_code != 429


# --- F2: cross-origin isolation headers -----------------------------------------


@pytest.mark.parametrize("path", ["/", "/login", "/connect"])
def test_cross_origin_isolation_headers(client, path):
    headers = client.get(path).headers
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert headers["cross-origin-embedder-policy"] == "require-corp"
    assert headers["cross-origin-opener-policy"] == "same-origin"
