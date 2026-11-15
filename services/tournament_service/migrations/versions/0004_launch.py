"""Persist the start operation before requesting a bracket."""

import sqlalchemy as sa
from alembic import op

revision = "0004_launch"
down_revision = "0003_close_registration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tournaments", sa.Column("launch_id", sa.Uuid()))
    op.drop_constraint("ck_tournament_status", "tournaments", type_="check")
    op.drop_constraint("ck_tournament_registration_snapshot", "tournaments", type_="check")
    op.create_check_constraint(
        "ck_tournament_status",
        "tournaments",
        "status IN ('draft', 'registration_open', 'registration_closed', 'starting', 'in_progress')",
    )
    op.create_check_constraint(
        "ck_tournament_registration_snapshot",
        "tournaments",
        "(status IN ('registration_closed', 'starting', 'in_progress')) = "
        "(registration_snapshot_id IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_tournament_launch",
        "tournaments",
        "(status IN ('starting', 'in_progress')) = (launch_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_tournament_launch", "tournaments", type_="check")
    op.drop_constraint("ck_tournament_status", "tournaments", type_="check")
    op.drop_constraint("ck_tournament_registration_snapshot", "tournaments", type_="check")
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
    op.drop_column("tournaments", "launch_id")
