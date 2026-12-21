"""Security headers, health and readiness, request IDs, structured logs, static checks."""

import json
import logging

from app import logs
from tests.conftest import login


def test_security_headers(client):
    response = client.get("/")
    headers = response.headers
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert "form-action 'self';" in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "same-origin"
    assert "camera=()" in headers["permissions-policy"]
    assert "strict-transport-security" not in headers  # only in production, over HTTPS
    assert len(headers["x-request-id"]) == 16


def test_request_id_is_echoed(client):
    assert client.get("/healthz", headers={"X-Request-ID": "abc123"}).headers["x-request-id"] == "abc123"


def test_health_and_readiness(client):
    assert client.get("/healthz").json()["status"] == "ok"
    ready = client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["database"] == "ok"


def test_json_logs():
    record = logging.LogRecord("hisaab.access", logging.INFO, "", 0, "GET %s", ("/x",), None)
    record.status, record.path = 200, "/x"
    logs.request_id.set("rid-1")
    entry = json.loads(logs.JsonFormatter().format(record))
    assert entry["message"] == "GET /x" and entry["status"] == 200 and entry["request_id"] == "rid-1"
    assert entry["level"] == "info"


def test_tokens_are_hidden_in_request_logs(client, alice, caplog):
    with caplog.at_level(logging.INFO):
        client.post(f"/mcp/{alice.mcp_token}", json={})
    # Every server-side log line; the test client's own httpx log line is not the server's.
    server = [r.getMessage() for r in caplog.records if not r.name.startswith("httpx")]
    assert server and not any(alice.mcp_token in line for line in server)
    assert any("/mcp/[hidden]" in line for line in server)


def test_settings_are_never_cached(client, alice):
    login(client, alice)
    assert client.get("/settings").headers["cache-control"] == "no-store"


def test_connect_guide_is_public(client):
    page = client.get("/connect").text
    assert "Connect Hisaab to Claude in 3 steps" in page and "http://localhost:8000/mcp" in page


def test_rate_limited_page_is_friendly(client, alice):
    for _ in range(11):
        response = client.post("/login", data={"email": alice.email, "password": "x"})
    assert response.status_code == 429 and "Slow down" in response.text and response.headers["retry-after"]
