"""Phones registered for push notifications, and which overdue notices went out.

Only adds tables.

Revision ID: 0003_push
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_push"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "push_devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("token", sa.String(200), nullable=False, unique=True),
        sa.Column("platform", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_push_devices_user_id", "push_devices", ["user_id"])
    op.create_table(
        "push_notices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("invoice_id", sa.Integer(), sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("invoice_id", "kind", name="uq_push_notices_invoice_kind"),
    )
    op.create_index("ix_push_notices_invoice_id", "push_notices", ["invoice_id"])


def downgrade() -> None:
    op.drop_table("push_notices")
    op.drop_table("push_devices")
