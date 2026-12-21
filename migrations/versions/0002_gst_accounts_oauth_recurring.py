"""GST fields, accounts, hashed connector links, OAuth, recurring invoices, reminders, audit log.

Only adds tables and columns, so the running app keeps working on the old schema
until the new code starts. Existing connector links are copied into connector_tokens
(hashed), so every Claude connector that worked before keeps working.

Revision ID: 0002
Revises: 0001
"""

import hashlib

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


STATE_CODES = {f"{n:02d}" for n in range(1, 39)} | {"97"}


def _copy_data() -> None:
    bind = op.get_bind()
    users = sa.table(
        "users",
        sa.column("id", sa.Integer),
        sa.column("gstin", sa.String),
        sa.column("connector_token", sa.String),
        sa.column("state_code", sa.String),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    clients = sa.table(
        "clients",
        sa.column("id", sa.Integer),
        sa.column("gstin", sa.String),
        sa.column("state_code", sa.String),
    )
    tokens = sa.table(
        "connector_tokens",
        sa.column("user_id", sa.Integer),
        sa.column("label", sa.String),
        sa.column("token_hash", sa.String),
        sa.column("hint", sa.String),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    for user in bind.execute(
        sa.select(users.c.id, users.c.gstin, users.c.connector_token, users.c.created_at)
    ).all():
        bind.execute(
            tokens.insert().values(
                user_id=user.id,
                label="Original link",
                token_hash=hashlib.sha256(user.connector_token.encode()).hexdigest(),
                hint=user.connector_token[-4:],
                created_at=user.created_at,
            )
        )
        state = (user.gstin or "")[:2]
        if state in STATE_CODES:
            bind.execute(users.update().where(users.c.id == user.id).values(state_code=state))
    for client in bind.execute(sa.select(clients.c.id, clients.c.gstin)).all():
        state = (client.gstin or "")[:2]
        if state in STATE_CODES:
            bind.execute(clients.update().where(clients.c.id == client.id).values(state_code=state))
    # Existing invoices keep tax_kind="intra" (CGST + SGST), which is how they were issued.


def upgrade() -> None:
    op.create_table(
        "magic_links",
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("token_hash"),
    )
    with op.batch_alter_table("magic_links", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_magic_links_email"), ["email"], unique=False)

    op.create_table(
        "oauth_clients",
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("client_name", sa.String(length=200), nullable=False),
        sa.Column("info_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("client_id"),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("event", sa.String(length=60), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("ip", sa.String(length=45), nullable=False),
        sa.Column("user_agent", sa.String(length=200), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("audit_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_audit_events_user_id"), ["user_id"], unique=False)

    op.create_table(
        "connector_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=60), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("hint", sa.String(length=8), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    with op.batch_alter_table("connector_tokens", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_connector_tokens_user_id"), ["user_id"], unique=False)

    op.create_table(
        "oauth_codes",
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("redirect_uri_provided_explicitly", sa.Boolean(), nullable=False),
        sa.Column("code_challenge", sa.String(length=128), nullable=False),
        sa.Column("scopes", sa.String(length=200), nullable=False),
        sa.Column("resource", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("code_hash"),
    )
    op.create_table(
        "oauth_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=7), nullable=False),
        sa.Column("grant_id", sa.String(length=32), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("scopes", sa.String(length=200), nullable=False),
        sa.Column("resource", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    with op.batch_alter_table("oauth_tokens", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_oauth_tokens_grant_id"), ["grant_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_oauth_tokens_user_id"), ["user_id"], unique=False)

    op.create_table(
        "recurring_invoices",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("client_id", sa.Integer(), nullable=False),
        sa.Column("items_json", sa.Text(), nullable=False),
        sa.Column("gst_rate", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("frequency", sa.String(length=10), nullable=False),
        sa.Column("next_issue_date", sa.Date(), nullable=False),
        sa.Column("due_in_days", sa.Integer(), nullable=False),
        sa.Column("auto_send", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["client_id"],
            ["clients.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("recurring_invoices", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_recurring_invoices_user_id"), ["user_id"], unique=False)

    op.create_table(
        "reminders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("invoice_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("to_email", sa.String(length=200), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("invoice_id", "kind", name="uq_reminders_invoice_kind"),
    )
    with op.batch_alter_table("reminders", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_reminders_invoice_id"), ["invoice_id"], unique=False)

    with op.batch_alter_table("clients", schema=None) as batch_op:
        batch_op.add_column(sa.Column("state_code", sa.String(length=2), server_default="", nullable=False))

    with op.batch_alter_table("invoices", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("supplier_state", sa.String(length=2), server_default="", nullable=False)
        )
        batch_op.add_column(
            sa.Column("place_of_supply", sa.String(length=2), server_default="", nullable=False)
        )
        batch_op.add_column(
            sa.Column("tax_kind", sa.String(length=5), server_default="intra", nullable=False)
        )
        batch_op.add_column(sa.Column("idempotency_key", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("recurring_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("recurring_period", sa.String(length=10), nullable=True))
        batch_op.create_unique_constraint(
            "uq_invoices_recurring_period", ["recurring_id", "recurring_period"]
        )
        batch_op.create_unique_constraint("uq_invoices_user_idempotency", ["user_id", "idempotency_key"])
        batch_op.create_foreign_key(
            "fk_invoices_recurring_id", "recurring_invoices", ["recurring_id"], ["id"]
        )

    with op.batch_alter_table("line_items", schema=None) as batch_op:
        batch_op.add_column(sa.Column("hsn_sac", sa.String(length=8), server_default="", nullable=False))

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("state_code", sa.String(length=2), server_default="", nullable=False))
        batch_op.add_column(sa.Column("github_id", sa.String(length=40), nullable=True))
        batch_op.add_column(
            sa.Column("email_verified", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch_op.add_column(
            sa.Column("reminders_enabled", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch_op.create_unique_constraint("uq_users_github_id", ["github_id"])

    _copy_data()


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_constraint("uq_users_github_id", type_="unique")
        batch_op.drop_column("reminders_enabled")
        batch_op.drop_column("email_verified")
        batch_op.drop_column("github_id")
        batch_op.drop_column("state_code")

    with op.batch_alter_table("line_items", schema=None) as batch_op:
        batch_op.drop_column("hsn_sac")

    with op.batch_alter_table("invoices", schema=None) as batch_op:
        batch_op.drop_constraint("fk_invoices_recurring_id", type_="foreignkey")
        batch_op.drop_constraint("uq_invoices_user_idempotency", type_="unique")
        batch_op.drop_constraint("uq_invoices_recurring_period", type_="unique")
        batch_op.drop_column("recurring_period")
        batch_op.drop_column("recurring_id")
        batch_op.drop_column("idempotency_key")
        batch_op.drop_column("tax_kind")
        batch_op.drop_column("place_of_supply")
        batch_op.drop_column("supplier_state")

    with op.batch_alter_table("clients", schema=None) as batch_op:
        batch_op.drop_column("state_code")

    with op.batch_alter_table("reminders", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_reminders_invoice_id"))

    op.drop_table("reminders")
    with op.batch_alter_table("recurring_invoices", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_recurring_invoices_user_id"))

    op.drop_table("recurring_invoices")
    with op.batch_alter_table("oauth_tokens", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_oauth_tokens_user_id"))
        batch_op.drop_index(batch_op.f("ix_oauth_tokens_grant_id"))

    op.drop_table("oauth_tokens")
    op.drop_table("oauth_codes")
    with op.batch_alter_table("connector_tokens", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_connector_tokens_user_id"))

    op.drop_table("connector_tokens")
    with op.batch_alter_table("audit_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_audit_events_user_id"))

    op.drop_table("audit_events")
    op.drop_table("oauth_clients")
    with op.batch_alter_table("magic_links", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_magic_links_email"))

    op.drop_table("magic_links")
