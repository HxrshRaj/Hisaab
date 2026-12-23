"""The JSON API behind the mobile app: /api/v1.

Uses the same OAuth access tokens as the MCP endpoint and the same service functions as the
web pages, so every rule about invoices lives in one place. Its OpenAPI document is served at
/api/v1/openapi.json, and the app's TypeScript types are generated from that.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import audit, config, oauth, push, services
from app.db import get_db
from app.models import Invoice, User
from app.ratelimit import limiter
from app.validation import HisaabError, IdempotencyKey, InvoiceForm, StatusFilter
from app.web import display_status, form_errors, pdf_response, public_url

router = APIRouter(prefix="/api/v1", tags=["mobile"])
bearer = HTTPBearer(auto_error=False, description="An OAuth access token with the `invoices` scope")

Db = Annotated[Session, Depends(get_db)]


# --- Shapes --------------------------------------------------------------------


class ErrorOut(BaseModel):
    message: str


class ProfileOut(BaseModel):
    name: str
    email: str
    business_name: str
    gst_registered: bool
    push_enabled: bool = Field(description="Whether this server sends phone notifications")


class DashboardOut(BaseModel):
    """Money is in paise, so the app never does arithmetic on floating-point rupees."""

    outstanding_paise: int
    outstanding_count: int
    overdue_paise: int
    overdue_count: int
    paid_this_month_paise: int
    paid_this_month_count: int
    paid_this_fy_paise: int
    awaiting_confirmation: int
    financial_year: str


InvoiceStatus = Literal["draft", "sent", "client_marked_paid", "paid", "cancelled", "overdue"]


class InvoiceSummaryOut(BaseModel):
    id: int
    number: str
    client_name: str
    status: InvoiceStatus
    total_paise: int
    issue_date: date
    due_date: date


class InvoicePageOut(BaseModel):
    items: list[InvoiceSummaryOut]
    next_cursor: int | None = Field(description="Pass as `cursor` for the next page; null at the end")


class LineItemOut(BaseModel):
    description: str
    quantity: str
    unit_price_rupees: str
    amount_paise: int
    hsn_sac: str


class InvoiceOut(InvoiceSummaryOut):
    client_email: str
    client_gstin: str
    client_address: str
    client_state: str
    place_of_supply: str
    line_items: list[LineItemOut]
    gst_rate: int
    subtotal_paise: int
    tax_paise: int
    notes: str
    is_editable: bool
    paid_at: datetime | None
    version: str = Field(description="Send back when saving, so two editors can't overwrite each other")
    public_url: str | None = Field(description="The client's link; null while the invoice is a draft")


class InvoiceCreateIn(InvoiceForm):
    idempotency_key: IdempotencyKey = Field(description="Same key, same invoice: makes retries safe")
    send: bool = Field(
        default=False, description="Mark as sent straight away, which turns on the public link"
    )


class InvoiceUpdateIn(InvoiceForm):
    version: str


class DeviceIn(BaseModel):
    token: Annotated[str, Field(max_length=200, pattern=r"^(ExponentPushToken|ExpoPushToken)\[[^\]\s]+\]$")]
    platform: Literal["android", "ios"]


# --- Errors ----------------------------------------------------------------------


def error_response(status: int, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"message": message}, status, headers=headers)


def validation_response(error: RequestValidationError) -> JSONResponse:
    """The same wording as the web editor, e.g. 'Line 1 price: ...'."""
    details = [{**item, "loc": item["loc"][1:]} for item in error.errors()]  # drop "body" or "query"
    return error_response(422, form_errors(details))


RESPONSES = {code: {"model": ErrorOut} for code in (401, 403, 404, 409, 422, 429)}


# --- Who is calling ----------------------------------------------------------------


def api_user(
    request: Request,
    db: Db,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)] = None,
) -> User:
    grant = oauth.grant_for_bearer(db, credentials.credentials) if credentials else None
    user_id, read_only = grant or (None, False)
    user = db.get(User, user_id) if user_id else None
    if user is None:
        error = "invalid_token" if credentials else None
        raise HTTPException(401, "Sign in again.", {"WWW-Authenticate": oauth.www_authenticate(error)})
    wait = limiter.check("api", str(user.id))
    if wait is not None:
        raise HTTPException(429, "Too many requests. Try again shortly.", {"Retry-After": str(wait)})
    # Someone who signed in read-only can look, but not change invoices. Their phone's own
    # notification setting is theirs either way.
    if read_only and request.method != "GET" and "/devices" not in request.url.path:
        raise HTTPException(403, "You signed in with read-only access. Sign in again to make changes.")
    return user


ApiUser = Annotated[User, Depends(api_user)]


def own_invoice(invoice_id: int, db: Db, user: ApiUser) -> Invoice:
    invoice = services.invoice_by_id(db, user, invoice_id)
    if invoice is None:
        raise HTTPException(404, "That invoice does not exist.")
    return invoice


OwnInvoice = Annotated[Invoice, Depends(own_invoice)]


# --- Mapping -----------------------------------------------------------------------


def summary_of(invoice: Invoice) -> dict:
    return {
        "id": invoice.id,
        "number": invoice.number,
        "client_name": invoice.client.name,
        "status": display_status(invoice),
        "total_paise": invoice.totals.total,
        "issue_date": invoice.issue_date,
        "due_date": invoice.due_date,
    }


def plain(value: Decimal) -> str:
    return f"{value.normalize():f}"


def detail_of(invoice: Invoice) -> InvoiceOut:
    totals = invoice.totals
    return InvoiceOut(
        **summary_of(invoice),
        client_email=invoice.client.email,
        client_gstin=invoice.client.gstin,
        client_address=invoice.client.address,
        client_state=invoice.client.state_code,
        place_of_supply=invoice.place_of_supply,
        line_items=[
            LineItemOut(
                description=item.description,
                quantity=plain(item.quantity),
                unit_price_rupees=plain(Decimal(item.unit_price_paise) / 100),
                amount_paise=item.amount_paise,
                hsn_sac=item.hsn_sac,
            )
            for item in invoice.items
        ],
        gst_rate=invoice.gst_rate,
        subtotal_paise=totals.subtotal,
        tax_paise=totals.total - totals.subtotal,
        notes=invoice.notes,
        is_editable=invoice.is_editable,
        paid_at=invoice.paid_at,
        version=invoice.updated_at.isoformat(),
        public_url=None if invoice.status == "draft" else public_url(invoice),
    )


def sent_fields(body: InvoiceForm) -> dict:
    """Only what the app sent. The phone form leaves out details such as the client's GSTIN and
    address, and leaving them out must never blank them in the address book."""
    return {name: getattr(body, name) for name in InvoiceForm.model_fields if name in body.model_fields_set}


# --- Endpoints ---------------------------------------------------------------------


@router.get("/me", responses=RESPONSES)
def me(user: ApiUser) -> ProfileOut:
    return ProfileOut(
        name=user.name,
        email=user.email,
        business_name=user.business_name,
        gst_registered=bool(user.gstin),
        push_enabled=config.PUSH_ENABLED,
    )


@router.get("/dashboard", responses=RESPONSES)
def dashboard(db: Db, user: ApiUser) -> DashboardOut:
    summary = services.summarise(services.all_invoices(db, user))
    return DashboardOut(
        outstanding_paise=summary.outstanding,
        outstanding_count=summary.outstanding_count,
        overdue_paise=summary.overdue,
        overdue_count=summary.overdue_count,
        paid_this_month_paise=summary.collected_this_month,
        paid_this_month_count=summary.collected_count,
        paid_this_fy_paise=summary.paid_this_fy,
        awaiting_confirmation=summary.awaiting_confirmation,
        financial_year=summary.fy,
    )


@router.get("/invoices", responses=RESPONSES)
def list_invoices(
    db: Db,
    user: ApiUser,
    status: StatusFilter | None = None,
    q: Annotated[str, Query(max_length=120, description="Part of the client's name or invoice number")] = "",
    cursor: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> InvoicePageOut:
    """Newest first."""
    invoices = services.filter_invoices(services.all_invoices(db, user), status)
    wanted = q.strip().casefold()
    if wanted:
        invoices = [
            i for i in invoices if wanted in i.client.name.casefold() or wanted in i.number.casefold()
        ]
    if cursor is not None:
        invoices = [i for i in invoices if i.id < cursor]
    page = invoices[:limit]
    more = len(invoices) > limit
    return InvoicePageOut(items=[summary_of(i) for i in page], next_cursor=page[-1].id if more else None)


@router.post("/invoices", status_code=201, responses=RESPONSES)
def create_invoice(db: Db, user: ApiUser, body: InvoiceCreateIn) -> InvoiceOut:
    fields = sent_fields(body)
    try:
        invoice = services.create_invoice(
            db,
            user,
            "human",
            status="sent" if body.send else "draft",
            idempotency_key=body.idempotency_key,
            **fields,
        )
    except HisaabError as error:
        db.rollback()
        raise HTTPException(422, str(error)) from error
    return detail_of(invoice)


@router.get("/invoices/{invoice_id}", responses=RESPONSES)
def get_invoice(invoice: OwnInvoice) -> InvoiceOut:
    return detail_of(invoice)


@router.put("/invoices/{invoice_id}", responses=RESPONSES)
def update_invoice(db: Db, user: ApiUser, invoice: OwnInvoice, body: InvoiceUpdateIn) -> InvoiceOut:
    if body.version != invoice.updated_at.isoformat():
        raise HTTPException(409, "This invoice changed somewhere else. Reload it and make your edit again.")
    fields = sent_fields(body)
    try:
        services.update_invoice(db, user, invoice, "human", **fields)
    except HisaabError as error:
        db.rollback()
        raise HTTPException(422, str(error)) from error
    return detail_of(invoice)


@router.post("/invoices/{invoice_id}/send", responses=RESPONSES)
def send_invoice(db: Db, invoice: OwnInvoice) -> InvoiceOut:
    if invoice.status == "draft":  # repeating the request is harmless
        services.mark_sent(db, invoice, "human")
    return detail_of(invoice)


@router.post("/invoices/{invoice_id}/paid", responses=RESPONSES)
def mark_invoice_paid(db: Db, invoice: OwnInvoice) -> InvoiceOut:
    if invoice.status != "paid":  # repeating the request is harmless
        try:
            services.mark_paid(db, invoice, "human")
        except HisaabError as error:
            raise HTTPException(409, str(error)) from error
    return detail_of(invoice)


@router.get(
    "/invoices/{invoice_id}/pdf",
    response_class=JSONResponse,
    responses={**RESPONSES, 200: {"content": {"application/pdf": {}}}},
)
def invoice_pdf(user: ApiUser, invoice: OwnInvoice):
    wait = limiter.check("pdf", f"user-{user.id}")
    if wait is not None:
        raise HTTPException(429, "Too many PDFs. Try again shortly.", {"Retry-After": str(wait)})
    return pdf_response(invoice)


@router.post("/devices", status_code=204, responses=RESPONSES)
def register_device(request: Request, db: Db, user: ApiUser, body: DeviceIn) -> None:
    push.register(db, user.id, body.token, body.platform)
    audit.record(db, "push_device_added", user.id, request, body.platform)
    db.commit()


@router.post("/devices/remove", status_code=204, responses=RESPONSES)
def remove_device(db: Db, user: ApiUser, body: DeviceIn) -> None:
    push.unregister(db, user.id, body.token)


# --- OpenAPI -------------------------------------------------------------------------

_docs = FastAPI(title="Hisaab mobile API", version="1.0.0")
_docs.include_router(router)


def openapi_schema() -> dict:
    return _docs.openapi()


@router.get("/openapi.json", include_in_schema=False)
def openapi_document() -> JSONResponse:
    return JSONResponse(openapi_schema())
