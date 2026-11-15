import sqlalchemy as sa
from alembic import op

revision = "0005_completion"
down_revision = "0004_launch"
branch_labels = None
depends_on = None


def replace_constraints(completed: bool) -> None:
    extra = ", 'completed'" if completed else ""
    for name, rule in (
        (
            "ck_tournament_status",
            f"status IN ('draft', 'registration_open', 'registration_closed', 'starting', 'in_progress'{extra})",
        ),
        (
            "ck_tournament_registration_snapshot",
            f"(status IN ('registration_closed', 'starting', 'in_progress'{extra})) = (registration_snapshot_id IS NOT NULL)",
        ),
        (
            "ck_tournament_launch",
            f"(status IN ('starting', 'in_progress'{extra})) = (launch_id IS NOT NULL)",
        ),
    ):
        op.drop_constraint(name, "tournaments", type_="check")
        op.create_check_constraint(name, "tournaments", rule)


def upgrade() -> None:
    op.add_column("tournaments", sa.Column("champion_id", sa.Uuid()))
    replace_constraints(completed=True)
    op.create_check_constraint(
        "ck_tournament_champion",
        "tournaments",
        "(status = 'completed') = (champion_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_tournament_champion", "tournaments", type_="check")
    replace_constraints(completed=False)
    op.drop_column("tournaments", "champion_id")
