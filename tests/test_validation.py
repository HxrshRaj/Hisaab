from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.validation import LineItemIn, ProfileUpdate, friendly_errors


@pytest.mark.parametrize("vpa", ["asha@okhdfcbank", "asha.k-99@ybl", "9876543210@paytm", "a_b@upi"])
def test_valid_upi_ids(vpa):
    assert ProfileUpdate(upi_id=vpa).upi_id == vpa


@pytest.mark.parametrize(
    "vpa", ["asha", "asha@", "@okhdfc", "asha@hdfc.com", "as ha@ybl", "a@b@c", "x@1bank"]
)
def test_invalid_upi_ids(vpa):
    with pytest.raises(ValidationError, match="name@bank"):
        ProfileUpdate(upi_id=vpa)


def test_blank_upi_id_clears_it():
    assert ProfileUpdate(upi_id="  ").upi_id == ""


def test_valid_gstin_is_uppercased():
    assert ProfileUpdate(gstin=" 27aapfu0939f1zv ").gstin == "27AAPFU0939F1ZV"


@pytest.mark.parametrize("gstin", ["29ABCDE1234F1Z", "29ABCDE1234F1X5", "AAABCDE1234F1Z5", "29ABCDE1234F0Z5"])
def test_invalid_gstin(gstin):
    with pytest.raises(ValidationError, match="GSTIN"):
        ProfileUpdate(gstin=gstin)


def test_line_item_accepts_rupee_formatting():
    line = LineItemIn(description="Logo", quantity="1.5", unit_price_rupees="₹45,000.50")
    assert (line.quantity, line.unit_price_rupees) == (Decimal("1.5"), Decimal("45000.50"))


@pytest.mark.parametrize(
    ("field", "value"),
    [("quantity", 0), ("quantity", -1), ("unit_price_rupees", "10.005"), ("unit_price_rupees", -5)],
)
def test_line_item_rejects_bad_numbers(field, value):
    data = {"description": "Logo", "quantity": 1, "unit_price_rupees": 100} | {field: value}
    with pytest.raises(ValidationError):
        LineItemIn(**data)


def test_line_item_rejects_floats_that_are_not_finite():
    with pytest.raises(ValidationError):
        LineItemIn(description="Logo", quantity=1, unit_price_rupees=float("nan"))


def test_friendly_errors_name_the_field():
    with pytest.raises(ValidationError) as error:
        LineItemIn(description="", quantity=0, unit_price_rupees=1)
    text = friendly_errors(error.value)
    assert text.startswith("description: ") and "at least 1" in text
    assert "quantity: Input should be greater than 0 (got 0)" in text
