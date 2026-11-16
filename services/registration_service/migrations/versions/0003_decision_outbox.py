import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003_decision_outbox"
down_revision = "0002_freeze_registration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "decision_outbox",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("event", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_decision_outbox_pending",
        "decision_outbox",
        ["created_at"],
        postgresql_where=sa.text("published_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("decision_outbox")
