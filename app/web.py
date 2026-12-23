"""The pages people see."""

import hashlib
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app import audit, mail, oauth, reminders, services
from app.auth import (
    authenticate,
    csrf_token,
    current_user,
    has_password,
    optional_user,
    safe_next,
    verify_csrf,
)
from app.clock import format_date, format_datetime, today
from app.config import (
    DEMO_EMAIL,
    DEMO_PASSWORD,
    GITHUB_LOGIN_ENABLED,
    PUBLIC_BASE_URL,
)
from app.db import get_db
from app.gst import PLACES_OF_SUPPLY, STATES, amount_in_words
from app.models import FREQUENCIES, Invoice, User
from app.money import GST_RATES, format_inr, paise_to_rupees_str
from app.pdf import invoice_pdf
from app.ratelimit import limiter
from app.upi import build_upi_link, qr_svg
from app.validation import ClientIn, HisaabError, InvoiceForm, ProfileUpdate

router = APIRouter(dependencies=[Depends(verify_csrf)])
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


def csrf_field(request: Request) -> Markup:
    return Markup('<input type="hidden" name="csrf_token" value="{}">').format(csrf_token(request))


templates.env.globals.update(
    asset_version=ASSET_VERSION,
    status_labels=STATUS_LABELS,
    actors=ACTORS,
    display_status=display_status,
    gst_rates=GST_RATES,
    csrf_field=csrf_field,
    states=STATES,
    places=PLACES_OF_SUPPLY,
    in_words=amount_in_words,
    frequencies=FREQUENCIES,
)
ACTORS["system"] = "Hisaab"

Db = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
MaybeUser = Annotated[User | None, Depends(optional_user)]


def csp(form_targets: str = "") -> str:
    """The Content-Security-Policy. The OAuth consent page adds the MCP client's callback origin to
    form-action, because browsers check the redirect that follows the form against it."""
    form_action = " ".join(filter(None, ["'self'", form_targets]))
    return (
        "default-src 'self'; img-src 'self' data:; base-uri 'none'; "
        f"form-action {form_action}; frame-ancestors 'none'; object-src 'none'"
    )


def render(request: Request, name: str, context: dict | None = None, status: int = 200) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context or {}, status_code=status)


def go(path: str) -> RedirectResponse:
    return RedirectResponse(path, 303)


def flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session["flash"] = {"message": message, "kind": kind}


def public_url(invoice: Invoice) -> str:
    return f"{PUBLIC_BASE_URL}/i/{invoice.slug}"


NATIVE_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*")
UNSAFE_SCHEMES = {"javascript", "data", "vbscript", "blob", "file", "about"}


# --- Landing and login -------------------------------------------------------


@router.get("/")
def landing(request: Request, user: MaybeUser):
    context = {"user": user, "demo_email": DEMO_EMAIL, "demo_password": DEMO_PASSWORD}
    return render(request, "landing.html", context)


def login_options() -> dict:
    return {
        "github": GITHUB_LOGIN_ENABLED,
        "email_login": mail.enabled() or mail.show_links_on_page(),
        "demo_email": DEMO_EMAIL,
        "demo_password": DEMO_PASSWORD,
    }


