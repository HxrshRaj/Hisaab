"""Everything that reads or changes invoices. The web app and the MCP tools both go through here."""

import hashlib
import json
import secrets
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clock import IST, format_date, today, utcnow
from app.gst import financial_year, fy_label, number_prefix, state_name, state_of_gstin, tax_split
from app.models import (
    AWAITING_PAYMENT,
    FREQUENCIES,
    ActivityLog,
    Client,
    ConnectorToken,
    Invoice,
    LineItem,
    RecurringInvoice,
    User,
)
from app.money import format_inr, rupees_to_paise  # noqa: F401  (re-exported for the MCP tools)
from app.validation import ClientIn, HisaabError, LineItemIn, ProfileUpdate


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


def find_by_idempotency_key(db: Session, user: User, key: str) -> Invoice | None:
    return db.scalar(select(Invoice).where(Invoice.user_id == user.id, Invoice.idempotency_key == key))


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


def find_client(db: Session, user: User, name: str) -> Client | None:
    for client in clients_of(db, user):
        if client.name.casefold() == name.casefold():
            return client
    return None


def find_or_create_client(db: Session, user: User, name: str) -> Client:
    client = find_client(db, user, name)
    if client is None:
        client = Client(user_id=user.id, name=name, email="", gstin="", address="", state_code="")
        db.add(client)
        db.flush()
    return client


def next_number(db: Session, user: User, issue_date: date) -> str:
    """The next serial in the issue date's financial year (April to March), e.g. HSB-2026-27-0007."""
    prefix = number_prefix(issue_date)
    query = select(Invoice.number).where(Invoice.user_id == user.id, Invoice.number.startswith(prefix))
    last = max((int(number.removeprefix(prefix)) for number in db.scalars(query)), default=0)
    return f"{prefix}{last + 1:04d}"


def supplier_state(user: User) -> str:
    return state_of_gstin(user.gstin) or user.state_code


def _apply_tax(invoice: Invoice, user: User, place_of_supply: str) -> None:
    """Fix the supplier's state and the place of supply, and choose CGST+SGST or IGST."""
    invoice.supplier_state = supplier_state(user)
    invoice.place_of_supply = place_of_supply or invoice.supplier_state
    invoice.tax_kind = tax_split(invoice.supplier_state, invoice.place_of_supply, invoice.gst_rate).kind


def client_state_code(client: Client) -> str:
    return state_of_gstin(client.gstin) or client.state_code


def _line_items(items: list[LineItemIn]) -> list[LineItem]:
    return [
        LineItem(
            description=item.description,
            quantity=item.quantity,
            unit_price_paise=rupees_to_paise(item.unit_price_rupees),
            position=position,
            hsn_sac=item.hsn_sac,
        )
        for position, item in enumerate(items)
    ]


