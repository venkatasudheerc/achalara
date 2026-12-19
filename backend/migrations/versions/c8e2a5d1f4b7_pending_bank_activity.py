"""Pending bank and card transactions, and a bank account's available balance

Shown beside the record and never part of it: the stored balance and the
transactions on file count posted items only.

Revision ID: c8e2a5d1f4b7
Revises: b3d7f1a9c5e2
Create Date: 2026-12-19
"""
import sqlalchemy as sa
from alembic import op

revision = "c8e2a5d1f4b7"
down_revision = "b3d7f1a9c5e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "brokerage_accounts", sa.Column("available_balance", sa.Numeric(18, 2))
    )
    op.create_table(
        "pending_activities",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "brokerage_account_id",
            sa.String(36),
            sa.ForeignKey("brokerage_accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("transaction_id", sa.String(255), nullable=False),
        sa.Column("activity_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("description", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "brokerage_account_id",
            "transaction_id",
            name="uq_pending_activity_account_transaction",
        ),
    )
    op.create_index(
        "ix_pending_activities_brokerage_account_id",
        "pending_activities",
        ["brokerage_account_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_pending_activities_brokerage_account_id", table_name="pending_activities"
    )
    op.drop_table("pending_activities")
    op.drop_column("brokerage_accounts", "available_balance")
