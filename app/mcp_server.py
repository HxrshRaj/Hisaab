"""The MCP tools Claude calls, and the /mcp/<token> endpoint that serves them.

There is no AI here: each tool validates its input, calls app.services and returns the result.
"""

import functools
import inspect
import logging
from collections.abc import Callable
from datetime import date, timedelta
from typing import Annotated, Any

import anyio.to_thread
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError
from sqlalchemy.orm import Session
from starlette.requests import Request
from starlette.responses import JSONResponse

from app import audit, oauth, reminders, services
from app.clock import today, utcnow
from app.config import PUBLIC_BASE_URL
from app.db import SessionLocal
from app.gst import amount_in_words, state_name
from app.models import Invoice, User
from app.money import format_inr
from app.ratelimit import limiter
from app.validation import (
    Address,
    ClientIn,
    Email,
    Gstin,
    GstRate,
    HisaabError,
    IdempotencyKey,
    LineItems,
    Name,
    Notes,
    ProfileUpdate,
    StateCode,
    StatusFilter,
    Vpa,
    friendly_errors,
)

logger = logging.getLogger("hisaab.mcp")

INSTRUCTIONS = """\
Hisaab keeps GST invoices with UPI payment links for an Indian freelancer or small agency.
Amounts are in Indian rupees. Prices are before GST: pass gst_rate and Hisaab adds the tax.
If the user gives a GST-inclusive price, work out the pre-GST price first.
Hisaab decides CGST + SGST (same state) or IGST (different state or export) from the
business's state and the client's state, and numbers invoices per Indian financial year
(April to March). It calculates every total, so report the totals it returns.
For create_invoice, pass a fresh idempotency_key for each new invoice the user asks for and
reuse the same key if you retry a call, so a retry never makes a second invoice.
After creating an invoice, give the user the public_link to send to their client, the pdf_link
and the edit_link, and mention any warnings Hisaab returns.
Confirm with the user before marking an invoice paid, cancelling it or emailing a reminder.
"""

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
FINAL = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

InvoiceNumber = Annotated[
    str, Field(min_length=3, max_length=20, description="Invoice number, e.g. HSB-2026-27-0001")
]


class HisaabMCP(FastMCP):
    async def call_tool(self, name: str, arguments: dict[str, Any]):
        """Replace the SDK's raw error text with messages Claude can act on."""
        try:
            return await super().call_tool(name, arguments)
        except ToolError as error:
            cause = error.__cause__
            if isinstance(cause, ValidationError):
                raise ToolError(f"Please fix and try again. {friendly_errors(cause)}") from cause
            if isinstance(cause, HisaabError):
                raise ToolError(str(cause)) from cause
            if cause is None:
                raise  # For example, an unknown tool name.
            logger.error("Tool %s failed", name, exc_info=cause)
            raise ToolError("Hisaab hit an unexpected problem. Please try again.") from cause


mcp = HisaabMCP("Hisaab", instructions=INSTRUCTIONS)


def tool(annotations: ToolAnnotations) -> Callable:
    """Register a function(db, user, ...) as a tool.

    It runs in a worker thread, so a slow database never blocks the server. The user
    comes from the token in the URL, never from Claude.
    """

    def register(fn: Callable) -> Callable:
        signature = _tool_signature(fn)

        @functools.wraps(fn)
        async def wrapper(*, ctx: Context, **kwargs):
            scope = ctx.request_context.request.scope
            user_id = scope["hisaab_user_id"]
            # Enforced here, not in the tool list: a client can call a tool it was never shown.
            if scope.get("hisaab_read_only") and not annotations.readOnlyHint:
                raise HisaabError(
                    "This connection is read-only. To make changes, disconnect it in Hisaab Settings and "
                    "connect again with full access."
                )

            def work():
                with SessionLocal() as db:
                    return fn(db, db.get(User, user_id), **kwargs)

            return await anyio.to_thread.run_sync(work)

        del wrapper.__wrapped__
        wrapper.__signature__ = signature
        wrapper.__annotations__ = {p.name: p.annotation for p in signature.parameters.values()} | {
            "return": signature.return_annotation
        }
        mcp.add_tool(wrapper, annotations=annotations, description=inspect.cleandoc(fn.__doc__ or ""))
        return fn

    return register


def _tool_signature(fn: Callable) -> inspect.Signature:
    """The function's signature without db and user, plus the MCP context."""
    signature = inspect.signature(fn)
    public = [
        p.replace(kind=p.KEYWORD_ONLY) for n, p in signature.parameters.items() if n not in ("db", "user")
    ]
    context = inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context)
    return signature.replace(parameters=[context, *public])


