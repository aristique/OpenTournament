"""Store draft and published tournaments."""

import sqlalchemy as sa
from alembic import op

revision = "0002_tournaments"
down_revision = "0001_game_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tournaments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("game_code", sa.String(32), sa.ForeignKey("games.code"), nullable=False),
        sa.Column("bracket_format", sa.String(24), nullable=False),
        sa.Column("team_capacity", sa.Integer(), nullable=False),
        sa.Column("match_best_of", sa.Integer(), nullable=False),
        sa.Column("final_best_of", sa.Integer(), nullable=False),
        sa.Column("registration_deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.CheckConstraint("registration_deadline < starts_at", name="ck_tournament_schedule"),
        sa.CheckConstraint("team_capacity IN (4, 8, 16, 32)", name="ck_tournament_capacity"),
        sa.CheckConstraint("match_best_of IN (1, 3, 5)", name="ck_tournament_match_series"),
        sa.CheckConstraint("final_best_of IN (1, 3, 5)", name="ck_tournament_final_series"),
        sa.CheckConstraint(
            "bracket_format IN ('single_elimination', 'double_elimination')",
            name="ck_tournament_bracket",
        ),
        sa.CheckConstraint("status IN ('draft', 'registration_open')", name="ck_tournament_status"),
    )
    op.create_index("ix_tournaments_owner_id", "tournaments", ["owner_id"])


def downgrade() -> None:
    op.drop_table("tournaments")
