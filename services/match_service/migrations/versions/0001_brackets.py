import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_brackets"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "brackets",
        sa.Column("tournament_id", sa.Uuid(), primary_key=True),
        sa.Column("launch_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("document", JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("brackets")
