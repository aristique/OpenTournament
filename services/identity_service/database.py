import os

from sqlalchemy import Column, MetaData, String, Table, Text, UniqueConstraint, Uuid, text
from sqlalchemy.engine import URL, Connection

CURRENT_SCHEMA_REVISION = "0002_unique_logins"


class SchemaNotReadyError(RuntimeError):
    """The identity database has not reached this application's schema version."""


metadata = MetaData()

users = Table(
    "users",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("login", String(32), nullable=False),
    Column("display_name", String(50), nullable=False),
    Column("password_hash", Text, nullable=False),
    UniqueConstraint("login", name="uq_users_login"),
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
