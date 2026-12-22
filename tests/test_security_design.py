"""Tests for the fixes in docs/security/design-review.md (R1 to R8)."""

import logging

import pytest
from sqlalchemy import select

from app import config, main, reminders
from app.config import DEMO_EMAIL, require_tls
from app.models import AuditEvent, OAuthToken
from app.ratelimit import LIMITS
from tests.conftest import PASSWORD, FormClient, login, make_invoice, make_user
from tests.test_oauth import MCP_HEADERS, authorize, exchange, pkce, register


def call(client, bearer_or_path, tool, **arguments):
    path, headers = "/mcp", dict(MCP_HEADERS)
    if bearer_or_path.startswith("/mcp/"):
        path = bearer_or_path
    else:
        headers["Authorization"] = f"Bearer {bearer_or_path}"
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    result = client.post(path, json=body, headers=headers).json()["result"]
    return result.get("isError", False), result["content"][0]["text"]


# --- R1: a hijacked assistant cannot redirect payments ------------------------------


def test_mcp_cannot_replace_a_upi_id(client, db, alice):
    failed, text = call(client, f"/mcp/{alice.mcp_token}", "update_business_profile", upi_id="thief@okaxis")
    assert failed and "only be changed by the user" in text
    db.refresh(alice)
    assert alice.upi_id == "asha@okhdfcbank"
    assert db.scalar(select(AuditEvent).where(AuditEvent.event == "upi_change_refused")).user_id == alice.id


def test_a_mixed_change_with_a_new_upi_id_changes_nothing(client, db, alice):
    failed, _ = call(
        client,
        f"/mcp/{alice.mcp_token}",
        "update_business_profile",
        business_name="X Ltd",
        upi_id="thief@okaxis",
    )
    db.refresh(alice)
    assert failed and alice.business_name == "Alice Studio"


def test_mcp_can_set_the_first_upi_id_and_repeat_the_same_one(client, db):
    user = make_user(db, "new@example.com", upi_id="")
    for _ in range(2):
        failed, text = call(client, f"/mcp/{user.mcp_token}", "update_business_profile", upi_id="new@oksbi")
        assert not failed, text


def test_the_owner_can_change_the_upi_id_in_settings(client, db, alice):
    login(client, alice)
    client.post("/settings", data={"business_name": "Alice Studio", "upi_id": "alice@oksbi"})
    db.refresh(alice)
    assert alice.upi_id == "alice@oksbi"


# --- R2: read-only connections --------------------------------------------------------


@pytest.fixture
def read_only(client, db, alice):
    app_client = register(client)
    verifier, challenge = pkce()
    consent = authorize(client, app_client, challenge)
    login(client, alice)
    assert "Allow read-only" in client.get(consent).text
    value = consent.split("request=")[1]
    response = client.post(
        "/oauth/consent", data={"request": value, "decision": "read"}, follow_redirects=False
    )
    code = response.headers["location"].split("code=")[1].split("&")[0]
    return app_client, exchange(client, app_client, code, verifier).json()


def test_read_only_connection_reads_but_cannot_write(client, db, alice, read_only):
    invoice = make_invoice(db, alice)
    token = read_only[1]["access_token"]
    assert read_only[1]["scope"] == "invoices:read"
    assert not call(client, token, "get_invoice", invoice_number=invoice.number)[0]
    for tool, args in [
        ("mark_invoice_paid", {"invoice_number": invoice.number}),
        ("cancel_invoice", {"invoice_number": invoice.number}),
        ("send_payment_reminder", {"invoice_number": invoice.number}),
        ("save_client", {"name": "Mallory"}),
        ("update_business_profile", {"business_name": "Mallory"}),
    ]:
        failed, text = call(client, token, tool, **args)
        assert failed and "read-only" in text, tool
    db.refresh(invoice)
    assert invoice.status == "sent"
    assert "(read-only)" in client.get("/settings").text


def test_refreshing_does_not_widen_a_read_only_connection(client, db, read_only):
    app_client, tokens = read_only
    form = {
        "grant_type": "refresh_token",
        "refresh_token": tokens["refresh_token"],
        "client_id": app_client["client_id"],
        "client_secret": app_client["client_secret"],
    }
    assert client.post("/token", data={**form, "scope": "invoices"}).status_code == 400
    assert client.post("/token", data=form).json()["scope"] == "invoices:read"
    assert set(db.scalars(select(OAuthToken.scopes))) == {"invoices:read"}


