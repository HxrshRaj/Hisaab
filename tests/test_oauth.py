"""The OAuth 2.1 flow an MCP client such as Claude runs against Hisaab, end to end over HTTP."""

import base64
import hashlib
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app.clock import utcnow
from app.models import OAuthToken
from tests.conftest import login

CALLBACK = "https://claude.ai/api/mcp/auth_callback"
RESOURCE = "http://localhost:8000/mcp"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def register(client):
    response = client.post(
        "/register",
        json={
            "redirect_uris": [CALLBACK],
            "client_name": "Claude",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_post",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def authorize(client, app_client, challenge, resource=RESOURCE):
    params = {
        "response_type": "code",
        "client_id": app_client["client_id"],
        "redirect_uri": CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "state-123",
        "scope": "invoices",
        "resource": resource,
    }
    response = client.get("/authorize", params=params, follow_redirects=False)
    assert response.status_code == 302, response.text
    consent = response.headers["location"]
    assert consent.startswith("http://localhost:8000/oauth/consent?request=")
    return consent.removeprefix("http://localhost:8000")


def approve(client, consent_path):
    page = client.get(consent_path)
    assert page.status_code == 200 and "Allow Claude to use Hisaab?" in page.text
    assert "https://claude.ai" in page.headers["content-security-policy"]
    value = consent_path.split("request=")[1]
    response = client.post(
        "/oauth/consent", data={"request": value, "decision": "allow"}, follow_redirects=False
    )
    assert response.status_code == 303
    target = urlsplit(response.headers["location"])
    assert f"{target.scheme}://{target.netloc}{target.path}" == CALLBACK
    query = parse_qs(target.query)
    assert query["state"] == ["state-123"]
    return query["code"][0]


def exchange(client, app_client, code, verifier, **extra):
    return client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK,
            "client_id": app_client["client_id"],
            "client_secret": app_client["client_secret"],
            "code_verifier": verifier,
            "resource": RESOURCE,
            **extra,
        },
    )


def tools_list(client, access_token):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    return client.post("/mcp", json=body, headers=MCP_HEADERS | {"Authorization": f"Bearer {access_token}"})


@pytest.fixture
def connected(client, db, alice):
    app_client = register(client)
    verifier, challenge = pkce()
    consent = authorize(client, app_client, challenge)
    login(client, alice)
    code = approve(client, consent)
    tokens = exchange(client, app_client, code, verifier)
    assert tokens.status_code == 200, tokens.text
    return app_client, tokens.json()


def test_metadata_points_clients_at_hisaab(client):
    resource = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == RESOURCE and resource["authorization_servers"] == [
        "http://localhost:8000/"
    ]
    server = client.get("/.well-known/oauth-authorization-server").json()
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["registration_endpoint"] == "http://localhost:8000/register"
    challenge = client.post("/mcp", json={}, headers=MCP_HEADERS)
    assert challenge.status_code == 401
    assert (
        'resource_metadata="http://localhost:8000/.well-known/oauth-protected-resource/mcp"'
        in (challenge.headers["www-authenticate"])
    )


def test_full_flow_reaches_the_users_invoices(client, db, alice, connected):
    _, tokens = connected
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 3600 and tokens["scope"] == "invoices"
    response = tools_list(client, tokens["access_token"])
    assert response.status_code == 200 and "create_invoice" in response.text
    stored = db.scalars(select(OAuthToken.token_hash)).all()
    assert tokens["access_token"] not in stored and tokens["refresh_token"] not in stored  # only hashes kept


def test_consent_requires_sign_in(client, alice):
    app_client = register(client)
    consent = authorize(client, app_client, pkce()[1])
    response = client.get(consent, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith("/login?next=")


def test_deny_sends_the_client_an_error(client, alice):
    app_client = register(client)
    consent = authorize(client, app_client, pkce()[1])
    login(client, alice)
    value = consent.split("request=")[1]
    response = client.post(
        "/oauth/consent", data={"request": value, "decision": "deny"}, follow_redirects=False
    )
    assert "error=access_denied" in response.headers["location"]


def test_tampered_consent_request_is_refused(client, alice):
    login(client, alice)
    assert client.get("/oauth/consent?request=forged").status_code == 400
    assert client.post("/oauth/consent", data={"request": "forged", "decision": "allow"}).status_code == 400


def test_wrong_pkce_verifier_and_reused_codes_fail(client, alice):
    app_client = register(client)
    verifier, challenge = pkce()
    consent = authorize(client, app_client, challenge)
    login(client, alice)
    code = approve(client, consent)
    assert exchange(client, app_client, code, "wrong-verifier-" + "x" * 40).status_code == 400
    assert exchange(client, app_client, code, verifier).status_code == 200
    assert exchange(client, app_client, code, verifier).status_code == 400  # single use


def test_refresh_rotates_and_reuse_ends_the_grant(client, connected):
    app_client, tokens = connected
    refresh = {
        "grant_type": "refresh_token",
        "client_id": app_client["client_id"],
        "client_secret": app_client["client_secret"],
    }
    new = client.post("/token", data=refresh | {"refresh_token": tokens["refresh_token"]})
    assert new.status_code == 200
    new = new.json()
    assert tools_list(client, tokens["access_token"]).status_code == 401  # old access token is gone
    assert tools_list(client, new["access_token"]).status_code == 200
    # The old refresh token comes back (stolen?): it fails, and the whole grant is revoked.
    assert client.post("/token", data=refresh | {"refresh_token": tokens["refresh_token"]}).status_code == 400
    assert tools_list(client, new["access_token"]).status_code == 401


def test_expired_access_tokens_are_refused(client, db, connected):
    _, tokens = connected
    for row in db.scalars(select(OAuthToken).where(OAuthToken.kind == "access")):
        row.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    response = tools_list(client, tokens["access_token"])
    assert response.status_code == 401 and 'error="invalid_token"' in response.headers["www-authenticate"]


def test_token_for_another_resource_is_refused(client, alice):
    app_client = register(client)
    verifier, challenge = pkce()
    consent = authorize(client, app_client, challenge, resource="https://elsewhere.example/mcp")
    login(client, alice)
    code = approve(client, consent)
    tokens = exchange(client, app_client, code, verifier, resource="https://elsewhere.example/mcp").json()
    assert tools_list(client, tokens["access_token"]).status_code == 401


def test_disconnecting_in_settings_revokes_access(client, db, alice, connected):
    _, tokens = connected
    page = client.get("/settings").text
    assert "Claude" in page and "Disconnect" in page
    grant = db.scalar(select(OAuthToken.grant_id))
    client.post(f"/settings/apps/{grant}/revoke")
    assert tools_list(client, tokens["access_token"]).status_code == 401


def test_revocation_endpoint(client, connected):
    app_client, tokens = connected
    response = client.post(
        "/revoke",
        data={
            "token": tokens["access_token"],
            "client_id": app_client["client_id"],
            "client_secret": app_client["client_secret"],
        },
    )
    assert response.status_code == 200
    assert tools_list(client, tokens["access_token"]).status_code == 401


def test_bearer_tokens_act_as_the_consenting_user(client, db, alice, bob, connected):
    from tests.conftest import make_invoice

    make_invoice(db, bob, client_name="Bob's Client")
    make_invoice(db, alice, client_name="Alice's Client")
    _, tokens = connected
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "list_invoices", "arguments": {}},
    }
    headers = MCP_HEADERS | {"Authorization": f"Bearer {tokens['access_token']}"}
    result = client.post("/mcp", json=body, headers=headers).json()["result"]["structuredContent"]
    assert [i["client"] for i in result["invoices"]] == ["Alice's Client"]
