import os

from sqlalchemy import Column, DateTime, ForeignKey, Integer, MetaData, String, Table, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import URL

metadata = MetaData()
brackets = Table(
    "brackets",
    metadata,
    Column("tournament_id", Uuid, primary_key=True),
    Column("launch_id", Uuid, nullable=False, unique=True),
    Column("request_hash", String(64), nullable=False),
    Column("document", JSONB, nullable=False),
)
series_results = Table(
    "series_results",
    metadata,
    Column("tournament_id", Uuid, ForeignKey("brackets.tournament_id"), primary_key=True),
    Column("match_id", String(12), primary_key=True),
    Column("left_score", Integer, nullable=False),
    Column("right_score", Integer, nullable=False),
    Column("winner_id", Uuid, nullable=False),
    Column("recorded_by", Uuid, nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("version", Integer, nullable=False),
    Column("reason", String(500)),
)
result_history = Table(
    "result_history",
    metadata,
    Column("tournament_id", Uuid, ForeignKey("brackets.tournament_id"), primary_key=True),
    Column("match_id", String(12), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("recorded_by", Uuid, nullable=False),
    Column("result", JSONB, nullable=False),
)
completion_outbox = Table(
    "completion_outbox",
    metadata,
    Column("tournament_id", Uuid, ForeignKey("brackets.tournament_id"), primary_key=True),
    Column("launch_id", Uuid, nullable=False),
    Column("champion_id", Uuid, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("published_at", DateTime(timezone=True)),
    Column("event_id", Uuid, nullable=False, unique=True, server_default=func.gen_random_uuid()),
    Column("request_id", Uuid, nullable=False, server_default=func.gen_random_uuid()),
)
# The existing table now holds both ready-match and correction events.
ready_outbox = Table(
    "ready_outbox",
    metadata,
    Column("event_id", Uuid, primary_key=True),
    Column("event", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("published_at", DateTime(timezone=True)),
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
