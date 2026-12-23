"""Payment reminder emails, and the daily job that also issues recurring invoices.

Reminders go only to clients of users who switched them on in Settings, only for
invoices that are sent and unpaid, and each kind at most once per invoice (a unique
row in the reminders table), so running the job twice never sends twice.
"""

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import mail, push, services
from app.clock import format_date, today, utcnow
from app.config import DEMO_EMAIL, PUBLIC_BASE_URL
from app.models import Client, Invoice, Reminder, User
from app.money import format_inr
from app.validation import HisaabError

logger = logging.getLogger("hisaab.reminders")

# kind -> days relative to the due date when it is sent (negative: before)
MAX_PER_USER_PER_DAY = 25  # Brevo's free plan allows 300 a day for the whole server

SCHEDULE = {"due_soon": -2, "overdue_1": 1, "overdue_7": 7}


def reminder_kind(invoice: Invoice, on: date) -> str | None:
    """The latest reminder this invoice is due for today, if any."""
    days = (on - invoice.due_date).days
    due = [kind for kind, offset in SCHEDULE.items() if days >= offset]
    return due[-1] if due else None


def _message(invoice: Invoice, business: User, on: date) -> tuple[str, str, str]:
    link = f"{PUBLIC_BASE_URL}/i/{invoice.slug}"
    total = format_inr(invoice.totals.total)
    days = (on - invoice.due_date).days
    if days > 0:
        when = f"was due on {format_date(invoice.due_date)} ({days} day{'s' if days != 1 else ''} ago)"
    elif days == 0:
        when = "is due today"
    else:
        when = f"is due on {format_date(invoice.due_date)}"
    subject = f"Reminder: invoice {invoice.number} from {business.business_name} ({total})"
    text = (
        f"Hello {invoice.client.name},\n\nInvoice {invoice.number} for {total} {when}.\n"
        f"You can view it and pay by UPI here: {link}\n\n"
        f"If you have already paid, thank you, and please ignore this email.\n\n{business.business_name}"
    )
    html = (
        f"<p>Hello {escape(invoice.client.name)},</p><p>Invoice <strong>{escape(invoice.number)}</strong> "
        f'for <strong>{escape(total)}</strong> {escape(when)}.</p><p><a href="{link}">View and pay the '
        f"invoice</a></p><p>If you have already paid, thank you, and please ignore this email.</p>"
        f"<p>{escape(business.business_name)}</p>"
    )
    return subject, text, html


def over_daily_cap(db: Session, user_id: int) -> bool:
    """Anyone can sign up and type any address as a client's, so one account must not be able to
    send bulk mail in Hisaab's name or use up everyone's email allowance."""
    sent = db.scalar(
        select(func.count(Reminder.id))
        .join(Invoice, Invoice.id == Reminder.invoice_id)
        .where(Invoice.user_id == user_id, Reminder.sent_at > utcnow() - timedelta(days=1))
    )
    return (sent or 0) >= MAX_PER_USER_PER_DAY


def _send(db: Session, invoice: Invoice, kind: str, on: date) -> bool:
    business = invoice.user
    if not invoice.client.email or over_daily_cap(db, business.id):
        return False
    try:
        with db.begin_nested():
            db.add(Reminder(invoice_id=invoice.id, kind=kind, to_email=invoice.client.email))
    except IntegrityError:
        return False  # already sent
    subject, text, html = _message(invoice, business, on)
    if not mail.send(invoice.client.email, subject, text, html, reply_to=business.email):
        db.rollback()
        return False
    services.log(db, business.id, invoice, "system", "Reminder emailed", invoice.client.email)
    db.commit()
    return True


def send_due_reminders(db: Session, on: date | None = None) -> int:
    on = on or today()
    if not mail.enabled():
        return 0
    query = (
        select(Invoice)
        .join(User, User.id == Invoice.user_id)
        .join(Client, Client.id == Invoice.client_id)
        .where(
            User.reminders_enabled.is_(True),
            Invoice.status == "sent",
            Client.email != "",
            Invoice.due_date <= on + timedelta(days=-min(SCHEDULE.values())),
        )
    )
    sent = 0
    for invoice in list(db.scalars(query)):
        kind = reminder_kind(invoice, on)
        if kind and _send(db, invoice, kind, on):
            sent += 1
    return sent


def send_now(db: Session, invoice: Invoice) -> None:
    """A reminder the user asked for. At most one a day per invoice."""
    if not mail.enabled():
        raise HisaabError("Email isn't set up on this Hisaab server, so reminders can't be sent.")
    if invoice.status not in ("sent", "client_marked_paid"):
        raise HisaabError(f"{invoice.number} is {invoice.status}, so there is nothing to remind about.")
    if not invoice.client.email:
        raise HisaabError(f"Add an email address for {invoice.client.name} first.")
    since = utcnow() - timedelta(hours=20)
    recent = db.scalar(
        select(func.count(Reminder.id)).where(
            Reminder.invoice_id == invoice.id, Reminder.kind.startswith("manual"), Reminder.sent_at > since
        )
    )
    if recent:
        raise HisaabError("A reminder for this invoice already went out today.")
    if invoice.user.email == DEMO_EMAIL:
        raise HisaabError("The demo account is shared, so it can't send email.")
    if over_daily_cap(db, invoice.user_id):
        raise HisaabError(f"You've reached today's limit of {MAX_PER_USER_PER_DAY} reminder emails.")
    count = db.scalar(select(func.count(Reminder.id)).where(Reminder.invoice_id == invoice.id)) or 0
    if not _send(db, invoice, f"manual-{count + 1}", today()):
        raise HisaabError("The reminder could not be sent. Try again later.")


@dataclass
class DailyResult:
    invoices_issued: int
    reminders_sent: int
    pushes_sent: int = 0


def run_daily(db: Session, on: date | None = None) -> DailyResult:
    issued = services.run_recurring(db, on)
    sent = send_due_reminders(db, on)
    pushed = push.notify_overdue(db, on)
    logger.info(
        "Daily job: %s recurring invoices issued, %s reminders sent, %s phone notices sent",
        len(issued),
        sent,
        pushed,
    )
    return DailyResult(len(issued), sent, pushed)
