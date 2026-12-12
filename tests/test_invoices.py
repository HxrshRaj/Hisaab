from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app import services
from app.clock import today
from app.models import ActivityLog
from app.validation import HisaabError
from tests.conftest import item, make_invoice


def test_numbers_count_up_per_user(db, alice, bob):
    numbers = [make_invoice(db, alice).number for _ in range(3)]
    year = today().year
    assert numbers == [f"HSB-{year}-0001", f"HSB-{year}-0002", f"HSB-{year}-0003"]
    assert make_invoice(db, bob).number == f"HSB-{year}-0001"


def test_numbering_restarts_each_year(db, alice):
    make_invoice(db, alice, issue_date=date(2025, 12, 30), due_date=date(2026, 1, 10))
    make_invoice(db, alice, issue_date=date(2025, 12, 31), due_date=date(2026, 1, 10))
    assert make_invoice(db, alice, issue_date=date(2026, 1, 2)).number == "HSB-2026-0001"


def test_slugs_are_unguessable(db, alice):
    slugs = {make_invoice(db, alice).slug for _ in range(5)}
    assert len(slugs) == 5 and all(len(s) >= 20 for s in slugs)


def test_clients_match_case_insensitively(db, alice):
    first = make_invoice(db, alice, client_name="Acme Pvt Ltd")
    second = make_invoice(db, alice, client_name="ACME pvt ltd")
    assert first.client_id == second.client_id
    assert len(services.clients_of(db, alice)) == 1


def test_clients_are_not_shared_between_users(db, alice, bob):
    assert make_invoice(db, alice).client_id != make_invoice(db, bob).client_id


def test_zero_total_is_refused(db, alice):
    with pytest.raises(HisaabError, match="more than ₹0"):
        make_invoice(db, alice, line_items=[item(rupees="0")])


def test_due_date_before_issue_is_refused(db, alice):
    with pytest.raises(HisaabError, match="before the issue date"):
        make_invoice(db, alice, due_date=today() - timedelta(days=1))


@pytest.mark.parametrize("final", ["paid", "cancelled"])
def test_paid_or_cancelled_invoices_cannot_be_edited(db, alice, final):
    invoice = make_invoice(db, alice)
    (services.mark_paid if final == "paid" else services.cancel)(db, invoice, "human")
    with pytest.raises(HisaabError, match="can no longer be edited"):
        services.update_invoice(db, alice, invoice, "human", notes="late fee")
    with pytest.raises(HisaabError):
        services.cancel(db, invoice, "human")
    with pytest.raises(HisaabError):
        services.mark_paid(db, invoice, "human")


def test_status_transitions(db, alice):
    invoice = make_invoice(db, alice, status="draft")
    services.client_mark_paid(db, invoice)
    assert invoice.status == "draft"  # A client cannot report payment on a draft.
    services.mark_sent(db, invoice, "human")
    with pytest.raises(HisaabError):
        services.mark_sent(db, invoice, "human")
    services.client_mark_paid(db, invoice)
    services.client_mark_paid(db, invoice)  # Twice is harmless.
    assert invoice.status == "client_marked_paid"
    services.update_invoice(db, alice, invoice, "human", notes="Still editable")
    services.payment_not_received(db, invoice, "human")
    assert invoice.status == "sent"
    services.mark_paid(db, invoice, "human")
    assert invoice.status == "paid" and invoice.paid_at is not None


def test_edits_are_logged_with_what_changed(db, alice):
    invoice = make_invoice(db, alice)
    changes = services.update_invoice(
        db, alice, invoice, "human", line_items=[item(rupees="50000")], gst_rate=18
    )
    assert changes == ["line items", "GST to 18%"]
    entry = db.scalars(select(ActivityLog).order_by(ActivityLog.id.desc())).first()
    assert entry.actor == "human"
    assert entry.detail == "Changed line items, GST to 18%. Total ₹45,000.00 → ₹59,000.00"
    assert services.update_invoice(db, alice, invoice, "human", gst_rate=18) == []


def test_summary(db, alice):
    make_invoice(db, alice, line_items=[item(rupees="1000")])
    overdue = make_invoice(
        db, alice, issue_date=today() - timedelta(days=30), due_date=today() - timedelta(days=1)
    )
    paid = make_invoice(db, alice, client_name="Beta", line_items=[item(rupees="500")])
    services.mark_paid(db, paid, "human")
    make_invoice(db, alice, status="draft", line_items=[item(rupees="999")])
    summary = services.summarise(services.all_invoices(db, alice))
    assert summary.outstanding == 100000 + overdue.totals.total
    assert summary.overdue == overdue.totals.total
    assert summary.collected_this_month == 50000
    assert summary.top_clients[0] == ("Acme Pvt Ltd", 4600000, 4600000)
