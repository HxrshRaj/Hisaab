"""GST rules: GSTIN checksum, HSN/SAC, place of supply, CGST+SGST vs IGST, financial years, words."""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app import services
from app.gst import (
    amount_in_words,
    financial_year,
    fy_label,
    gstin_check_character,
    gstin_problem,
    hsn_sac_problem,
    tax_split,
)
from app.money import compute_totals
from app.validation import ClientIn, LineItemIn, ProfileUpdate
from tests.conftest import login, make_invoice

# Published example GSTINs whose check characters are known to be right.
VALID = ["27AAPFU0939F1ZV", "27AAACR5055K1Z7", "33AAACI1681G1ZW"]


@pytest.mark.parametrize("gstin", VALID)
def test_valid_gstins_pass_the_checksum(gstin):
    assert gstin_problem(gstin) is None
    assert gstin_check_character(gstin[:14]) == gstin[14]


@pytest.mark.parametrize(
    ("gstin", "message"),
    [
        ("27AAPFU0939F1ZX", "check character"),  # one character off
        ("27AAPFU0939F1Z", "15 characters"),
        ("27AAPFU0939F1AV", "look like"),  # 14th character must be Z
        ("27aapfu0939f1zv".replace("z", "y"), "look like"),
        ("45AAPFU0939F1ZV", "not an Indian GST state code"),
        ("29ABCDE1234F1Z5", "check character"),  # the old demo GSTIN
    ],
)
def test_bad_gstins_say_what_is_wrong(gstin, message):
    assert message in gstin_problem(gstin.upper() if gstin[:2].isdigit() else gstin)


def test_gstin_typo_is_caught_by_validation():
    with pytest.raises(ValidationError, match="check character"):
        ProfileUpdate(gstin="27AAPFU0939F1ZX")


@pytest.mark.parametrize("code", ["", "9983", "998391", "84713010", "4901"])
def test_valid_hsn_sac(code):
    assert hsn_sac_problem(code) is None


@pytest.mark.parametrize("code", ["12", "12345", "9983911", "ABCD", "99839", "99839100"])
def test_invalid_hsn_sac(code):
    assert hsn_sac_problem(code)


def test_hsn_is_normalised_on_line_items():
    line = LineItemIn(description="Design", quantity=1, unit_price_rupees=1, hsn_sac="9983.91")
    assert line.hsn_sac == "998391"
    with pytest.raises(ValidationError, match="HSN/SAC"):
        LineItemIn(description="Design", quantity=1, unit_price_rupees=1, hsn_sac="12")


@pytest.mark.parametrize(
    ("supplier", "place", "rate", "kind", "label"),
    [
        ("29", "29", 18, "intra", "SGST"),  # Karnataka to Karnataka
        ("29", "27", 18, "inter", "SGST"),  # Karnataka to Maharashtra
        ("29", "96", 18, "inter", "SGST"),  # export
        ("04", "04", 18, "intra", "UTGST"),  # inside Chandigarh, a UT without a legislature
        ("07", "07", 18, "intra", "SGST"),  # Delhi has its own SGST
        ("", "27", 18, "intra", "SGST"),  # supplier state unknown: the old behaviour
        ("29", "", 18, "intra", "SGST"),
        ("29", "27", 0, "none", "SGST"),
    ],
)
def test_tax_split(supplier, place, rate, kind, label):
    split = tax_split(supplier, place, rate)
    assert split.kind == kind and split.state_tax_label == label


def test_igst_is_the_full_rate_and_rounds_half_up():
    # ₹1,000.05 at 18%: IGST 180.009 -> ₹180.01; CGST/SGST 90.0045 each -> ₹90.00 each.
    inter = compute_totals([(Decimal(1), 100005)], 18, inter_state=True)
    intra = compute_totals([(Decimal(1), 100005)], 18)
    assert (inter.igst, inter.cgst, inter.sgst, inter.total) == (18001, 0, 0, 118006)
    assert (intra.cgst, intra.sgst, intra.igst, intra.total) == (9000, 9000, 0, 118005)


@pytest.mark.parametrize(
    ("day", "fy", "label"),
    [
        (date(2026, 3, 31), (2025, 2026), "2025-26"),
        (date(2026, 4, 1), (2026, 2027), "2026-27"),
        (date(2026, 12, 21), (2026, 2027), "2026-27"),
        (date(2099, 4, 1), (2099, 2100), "2099-00"),
    ],
)
def test_financial_year(day, fy, label):
    assert financial_year(day) == fy and fy_label(day) == label


@pytest.mark.parametrize(
    ("paise", "words"),
    [
        (0, "Rupees Zero Only"),
        (100, "Rupees One Only"),
        (5310000, "Rupees Fifty-Three Thousand One Hundred Only"),
        (5310050, "Rupees Fifty-Three Thousand One Hundred and Fifty Paise Only"),
        (10000000, "Rupees One Lakh Only"),
        (
            123456789,
            "Rupees Twelve Lakh Thirty-Four Thousand Five Hundred Sixty-Seven and Eighty-Nine Paise Only",
        ),
        (
            12345678901,
            "Rupees Twelve Crore Thirty-Four Lakh Fifty-Six Thousand Seven Hundred Eighty-Nine"
            " and One Paise Only",
        ),
        (1000000000000, "Rupees One Thousand Crore Only"),
    ],
)
def test_amount_in_words(paise, words):
    assert amount_in_words(paise) == words


