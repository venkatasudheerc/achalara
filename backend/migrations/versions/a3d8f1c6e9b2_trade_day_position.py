"""Where a trade came in its day, set by hand

No source gives a time of day, so a day's trades are read in the order they were
stored. Where the brokerage's lot details show another order, a person records
it (``set-day-order``): it decides which of two same-day purchases a sale closes
and which one a wash sale's loss goes into. Nothing is set by this migration.

Revision ID: a3d8f1c6e9b2
Revises: f2a6c8e4b1d3
Create Date: 2026-12-26
"""
import sqlalchemy as sa
from alembic import op

revision = "a3d8f1c6e9b2"
down_revision = "f2a6c8e4b1d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trades", sa.Column("day_position", sa.Integer()))
    op.add_column("trades", sa.Column("day_position_set_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        "positive_day_position", "trades", "day_position IS NULL OR day_position > 0"
    )


def downgrade() -> None:
    op.drop_constraint("positive_day_position", "trades", type_="check")
    op.drop_column("trades", "day_position_set_at")
    op.drop_column("trades", "day_position")
