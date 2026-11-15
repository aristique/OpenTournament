"""Store one friendship or pending request per pair of players."""

import sqlalchemy as sa
from alembic import op

revision = "0006_friendships"
down_revision = "0005_nicknames"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "friendships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "requester_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "recipient_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.CheckConstraint("requester_id <> recipient_id", name="ck_friendships_different_players"),
    )
    op.create_index("ix_friendships_requester_id", "friendships", ["requester_id"])
    op.create_index("ix_friendships_recipient_id", "friendships", ["recipient_id"])
    op.create_index(
        "uq_friendships_pair",
        "friendships",
        [
            sa.text("least(requester_id, recipient_id)"),
            sa.text("greatest(requester_id, recipient_id)"),
        ],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("friendships")
