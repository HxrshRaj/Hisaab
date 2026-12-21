"""Reminder emails and the daily job endpoint."""

from datetime import timedelta

import pytest

from app import reminders
from app.clock import today
from tests.conftest import login, make_invoice


@pytest.fixture
def opted_in(db, alice):
    alice.reminders_enabled = True
    db.commit()
    return alice


def test_reminder_schedule(db, alice):
    invoice = make_invoice(db, alice, due_date=today() + timedelta(days=10))
    due = invoice.due_date
    assert reminders.reminder_kind(invoice, due - timedelta(days=3)) is None
    assert reminders.reminder_kind(invoice, due - timedelta(days=2)) == "due_soon"
    assert reminders.reminder_kind(invoice, due + timedelta(days=1)) == "overdue_1"
    assert reminders.reminder_kind(invoice, due + timedelta(days=30)) == "overdue_7"


def test_each_reminder_is_sent_once(db, opted_in, outbox):
    invoice = make_invoice(db, opted_in, client_email="ap@acme.example", due_date=today())
    day = invoice.due_date + timedelta(days=1)
    assert reminders.send_due_reminders(db, day) == 1
    assert reminders.send_due_reminders(db, day) == 0
    assert reminders.send_due_reminders(db, day + timedelta(days=7)) == 1  # the 7-day one
    message = outbox.sent[0]
    assert message["to"] == [{"email": "ap@acme.example"}] and message["replyTo"] == {"email": opted_in.email}
    assert invoice.number in message["subject"] and f"/i/{invoice.slug}" in message["textContent"]


def test_no_reminders_unless_opted_in_and_unpaid(db, alice, outbox):
    from app import services

    make_invoice(db, alice, client_email="ap@acme.example", due_date=today())
    day = today() + timedelta(days=2)
    assert reminders.send_due_reminders(db, day) == 0  # not opted in
    alice.reminders_enabled = True
    db.commit()
    paid = make_invoice(db, alice, client_name="Paid Co", client_email="p@p.in", due_date=today())
    services.mark_paid(db, paid, "human")
    make_invoice(db, alice, client_name="No Email Co", due_date=today())
    make_invoice(db, alice, client_name="Draft Co", client_email="d@d.in", due_date=today(), status="draft")
    assert reminders.send_due_reminders(db, day) == 1  # only the first invoice
    assert [m["to"][0]["email"] for m in outbox.sent] == ["ap@acme.example"]


def test_without_a_provider_nothing_is_sent(db, opted_in):
    make_invoice(db, opted_in, client_email="ap@acme.example", due_date=today())
    assert reminders.send_due_reminders(db, today() + timedelta(days=2)) == 0


def test_daily_endpoint_needs_the_secret(client, db, opted_in, outbox, monkeypatch):
    monkeypatch.setattr("app.main.CRON_SECRET", "s3cret-value-for-tests")
    assert client.post("/tasks/daily").status_code == 401
    assert client.post("/tasks/daily", headers={"Authorization": "Bearer wrong"}).status_code == 401
    make_invoice(
        db,
        opted_in,
        client_email="ap@acme.example",
        issue_date=today() - timedelta(days=5),
        due_date=today() - timedelta(days=1),
    )
    response = client.post("/tasks/daily", headers={"Authorization": "Bearer s3cret-value-for-tests"})
    assert response.status_code == 200 and response.json() == {"invoices_issued": 0, "reminders_sent": 1}


def test_daily_endpoint_is_off_without_a_secret(client):
    assert client.post("/tasks/daily", headers={"Authorization": "Bearer "}).status_code == 401


def test_manual_reminder_button(client, db, alice, outbox):
    invoice = make_invoice(db, alice, client_email="ap@acme.example")
    login(client, alice)
    assert "Email reminder" in client.get(f"/invoices/{invoice.id}").text
    assert "reminder emailed" in client.post(f"/invoices/{invoice.id}/remind").text
    assert "already went out today" in client.post(f"/invoices/{invoice.id}/remind").text
    assert len(outbox.sent) == 1
