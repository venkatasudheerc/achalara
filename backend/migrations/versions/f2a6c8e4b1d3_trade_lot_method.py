"""Each sale keeps its own lot method

A brokerage fixes which lots a sale closes (FIFO or MinTax) when the sale is
made and never changes it, so the method belongs to the sale, not the account.
Every sale on file takes its account's method as it is now, so nothing moves;
a sale the brokerage ran another way is then corrected one by one
(``set-lot-method``, or the Cost basis tab), which records who set it and when.

Revision ID: f2a6c8e4b1d3
Revises: e7c3a9f5b2d8
Create Date: 2026-12-26
"""
import sqlalchemy as sa
from alembic import op

revision = "f2a6c8e4b1d3"
down_revision = "e7c3a9f5b2d8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trades", sa.Column("lot_method", sa.String(10)))
    op.add_column(
        "trades",
        sa.Column("lot_method_set_by_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.add_column("trades", sa.Column("lot_method_set_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        "valid_lot_method", "trades", "lot_method IS NULL OR lot_method IN ('FIFO', 'MIN_TAX')"
    )
    op.execute(
        """
        UPDATE trades SET lot_method = accounts.cost_basis_method
        FROM sleeves, accounts
        WHERE trades.sleeve_id = sleeves.id AND sleeves.account_id = accounts.id
          AND trades.action = 'SELL'
        """
    )


def downgrade() -> None:
    op.drop_constraint("valid_lot_method", "trades", type_="check")
    op.drop_column("trades", "lot_method_set_at")
    op.drop_column("trades", "lot_method_set_by_id")
    op.drop_column("trades", "lot_method")
