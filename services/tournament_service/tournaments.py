from datetime import UTC, datetime
from typing import Literal, Self
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection

from services.common.service_client import ServiceError
from services.tournament_service.database import games, tournaments


class RegistrationSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    registration_deadline: AwareDatetime
    starts_at: AwareDatetime

    @model_validator(mode="after")
    def validate_schedule(self) -> Self:
        if self.registration_deadline >= self.starts_at:
            raise ValueError("Срок регистрации должен быть раньше начала турнира.")
        self.registration_deadline = self.registration_deadline.astimezone(UTC)
        self.starts_at = self.starts_at.astimezone(UTC)
        return self


class TournamentSettings(RegistrationSchedule):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=100)
    description: str = Field(default="", max_length=2000)
    game_code: str = Field(min_length=1, max_length=32, pattern=r"^[a-z0-9_]+$")
    bracket_format: Literal["single_elimination", "double_elimination"]
    team_capacity: Literal[4, 8, 16, 32]
    match_best_of: Literal[1, 3, 5]
    final_best_of: Literal[1, 3, 5]

    @field_validator("team_capacity", "match_best_of", "final_best_of", mode="before")
    @classmethod
    def require_integer(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("Укажите целое число.")
        return value

    @field_validator("name", "description")
    @classmethod
    def reject_null_character(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Недопустимый символ.")
        return value


class CancelTournament(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def reject_null_character(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Недопустимый символ.")
        return value


class Tournament(TournamentSettings):
    id: UUID
    owner_id: UUID
    status: Literal[
        "draft",
        "registration_open",
        "registration_closed",
        "starting",
        "in_progress",
        "completed",
        "cancelling",
        "cancelled",
    ]
    registration_snapshot_id: UUID | None = Field(default=None, exclude=True)
    launch_id: UUID | None = Field(default=None, exclude=True)
    champion_id: UUID | None = Field(default=None, exclude=True)
    cancellation_reason: str | None = None


def require_game(connection: Connection, code: str) -> None:
    if connection.scalar(select(games.c.code).where(games.c.code == code)) is None:
        raise ServiceError(404, "game_not_found", "Игра не найдена.")


def create_draft(
    connection: Connection, owner_id: UUID, settings: TournamentSettings
) -> Tournament:
    require_game(connection, settings.game_code)
    row = (
        connection.execute(
            insert(tournaments)
            .values(id=uuid4(), owner_id=owner_id, status="draft", **settings.model_dump())
            .returning(tournaments)
        )
        .mappings()
        .one()
    )
    return Tournament.model_validate(row)


def list_tournaments(connection: Connection, owner_id: UUID | None = None) -> list[Tournament]:
    visible = (
        tournaments.c.status != "draft" if owner_id is None else tournaments.c.owner_id == owner_id
    )
    rows = connection.execute(
        select(tournaments).where(visible).order_by(tournaments.c.starts_at, tournaments.c.id)
    ).mappings()
    return [Tournament.model_validate(row) for row in rows]


def get_tournament(
    connection: Connection, tournament_id: UUID, owner_id: UUID | None = None, *, lock: bool = False
) -> Tournament:
    visible = (
        tournaments.c.status != "draft" if owner_id is None else tournaments.c.owner_id == owner_id
    )
    query = select(tournaments).where(tournaments.c.id == tournament_id, visible)
    if lock:
        query = query.with_for_update()
    row = connection.execute(query).mappings().one_or_none()
    if row is None:
        raise ServiceError(404, "tournament_not_found", "Турнир не найден.")
    return Tournament.model_validate(row)


def update_draft(
    connection: Connection, tournament_id: UUID, owner_id: UUID, settings: TournamentSettings
) -> Tournament:
    current = get_tournament(connection, tournament_id, owner_id, lock=True)
    if current.status != "draft":
        raise ServiceError(
            409, "tournament_published", "Настройки опубликованного турнира зафиксированы."
        )
    require_game(connection, settings.game_code)
    row = (
        connection.execute(
            update(tournaments)
            .where(tournaments.c.id == current.id)
            .values(**settings.model_dump())
            .returning(tournaments)
        )
        .mappings()
        .one()
    )
    return Tournament.model_validate(row)


def publish_draft(connection: Connection, tournament_id: UUID, owner_id: UUID) -> Tournament:
    current = get_tournament(connection, tournament_id, owner_id, lock=True)
    if current.status != "draft":
        return current
    if current.registration_deadline <= datetime.now(UTC):
        raise ServiceError(
            409, "registration_deadline_passed", "Укажи новый срок регистрации в будущем."
        )
    row = (
        connection.execute(
            update(tournaments)
            .where(tournaments.c.id == current.id)
            .values(status="registration_open")
            .returning(tournaments)
        )
        .mappings()
        .one()
    )
    return Tournament.model_validate(row)


def confirm_registration_closed(
    connection: Connection, current: Tournament, snapshot_id: UUID
) -> Tournament:
    row = (
        connection.execute(
            update(tournaments)
            .where(tournaments.c.id == current.id)
            .values(status="registration_closed", registration_snapshot_id=snapshot_id)
            .returning(tournaments)
        )
        .mappings()
        .one()
    )
    return Tournament.model_validate(row)


def extend_registration(
    connection: Connection, tournament_id: UUID, owner_id: UUID, command: RegistrationSchedule
) -> Tournament:
    current = get_tournament(connection, tournament_id, owner_id, lock=True)
    if current.status != "registration_open":
        raise ServiceError(409, "registration_not_open", "Продлить можно открытый приём заявок.")
    if (
        command.registration_deadline == current.registration_deadline
        and command.starts_at == current.starts_at
    ):
        return current
    if (
        command.registration_deadline <= current.registration_deadline
        or command.registration_deadline <= datetime.now(UTC)
        or command.starts_at < current.starts_at
    ):
        raise ServiceError(
            409, "schedule_conflict", "Продли регистрацию в будущее. Начало можно перенести позже."
        )
    row = (
        connection.execute(
            update(tournaments)
            .where(tournaments.c.id == tournament_id)
            .values(**command.model_dump())
            .returning(tournaments)
        )
        .mappings()
        .one()
    )
    return Tournament.model_validate(row)


def begin_launch(connection: Connection, tournament_id: UUID, owner_id: UUID) -> Tournament:
    current = get_tournament(connection, tournament_id, owner_id, lock=True)
    if current.status in ("starting", "in_progress", "completed"):
        return current
    if current.status != "registration_closed":
        raise ServiceError(409, "registration_not_closed", "Сначала закрой приём заявок.")
    row = (
        connection.execute(
            update(tournaments)
            .where(tournaments.c.id == current.id)
            .values(status="starting", launch_id=uuid4())
            .returning(tournaments)
        )
        .mappings()
        .one()
    )
    return Tournament.model_validate(row)


def begin_cancellation(
    connection: Connection, tournament_id: UUID, owner_id: UUID, command: CancelTournament
) -> Tournament:
    current = get_tournament(connection, tournament_id, owner_id, lock=True)
    if current.status in ("cancelling", "cancelled"):
        if current.cancellation_reason != command.reason:
            raise ServiceError(409, "cancellation_conflict", "Причина отмены уже сохранена.")
        return current
    if current.status not in ("registration_open", "registration_closed"):
        raise ServiceError(
            409, "cancellation_unavailable", "Отменить можно опубликованный турнир до запуска."
        )
    row = (
        connection.execute(
            update(tournaments)
            .where(tournaments.c.id == tournament_id)
            .values(status="cancelling", cancellation_reason=command.reason)
            .returning(tournaments)
        )
        .mappings()
        .one()
    )
    return Tournament.model_validate(row)


def confirm_cancellation(connection: Connection, tournament_id: UUID, owner_id: UUID) -> Tournament:
    current = get_tournament(connection, tournament_id, owner_id, lock=True)
    if current.status == "cancelled":
        return current
    if current.status != "cancelling":
        raise ServiceError(409, "cancellation_unavailable", "Состояние турнира изменилось.")
    row = (
        connection.execute(
            update(tournaments)
            .where(tournaments.c.id == tournament_id)
            .values(status="cancelled")
            .returning(tournaments)
        )
        .mappings()
        .one()
    )
    return Tournament.model_validate(row)


def confirm_launch(connection: Connection, tournament_id: UUID, launch_id: UUID) -> Tournament:
    current = get_tournament(connection, tournament_id, lock=True)
    if current.launch_id != launch_id:
        raise ServiceError(409, "launch_changed", "Состояние запуска изменилось.")
    if current.status in ("in_progress", "completed"):
        return current
    row = (
        connection.execute(
            update(tournaments)
            .where(tournaments.c.id == tournament_id, tournaments.c.launch_id == launch_id)
            .values(status="in_progress")
            .returning(tournaments)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ServiceError(409, "launch_changed", "Состояние запуска изменилось.")
    return Tournament.model_validate(row)


def complete_tournament(
    connection: Connection, tournament_id: UUID, launch_id: UUID, champion_id: UUID
) -> None:
    current = get_tournament(connection, tournament_id, lock=True)
    if (
        current.launch_id == launch_id
        and current.status == "completed"
        and current.champion_id == champion_id
    ):
        return
    if current.launch_id != launch_id or current.status != "in_progress":
        raise ServiceError(409, "completion_conflict", "Завершение не соответствует турниру.")
    connection.execute(
        update(tournaments)
        .where(tournaments.c.id == tournament_id)
        .values(status="completed", champion_id=champion_id)
    )
