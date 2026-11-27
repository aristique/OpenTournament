import json
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError

from services.common.service_client import ServiceClient, ServiceError, error_code


class TournamentPolicy(BaseModel):
    id: UUID
    name: str = Field(min_length=2, max_length=100)
    owner_id: UUID
    game_code: str
    team_capacity: Literal[4, 8, 16, 32]
    registration_deadline: AwareDatetime
    status: Literal[
        "registration_open",
        "registration_closed",
        "starting",
        "in_progress",
        "completed",
        "cancelling",
        "cancelled",
    ]

    def require_accepting_entries(self) -> None:
        if self.status != "registration_open":
            raise ServiceError(409, "registration_closed", "Приём заявок закрыт.")

    def require_open(self) -> None:
        self.require_accepting_entries()
        if self.registration_deadline <= datetime.now(UTC):
            raise ServiceError(409, "registration_deadline_passed", "Срок подачи заявок истёк.")

    def require_owner(self, player: UUID) -> None:
        if self.owner_id != player:
            raise ServiceError(
                403, "organiser_required", "Заявки рассматривает организатор турнира."
            )


class TeamRoster(BaseModel):
    id: UUID
    name: str = Field(min_length=2, max_length=80)
    game_code: str
    captain_id: UUID
    member_ids: list[UUID]
    version: str = Field(pattern=r"^[0-9a-f]{64}$")

    def require_eligible(self, captain: UUID, game_code: str) -> None:
        if self.captain_id != captain:
            raise ServiceError(403, "captain_required", "Заявку подаёт капитан команды.")
        if self.game_code != game_code:
            raise ServiceError(
                409, "team_game_mismatch", "Команда должна играть в той же дисциплине."
            )
        if (
            len(self.member_ids) != 5
            or len(set(self.member_ids)) != 5
            or captain not in self.member_ids
        ):
            raise ServiceError(
                409, "roster_incomplete", "В составе должно быть ровно пять игроков."
            )


class RosterPlayer(BaseModel):
    id: UUID
    nickname: str
    display_name: str


class RosterSnapshot(BaseModel):
    version: str
    captain_id: UUID
    players: list[RosterPlayer]


profiles_schema = TypeAdapter(list[RosterPlayer])


class TournamentClient(ServiceClient):
    def policy(self, tournament_id: UUID) -> TournamentPolicy:
        status, body = self.request(f"/api/v1/tournaments/{tournament_id}")
        if status == 404 and error_code(body) == "tournament_not_found":
            raise ServiceError(404, "tournament_not_found", "Турнир не найден.")
        if status == 200:
            try:
                policy = TournamentPolicy.model_validate_json(body)
                if policy.id == tournament_id:
                    return policy
            except ValidationError:
                pass
        raise ServiceError(503, "dependency_unavailable", "Сервис турниров временно недоступен.")


class TeamClient(ServiceClient):
    def roster(self, team_id: UUID, token: str) -> TeamRoster:
        status, body = self.request(
            f"/internal/v1/teams/{team_id}/roster",
            headers={"X-Service-Token": token},
        )
        if status == 404 and error_code(body) == "team_not_found":
            raise ServiceError(404, "team_not_found", "Команда не найдена.")
        if status == 200:
            try:
                roster = TeamRoster.model_validate_json(body)
                if roster.id == team_id:
                    return roster
            except ValidationError:
                pass
        raise ServiceError(503, "dependency_unavailable", "Сервис команд временно недоступен.")


class IdentityClient(ServiceClient):
    def snapshot(self, roster: TeamRoster, token: str) -> RosterSnapshot:
        status, body = self.request(
            "/internal/v1/accounts/roster-profiles",
            data=json.dumps({"user_ids": [str(user) for user in roster.member_ids]}).encode(),
            headers={"Content-Type": "application/json", "X-Service-Token": token},
        )
        if status == 200:
            try:
                players = profiles_schema.validate_json(body)
                if len(players) == len(roster.member_ids) and {p.id for p in players} == set(
                    roster.member_ids
                ):
                    return RosterSnapshot(
                        version=roster.version,
                        captain_id=roster.captain_id,
                        players=players,
                    )
            except ValidationError:
                pass
        raise ServiceError(503, "dependency_unavailable", "Не удалось подтвердить профили игроков.")
