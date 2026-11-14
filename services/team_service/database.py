import os

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.engine import URL, Connection

CURRENT_SCHEMA_REVISION = "0002_invitations"


class SchemaNotReadyError(RuntimeError):
    """Team database migration has not reached the expected revision."""


metadata = MetaData()
teams = Table(
    "teams",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("name", String(80), nullable=False),
    Column("game_code", String(32), nullable=False),
    Column("captain_id", Uuid, nullable=False),
    UniqueConstraint("id", "game_code", name="uq_teams_id_game"),
)
memberships = Table(
    "memberships",
    metadata,
    Column("team_id", Uuid, primary_key=True),
    Column("user_id", Uuid, primary_key=True),
    Column("game_code", String(32), nullable=False),
    UniqueConstraint("user_id", "game_code", name="uq_memberships_user_game"),
    ForeignKeyConstraint(
        ["team_id", "game_code"], ["teams.id", "teams.game_code"], ondelete="CASCADE"
    ),
)


invitations = Table(
    "invitations",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("team_id", Uuid, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("recipient_id", Uuid, nullable=False, index=True),
    Column("recipient_name", String(50), nullable=False),
    Column("status", String(8), nullable=False),
    CheckConstraint("status IN ('pending', 'accepted', 'declined')", name="ck_invitations_status"),
)
Index(
    "uq_invitations_pending",
    invitations.c.team_id,
    invitations.c.recipient_id,
    unique=True,
    postgresql_where=invitations.c.status == "pending",
)


def require_current_schema(connection: Connection) -> None:
    if connection.scalars(text("SELECT version_num FROM alembic_version")).all() != [
        CURRENT_SCHEMA_REVISION
    ]:
        raise SchemaNotReadyError()


def database_url() -> URL:
    required = ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError(f"Missing database settings: {', '.join(missing)}")
    return URL.create(
        "postgresql+psycopg",
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        database=os.environ["DB_NAME"],
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )
