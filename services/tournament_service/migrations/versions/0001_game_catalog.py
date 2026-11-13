"""Create and seed the initial game catalog."""

import sqlalchemy as sa
from alembic import op

revision = "0001_game_catalog"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    catalog = op.create_table(
        "games",
        sa.Column("code", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("team_size", sa.Integer(), nullable=False),
        sa.CheckConstraint("team_size > 0", name="positive_team_size"),
    )
    op.bulk_insert(
        catalog,
        [
            {"code": "cs2", "name": "Counter-Strike 2", "team_size": 5},
            {"code": "dota2", "name": "Dota 2", "team_size": 5},
            {"code": "valorant", "name": "VALORANT", "team_size": 5},
        ],
    )


def downgrade() -> None:
    op.drop_table("games")
