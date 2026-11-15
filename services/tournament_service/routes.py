import os
import re
import secrets
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Security
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, ConfigDict
from sqlalchemy.engine import Engine

from services.common.browser_security import configured_origins, source_is_allowed
from services.common.service_client import IdentityContext, ServiceClient, ServiceError
from services.tournament_service.tournaments import (
    Tournament,
    TournamentSettings,
    create_draft,
    get_tournament,
    list_tournaments,
    publish_draft,
    update_draft,
)


class PublishTournament(BaseModel):
    model_config = ConfigDict(extra="forbid")


def create_router(engine: Engine) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    cookie_auth = APIKeyCookie(name="opentournament_session", auto_error=False)
    identity = ServiceClient("IDENTITY_URL")
    token = os.environ["TOURNAMENT_IDENTITY_TOKEN"]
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

    @router.post("/me/tournaments/{tournament_id}/publish", dependencies=[Depends(browser_write)])
    def publish(
        tournament_id: UUID,
        _: PublishTournament,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Tournament:
        with engine.begin() as connection:
            return publish_draft(connection, tournament_id, player.user_id)

    return router
