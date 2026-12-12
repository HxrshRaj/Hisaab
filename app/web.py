"""The pages people see."""

import hashlib
from datetime import timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app import services
from app.auth import authenticate, current_user, optional_user, safe_next
from app.clock import format_date, format_datetime, today
from app.config import DEMO_EMAIL, DEMO_PASSWORD, PUBLIC_BASE_URL
from app.db import get_db
from app.models import Invoice, User
from app.money import GST_RATES, format_inr, paise_to_rupees_str
from app.upi import build_upi_link, qr_svg
from app.validation import HisaabError, InvoiceForm, ProfileUpdate

router = APIRouter()
templates = Jinja2Templates(Path(__file__).parent / "templates")

STATUS_LABELS = {
    "draft": "Draft",
    "sent": "Sent",
    "client_marked_paid": "Confirm payment",
    "paid": "Paid",
    "cancelled": "Cancelled",
    "overdue": "Overdue",
}
ACTORS = {"claude": "Claude", "human": "you", "client": "the client"}


def display_status(invoice: Invoice) -> str:
    return "overdue" if invoice.status == "sent" and invoice.is_overdue else invoice.status


templates.env.filters.update(
    inr=format_inr,
    rupees=paise_to_rupees_str,
    date=format_date,
    datetime=format_datetime,
    qty=lambda value: f"{value.normalize():f}",
)
STATIC = Path(__file__).parent / "static"
# Changes whenever the CSS or JS changes, so browsers never keep a stale copy.
ASSET_VERSION = hashlib.sha256(b"".join(f.read_bytes() for f in sorted(STATIC.iterdir()))).hexdigest()[:10]

templates.env.globals.update(
    asset_version=ASSET_VERSION,
    status_labels=STATUS_LABELS,
    actors=ACTORS,
    display_status=display_status,
    gst_rates=GST_RATES,
)

Db = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
MaybeUser = Annotated[User | None, Depends(optional_user)]


def render(request: Request, name: str, context: dict | None = None, status: int = 200) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context or {}, status_code=status)


def go(path: str) -> RedirectResponse:
    return RedirectResponse(path, 303)


def flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session["flash"] = {"message": message, "kind": kind}


def public_url(invoice: Invoice) -> str:
    return f"{PUBLIC_BASE_URL}/i/{invoice.slug}"


# --- Landing and login -------------------------------------------------------


@router.get("/")
def landing(request: Request, user: MaybeUser):
    context = {"user": user, "demo_email": DEMO_EMAIL, "demo_password": DEMO_PASSWORD}
    return render(request, "landing.html", context)


@router.get("/login")
def login_page(request: Request, next: str = "/dashboard", demo: bool = False):
    context = {
        "next": next,
        "email": DEMO_EMAIL if demo else "",
        "password": DEMO_PASSWORD if demo else "",
        "demo_email": DEMO_EMAIL,
        "demo_password": DEMO_PASSWORD,
    }
    return render(request, "login.html", context)


@router.post("/login")
def login(
    request: Request,
    db: Db,
    email: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "/dashboard",
):
    user = authenticate(db, email, password)
    if user is None:
        context = {
            "next": next,
            "email": email,
            "error": "That email and password don't match. Check both and try again.",
            "demo_email": DEMO_EMAIL,
            "demo_password": DEMO_PASSWORD,
        }
        return render(request, "login.html", context, 401)
    request.session.clear()
    request.session["user_id"] = user.id
    return go(safe_next(next))


@router.api_route("/logout", methods=["GET", "POST"])
def logout(request: Request):
    request.session.clear()
    return go("/")


# --- Dashboard ---------------------------------------------------------------


@router.get("/dashboard")
def dashboard(request: Request, db: Db, user: CurrentUser, status: str = "", q: str = ""):
    invoices = services.all_invoices(db, user)
    status = status if status in STATUS_LABELS else ""
    context = {
        "user": user,
        "summary": services.summarise(invoices),
        "invoices": services.filter_invoices(invoices, status, q),
        "has_invoices": bool(invoices),
        "status": status,
        "q": q,
        "activity": services.recent_activity(db, user),
        "numbers": {invoice.id: invoice.number for invoice in invoices},
    }
    return render(request, "dashboard.html", context)


# --- Invoice editor ----------------------------------------------------------


def own_invoice(invoice_id: int, db: Db, user: CurrentUser) -> Invoice:
    invoice = services.invoice_by_id(db, user, invoice_id)
    if invoice is None:
        raise HTTPException(404)
    return invoice


OwnInvoice = Annotated[Invoice, Depends(own_invoice)]


