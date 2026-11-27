import sqlalchemy as sa
from alembic import op

revision = "0004_cancellation"
down_revision = "0003_decision_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "registration_locks",
        sa.Column(
            "cancelled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("registration_locks", "cancelled")
