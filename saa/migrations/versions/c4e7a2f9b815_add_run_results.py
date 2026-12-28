"""add a run's results: its estimates, its candidates and ensembles, their weights

Kept with the run once and never changed (the same trigger as its frozen
inputs); removed only with the run.

Revision ID: c4e7a2f9b815
Revises: 8b2f4d6a1c39
Create Date: 2026-12-28 12:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "c4e7a2f9b815"
down_revision = "8b2f4d6a1c39"
branch_labels = None
depends_on = None

S = "saa"
TABLES = ("run_estimate", "run_portfolio", "run_weight")


def upgrade() -> None:
    op.create_table(
        "run_estimate",
        sa.Column("run_id", sa.String(36), sa.ForeignKey(f"{S}.run.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("symbol", sa.String(30), primary_key=True),
        sa.Column("method", sa.String(40), primary_key=True),
        sa.Column("value", sa.Numeric(12, 8)),
        sa.Column("why", sa.String(500), nullable=False),
        schema=S,
    )
    op.create_table(
        "run_portfolio",
        sa.Column("run_id", sa.String(36), sa.ForeignKey(f"{S}.run.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("group", sa.String(30), nullable=False),
        sa.Column("does", sa.String(300), nullable=False),
        sa.Column("why_not", sa.String(300)),
        sa.Column("expected_return", sa.Numeric(12, 8)),
        sa.Column("expected_volatility", sa.Numeric(12, 8)),
        sa.Column("tracking_error", sa.Numeric(12, 8)),
        sa.Column("max_drawdown", sa.Numeric(12, 8)),
        sa.Column("stress_fall", sa.Numeric(12, 8)),
        sa.Column("stress_note", sa.String(300)),
        sa.Column("refused", sa.Boolean),
        sa.Column("verdict", sa.String(300)),
        schema=S,
    )
    op.create_table(
        "run_weight",
        sa.Column("run_id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("symbol", sa.String(30), primary_key=True),
        sa.Column("weight", sa.Numeric(12, 10), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id", "name"], [f"{S}.run_portfolio.run_id", f"{S}.run_portfolio.name"], ondelete="CASCADE"
        ),
        schema=S,
    )
    for table in TABLES:
        op.execute(
            f"create trigger {table}_frozen before update on {S}.{table} "
            f"for each row execute function {S}.refuse_change()"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table, schema=S)