def test_inter_state_invoice_charges_igst(db, alice):
    alice.gstin, alice.state_code = "29ABCDE1234F1ZW", "29"  # Karnataka
    db.commit()
    invoice = make_invoice(db, alice, client_gstin="27AAPFU0939F1ZV", gst_rate=18)  # Maharashtra client
    assert (invoice.supplier_state, invoice.place_of_supply, invoice.tax_kind) == ("29", "27", "inter")
    assert (invoice.totals.igst, invoice.totals.cgst, invoice.totals.total) == (810000, 0, 5310000)
    assert invoice.client.state_code == "27"


def test_same_state_invoice_splits_cgst_and_sgst(db, alice):
    alice.gstin = "27AAACR5055K1Z7"
    db.commit()
    invoice = make_invoice(db, alice, client_gstin="27AAPFU0939F1ZV", gst_rate=18)
    assert invoice.tax_kind == "intra" and (invoice.totals.cgst, invoice.totals.sgst) == (405000, 405000)


def test_export_and_place_of_supply_override(db, alice):
    alice.state_code = "29"
    db.commit()
    export = make_invoice(db, alice, client_state="96", gst_rate=18)
    assert export.tax_kind == "inter" and export.place_of_supply == "96"
    local = make_invoice(db, alice, client_name="Other", client_state="27", place_of_supply="29", gst_rate=18)
    assert local.tax_kind == "intra" and local.place_of_supply == "29"


def test_changing_the_client_state_switches_the_tax(db, alice):
    alice.state_code = "29"
    db.commit()
    invoice = make_invoice(db, alice, gst_rate=18)
    assert invoice.tax_kind == "intra"
    services.update_invoice(db, alice, invoice, "human", place_of_supply="33")
    assert invoice.tax_kind == "inter" and invoice.totals.igst == 810000


def test_old_invoices_keep_their_tax(db, alice):
    """Invoices from before Hisaab knew about states stay CGST + SGST, as they were issued."""
    invoice = make_invoice(db, alice, gst_rate=18)
    assert (invoice.supplier_state, invoice.tax_kind) == ("", "intra")
    assert invoice.totals.total == 5310000


def test_gst_warnings(db, alice):
    invoice = make_invoice(db, alice, gst_rate=18)
    warnings = services.gst_warnings(alice, invoice)
    assert any("no GSTIN" in w for w in warnings)
    alice.gstin = "27AAACR5055K1Z7"
    db.commit()
    assert any("HSN/SAC" in w for w in services.gst_warnings(alice, invoice))


def test_state_names_are_accepted():
    assert ClientIn(name="X", state_code="Tamil Nadu").state_code == "33"
    assert ClientIn(name="X", state_code="7").state_code == "07"
    assert ClientIn(name="X", state_code="outside India").state_code == "96"
    with pytest.raises(ValidationError, match="state"):
        ClientIn(name="X", state_code="Atlantis")


def test_profile_state_must_match_gstin():
    with pytest.raises(ValidationError, match="must match the GSTIN"):
        ProfileUpdate(gstin="27AAPFU0939F1ZV", state_code="29")
    assert ProfileUpdate(gstin="27AAPFU0939F1ZV").state_code == "27"


def test_public_page_and_pdf_show_gst_details(client, db, alice):
    alice.gstin = "29ABCDE1234F1ZW"
    db.commit()
    line = LineItemIn(description="Logo", quantity=1, unit_price_rupees=45000, hsn_sac="998391")
    invoice = make_invoice(db, alice, client_gstin="27AAPFU0939F1ZV", gst_rate=18, line_items=[line])
    page = client.get(f"/i/{invoice.slug}").text
    assert "IGST 18%" in page and "998391" in page and "Maharashtra (27)" in page
    assert "Rupees Fifty-Three Thousand One Hundred Only" in page and "Tax Invoice" in page
    pdf = client.get(f"/i/{invoice.slug}/pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF-") and len(pdf.content) > 2000
    assert f'filename="{invoice.number}.pdf"' in pdf.headers["content-disposition"]
    login(client, alice)
    assert client.get(f"/invoices/{invoice.id}/pdf").status_code == 200


def test_editor_saves_hsn_and_place_of_supply(client, db, alice):
    alice.state_code = "29"
    db.commit()
    login(client, alice)
    data = {
        "client_name": "Acme",
        "client_state": "Maharashtra",
        "place_of_supply": "",
        "gst_rate": "18",
        "due_date": "2099-01-01",
        "description": ["Logo"],
        "hsn_sac": ["998391"],
        "quantity": ["1"],
        "unit_price": ["1000"],
    }
    response = client.post("/invoices/new", data=data)
    assert response.status_code == 200, response.text
    invoice = services.all_invoices(db, alice)[0]
    assert invoice.items[0].hsn_sac == "998391" and invoice.tax_kind == "inter"
