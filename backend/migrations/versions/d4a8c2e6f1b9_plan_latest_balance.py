"""A plan's latest balance, kept beside its holdings

Plaid can send a 401(k) or 529's balance a day newer than its holdings. The
holdings are recorded under their own day; the newer balance is kept here and
shown beside them, never recorded.

Revision ID: d4a8c2e6f1b9
Revises: c8e2a5d1f4b7
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from alembic import op

revision = "d4a8c2e6f1b9"
down_revision = "c8e2a5d1f4b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("brokerage_accounts", sa.Column("latest_balance", sa.Numeric(18, 2)))


def downgrade() -> None:
    op.drop_column("brokerage_accounts", "latest_balance")
