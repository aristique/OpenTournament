import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003_corrections_completion"
down_revision = "0002_series_results"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("series_results", sa.Column("reason", sa.String(500)))
    op.create_table(
        "result_history",
        sa.Column(
            "tournament_id", sa.Uuid(), sa.ForeignKey("brackets.tournament_id"), primary_key=True
        ),
        sa.Column("match_id", sa.String(12), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=False),
        sa.Column("result", JSONB(), nullable=False),
    )
    op.create_table(
        "completion_outbox",
        sa.Column(
            "tournament_id", sa.Uuid(), sa.ForeignKey("brackets.tournament_id"), primary_key=True
        ),
        sa.Column("launch_id", sa.Uuid(), nullable=False),
        sa.Column("champion_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
    )
    # A tournament may already have a champion from the previous release.
    op.execute("""
        INSERT INTO completion_outbox (tournament_id, launch_id, champion_id)
        SELECT b.tournament_id, b.launch_id, champion.winner_id
        FROM brackets b
        JOIN LATERAL (
            SELECT r.winner_id
            FROM series_results r
            WHERE r.tournament_id = b.tournament_id AND (
                (b.document->>'bracket_format' = 'single_elimination'
                    AND r.match_id = (b.document -> 'matches' -> (-1) ->> 'id'))
                OR (b.document->>'bracket_format' = 'double_elimination'
                    AND (r.match_id = 'GF-R' OR (r.match_id = 'GF' AND r.left_score > r.right_score)))
            )
            ORDER BY (r.match_id = 'GF-R') DESC LIMIT 1
        ) champion ON true
    """)


def downgrade() -> None:
    op.drop_table("completion_outbox")
    op.drop_table("result_history")
    op.drop_column("series_results", "reason")
