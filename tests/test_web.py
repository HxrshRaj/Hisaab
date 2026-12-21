import re
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import services
from app.clock import today
from app.models import ActivityLog, Invoice
from tests.conftest import PASSWORD, login, make_invoice


def form(**changes):
    data = {
        "client_name": "Acme Pvt Ltd",
        "client_email": "",
        "client_gstin": "",
        "client_address": "",
        "gst_rate": "18",
        "due_date": (today() + timedelta(days=10)).isoformat(),
        "notes": "",
        "description": ["Logo", "Brand guide"],
        "quantity": ["1", "1.5"],
        "unit_price": ["20000", "₹10,000"],
    }
    return data | changes


def test_landing_and_health(client):
    assert "Try the demo" in client.get("/").text
    health = client.get("/healthz").json()
    assert health["status"] == "ok" and health["database"] in ("sqlite", "postgresql")


def test_demo_account_is_seeded(client, db):
    from app.config import DEMO_EMAIL, DEMO_PASSWORD
    from app.seed import seed_demo

    demo = seed_demo(db)
    response = client.post("/login", data={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
    assert response.url.path == "/dashboard"
    invoices = services.all_invoices(db, demo)
    assert len(invoices) == 4 and len(services.clients_of(db, demo)) == 3
    assert {i.status for i in invoices} == {"paid", "sent", "client_marked_paid"}
    assert any(i.is_overdue for i in invoices)
    seed_demo(db)
    assert len(services.all_invoices(db, demo)) == 4  # Seeding twice changes nothing.


def test_pages_need_login(client):
    for path in ("/dashboard", "/settings", "/invoices/new", "/invoices/1"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"] == f"/login?next={path}"


def test_wrong_password(client, alice):
    response = client.post("/login", data={"email": alice.email, "password": "nope"})
    assert response.status_code == 401 and "match. Check both" in response.text


def test_login_redirect_stays_on_site(client, alice):
    response = client.post(
        "/login",
        data={"email": alice.email, "password": PASSWORD, "next": "//evil.example"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/dashboard"


def test_logout(client, alice):
    login(client, alice)
    client.post("/logout")
    assert client.get("/dashboard", follow_redirects=False).status_code == 303


def test_dashboard_shows_only_own_invoices(client, db, alice, bob):
    make_invoice(db, alice, client_name="Alice Client")
    make_invoice(db, bob, client_name="Bob Client")
    login(client, alice)
    page = client.get("/dashboard").text
    assert "Alice Client" in page and "Bob Client" not in page
    assert "₹45,000.00" in page


def test_create_invoice_from_the_web(client, db, alice):
    login(client, alice)
    response = client.post("/invoices/new", data=form())
    assert response.status_code == 200
    invoice = db.scalar(select(Invoice))
    assert invoice.status == "draft" and invoice.created_by == "human"
    assert invoice.totals.total == 4130000  # (20,000 + 15,000) + 18%
    assert [i.description for i in invoice.items] == ["Logo", "Brand guide"]


def test_invalid_form_is_shown_again_with_errors(client, db, alice):
    login(client, alice)
    response = client.post("/invoices/new", data=form(quantity=["1", "-1"], client_gstin="bad"))
    assert response.status_code == 422
    assert "Line 2 quantity" in response.text and "Client GSTIN" in response.text
    assert 'value="bad"' in response.text  # What was typed is kept.
    assert db.scalar(select(Invoice)) is None


def test_edit_reorder_and_log(client, db, alice):
    invoice = make_invoice(db, alice)
    login(client, alice)
    data = form(
        description=["Second", "First"],
        quantity=["1", "1"],
        unit_price=["1", "2"],
        version=invoice.updated_at.isoformat(),
    )
    client.post(f"/invoices/{invoice.id}", data=data)
    db.expire_all()
    assert [i.description for i in invoice.items] == ["Second", "First"]
    entry = db.scalars(select(ActivityLog).order_by(ActivityLog.id.desc())).first()
    assert (entry.actor, entry.action) == ("human", "Edited")
    assert "Edited by you" in client.get(f"/invoices/{invoice.id}").text


def test_edit_is_refused_if_changed_meanwhile(client, db, alice):
    invoice = make_invoice(db, alice)
    login(client, alice)
    stale = invoice.updated_at.isoformat()
    services.update_invoice(db, alice, invoice, "claude", notes="Claude changed this")
    response = client.post(f"/invoices/{invoice.id}", data=form(version=stale))
    assert response.status_code == 422 and "changed while you had it open" in response.text
    db.expire_all()
    assert invoice.notes == "Claude changed this"


def test_paid_invoice_cannot_be_edited(client, db, alice):
    invoice = make_invoice(db, alice)
    services.mark_paid(db, invoice, "human")
    login(client, alice)
    assert "<fieldset disabled>" in client.get(f"/invoices/{invoice.id}").text
    response = client.post(f"/invoices/{invoice.id}", data=form())
    assert response.status_code == 422 and "can no longer be edited" in response.text
    db.expire_all()
    assert invoice.totals.total == 4500000


def test_status_buttons(client, db, alice):
    invoice = make_invoice(db, alice, status="draft")
    login(client, alice)
    client.post(f"/invoices/{invoice.id}/sent")
    client.post(f"/invoices/{invoice.id}/paid")
    db.expire_all()
    assert invoice.status == "paid"
    assert "already paid" in client.post(f"/invoices/{invoice.id}/cancel").text
    assert client.post(f"/invoices/{invoice.id}/explode").status_code == 404


def test_user_cannot_touch_another_users_invoice(client, db, alice, bob):
    invoice = make_invoice(db, bob)
    login(client, alice)
    assert client.get(f"/invoices/{invoice.id}").status_code == 404
    assert client.post(f"/invoices/{invoice.id}", data=form()).status_code == 404
    for action in ("sent", "paid", "cancel", "not-received"):
        assert client.post(f"/invoices/{invoice.id}/{action}").status_code == 404
    db.expire_all()
    assert invoice.status == "sent" and invoice.client.name == "Acme Pvt Ltd"


def test_cross_site_posts_are_refused(client, db, alice):
    invoice = make_invoice(db, alice)
    login(client, alice)
    response = client.post(f"/invoices/{invoice.id}/paid", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    db.expire_all()
    assert invoice.status == "sent"


def test_public_page_shows_only_that_invoice(client, db, alice):
    shown = make_invoice(db, alice, client_name="Shown Client", notes="Thanks!")
    hidden = make_invoice(db, alice, client_name="Hidden Client")
    page = client.get(f"/i/{shown.slug}").text  # Not logged in.
    assert "Shown Client" in page and shown.number in page and "Thanks!" in page
    assert "Hidden Client" not in page and hidden.number not in page
    assert alice.email not in page and alice.mcp_token not in page
    assert "upi://pay?pa=asha%40okhdfcbank&amp;pn=Alice%20Studio&amp;am=45000.00" in page
    assert re.search(r"Pay ₹45,000.00 via UPI", page) and "<svg" in page
    assert client.get("/i/not-a-real-slug").status_code == 404


def test_public_banners(client, db, alice):
    overdue = make_invoice(
        db, alice, issue_date=today() - timedelta(days=10), due_date=today() - timedelta(days=3)
    )
    assert "Overdue by 3 days" in client.get(f"/i/{overdue.slug}").text
    due = make_invoice(db, alice, due_date=today() + timedelta(days=1))
    assert "Due in 1 day<" in client.get(f"/i/{due.slug}").text
    services.mark_paid(db, due, "human")
    page = client.get(f"/i/{due.slug}").text
    assert "Paid on" in page and "upi://" not in page and "I've paid" not in page


def test_drafts_are_private(client, db, alice, bob):
    draft = make_invoice(db, alice, status="draft")
    assert client.get(f"/i/{draft.slug}").status_code == 404
    login(client, bob)
    assert client.get(f"/i/{draft.slug}").status_code == 404
    login(client, alice)
    assert "Draft preview" in client.get(f"/i/{draft.slug}").text


def test_client_says_paid(client, db, alice):
    invoice = make_invoice(db, alice)
    page = client.post(f"/i/{invoice.slug}/paid").text
    assert "Payment reported" in page
    db.expire_all()
    assert invoice.status == "client_marked_paid"
    entry = db.scalars(select(ActivityLog).order_by(ActivityLog.id.desc())).first()
    assert (entry.actor, entry.action) == ("client", "Marked as paid")
    # The owner confirms or rejects it.
    login(client, alice)
    assert "The client says they paid" in client.get(f"/invoices/{invoice.id}").text
    client.post(f"/invoices/{invoice.id}/not-received")
    db.expire_all()
    assert invoice.status == "sent"


def test_client_cannot_pay_cancelled_invoice(client, db, alice):
    invoice = make_invoice(db, alice)
    services.cancel(db, invoice, "human")
    page = client.post(f"/i/{invoice.slug}/paid").text
    assert "cancelled" in page and "upi://" not in page
    db.expire_all()
    assert invoice.status == "cancelled"


def test_settings_profile_and_validation(client, db, alice):
    login(client, alice)
    page = client.get("/settings").text
    # Only a fingerprint of the link is stored, so Settings shows its last characters, not the link.
    assert alice.mcp_token not in page and f"…{alice.mcp_token[-4:]}" in page
    assert "http://localhost:8000/mcp" in page  # the OAuth connector URL
    response = client.post("/settings", data={"business_name": "A", "upi_id": "alice", "gstin": "x"})
    assert response.status_code == 422 and "UPI ID: UPI ID must look like name@bank" in response.text
    client.post(
        "/settings", data={"business_name": "Alice & Co", "upi_id": "alice@ybl", "gstin": "", "address": ""}
    )
    db.expire_all()
    assert (alice.business_name, alice.upi_id) == ("Alice & Co", "alice@ybl")


@pytest.mark.parametrize("path", ["/settings/regenerate-token"])
def test_regenerate_token(client, db, alice, path):
    old = alice.mcp_token
    login(client, alice)
    page = client.post(path).text
    new = page.split('id="new-link" value="http://localhost:8000/mcp/')[1].split('"')[0]
    assert new != old and len(new) >= 40
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert client.post(f"/mcp/{old}", json=body, headers=headers).status_code == 401
    assert client.post(f"/mcp/{new}", json=body, headers=headers).status_code == 200
