import os
import secrets
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query
from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from services.common.completion_event import CompletionAudience, TournamentCompleted
from services.common.service_client import ServiceClient, ServiceError
from services.tournament_service.database import completion_inbox
from services.tournament_service.tournaments import complete_tournament, get_tournament


class FrozenPlayers(BaseModel):
    team_id: UUID
    player_ids: list[UUID]


def apply_completion(engine: Engine, event: TournamentCompleted) -> None:
    with engine.begin() as connection:
        received = connection.scalar(
            insert(completion_inbox)
            .values(event_id=event.event_id)
            .on_conflict_do_nothing()
            .returning(completion_inbox.c.event_id)
        )
        if received is not None:
            complete_tournament(
                connection, event.aggregate_id, event.payload.launch_id, event.payload.champion_id
            )


def create_audience_router(engine: Engine) -> APIRouter:
    router = APIRouter()
    token = os.environ["NOTIFICATION_TOURNAMENT_TOKEN"]
    registration = ServiceClient("REGISTRATION_URL")
    registration_token = os.environ["TOURNAMENT_REGISTRATION_TOKEN"]
    teams_schema = TypeAdapter(list[FrozenPlayers])

    @router.get(
        "/internal/v1/tournaments/{tournament_id}/launches/{launch_id}/audience",
        include_in_schema=False,
    )
    def audience(
        tournament_id: UUID,
        launch_id: UUID,
        supplied: Annotated[str | None, Header(alias="X-Service-Token")] = None,
        team_ids: Annotated[list[UUID] | None, Query(min_length=2, max_length=2)] = None,
    ) -> CompletionAudience:
        if supplied is None or not secrets.compare_digest(supplied.encode(), token.encode()):
            raise ServiceError(403, "internal_forbidden", "Доступ запрещён.")
        with engine.connect() as connection:
            tournament = get_tournament(connection, tournament_id)
        if tournament.launch_id != launch_id or tournament.registration_snapshot_id is None:
            raise ServiceError(404, "launch_not_found", "Запуск турнира не найден.")
        snapshot_id = tournament.registration_snapshot_id
        status, body = registration.request(
            f"/internal/v1/tournaments/{tournament_id}/snapshots/{snapshot_id}",
            headers={"X-Service-Token": registration_token},
            max_body_bytes=32768,
        )
        if status == 200:
            try:
                teams = teams_schema.validate_json(body)
                recipients = {player for team in teams for player in team.player_ids}
                if (
                    len(teams) != tournament.team_capacity
                    or len(recipients) != 5 * tournament.team_capacity
                ):
                    raise ServiceError(503, "snapshot_unavailable", "Снимок участников неполный.")
                if team_ids is not None:
                    selected = [team for team in teams if team.team_id in team_ids]
                    if len(selected) != 2:
                        raise ServiceError(404, "teams_not_found", "Команды встречи не найдены.")
                    recipients = {player for team in selected for player in team.player_ids}
                else:
                    recipients.add(tournament.owner_id)
                return CompletionAudience(
                    tournament_name=tournament.name, recipients=sorted(recipients)
                )
            except ValidationError:
                pass
        raise ServiceError(503, "snapshot_unavailable", "Снимок участников временно недоступен.")

    return router
