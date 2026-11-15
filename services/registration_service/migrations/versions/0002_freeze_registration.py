"""Associate a fixed set of accepted entries with a snapshot ID."""

import sqlalchemy as sa
from alembic import op

revision = "0002_freeze_registration"
down_revision = "0001_entries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("registration_locks", sa.Column("snapshot_id", sa.Uuid()))


def downgrade() -> None:
    op.drop_column("registration_locks", "snapshot_id")
