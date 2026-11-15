"""Store team applications and reserve one place per player within a tournament."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_entries"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("registration_locks", sa.Column("tournament_id", sa.Uuid(), primary_key=True))
    op.create_table(
        "entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tournament_id", sa.Uuid(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("team_name", sa.String(80), nullable=False),
        sa.Column("submitted_by", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(500)),
        sa.Column("roster_snapshot", JSONB),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("id", "tournament_id", name="uq_entries_id_tournament"),
        sa.CheckConstraint(
            "status IN ('pending','accepted','rejected','withdrawn')", name="ck_entry_status"
        ),
        sa.CheckConstraint(
            "status <> 'accepted' OR roster_snapshot IS NOT NULL", name="ck_entry_snapshot"
        ),
    )
    op.create_index("ix_entries_tournament_id", "entries", ["tournament_id"])
    op.create_index(
        "uq_entries_active_team",
        "entries",
        ["tournament_id", "team_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending','accepted')"),
    )
    op.create_table(
        "accepted_players",
        sa.Column("tournament_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), primary_key=True),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entry_id", "tournament_id"],
            ["entries.id", "entries.tournament_id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_accepted_players_entry_id", "accepted_players", ["entry_id"])


def downgrade() -> None:
    op.drop_table("accepted_players")
    op.drop_table("entries")
    op.drop_table("registration_locks")
