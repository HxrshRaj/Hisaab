"""Idempotent create_invoice, the address-book, recurring and reminder tools, and MCP input checks."""

from datetime import timedelta

from sqlalchemy import func, select

from app.clock import today
from app.models import Invoice, RecurringInvoice
from tests.conftest import make_invoice
from tests.test_mcp import ACME, call, rpc


def count(db) -> int:
    db.expire_all()
    return db.scalar(select(func.count(Invoice.id)))


def test_retry_with_the_same_idempotency_key_returns_the_first_invoice(client, db, alice):
    error, first = call(client, alice, "create_invoice", **ACME, idempotency_key="inv-acme-nov-1")
    assert not error and first["duplicate"] is False
    error, again = call(client, alice, "create_invoice", **ACME, idempotency_key="inv-acme-nov-1")
    assert not error and again["duplicate"] is True and again["invoice_number"] == first["invoice_number"]
    assert count(db) == 1
    error, other = call(client, alice, "create_invoice", **ACME, idempotency_key="inv-acme-nov-2")
    assert other["invoice_number"] != first["invoice_number"] and count(db) == 2


def test_idempotency_keys_are_per_user(client, db, alice, bob):
    call(client, alice, "create_invoice", **ACME, idempotency_key="shared-key-1")
    error, result = call(client, bob, "create_invoice", **ACME, idempotency_key="shared-key-1")
    assert not error and result["duplicate"] is False and count(db) == 2


def test_an_identical_retry_without_a_key_is_caught(client, db, alice):
    call(client, alice, "create_invoice", **ACME)
    error, again = call(client, alice, "create_invoice", **ACME)
    assert not error and again["duplicate"] is True and count(db) == 1
    # A different amount is a different invoice.
    changed = ACME | {"line_items": [{"description": "Extra", "quantity": 1, "unit_price_rupees": 100}]}
    call(client, alice, "create_invoice", **changed)
    assert count(db) == 2


def test_bad_idempotency_key_is_refused(client, alice):
    error, text = call(client, alice, "create_invoice", **ACME, idempotency_key="no spaces allowed")
    assert error and "idempotency_key" in text
    error, text = call(client, alice, "create_invoice", **ACME, idempotency_key="short")
    assert error and "idempotency_key" in text


def test_create_invoice_with_client_gstin_charges_igst(client, db, alice):
    call(client, alice, "update_business_profile", gstin="29ABCDE1234F1ZW")
    items = [{"description": "Logo", "quantity": 1, "unit_price_rupees": 45000, "hsn_sac": "998391"}]
    error, result = call(
        client, alice, "create_invoice", **(ACME | {"line_items": items}), client_gstin="27AAPFU0939F1ZV"
    )
    assert not error
    assert (result["tax_type"], result["igst"], result["total"]) == ("IGST", "₹8,100.00", "₹53,100.00")
    assert result["place_of_supply"] == "Maharashtra"
    assert result["line_items"][0]["hsn_sac"] == "998391"
    assert result["amount_in_words"] == "Rupees Fifty-Three Thousand One Hundred Only"
    assert result["pdf_link"].endswith("/pdf")
    assert "warnings" not in result


def test_create_invoice_warns_about_gst_without_gstin(client, alice):
    error, result = call(client, alice, "create_invoice", **ACME)
    assert any("no GSTIN" in w for w in result["warnings"])


def test_bad_client_gstin_is_explained(client, alice):
    error, text = call(client, alice, "create_invoice", **ACME, client_gstin="27AAPFU0939F1ZX")
    assert error and "check character" in text


def test_state_name_sets_igst(client, alice):
    call(client, alice, "update_business_profile", state="Karnataka")
    error, result = call(client, alice, "create_invoice", **ACME, client_state="Tamil Nadu")
    assert not error and result["tax_type"] == "IGST"


def test_address_book_tools(client, db, alice):
    error, result = call(
        client, alice, "save_client", name="Nila Skincare", email="hi@nila.in", state="Kerala"
    )
    assert not error and result["created"] and result["state"] == "Kerala"
    error, result = call(client, alice, "save_client", name="nila skincare", gstin="33AAACI1681G1ZW")
    assert not error and not result["created"] and result["email"] == "hi@nila.in"
    assert result["state"] == "Tamil Nadu"  # the GSTIN wins
    error, result = call(client, alice, "list_clients")
    assert result["count"] == 1 and result["clients"][0]["gstin"] == "33AAACI1681G1ZW"


def test_create_recurring_invoice_tool(client, db, alice):
    error, result = call(
        client,
        alice,
        "create_recurring_invoice",
        client_name="Kettle & Clove",
        line_items=[{"description": "Retainer", "quantity": 1, "unit_price_rupees": 15000}],
        frequency="monthly",
        start_date=today().isoformat(),
        gst_rate=18,
    )
    assert not error and result["amount_each_time"] == "₹17,700.00"
    assert len(result["issued_now"]) == 1  # starts today, so the first one is issued now
    assert result["next_issue_date"] > today().isoformat()
    error, text = call(
        client,
        alice,
        "create_recurring_invoice",
        client_name="X",
        line_items=[{"description": "Y", "quantity": 1, "unit_price_rupees": 1}],
        frequency="daily",
        start_date=today().isoformat(),
    )
    assert error and "frequency" in text
    error, text = call(
        client,
        alice,
        "create_recurring_invoice",
        client_name="X",
        line_items=[{"description": "Y", "quantity": 1, "unit_price_rupees": 1}],
        frequency="weekly",
        start_date=(today() - timedelta(days=3)).isoformat(),
    )
    assert error and "past" in text
    assert db.scalar(select(func.count(RecurringInvoice.id))) == 1


def test_send_payment_reminder_tool(client, db, alice, outbox):
    make_invoice(db, alice, client_email="ap@acme.example")
    number = db.scalar(select(Invoice.number))
    error, result = call(client, alice, "send_payment_reminder", invoice_number=number)
    assert not error and result["sent_to"] == "ap@acme.example" and len(outbox.sent) == 1
    error, text = call(client, alice, "send_payment_reminder", invoice_number=number)
    assert error and "already went out today" in text


def test_reminder_tool_without_email_provider(client, db, alice):
    make_invoice(db, alice, client_email="ap@acme.example")
    error, text = call(
        client, alice, "send_payment_reminder", invoice_number=db.scalar(select(Invoice.number))
    )
    assert error and "Email isn't set up" in text


def test_tool_descriptions_and_annotations(client, alice):
    tools = {t["name"]: t for t in rpc(client, alice.mcp_token, "tools/list").json()["result"]["tools"]}
    for name, tool in tools.items():
        assert len(tool["description"]) > 30, name
        assert "annotations" in tool and "readOnlyHint" in tool["annotations"], name
    assert tools["send_payment_reminder"]["annotations"]["destructiveHint"] is True
    assert tools["list_clients"]["annotations"]["readOnlyHint"] is True
    schema = tools["create_invoice"]["inputSchema"]["properties"]
    assert "idempotency_key" in schema and "client_gstin" in schema


def test_mcp_is_rate_limited(client, alice):
    from app.ratelimit import limiter

    limiter.limits["mcp"] = (3, 60)
    try:
        codes = [rpc(client, alice.mcp_token, "tools/list").status_code for _ in range(4)]
    finally:
        limiter.limits["mcp"] = (120, 60)
    assert codes == [200, 200, 200, 429]


def test_revoked_link_stops_working(client, db, alice):
    from app import services

    token_row = services.connector_tokens(db, alice)[0]
    services.revoke_connector_token(db, alice, token_row.id)
    assert rpc(client, alice.mcp_token, "tools/list").status_code == 401
