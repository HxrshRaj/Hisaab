"""Recurring invoices: each period issued exactly once, catch-up after sleep, month-end dates."""

from datetime import date, timedelta

import pytest

from app import services
from app.clock import today
from app.models import Invoice
from tests.conftest import item, login


def schedule(db, user, frequency="monthly", start=None, auto_send=False):
    return services.create_recurring(
        db,
        user,
        "human",
        client_name="Retainer Co",
        line_items=[item(rupees="10000")],
        frequency=frequency,
        start_date=start or today(),
        gst_rate=18,
        due_in_days=10,
        auto_send=auto_send,
    )


def test_issues_each_period_once(db, alice):
    s = schedule(db, alice)
    first = services.run_recurring(db)
    assert len(first) == 1 and first[0].status == "draft" and first[0].recurring_id == s.id
    assert services.run_recurring(db) == []  # same day again: nothing new
    assert s.next_issue_date == services.advance(today(), "monthly", today().day)


def test_catches_up_on_missed_periods(db, alice):
    s = schedule(db, alice, frequency="weekly")
    s.next_issue_date = today() - timedelta(days=21)  # the server slept for three weeks
    db.commit()
    issued = services.run_recurring(db)
    assert [i.issue_date for i in issued] == [today() - timedelta(days=d) for d in (21, 14, 7, 0)]
    assert len({i.recurring_period for i in issued}) == 4


def test_a_period_already_issued_is_never_issued_again(db, alice):
    s = schedule(db, alice)
    services.run_recurring(db)
    s.next_issue_date = today()  # as if two runs raced, or the date was rolled back
    db.commit()
    again = services.run_recurring(db)
    assert len(again) == 1 and again[0].id == db.query(Invoice).filter_by(recurring_id=s.id).first().id
    assert db.query(Invoice).filter_by(recurring_id=s.id).count() == 1


def test_auto_send_makes_live_invoices(db, alice):
    schedule(db, alice, auto_send=True)
    assert services.run_recurring(db)[0].status == "sent"


def test_stopped_schedules_issue_nothing(db, alice):
    s = schedule(db, alice, start=today() + timedelta(days=1))
    services.stop_recurring(db, alice, s)
    s.next_issue_date = today()
    db.commit()
    assert services.run_recurring(db) == []


@pytest.mark.parametrize(
    ("start", "frequency", "expected"),
    [
        (date(2027, 1, 31), "monthly", [date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)]),
        (date(2028, 1, 31), "monthly", [date(2028, 2, 29), date(2028, 3, 31)]),
        (date(2027, 11, 30), "quarterly", [date(2028, 2, 29), date(2028, 5, 30)]),
        (date(2027, 2, 28), "yearly", [date(2028, 2, 28)]),
    ],
)
def test_month_end_dates(start, frequency, expected):
    day, got = start, []
    for _ in expected:
        day = services.advance(day, frequency, start.day)
        got.append(day)
    assert got == expected


def test_dashboard_catches_up_for_the_signed_in_user(client, db, alice, bob):
    s = schedule(db, alice, start=today() + timedelta(days=1))
    s.next_issue_date = today()
    db.commit()
    other = schedule(db, bob, start=today() + timedelta(days=1))
    other.next_issue_date = today()
    db.commit()
    login(client, alice)
    assert "Retainer Co" in client.get("/dashboard").text
    db.expire_all()
    assert db.query(Invoice).filter_by(user_id=alice.id).count() == 1
    assert db.query(Invoice).filter_by(user_id=bob.id).count() == 0  # only the signed-in user's


def test_recurring_pages(client, db, alice):
    login(client, alice)
    form = {
        "client_name": "Monthly Co",
        "frequency": "monthly",
        "start_date": (today() + timedelta(days=2)).isoformat(),
        "due_in_days": "7",
        "gst_rate": "18",
        "description": ["Retainer"],
        "quantity": ["1"],
        "unit_price": ["20000"],
        "hsn_sac": ["998391"],
    }
    page = client.post("/recurring/new", data=form).text
    assert "Recurring invoice set up" in page and "Monthly Co" in page and "₹23,600.00" in page
    bad = client.post("/recurring/new", data=form | {"start_date": "2000-01-01"})
    assert bad.status_code == 422 and "past" in bad.text
    s = services.recurring_of(db, alice)[0]
    client.post(f"/recurring/{s.id}/stop")
    db.expire_all()
    assert not s.active