class SubmittedInvoice:
    """The editor's raw form fields, kept as typed so a rejected form can be shown again."""

    def __init__(
        self,
        client_name: Annotated[str, Form()] = "",
        client_email: Annotated[str, Form()] = "",
        client_gstin: Annotated[str, Form()] = "",
        client_address: Annotated[str, Form()] = "",
        gst_rate: Annotated[str, Form()] = "0",
        due_date: Annotated[str, Form()] = "",
        notes: Annotated[str, Form()] = "",
        version: Annotated[str, Form()] = "",
        description: Annotated[list[str] | None, Form()] = None,
        quantity: Annotated[list[str] | None, Form()] = None,
        unit_price: Annotated[list[str] | None, Form()] = None,
    ):
        self.version = version
        rows = zip(description or [], quantity or [], unit_price or [], strict=False)
        self.fields = {
            "client_name": client_name,
            "client_email": client_email,
            "client_gstin": client_gstin,
            "client_address": client_address.replace("\r\n", "\n"),
            "gst_rate": int(gst_rate) if gst_rate.isdecimal() else gst_rate,
            "due_date": due_date,
            "notes": notes.replace("\r\n", "\n"),
            "line_items": [
                {"description": d, "quantity": n, "unit_price_rupees": p}
                for d, n, p in rows
                if d.strip() or p.strip()
            ],
        }

    def validate(self) -> dict:
        try:
            form = InvoiceForm.model_validate(self.fields)
        except ValidationError as error:
            raise HisaabError(form_errors(error)) from error
        return {name: getattr(form, name) for name in InvoiceForm.model_fields}


FIELD_NAMES = {
    "client_name": "Client name",
    "client_email": "Client email",
    "client_gstin": "Client GSTIN",
    "client_address": "Client address",
    "line_items": "Line items",
    "gst_rate": "GST",
    "due_date": "Due date",
    "notes": "Notes",
    "business_name": "Business name",
    "upi_id": "UPI ID",
    "gstin": "GSTIN",
    "address": "Address",
    "description": "description",
    "quantity": "quantity",
    "unit_price_rupees": "price",
}


def form_errors(error: ValidationError) -> str:
    """Like friendly_errors, but in the words used on the page."""
    sentences = []
    for item in error.errors():
        loc = item["loc"]
        message = item["msg"].removeprefix("Value error, ")
        if len(loc) == 3:
            label = f"Line {loc[1] + 1} {FIELD_NAMES.get(str(loc[2]), loc[2])}"
        else:
            label = FIELD_NAMES.get(str(loc[0]), str(loc[0])) if loc else ""
        if loc == ("line_items",):
            message = "add at least one item"
        sentences.append(f"{label}: {message}.")
    return " ".join(sentences)


def fields_of(invoice: Invoice) -> dict:
    return {
        "client_name": invoice.client.name,
        "client_email": invoice.client.email,
        "client_gstin": invoice.client.gstin,
        "client_address": invoice.client.address,
        "gst_rate": invoice.gst_rate,
        "due_date": invoice.due_date.isoformat(),
        "notes": invoice.notes,
        "line_items": [
            {
                "description": item.description,
                "quantity": f"{item.quantity.normalize():f}",
                "unit_price_rupees": paise_to_rupees_str(item.unit_price_paise),
            }
            for item in invoice.items
        ],
    }


def show_editor(
    request: Request, db: Session, user: User, invoice: Invoice | None, fields: dict, error: str = ""
) -> HTMLResponse:
    clients = [
        {"name": c.name, "email": c.email, "gstin": c.gstin, "address": c.address}
        for c in services.clients_of(db, user)
    ]
    context = {
        "user": user,
        "invoice": invoice,
        "fields": fields,
        "clients": clients,
        "error": error,
        "version": invoice.updated_at.isoformat() if invoice else "",
        "public_url": public_url(invoice) if invoice else "",
    }
    return render(request, "invoice_edit.html", context, 422 if error else 200)


@router.get("/invoices/new")
def new_invoice(request: Request, db: Db, user: CurrentUser):
    fields = {
        "gst_rate": 18 if user.gstin else 0,
        "due_date": (today() + timedelta(days=15)).isoformat(),
        "line_items": [{"description": "", "quantity": "1", "unit_price_rupees": ""}],
    }
    return show_editor(request, db, user, None, fields)


@router.post("/invoices/new")
def create_invoice(
    request: Request, db: Db, user: CurrentUser, submitted: Annotated[SubmittedInvoice, Depends()]
):
    try:
        invoice = services.create_invoice(db, user, "human", **submitted.validate())
    except HisaabError as error:
        db.rollback()
        return show_editor(request, db, user, None, submitted.fields, str(error))
    flash(request, f"{invoice.number} saved as a draft. Mark it as sent to switch on the public link.")
    return go(f"/invoices/{invoice.id}")


