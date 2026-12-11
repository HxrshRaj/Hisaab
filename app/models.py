from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, TypeDecorator, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.clock import today, utcnow
from app.db import Base
from app.money import Totals, compute_totals, line_amount

EDITABLE = ("draft", "sent", "client_marked_paid")
AWAITING_PAYMENT = ("sent", "client_marked_paid")


class UTCDateTime(TypeDecorator):
    """SQLite drops time zones; this puts UTC back when reading."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Quantity(TypeDecorator):
    """Exact decimals on every database: stored as integer thousandths."""

    impl = BigInteger
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else int(Decimal(value) * 1000)

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value) / 1000


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    business_name: Mapped[str] = mapped_column(String(120))
    upi_id: Mapped[str] = mapped_column(String(120), default="")
    gstin: Mapped[str] = mapped_column(String(15), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    connector_token: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), default="")
    gstin: Mapped[str] = mapped_column(String(15), default="")
    address: Mapped[str] = mapped_column(Text, default="")


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("user_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    number: Mapped[str] = mapped_column(String(20))
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    issue_date: Mapped[date]
    due_date: Mapped[date]
    status: Mapped[str] = mapped_column(String(20), default="draft")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    notes: Mapped[str] = mapped_column(Text, default="")
    gst_rate: Mapped[int] = mapped_column(default=0)
    created_by: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)

    user: Mapped[User] = relationship()
    client: Mapped[Client] = relationship(lazy="selectin")
    items: Mapped[list["LineItem"]] = relationship(
        order_by="LineItem.position", cascade="all, delete-orphan", lazy="selectin"
    )
    activity: Mapped[list["ActivityLog"]] = relationship(order_by="ActivityLog.id.desc()")

    @property
    def totals(self) -> Totals:
        return compute_totals(((i.quantity, i.unit_price_paise) for i in self.items), self.gst_rate)

    @property
    def is_editable(self) -> bool:
        return self.status in EDITABLE

    @property
    def is_overdue(self) -> bool:
        return self.status in AWAITING_PAYMENT and self.due_date < today()


class LineItem(Base):
    __tablename__ = "line_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    description: Mapped[str] = mapped_column(String(300))
    quantity: Mapped[Decimal] = mapped_column(Quantity)
    unit_price_paise: Mapped[int] = mapped_column(BigInteger)
    position: Mapped[int]

    @property
    def amount_paise(self) -> int:
        return line_amount(self.quantity, self.unit_price_paise)


class ActivityLog(Base):
    """invoice_id is empty for account-level actions, such as Claude reading the summary."""

    __tablename__ = "activity_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"), index=True)
    actor: Mapped[str] = mapped_column(String(10))
    action: Mapped[str] = mapped_column(String(80))
    detail: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