# --- R3: secrets stay out of the logs -------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/login/link?token=SECRET",
        "/mcp/SECRET",
        "/i/SECRET",
        "/i/SECRET/pdf",
        "/auth/github/callback?code=SECRET&state=x",
        "/oauth/consent?request=SECRET",
    ],
)
def test_secrets_never_reach_the_access_log(path):
    record = logging.LogRecord(
        "uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', ("1.2.3.4", "GET", path, "1.1", 200), None
    )
    main.HideTokens().filter(record)
    assert "SECRET" not in record.getMessage() and "GET /" in record.getMessage()


# --- R4: limits that were defined but never applied -------------------------------------


def test_client_registration_is_rate_limited(client):
    codes = [client.post("/register", json={}).status_code for _ in range(LIMITS["oauth"][0] + 1)]
    assert codes[-1] == 429 and 429 not in codes[:-1]


def test_public_pages_are_rate_limited(client):
    codes = [client.get("/i/guess").status_code for _ in range(LIMITS["public"][0] + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {404}


def test_mcp_limit_is_per_client_behind_the_proxy(client, monkeypatch):
    """Keyed on the proxy's address, one busy client would lock everybody out."""
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 1)
    monkeypatch.setitem(LIMITS, "mcp", (2, 60))
    noisy = [client.post("/mcp", headers={"X-Forwarded-For": "203.0.113.1"}).status_code for _ in range(3)]
    assert noisy == [401, 401, 429]
    assert client.post("/mcp", headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 401


# --- R5: no bulk mail through Hisaab ----------------------------------------------------


def test_reminder_emails_are_capped_per_user(db, alice, bob, outbox, monkeypatch):
    monkeypatch.setattr(reminders, "MAX_PER_USER_PER_DAY", 2)
    for n in range(2):
        reminders.send_now(db, make_invoice(db, alice, client_name=f"C{n}", client_email=f"c{n}@example.com"))
    third = make_invoice(db, alice, client_name="C9", client_email="c9@example.com")
    with pytest.raises(Exception, match="today's limit"):
        reminders.send_now(db, third)
    reminders.send_now(db, make_invoice(db, bob, client_email="other@example.com"))
    assert len(outbox.sent) == 3


def test_the_shared_demo_account_cannot_send_email(db, outbox):
    demo = make_user(db, DEMO_EMAIL)
    with pytest.raises(Exception, match="demo account"):
        reminders.send_now(db, make_invoice(db, demo, client_email="x@example.com"))
    assert outbox.sent == []


# --- R6: the database connection is always encrypted in production ------------------------


@pytest.mark.parametrize(
    ("given", "mode"),
    [
        ("", "require"),
        ("?sslmode=prefer", "require"),
        ("?sslmode=disable", "require"),
        ("?sslmode=verify-full", "verify-full"),
    ],
)
def test_database_tls_is_required(given, mode):
    url = require_tls(f"postgresql+psycopg://u:p%40ss@db.example.com/x{given}")
    assert url == f"postgresql+psycopg://u:p%40ss@db.example.com/x?sslmode={mode}"


def test_sqlite_urls_are_left_alone():
    assert require_tls("sqlite:///./hisaab.db") == "sqlite:///./hisaab.db"


# --- R7: a stolen session cookie can be cancelled -------------------------------------------


def test_sign_out_everywhere_ends_other_sessions(client, db, alice):
    login(client, alice)
    with FormClient(main.app) as stolen:
        stolen.cookies.set("hisaab_session", client.cookies["hisaab_session"])
        assert stolen.get("/dashboard", follow_redirects=False).status_code == 200
        client.post("/settings/sign-out-everywhere")
        assert stolen.get("/dashboard", follow_redirects=False).status_code == 303
    login(client, alice)
    assert client.get("/dashboard", follow_redirects=False).status_code == 200


def test_the_demo_account_cannot_sign_everyone_out(client, db):
    demo = make_user(db, DEMO_EMAIL)
    client.post("/login", data={"email": demo.email, "password": PASSWORD})
    client.post("/settings/sign-out-everywhere")
    assert client.get("/dashboard", follow_redirects=False).status_code == 200
