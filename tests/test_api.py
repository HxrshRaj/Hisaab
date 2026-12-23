"""The JSON API behind the mobile app, and phone notifications."""

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app import config, oauth, push, reminders, services
from app.clock import today
from app.models import PushDevice
from tests.conftest import login, make_invoice
from tests.test_oauth import pkce

APP_CALLBACK = "hisaab://oauth"
TOKEN = "ExponentPushToken[abc123]"


def bearer(db, user, scope=oauth.SCOPE) -> dict:
    tokens = oauth._issue(db, "app", user.id, [scope], None, f"grant-{user.id}")
    return {"Authorization": f"Bearer {tokens.access_token}"}


@pytest.fixture
def auth(db, alice):
    return bearer(db, alice)


def body(**changes) -> dict:
    return {
        "client_name": "Acme Pvt Ltd",
        "line_items": [{"description": "Logo", "quantity": "2", "unit_price_rupees": "1500.50"}],
        "gst_rate": 18,
        "due_date": (today() + timedelta(days=7)).isoformat(),
        "idempotency_key": "phone-0001",
    } | changes


# --- Sign-in ----------------------------------------------------------------------


def test_a_phone_app_signs_in_as_a_public_client_with_a_custom_scheme(client, alice):
    registered = client.post(
        "/register",
        json={
            "redirect_uris": [APP_CALLBACK],
            "client_name": "Hisaab mobile app",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert registered.status_code == 201, registered.text
    assert "client_secret" not in registered.json() or registered.json()["client_secret"] is None
    client_id = registered.json()["client_id"]
    verifier, challenge = pkce()
    started = client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": APP_CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "s",
            "scope": "invoices",
        },
        follow_redirects=False,
    )
    consent = started.headers["location"].removeprefix("http://localhost:8000")
    login(client, alice)
    page = client.get(consent)
    assert "form-action 'self' hisaab:;" in page.headers["content-security-policy"]
    allowed = client.post(
        "/oauth/consent",
        data={"request": consent.split("request=")[1], "decision": "allow"},
        follow_redirects=False,
    )
    target = urlsplit(allowed.headers["location"])
    assert (target.scheme, target.netloc) == ("hisaab", "oauth")
    tokens = client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": parse_qs(target.query)["code"][0],
            "redirect_uri": APP_CALLBACK,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert tokens.status_code == 200, tokens.text
    headers = {"Authorization": f"Bearer {tokens.json()['access_token']}"}
    assert client.get("/api/v1/me", headers=headers).json()["email"] == alice.email


def test_requests_without_a_valid_token_get_a_json_401(client, alice):
    for headers in ({}, {"Authorization": "Bearer nope"}):
        response = client.get("/api/v1/invoices", headers=headers)
        assert response.status_code == 401
        assert response.json() == {"message": "Sign in again."}
    login(client, alice)  # a browser session is not enough
    assert client.get("/api/v1/invoices").status_code == 401


# --- Reading ------------------------------------------------------------------------


def test_read_only_sign_in_can_look_but_not_change(client, db, alice, auth):
    created = client.post("/api/v1/invoices", json=body(), headers=auth).json()
    url = f"/api/v1/invoices/{created['id']}"
    read_only = bearer(db, alice, oauth.READ_SCOPE)
    assert client.get(url, headers=read_only).status_code == 200
    for refused in (
        client.post("/api/v1/invoices", json=body(idempotency_key="phone-0002"), headers=read_only),
        client.put(url, json=body(version=created["version"], notes="changed"), headers=read_only),
        client.post(f"{url}/send", headers=read_only),
        client.post(f"{url}/paid", headers=read_only),
    ):
        assert refused.status_code == 403
        assert "read-only" in refused.json()["message"]
    assert client.get(url, headers=auth).json() == created


def test_people_only_see_their_own_invoices(client, db, alice, bob, auth):
    theirs = make_invoice(db, bob)
    assert client.get("/api/v1/invoices", headers=auth).json()["items"] == []
    for method, path in (("GET", ""), ("GET", "/pdf"), ("POST", "/paid"), ("POST", "/send")):
        response = client.request(method, f"/api/v1/invoices/{theirs.id}{path}", headers=auth)
        assert response.status_code == 404 and "message" in response.json()


def test_list_filters_searches_and_pages(client, db, alice, auth):
    late = make_invoice(db, alice, client_name="Late Co", due_date=today(), issue_date=today())
    late.due_date = today() - timedelta(days=1)
    db.commit()
    for n in range(4):
        make_invoice(db, alice, client_name=f"Client {n}", status="draft")

    def get(**params):
        return client.get("/api/v1/invoices", headers=auth, params=params).json()

    assert [i["client_name"] for i in get(status="overdue")["items"]] == ["Late Co"]
    assert get(status="overdue")["items"][0]["status"] == "overdue"
    assert [i["client_name"] for i in get(q="client 2")["items"]] == ["Client 2"]
    assert [i["id"] for i in get(q=late.number)["items"]] == [late.id]
    first = get(limit=3)
    second = get(limit=3, cursor=first["next_cursor"])
    ids = [i["id"] for i in first["items"] + second["items"]]
    assert ids == sorted(set(ids), reverse=True) and len(ids) == 5 and second["next_cursor"] is None


def test_dashboard_counts_money_in_paise(client, db, alice, auth):
    make_invoice(db, alice)
    services.mark_paid(db, make_invoice(db, alice), "human")
    data = client.get("/api/v1/dashboard", headers=auth).json()
    assert (data["outstanding_paise"], data["outstanding_count"]) == (4500000, 1)
    assert (data["paid_this_month_paise"], data["overdue_count"]) == (4500000, 0)


# --- Writing --------------------------------------------------------------------------


def test_create_is_validated_and_safe_to_retry(client, auth):
    created = client.post("/api/v1/invoices", headers=auth, json=body())
    assert created.status_code == 201, created.text
    invoice = created.json()
    assert (invoice["subtotal_paise"], invoice["tax_paise"], invoice["total_paise"]) == (
        300100,
        54018,
        354118,
    )
    assert invoice["status"] == "draft" and invoice["public_url"] is None
    again = client.post("/api/v1/invoices", headers=auth, json=body())
    assert again.json()["id"] == invoice["id"]

    bad = client.post("/api/v1/invoices", headers=auth, json=body(client_name=" ", line_items=[]))
    assert bad.status_code == 422
    assert bad.json()["message"] == "Client name: cannot be empty. Line items: add at least one item."


def test_edit_refuses_a_stale_copy(client, auth):
    invoice = client.post("/api/v1/invoices", headers=auth, json=body()).json()
    path = f"/api/v1/invoices/{invoice['id']}"
    edit = body(notes="Thanks", version=invoice["version"])
    del edit["idempotency_key"]
    saved = client.put(path, headers=auth, json=edit)
    assert saved.status_code == 200 and saved.json()["notes"] == "Thanks"
    assert client.put(path, headers=auth, json=edit | {"notes": "Older"}).status_code == 409


def test_details_the_phone_leaves_out_are_kept(client, db, alice, auth):
    first = make_invoice(
        db, alice, client_email="pay@acme.example", client_address="1 MG Road", client_state="29"
    )
    created = client.post("/api/v1/invoices", headers=auth, json=body()).json()
    assert (created["client_email"], created["client_address"]) == ("pay@acme.example", "1 MG Road")
    edit = body(version=created["version"], notes="Hi")
    del edit["idempotency_key"]
    saved = client.put(f"/api/v1/invoices/{created['id']}", headers=auth, json=edit).json()
    assert (saved["client_address"], saved["client_state"]) == ("1 MG Road", "29")
    db.refresh(first.client)
    assert first.client.email == "pay@acme.example"


def test_send_and_mark_paid_can_be_repeated(client, auth):
    invoice = client.post("/api/v1/invoices", headers=auth, json=body()).json()
    path = f"/api/v1/invoices/{invoice['id']}"
    for _ in range(2):
        sent = client.post(f"{path}/send", headers=auth).json()
        assert sent["status"] == "sent" and "/i/" in sent["public_url"]
    paid = [client.post(f"{path}/paid", headers=auth).json() for _ in range(2)]
    assert paid[0]["status"] == "paid" and paid[0]["paid_at"] == paid[1]["paid_at"]