# --- What Claude sees --------------------------------------------------------


def brief(invoice: Invoice) -> dict[str, Any]:
    return {
        "invoice_number": invoice.number,
        "client": invoice.client.name,
        "total": format_inr(invoice.totals.total),
        "status": invoice.status,
        "due_date": invoice.due_date.isoformat(),
        "overdue": invoice.is_overdue,
    }


def links(invoice: Invoice) -> dict[str, str]:
    return {
        "public_link": f"{PUBLIC_BASE_URL}/i/{invoice.slug}",
        "pdf_link": f"{PUBLIC_BASE_URL}/i/{invoice.slug}/pdf",
        "edit_link": f"{PUBLIC_BASE_URL}/invoices/{invoice.id}",
    }


def tax_lines(invoice: Invoice) -> dict[str, Any]:
    totals, tax = invoice.totals, invoice.tax
    if tax.kind == "inter":
        return {"tax_type": "IGST", "igst": format_inr(totals.igst)}
    if tax.kind == "intra":
        return {
            "tax_type": f"CGST + {tax.state_tax_label}",
            "cgst": format_inr(totals.cgst),
            tax.state_tax_label.lower(): format_inr(totals.sgst),
        }
    return {"tax_type": "none"}


def full(invoice: Invoice) -> dict[str, Any]:
    totals = invoice.totals
    return {
        **brief(invoice),
        "client_email": invoice.client.email or None,
        "client_gstin": invoice.client.gstin or None,
        "issue_date": invoice.issue_date.isoformat(),
        "place_of_supply": state_name(invoice.place_of_supply) or None,
        "line_items": [
            {
                "description": item.description,
                "hsn_sac": item.hsn_sac or None,
                "quantity": f"{item.quantity.normalize():f}",
                "unit_price": format_inr(item.unit_price_paise),
                "amount": format_inr(item.amount_paise),
            }
            for item in invoice.items
        ],
        "subtotal": format_inr(totals.subtotal),
        "gst_rate": invoice.gst_rate,
        **tax_lines(invoice),
        "amount_in_words": amount_in_words(totals.total),
        "notes": invoice.notes or None,
        "created_by": invoice.created_by,
        **links(invoice),
    }


DUPLICATE_WINDOW_SECONDS = 120


def _recent_twin(db: Session, user: User, client_name: str, line_items, gst_rate: int) -> Invoice | None:
    """An identical invoice Claude made moments ago: almost certainly a retried call."""
    wanted = [(i.description, i.quantity, services.rupees_to_paise(i.unit_price_rupees)) for i in line_items]
    since = utcnow().timestamp() - DUPLICATE_WINDOW_SECONDS
    for invoice in services.all_invoices(db, user)[:10]:
        if invoice.created_by != "claude" or invoice.created_at.timestamp() < since:
            continue
        same_items = [(i.description, i.quantity, i.unit_price_paise) for i in invoice.items] == wanted
        if (
            same_items
            and invoice.gst_rate == gst_rate
            and invoice.client.name.casefold() == client_name.casefold()
        ):
            return invoice
    return None


# --- Tools -------------------------------------------------------------------


