"""add md.macro_series and md.macro_value_hist, and the engine's views of them

Macro series from FRED with every revision (md/macro.py). The portfolio engine
reads them through md.macro_series_list and md.macro_value, marked for it like
md's other engine views, and granted to its login here when it exists (its login
script grants them otherwise).

Revision ID: f2c8a6e4d1b9
Revises: e7b3d1f5a9c2
Create Date: 2026-12-28 00:30:00.000000

"""
import re

import sqlalchemy as sa
from alembic import op

from app.md.config import settings


# revision identifiers, used by Alembic.
revision = "f2c8a6e4d1b9"
down_revision = "e7b3d1f5a9c2"
branch_labels = None
depends_on = None

ENGINE_MARK = "For the portfolio engine"

VIEWS = {
    "macro_series_list": (
        """
        select code, source, area, name, units, frequency, seasonal,
               first_observed, last_observed
          from md.macro_series
        """,
        "the macro series it may use: area is growth, inflation, policy, conditions, valuation or survey; "
        "frequency and units as the source gives them.",
    ),
    "macro_value": (
        """
        select code, observed, value, known_from, known_to
          from md.macro_value_hist
        """,
        "each macro value as it was known: a past day reads the rows with known_from on or "
        "before it and known_to empty or not before it, so later revisions never leak back.",
    ),
}


def _engine() -> str:
    name = settings.saa_engine_user
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise ValueError("SAA_ENGINE_USER: lower-case letters, digits and _ only")
    return name


def upgrade() -> None:
    op.create_table(
        "macro_series",
        sa.Column("code", sa.String(60), primary_key=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("area", sa.String(20), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("units", sa.String(200)),
        sa.Column("frequency", sa.String(10)),
        sa.Column("seasonal", sa.String(10)),
        sa.Column("first_observed", sa.Date),
        sa.Column("last_observed", sa.Date),
        sa.Column("revisions_through", sa.Date),
        sa.Column("fetched_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        schema="md",
    )
    op.create_table(
        "macro_value_hist",
        sa.Column("code", sa.String(60), sa.ForeignKey("md.macro_series.code"), primary_key=True),
        sa.Column("observed", sa.Date, primary_key=True),
        sa.Column("known_from", sa.Date, primary_key=True),
        sa.Column("known_to", sa.Date),
        sa.Column("value", sa.Numeric(20, 6), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        schema="md",
    )
    op.create_index(
        "ix_md_macro_value_hist_code_known_to", "macro_value_hist", ["code", "known_to"], schema="md"
    )
    for name, (query, comment) in VIEWS.items():
        op.execute(f"create view md.{name} as {query}")
        op.execute(f"comment on view md.{name} is '{ENGINE_MARK}: {comment}'")
    engine = _engine()
    names = ", ".join(f"md.{name}" for name in VIEWS)
    op.execute(
        f"""
        do $$
        begin
            if exists (select 1 from pg_roles where rolname = '{engine}') then
                grant select on {names} to {engine};
            end if;
        end $$
        """
    )


def downgrade() -> None:
    for name in VIEWS:
        op.execute(f"drop view if exists md.{name}")
    op.drop_index("ix_md_macro_value_hist_code_known_to", table_name="macro_value_hist", schema="md")
    op.drop_table("macro_value_hist", schema="md")
    op.drop_table("macro_series", schema="md")
