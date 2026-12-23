"""users.session_epoch, so a person can end every browser session.

Only adds a column with a default, so the running app keeps working until the new code starts.

Revision ID: 0004
Revises: 0003_push
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003_push"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("session_epoch", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("users") as table:
        table.drop_column("session_epoch")
