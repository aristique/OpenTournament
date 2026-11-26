import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004_match_corrections"
down_revision = "0003_ready_matches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("match_correction", JSONB()))


def downgrade() -> None:
    op.drop_column("notifications", "match_correction")
