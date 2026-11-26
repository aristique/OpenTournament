from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine

from services.common.completion_event import CompletionAudience, TournamentCompleted
from services.common.match_corrected_event import MatchCorrected, MatchCorrectionDetails
from services.common.match_ready_event import MatchReady, ReadyMatchDetails
from services.common.registration_event import EntryDecisionDetails, RegistrationDecided
from services.common.service_client import ServiceClient, ServiceError
from services.notification_service.database import notifications

PAGE_SIZE = 25
NotificationEvent = TournamentCompleted | RegistrationDecided | MatchReady | MatchCorrected


class Notification(BaseModel):
    id: UUID
    tournament_id: UUID
    tournament_name: str
    champion_name: str | None
    entry_decision: EntryDecisionDetails | None
    match_ready: ReadyMatchDetails | None
    match_correction: MatchCorrectionDetails | None
    created_at: datetime
    read_at: datetime | None


class Inbox(BaseModel):
    unread_count: int
    items: list[Notification]
    next_before: UUID | None


def deliver_notification(
    engine: Engine, tournament: ServiceClient, token: str, event: NotificationEvent
) -> None:
    with engine.connect() as connection:
        exists = connection.scalar(
            select(notifications.c.event_id)
            .where(notifications.c.event_id == event.event_id)
            .limit(1)
        )
    if exists is not None:
        return
    if isinstance(event, RegistrationDecided):
        entries = [
            {
                "event_id": event.event_id,
                "recipient_id": event.payload.captain_id,
                "tournament_id": event.payload.tournament_id,
                "tournament_name": event.payload.tournament_name,
                "entry_decision": event.payload.entry_decision.model_dump(mode="json"),
                "created_at": event.occurred_at,
            }
        ]
    else:
        entries = tournament_entries(tournament, token, event)
    with engine.begin() as connection:
        connection.execute(insert(notifications).values(entries).on_conflict_do_nothing())


def tournament_entries(
    tournament: ServiceClient, token: str, event: TournamentCompleted | MatchReady | MatchCorrected
) -> list[dict[str, object]]:
    path = (
        f"/internal/v1/tournaments/{event.aggregate_id}/launches/{event.payload.launch_id}/audience"
    )
    match = None
    if isinstance(event, MatchReady):
        match = event.payload.match_ready
    elif isinstance(event, MatchCorrected):
        match = event.payload.match_correction
    if match is not None:
        path += f"?team_ids={match.left_team_id}&team_ids={match.right_team_id}"
    status, body = tournament.request(
        path,
        headers={"X-Service-Token": token},
    )
    if status == 404:
        raise ServiceError(404, "unknown_tournament_launch", "Запуск турнира не найден.")
    audience = None
    if status == 200:
        try:
            audience = CompletionAudience.model_validate_json(body)
        except ValidationError:
            pass
    if audience is None:
        raise ServiceError(503, "audience_unavailable", "Не удалось получить список участников.")
    if isinstance(event, TournamentCompleted):
        details: dict[str, object] = {"champion_name": event.payload.champion_name}
    elif isinstance(event, MatchReady):
        details = {"match_ready": event.payload.match_ready.model_dump(mode="json")}
    else:
        details = {"match_correction": event.payload.match_correction.model_dump(mode="json")}
    return [
        {
            "event_id": event.event_id,
            "recipient_id": recipient,
            "tournament_id": event.aggregate_id,
            "tournament_name": audience.tournament_name,
            **details,
            "created_at": event.occurred_at,
        }
        for recipient in audience.recipients
    ]


def read_inbox(connection: Connection, recipient: UUID, before: UUID | None) -> Inbox:
    scope = notifications.c.recipient_id == recipient
    unread_count: int = connection.execute(
        select(func.count())
        .select_from(notifications)
        .where(scope, notifications.c.read_at.is_(None))
    ).scalar_one()
    query = select(
        notifications.c.event_id.label("id"),
        notifications.c.tournament_id,
        notifications.c.tournament_name,
        notifications.c.champion_name,
        notifications.c.entry_decision,
        notifications.c.match_ready,
        notifications.c.match_correction,
        notifications.c.created_at,
        notifications.c.read_at,
    ).where(scope)
    if before is not None:
        cursor = connection.execute(
            select(notifications.c.created_at, notifications.c.event_id).where(
                scope, notifications.c.event_id == before
            )
        ).one_or_none()
        if cursor is None:
            raise ServiceError(404, "notification_not_found", "Уведомление не найдено.")
        query = query.where(
            tuple_(notifications.c.created_at, notifications.c.event_id) < tuple_(*cursor)
        )
    rows = (
        connection.execute(
            query.order_by(
                notifications.c.created_at.desc(), notifications.c.event_id.desc()
            ).limit(PAGE_SIZE + 1)
        )
        .mappings()
        .all()
    )
    items = [Notification.model_validate(row) for row in rows[:PAGE_SIZE]]
    return Inbox(
        unread_count=unread_count,
        items=items,
        next_before=items[-1].id if len(rows) > PAGE_SIZE else None,
    )


def mark_read(connection: Connection, recipient: UUID, event_id: UUID) -> None:
    found = connection.scalar(
        update(notifications)
        .where(notifications.c.recipient_id == recipient, notifications.c.event_id == event_id)
        .values(read_at=func.coalesce(notifications.c.read_at, func.now()))
        .returning(notifications.c.event_id)
    )
    if found is None:
        raise ServiceError(404, "notification_not_found", "Уведомление не найдено.")
