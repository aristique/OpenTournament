"""Assign existing accounts stable, unique nicknames."""

from unicodedata import normalize

import sqlalchemy as sa
from alembic import op

revision = "0005_nicknames"
down_revision = "0004_email_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("nickname", sa.String(32), nullable=True))
    connection = op.get_bind()
    users = sa.table(
        "users", sa.column("id", sa.Uuid()), sa.column("display_name"), sa.column("nickname")
    )
    used: set[str] = set()
    for user in connection.execute(
        sa.select(users.c.id, users.c.display_name).order_by(users.c.id)
    ):
        name = normalize("NFKC", user.display_name).casefold()
        base = "".join(char if char.isalnum() or char in "_-" else "_" for char in name)
        base = base[:32].strip("_-")
        if len(base) < 2:
            base = "player"
        nickname = base
        suffix = 2
        while nickname in used:
            ending = f"_{suffix}"
            nickname = base[: 32 - len(ending)] + ending
            suffix += 1
        used.add(nickname)
        connection.execute(users.update().where(users.c.id == user.id).values(nickname=nickname))
    op.alter_column("users", "nickname", existing_type=sa.String(32), nullable=False)
    op.create_unique_constraint("uq_users_nickname", "users", ["nickname"])


def downgrade() -> None:
    op.drop_constraint("uq_users_nickname", "users", type_="unique")
    op.drop_column("users", "nickname")
