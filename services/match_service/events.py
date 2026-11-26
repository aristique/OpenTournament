from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from pydantic import Field, TypeAdapter
from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Connection, Engine

from services.common.completion_queue import (
    MATCH_CORRECTED_ROUTING_KEY,
    MATCH_READY_ROUTING_KEY,
    connect,
    declare_event_queues,
    publish_event,
)
from services.common.match_corrected_event import (
    MatchCorrected,
    MatchCorrectedPayload,
    MatchCorrectionDetails,
)
from services.common.match_ready_event import MatchReady
from services.match_service.database import brackets, ready_outbox

MatchEvent = MatchReady | MatchCorrected
event_schema = TypeAdapter[MatchEvent](Annotated[MatchEvent, Field(discriminator="event_type")])


def enqueue_match_event(connection: Connection, event: MatchEvent) -> None:
    connection.execute(
        insert(ready_outbox).values(
            event_id=event.event_id,
            event=event.model_dump(mode="json"),
            created_at=event.occurred_at,
        )
    )


def enqueue_correction(
    connection: Connection,
    tournament_id: UUID,
    details: MatchCorrectionDetails,
    request_id: UUID,
) -> None:
    launch_id = connection.execute(
        select(brackets.c.launch_id).where(brackets.c.tournament_id == tournament_id)
    ).scalar_one()
    enqueue_match_event(
        connection,
        MatchCorrected(
            event_id=uuid4(),
            event_type="MatchCorrected",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            producer="match",
            aggregate_id=tournament_id,
            aggregate_version=details.result.version,
            request_id=request_id,
            payload=MatchCorrectedPayload(launch_id=launch_id, match_correction=details),
        ),
    )


def publish_match_events(engine: Engine) -> None:
    with engine.connect() as connection:
        pending = connection.scalars(
            select(ready_outbox.c.event)
            .where(ready_outbox.c.published_at.is_(None))
            .order_by(ready_outbox.c.created_at, ready_outbox.c.event_id)
            .limit(8)
        ).all()
    if not pending:
        return
    with connect() as broker:
        channel = broker.channel()
        declare_event_queues(channel)
        channel.confirm_delivery()
        for document in pending:
            event = event_schema.validate_python(document)
            routing_key = (
                MATCH_READY_ROUTING_KEY
                if isinstance(event, MatchReady)
                else MATCH_CORRECTED_ROUTING_KEY
            )
            publish_event(channel, routing_key, event)
            with engine.begin() as connection:
                connection.execute(
                    update(ready_outbox)
                    .where(ready_outbox.c.event_id == event.event_id)
                    .values(published_at=func.now())
                )
