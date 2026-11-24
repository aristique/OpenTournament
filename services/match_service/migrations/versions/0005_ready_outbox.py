import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_ready_outbox"
down_revision = "0004_completion_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ready_outbox",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("event", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_ready_outbox_pending",
        "ready_outbox",
        ["created_at"],
        postgresql_where=sa.text("published_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("ready_outbox")
