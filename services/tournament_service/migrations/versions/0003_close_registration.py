"""Record the immutable entrant snapshot when registration closes."""

import sqlalchemy as sa
from alembic import op

revision = "0003_close_registration"
down_revision = "0002_tournaments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tournaments", sa.Column("registration_snapshot_id", sa.Uuid()))
    op.drop_constraint("ck_tournament_status", "tournaments", type_="check")
    op.create_check_constraint(
        "ck_tournament_status",
        "tournaments",
        "status IN ('draft', 'registration_open', 'registration_closed')",
    )
    op.create_check_constraint(
        "ck_tournament_registration_snapshot",
        "tournaments",
        "(status = 'registration_closed') = (registration_snapshot_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_tournament_registration_snapshot", "tournaments", type_="check")
    op.drop_constraint("ck_tournament_status", "tournaments", type_="check")
    op.create_check_constraint(
        "ck_tournament_status", "tournaments", "status IN ('draft', 'registration_open')"
    )
    op.drop_column("tournaments", "registration_snapshot_id")
