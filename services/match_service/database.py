import os

from sqlalchemy import Column, MetaData, String, Table, Uuid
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


def database_url() -> URL:
    return URL.create(
        "postgresql+psycopg",
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        database=os.environ["DB_NAME"],
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )
