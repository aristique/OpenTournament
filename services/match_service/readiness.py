from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Connection, Engine

from services.common.completion_queue import (
    MATCH_READY_ROUTING_KEY,
    connect,
    declare_event_queues,
    publish_event,
)
from services.common.match_ready_event import MatchReady, MatchReadyPayload, ReadyMatchDetails
from services.match_service.bracket import Bracket
from services.match_service.database import brackets, ready_outbox


def enqueue_ready_matches(
    connection: Connection,
    tournament_id: UUID,
    graph: Bracket,
    team_names: Mapping[UUID, str],
    previous: Mapping[str, UUID] | None,
    winners: Mapping[str, UUID],
    request_id: UUID,
) -> None:
    for match in graph.matches:
        if graph.status(match.id, winners) != "ready":
            continue
        left, right = graph.participants(match.id, winners)
        if (
            previous is not None
            and graph.status(match.id, previous) == "ready"
            and graph.participants(match.id, previous) == (left, right)
        ):
            continue
        if left is None or right is None:
            continue
        launch_id = connection.execute(
            select(brackets.c.launch_id).where(brackets.c.tournament_id == tournament_id)
        ).scalar_one()
        event = MatchReady(
            event_id=uuid4(),
            event_type="MatchReady",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            producer="match",
            aggregate_id=tournament_id,
            aggregate_version=1,
            request_id=request_id,
            payload=MatchReadyPayload(
                launch_id=launch_id,
                match_ready=ReadyMatchDetails.model_validate(
                    {
                        "match_id": match.id,
                        "best_of": match.best_of,
                        "left_team_id": left,
                        "left_team_name": team_names[left],
                        "right_team_id": right,
                        "right_team_name": team_names[right],
                    }
                ),
            ),
        )
        connection.execute(
            insert(ready_outbox).values(
                event_id=event.event_id,
                event=event.model_dump(mode="json"),
                created_at=event.occurred_at,
            )
        )


def publish_ready_matches(engine: Engine) -> None:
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
            event = MatchReady.model_validate(document)
            publish_event(channel, MATCH_READY_ROUTING_KEY, event)
            with engine.begin() as connection:
                connection.execute(
                    update(ready_outbox)
                    .where(ready_outbox.c.event_id == event.event_id)
                    .values(published_at=func.now())
                )
