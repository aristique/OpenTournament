import os

from sqlalchemy import Column, DateTime, Index, MetaData, String, Table, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import URL

metadata = MetaData()
notifications = Table(
    "notifications",
    metadata,
    Column("event_id", Uuid, primary_key=True),
    Column("recipient_id", Uuid, primary_key=True),
    Column("tournament_id", Uuid, nullable=False),
    Column("tournament_name", String(100), nullable=False),
    Column("champion_name", String(80)),
    Column("entry_decision", JSONB),
    Column("match_ready", JSONB),
    Column("match_correction", JSONB),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("read_at", DateTime(timezone=True)),
)
Index(
    "ix_notifications_recipient_time",
    notifications.c.recipient_id,
    notifications.c.created_at,
    notifications.c.event_id,
)
Index(
    "ix_notifications_unread",
    notifications.c.recipient_id,
    postgresql_where=notifications.c.read_at.is_(None),
)


def database_url() -> URL:
    return URL.create(
        "postgresql+psycopg",
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        database=os.environ["DB_NAME"],
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )
