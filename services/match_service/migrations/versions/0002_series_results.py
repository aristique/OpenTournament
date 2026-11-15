import sqlalchemy as sa
from alembic import op

revision = "0002_series_results"
down_revision = "0001_brackets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "series_results",
        sa.Column(
            "tournament_id", sa.Uuid(), sa.ForeignKey("brackets.tournament_id"), primary_key=True
        ),
        sa.Column("match_id", sa.String(12), primary_key=True),
        sa.Column("left_score", sa.Integer(), nullable=False),
        sa.Column("right_score", sa.Integer(), nullable=False),
        sa.Column("winner_id", sa.Uuid(), nullable=False),
        sa.Column("recorded_by", sa.Uuid(), nullable=False),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("series_results")
