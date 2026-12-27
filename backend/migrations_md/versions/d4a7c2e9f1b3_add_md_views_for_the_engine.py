"""add md views the portfolio engine reads: fund_close and index_close

The engine (saa/) reads market data only through these views, as its own login
(SAA_ENGINE_USER, saa_engine by default), which has no right to the tables
beneath them. Each view's comment starts with ENGINE_MARK; the engine's login
script (saa/sql/create_login.sql) grants every view so marked, and this
migration grants them when the login already exists, so either can come first.

Postgres refuses to drop or retype a column a view uses, so a change that would
break the engine fails here, in md's migrations, not in the engine.

Revision ID: d4a7c2e9f1b3
Revises: a9d2c6e4b1f7
Create Date: 2026-12-27 20:00:00.000000

"""
import re

from alembic import op

from app.md.config import settings


# revision identifiers, used by Alembic.
revision = "d4a7c2e9f1b3"
down_revision = "a9d2c6e4b1f7"
branch_labels = None
depends_on = None

# The start of every engine view's comment; saa/sql/create_login.sql looks for it.
ENGINE_MARK = "For the portfolio engine"

VIEWS = {
    # Tracked funds only: a curated list, never derived from what clients hold.
    "fund_close": (
        """
        select sym.symbol, p.price_date, p.adj_close, sec.currency,
               tf.removed_on is null as tracked
          from md.tracked_fund tf
          join md.security sec on sec.id = tf.security_id
          join md.security_symbol sym
            on sym.security_id = sec.id and sym.market_code = sec.market_code
          join md.price_adj_daily p on p.security_id = tf.security_id
         where sec.market_code = 'US'
        """,
        "adjusted daily closes (splits and dividends, a total return) of the tracked "
        "funds; tracked is false once a fund stops being tracked.",
    ),
    "index_close": (
        """
        select symbol, price_date, close, source
          from md.index_level_hist
        """,
        "daily index levels (a price return, dividends left out), stored without the "
        "leading ^; Indian indices are in rupees.",
    ),
}


def _engine() -> str:
    name = settings.saa_engine_user
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise ValueError("SAA_ENGINE_USER: lower-case letters, digits and _ only")
    return name


def upgrade() -> None:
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
                grant usage on schema md to {engine};
                grant select on {names} to {engine};
            end if;
        end $$
        """
    )


def downgrade() -> None:
    for name in VIEWS:
        op.execute(f"drop view if exists md.{name}")
    engine = _engine()
    op.execute(
        f"""
        do $$
        begin
            if exists (select 1 from pg_roles where rolname = '{engine}') then
                revoke usage on schema md from {engine};
            end if;
        end $$
        """
    )
