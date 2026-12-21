"""Invoice PDFs, drawn with fpdf2 (pure Python) and the bundled DejaVu Sans font, which has the ₹ sign."""

from pathlib import Path

from fpdf import FPDF

from app.clock import format_date
from app.gst import amount_in_words, state_name
from app.models import Invoice, User
from app.money import format_inr

FONTS = Path(__file__).parent / "fonts"
INK = (28, 31, 36)
MUTED = (100, 106, 115)
RULE = (220, 223, 228)


def _qty(value) -> str:
    return f"{value.normalize():f}"


def _half(rate: int) -> str:
    return f"{rate / 2:g}"


def invoice_pdf(invoice: Invoice, business: User) -> bytes:
    pdf = FPDF(format="A4", unit="mm")
    pdf.set_auto_page_break(True, margin=18)
    pdf.set_margins(16, 16, 16)
    pdf.add_font("DejaVu", "", FONTS / "DejaVuSans.ttf")
    pdf.add_font("DejaVu", "B", FONTS / "DejaVuSans-Bold.ttf")
    pdf.set_title(f"Invoice {invoice.number}")
    pdf.set_author(business.business_name)
    pdf.set_creator("Hisaab")
    pdf.add_page()
    width = pdf.epw
    totals = invoice.totals
    tax = invoice.tax

    def text(size: float, bold: bool = False, color=INK):
        pdf.set_font("DejaVu", "B" if bold else "", size)
        pdf.set_text_color(*color)

    # Title row
    heading = "Tax Invoice" if business.gstin and invoice.gst_rate else "Invoice"
    text(18, True)
    pdf.cell(width / 2, 9, business.business_name)
    text(16, True, MUTED)
    pdf.cell(width / 2, 9, heading, align="R", new_x="LMARGIN", new_y="NEXT")

    # Supplier block (left) and invoice facts (right)
    top = pdf.get_y() + 1
    text(9, color=MUTED)
    supplier = [*business.address.splitlines()]
    if business.gstin:
        supplier.append(f"GSTIN {business.gstin}")
    if invoice.supplier_state:
        supplier.append(f"State: {state_name(invoice.supplier_state)} ({invoice.supplier_state})")
    pdf.set_xy(16, top)
    pdf.multi_cell(width * 0.55, 4.6, "\n".join(supplier) or " ")
    left_bottom = pdf.get_y()

    facts = [
        ("Invoice no.", invoice.number),
        ("Invoice date", format_date(invoice.issue_date)),
        ("Due date", format_date(invoice.due_date)),
    ]
    if invoice.place_of_supply:
        facts.append(
            ("Place of supply", f"{state_name(invoice.place_of_supply)} ({invoice.place_of_supply})")
        )
    y = top
    for label, value in facts:
        pdf.set_xy(16 + width * 0.55, y)
        text(8.5, color=MUTED)
        pdf.cell(width * 0.18, 4.6, label)
        text(9, True)
        pdf.cell(width * 0.27, 4.6, value, align="R")
        y += 4.8
    pdf.set_y(max(left_bottom, y) + 5)

    # Bill to
    text(8.5, True, MUTED)
    pdf.cell(0, 5, "BILLED TO", new_x="LMARGIN", new_y="NEXT")
    text(10.5, True)
    pdf.cell(0, 5.5, invoice.client.name, new_x="LMARGIN", new_y="NEXT")
    client_lines = [*invoice.client.address.splitlines()]
    if invoice.client.gstin:
        client_lines.append(f"GSTIN {invoice.client.gstin}")
    if client_lines:
        text(9, color=MUTED)
        pdf.multi_cell(width * 0.6, 4.6, "\n".join(client_lines))
    pdf.ln(4)

    # Line items
    has_hsn = any(item.hsn_sac for item in invoice.items)
    cols = [("#", 0.06, "L"), ("Description", 0.44 if has_hsn else 0.56, "L")]
    if has_hsn:
        cols.append(("HSN/SAC", 0.12, "L"))
    cols += [("Qty", 0.1, "R"), ("Rate", 0.14, "R"), ("Amount", 0.14, "R")]
    text(8.5, True, MUTED)
    for label, share, align in cols:
        pdf.cell(width * share, 7, label, align=align)
    pdf.ln(7)
    pdf.set_draw_color(*RULE)
    pdf.line(16, pdf.get_y(), 16 + width, pdf.get_y())
    for number, item in enumerate(invoice.items, 1):
        values = [str(number), item.description]
        if has_hsn:
            values.append(item.hsn_sac)
        values += [_qty(item.quantity), format_inr(item.unit_price_paise), format_inr(item.amount_paise)]
        text(9.5)
        start_y = pdf.get_y() + 1.5
        heights = []
        x = 16
        for (_, share, align), value in zip(cols, values, strict=True):
            pdf.set_xy(x, start_y)
            pdf.multi_cell(width * share, 5, value, align=align)
            heights.append(pdf.get_y())
            x += width * share
        pdf.set_y(max(heights) + 1.5)
        pdf.line(16, pdf.get_y(), 16 + width, pdf.get_y())

    # Totals
    pdf.ln(3)
    rows = [("Taxable value" if invoice.gst_rate else "Subtotal", format_inr(totals.subtotal))]
    if tax.kind == "inter":
        rows.append((f"IGST {invoice.gst_rate}%", format_inr(totals.igst)))
    elif tax.kind == "intra":
        rows.append((f"CGST {_half(invoice.gst_rate)}%", format_inr(totals.cgst)))
        rows.append((f"{tax.state_tax_label} {_half(invoice.gst_rate)}%", format_inr(totals.sgst)))
    for label, value in rows:
        pdf.set_x(16 + width * 0.55)
        text(9.5, color=MUTED)
        pdf.cell(width * 0.25, 6, label)
        text(9.5)
        pdf.cell(width * 0.2, 6, value, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(16 + width * 0.55)
    text(11.5, True)
    pdf.cell(width * 0.25, 8, "Total")
    pdf.cell(width * 0.2, 8, format_inr(totals.total), align="R", new_x="LMARGIN", new_y="NEXT")
    text(8.5, color=MUTED)
    pdf.multi_cell(0, 4.6, f"Amount in words: {amount_in_words(totals.total)}", new_x="LMARGIN", new_y="NEXT")
    if invoice.place_of_supply == "96" and invoice.gst_rate:
        pdf.multi_cell(
            0, 4.6, "Export of services: IGST charged as shown (or supply under LUT if zero-rated)."
        )

    if invoice.notes:
        pdf.ln(4)
        text(8.5, True, MUTED)
        pdf.cell(0, 5, "NOTES", new_x="LMARGIN", new_y="NEXT")
        text(9.5)
        pdf.multi_cell(0, 5, invoice.notes)

    if business.upi_id and invoice.status in ("sent", "draft"):
        pdf.ln(4)
        text(9.5)
        pdf.multi_cell(0, 5, f"Pay by UPI to {business.upi_id}, quoting {invoice.number}.")

    if invoice.status in ("paid", "cancelled"):
        pdf.ln(4)
        text(12, True, (21, 128, 61) if invoice.status == "paid" else (185, 28, 28))
        pdf.cell(0, 6, invoice.status.upper())

    return bytes(pdf.output())
