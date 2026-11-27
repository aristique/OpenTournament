import sqlalchemy as sa
from alembic import op

revision = "0007_cancellation"
down_revision = "0006_completion_inbox"
branch_labels = None
depends_on = None


def replace_constraints(cancellation: bool) -> None:
    extra = ", 'cancelling', 'cancelled'" if cancellation else ""
    snapshot = (
        "(status IN ('registration_closed', 'starting', 'in_progress', 'completed')) = "
        "(registration_snapshot_id IS NOT NULL)"
    )
    if cancellation:
        snapshot = f"status IN ('cancelling', 'cancelled') OR ({snapshot})"
    for name, rule in (
        (
            "ck_tournament_status",
            (
                "status IN ('draft', 'registration_open', "
                f"'registration_closed', 'starting', 'in_progress', 'completed'{extra})"
            ),
        ),
        ("ck_tournament_registration_snapshot", snapshot),
    ):
        op.drop_constraint(name, "tournaments", type_="check")
        op.create_check_constraint(name, "tournaments", rule)


def upgrade() -> None:
    op.add_column("tournaments", sa.Column("cancellation_reason", sa.String(500)))
    replace_constraints(cancellation=True)
    op.create_check_constraint(
        "ck_tournament_cancellation_reason",
        "tournaments",
        "(status IN ('cancelling', 'cancelled')) = (cancellation_reason IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_tournament_cancellation_reason", "tournaments", type_="check")
    replace_constraints(cancellation=False)
    op.drop_column("tournaments", "cancellation_reason")
