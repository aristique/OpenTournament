import os

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import URL

metadata = MetaData()

registration_locks = Table(
    "registration_locks",
    metadata,
    Column("tournament_id", Uuid, primary_key=True),
    Column("snapshot_id", Uuid),
    Column("cancelled", Boolean, nullable=False, server_default="false"),
)

entries = Table(
    "entries",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("tournament_id", Uuid, nullable=False, index=True),
    Column("team_id", Uuid, nullable=False),
    Column("team_name", String(80), nullable=False),
    Column("submitted_by", Uuid, nullable=False),
    Column("status", String(16), nullable=False),
    Column("reason", String(500)),
    Column("roster_snapshot", JSONB),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("id", "tournament_id", name="uq_entries_id_tournament"),
    CheckConstraint(
        "status IN ('pending','accepted','rejected','withdrawn')", name="ck_entry_status"
    ),
    CheckConstraint(
        "status <> 'accepted' OR roster_snapshot IS NOT NULL", name="ck_entry_snapshot"
    ),
)
Index(
    "uq_entries_active_team",
    entries.c.tournament_id,
    entries.c.team_id,
    unique=True,
    postgresql_where=entries.c.status.in_(("pending", "accepted")),
)

accepted_players = Table(
    "accepted_players",
    metadata,
    Column("tournament_id", Uuid, primary_key=True),
    Column("user_id", Uuid, primary_key=True),
    Column("entry_id", Uuid, nullable=False, index=True),
    ForeignKeyConstraint(
        ["entry_id", "tournament_id"],
        ["entries.id", "entries.tournament_id"],
        ondelete="CASCADE",
    ),
)
decision_outbox = Table(
    "decision_outbox",
    metadata,
    Column("event_id", Uuid, primary_key=True),
    Column("event", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("published_at", DateTime(timezone=True)),
)
Index(
    "ix_decision_outbox_pending",
    decision_outbox.c.created_at,
    postgresql_where=decision_outbox.c.published_at.is_(None),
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
