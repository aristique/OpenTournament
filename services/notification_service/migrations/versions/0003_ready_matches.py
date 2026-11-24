import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003_ready_matches"
down_revision = "0002_entry_decisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("match_ready", JSONB()))


def downgrade() -> None:
    op.drop_column("notifications", "match_ready")
