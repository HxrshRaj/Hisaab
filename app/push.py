"""Phone notifications for overdue invoices, through Expo's free push service.

Behind the PUSH_ENABLED flag. The daily job tells the business owner when an invoice
becomes overdue and again a week later, once each. No amounts or client details beyond
the name are sent, because the message passes through Expo, Google and Apple.
"""

import logging
from datetime import date

import httpx
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import config
from app.clock import today
from app.models import Invoice, PushDevice, PushNotice

logger = logging.getLogger("hisaab.push")

EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
BATCH = 100  # Expo's limit per request
STAGES = {"overdue_1": 1, "overdue_7": 7}  # kind -> days past the due date
MAX_DEVICES = 10


def register(db: Session, user_id: int, token: str, platform: str) -> None:
    """Remember this phone. If someone else signed in on it before, it moves to the new account."""
    device = db.scalar(select(PushDevice).where(PushDevice.token == token))
    if device is None:
        db.add(PushDevice(user_id=user_id, token=token, platform=platform))
    else:
        device.user_id, device.platform = user_id, platform
    db.flush()
    newest = select(PushDevice.id).where(PushDevice.user_id == user_id).order_by(PushDevice.id.desc())
    keep = list(db.scalars(newest.limit(MAX_DEVICES)))
    db.execute(delete(PushDevice).where(PushDevice.user_id == user_id, PushDevice.id.not_in(keep)))
    db.commit()


def unregister(db: Session, user_id: int, token: str) -> None:
    db.execute(delete(PushDevice).where(PushDevice.user_id == user_id, PushDevice.token == token))
    db.commit()


def post_to_expo(messages: list[dict]) -> list[dict]:
    """Send up to 100 messages. Returns Expo's ticket for each, in order."""
    headers = {"Accept": "application/json"}
    if config.EXPO_ACCESS_TOKEN:
        headers["Authorization"] = f"Bearer {config.EXPO_ACCESS_TOKEN}"
    response = httpx.post(EXPO_PUSH_URL, json=messages, headers=headers, timeout=15)
    response.raise_for_status()
    return response.json()["data"]


def _stage(invoice: Invoice, on: date) -> str | None:
    days = (on - invoice.due_date).days
    reached = [kind for kind, after in STAGES.items() if days >= after]
    return reached[-1] if reached else None


def _deliver(db: Session, messages: list[dict]) -> int:
    """How many messages Expo accepted. Forgets phones where the app was uninstalled."""
    tickets = post_to_expo(messages)
    accepted = 0
    for message, ticket in zip(messages, tickets, strict=False):
        if ticket.get("status") == "ok":
            accepted += 1
        elif (ticket.get("details") or {}).get("error") == "DeviceNotRegistered":
            db.execute(delete(PushDevice).where(PushDevice.token == message["to"]))
    return accepted


def notify_overdue(db: Session, on: date | None = None) -> int:
    if not config.PUSH_ENABLED:
        return 0
    on = on or today()
    owners = select(PushDevice.user_id)
    query = select(Invoice).where(
        Invoice.status == "sent", Invoice.due_date < on, Invoice.user_id.in_(owners)
    )
    accepted = 0
    for invoice in list(db.scalars(query)):
        kind = _stage(invoice, on)
        if kind is None:
            continue
        try:
            with db.begin_nested():
                db.add(PushNotice(invoice_id=invoice.id, kind=kind))
        except IntegrityError:
            continue  # already announced
        days = (on - invoice.due_date).days
        late = f"{days} day{'s' if days != 1 else ''} overdue"
        devices = db.scalars(select(PushDevice.token).where(PushDevice.user_id == invoice.user_id))
        messages = [
            {
                "to": token,
                "title": "Invoice overdue",
                "body": f"{invoice.number} for {invoice.client.name} is {late}.",
                "data": {"invoiceId": invoice.id},
                "channelId": "overdue",
            }
            for token in devices
        ]
        try:
            accepted += sum(_deliver(db, messages[i : i + BATCH]) for i in range(0, len(messages), BATCH))
        except (httpx.HTTPError, KeyError, ValueError) as error:
            logger.warning("Push for an overdue invoice failed: %s", type(error).__name__)
            # Forget the notice, so tomorrow's job tries again.
            db.execute(delete(PushNotice).where(PushNotice.invoice_id == invoice.id, PushNotice.kind == kind))
            db.commit()
            continue
        db.commit()
    return accepted
