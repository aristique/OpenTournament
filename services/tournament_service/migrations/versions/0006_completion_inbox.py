import sqlalchemy as sa
from alembic import op

revision = "0006_completion_inbox"
down_revision = "0005_completion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "completion_inbox",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "processed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_table("completion_inbox")