@router.get("/login")
def login_page(request: Request, next: str = "/dashboard", demo: bool = False):
    context = {
        "next": next,
        "email": DEMO_EMAIL if demo else "",
        "password": DEMO_PASSWORD if demo else "",
        **login_options(),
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
    wait = limiter.check("login", audit.client_ip(request))
    if wait is not None:
        raise HTTPException(429, headers={"Retry-After": str(wait)})
    user = authenticate(db, email, password)
    if user is None:
        audit.record(db, "login_failed", None, request, email.strip().lower()[:200])
        db.commit()
        context = {
            "next": next,
            "email": email,
            "error": "That email and password don't match. Check both and try again.",
            **login_options(),
        }
        return render(request, "login.html", context, 401)
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["epoch"] = user.session_epoch
    audit.record(db, "login", user.id, request, "password")
    db.commit()
    return go(safe_next(next))


@router.api_route("/logout", methods=["GET", "POST"])
def logout(request: Request):
    request.session.clear()
    return go("/")


# --- Dashboard ---------------------------------------------------------------


@router.get("/dashboard")
def dashboard(request: Request, db: Db, user: CurrentUser, status: str = "", q: str = ""):
    if not user.business_name:
        return go("/welcome")
    # Catch up on recurring invoices now, in case the daily job hasn't run (the free host sleeps).
    services.run_recurring(db, user=user)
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
        client_state: Annotated[str, Form()] = "",
        place_of_supply: Annotated[str, Form()] = "",
        gst_rate: Annotated[str, Form()] = "0",
        due_date: Annotated[str, Form()] = "",
        notes: Annotated[str, Form()] = "",
        version: Annotated[str, Form()] = "",
        description: Annotated[list[str] | None, Form()] = None,
        quantity: Annotated[list[str] | None, Form()] = None,
        unit_price: Annotated[list[str] | None, Form()] = None,
        hsn_sac: Annotated[list[str] | None, Form()] = None,
    ):
        self.version = version
        codes = list(hsn_sac or [])
        codes += [""] * (len(description or []) - len(codes))
        rows = zip(description or [], quantity or [], unit_price or [], codes, strict=False)
        self.fields = {
            "client_name": client_name,
            "client_email": client_email,
            "client_gstin": client_gstin,
            "client_address": client_address.replace("\r\n", "\n"),
            "client_state": client_state,
            "place_of_supply": place_of_supply,
            "gst_rate": int(gst_rate) if gst_rate.isdecimal() else gst_rate,
            "due_date": due_date,
            "notes": notes.replace("\r\n", "\n"),
            "line_items": [
                {"description": d, "quantity": n, "unit_price_rupees": p, "hsn_sac": h}
                for d, n, p, h in rows
                if d.strip() or p.strip()
            ],
        }

    def validate(self) -> dict:
        try:
            form = InvoiceForm.model_validate(self.fields)
        except ValidationError as error:
            raise HisaabError(form_errors(error.errors())) from error
        return {name: getattr(form, name) for name in InvoiceForm.model_fields}


FIELD_NAMES = {
    "client_name": "Client name",
    "client_email": "Client email",
    "client_gstin": "Client GSTIN",
    "client_address": "Client address",
    "client_state": "Client state",
    "place_of_supply": "Place of supply",
    "state_code": "State",
    "hsn_sac": "HSN/SAC",
    "name": "Name",
    "email": "Email",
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


def form_errors(problems: list[dict]) -> str:
    """Like friendly_errors, but in the words used on the page."""
    sentences = []
    for item in problems:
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
        "client_state": invoice.client.state_code,
        "place_of_supply": invoice.place_of_supply,
        "gst_rate": invoice.gst_rate,
        "due_date": invoice.due_date.isoformat(),
        "notes": invoice.notes,
        "line_items": [
            {
                "description": item.description,
                "quantity": f"{item.quantity.normalize():f}",
                "unit_price_rupees": paise_to_rupees_str(item.unit_price_paise),
                "hsn_sac": item.hsn_sac,
            }
            for item in invoice.items
        ],
    }


def show_editor(
    request: Request, db: Session, user: User, invoice: Invoice | None, fields: dict, error: str = ""
) -> HTMLResponse:
    clients = [
        {"name": c.name, "email": c.email, "gstin": c.gstin, "address": c.address, "state": c.state_code}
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
        "warnings": services.gst_warnings(user, invoice) if invoice else [],
        "supplier_state": services.supplier_state(user),
        "email_ready": mail.enabled(),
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
    "remind": (lambda db, invoice, actor: reminders.send_now(db, invoice), "reminder emailed to the client."),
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


def show_settings(
    request: Request,
    db: Session,
    user: User,
    fields: dict | None = None,
    error: str = "",
    new_link: str = "",
):
    fields = fields or {name: getattr(user, name) for name in ProfileUpdate.model_fields}
    context = {
        "user": user,
        "fields": fields,
        "error": error,
        "new_link": f"{PUBLIC_BASE_URL}/mcp/{new_link}" if new_link else "",
        "oauth_url": oauth.RESOURCE,
        "links": services.connector_tokens(db, user),
        "apps": oauth.connected_apps(db, user.id),
        "events": audit.recent(db, user.id, 15),
        "email_ready": mail.enabled(),
        "has_password": has_password(user),
    }
    response = render(request, "settings.html", context, 422 if error else 200)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/settings")
def settings_page(request: Request, db: Db, user: CurrentUser):
    return show_settings(request, db, user)


@router.post("/settings")
def save_settings(
    request: Request,
    db: Db,
    user: CurrentUser,
    business_name: Annotated[str, Form()] = "",
    upi_id: Annotated[str, Form()] = "",
    gstin: Annotated[str, Form()] = "",
    state_code: Annotated[str, Form()] = "",
    address: Annotated[str, Form()] = "",
    reminders_enabled: Annotated[str, Form()] = "",
):
    fields = {
        "business_name": business_name,
        "upi_id": upi_id,
        "gstin": gstin,
        "state_code": state_code,
        "address": address.replace("\r\n", "\n"),
        "reminders_enabled": reminders_enabled == "on",
    }
    try:
        changed = services.update_profile(db, user, "human", ProfileUpdate(**fields))
    except ValidationError as error:
        return show_settings(request, db, user, fields, form_errors(error.errors()))
    if changed:
        audit.record(db, "profile_updated", user.id, request, ", ".join(changed))
        db.commit()
    flash(request, "Business profile saved.")
    return go("/settings")


@router.post("/settings/sign-out-everywhere")
def sign_out_everywhere(request: Request, db: Db, user: CurrentUser):
    if user.email == DEMO_EMAIL:
        flash(request, "The demo account is shared, so it can't sign everyone out.", "error")
        return go("/settings")
    user.session_epoch += 1
    audit.record(db, "signed_out_everywhere", user.id, request)
    db.commit()
    request.session.clear()
    return go("/login")


@router.post("/settings/regenerate-token")
def regenerate_token(request: Request, db: Db, user: CurrentUser):
    token = services.regenerate_token(db, user)
    audit.record(db, "connector_links_regenerated", user.id, request)
    db.commit()
    flash(request, "Every old connector link stopped working. Paste the new one into Claude.")
    return show_settings(request, db, user, new_link=token)


@router.post("/settings/links")
def create_link(request: Request, db: Db, user: CurrentUser, label: Annotated[str, Form()] = ""):
    if len(services.connector_tokens(db, user)) >= 10:
        return show_settings(
            request, db, user, error="You can have up to 10 connector links. Revoke one first."
        )
    token = services.create_connector_token(db, user, label or "Claude")
    audit.record(db, "connector_link_created", user.id, request, label[:60])
    db.commit()
    return show_settings(request, db, user, new_link=token)


@router.post("/settings/links/{token_id}/revoke")
def revoke_link(request: Request, db: Db, user: CurrentUser, token_id: int):
    try:
        token = services.revoke_connector_token(db, user, token_id)
    except HisaabError as error:
        flash(request, str(error), "error")
        return go("/settings")
    audit.record(db, "connector_link_revoked", user.id, request, token.label)
    db.commit()
    flash(request, f"Revoked \u201c{token.label}\u201d. Anything using it can no longer reach your invoices.")
    return go("/settings#connect")


@router.post("/settings/apps/{grant_id}/revoke")
def revoke_app(request: Request, db: Db, user: CurrentUser, grant_id: str):
    if oauth.revoke_user_grant(db, user.id, grant_id):
        audit.record(db, "oauth_grant_revoked", user.id, request, grant_id)
        db.commit()
        flash(request, "Disconnected. That app must sign in again to reach your invoices.")
    return go("/settings#connect")


# --- First run -----------------------------------------------------------------


@router.post("/welcome")
def save_welcome(
    request: Request,
    db: Db,
    user: CurrentUser,
    business_name: Annotated[str, Form()] = "",
    upi_id: Annotated[str, Form()] = "",
    gstin: Annotated[str, Form()] = "",
    state_code: Annotated[str, Form()] = "",
):
    fields = {"business_name": business_name, "upi_id": upi_id, "gstin": gstin, "state_code": state_code}
    try:
        services.update_profile(db, user, "human", ProfileUpdate(**fields))
    except ValidationError as error:
        return render(
            request,
            "welcome.html",
            {"user": user, "fields": fields, "error": form_errors(error.errors())},
            422,
        )
    flash(request, "You're set up. Create an invoice here, or connect Claude from Settings.")
    return go("/dashboard")


# --- Address book --------------------------------------------------------------


def own_client(client_id: int, db: Db, user: CurrentUser):
    client = services.client_by_id(db, user, client_id)
    if client is None:
        raise HTTPException(404)
    return client


def client_fields(client=None) -> dict:
    names = ("name", "email", "gstin", "address", "state_code")
    return {n: getattr(client, n) for n in names} if client else dict.fromkeys(names, "")


@router.get("/clients")
def clients_page(request: Request, db: Db, user: CurrentUser):
    invoices = services.all_invoices(db, user)
    owed: dict[int, int] = {}
    for invoice in invoices:
        if invoice.status in ("sent", "client_marked_paid"):
            owed[invoice.client_id] = owed.get(invoice.client_id, 0) + invoice.totals.total
    counts: dict[int, int] = {}
    for invoice in invoices:
        counts[invoice.client_id] = counts.get(invoice.client_id, 0) + 1
    context = {"user": user, "clients": services.clients_of(db, user), "owed": owed, "counts": counts}
    return render(request, "clients.html", context)


@router.get("/clients/new")
def new_client_page(request: Request, user: CurrentUser):
    return render(request, "client_edit.html", {"user": user, "client": None, "fields": client_fields()})


def _save_client(request, db, user, client, form: dict):
    try:
        data = ClientIn(**form)
        saved = services.save_client(db, user, data, client)
    except ValidationError as error:
        db.rollback()
        context = {"user": user, "client": client, "fields": form, "error": form_errors(error.errors())}
        return render(request, "client_edit.html", context, 422)
    except HisaabError as error:
        db.rollback()
        return render(
            request,
            "client_edit.html",
            {"user": user, "client": client, "fields": form, "error": str(error)},
            422,
        )
    flash(request, f"Saved {saved.name}.")
    return go("/clients")


ClientForm = dict[str, str]


def client_form(
    name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    gstin: Annotated[str, Form()] = "",
    address: Annotated[str, Form()] = "",
    state_code: Annotated[str, Form()] = "",
) -> ClientForm:
    return {
        "name": name,
        "email": email,
        "gstin": gstin,
        "address": address.replace("\r\n", "\n"),
        "state_code": state_code,
    }


@router.post("/clients/new")
def create_client(
    request: Request, db: Db, user: CurrentUser, form: Annotated[ClientForm, Depends(client_form)]
):
    return _save_client(request, db, user, None, form)


@router.get("/clients/{client_id}")
def edit_client_page(request: Request, db: Db, user: CurrentUser, client_id: int):
    client = own_client(client_id, db, user)
    context = {
        "user": user,
        "client": client,
        "fields": client_fields(client),
        "count": services.invoice_count(db, client),
    }
    return render(request, "client_edit.html", context)


@router.post("/clients/{client_id}")
def update_client(
    request: Request,
    db: Db,
    user: CurrentUser,
    client_id: int,
    form: Annotated[ClientForm, Depends(client_form)],
):
    return _save_client(request, db, user, own_client(client_id, db, user), form)


@router.post("/clients/{client_id}/delete")
def delete_client(request: Request, db: Db, user: CurrentUser, client_id: int):
    client = own_client(client_id, db, user)
    try:
        services.delete_client(db, user, client)
        flash(request, "Client removed.")
    except HisaabError as error:
        flash(request, str(error), "error")
    return go("/clients")


# --- Recurring invoices ----------------------------------------------------------


@router.get("/recurring")
def recurring_page(request: Request, db: Db, user: CurrentUser):
    schedules = services.recurring_of(db, user)
    totals = {s.id: services.recurring_total(s, user) for s in schedules}
    return render(request, "recurring.html", {"user": user, "schedules": schedules, "totals": totals})


def _recurring_fields() -> dict:
    return {
        "client_name": "",
        "frequency": "monthly",
        "start_date": today().isoformat(),
        "due_in_days": "15",
        "gst_rate": 0,
        "notes": "",
        "auto_send": False,
        "line_items": [{"description": "", "quantity": "1", "unit_price_rupees": "", "hsn_sac": ""}],
    }


@router.get("/recurring/new")
def new_recurring_page(request: Request, db: Db, user: CurrentUser):
    context = {"user": user, "fields": _recurring_fields(), "clients": services.clients_of(db, user)}
    return render(request, "recurring_edit.html", context)


@router.post("/recurring/new")
def create_recurring(
    request: Request,
    db: Db,
    user: CurrentUser,
    client_name: Annotated[str, Form()] = "",
    frequency: Annotated[str, Form()] = "monthly",
    start_date: Annotated[str, Form()] = "",
    due_in_days: Annotated[str, Form()] = "15",
    gst_rate: Annotated[str, Form()] = "0",
    notes: Annotated[str, Form()] = "",
    auto_send: Annotated[str, Form()] = "",
    description: Annotated[list[str] | None, Form()] = None,
    quantity: Annotated[list[str] | None, Form()] = None,
    unit_price: Annotated[list[str] | None, Form()] = None,
    hsn_sac: Annotated[list[str] | None, Form()] = None,
):
    codes = list(hsn_sac or []) + [""] * len(description or [])
    rows = [
        {"description": d, "quantity": q, "unit_price_rupees": p, "hsn_sac": h}
        for d, q, p, h in zip(description or [], quantity or [], unit_price or [], codes, strict=False)
        if d.strip() or p.strip()
    ]
    fields = {
        "client_name": client_name,
        "frequency": frequency,
        "start_date": start_date,
        "due_in_days": due_in_days,
        "gst_rate": int(gst_rate) if gst_rate.isdecimal() else 0,
        "notes": notes,
        "auto_send": auto_send == "on",
        "line_items": rows or _recurring_fields()["line_items"],
    }
    try:
        form = InvoiceForm.model_validate(
            {
                "client_name": client_name,
                "line_items": rows,
                "gst_rate": fields["gst_rate"],
                "due_date": start_date,
                "notes": notes,
            }
        )
        days = int(due_in_days) if due_in_days.isdecimal() else -1
        if not 0 <= days <= 365:
            raise HisaabError("Days to pay must be a number from 0 to 365.")
        services.create_recurring(
            db,
            user,
            "human",
            client_name=form.client_name,
            line_items=form.line_items,
            frequency=frequency,
            start_date=date.fromisoformat(start_date),
            gst_rate=form.gst_rate,
            due_in_days=days,
            notes=form.notes,
            auto_send=fields["auto_send"],
        )
    except (ValidationError, HisaabError, ValueError) as error:
        db.rollback()
        message = form_errors(error.errors()) if isinstance(error, ValidationError) else str(error)
        context = {"user": user, "fields": fields, "clients": services.clients_of(db, user), "error": message}
        return render(request, "recurring_edit.html", context, 422)
    services.run_recurring(db, user=user)  # issue today's invoice straight away if it starts today
    flash(request, "Recurring invoice set up.")
    return go("/recurring")


@router.post("/recurring/{schedule_id}/stop")
def stop_recurring(request: Request, db: Db, user: CurrentUser, schedule_id: int):
    schedule = next((s for s in services.recurring_of(db, user) if s.id == schedule_id), None)
    if schedule is None:
        raise HTTPException(404)
    services.stop_recurring(db, user, schedule)
    flash(request, "Stopped. No more invoices will be issued from it.")
    return go("/recurring")


# --- PDF -------------------------------------------------------------------------


def pdf_response(invoice: Invoice, inline: bool = False) -> Response:
    data = invoice_pdf(invoice, invoice.user)
    kind = "inline" if inline else "attachment"
    return Response(
        data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{kind}; filename="{invoice.number}.pdf"',
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex",
        },
    )


@router.get("/invoices/{invoice_id}/pdf")
def own_invoice_pdf(invoice: OwnInvoice):
    return pdf_response(invoice)


# --- OAuth consent (for Claude and other MCP clients) ----------------------------


def _consent_context(db: Session, value: str) -> dict:
    data = oauth.read_request(value)
    redirect = urlsplit(data["redirect_uri"])
    return {
        "request_value": value,
        "client_name": oauth.client_name(db, data["client_id"]),
        "redirect_host": redirect.netloc or redirect.scheme,
        "data": data,
    }


@router.get("/oauth/consent")
def consent_page(
    request: Request, db: Db, user: MaybeUser, request_value: Annotated[str, Query(alias="request")] = ""
):
    if user is None:
        return go("/login?" + urlencode({"next": f"/oauth/consent?request={request_value}"}))
    try:
        context = _consent_context(db, request_value)
    except oauth.ConsentError as error:
        return render(request, "error.html", {"code": 400, "message": str(error)}, 400)
    response = render(request, "consent.html", {"user": user, **context})
    response.headers["Cache-Control"] = "no-store"
    target = urlsplit(context["data"]["redirect_uri"])
    if target.scheme in ("http", "https") and target.netloc:
        response.headers["Content-Security-Policy"] = csp(f"{target.scheme}://{target.netloc}")
    elif NATIVE_SCHEME.fullmatch(target.scheme) and target.scheme not in UNSAFE_SCHEMES:
        response.headers["Content-Security-Policy"] = csp(f"{target.scheme}:")  # a phone app's callback
    return response


