"""Tax returns: who files together for a year, and the loss carried into it

A joint return is in force only once each person on it has confirmed it with
their own sign-in; with none, each person files alone (no row).

Revision ID: e7c3a9f5b2d8
Revises: e5b9d3f7a2c4
Create Date: 2026-12-25
"""
import sqlalchemy as sa
from alembic import op

revision = "e7c3a9f5b2d8"
down_revision = "e5b9d3f7a2c4"
branch_labels = None
depends_on = None


def _stamps():
    return [
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    ]


def upgrade() -> None:
    op.create_table(
        "tax_returns",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tax_year", sa.Integer(), nullable=False),
        sa.Column(
            "proposed_by_user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
        *_stamps(),
    )
    op.create_index("ix_tax_returns_tax_year", "tax_returns", ["tax_year"])
    op.create_table(
        "tax_return_members",
        sa.Column(
            "return_id",
            sa.String(36),
            sa.ForeignKey("tax_returns.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "client_id",
            sa.String(36),
            sa.ForeignKey("clients.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "confirmed_by_user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        *_stamps(),
    )
    op.create_index(
        "ix_tax_return_members_client_id", "tax_return_members", ["client_id"]
    )
    op.create_table(
        "tax_carryovers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tax_year", sa.Integer(), nullable=False),
        sa.Column(
            "return_id",
            sa.String(36),
            sa.ForeignKey("tax_returns.id", ondelete="CASCADE"),
        ),
        sa.Column(
            "client_id", sa.String(36), sa.ForeignKey("clients.id", ondelete="CASCADE")
        ),
        sa.Column("short_term", sa.Numeric(18, 2), nullable=False),
        sa.Column("long_term", sa.Numeric(18, 2), nullable=False),
        sa.Column(
            "entered_by_user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("entered_at", sa.DateTime(timezone=True)),
        sa.Column("note", sa.String(255)),
        *_stamps(),
        sa.CheckConstraint(
            "(return_id IS NULL) != (client_id IS NULL)", name="tax_carryover_one_owner"
        ),
        sa.CheckConstraint(
            "short_term <= 0 AND long_term <= 0", name="tax_carryover_is_a_loss"
        ),
        sa.UniqueConstraint("tax_year", "return_id", name="uq_tax_carryover_return"),
        sa.UniqueConstraint("tax_year", "client_id", name="uq_tax_carryover_client"),
    )
    op.create_index("ix_tax_carryovers_return_id", "tax_carryovers", ["return_id"])
    op.create_index("ix_tax_carryovers_client_id", "tax_carryovers", ["client_id"])


def downgrade() -> None:
    op.drop_index("ix_tax_carryovers_client_id", table_name="tax_carryovers")
    op.drop_index("ix_tax_carryovers_return_id", table_name="tax_carryovers")
    op.drop_table("tax_carryovers")
    op.drop_index("ix_tax_return_members_client_id", table_name="tax_return_members")
    op.drop_table("tax_return_members")
    op.drop_index("ix_tax_returns_tax_year", table_name="tax_returns")
    op.drop_table("tax_returns")
