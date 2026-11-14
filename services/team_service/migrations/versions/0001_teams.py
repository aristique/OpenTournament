"""Create teams and their initial memberships."""

import sqlalchemy as sa
from alembic import op

revision = "0001_teams"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "teams",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("game_code", sa.String(32), nullable=False),
        sa.Column("captain_id", sa.Uuid(), nullable=False),
        sa.UniqueConstraint("id", "game_code", name="uq_teams_id_game"),
    )
    op.create_table(
        "memberships",
        sa.Column("team_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), primary_key=True),
        sa.Column("game_code", sa.String(32), nullable=False),
        sa.UniqueConstraint("user_id", "game_code", name="uq_memberships_user_game"),
        sa.ForeignKeyConstraint(
            ["team_id", "game_code"], ["teams.id", "teams.game_code"], ondelete="CASCADE"
        ),
    )


def downgrade() -> None:
    op.drop_table("memberships")
    op.drop_table("teams")