@router.get("/invoices/{invoice_id}")
def edit_invoice(request: Request, db: Db, user: CurrentUser, invoice: OwnInvoice):
    return show_editor(request, db, user, invoice, fields_of(invoice))


@router.post("/invoices/{invoice_id}")
def save_invoice(
    request: Request,
    db: Db,
    user: CurrentUser,
    invoice: OwnInvoice,
    submitted: Annotated[SubmittedInvoice, Depends()],
):
    try:
        if submitted.version and submitted.version != invoice.updated_at.isoformat():
            raise HisaabError(
                "This invoice changed while you had it open. Reload the page to see the latest version."
            )
        changes = services.update_invoice(db, user, invoice, "human", **submitted.validate())
    except HisaabError as error:
        db.rollback()
        return show_editor(request, db, user, invoice, submitted.fields, str(error))
    flash(request, "Changes saved." if changes else "No changes to save.")
    return go(f"/invoices/{invoice.id}")


STATUS_ACTIONS = {
    "sent": (services.mark_sent, "marked as sent. The public link is live."),
    "paid": (services.mark_paid, "marked as paid."),
    "cancel": (services.cancel, "cancelled."),
    "not-received": (services.payment_not_received, "moved back to sent."),
}


@router.post("/invoices/{invoice_id}/{action}")
def change_status(request: Request, db: Db, invoice: OwnInvoice, action: str):
    if action not in STATUS_ACTIONS:
        raise HTTPException(404)
    change, message = STATUS_ACTIONS[action]
    try:
        change(db, invoice, "human")
        flash(request, f"{invoice.number} {message}")
    except HisaabError as error:
        flash(request, str(error), "error")
    return go(f"/invoices/{invoice.id}")


# --- Settings ----------------------------------------------------------------


def show_settings(request: Request, user: User, fields: dict | None = None, error: str = ""):
    fields = fields or {name: getattr(user, name) for name in ProfileUpdate.model_fields}
    context = {
        "user": user,
        "fields": fields,
        "error": error,
        "mcp_url": f"{PUBLIC_BASE_URL}/mcp/{user.connector_token}",
    }
    response = render(request, "settings.html", context, 422 if error else 200)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/settings")
def settings_page(request: Request, user: CurrentUser):
    return show_settings(request, user)


@router.post("/settings")
def save_settings(
    request: Request,
    db: Db,
    user: CurrentUser,
    business_name: Annotated[str, Form()] = "",
    upi_id: Annotated[str, Form()] = "",
    gstin: Annotated[str, Form()] = "",
    address: Annotated[str, Form()] = "",
):
    fields = {
        "business_name": business_name,
        "upi_id": upi_id,
        "gstin": gstin,
        "address": address.replace("\r\n", "\n"),
    }
    try:
        services.update_profile(db, user, "human", ProfileUpdate(**fields))
    except ValidationError as error:
        return show_settings(request, user, fields, form_errors(error))
    flash(request, "Business profile saved.")
    return go("/settings")


@router.post("/settings/regenerate-token")
def regenerate_token(request: Request, db: Db, user: CurrentUser):
    services.regenerate_token(db, user)
    flash(request, "New connector link created. The old one no longer works, so update it in Claude.")
    return go("/settings")


# --- Public invoice ----------------------------------------------------------


def public_invoice(slug: str, db: Db, user: MaybeUser) -> Invoice:
    """Drafts are visible only to their owner."""
    invoice = services.invoice_by_slug(db, slug)
    if invoice is None or (invoice.status == "draft" and (user is None or user.id != invoice.user_id)):
        raise HTTPException(404)
    return invoice


PublicInvoice = Annotated[Invoice, Depends(public_invoice)]


@router.get("/i/{slug}")
def show_public_invoice(request: Request, invoice: PublicInvoice):
    business = invoice.user
    upi_link = qr = ""
    if business.upi_id and invoice.status in ("draft", "sent"):
        upi_link = build_upi_link(
            business.upi_id, business.business_name, invoice.totals.total, invoice.number
        )
        qr = Markup(qr_svg(upi_link))
    context = {
        "invoice": invoice,
        "business": business,
        "upi_link": upi_link,
        "qr": qr,
        "days_left": (invoice.due_date - today()).days,
    }
    response = render(request, "public_invoice.html", context)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@router.post("/i/{slug}/paid")
def client_says_paid(db: Db, invoice: PublicInvoice):
    services.client_mark_paid(db, invoice)
    return go(f"/i/{invoice.slug}")
