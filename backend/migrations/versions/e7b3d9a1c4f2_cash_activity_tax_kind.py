"""What each cash row is for tax, as its source said

A dividend, a fund's capital-gain distribution, a return of capital, interest
and tax withheld are kept apart for the coming Tax page. Set by the readers from
the row as received; rows stored before this stay NULL until read again.

Revision ID: e7b3d9a1c4f2
Revises: d4a8c2e6f1b9
Create Date: 2026-12-25
"""
import sqlalchemy as sa
from alembic import op

revision = "e7b3d9a1c4f2"
down_revision = "d4a8c2e6f1b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cash_activities", sa.Column("tax_kind", sa.String(20)))


def downgrade() -> None:
    op.drop_column("cash_activities", "tax_kind")
