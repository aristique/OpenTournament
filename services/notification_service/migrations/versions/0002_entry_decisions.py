import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002_entry_decisions"
down_revision = "0001_notifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("entry_decision", JSONB()))


def downgrade() -> None:
    op.drop_column("notifications", "entry_decision")
