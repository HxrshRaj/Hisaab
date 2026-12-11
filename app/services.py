"""Everything that reads or changes invoices. The web app and the MCP tools both go through here."""

import secrets
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clock import IST, format_date, today, utcnow
from app.models import AWAITING_PAYMENT, ActivityLog, Client, Invoice, LineItem, User
from app.money import format_inr, rupees_to_paise
from app.validation import HisaabError, LineItemIn, ProfileUpdate


def log(
    db: Session, user_id: int, invoice: Invoice | None, actor: str, action: str, detail: str = ""
) -> None:
    db.add(
        ActivityLog(
            user_id=user_id,
            invoice_id=invoice.id if invoice else None,
            actor=actor,
            action=action,
            detail=detail,
        )
    )


# --- Lookups -----------------------------------------------------------------


def all_invoices(db: Session, user: User) -> list[Invoice]:
    query = select(Invoice).where(Invoice.user_id == user.id).order_by(Invoice.id.desc())
    return list(db.scalars(query))


def invoice_by_id(db: Session, user: User, invoice_id: int) -> Invoice | None:
    return db.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.user_id == user.id))


def invoice_by_number(db: Session, user: User, number: str) -> Invoice:
    query = select(Invoice).where(Invoice.user_id == user.id, Invoice.number == number.strip().upper())
    invoice = db.scalar(query)
    if invoice is None:
        raise HisaabError(f"No invoice numbered {number!r}. Use list_invoices to see the numbers that exist.")
    return invoice


def invoice_by_slug(db: Session, slug: str) -> Invoice | None:
    return db.scalar(select(Invoice).where(Invoice.slug == slug))


def clients_of(db: Session, user: User) -> list[Client]:
    return list(db.scalars(select(Client).where(Client.user_id == user.id).order_by(Client.name)))


def filter_invoices(
    invoices: list[Invoice], status: str | None = None, client_name: str | None = None
) -> list[Invoice]:
    if status == "overdue":
        invoices = [i for i in invoices if i.is_overdue]
    elif status:
        invoices = [i for i in invoices if i.status == status]
    if client_name and client_name.strip():
        wanted = client_name.strip().casefold()
        invoices = [i for i in invoices if wanted in i.client.name.casefold()]
    return invoices


# --- Creating and editing ----------------------------------------------------


def find_or_create_client(db: Session, user: User, name: str) -> Client:
    for client in clients_of(db, user):
        if client.name.casefold() == name.casefold():
            return client
    client = Client(user_id=user.id, name=name, email="", gstin="", address="")
    db.add(client)
    db.flush()
    return client


def next_number(db: Session, user: User, year: int) -> str:
    prefix = f"HSB-{year}-"
    query = select(Invoice.number).where(Invoice.user_id == user.id, Invoice.number.startswith(prefix))
    last = max((int(number.removeprefix(prefix)) for number in db.scalars(query)), default=0)
    return f"{prefix}{last + 1:04d}"


def _line_items(items: list[LineItemIn]) -> list[LineItem]:
    return [
        LineItem(
            description=item.description,
            quantity=item.quantity,
            unit_price_paise=rupees_to_paise(item.unit_price_rupees),
            position=position,
        )
        for position, item in enumerate(items)
    ]


def _require_positive_total(invoice: Invoice) -> None:
    if invoice.totals.total <= 0:
        raise HisaabError("The invoice total must be more than ₹0. Check the quantities and prices.")


def create_invoice(
    db: Session,
    user: User,
    actor: str,
    *,
    client_name: str,
    line_items: list[LineItemIn],
    due_date: date,
    gst_rate: int = 0,
    notes: str = "",
    client_email: str | None = None,
    client_gstin: str | None = None,
    client_address: str | None = None,
    status: str = "draft",
    issue_date: date | None = None,
) -> Invoice:
    issue_date = issue_date or today()
    if due_date < issue_date:
        raise HisaabError("The due date cannot be before the issue date.")
    client = find_or_create_client(db, user, client_name)
    _update_client(client, client_email, client_gstin, client_address)

    for attempt in range(5):
        invoice = Invoice(
            user_id=user.id,
            client_id=client.id,
            number=next_number(db, user, issue_date.year),
            slug=secrets.token_urlsafe(16),
            issue_date=issue_date,
            due_date=due_date,
            status=status,
            notes=notes,
            gst_rate=gst_rate,
            created_by=actor,
            items=_line_items(line_items),
        )
        _require_positive_total(invoice)
        try:
            with db.begin_nested():
                db.add(invoice)
            break
        except IntegrityError:
            # Another request took this number at the same moment; take the next one.
            if attempt == 4:
                raise
    log(db, user.id, invoice, actor, "Created", f"{client.name}, {format_inr(invoice.totals.total)}")
    db.commit()
    return invoice


def _update_client(client: Client, email: str | None, gstin: str | None, address: str | None) -> bool:
    changed = False
    for field, value in (("email", email), ("gstin", gstin), ("address", address)):
        if value is not None and value != getattr(client, field):
            setattr(client, field, value)
            changed = True
    return changed


def update_invoice(
    db: Session,
    user: User,
    invoice: Invoice,
    actor: str,
    *,
    client_name: str | None = None,
    client_email: str | None = None,
    client_gstin: str | None = None,
    client_address: str | None = None,
    line_items: list[LineItemIn] | None = None,
    gst_rate: int | None = None,
    due_date: date | None = None,
    notes: str | None = None,
) -> list[str]:
    """Apply the given changes and return a description of each one that changed something."""
    if not invoice.is_editable:
        raise HisaabError(f"{invoice.number} is {invoice.status}, so it can no longer be edited.")
    if due_date is not None and due_date < invoice.issue_date:
        raise HisaabError("The due date cannot be before the issue date.")

    old_total = invoice.totals.total
    changes = []
    if client_name is not None and client_name.casefold() != invoice.client.name.casefold():
        invoice.client = find_or_create_client(db, user, client_name)
        changes.append(f"client to {invoice.client.name}")
    if _update_client(invoice.client, client_email, client_gstin, client_address):
        changes.append("client details")
    if line_items is not None:
        new_items = _line_items(line_items)

        def key(item: LineItem):
            return (item.description, item.quantity, item.unit_price_paise)

        if [key(i) for i in new_items] != [key(i) for i in invoice.items]:
            invoice.items = new_items
            changes.append("line items")
    if gst_rate is not None and gst_rate != invoice.gst_rate:
        invoice.gst_rate = gst_rate
        changes.append(f"GST to {gst_rate}%")
    if due_date is not None and due_date != invoice.due_date:
        invoice.due_date = due_date
        changes.append(f"due date to {format_date(due_date)}")
    if notes is not None and notes != invoice.notes:
        invoice.notes = notes
        changes.append("notes")

    _require_positive_total(invoice)
    if changes:
        invoice.updated_at = utcnow()
        detail = "Changed " + ", ".join(changes)
        if invoice.totals.total != old_total:
            detail += f". Total {format_inr(old_total)} → {format_inr(invoice.totals.total)}"
        log(db, user.id, invoice, actor, "Edited", detail)
    db.commit()
    return changes


# --- Status changes ----------------------------------------------------------


def _move(db: Session, invoice: Invoice, actor: str, status: str, action: str, detail: str = "") -> None:
    invoice.status = status
    invoice.updated_at = utcnow()
    log(db, invoice.user_id, invoice, actor, action, detail)
    db.commit()


def mark_sent(db: Session, invoice: Invoice, actor: str) -> None:
    if invoice.status != "draft":
        raise HisaabError(f"{invoice.number} has already left draft.")
    _move(db, invoice, actor, "sent", "Marked as sent", "The public link is now live")


def mark_paid(db: Session, invoice: Invoice, actor: str) -> None:
    if not invoice.is_editable:
        raise HisaabError(f"{invoice.number} is already {invoice.status}.")
    invoice.paid_at = utcnow()
    _move(db, invoice, actor, "paid", "Marked as paid", format_inr(invoice.totals.total))


def cancel(db: Session, invoice: Invoice, actor: str) -> None:
    if not invoice.is_editable:
        raise HisaabError(f"{invoice.number} is already {invoice.status}, so it cannot be cancelled.")
    _move(db, invoice, actor, "cancelled", "Cancelled")


def client_mark_paid(db: Session, invoice: Invoice) -> None:
    """The client says they paid. Clicking twice is harmless."""
    if invoice.status == "sent":
        _move(db, invoice, "client", "client_marked_paid", "Marked as paid", "Waiting for confirmation")


def payment_not_received(db: Session, invoice: Invoice, actor: str) -> None:
    if invoice.status != "client_marked_paid":
        raise HisaabError(f"{invoice.number} has no reported payment to reject.")
    _move(db, invoice, actor, "sent", "Reported payment not received")


# --- Profile and connector ---------------------------------------------------


def update_profile(db: Session, user: User, actor: str, update: ProfileUpdate) -> list[str]:
    changed = []
    for field, value in update.model_dump(exclude_none=True).items():
        if value != getattr(user, field):
            setattr(user, field, value)
            changed.append(field.replace("_", " "))
    if changed:
        log(db, user.id, None, actor, "Updated business profile", ", ".join(changed))
    db.commit()
    return changed


def new_token() -> str:
    return secrets.token_urlsafe(32)


def regenerate_token(db: Session, user: User) -> None:
    user.connector_token = new_token()
    log(db, user.id, None, "human", "Regenerated connector link")
    db.commit()


# --- Summary -----------------------------------------------------------------


@dataclass
class Summary:
    outstanding: int
    outstanding_count: int
    overdue: int
    overdue_count: int
    collected_this_month: int
    collected_count: int
    awaiting_confirmation: int
    top_clients: list[tuple[str, int, int]]  # name, billed, still outstanding


def summarise(invoices: list[Invoice]) -> Summary:
    now = today()
    awaiting = [i for i in invoices if i.status in AWAITING_PAYMENT]
    overdue = [i for i in awaiting if i.is_overdue]
    collected = []
    billed: dict[str, int] = defaultdict(int)
    owed: dict[str, int] = defaultdict(int)
    for invoice in invoices:
        if invoice.status == "paid" and invoice.paid_at:
            paid_on = invoice.paid_at.astimezone(IST)
            if (paid_on.year, paid_on.month) == (now.year, now.month):
                collected.append(invoice)
        if invoice.status in (*AWAITING_PAYMENT, "paid"):
            billed[invoice.client.name] += invoice.totals.total
        if invoice.status in AWAITING_PAYMENT:
            owed[invoice.client.name] += invoice.totals.total

    def total(group: list[Invoice]) -> int:
        return sum(i.totals.total for i in group)

    top = sorted(billed.items(), key=lambda pair: -pair[1])[:5]
    return Summary(
        outstanding=total(awaiting),
        outstanding_count=len(awaiting),
        overdue=total(overdue),
        overdue_count=len(overdue),
        collected_this_month=total(collected),
        collected_count=len(collected),
        awaiting_confirmation=sum(i.status == "client_marked_paid" for i in awaiting),
        top_clients=[(name, amount, owed[name]) for name, amount in top],
    )


def recent_activity(db: Session, user: User, limit: int = 8) -> list[ActivityLog]:
    query = select(ActivityLog).where(ActivityLog.user_id == user.id).order_by(ActivityLog.id.desc())
    return list(db.scalars(query.limit(limit)))
