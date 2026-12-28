"""add prompts (versioned, never changed) and every call to Claude for a run

Revision ID: e1b9c3d7a5f2
Revises: c4e7a2f9b815
Create Date: 2026-12-28 16:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "e1b9c3d7a5f2"
down_revision = "c4e7a2f9b815"
branch_labels = None
depends_on = None

S = "saa"


def _refusal(versioned: str) -> str:
    return f"""
        create or replace function {S}.refuse_change() returns trigger language plpgsql as $$
        begin
            raise exception '%.% is never changed (% refused): %', tg_table_schema, tg_table_name, tg_op,
                case when {versioned}
                     then 'a change is a new version'
                     else 'a run''s frozen inputs and results stay as they were' end;
        end $$
        """


def upgrade() -> None:
    op.execute(_refusal("left(tg_table_name, 6) in ('policy', 'prompt')"))
    op.create_table(
        "prompt",
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("approved_by", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text),
        schema=S,
    )
    op.create_table(
        "agent_call",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey(f"{S}.run.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent", sa.String(40), nullable=False),
        sa.Column("prompt_name", sa.String(40), nullable=False),
        sa.Column("prompt_version", sa.Integer, nullable=False),
        sa.Column("model_asked", sa.String(60), nullable=False),
        sa.Column("model_served", sa.String(60)),
        sa.Column("effort", sa.String(10), nullable=False),
        sa.Column("sent", sa.Text, nullable=False),
        sa.Column("answer", sa.Text),
        sa.Column("stop_reason", sa.String(30)),
        sa.Column("input_tokens", sa.Integer),
        sa.Column("output_tokens", sa.Integer),
        sa.Column("request_id", sa.String(80)),
        sa.Column("accepted", sa.Boolean, nullable=False),
        sa.Column("problem", sa.Text),
        sa.Column("called_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["prompt_name", "prompt_version"], [f"{S}.prompt.name", f"{S}.prompt.version"]),
        schema=S,
    )
    op.execute(
        f"create trigger prompt_never_changed before update or delete on {S}.prompt "
        f"for each row execute function {S}.refuse_change()"
    )
    op.execute(
        f"create trigger agent_call_frozen before update on {S}.agent_call "
        f"for each row execute function {S}.refuse_change()"
    )


def downgrade() -> None:
    op.drop_table("agent_call", schema=S)
    op.drop_table("prompt", schema=S)
    op.execute(_refusal("left(tg_table_name, 6) = 'policy'"))
