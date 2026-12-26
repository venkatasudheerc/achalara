"""Basis adjustments: a return of capital lowers a holding's cost

The custodian reports a return of capital only on its 1099. Read by the tax
lots' brokerage reading alone; nothing in ``perf`` reads it.

Revision ID: e5b9d3f7a2c4
Revises: e7b3d9a1c4f2
Create Date: 2026-12-25
"""
import sqlalchemy as sa
from alembic import op

revision = "e5b9d3f7a2c4"
down_revision = "e7b3d9a1c4f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "basis_adjustments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "account_id",
            sa.String(36),
            sa.ForeignKey("accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("amount_per_share", sa.Numeric(18, 8), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column(
            "entered_by_user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "entered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_basis_adjustments_account_symbol",
        "basis_adjustments",
        ["account_id", "symbol"],
    )


def downgrade() -> None:
    op.drop_index("ix_basis_adjustments_account_symbol", table_name="basis_adjustments")
    op.drop_table("basis_adjustments")
