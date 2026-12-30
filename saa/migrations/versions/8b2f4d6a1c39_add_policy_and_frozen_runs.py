"""add the policy, its versions, and runs with their frozen inputs

A stored version of a policy is never changed or removed: the trigger below
refuses it, so a change of rules is a new version and every run is judged by
the version it named. A run's frozen inputs are never changed either (a run may
be removed whole). The engine's own login owns this schema, so the rule is held
by the trigger rather than by a grant.

Revision ID: 8b2f4d6a1c39
Revises: 5e1c8a0d3b27
Create Date: 2026-12-28 02:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "8b2f4d6a1c39"
down_revision = "5e1c8a0d3b27"
branch_labels = None
depends_on = None

S = "saa"
NEVER_CHANGED = ("policy", "policy_version", "policy_asset", "policy_benchmark", "policy_limit")
FROZEN = ("run", "run_return", "run_macro")


def _version_key():
    return sa.ForeignKeyConstraint(
        ["policy_id", "version"], [f"{S}.policy_version.policy_id", f"{S}.policy_version.version"]
    )


def upgrade() -> None:
    op.create_table(
        "policy",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema=S,
    )
    op.create_table(
        "policy_version",
        sa.Column("policy_id", sa.String(40), sa.ForeignKey(f"{S}.policy.id"), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("approved_by", sa.String(200), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text),
        schema=S,
    )
    op.create_table(
        "policy_asset",
        sa.Column("policy_id", sa.String(40), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("group", sa.String(20), nullable=False),
        sa.Column("symbol", sa.String(30), nullable=False),
        _version_key(),
        schema=S,
    )
    op.create_table(
        "policy_benchmark",
        sa.Column("policy_id", sa.String(40), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("symbol", sa.String(30), primary_key=True),
        sa.Column("weight", sa.Numeric(8, 6), nullable=False),
        _version_key(),
        schema=S,
    )
    op.create_table(
        "policy_limit",
        sa.Column("policy_id", sa.String(40), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(40), primary_key=True),
        sa.Column("hard", sa.Boolean, nullable=False),
        sa.Column("low", sa.Numeric(10, 6)),
        sa.Column("high", sa.Numeric(10, 6)),
        sa.Column("description", sa.String(300), nullable=False),
        _version_key(),
        schema=S,
    )
    op.create_table(
        "run",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("policy_id", sa.String(40), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("as_of", sa.Date, nullable=False),
        sa.Column("known_by", sa.Date, nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("note", sa.Text),
        _version_key(),
        schema=S,
    )
    op.create_table(
        "run_return",
        sa.Column("run_id", sa.String(36), sa.ForeignKey(f"{S}.run.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("symbol", sa.String(30), primary_key=True),
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("ret", sa.Numeric(16, 10), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        schema=S,
    )
    op.create_table(
        "run_macro",
        sa.Column("run_id", sa.String(36), sa.ForeignKey(f"{S}.run.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("code", sa.String(60), primary_key=True),
        sa.Column("observed", sa.Date, primary_key=True),
        sa.Column("value", sa.Numeric(20, 6), nullable=False),
        sa.Column("known_from", sa.Date, nullable=False),
        schema=S,
    )
    op.execute(
        f"""
        create function {S}.refuse_change() returns trigger language plpgsql as $$
        begin
            raise exception '%.% is never changed (% refused): %', tg_table_schema, tg_table_name, tg_op,
                case when left(tg_table_name, 6) = 'policy'
                     then 'a change of rules is a new version'
                     else 'a run''s frozen inputs stay as frozen' end;
        end $$
        """
    )
    for table in NEVER_CHANGED:
        op.execute(
            f"create trigger {table}_never_changed before update or delete on {S}.{table} "
            f"for each row execute function {S}.refuse_change()"
        )
    for table in FROZEN:
        op.execute(
            f"create trigger {table}_frozen before update on {S}.{table} "
            f"for each row execute function {S}.refuse_change()"
        )


def downgrade() -> None:
    for table in ("run_macro", "run_return", "run", "policy_limit", "policy_benchmark", "policy_asset", "policy_version", "policy"):
        op.drop_table(table, schema=S)
    op.execute(f"drop function {S}.refuse_change()")
