"""Store invitations separately from team memberships."""

import sqlalchemy as sa
from alembic import op

revision = "0002_invitations"
down_revision = "0001_teams"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "invitations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "team_id", sa.Uuid(), sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("recipient_id", sa.Uuid(), nullable=False),
        sa.Column("recipient_name", sa.String(50), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined')", name="ck_invitations_status"
        ),
    )
    op.create_index("ix_invitations_recipient_id", "invitations", ["recipient_id"])
    op.create_index(
        "uq_invitations_pending",
        "invitations",
        ["team_id", "recipient_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index("ix_invitations_team_id", "invitations", ["team_id"])


def downgrade() -> None:
    op.drop_table("invitations")
