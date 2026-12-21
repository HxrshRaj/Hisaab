"""Create the demo account and its sample invoices. Safe to run on every start."""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import services
from app.auth import check_password, hash_password
from app.clock import today
from app.config import DEMO_EMAIL, DEMO_PASSWORD
from app.models import User
from app.validation import LineItemIn

# Valid check characters (the older seed used 29ABCDE1234F1Z5, which fails the checksum).
DEMO_GSTIN = "29ABCDE1234F1ZW"
OLD_DEMO_GSTIN = "29ABCDE1234F1Z5"


def _item(description: str, quantity: str, rupees: str, hsn: str = "998391") -> LineItemIn:
    return LineItemIn(
        description=description, quantity=Decimal(quantity), unit_price_rupees=Decimal(rupees), hsn_sac=hsn
    )


def seed_demo(db: Session) -> User:
    user = db.scalar(select(User).where(User.email == DEMO_EMAIL))
    if user:
        changed = False
        if not check_password(DEMO_PASSWORD, user.password_hash):
            user.password_hash = hash_password(DEMO_PASSWORD)
            changed = True
        if user.gstin == OLD_DEMO_GSTIN:
            user.gstin, user.state_code = DEMO_GSTIN, DEMO_GSTIN[:2]
            changed = True
        if changed:
            db.commit()
        return user

    user = User(
        name="Asha",
        email=DEMO_EMAIL,
        password_hash=hash_password(DEMO_PASSWORD),
        business_name="Studio Asha",
        # Not a real bank handle, so a reviewer who scans a demo QR cannot pay a stranger.
        upi_id="studioasha@hisaabdemo",
        gstin=DEMO_GSTIN,
        state_code=DEMO_GSTIN[:2],
        email_verified=True,
        address="14 Church Street\nBengaluru 560001",
        connector_token=services.new_token(),
    )
    db.add(user)
    db.flush()

    day = today()

    def invoice(issued_days_ago: int, due_in: int, **kwargs):
        return services.create_invoice(
            db,
            user,
            issue_date=day - timedelta(days=issued_days_ago),
            due_date=day + timedelta(days=due_in),
            status="sent",
            **kwargs,
        )

    paid = invoice(
        28,
        -13,
        actor="claude",
        client_name="Kettle & Clove Cafe",
        client_email="accounts@kettleclove.example",
        line_items=[_item("Menu redesign", "1", "28000"), _item("Photo retouching (hours)", "6.5", "1200")],
        gst_rate=18,
    )
    services.mark_paid(db, paid, "human")

    invoice(
        24,
        -9,
        actor="claude",
        client_name="Meridian Robotics Pvt Ltd",
        client_email="finance@meridian.example",
        client_gstin="27AAACM1234A1Z8",
        client_address="Unit 7, Andheri East\nMumbai 400069",
        line_items=[_item("Pitch deck design", "1", "65000")],
        gst_rate=18,
        notes="PO number MR-118.",
    )
    reported = invoice(
        10,
        5,
        actor="human",
        client_name="Nila Skincare",
        client_email="hello@nila.example",
        line_items=[_item("Packaging artwork", "3", "9500")],
        gst_rate=12,
    )
    services.client_mark_paid(db, reported)
    invoice(
        2,
        13,
        actor="claude",
        client_name="Kettle & Clove Cafe",
        line_items=[_item("Instagram templates", "12", "1500"), _item("Festive campaign logo", "1", "18000")],
        gst_rate=18,
        notes="Thank you for your business.",
    )
    services.create_recurring(
        db,
        user,
        "human",
        client_name="Kettle & Clove Cafe",
        line_items=[_item("Social media retainer", "1", "15000")],
        frequency="monthly",
        start_date=services.add_months(day.replace(day=1), 1),
        gst_rate=18,
        due_in_days=10,
    )
    return user
