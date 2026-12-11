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
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse

from app import services
from app.clock import today
from app.config import PUBLIC_BASE_URL
from app.db import SessionLocal
from app.models import Invoice, User
from app.money import format_inr
from app.validation import (
    Address,
    Email,
    Gstin,
    GstRate,
    HisaabError,
    LineItems,
    Name,
    Notes,
    ProfileUpdate,
    StatusFilter,
    Vpa,
    friendly_errors,
)

logger = logging.getLogger("hisaab.mcp")

INSTRUCTIONS = """\
Hisaab keeps invoices with UPI payment links for an Indian freelancer or small agency.
Amounts are in Indian rupees. Prices are before GST: pass gst_rate and Hisaab adds the tax.
If the user gives a GST-inclusive price, work out the pre-GST price first.
Hisaab calculates every total, so report the totals it returns rather than your own.
After creating an invoice, give the user the public_link to send to their client and the edit_link.
Confirm with the user before marking an invoice paid or cancelling it.
"""

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
FINAL = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

InvoiceNumber = Annotated[str, Field(description="Invoice number, e.g. HSB-2026-0001")]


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
            user_id = ctx.request_context.request.scope["hisaab_user_id"]

            def work():
                with SessionLocal() as db:
                    return fn(db, db.get(User, user_id), **kwargs)

            return await anyio.to_thread.run_sync(work)

        del wrapper.__wrapped__
        wrapper.__signature__ = signature
        wrapper.__annotations__ = {p.name: p.annotation for p in signature.parameters.values()} | {
            "return": signature.return_annotation
        }
        mcp.add_tool(wrapper, annotations=annotations)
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
        "edit_link": f"{PUBLIC_BASE_URL}/invoices/{invoice.id}",
    }


def full(invoice: Invoice) -> dict[str, Any]:
    totals = invoice.totals
    return {
        **brief(invoice),
        "client_email": invoice.client.email or None,
        "issue_date": invoice.issue_date.isoformat(),
        "line_items": [
            {
                "description": item.description,
                "quantity": f"{item.quantity.normalize():f}",
                "unit_price": format_inr(item.unit_price_paise),
                "amount": format_inr(item.amount_paise),
            }
            for item in invoice.items
        ],
        "subtotal": format_inr(totals.subtotal),
        "gst_rate": invoice.gst_rate,
        "cgst": format_inr(totals.cgst),
        "sgst": format_inr(totals.sgst),
        "notes": invoice.notes or None,
        "created_by": invoice.created_by,
        **links(invoice),
    }


# --- Tools -------------------------------------------------------------------


@tool(WRITE)
def create_invoice(
    db: Session,
    user: User,
    client_name: Annotated[Name, Field(description="Who is being billed. New clients are added for you.")],
    line_items: Annotated[LineItems, Field(description="What is being billed, one entry per item")],
    due_in_days: Annotated[int, Field(ge=0, le=365, description="Days from today until payment is due")] = 15,
    gst_rate: GstRate = 0,
    notes: Annotated[Notes | None, Field(description="Shown to the client on the invoice")] = None,
    client_email: Annotated[Email | None, Field(description="The client's email, if known")] = None,
) -> dict[str, Any]:
    """Create an invoice and get a public link with a UPI QR code to send to the client.

    The link is live straight away. Prices are in rupees before GST.
    """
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
        status="sent",
    )
    result = full(invoice)
    if not user.upi_id:
        result["warning"] = (
            "No UPI ID is set, so the client cannot pay from the link yet. "
            "Ask the user for their UPI ID and save it with update_business_profile."
        )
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
) -> dict[str, Any]:
    """Change an invoice that is not yet paid or cancelled. Leave out whatever should stay the same."""
    if line_items is None and due_date is None and notes is None and gst_rate is None:
        raise HisaabError("Nothing to change. Pass line_items, due_date, notes or gst_rate.")
    invoice = services.invoice_by_number(db, user, invoice_number)
    changes = services.update_invoice(
        db, user, invoice, "claude", line_items=line_items, due_date=due_date, notes=notes, gst_rate=gst_rate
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


@tool(WRITE)
def update_business_profile(
    db: Session,
    user: User,
    business_name: Annotated[Name | None, Field(description="Shown at the top of invoices")] = None,
    upi_id: Annotated[Vpa | None, Field(description="Where clients pay, e.g. asha@okhdfcbank")] = None,
    gstin: Annotated[Gstin | None, Field(description="15-character GST number")] = None,
    address: Annotated[Address | None, Field(description="Business address")] = None,
) -> dict[str, Any]:
    """Change the business details shown on every invoice. Leave out whatever should stay the same."""
    update = ProfileUpdate(business_name=business_name, upi_id=upi_id, gstin=gstin, address=address)
    if not update.model_dump(exclude_none=True):
        raise HisaabError("Nothing to change. Pass business_name, upi_id, gstin or address.")
    services.update_profile(db, user, "claude", update)
    return {
        "business_name": user.business_name,
        "upi_id": user.upi_id or None,
        "gstin": user.gstin or None,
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
        if scope["type"] != "http":
            return
        token = scope["path"].removeprefix(scope.get("root_path", "")).strip("/")
        user_id = await anyio.to_thread.run_sync(user_id_for_token, token) if token else None
        if user_id is None:
            response = JSONResponse(
                {"error": "Unknown connector link. Copy the current one from Hisaab Settings."}, 401
            )
        elif scope["method"] != "POST":
            # Nothing is ever pushed to the client, so there is no stream to open.
            response = JSONResponse({"error": "Use POST."}, 405, headers={"Allow": "POST"})
        else:
            response = self.manager.handle_request
            scope = {**scope, "hisaab_user_id": user_id}
        await response(scope, receive, send)


def user_id_for_token(token: str) -> int | None:
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.connector_token == token))


endpoint = McpEndpoint()
