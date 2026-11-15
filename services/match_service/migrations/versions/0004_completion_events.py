import sqlalchemy as sa
from alembic import op

revision = "0004_completion_events"
down_revision = "0003_corrections_completion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("completion_outbox", "delivered_at", new_column_name="published_at")
    op.add_column(
        "completion_outbox",
        sa.Column("event_id", sa.Uuid(), nullable=False, server_default=sa.func.gen_random_uuid()),
    )
    op.add_column(
        "completion_outbox",
        sa.Column(
            "request_id", sa.Uuid(), nullable=False, server_default=sa.func.gen_random_uuid()
        ),
    )
    op.create_unique_constraint("uq_completion_event", "completion_outbox", ["event_id"])


def downgrade() -> None:
    op.drop_constraint("uq_completion_event", "completion_outbox", type_="unique")
    op.drop_column("completion_outbox", "request_id")
    op.drop_column("completion_outbox", "event_id")
    op.alter_column("completion_outbox", "published_at", new_column_name="delivered_at")
