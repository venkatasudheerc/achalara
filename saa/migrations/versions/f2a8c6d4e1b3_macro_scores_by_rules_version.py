"""keep the published macro scores by version of the rules; the view shows the latest

A change of the engine's macro rules is a new version (smriti/decisions/
2026-12-30-financial-conditions-against-its-norm.md). Past days are scored again under
it and stored beside the old version's scores, which stay on file as published. The
rows already published are version 1. Achalara's view reads only the latest version,
and each row's JSON says which version it is (``rules``).

Revision ID: f2a8c6d4e1b3
Revises: a3f5c8e2d0b7
Create Date: 2026-12-30 10:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "f2a8c6d4e1b3"
down_revision = "a3f5c8e2d0b7"
branch_labels = None
depends_on = None

S = "saa"
COMMENT = (
    "For Achalara''s Research page: the engine''s macro scores for each day it published, "
    "under the latest version of its rules, as JSON (areas, each indicator, facts, rules)."
)


def upgrade() -> None:
    op.add_column("macro_published", sa.Column("rules_version", sa.Integer, nullable=False, server_default="1"), schema=S)
    op.drop_constraint("macro_published_pkey", "macro_published", schema=S, type_="primary")
    op.create_primary_key("macro_published_pkey", "macro_published", ["day", "rules_version"], schema=S)
    op.execute(
        f"create or replace view {S}.macro_page as select day, scores, published_at, rules_version "
        f"from {S}.macro_published where rules_version = (select max(rules_version) from {S}.macro_published)"
    )
    op.execute(f"comment on view {S}.macro_page is '{COMMENT}'")


def downgrade() -> None:
    op.execute(f"drop view {S}.macro_page")
    op.execute(f"delete from {S}.macro_published where rules_version <> 1")
    op.drop_constraint("macro_published_pkey", "macro_published", schema=S, type_="primary")
    op.create_primary_key("macro_published_pkey", "macro_published", ["day"], schema=S)
    op.drop_column("macro_published", "rules_version", schema=S)
    op.execute(f"create view {S}.macro_page as select day, scores, published_at from {S}.macro_published")
    op.execute(
        f"comment on view {S}.macro_page is 'For Achalara''s Research page: the engine''s macro scores "
        f"for each day it published, as JSON (areas, each indicator, facts).'"
    )
