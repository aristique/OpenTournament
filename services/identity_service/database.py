import os

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.engine import URL, Connection

CURRENT_SCHEMA_REVISION = "0006_friendships"


class SchemaNotReadyError(RuntimeError):
    """The identity database has not reached this application's schema version."""


metadata = MetaData()

users = Table(
    "users",
    metadata,
    Column("id", Uuid, primary_key=True),
    # Retained only for pre-email accounts; new accounts do not receive a legacy login.
    Column("login", String(32), nullable=True),
    Column("email", String(254), nullable=True),
    Column("display_name", String(50), nullable=False),
    Column("nickname", String(32), nullable=False),
    Column("password_hash", Text, nullable=False),
    UniqueConstraint("login", name="uq_users_login"),
    UniqueConstraint("email", name="uq_users_email"),
    UniqueConstraint("nickname", name="uq_users_nickname"),
)

sessions = Table(
    "sessions",
    metadata,
    Column("session_hash", String(64), primary_key=True),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("csrf_token", String(64), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
)

friendships = Table(
    "friendships",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column(
        "requester_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    ),
    Column(
        "recipient_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    ),
    Column("accepted", Boolean, nullable=False),
    CheckConstraint("requester_id <> recipient_id", name="ck_friendships_different_players"),
)
Index(
    "uq_friendships_pair",
    func.least(friendships.c.requester_id, friendships.c.recipient_id),
    func.greatest(friendships.c.requester_id, friendships.c.recipient_id),
    unique=True,
)


def require_current_schema(connection: Connection) -> None:
    versions = connection.scalars(text("SELECT version_num FROM alembic_version")).all()
    if versions != [CURRENT_SCHEMA_REVISION]:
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