def gst_warnings(user: User, invoice: Invoice) -> list[str]:
    """Things a GST officer would query. Shown to the user and returned to Claude; never blocking."""
    warnings = []
    if invoice.gst_rate and not user.gstin:
        warnings.append(
            "GST is charged but your business profile has no GSTIN. Only GST-registered "
            "businesses may charge GST: add your GSTIN in Settings, or set GST to 0%."
        )
    if invoice.gst_rate and not invoice.supplier_state:
        warnings.append(
            "Your state is unknown, so CGST + SGST was assumed. Add your GSTIN or state in Settings."
        )
    if invoice.gst_rate and user.gstin and any(not item.hsn_sac for item in invoice.items):
        warnings.append("Some line items have no HSN/SAC code. GST invoices should show one per item.")
    return warnings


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
    client_state: str | None = None,
    place_of_supply: str = "",
    status: str = "draft",
    issue_date: date | None = None,
    idempotency_key: str | None = None,
    recurring: tuple[int, str] | None = None,
) -> Invoice:
    """Create an invoice. With an idempotency_key, a repeat call returns the first invoice instead."""
    if idempotency_key:
        existing = db.scalar(
            select(Invoice).where(Invoice.user_id == user.id, Invoice.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return existing
    issue_date = issue_date or today()
    if due_date < issue_date:
        raise HisaabError("The due date cannot be before the issue date.")
    client = find_or_create_client(db, user, client_name)
    _update_client(client, client_email, client_gstin, client_address, client_state)

    for attempt in range(5):
        invoice = Invoice(
            user_id=user.id,
            client_id=client.id,
            number=next_number(db, user, issue_date),
            slug=secrets.token_urlsafe(16),
            issue_date=issue_date,
            due_date=due_date,
            status=status,
            notes=notes,
            gst_rate=gst_rate,
            created_by=actor,
            items=_line_items(line_items),
            idempotency_key=idempotency_key,
            recurring_id=recurring[0] if recurring else None,
            recurring_period=recurring[1] if recurring else None,
        )
        _apply_tax(invoice, user, place_of_supply or client_state_code(client))
        _require_positive_total(invoice)
        try:
            with db.begin_nested():
                db.add(invoice)
            break
        except IntegrityError:
            if idempotency_key or recurring:
                # The same request arrived twice at once; the other copy won, so return it.
                found = _find_duplicate(db, user, idempotency_key, recurring)
                if found is not None:
                    return found
            # Another request took this number at the same moment; take the next one.
            if attempt == 4:
                raise
    log(db, user.id, invoice, actor, "Created", f"{client.name}, {format_inr(invoice.totals.total)}")
    db.commit()
    return invoice


def _find_duplicate(
    db: Session, user: User, idempotency_key: str | None, recurring: tuple[int, str] | None
) -> Invoice | None:
    query = select(Invoice).where(Invoice.user_id == user.id)
    if idempotency_key:
        return db.scalar(query.where(Invoice.idempotency_key == idempotency_key))
    if recurring:
        return db.scalar(
            query.where(Invoice.recurring_id == recurring[0], Invoice.recurring_period == recurring[1])
        )
    return None


def _update_client(
    client: Client, email: str | None, gstin: str | None, address: str | None, state: str | None = None
) -> bool:
    changed = False
    if gstin:
        state = gstin[:2]
    fields = (("email", email), ("gstin", gstin), ("address", address), ("state_code", state))
    for field, value in fields:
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
    client_state: str | None = None,
    place_of_supply: str | None = None,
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
    if _update_client(invoice.client, client_email, client_gstin, client_address, client_state):
        changes.append("client details")
    if line_items is not None:
        new_items = _line_items(line_items)

        def key(item: LineItem):
            return (item.description, item.quantity, item.unit_price_paise, item.hsn_sac)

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
    old_place = invoice.place_of_supply
    wanted_place = place_of_supply or client_state_code(invoice.client) or invoice.place_of_supply
    _apply_tax(invoice, user, wanted_place)
    if invoice.place_of_supply != old_place:
        changes.append(f"place of supply to {state_name(invoice.place_of_supply) or 'unknown'}")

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


def hash_secret(secret: str) -> str:
    """Secrets here are 256-bit random values, so a plain SHA-256 is enough to store them safely."""
    return hashlib.sha256(secret.encode()).hexdigest()


def create_connector_token(db: Session, user: User, label: str = "Claude") -> str:
    """Make a new MCP link secret. Returns it in full; only its hash is kept."""
    token = new_token()
    label = " ".join(label.split())[:60] or "Claude"
    db.add(ConnectorToken(user_id=user.id, label=label, token_hash=hash_secret(token), hint=token[-4:]))
    log(db, user.id, None, "human", "Created connector link", label)
    db.commit()
    return token


def connector_tokens(db: Session, user: User) -> list[ConnectorToken]:
    query = select(ConnectorToken).where(
        ConnectorToken.user_id == user.id, ConnectorToken.revoked_at.is_(None)
    )
    return list(db.scalars(query.order_by(ConnectorToken.id)))


def revoke_connector_token(db: Session, user: User, token_id: int) -> ConnectorToken:
    token = db.scalar(
        select(ConnectorToken).where(
            ConnectorToken.id == token_id,
            ConnectorToken.user_id == user.id,
            ConnectorToken.revoked_at.is_(None),
        )
    )
    if token is None:
        raise HisaabError("That connector link does not exist or is already revoked.")
    token.revoked_at = utcnow()
    log(db, user.id, None, "human", "Revoked connector link", token.label)
    db.commit()
    return token


def regenerate_token(db: Session, user: User) -> str:
    """Revoke every connector link and make one new one."""
    now = utcnow()
    db.execute(
        update(ConnectorToken)
        .where(ConnectorToken.user_id == user.id, ConnectorToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    user.connector_token = new_token()  # keep the legacy column unusable as well
    log(db, user.id, None, "human", "Regenerated connector link")
    db.commit()
    return create_connector_token(db, user, "Claude")


def user_id_for_connector_token(db: Session, token: str) -> int | None:
    row = db.scalar(
        select(ConnectorToken).where(
            ConnectorToken.token_hash == hash_secret(token), ConnectorToken.revoked_at.is_(None)
        )
    )
    if row is None:
        return None
    now = utcnow()
    # Record use at most once a minute, so busy conversations don't write on every call.
    if row.last_used_at is None or now - row.last_used_at > timedelta(minutes=1):
        row.last_used_at = now
        db.commit()
    return row.user_id


# --- Address book --------------------------------------------------------------


def client_by_id(db: Session, user: User, client_id: int) -> Client | None:
    return db.scalar(select(Client).where(Client.id == client_id, Client.user_id == user.id))


def save_client(db: Session, user: User, data: ClientIn, client: Client | None = None) -> Client:
    clash = find_client(db, user, data.name)
    if clash is not None and clash is not client:
        raise HisaabError(f"You already have a client called {clash.name}.")
    if client is None:
        client = Client(user_id=user.id, name=data.name)
        db.add(client)
    client.name = data.name
    _update_client(client, data.email, data.gstin, data.address, data.state_code)
    db.commit()
    return client


def invoice_count(db: Session, client: Client) -> int:
    return db.scalar(select(func.count(Invoice.id)).where(Invoice.client_id == client.id)) or 0


def delete_client(db: Session, user: User, client: Client) -> None:
    if invoice_count(db, client) or db.scalar(
        select(func.count(RecurringInvoice.id)).where(RecurringInvoice.client_id == client.id)
    ):
        raise HisaabError(f"{client.name} has invoices, so they stay in the address book.")
    db.delete(client)
    db.commit()


# --- Recurring invoices --------------------------------------------------------


def add_months(day: date, months: int) -> date:
    """Same day of the month, clamped: 31 Jan + 1 month -> 28/29 Feb."""
    month_index = day.month - 1 + months
    year, month = day.year + month_index // 12, month_index % 12 + 1
    for candidate in (day.day, 30, 29, 28):
        try:
            return date(year, month, candidate)
        except ValueError:
            continue
    raise AssertionError("unreachable")


def advance(day: date, frequency: str, anchor_day: int | None = None) -> date:
    if frequency == "weekly":
        return day + timedelta(days=7)
    months = {"monthly": 1, "quarterly": 3, "yearly": 12}[frequency]
    nxt = add_months(day, months)
    if anchor_day and nxt.day != anchor_day:
        # Get back to e.g. the 31st after passing through a short month.
        try:
            nxt = nxt.replace(day=anchor_day)
        except ValueError:
            pass
    return nxt


def period_key(day: date, frequency: str) -> str:
    """A label for the period an issue date belongs to, used to issue each period only once."""
    if frequency == "weekly":
        year, week, _ = day.isocalendar()
        return f"{year}-W{week:02d}"
    return day.isoformat()


def create_recurring(
    db: Session,
    user: User,
    actor: str,
    *,
    client_name: str,
    line_items: list[LineItemIn],
    frequency: str,
    start_date: date,
    gst_rate: int = 0,
    due_in_days: int = 15,
    notes: str = "",
    auto_send: bool = False,
) -> RecurringInvoice:
    if frequency not in FREQUENCIES:
        raise HisaabError(f"frequency must be one of {', '.join(FREQUENCIES)}.")
    if start_date < today():
        raise HisaabError("The first invoice date cannot be in the past.")
    client = find_or_create_client(db, user, client_name)
    schedule = RecurringInvoice(
        user_id=user.id,
        client_id=client.id,
        items_json=json.dumps([item.model_dump(mode="json") for item in line_items]),
        gst_rate=gst_rate,
        notes=notes,
        frequency=frequency,
        next_issue_date=start_date,
        due_in_days=due_in_days,
        auto_send=auto_send,
    )
    db.add(schedule)
    db.flush()
    log(db, user.id, None, actor, "Created recurring invoice", f"{client.name}, {frequency}")
    db.commit()
    return schedule


def recurring_of(db: Session, user: User) -> list[RecurringInvoice]:
    query = select(RecurringInvoice).where(RecurringInvoice.user_id == user.id)
    return list(db.scalars(query.order_by(RecurringInvoice.id)))


def recurring_items(schedule: RecurringInvoice) -> list[LineItemIn]:
    return [LineItemIn.model_validate(item) for item in json.loads(schedule.items_json)]


def recurring_total(schedule: RecurringInvoice, user: User) -> int:
    from app.money import compute_totals

    lines = [(i.quantity, rupees_to_paise(i.unit_price_rupees)) for i in recurring_items(schedule)]
    split = tax_split(supplier_state(user), client_state_code(schedule.client), schedule.gst_rate)
    inter = split.kind == "inter"
    return compute_totals(lines, schedule.gst_rate, inter_state=inter).total


def stop_recurring(db: Session, user: User, schedule: RecurringInvoice) -> None:
    schedule.active = False
    log(db, user.id, None, "human", "Stopped recurring invoice", schedule.client.name)
    db.commit()


def run_recurring(db: Session, on: date | None = None, user: User | None = None) -> list[Invoice]:
    """Issue every invoice whose date has come. Safe to run any number of times a day.

    Each period is stored on the invoice (recurring_id + recurring_period, unique), so a
    second run, or two runs at once, never issue the same period twice. Catches up on
    missed periods (the free host may have been asleep), at most 12 per schedule per run.
    """
    on = on or today()
    query = select(RecurringInvoice).where(
        RecurringInvoice.active.is_(True), RecurringInvoice.next_issue_date <= on
    )
    if user is not None:
        query = query.where(RecurringInvoice.user_id == user.id)
    issued = []
    for schedule in list(db.scalars(query)):
        owner = db.get(User, schedule.user_id)
        anchor = schedule.next_issue_date.day
        for _ in range(12):
            if schedule.next_issue_date > on:
                break
            issue_on = schedule.next_issue_date
            invoice = create_invoice(
                db,
                owner,
                "system",
                client_name=schedule.client.name,
                line_items=recurring_items(schedule),
                due_date=issue_on + timedelta(days=schedule.due_in_days),
                gst_rate=schedule.gst_rate,
                notes=schedule.notes,
                status="sent" if schedule.auto_send else "draft",
                issue_date=issue_on,
                recurring=(schedule.id, period_key(issue_on, schedule.frequency)),
            )
            issued.append(invoice)
            schedule.next_issue_date = advance(issue_on, schedule.frequency, anchor)
            schedule.last_issued_at = utcnow()
            db.commit()
    return issued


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
    paid_this_fy: int = 0
    paid_this_fy_count: int = 0
    fy: str = ""


def summarise(invoices: list[Invoice]) -> Summary:
    now = today()
    awaiting = [i for i in invoices if i.status in AWAITING_PAYMENT]
    overdue = [i for i in awaiting if i.is_overdue]
    collected = []
    paid_fy = []
    fy_now = financial_year(now)
    billed: dict[str, int] = defaultdict(int)
    owed: dict[str, int] = defaultdict(int)
    for invoice in invoices:
        if invoice.status == "paid" and invoice.paid_at:
            paid_on = invoice.paid_at.astimezone(IST)
            if (paid_on.year, paid_on.month) == (now.year, now.month):
                collected.append(invoice)
            if financial_year(paid_on.date()) == fy_now:
                paid_fy.append(invoice)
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
        paid_this_fy=total(paid_fy),
        paid_this_fy_count=len(paid_fy),
        fy=fy_label(now),
    )


def recent_activity(db: Session, user: User, limit: int = 8) -> list[ActivityLog]:
    query = select(ActivityLog).where(ActivityLog.user_id == user.id).order_by(ActivityLog.id.desc())
    return list(db.scalars(query.limit(limit)))
