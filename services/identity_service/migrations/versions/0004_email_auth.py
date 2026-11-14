"""Use email credentials without inventing addresses for legacy accounts."""

import sqlalchemy as sa
from alembic import op

revision = "0004_email_auth"
down_revision = "0003_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("email", sa.String(254), nullable=True))
    op.alter_column("users", "login", existing_type=sa.String(32), nullable=True)
    op.create_unique_constraint("uq_users_email", "users", ["email"])


def downgrade() -> None:
    # Email-only accounts cannot be converted into nick-based credentials implicitly.
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT count(*) FROM users WHERE login IS NULL")):
        raise RuntimeError("Email-only accounts exist; downgrade would lose their credentials")
    op.drop_constraint("uq_users_email", "users", type_="unique")
    op.alter_column("users", "login", existing_type=sa.String(32), nullable=False)
    op.drop_column("users", "email")
