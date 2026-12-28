"""add md.price_adj_backfill and its checks; md.security_close gains the older years

Funds' adjusted closes from before Webull's history begins (Yahoo), kept apart
from price_adj_daily, and whether each fund's agree well enough to be joined.
The view md.security_close then gives, for a joined fund only, the older closes
scaled on each read to meet Webull's on its first day, with a source column.

Revision ID: e7b3d1f5a9c2
Revises: d4a7c2e9f1b3
Create Date: 2026-12-27 22:00:00.000000

"""
import re

import sqlalchemy as sa
from alembic import op

from app.md.config import settings


# revision identifiers, used by Alembic.
revision = "e7b3d1f5a9c2"
down_revision = "d4a7c2e9f1b3"
branch_labels = None
depends_on = None

ELIGIBLE = """
    select security_id from md.index_member_hist
    union
    select security_id from md.tracked_fund
"""

WEBULL = f"""
    select sym.symbol, p.price_date, p.adj_close, sec.currency
      from md.price_adj_daily p
      join md.security sec on sec.id = p.security_id
      join md.security_symbol sym
        on sym.security_id = sec.id and sym.market_code = sec.market_code
     where sec.market_code = 'US' and sec.id in ({ELIGIBLE})
"""

WITH_OLDER = f"""
    with older as (
        select c.security_id, c.source, f.first_day, w.adj_close / b.adj_close as factor
          from md.price_adj_backfill_check c
          cross join lateral (
              select min(d.price_date) as first_day
                from md.price_adj_daily d
               where d.security_id = c.security_id
          ) f
          join md.price_adj_daily w
            on w.security_id = c.security_id and w.price_date = f.first_day
          join md.price_adj_backfill b
            on b.security_id = c.security_id and b.source = c.source
           and b.price_date = f.first_day
         where c.joined
    )
    select sym.symbol, p.price_date, p.adj_close, sec.currency, 'webull'::varchar(20) as source
      from md.price_adj_daily p
      join md.security sec on sec.id = p.security_id
      join md.security_symbol sym
        on sym.security_id = sec.id and sym.market_code = sec.market_code
     where sec.market_code = 'US' and sec.id in ({ELIGIBLE})
    union all
    select sym.symbol, b.price_date, round(b.adj_close * o.factor, 6)::numeric(18, 6),
           sec.currency, b.source
      from md.price_adj_backfill b
      join older o on o.security_id = b.security_id and o.source = b.source
      join md.security sec on sec.id = b.security_id
      join md.security_symbol sym
        on sym.security_id = sec.id and sym.market_code = sec.market_code
     where b.price_date < o.first_day
       and sec.market_code = 'US' and sec.id in ({ELIGIBLE})
"""

COMMENT = (
    "For the portfolio engine: adjusted daily closes (splits and dividends, a total return) "
    "of the securities in security_list. source is webull, or for a fund whose older closes "
    "passed their checks (price_adj_backfill_check) the older source, scaled to meet "
    "the Webull close on its first day."
)
OLD_COMMENT = (
    "For the portfolio engine: adjusted daily closes (splits and dividends, a total return) "
    "of the securities in security_list."
)


def _engine() -> str:
    name = settings.saa_engine_user
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise ValueError("SAA_ENGINE_USER: lower-case letters, digits and _ only")
    return name


def upgrade() -> None:
    op.create_table(
        "price_adj_backfill",
        sa.Column("security_id", sa.String(36), sa.ForeignKey("md.security.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source", sa.String(20), primary_key=True),
        sa.Column("price_date", sa.Date, primary_key=True),
        sa.Column("adj_close", sa.Numeric(18, 6), nullable=False),
        sa.Column("source_file_id", sa.String(36), sa.ForeignKey("md.source_file.id")),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        schema="md",
    )
    op.create_table(
        "price_adj_backfill_check",
        sa.Column("security_id", sa.String(36), sa.ForeignKey("md.security.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source", sa.String(20), primary_key=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("joined", sa.Boolean, nullable=False),
        sa.Column("first_day", sa.Date),
        sa.Column("webull_from", sa.Date),
        sa.Column("overlap_days", sa.Integer, nullable=False),
        sa.Column("days_apart_share", sa.Numeric(8, 6)),
        sa.Column("worst_day_gap", sa.Numeric(10, 6)),
        sa.Column("year_gap", sa.Numeric(10, 6)),
        sa.Column("impossible_days", sa.Integer, nullable=False),
        sa.Column("longest_gap", sa.Integer),
        sa.Column("issuer", sa.String(20), nullable=False),
        sa.Column("issuer_years", sa.Integer),
        sa.Column("issuer_gap", sa.Numeric(10, 6)),
        sa.Column("issuer_drift", sa.Numeric(10, 6)),
        sa.Column("webull_off_years", sa.String(60)),
        sa.Column("webull_misses", sa.Text),
        sa.Column("note", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        schema="md",
    )
    # Adds the source column at the end; the earlier columns keep their names and types.
    op.execute(f"create or replace view md.security_close as {WITH_OLDER}")
    op.execute(f"comment on view md.security_close is '{COMMENT}'")


def downgrade() -> None:
    # A view cannot lose a column in place: made again as it was, with its grant.
    op.execute("drop view md.security_close")
    op.execute(f"create view md.security_close as {WEBULL}")
    op.execute(f"comment on view md.security_close is '{OLD_COMMENT}'")
    engine = _engine()
    op.execute(
        f"""
        do $$
        begin
            if exists (select 1 from pg_roles where rolname = '{engine}') then
                grant select on md.security_close to {engine};
            end if;
        end $$
        """
    )
    op.drop_table("price_adj_backfill_check", schema="md")
    op.drop_table("price_adj_backfill", schema="md")