@tool(WRITE)
def create_invoice(
    db: Session,
    user: User,
    client_name: Annotated[Name, Field(description="Who is being billed. New clients are added for you.")],
    line_items: Annotated[
        LineItems,
        Field(description="What is being billed, one entry per item. Add hsn_sac (e.g. 998391) if known."),
    ],
    due_in_days: Annotated[int, Field(ge=0, le=365, description="Days from today until payment is due")] = 15,
    gst_rate: GstRate = 0,
    notes: Annotated[Notes | None, Field(description="Shown to the client on the invoice")] = None,
    client_email: Annotated[Email | None, Field(description="The client's email, if known")] = None,
    client_gstin: Annotated[
        Gstin | None, Field(description="The client's GSTIN, if they are GST-registered; sets their state")
    ] = None,
    client_state: Annotated[
        StateCode | None,
        Field(description="The client's state, if there is no GSTIN; decides CGST+SGST or IGST"),
    ] = None,
    idempotency_key: Annotated[
        IdempotencyKey | None,
        Field(
            description="A unique string (8-100 letters, digits, '-', '_', '.', ':') for this one invoice. "
            "Retrying with the same key returns the first invoice instead of making another."
        ),
    ] = None,
) -> dict[str, Any]:
    """Create a GST invoice and get a public link with a UPI QR code, plus a PDF, to send to the client.

    The link is live straight away. Prices are in rupees before GST. Hisaab picks CGST+SGST or IGST
    from the two states, numbers the invoice in the current financial year and returns all totals.
    """
    if idempotency_key:
        existing = services.find_by_idempotency_key(db, user, idempotency_key)
        if existing is not None:
            return {"duplicate": True, "note": "Already created with this idempotency_key.", **full(existing)}
    else:
        twin = _recent_twin(db, user, client_name, line_items, gst_rate)
        if twin is not None:
            note = "An identical invoice was created moments ago, so it was returned instead of a second one."
            return {"duplicate": True, "note": note, **full(twin)}
    invoice = services.create_invoice(
        db,
        user,
        "claude",
        client_name=client_name,
        line_items=line_items,
        due_date=today() + timedelta(days=due_in_days),
        gst_rate=gst_rate,
        notes=notes or "",
        client_email=client_email or None,
        client_gstin=client_gstin or None,
        client_state=client_state or None,
        status="sent",
        idempotency_key=idempotency_key,
    )
    result = {"duplicate": False, **full(invoice)}
    warnings = services.gst_warnings(user, invoice)
    if not user.upi_id:
        warnings.insert(
            0,
            "No UPI ID is set, so the client cannot pay from the link yet. "
            "Ask the user for their UPI ID and save it with update_business_profile.",
        )
    if warnings:
        result["warnings"] = warnings
    return result


@tool(READ)
def list_invoices(
    db: Session,
    user: User,
    status: Annotated[StatusFilter | None, Field(description="Only invoices in this state")] = None,
    client_name: Annotated[str | None, Field(description="Only clients whose name contains this")] = None,
) -> dict[str, Any]:
    """List invoices, newest first. client_marked_paid means the client says they have paid."""
    found = services.filter_invoices(services.all_invoices(db, user), status, client_name)
    services.log(db, user.id, None, "claude", "Listed invoices")
    db.commit()
    return {"count": len(found), "invoices": [brief(i) for i in found]}


@tool(READ)
def get_invoice(db: Session, user: User, invoice_number: InvoiceNumber) -> dict[str, Any]:
    """Get one invoice in full: line items, GST, notes and links."""
    invoice = services.invoice_by_number(db, user, invoice_number)
    services.log(db, user.id, invoice, "claude", "Viewed")
    db.commit()
    return full(invoice)


@tool(WRITE)
def update_invoice(
    db: Session,
    user: User,
    invoice_number: InvoiceNumber,
    line_items: Annotated[
        LineItems | None, Field(description="Replaces every line item, so include the ones to keep")
    ] = None,
    due_date: Annotated[date | None, Field(description="New due date, YYYY-MM-DD")] = None,
    notes: Annotated[Notes | None, Field(description="New notes; an empty string removes them")] = None,
    gst_rate: GstRate | None = None,
    place_of_supply: Annotated[
        StateCode | None, Field(description="Override the place of supply (state code or name)")
    ] = None,
) -> dict[str, Any]:
    """Change an invoice that is not yet paid or cancelled. Leave out whatever should stay the same."""
    if all(v is None for v in (line_items, due_date, notes, gst_rate, place_of_supply)):
        raise HisaabError("Nothing to change. Pass line_items, due_date, notes, gst_rate or place_of_supply.")
    invoice = services.invoice_by_number(db, user, invoice_number)
    changes = services.update_invoice(
        db,
        user,
        invoice,
        "claude",
        line_items=line_items,
        due_date=due_date,
        notes=notes,
        gst_rate=gst_rate,
        place_of_supply=place_of_supply or None,
    )
    return {"changed": changes, **full(invoice)}


@tool(FINAL)
def mark_invoice_paid(db: Session, user: User, invoice_number: InvoiceNumber) -> dict[str, Any]:
    """Mark an invoice as paid, once the user confirms the money arrived. Cannot be undone."""
    invoice = services.invoice_by_number(db, user, invoice_number)
    services.mark_paid(db, invoice, "claude")
    return brief(invoice)


@tool(FINAL)
def cancel_invoice(db: Session, user: User, invoice_number: InvoiceNumber) -> dict[str, Any]:
    """Cancel an unpaid invoice. The client's link will say it is cancelled. Cannot be undone."""
    invoice = services.invoice_by_number(db, user, invoice_number)
    services.cancel(db, invoice, "claude")
    return brief(invoice)


@tool(READ)
def get_summary(db: Session, user: User) -> dict[str, Any]:
    """Get money owed, money overdue, money collected this month, and the biggest clients."""
    s = services.summarise(services.all_invoices(db, user))
    services.log(db, user.id, None, "claude", "Viewed the summary")
    db.commit()
    return {
        "outstanding": format_inr(s.outstanding),
        "outstanding_invoices": s.outstanding_count,
        "overdue": format_inr(s.overdue),
        "overdue_invoices": s.overdue_count,
        "collected_this_month": format_inr(s.collected_this_month),
        "payments_to_confirm": s.awaiting_confirmation,
        "top_clients": [
            {"client": name, "billed": format_inr(billed), "outstanding": format_inr(owed)}
            for name, billed, owed in s.top_clients
        ],
    }


@tool(FINAL)
def send_payment_reminder(db: Session, user: User, invoice_number: InvoiceNumber) -> dict[str, Any]:
    """Email the client a reminder with the invoice link. One a day at most; ask the user first."""
    invoice = services.invoice_by_number(db, user, invoice_number)
    reminders.send_now(db, invoice)
    return {"sent_to": invoice.client.email, **brief(invoice)}


def client_info(client) -> dict[str, Any]:
    return {
        "name": client.name,
        "email": client.email or None,
        "gstin": client.gstin or None,
        "state": state_name(client.state_code) or None,
        "address": client.address or None,
    }


@tool(READ)
def list_clients(db: Session, user: User) -> dict[str, Any]:
    """List the clients in the address book, with their email, GSTIN and state."""
    clients = services.clients_of(db, user)
    return {"count": len(clients), "clients": [client_info(c) for c in clients]}


@tool(WRITE)
def save_client(
    db: Session,
    user: User,
    name: Annotated[
        Name, Field(description="The client's name. An existing client with this name is updated.")
    ],
    email: Annotated[Email | None, Field(description="Where invoices and reminders go")] = None,
    gstin: Annotated[Gstin | None, Field(description="The client's GSTIN, if registered")] = None,
    state: Annotated[StateCode | None, Field(description="The client's state, if there is no GSTIN")] = None,
    address: Annotated[Address | None, Field(description="Billing address")] = None,
) -> dict[str, Any]:
    """Add a client to the address book, or update one. Leave out whatever should stay the same."""
    existing = services.find_client(db, user, name)
    data = ClientIn(
        name=name,
        email=email if email is not None else (existing.email if existing else ""),
        gstin=gstin if gstin is not None else (existing.gstin if existing else ""),
        address=address if address is not None else (existing.address if existing else ""),
        state_code=state if state is not None else (existing.state_code if existing else ""),
    )
    client = services.save_client(db, user, data, existing)
    return {"created": existing is None, **client_info(client)}


@tool(WRITE)
def create_recurring_invoice(
    db: Session,
    user: User,
    client_name: Annotated[Name, Field(description="Who is billed each period")],
    line_items: Annotated[LineItems, Field(description="What is billed each period")],
    frequency: Annotated[str, Field(pattern="^(weekly|monthly|quarterly|yearly)$")],
    start_date: Annotated[date, Field(description="Date of the first invoice, YYYY-MM-DD (today or later)")],
    gst_rate: GstRate = 0,
    due_in_days: Annotated[int, Field(ge=0, le=365)] = 15,
    notes: Notes | None = None,
    auto_send: Annotated[
        bool,
        Field(description="True: each invoice goes live at once. False: it waits as a draft for review."),
    ] = False,
) -> dict[str, Any]:
    """Set up an invoice that Hisaab issues automatically every week, month, quarter or year."""
    schedule = services.create_recurring(
        db,
        user,
        "claude",
        client_name=client_name,
        line_items=line_items,
        frequency=frequency,
        start_date=start_date,
        gst_rate=gst_rate,
        due_in_days=due_in_days,
        notes=notes or "",
        auto_send=auto_send,
    )
    issued = services.run_recurring(db, user=user)
    return {
        "client": schedule.client.name,
        "frequency": schedule.frequency,
        "next_issue_date": schedule.next_issue_date.isoformat(),
        "amount_each_time": format_inr(services.recurring_total(schedule, user)),
        "auto_send": schedule.auto_send,
        "issued_now": [i.number for i in issued],
        "manage_link": f"{PUBLIC_BASE_URL}/recurring",
    }


@tool(WRITE)
def update_business_profile(
    db: Session,
    user: User,
    business_name: Annotated[Name | None, Field(description="Shown at the top of invoices")] = None,
    upi_id: Annotated[
        Vpa | None,
        Field(description="Where clients pay, e.g. asha@okhdfcbank. Can only be set once here"),
    ] = None,
    gstin: Annotated[Gstin | None, Field(description="15-character GST number; also sets the state")] = None,
    state: Annotated[StateCode | None, Field(description="Where the business is, if it has no GSTIN")] = None,
    address: Annotated[Address | None, Field(description="Business address")] = None,
) -> dict[str, Any]:
    """Change the business details shown on every invoice. Leave out whatever should stay the same."""
    update = ProfileUpdate(
        business_name=business_name, upi_id=upi_id, gstin=gstin, state_code=state, address=address
    )
    if not update.model_dump(exclude_none=True):
        raise HisaabError("Nothing to change. Pass business_name, upi_id, gstin, state or address.")
    if update.upi_id and user.upi_id and update.upi_id != user.upi_id:
        # Text Claude reads (an email, a client's note) could trick it into swapping the UPI ID,
        # and every client would then pay a stranger. So a person has to make this change.
        audit.record(db, "upi_change_refused", user.id, None, "over MCP")
        db.commit()
        raise HisaabError(
            "For safety, a UPI ID that is already set can only be changed by the user, signed in at "
            f"{PUBLIC_BASE_URL}/settings. Nothing was changed."
        )
    services.update_profile(db, user, "claude", update)
    return {
        "business_name": user.business_name,
        "upi_id": user.upi_id or None,
        "gstin": user.gstin or None,
        "state": state_name(user.state_code) or None,
        "address": user.address or None,
    }


# --- HTTP endpoint -----------------------------------------------------------


class McpEndpoint:
    """ASGI app mounted at /mcp. The rest of the path is the user's connector token."""

    manager: StreamableHTTPSessionManager | None = None

    def start(self):
        """A fresh session manager, to be run for the lifetime of the app.

        Stateless, so a free host that sleeps and restarts never breaks a conversation.
        The SDK's localhost-only Host check stays off: the secret token is the guard.
        """
        self.manager = StreamableHTTPSessionManager(mcp._mcp_server, json_response=True, stateless=True)
        return self.manager.run()

    async def __call__(self, scope, receive, send):
        """POST /mcp with an OAuth bearer token, or POST /mcp/<connector-token> (the older links)."""
        if scope["type"] != "http":
            return
        path = scope["path"]
        token = path[len("/mcp") :].strip("/") if path.startswith("/mcp") else ""
        wait = limiter.check("mcp", audit.client_ip(Request(scope)))
        if wait is not None:
            response = JSONResponse(
                {"error": "Too many requests. Slow down."}, 429, headers={"Retry-After": str(wait)}
            )
            await response(scope, receive, send)
            return
        if token:
            user_id, read_only = await anyio.to_thread.run_sync(user_id_for_token, token), False
            unauthorized = JSONResponse(
                {"error": "Unknown or revoked connector link. Copy a current one from Hisaab Settings."}, 401
            )
        else:
            bearer = _bearer(scope)
            grant = await anyio.to_thread.run_sync(grant_for_bearer, bearer) if bearer else None
            user_id, read_only = grant or (None, False)
            error = "invalid_token" if bearer else None
            unauthorized = JSONResponse(
                {"error": "Sign in to Hisaab to use this connector."},
                401,
                headers={"WWW-Authenticate": oauth.www_authenticate(error)},
            )
        if user_id is None:
            response = unauthorized
        elif scope["method"] != "POST":
            # Nothing is ever pushed to the client, so there is no stream to open.
            response = JSONResponse({"error": "Use POST."}, 405, headers={"Allow": "POST"})
        else:
            response = self.manager.handle_request
            scope = {**scope, "hisaab_user_id": user_id, "hisaab_read_only": read_only}
        await response(scope, receive, send)


def _bearer(scope) -> str:
    for name, value in scope.get("headers", []):
        if name == b"authorization":
            scheme, _, credential = value.decode("latin-1").partition(" ")
            if scheme.lower() == "bearer":
                return credential.strip()
    return ""


def user_id_for_token(token: str) -> int | None:
    with SessionLocal() as db:
        return services.user_id_for_connector_token(db, token)


def grant_for_bearer(token: str) -> tuple[int, bool] | None:
    with SessionLocal() as db:
        return oauth.grant_for_bearer(db, token)


endpoint = McpEndpoint()
