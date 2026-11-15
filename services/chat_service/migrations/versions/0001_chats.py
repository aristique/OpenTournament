import sqlalchemy as sa
from alembic import op

revision = "0001_chats"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "direct_chats",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("first_user", sa.Uuid(), nullable=False),
        sa.Column("second_user", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("first_user", "second_user", name="uq_direct_pair"),
        sa.CheckConstraint("first_user < second_user", name="ck_direct_pair_order"),
    )
    op.create_index("ix_direct_chats_expires_at", "direct_chats", ["expires_at"])
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("chat_id", sa.Uuid(), sa.ForeignKey("direct_chats.id", ondelete="CASCADE")),
        sa.Column("team_id", sa.Uuid()),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("author_name", sa.String(64), nullable=False),
        sa.Column("text", sa.String(2000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "(chat_id IS NOT NULL AND team_id IS NULL AND expires_at IS NULL) OR "
            "(chat_id IS NULL AND team_id IS NOT NULL AND expires_at IS NOT NULL)",
            name="ck_message_channel",
        ),
    )
    op.create_index("ix_messages_expires_at", "messages", ["expires_at"])
    op.create_index("ix_chat_messages_history", "messages", ["chat_id", "created_at", "id"])
    op.create_index("ix_team_messages_history", "messages", ["team_id", "created_at", "id"])


def downgrade() -> None:
    op.drop_table("messages")
    op.drop_table("direct_chats")
