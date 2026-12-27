"""start the engine's own history in the saa schema

Creates nothing: the schema and the login come from create_login.sql, and each
table arrives with the step that needs it. This revision is the root the
engine's migrations build on, and puts the version table inside saa.

Revision ID: 5e1c8a0d3b27
Revises:
Create Date: 2026-12-27 18:00:00.000000

"""

# revision identifiers, used by Alembic.
revision = "5e1c8a0d3b27"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
