"""Indian GST rules: GSTIN checksums, state codes, place of supply, HSN/SAC codes, amounts in words.

Sources for the rules (all public): the CBIC GSTIN format (2-digit state code, 10-character
PAN, entity number, 'Z', check character), the GST state code list used on the GST portal,
and sections 7-8 of the IGST Act (intra-state supply -> CGST + SGST/UTGST, inter-state or
export -> IGST).
"""

import re
from dataclasses import dataclass
from datetime import date

_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_SHAPE = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]")

STATES: dict[str, str] = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "25": "Daman and Diu (old code)",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "28": "Andhra Pradesh (old code)",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    "97": "Other Territory",
}
# Not a state: used as the place of supply when the client is outside India.
EXPORT = "96"
PLACES_OF_SUPPLY = STATES | {EXPORT: "Outside India (export)"}

# Union territories without a legislature charge UTGST in place of SGST.
UTGST_CODES = frozenset({"04", "25", "26", "31", "35", "38", "97"})


def gstin_check_character(first_14: str) -> str:
    """The 15th character of a GSTIN, computed from the first 14 (a base-36 Luhn variant)."""
    total = 0
    for position, char in enumerate(first_14):
        product = _ALPHABET.index(char) * (2 if position % 2 else 1)
        total += product // 36 + product % 36
    return _ALPHABET[(36 - total % 36) % 36]


def gstin_problem(gstin: str) -> str | None:
    """None if the GSTIN is valid, otherwise a sentence saying what is wrong with it."""
    if len(gstin) != 15:
        return f"GSTIN must be 15 characters (got {len(gstin)})"
    if not GSTIN_SHAPE.fullmatch(gstin):
        return "GSTIN must look like 29ABCDE1234F1Z5: state code, PAN, entity number, Z, check character"
    if gstin[:2] not in STATES:
        return f"GSTIN starts with {gstin[:2]}, which is not an Indian GST state code"
    expected = gstin_check_character(gstin[:14])
    if gstin[14] != expected:
        return "GSTIN check character does not match. Check it for a typo"
    return None


def state_of_gstin(gstin: str) -> str:
    return gstin[:2] if gstin and gstin[:2] in STATES else ""


def state_name(code: str) -> str:
    return PLACES_OF_SUPPLY.get(code, "")


# HSN codes classify goods (4, 6 or 8 digits). SAC codes classify services and start with 99:
# 6 digits in full, or the 4-digit heading, which invoices of smaller businesses may show.
HSN_SAC_RE = re.compile(r"[0-9]{4}|[0-9]{6}|[0-9]{8}")


def hsn_sac_problem(code: str) -> str | None:
    if not code:
        return None
    if not HSN_SAC_RE.fullmatch(code):
        return "HSN/SAC code must be 4, 6 or 8 digits, for example 998391 for design services"
    if code.startswith("99") and len(code) == 8:
        return "SAC codes for services are 4 or 6 digits, for example 998391"
    return None


@dataclass(frozen=True)
class TaxSplit:
    """How GST is charged on one invoice."""

    kind: str  # "intra" (CGST + SGST/UTGST), "inter" (IGST) or "none" (no GST charged)
    supplier_state: str
    place_of_supply: str

    @property
    def state_tax_label(self) -> str:
        return "UTGST" if self.place_of_supply in UTGST_CODES else "SGST"


def tax_split(supplier_state: str, place_of_supply: str, gst_rate: int) -> TaxSplit:
    """Pick CGST + SGST for a supply inside one state, IGST across states or for exports.

    When either side's state is unknown the invoice is treated as intra-state, which is
    what Hisaab did before it knew about states, so old invoices keep their totals.
    """
    if gst_rate == 0:
        return TaxSplit("none", supplier_state, place_of_supply)
    if place_of_supply == EXPORT:
        return TaxSplit("inter", supplier_state, place_of_supply)
    if supplier_state and place_of_supply and supplier_state != place_of_supply:
        return TaxSplit("inter", supplier_state, place_of_supply)
    return TaxSplit("intra", supplier_state, place_of_supply)


# --- Financial years and invoice numbers -------------------------------------


def financial_year(day: date) -> tuple[int, int]:
    """India's financial year runs 1 April to 31 March: 15 Dec 2026 -> (2026, 2027)."""
    start = day.year if day.month >= 4 else day.year - 1
    return start, start + 1


def fy_label(day: date) -> str:
    start, end = financial_year(day)
    return f"{start}-{end % 100:02d}"


def number_prefix(day: date) -> str:
    """HSB-2026-27-: unique within the financial year, 16 characters with the serial, as GST allows."""
    return f"HSB-{fy_label(day)}-"


# --- Amount in words (Indian system: thousand, lakh, crore) ------------------

_ONES = (
    "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen "
    "Fifteen Sixteen Seventeen Eighteen Nineteen"
).split()
_TENS = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()


def _below_hundred(n: int) -> str:
    if n < 20:
        return _ONES[n]
    tens, ones = divmod(n, 10)
    return _TENS[tens] + (f"-{_ONES[ones]}" if ones else "")


def _below_thousand(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    parts = []
    if hundreds:
        parts.append(f"{_ONES[hundreds]} Hundred")
    if rest:
        parts.append(_below_hundred(rest))
    return " ".join(parts)


def number_in_words(n: int) -> str:
    if n == 0:
        return "Zero"
    parts = []
    crores, n = divmod(n, 10_000_000)
    if crores:
        parts.append(f"{number_in_words(crores)} Crore")
    lakhs, n = divmod(n, 100_000)
    if lakhs:
        parts.append(f"{_below_hundred(lakhs)} Lakh")
    thousands, n = divmod(n, 1000)
    if thousands:
        parts.append(f"{_below_hundred(thousands)} Thousand")
    if n:
        parts.append(_below_thousand(n))
    return " ".join(parts)


def amount_in_words(paise: int) -> str:
    """5310050 -> 'Rupees Fifty-Three Thousand One Hundred and Fifty Paise Only'."""
    if paise < 0:
        raise ValueError("amount cannot be negative")
    rupees, rest = divmod(paise, 100)
    words = f"Rupees {number_in_words(rupees)}"
    if rest:
        words += f" and {_below_hundred(rest)} Paise"
    return words + " Only"
