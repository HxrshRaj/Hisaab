from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.clock import today, utcnow
from app.db import Base
from app.gst import TaxSplit, state_name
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
    __table_args__ = (UniqueConstraint("github_id", name="uq_users_github_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True)
    # Empty for people who sign in with an email link or GitHub only.
    password_hash: Mapped[str] = mapped_column(String(100))
    business_name: Mapped[str] = mapped_column(String(120))
    upi_id: Mapped[str] = mapped_column(String(120), default="")
    gstin: Mapped[str] = mapped_column(String(15), default="")
    # Where the business is registered; taken from the GSTIN when there is one.
    state_code: Mapped[str] = mapped_column(String(2), default="", server_default="")
    address: Mapped[str] = mapped_column(Text, default="")
    # Legacy single connector secret. Since migration 0002 the live secrets are hashed in
    # connector_tokens; this column only keeps its old unique random value.
    connector_token: Mapped[str] = mapped_column(String(64), unique=True)
    github_id: Mapped[str | None] = mapped_column(String(40), default=None)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    reminders_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Raised by "Sign out everywhere"; browser sessions carrying an older value stop working.
    session_epoch: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), default="")
    gstin: Mapped[str] = mapped_column(String(15), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    # The client's state decides the place of supply: "96" means outside India.
    state_code: Mapped[str] = mapped_column(String(2), default="", server_default="")


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("user_id", "number"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_invoices_user_idempotency"),
        UniqueConstraint("recurring_id", "recurring_period", name="uq_invoices_recurring_period"),
    )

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
    # Fixed when the invoice is created, so later profile edits never change its tax.
    supplier_state: Mapped[str] = mapped_column(String(2), default="", server_default="")
    place_of_supply: Mapped[str] = mapped_column(String(2), default="", server_default="")
    tax_kind: Mapped[str] = mapped_column(String(5), default="intra", server_default="intra")
    created_by: Mapped[str] = mapped_column(String(10))
    idempotency_key: Mapped[str | None] = mapped_column(String(100), default=None)
    recurring_id: Mapped[int | None] = mapped_column(
        ForeignKey("recurring_invoices.id", name="fk_invoices_recurring_id"), default=None
    )
    recurring_period: Mapped[str | None] = mapped_column(String(10), default=None)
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
        lines = ((i.quantity, i.unit_price_paise) for i in self.items)
        return compute_totals(lines, self.gst_rate, inter_state=self.tax_kind == "inter")

    @property
    def tax(self) -> TaxSplit:
        return TaxSplit(self.tax_kind, self.supplier_state, self.place_of_supply)

    @property
    def place_of_supply_name(self) -> str:
        return state_name(self.place_of_supply)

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
    hsn_sac: Mapped[str] = mapped_column(String(8), default="", server_default="")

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


class ConnectorToken(Base):
    """A secret MCP link. Only a SHA-256 hash is stored, so the link is shown once, at creation."""

    __tablename__ = "connector_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    label: Mapped[str] = mapped_column(String(60))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    hint: Mapped[str] = mapped_column(String(8))  # last characters, to tell links apart
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)


class OAuthClient(Base):
    """An MCP client (such as Claude) registered through OAuth dynamic client registration."""

    __tablename__ = "oauth_clients"

    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_name: Mapped[str] = mapped_column(String(200), default="")
    info_json: Mapped[str] = mapped_column(Text)  # the full registration, as the SDK models it
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class OAuthCode(Base):
    __tablename__ = "oauth_codes"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    redirect_uri: Mapped[str] = mapped_column(Text)
    redirect_uri_provided_explicitly: Mapped[bool] = mapped_column(Boolean)
    code_challenge: Mapped[str] = mapped_column(String(128))
    scopes: Mapped[str] = mapped_column(String(200), default="")
    resource: Mapped[str | None] = mapped_column(Text, default=None)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)


class OAuthToken(Base):
    """Access and refresh tokens. Tokens from one consent share a grant_id, so revoking one revokes all."""

    __tablename__ = "oauth_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(7))  # access | refresh
    grant_id: Mapped[str] = mapped_column(String(32), index=True)
    client_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    scopes: Mapped[str] = mapped_column(String(200), default="")
    resource: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)


class MagicLink(Base):
    """A single-use sign-in link sent by email."""

    __tablename__ = "magic_links"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(200), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)


class AuditEvent(Base):
    """Security-relevant events: sign-ins, links and tokens created or revoked, consents."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, default=None)
    event: Mapped[str] = mapped_column(String(60))
    detail: Mapped[str] = mapped_column(Text, default="")
    ip: Mapped[str] = mapped_column(String(45), default="")
    user_agent: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


FREQUENCIES = ("weekly", "monthly", "quarterly", "yearly")


class RecurringInvoice(Base):
    """A schedule that issues a copy of the same invoice every period."""

    __tablename__ = "recurring_invoices"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    items_json: Mapped[str] = mapped_column(Text)
    gst_rate: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    frequency: Mapped[str] = mapped_column(String(10))
    next_issue_date: Mapped[date]
    due_in_days: Mapped[int] = mapped_column(Integer, default=15)
    # True: the new invoice goes out as "sent" (link live). False: it waits as a draft.
    auto_send: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_issued_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)

    client: Mapped[Client] = relationship(lazy="selectin")


class Reminder(Base):
    """One row per reminder email, so each kind is sent at most once per invoice."""

    __tablename__ = "reminders"
    __table_args__ = (UniqueConstraint("invoice_id", "kind", name="uq_reminders_invoice_kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # due_soon | overdue_1 | overdue_7 | manual-<n>
    to_email: Mapped[str] = mapped_column(String(200))
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class PushDevice(Base):
    """A phone that asked for push notifications. The Expo token identifies the app install."""

    __tablename__ = "push_devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token: Mapped[str] = mapped_column(String(200), unique=True)
    platform: Mapped[str] = mapped_column(String(10), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class PushNotice(Base):
    """One row per overdue notice, so an invoice is never announced twice at the same stage."""

    __tablename__ = "push_notices"
    __table_args__ = (UniqueConstraint("invoice_id", "kind", name="uq_push_notices_invoice_kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
