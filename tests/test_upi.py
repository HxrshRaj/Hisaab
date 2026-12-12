from app.upi import build_upi_link, qr_svg


def test_upi_link_has_every_field():
    link = build_upi_link("asha@okhdfcbank", "Studio Asha", 5310000, "HSB-2026-0001")
    assert link == "upi://pay?pa=asha%40okhdfcbank&pn=Studio%20Asha&am=53100.00&tn=HSB-2026-0001&cu=INR"


def test_upi_link_encodes_awkward_names():
    link = build_upi_link("a.b@ybl", "Rao & Sons + Co/=?", 105, "HSB-2026-0002")
    assert "pn=Rao%20%26%20Sons%20%2B%20Co%2F%3D%3F&" in link
    assert "am=1.05&" in link
    assert " " not in link and "+" not in link


def test_upi_link_encodes_unicode():
    assert "pn=%E0%A4%B9%E0%A4%BF" in build_upi_link("a@ybl", "हिसाब", 100, "X")


def test_qr_code_is_inline_svg():
    svg = qr_svg("upi://pay?pa=a%40ybl&am=1.00")
    assert svg.startswith("<svg") and "<path" in svg
