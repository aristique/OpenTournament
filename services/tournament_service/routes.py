import json
import os
import re
import secrets
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Request, Security
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from sqlalchemy.engine import Engine

from services.common.browser_security import configured_origins, source_is_allowed
from services.common.match_result import CorrectionInput, ScoreInput, SeriesResult
from services.common.service_client import (
    IdentityContext,
    RemoteErrorResponse,
    ServiceClient,
    ServiceError,
    error_code,
)
from services.tournament_service.tournaments import (
    CancelTournament,
    RegistrationSchedule,
    Tournament,
    TournamentSettings,
    begin_cancellation,
    begin_launch,
    confirm_cancellation,
    confirm_launch,
    confirm_registration_closed,
    create_draft,
    extend_registration,
    get_tournament,
    list_tournaments,
    publish_draft,
    update_draft,
)


class EmptyCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")


def create_router(engine: Engine) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    cookie_auth = APIKeyCookie(name="opentournament_session", auto_error=False)
    identity = ServiceClient("IDENTITY_URL")
    token = os.environ["TOURNAMENT_IDENTITY_TOKEN"]
    registration = ServiceClient("REGISTRATION_URL")
    registration_token = os.environ["TOURNAMENT_REGISTRATION_TOKEN"]
    match_service = ServiceClient("MATCH_URL")
    match_token = os.environ["TOURNAMENT_MATCH_TOKEN"]
    snapshot_schema = TypeAdapter(UUID)
    if re.fullmatch(r"[a-f0-9]{64}", registration_token) is None or registration_token == token:
        raise RuntimeError(
            "TOURNAMENT_REGISTRATION_TOKEN must be a distinct 64-character hex secret"
        )
    if re.fullmatch(r"[a-f0-9]{64}", match_token) is None or match_token in {
        token,
        registration_token,
    }:
        raise RuntimeError("TOURNAMENT_MATCH_TOKEN must be a distinct 64-character hex secret")
    allowed_origins = configured_origins(
        os.environ["TOURNAMENT_ALLOWED_ORIGIN"], os.environ.get("WEB_ALLOWED_ORIGIN", "")
    )

    def current_player(
        secret: Annotated[str | None, Security(cookie_auth)],
    ) -> IdentityContext:
        if secret is None or re.fullmatch(r"[A-Za-z0-9_-]{43}", secret) is None:
            raise ServiceError(401, "session_invalid", "Войдите в учётную запись.")
        return identity.session(secret, token)

    def browser_write(request: Request) -> None:
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if not source_is_allowed(request, allowed_origins) or content_type != "application/json":
            raise ServiceError(403, "csrf_failed", "Запрос не прошёл проверку источника.")

    def authorised_write(
        player: Annotated[IdentityContext, Depends(current_player)],
        csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    ) -> IdentityContext:
        if (
            csrf_token is None
            or re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf_token) is None
            or not secrets.compare_digest(csrf_token, player.csrf_token)
        ):
            raise ServiceError(403, "csrf_failed", "Запрос не прошёл проверку CSRF.")
        return player

    @router.get("/tournaments")
    def published_tournaments() -> list[Tournament]:
        with engine.connect() as connection:
            return list_tournaments(connection)

    @router.get("/tournaments/{tournament_id}")
    def published_tournament(tournament_id: UUID) -> Tournament:
        with engine.connect() as connection:
            return get_tournament(connection, tournament_id)

    @router.get("/me/tournaments")
    def my_tournaments(
        player: Annotated[IdentityContext, Depends(current_player)],
    ) -> list[Tournament]:
        with engine.connect() as connection:
            return list_tournaments(connection, player.user_id)

    @router.get("/me/tournaments/{tournament_id}")
    def my_tournament(
        tournament_id: UUID,
        player: Annotated[IdentityContext, Depends(current_player)],
    ) -> Tournament:
        with engine.connect() as connection:
            return get_tournament(connection, tournament_id, player.user_id)

    @router.post("/tournaments", status_code=201, dependencies=[Depends(browser_write)])
    def create(
        command: TournamentSettings,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Tournament:
        with engine.begin() as connection:
            return create_draft(connection, player.user_id, command)

    @router.put("/me/tournaments/{tournament_id}", dependencies=[Depends(browser_write)])
    def edit(
        tournament_id: UUID,
        command: TournamentSettings,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Tournament:
        with engine.begin() as connection:
            return update_draft(connection, tournament_id, player.user_id, command)

    @router.post(
        "/me/tournaments/{tournament_id}/extend-registration",
        dependencies=[Depends(browser_write)],
    )
    def extend(
        tournament_id: UUID,
        command: RegistrationSchedule,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Tournament:
        with engine.begin() as connection:
            return extend_registration(connection, tournament_id, player.user_id, command)

    @router.post("/me/tournaments/{tournament_id}/publish", dependencies=[Depends(browser_write)])
    def publish(
        tournament_id: UUID,
        _: EmptyCommand,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Tournament:
        with engine.begin() as connection:
            return publish_draft(connection, tournament_id, player.user_id)

    @router.post(
        "/me/tournaments/{tournament_id}/close-registration",
        dependencies=[Depends(browser_write)],
    )
    def close_registration(
        tournament_id: UUID,
        _: EmptyCommand,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Tournament:
        with engine.connect() as connection:
            current = get_tournament(connection, tournament_id, player.user_id)
        if current.status in ("registration_closed", "starting", "in_progress", "completed"):
            return current
        if current.status != "registration_open":
            raise ServiceError(409, "registration_not_open", "Сначала опубликуй турнир.")
        status, body = registration.request(
            f"/internal/v1/tournaments/{tournament_id}/close-registration",
            data=json.dumps({"capacity": current.team_capacity}).encode(),
            headers={"Content-Type": "application/json", "X-Service-Token": registration_token},
        )
        if status == 409 and error_code(body) == "registration_not_full":
            raise ServiceError(
                409, "registration_not_full", "Закрыть приём можно после набора всех команд."
            )
        snapshot_id = None
        if status == 200:
            try:
                snapshot_id = snapshot_schema.validate_json(body)
            except ValidationError:
                pass
        if snapshot_id is None:
            raise ServiceError(
                503, "dependency_unavailable", "Не удалось подтвердить закрытие приёма."
            )
        # Retrying after an uncertain response gets the same snapshot from registration.
        with engine.begin() as connection:
            current = get_tournament(connection, tournament_id, player.user_id, lock=True)
            if current.status != "registration_open":
                return current
            return confirm_registration_closed(connection, current, snapshot_id)

    @router.post("/me/tournaments/{tournament_id}/cancel", dependencies=[Depends(browser_write)])
    def cancel(
        tournament_id: UUID,
        command: CancelTournament,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Tournament:
        with engine.begin() as connection:
            current = begin_cancellation(connection, tournament_id, player.user_id, command)
        if current.status == "cancelled":
            return current
        status, body = registration.request(
            f"/internal/v1/tournaments/{tournament_id}/cancel",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-Service-Token": registration_token},
        )
        confirmed_id = None
        if status == 200:
            try:
                confirmed_id = snapshot_schema.validate_json(body)
            except ValidationError:
                pass
        if confirmed_id != tournament_id:
            raise ServiceError(
                503, "dependency_unavailable", "Отмена пока не подтверждена. Повтори действие."
            )
        with engine.begin() as connection:
            return confirm_cancellation(connection, tournament_id, player.user_id)

    @router.post("/me/tournaments/{tournament_id}/start", dependencies=[Depends(browser_write)])
    def start(
        tournament_id: UUID,
        _: EmptyCommand,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Tournament:
        with engine.begin() as connection:
            current = begin_launch(connection, tournament_id, player.user_id)
        if current.status in ("in_progress", "completed"):
            return current
        launch_id, snapshot_id = current.launch_id, current.registration_snapshot_id
        if launch_id is None or snapshot_id is None:
            raise ServiceError(503, "launch_unavailable", "Не удалось восстановить запуск.")
        status, body = registration.request(
            f"/internal/v1/tournaments/{tournament_id}/snapshots/{snapshot_id}",
            headers={"X-Service-Token": registration_token},
            max_body_bytes=32768,
        )
        try:
            teams = json.loads(body) if status == 200 else None
        except ValueError:
            teams = None
        if not isinstance(teams, list):
            raise ServiceError(503, "dependency_unavailable", "Не удалось получить составы.")
        launch = {
            "launch_id": str(launch_id),
            "snapshot_id": str(snapshot_id),
            "team_capacity": current.team_capacity,
            "bracket_format": current.bracket_format,
            "match_best_of": current.match_best_of,
            "final_best_of": current.final_best_of,
            "teams": teams,
        }
        status, body = match_service.request(
            f"/internal/v1/tournaments/{tournament_id}/bracket",
            data=json.dumps(launch, ensure_ascii=False).encode(),
            headers={"X-Service-Token": match_token, "Content-Type": "application/json"},
        )
        confirmed_id = None
        if status == 200:
            try:
                confirmed_id = snapshot_schema.validate_json(body)
            except ValidationError:
                pass
        if confirmed_id != launch_id:
            raise ServiceError(
                503, "dependency_unavailable", "Не удалось подтвердить создание сетки."
            )
        with engine.begin() as connection:
            return confirm_launch(connection, tournament_id, launch_id)

    @router.put(
        "/me/tournaments/{tournament_id}/matches/{match_id}/result",
        dependencies=[Depends(browser_write)],
    )
    def save_result(
        tournament_id: UUID,
        match_id: Annotated[str, Path(pattern=r"^(?:[UL][1-8]\.[1-9][0-9]?|GF(?:-R)?)$")],
        command: ScoreInput,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> SeriesResult:
        return write_result(tournament_id, match_id, command, player, "result")

    @router.post(
        "/me/tournaments/{tournament_id}/matches/{match_id}/corrections",
        dependencies=[Depends(browser_write)],
    )
    def correct_result(
        tournament_id: UUID,
        match_id: Annotated[str, Path(pattern=r"^(?:[UL][1-8]\.[1-9][0-9]?|GF(?:-R)?)$")],
        command: CorrectionInput,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> SeriesResult:
        return write_result(tournament_id, match_id, command, player, "corrections")

    def write_result(
        tournament_id: UUID,
        match_id: str,
        command: ScoreInput,
        player: IdentityContext,
        action: str,
    ) -> SeriesResult:
        with engine.connect() as connection:
            current = get_tournament(connection, tournament_id, player.user_id)
        if current.status not in ("in_progress", "completed"):
            raise ServiceError(409, "tournament_not_started", "Сначала запусти турнир.")
        payload = {**command.model_dump(mode="json"), "recorded_by": str(player.user_id)}
        status, body = match_service.request(
            f"/internal/v1/tournaments/{tournament_id}/matches/{match_id}/{action}",
            data=json.dumps(payload).encode(),
            headers={
                "X-Service-Token": match_token,
                "Content-Type": "application/json",
            },
        )
        try:
            if status == 200:
                return SeriesResult.model_validate_json(body)
            if status in (404, 409, 422):
                error = RemoteErrorResponse.model_validate_json(body)
                raise ServiceError(status, error.code, error.message)
        except ValidationError:
            pass
        raise ServiceError(
            503, "dependency_unavailable", "Не удалось подтвердить сохранение счёта."
        )

    return router
