from pika import BasicProperties
from sqlalchemy import func, select, update
from sqlalchemy.engine import Engine

from services.common.completion_event import CompletionPayload, TournamentCompleted
from services.common.completion_queue import (
    EXCHANGE,
    ROUTING_KEY,
    connect,
    declare_completion_queue,
)
from services.match_service.database import brackets, completion_outbox


def publish_completions(engine: Engine) -> None:
    with engine.connect() as connection:
        pending = connection.execute(
            select(completion_outbox, brackets.c.document)
            .join(brackets, brackets.c.tournament_id == completion_outbox.c.tournament_id)
            .where(completion_outbox.c.published_at.is_(None))
            .order_by(completion_outbox.c.created_at)
            .limit(8)
        ).all()
    if not pending:
        return
    with connect() as broker:
        channel = broker.channel()
        declare_completion_queue(channel)
        channel.confirm_delivery()
        for row in pending:
            champion_name = next(
                team["team_name"]
                for team in row.document["teams"]
                if team["team_id"] == str(row.champion_id)
            )
            event = TournamentCompleted(
                event_id=row.event_id,
                event_type="TournamentCompleted",
                schema_version=1,
                occurred_at=row.created_at,
                producer="match",
                aggregate_id=row.tournament_id,
                aggregate_version=1,
                request_id=row.request_id,
                payload=CompletionPayload(
                    launch_id=row.launch_id,
                    champion_id=row.champion_id,
                    champion_name=champion_name,
                ),
            )
            channel.basic_publish(
                exchange=EXCHANGE,
                routing_key=ROUTING_KEY,
                body=event.model_dump_json().encode(),
                properties=BasicProperties(
                    content_type="application/json",
                    delivery_mode=2,
                    message_id=str(event.event_id),
                    type=event.event_type,
                ),
                mandatory=True,
            )
            with engine.begin() as connection:
                connection.execute(
                    update(completion_outbox)
                    .where(completion_outbox.c.event_id == event.event_id)
                    .values(published_at=func.now())
                )
