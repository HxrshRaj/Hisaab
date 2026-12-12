from decimal import Decimal

import pytest

from app.money import compute_totals, format_inr, line_amount, paise_to_rupees_str, rupees_to_paise


@pytest.mark.parametrize(
    ("paise", "text"),
    [
        (0, "₹0.00"),
        (5, "₹0.05"),
        (99900, "₹999.00"),
        (100000, "₹1,000.00"),
        (12345600, "₹1,23,456.00"),
        (1234567891, "₹1,23,45,678.91"),
        (10000000000, "₹10,00,00,000.00"),
        (-450050, "-₹4,500.50"),
    ],
)
def test_indian_digit_grouping(paise, text):
    assert format_inr(paise) == text


def test_rupee_strings_for_upi_and_forms():
    assert paise_to_rupees_str(5310000) == "53100.00"
    assert paise_to_rupees_str(7) == "0.07"
    assert rupees_to_paise(Decimal("45000.5")) == 4500050


def test_line_amount_rounds_half_up_to_the_paisa():
    assert line_amount(Decimal("1.5"), 33333) == 50000  # 49999.5 paise
    assert line_amount(Decimal("0.333"), 100) == 33  # 33.3 paise
    assert line_amount(Decimal("2"), 150000) == 300000


def test_gst_on_the_example_invoice():
    totals = compute_totals([(Decimal(1), 4500000)], 18)
    assert (totals.subtotal, totals.cgst, totals.sgst, totals.total) == (4500000, 405000, 405000, 5310000)


def test_gst_halves_are_rounded_separately_and_equal():
    # 100 paise at 5%: each 2.5% half is 2.5 paise, which rounds up to 3.
    totals = compute_totals([(Decimal(1), 100)], 5)
    assert (totals.cgst, totals.sgst, totals.gst, totals.total) == (3, 3, 6, 106)
    # 25 paise at 18%: each half is 2.25 paise, which rounds down to 2.
    assert compute_totals([(Decimal(1), 25)], 18).gst == 4


def test_lines_are_rounded_before_they_are_added():
    totals = compute_totals([(Decimal("0.5"), 1), (Decimal("0.5"), 1)], 0)
    assert totals.subtotal == 2  # 0.5 paise rounds up to 1 on each line


def test_no_gst():
    totals = compute_totals([(Decimal(3), 950000)], 0)
    assert (totals.gst, totals.total) == (0, 2850000)


def test_no_floats_creep_in():
    totals = compute_totals([(Decimal("0.1"), 10), (Decimal("0.2"), 10)], 12)
    assert all(isinstance(v, int) for v in (totals.subtotal, totals.cgst, totals.sgst, totals.total))
