"""UPI deep links and the matching QR code, generated locally."""

from urllib.parse import quote

import qrcode
from qrcode.image.svg import SvgPathImage

from app.money import paise_to_rupees_str


def build_upi_link(vpa: str, payee_name: str, amount_paise: int, note: str) -> str:
    params = {
        "pa": vpa,
        "pn": payee_name,
        "am": paise_to_rupees_str(amount_paise),
        "tn": note,
        "cu": "INR",
    }
    # quote(), not urlencode(): UPI apps read '+' literally, so spaces must be %20.
    return "upi://pay?" + "&".join(f"{key}={quote(value, safe='')}" for key, value in params.items())


def qr_svg(data: str) -> str:
    """An inline <svg> element for the given text."""
    image = qrcode.make(data, image_factory=SvgPathImage, box_size=10, border=2)
    return image.to_string(encoding="unicode")
