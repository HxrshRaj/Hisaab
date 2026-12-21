"""Money is always an integer number of paise. Floats never touch an amount."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

GST_RATES = (0, 5, 12, 18, 28)


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def rupees_to_paise(rupees: Decimal) -> int:
    return _round(rupees * 100)


def paise_to_rupees_str(paise: int) -> str:
    """Plain decimal rupees, as UPI links and form inputs expect: 4500050 -> '45000.50'."""
    sign = "-" if paise < 0 else ""
    return f"{sign}{abs(paise) // 100}.{abs(paise) % 100:02d}"


def line_amount(quantity: Decimal, unit_price_paise: int) -> int:
    return _round(quantity * unit_price_paise)


def format_inr(paise: int) -> str:
    """Indian digit grouping: 12345600 -> '₹1,23,456.00'."""
    sign, number = ("-", -paise) if paise < 0 else ("", paise)
    rupees, rest = str(number // 100), number % 100
    head, tail = rupees[:-3], rupees[-3:]
    groups = [tail]
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{sign}₹{','.join(groups)}.{rest:02d}"


@dataclass(frozen=True)
class Totals:
    subtotal: int
    cgst: int
    sgst: int
    igst: int = 0

    @property
    def gst(self) -> int:
        return self.cgst + self.sgst + self.igst

    @property
    def total(self) -> int:
        return self.subtotal + self.gst


def compute_totals(lines: Iterable[tuple[Decimal, int]], gst_rate: int, inter_state: bool = False) -> Totals:
    """Each line is rounded to the paisa, then the tax is rounded on the subtotal.

    Inside one state, CGST and SGST are separate taxes at half the rate each, so they are
    rounded separately and always come out equal. Across states (or for exports) the
    whole rate is charged as IGST.
    """
    subtotal = sum(line_amount(quantity, price) for quantity, price in lines)
    if inter_state:
        return Totals(subtotal=subtotal, cgst=0, sgst=0, igst=_round(Decimal(subtotal) * gst_rate / 100))
    half = _round(Decimal(subtotal) * gst_rate / 200)
    return Totals(subtotal=subtotal, cgst=half, sgst=half)
