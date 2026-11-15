import os

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.engine import URL

metadata = MetaData()

direct_chats = Table(
    "direct_chats",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("first_user", Uuid, nullable=False),
    Column("second_user", Uuid, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False, index=True),
    UniqueConstraint("first_user", "second_user", name="uq_direct_pair"),
    CheckConstraint("first_user < second_user", name="ck_direct_pair_order"),
)

messages = Table(
    "messages",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("chat_id", Uuid, ForeignKey("direct_chats.id", ondelete="CASCADE")),
    Column("team_id", Uuid),
    Column("author_id", Uuid, nullable=False),
    Column("author_name", String(64), nullable=False),
    Column("text", String(2000), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), index=True),
    CheckConstraint(
        "(chat_id IS NOT NULL AND team_id IS NULL AND expires_at IS NULL) OR "
        "(chat_id IS NULL AND team_id IS NOT NULL AND expires_at IS NOT NULL)",
        name="ck_message_channel",
    ),
)
Index("ix_chat_messages_history", messages.c.chat_id, messages.c.created_at, messages.c.id)
Index("ix_team_messages_history", messages.c.team_id, messages.c.created_at, messages.c.id)


def database_url() -> URL:
    return URL.create(
        "postgresql+psycopg",
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        database=os.environ["DB_NAME"],
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )
