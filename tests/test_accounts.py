"""Sign-up and sign-in by email link and GitHub, sessions, CSRF, and per-user data isolation."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app import accounts, services
from app.clock import utcnow
from app.models import AuditEvent, MagicLink, User
from tests.conftest import PASSWORD, login, make_invoice


def magic_link(client, email: str) -> str:
    page = client.post("/login/email", data={"email": email}).text
    assert "Check your email" in page
    return page.split('href="http://localhost:8000/login/link?token=')[1].split('"')[0]


def test_email_link_signs_up_a_new_user(client, db):
    token = magic_link(client, "new@studio.in")
    # Opening the link only shows a button, so link-scanning mail filters can't use it up.
    assert "Sign in to Hisaab" in client.get(f"/login/link?token={token}").text
    response = client.post("/login/link", data={"token": token}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/welcome"
    user = db.scalar(select(User).where(User.email == "new@studio.in"))
    assert user.email_verified and user.password_hash == ""
    # Until a business name is set, the dashboard sends people to the welcome page.
    assert client.get("/dashboard", follow_redirects=False).headers["location"] == "/welcome"
    client.post("/welcome", data={"business_name": "New Studio", "gstin": "27AAPFU0939F1ZV"})
    db.expire_all()
    assert (user.business_name, user.state_code) == ("New Studio", "27")
    assert client.get("/dashboard").status_code == 200


def test_email_links_work_once_and_expire(client, db, alice):
    token = magic_link(client, alice.email)
    assert client.post("/login/link", data={"token": token}, follow_redirects=False).status_code == 303
    client.post("/logout")
    again = client.post("/login/link", data={"token": token})
    assert again.status_code == 400 and "expired or was already used" in again.text

    token = magic_link(client, alice.email)
    row = db.get(MagicLink, services.hash_secret(token))
    row.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert client.post("/login/link", data={"token": token}).status_code == 400
    assert client.post("/login/link", data={"token": "made-up"}).status_code == 400


def test_existing_user_signs_in_by_link_and_keeps_data(client, db, alice):
    make_invoice(db, alice)
    token = magic_link(client, "ALICE@example.com ")
    response = client.post("/login/link", data={"token": token}, follow_redirects=False)
    assert response.headers["location"] == "/dashboard"
    assert "Acme Pvt Ltd" in client.get("/dashboard").text
    assert db.scalar(select(User).where(User.email == alice.email)).id == alice.id


def test_email_link_requests_are_rate_limited(client):
    for _ in range(5):
        assert client.post("/login/email", data={"email": "x@y.in"}).status_code == 200
    assert client.post("/login/email", data={"email": "x@y.in"}).status_code == 429


def test_bad_email_and_demo_email_are_refused(client):
    assert client.post("/login/email", data={"email": "not-an-email"}).status_code == 422
    assert client.post("/login/email", data={"email": "demo@hisaab.app"}).status_code == 422


def test_link_is_emailed_when_a_provider_is_set(client, outbox):
    page = client.post("/login/email", data={"email": "mail@studio.in"}).text
    assert len(outbox.sent) == 1 and outbox.sent[0]["to"] == [{"email": "mail@studio.in"}]
    assert "/login/link?token=" in outbox.sent[0]["textContent"]
    assert "/login/link?token=" not in page  # shown on the page only without a provider


def test_passwordless_accounts_cannot_use_an_empty_password(client, db):
    user, _ = accounts.find_or_create(db, "nopass@studio.in")
    assert user.password_hash == ""
    response = client.post("/login", data={"email": "nopass@studio.in", "password": ""})
    assert response.status_code in (401, 422)


@pytest.fixture
def github_on(monkeypatch):
    monkeypatch.setattr(accounts, "GITHUB_LOGIN_ENABLED", True)
    monkeypatch.setattr("app.web.GITHUB_LOGIN_ENABLED", True)
    profile = {"id": "4242", "login": "asha", "name": "Asha Rao", "email": "asha@github.example"}
    monkeypatch.setattr(accounts, "github_profile", lambda code: dict(profile))
    return profile


def github_round_trip(client, code="ok"):
    start = client.get("/auth/github", follow_redirects=False)
    assert start.status_code == 303 and start.headers["location"].startswith(
        "https://github.com/login/oauth/"
    )
    state = start.headers["location"].split("state=")[1].split("&")[0]
    return client.get(f"/auth/github/callback?code={code}&state={state}", follow_redirects=False)


def test_github_sign_up_and_sign_in(client, db, github_on):
    assert "Continue with GitHub" in client.get("/login").text
    response = github_round_trip(client)
    assert response.headers["location"] == "/welcome"
    user = db.scalar(select(User).where(User.github_id == "4242"))
    assert (user.email, user.name) == ("asha@github.example", "Asha Rao")
    client.post("/logout")
    assert github_round_trip(client).headers["location"] == "/welcome"  # still no business name
    assert db.scalar(select(User).where(User.email == "asha@github.example")).id == user.id


def test_github_links_to_an_existing_account_by_verified_email(client, db, alice, github_on):
    github_on["email"] = alice.email
    response = github_round_trip(client)
    assert response.headers["location"] == "/dashboard"
    db.expire_all()
    assert db.get(User, alice.id).github_id == "4242"


def test_github_callback_checks_state(client, github_on):
    client.get("/auth/github", follow_redirects=False)
    response = client.get("/auth/github/callback?code=x&state=forged")
    assert response.status_code == 400 and "cancelled or expired" in response.text


def test_github_is_off_without_settings(client):
    assert client.get("/auth/github").status_code == 404
    assert "Continue with GitHub" not in client.get("/login").text


def test_forms_without_the_csrf_token_are_refused(client, db, alice):
    login(client, alice)
    invoice = make_invoice(db, alice)
    response = client.post(f"/invoices/{invoice.id}/paid", csrf=False)
    assert response.status_code == 403 and "form expired" in response.text
    response = client.post(f"/invoices/{invoice.id}/paid", data={"csrf_token": "wrong"}, csrf=False)
    assert response.status_code == 403
    db.expire_all()
    assert invoice.status == "sent"
    assert client.post(f"/invoices/{invoice.id}/paid").status_code == 200  # with the token


def test_logins_are_audited_and_shown_in_settings(client, db, alice):
    client.post("/login", data={"email": alice.email, "password": "wrong"})
    login(client, alice)
    events = [e.event for e in db.scalars(select(AuditEvent).order_by(AuditEvent.id))]
    assert events == ["login_failed", "login"]
    assert "login" in client.get("/settings").text


def test_password_guessing_is_rate_limited(client, alice):
    for _ in range(10):
        client.post("/login", data={"email": alice.email, "password": "wrong"})
    assert client.post("/login", data={"email": alice.email, "password": PASSWORD}).status_code == 429


# --- Isolation ---------------------------------------------------------------------


def test_users_only_see_their_own_clients_and_schedules(client, db, alice, bob):
    from app.validation import ClientIn

    theirs = services.save_client(db, bob, ClientIn(name="Bob's Client", email="b@c.in"))
    services.create_recurring(
        db,
        bob,
        "human",
        client_name="Bob's Client",
        line_items=[_item()],
        frequency="monthly",
        start_date=_tomorrow(),
    )
    login(client, alice)
    assert "Bob's Client" not in client.get("/clients").text
    assert client.get(f"/clients/{theirs.id}").status_code == 404
    assert client.post(f"/clients/{theirs.id}", data={"name": "Hijacked"}).status_code == 404
    assert client.post(f"/clients/{theirs.id}/delete").status_code == 404
    assert "Bob's Client" not in client.get("/recurring").text
    schedule = services.recurring_of(db, bob)[0]
    assert client.post(f"/recurring/{schedule.id}/stop").status_code == 404
    db.expire_all()
    assert theirs.name == "Bob's Client" and schedule.active


def test_users_cannot_download_or_remind_on_another_users_invoice(client, db, alice, bob):
    invoice = make_invoice(db, bob)
    login(client, alice)
    assert client.get(f"/invoices/{invoice.id}/pdf").status_code == 404
    assert client.post(f"/invoices/{invoice.id}/remind").status_code == 404


def test_users_cannot_revoke_another_users_links(client, db, alice, bob):
    bobs = services.connector_tokens(db, bob)[0]
    login(client, alice)
    client.post(f"/settings/links/{bobs.id}/revoke")
    db.expire_all()
    assert bobs.revoked_at is None


def test_mcp_tools_see_only_the_link_owners_data(client, db, alice, bob):
    from tests.test_mcp import call

    make_invoice(db, bob, client_name="Bob's Client")
    error, result = call(client, alice, "list_invoices")
    assert not error and result["count"] == 0
    error, result = call(client, alice, "list_clients")
    assert result["count"] == 0
    error, text = call(client, alice, "get_invoice", invoice_number=services.all_invoices(db, bob)[0].number)
    assert error and "No invoice numbered" in text


def _item():
    from tests.conftest import item

    return item()


def _tomorrow():
    from app.clock import today

    return today() + timedelta(days=1)


def test_new_user_cannot_reach_demo_or_other_data(client, db, alice):
    make_invoice(db, alice)
    token = magic_link(client, "stranger@studio.in")
    client.post("/login/link", data={"token": token})
    client.post("/welcome", data={"business_name": "Stranger"})
    page = client.get("/dashboard").text
    assert "Acme Pvt Ltd" not in page
    invoice = services.all_invoices(db, alice)[0]
    assert client.get(f"/invoices/{invoice.id}").status_code == 404
    db.expire_all()