def test_cancelled_invoices_cannot_be_paid(client, db, alice, auth):
    invoice = make_invoice(db, alice)
    services.cancel(db, invoice, "human")
    assert client.post(f"/api/v1/invoices/{invoice.id}/paid", headers=auth).status_code == 409


def test_pdf(client, db, alice, auth):
    response = client.get(f"/api/v1/invoices/{make_invoice(db, alice).id}/pdf", headers=auth)
    assert response.headers["content-type"] == "application/pdf" and response.content.startswith(b"%PDF")


def test_openapi_document_describes_the_api(client):
    paths = client.get("/api/v1/openapi.json").json()["paths"]
    assert {"/api/v1/me", "/api/v1/dashboard", "/api/v1/invoices", "/api/v1/devices"} <= set(paths)


# --- Phone notifications ------------------------------------------------------------------


@pytest.fixture
def expo(monkeypatch):
    """Capture pushes instead of sending them; `tickets` sets what Expo answers."""
    sent = []
    state = {"tickets": None, "sent": sent}

    def post(messages):
        sent.extend(messages)
        return state["tickets"] or [{"status": "ok"} for _ in messages]

    monkeypatch.setattr(push, "post_to_expo", post)
    monkeypatch.setattr(config, "PUSH_ENABLED", True)
    return state


def overdue(db, user, days=1):
    invoice = make_invoice(db, user)
    invoice.due_date = today() - timedelta(days=days)
    db.commit()
    return invoice


def test_overdue_notice_goes_out_once_per_stage(client, db, alice, auth, expo):
    device = {"token": TOKEN, "platform": "android"}
    assert client.post("/api/v1/devices", headers=auth, json=device).status_code == 204
    invoice = overdue(db, alice)
    make_invoice(db, alice)  # due today, not overdue
    assert push.notify_overdue(db) == 1 and push.notify_overdue(db) == 0
    message = expo["sent"][0]
    assert message["to"] == TOKEN and message["data"] == {"invoiceId": invoice.id}
    assert message["body"] == f"{invoice.number} for Acme Pvt Ltd is 1 day overdue."
    assert push.notify_overdue(db, today() + timedelta(days=6)) == 2  # 7-day stage, plus the other invoice


def test_push_is_off_unless_the_flag_is_on(db, alice, expo, monkeypatch):
    monkeypatch.setattr(config, "PUSH_ENABLED", False)
    push.register(db, alice.id, TOKEN, "android")
    overdue(db, alice)
    assert reminders.run_daily(db).pushes_sent == 0 and expo["sent"] == []


def test_uninstalled_phones_are_forgotten(db, alice, expo):
    push.register(db, alice.id, TOKEN, "android")
    overdue(db, alice)
    expo["tickets"] = [{"status": "error", "details": {"error": "DeviceNotRegistered"}}]
    assert push.notify_overdue(db) == 0
    assert db.query(PushDevice).count() == 0


def test_a_failed_push_is_tried_again_next_time(db, alice, expo, monkeypatch):
    push.register(db, alice.id, TOKEN, "android")
    overdue(db, alice)
    working = push.post_to_expo

    def down(messages):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(push, "post_to_expo", down)
    assert push.notify_overdue(db) == 0
    monkeypatch.setattr(push, "post_to_expo", working)
    assert push.notify_overdue(db) == 1


def test_a_phone_belongs_to_whoever_signed_in_last(client, db, alice, bob, auth, expo):
    device = {"token": TOKEN, "platform": "ios"}
    client.post("/api/v1/devices", headers=auth, json=device)
    client.post("/api/v1/devices", headers=bearer(db, bob), json=device)
    client.post("/api/v1/devices/remove", headers=auth, json=device)  # no longer hers to remove
    assert [d.user_id for d in db.query(PushDevice)] == [bob.id]


def test_only_expo_tokens_are_accepted(client, auth):
    device = {"token": "https://evil.example", "platform": "android"}
    assert client.post("/api/v1/devices", headers=auth, json=device).status_code == 422
