from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Connection, Engine

from services.common.completion_queue import (
    DECISION_ROUTING_KEY,
    connect,
    declare_event_queues,
    publish_event,
)
from services.common.registration_event import (
    EntryDecisionDetails,
    RegistrationDecided,
    RegistrationDecisionPayload,
)
from services.registration_service.database import decision_outbox


def enqueue_decision(
    connection: Connection,
    *,
    tournament_id: UUID,
    tournament_name: str,
    captain_id: UUID,
    entry_id: UUID,
    decision: EntryDecisionDetails,
    request_id: UUID,
) -> None:
    event = RegistrationDecided(
        event_id=uuid4(),
        event_type="RegistrationDecided",
        schema_version=1,
        occurred_at=datetime.now(UTC),
        producer="registration",
        aggregate_id=entry_id,
        aggregate_version=2 if decision.decision == "revoke" else 1,
        request_id=request_id,
        payload=RegistrationDecisionPayload(
            tournament_id=tournament_id,
            tournament_name=tournament_name,
            captain_id=captain_id,
            entry_decision=decision,
        ),
    )
    connection.execute(
        insert(decision_outbox).values(
            event_id=event.event_id,
            event=event.model_dump(mode="json"),
            created_at=event.occurred_at,
        )
    )


def publish_decisions(engine: Engine) -> None:
    with engine.connect() as connection:
        pending = connection.scalars(
            select(decision_outbox.c.event)
            .where(decision_outbox.c.published_at.is_(None))
            .order_by(decision_outbox.c.created_at, decision_outbox.c.event_id)
            .limit(8)
        ).all()
    if not pending:
        return
    with connect() as broker:
        channel = broker.channel()
        declare_event_queues(channel)
        channel.confirm_delivery()
        for document in pending:
            event = RegistrationDecided.model_validate(document)
            publish_event(channel, DECISION_ROUTING_KEY, event)
            with engine.begin() as connection:
                connection.execute(
                    update(decision_outbox)
                    .where(decision_outbox.c.event_id == event.event_id)
                    .values(published_at=func.now())
                )
