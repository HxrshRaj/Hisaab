"""Each MCP tool, called over HTTP exactly as Claude calls it."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.clock import today
from app.gst import fy_label
from app.models import ActivityLog, Invoice, User
from tests.conftest import make_invoice

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def rpc(client, token, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post(f"/mcp/{token}", json=body, headers=HEADERS)


def call(client, user, tool, **arguments):
    response = rpc(client, user.mcp_token, "tools/call", {"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    return result["isError"], (
        result["content"][0]["text"] if result["isError"] else result["structuredContent"]
    )


ACME = {
    "client_name": "Acme Pvt Ltd",
    "line_items": [{"description": "November logo + brand guide", "quantity": 1, "unit_price_rupees": 45000}],
    "due_in_days": 15,
    "gst_rate": 18,
}


def last_log(db) -> ActivityLog:
    db.expire_all()
    return db.scalars(select(ActivityLog).order_by(ActivityLog.id.desc())).first()


def test_initialize_and_list_tools(client, alice):
    init = rpc(
        client,
        alice.mcp_token,
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
    )
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "Hisaab"
    tools = {t["name"] for t in rpc(client, alice.mcp_token, "tools/list").json()["result"]["tools"]}
    assert tools == {
        "create_invoice",
        "list_invoices",
        "get_invoice",
        "update_invoice",
        "mark_invoice_paid",
        "cancel_invoice",
        "get_summary",
        "update_business_profile",
        "send_payment_reminder",
        "list_clients",
        "save_client",
        "create_recurring_invoice",
    }


@pytest.mark.parametrize("path", ["/mcp/not-a-real-token", "/mcp/", "/mcp"])
def test_unknown_or_missing_token_is_refused(client, alice, path):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    response = client.post(path, json=body, headers=HEADERS)  # /mcp redirects to /mcp/
    assert response.status_code == 401


def test_get_is_not_supported(client, alice):
    assert client.get(f"/mcp/{alice.mcp_token}", headers=HEADERS).status_code == 405


def test_create_invoice(client, db, alice):
    error, result = call(client, alice, "create_invoice", **ACME, client_email="ap@acme.example")
    assert not error
    assert result["invoice_number"] == f"HSB-{fy_label(today())}-0001"
    assert (result["subtotal"], result["cgst"], result["sgst"], result["total"]) == (
        "₹45,000.00",
        "₹4,050.00",
        "₹4,050.00",
        "₹53,100.00",
    )
    assert result["status"] == "sent"
    assert result["due_date"] == (today() + timedelta(days=15)).isoformat()
    invoice = db.scalar(select(Invoice))
    assert result["public_link"] == f"http://localhost:8000/i/{invoice.slug}"
    assert result["edit_link"] == f"http://localhost:8000/invoices/{invoice.id}"
    assert invoice.created_by == "claude" and invoice.client.email == "ap@acme.example"
    assert (last_log(db).actor, last_log(db).action) == ("claude", "Created")
    # The public page shows what Claude made.
    page = client.get(f"/i/{invoice.slug}").text
    assert "₹53,100.00" in page and "<svg" in page and "am=53100.00" in page


def test_create_invoice_reuses_client_case_insensitively(client, db, alice):
    call(client, alice, "create_invoice", **ACME)
    call(client, alice, "create_invoice", **(ACME | {"client_name": "acme PVT ltd"}))
    assert len({i.client_id for i in db.scalars(select(Invoice))}) == 1


def test_create_invoice_warns_without_upi_id(client, db, alice):
    alice.upi_id = ""
    db.commit()
    error, result = call(client, alice, "create_invoice", **ACME)
    assert not error and "update_business_profile" in result["warnings"][0]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"gst_rate": 15}, "gst_rate: Input should be 0, 5, 12, 18 or 28 (got 15)"),
        ({"line_items": []}, "line_items: List should have at least 1 item"),
        ({"client_name": "  "}, "client_name: cannot be empty"),
        (
            {"line_items": [{"description": "x", "quantity": -2, "unit_price_rupees": 10}]},
            "line_items[0].quantity: Input should be greater than 0",
        ),
        (
            {"line_items": [{"description": "x", "quantity": 1, "unit_price_rupees": "10.123"}]},
            "line_items[0].unit_price_rupees: Decimal input should have no more than 2 decimal places",
        ),
        ({"due_in_days": -1}, "due_in_days: Input should be greater than or equal to 0"),
        ({"client_email": "not-an-email"}, "client_email: email must look like name@company.com"),
    ],
)
def test_create_invoice_bad_input(client, db, alice, change, message):
    error, text = call(client, alice, "create_invoice", **(ACME | change))
    assert error
    assert text.startswith("Please fix and try again.")
    assert message in text
    assert db.scalar(select(Invoice)) is None


def test_list_invoices(client, db, alice, bob):
    make_invoice(db, alice, client_name="Acme")
    make_invoice(
        db,
        alice,
        client_name="Zen",
        issue_date=today() - timedelta(days=9),
        due_date=today() - timedelta(days=2),
    )
    make_invoice(db, bob, client_name="Bob's client")
    error, result = call(client, alice, "list_invoices")
    assert not error and result["count"] == 2  # Never Bob's.
    assert {i["client"] for i in result["invoices"]} == {"Acme", "Zen"}
    _, overdue = call(client, alice, "list_invoices", status="overdue")
    assert [i["client"] for i in overdue["invoices"]] == ["Zen"] and overdue["invoices"][0]["overdue"]
    _, by_name = call(client, alice, "list_invoices", client_name="acm")
    assert by_name["count"] == 1
    assert last_log(db).actor == "claude"
    error, text = call(client, alice, "list_invoices", status="unpaid")
    assert error and "status" in text


def test_get_invoice(client, db, alice, bob):
    invoice = make_invoice(db, alice, notes="Bank details inside")
    error, result = call(client, alice, "get_invoice", invoice_number=invoice.number.lower())
    assert not error and result["notes"] == "Bank details inside" and len(result["line_items"]) == 1
    assert (last_log(db).actor, last_log(db).invoice_id) == ("claude", invoice.id)
    # Bob has an invoice with the same number, but cannot see Alice's.
    make_invoice(db, bob, client_name="Other")
    _, bobs = call(client, bob, "get_invoice", invoice_number=invoice.number)
    assert bobs["client"] == "Other"
    error, text = call(client, alice, "get_invoice", invoice_number="HSB-1999-0001")
    assert error and "list_invoices" in text


def test_update_invoice(client, db, alice):
    invoice = make_invoice(db, alice)
    new_due = (today() + timedelta(days=30)).isoformat()
    error, result = call(
        client,
        alice,
        "update_invoice",
        invoice_number=invoice.number,
        line_items=[{"description": "Logo", "quantity": 1.5, "unit_price_rupees": "₹30,000"}],
        due_date=new_due,
        gst_rate=18,
        notes="Revised",
    )
    assert not error
    assert result["total"] == "₹53,100.00" and result["due_date"] == new_due
    assert result["changed"] == [
        "line items",
        "GST to 18%",
        f"due date to {result['changed'][2][12:]}",
        "notes",
    ]
    assert (last_log(db).actor, last_log(db).action) == ("claude", "Edited")


def test_update_invoice_bad_input(client, db, alice):
    invoice = make_invoice(db, alice)
    error, text = call(client, alice, "update_invoice", invoice_number=invoice.number)
    assert error and "Nothing to change" in text
    error, text = call(client, alice, "update_invoice", invoice_number=invoice.number, due_date="next week")
    assert error and "due_date" in text
    past = (today() - timedelta(days=3)).isoformat()
    error, text = call(client, alice, "update_invoice", invoice_number=invoice.number, due_date=past)
    assert error and "before the issue date" in text


def test_update_paid_invoice_is_refused(client, db, alice):
    invoice = make_invoice(db, alice)
    call(client, alice, "mark_invoice_paid", invoice_number=invoice.number)
    error, text = call(client, alice, "update_invoice", invoice_number=invoice.number, notes="x")
    assert error and "paid, so it can no longer be edited" in text


def test_mark_paid_and_cancel(client, db, alice):
    first, second = make_invoice(db, alice), make_invoice(db, alice)
    error, result = call(client, alice, "mark_invoice_paid", invoice_number=first.number)
    assert not error and result["status"] == "paid"
    assert (last_log(db).actor, last_log(db).action) == ("claude", "Marked as paid")
    error, text = call(client, alice, "mark_invoice_paid", invoice_number=first.number)
    assert error and "already paid" in text
    error, result = call(client, alice, "cancel_invoice", invoice_number=second.number)
    assert not error and result["status"] == "cancelled"
    assert last_log(db).action == "Cancelled"
    error, text = call(client, alice, "cancel_invoice", invoice_number=first.number)
    assert error and "cannot be cancelled" in text
    error, text = call(client, alice, "cancel_invoice", invoice_number="nope")
    assert error and "No invoice numbered" in text


def test_get_summary(client, db, alice):
    make_invoice(db, alice)
    error, result = call(client, alice, "get_summary")
    assert not error
    assert result["outstanding"] == "₹45,000.00" and result["outstanding_invoices"] == 1
    assert result["top_clients"] == [
        {"client": "Acme Pvt Ltd", "billed": "₹45,000.00", "outstanding": "₹45,000.00"}
    ]
    assert (last_log(db).actor, last_log(db).invoice_id) == ("claude", None)


def test_update_business_profile(client, db, alice):
    alice.upi_id = ""  # Claude may set the first UPI ID, never replace one (see test_security_design.py)
    db.commit()
    error, result = call(
        client, alice, "update_business_profile", upi_id="alice@ybl", gstin="27aapfu0939f1zv", address="Pune"
    )
    assert not error and result["upi_id"] == "alice@ybl" and result["gstin"] == "27AAPFU0939F1ZV"
    assert result["state"] == "Maharashtra"  # read from the GSTIN
    assert (last_log(db).actor, last_log(db).detail) == ("claude", "upi id, gstin, state code, address")
    db.expire_all()
    assert db.get(User, alice.id).upi_id == "alice@ybl"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"upi_id": "alice"}, "name@bank"),
        ({"gstin": "123"}, "GSTIN must be 15 characters"),
        ({}, "Nothing to change"),
        ({"business_name": ""}, "business_name"),
    ],
)
def test_update_business_profile_bad_input(client, db, alice, arguments, message):
    error, text = call(client, alice, "update_business_profile", **arguments)
    assert error and message in text
    db.expire_all()
    assert db.get(User, alice.id).upi_id == "asha@okhdfcbank"


def test_unknown_tool(client, alice):
    error, text = call(client, alice, "delete_everything")
    assert error and "Unknown tool" in text


def test_regenerated_token_stops_the_old_link(client, db, alice):
    from app import services

    old = alice.mcp_token
    new = services.regenerate_token(db, alice)
    assert rpc(client, old, "tools/list").status_code == 401
    assert rpc(client, new, "tools/list").status_code == 200


def test_tokens_are_hidden_in_access_logs():
    import logging

    from app.main import HideTokens

    record = logging.LogRecord(
        "uvicorn.access", 20, "", 0, '%s - "%s %s"', ("1.2.3.4", "POST", "/mcp/s3cret"), None
    )
    HideTokens().filter(record)
    assert "s3cret" not in record.getMessage() and "/mcp/[hidden]" in record.getMessage()
