import os

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    Uuid,
    func,
)
from sqlalchemy.engine import URL

metadata = MetaData()
games = Table(
    "games",
    metadata,
    Column("code", String(32), primary_key=True),
    Column("name", String(100), nullable=False),
    Column("team_size", Integer, nullable=False),
)
tournaments = Table(
    "tournaments",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("owner_id", Uuid, nullable=False, index=True),
    Column("name", String(100), nullable=False),
    Column("description", Text, nullable=False),
    Column("game_code", String(32), ForeignKey("games.code"), nullable=False),
    Column("bracket_format", String(24), nullable=False),
    Column("team_capacity", Integer, nullable=False),
    Column("match_best_of", Integer, nullable=False),
    Column("final_best_of", Integer, nullable=False),
    Column("registration_deadline", DateTime(timezone=True), nullable=False),
    Column("starts_at", DateTime(timezone=True), nullable=False),
    Column("status", String(24), nullable=False),
    Column("registration_snapshot_id", Uuid),
    Column("launch_id", Uuid),
    Column("champion_id", Uuid),
    Column("cancellation_reason", String(500)),
)
completion_inbox = Table(
    "completion_inbox",
    metadata,
    Column("event_id", Uuid, primary_key=True),
    Column("processed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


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
