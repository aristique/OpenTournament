from hashlib import sha256
from random import SystemRandom
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection

from services.common.match_result import SeriesResult
from services.common.request_logging import get_request_id
from services.common.service_client import ServiceError
from services.match_service.bracket import (
    Bracket,
    BracketFormat,
    MatchStage,
    MatchStatus,
    Outcome,
    Seed,
    Source,
    generate_bracket,
)
from services.match_service.database import brackets
from services.match_service.readiness import enqueue_ready_matches


class DrawTeam(BaseModel):
    team_id: UUID
    team_name: str = Field(min_length=2, max_length=80)


class SnapshotTeam(DrawTeam):
    player_ids: list[UUID] = Field(min_length=5, max_length=5)


class CreateBracket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_id: UUID
    launch_id: UUID
    team_capacity: Literal[4, 8, 16, 32]
    bracket_format: BracketFormat
    match_best_of: Literal[1, 3, 5]
    final_best_of: Literal[1, 3, 5]
    teams: list[SnapshotTeam] = Field(min_length=4, max_length=32)

    @model_validator(mode="after")
    def check_draw(self) -> Self:
        players = {player for team in self.teams for player in team.player_ids}
        if (
            len(self.teams) != self.team_capacity
            or len({team.team_id for team in self.teams}) != self.team_capacity
            or len(players) != 5 * self.team_capacity
        ):
            raise ValueError("The snapshot must contain a full draw of distinct teams and players")
        return self


class Slot(BaseModel):
    team_id: UUID | None = None
    match_id: str | None = None
    outcome: Outcome | None = None


class Fixture(BaseModel):
    id: str
    stage: MatchStage
    round_number: int
    best_of: int
    status: MatchStatus
    slots: tuple[Slot, Slot]
    result: SeriesResult | None = None
    history: list[SeriesResult] = Field(default_factory=list)
    can_correct: bool = False


class BracketView(BaseModel):
    tournament_id: UUID
    bracket_format: BracketFormat
    teams: list[DrawTeam]
    matches: list[Fixture]
    champion_id: UUID | None = None


def slot(source: Source) -> Slot:
    if isinstance(source, Seed):
        return Slot(team_id=source.team_id)
    return Slot(match_id=source.match_id, outcome=source.outcome)


def draw(tournament_id: UUID, command: CreateBracket) -> tuple[BracketView, Bracket]:
    seeded = [DrawTeam(team_id=team.team_id, team_name=team.team_name) for team in command.teams]
    SystemRandom().shuffle(seeded)
    bracket = generate_bracket(
        [team.team_id for team in seeded],
        team_capacity=command.team_capacity,
        bracket_format=command.bracket_format,
        match_best_of=command.match_best_of,
        final_best_of=command.final_best_of,
    )
    matches = [
        Fixture(
            id=match.id,
            stage=match.stage,
            round_number=match.round_number,
            best_of=match.best_of,
            status=bracket.status(match.id, {}),
            slots=(slot(match.sources[0]), slot(match.sources[1])),
        )
        for match in bracket.matches
    ]
    return BracketView(
        tournament_id=tournament_id,
        bracket_format=command.bracket_format,
        teams=seeded,
        matches=matches,
    ), bracket


def ensure_bracket(connection: Connection, tournament_id: UUID, command: CreateBracket) -> UUID:
    request_hash = sha256(command.model_dump_json().encode()).hexdigest()
    query = select(brackets.c.launch_id, brackets.c.request_hash).where(
        brackets.c.tournament_id == tournament_id
    )
    existing = connection.execute(query).one_or_none()
    if existing is None:
        document, graph = draw(tournament_id, command)
        created = connection.scalar(
            insert(brackets)
            .values(
                tournament_id=tournament_id,
                launch_id=command.launch_id,
                request_hash=request_hash,
                document=document.model_dump(mode="json"),
            )
            .on_conflict_do_nothing(index_elements=[brackets.c.tournament_id])
            .returning(brackets.c.tournament_id)
        )
        if created is not None:
            enqueue_ready_matches(
                connection,
                tournament_id,
                graph,
                {team.team_id: team.team_name for team in document.teams},
                None,
                {},
                UUID(get_request_id()),
            )
        existing = connection.execute(query).one()
    if existing.request_hash != request_hash:
        raise ServiceError(409, "bracket_conflict", "Для этого турнира уже сохранена другая сетка.")
    launch_id: UUID = existing.launch_id
    return launch_id


def read_bracket(connection: Connection, tournament_id: UUID, *, lock: bool = False) -> BracketView:
    query = select(brackets.c.document).where(brackets.c.tournament_id == tournament_id)
    data = connection.scalar(query.with_for_update() if lock else query)
    if data is None:
        raise ServiceError(404, "bracket_not_found", "Сетка пока недоступна.")
    return BracketView.model_validate(data)
