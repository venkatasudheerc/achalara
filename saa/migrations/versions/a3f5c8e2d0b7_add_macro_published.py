"""add the engine's published macro scores, and the view Achalara's Research reads

Achalara displays the engine's scores and never works them out: the rules are the
engine's. The view is the contract; Achalara reads it read-only, and a page with
nothing published says so.

Revision ID: a3f5c8e2d0b7
Revises: e1b9c3d7a5f2
Create Date: 2026-12-28 20:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "a3f5c8e2d0b7"
down_revision = "e1b9c3d7a5f2"
branch_labels = None
depends_on = None

S = "saa"


def upgrade() -> None:
    op.create_table(
        "macro_published",
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("scores", sa.Text, nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        schema=S,
    )
    op.execute(f"create view {S}.macro_page as select day, scores, published_at from {S}.macro_published")
    op.execute(
        f"comment on view {S}.macro_page is 'For Achalara''s Research page: the engine''s macro scores "
        f"for each day it published, as JSON (areas, each indicator, facts).'"
    )


def downgrade() -> None:
    op.execute(f"drop view {S}.macro_page")
    op.drop_table("macro_published", schema=S)