@router.post("/oauth/consent")
def consent_decision(
    request: Request,
    db: Db,
    user: CurrentUser,
    request_value: Annotated[str, Form(alias="request")] = "",
    decision: Annotated[str, Form()] = "",
):
    try:
        context = _consent_context(db, request_value)
    except oauth.ConsentError as error:
        return render(request, "error.html", {"code": 400, "message": str(error)}, 400)
    data = context["data"]
    if decision not in ("allow", "read"):
        audit.record(db, "oauth_denied", user.id, request, context["client_name"])
        db.commit()
        return go(oauth.deny_url(data))
    read_only = decision == "read"
    target = oauth.approve(db, data, user.id, read_only)
    access = "read-only" if read_only else "full access"
    detail = f"{context['client_name']} via {context['redirect_host']}, {access}"
    audit.record(db, "oauth_granted", user.id, request, detail)
    db.commit()
    return go(target)


# --- Connect guide ---------------------------------------------------------------


@router.get("/connect")
def connect_page(request: Request, user: MaybeUser):
    return render(request, "connect.html", {"user": user, "oauth_url": oauth.RESOURCE})


# --- Public invoice ----------------------------------------------------------


def public_invoice(request: Request, slug: str, db: Db, user: MaybeUser) -> Invoice:
    """Drafts are visible only to their owner."""
    wait = limiter.check("public", audit.client_ip(request))
    if wait is not None:
        raise HTTPException(429, headers={"Retry-After": str(wait)})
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


@router.get("/i/{slug}/pdf")
def public_invoice_pdf(request: Request, invoice: PublicInvoice):
    wait = limiter.check("pdf", audit.client_ip(request))
    if wait is not None:
        raise HTTPException(429, headers={"Retry-After": str(wait)})
    return pdf_response(invoice)


@router.post("/i/{slug}/paid")
def client_says_paid(db: Db, invoice: PublicInvoice):
    services.client_mark_paid(db, invoice)
    return go(f"/i/{invoice.slug}")
