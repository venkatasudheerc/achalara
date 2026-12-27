"""What the rebuild read each account as holding, day by day

Revision ID: b8e4c2f6a1d9
Revises: a3d8f1c6e9b2
Create Date: 2026-12-27

Derived and disposable: every account's rebuild fills its rows afresh, so the
table starts empty and fills with the next rebuild (or
`python -m app.cli rebuild-performance`).
"""
from alembic import op
import sqlalchemy as sa

revision = "b8e4c2f6a1d9"
down_revision = "a3d8f1c6e9b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "daily_position",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("account_id", sa.String(36), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sleeve_id", sa.String(36), sa.ForeignKey("sleeves.id", ondelete="CASCADE"), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("symbol", sa.String(50), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 8), nullable=False),
        sa.Column("price", sa.Numeric(15, 6), nullable=False),
        sa.Column("priced", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("sleeve_id", "as_of_date", "symbol", name="uq_daily_position_sleeve_day"),
        schema="perf",
    )
    op.create_index("ix_daily_position_account_day", "daily_position", ["account_id", "as_of_date"], schema="perf")


def downgrade() -> None:
    op.drop_index("ix_daily_position_account_day", table_name="daily_position", schema="perf")
    op.drop_table("daily_position", schema="perf")
