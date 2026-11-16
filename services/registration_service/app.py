import asyncio
import json
import logging
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyCookie
from pika.exceptions import AMQPError
from pydantic import BaseModel, ConfigDict
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from services.common.browser_security import configured_origins, source_is_allowed
from services.common.service_client import IdentityContext, ServiceError
from services.registration_service.database import (
    accepted_players,
    database_url,
    decision_outbox,
    entries,
    registration_locks,
)
from services.registration_service.decision_events import publish_decisions
from services.registration_service.entries import (
    Entry,
    EntryDecision,
    FrozenTeam,
    PublicEntries,
    SubmitEntry,
    WithdrawEntry,
    decide,
    freeze_registration,
    get_entry,
    list_entries,
    public_entries,
    read_snapshot,
    submit,
    withdraw,
)
from services.registration_service.upstream import IdentityClient, TeamClient, TournamentClient

SERVICE_NAME = "registration-service"


class CloseRegistration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capacity: Literal[4, 8, 16, 32]


def create_app() -> FastAPI:
    engine = create_engine(
        database_url(),
        pool_pre_ping=True,
        connect_args={"connect_timeout": 2, "options": "-c statement_timeout=2000"},
    )
    identity = IdentityClient("IDENTITY_URL")
    team = TeamClient("TEAM_URL")
    tournament = TournamentClient("TOURNAMENT_URL")
    identity_token = os.environ["REGISTRATION_IDENTITY_TOKEN"]
    team_token = os.environ["REGISTRATION_TEAM_TOKEN"]
    tournament_token = os.environ["TOURNAMENT_REGISTRATION_TOKEN"]
    if re.fullmatch(r"[a-f0-9]{64}", tournament_token) is None or tournament_token in {
        identity_token,
        team_token,
    }:
        raise RuntimeError(
            "TOURNAMENT_REGISTRATION_TOKEN must be a distinct 64-character hex secret"
        )
    allowed_origins = configured_origins(
        os.environ["REGISTRATION_ALLOWED_ORIGIN"],
        os.environ.get("WEB_ALLOWED_ORIGIN", ""),
    )
    cookie_auth = APIKeyCookie(name="opentournament_session", auto_error=False)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()

        async def send_pending() -> None:
            while not stop.is_set():
                try:
                    await run_in_threadpool(publish_decisions, engine)
                except (AMQPError, OSError, SQLAlchemyError) as error:
                    logging.getLogger(__name__).warning(
                        "Decision publishing will retry: %s", type(error).__name__
                    )
                try:
                    await asyncio.wait_for(stop.wait(), timeout=2)
                except TimeoutError:
                    pass

        worker = asyncio.create_task(send_pending())
        try:
            yield
        finally:
            stop.set()
            await worker
            engine.dispose()

    app = FastAPI(title="OpenTournament: registration service", version="0.9.0", lifespan=lifespan)

    @app.middleware("http")
    async def prepare_response(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Cookie"
        if request.url.path.startswith("/api/"):
            logger = logging.getLogger("uvicorn.error")
            level = logging.WARNING if response.status_code >= 500 else logging.INFO
            logger.log(
                level,
                json.dumps(
                    {
                        "timestamp": datetime.now(UTC).isoformat(),
                        "level": logging.getLevelName(level),
                        "service": SERVICE_NAME,
                        "request_id": request.state.request_id,
                        "message": "Entry API request",
                        "method": request.method,
                        "status": response.status_code,
                    }
                ),
            )
        return response

    def error_response(
        request: Request,
        status: int,
        code: str,
        message: str,
        details: dict[str, str] | None = None,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status,
            content={
                "code": code,
                "message": message,
                "details": details or {},
                "request_id": request.state.request_id,
            },
        )

    @app.exception_handler(ServiceError)
    async def service_error(request: Request, error: ServiceError) -> JSONResponse:
        return error_response(request, error.status, error.code, error.message)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        known = {"team_id", "tournament_id", "entry_id", "decision", "reason"}
        details = {}
        for issue in error.errors():
            location = issue["loc"]
            name = str(location[-1]) if location and location[-1] in known else "body"
            details[name] = "Неверное значение."
        return error_response(request, 422, "validation_error", "Проверьте данные заявки.", details)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, _: SQLAlchemyError) -> JSONResponse:
        return error_response(
            request,
            503,
            "database_unavailable",
            "База заявок временно недоступна.",
        )

    def current_player(secret: Annotated[str | None, Security(cookie_auth)]) -> IdentityContext:
        if secret is None or re.fullmatch(r"[A-Za-z0-9_-]{43}", secret) is None:
            raise ServiceError(401, "session_invalid", "Войдите в учётную запись.")
        return identity.session(secret, identity_token)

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

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/health/ready")
    def ready() -> dict[str, str]:
        with engine.connect() as connection:
            for table in (entries, registration_locks, accepted_players, decision_outbox):
                connection.execute(select(table).limit(0))
        return {"status": "ready", "service": SERVICE_NAME}

    @app.get("/api/v1/tournaments/{tournament_id}/entries")
    def accepted_teams(tournament_id: UUID) -> PublicEntries:
        policy = tournament.policy(tournament_id)
        with engine.connect() as connection:
            return public_entries(connection, policy)

    def require_tournament(
        token: Annotated[str | None, Header(alias="X-Service-Token")] = None,
    ) -> None:
        if token is None or not secrets.compare_digest(token.encode(), tournament_token.encode()):
            raise ServiceError(403, "internal_forbidden", "Доступ запрещён.")

    @app.post(
        "/internal/v1/tournaments/{tournament_id}/close-registration",
        include_in_schema=False,
        dependencies=[Depends(require_tournament)],
    )
    def close_registration(tournament_id: UUID, command: CloseRegistration) -> UUID:
        with engine.begin() as connection:
            return freeze_registration(connection, tournament_id, command.capacity)

    @app.get(
        "/internal/v1/tournaments/{tournament_id}/snapshots/{snapshot_id}",
        include_in_schema=False,
        dependencies=[Depends(require_tournament)],
    )
    def snapshot(tournament_id: UUID, snapshot_id: UUID) -> list[FrozenTeam]:
        with engine.connect() as connection:
            return read_snapshot(connection, tournament_id, snapshot_id)

    @app.get("/api/v1/tournaments/{tournament_id}/entries/mine")
    def mine(
        tournament_id: UUID,
        player: Annotated[IdentityContext, Depends(current_player)],
    ) -> list[Entry]:
        tournament.policy(tournament_id)
        with engine.connect() as connection:
            return list_entries(connection, tournament_id, player.user_id)

    @app.get("/api/v1/tournaments/{tournament_id}/entries/manage")
    def manage(
        tournament_id: UUID,
        player: Annotated[IdentityContext, Depends(current_player)],
    ) -> list[Entry]:
        policy = tournament.policy(tournament_id)
        policy.require_owner(player.user_id)
        with engine.connect() as connection:
            return list_entries(connection, tournament_id)

    @app.post(
        "/api/v1/tournaments/{tournament_id}/entries",
        status_code=201,
        dependencies=[Depends(browser_write)],
    )
    def apply(
        tournament_id: UUID,
        command: SubmitEntry,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Entry:
        policy = tournament.policy(tournament_id)
        policy.require_accepting_entries()
        roster = team.roster(command.team_id, team_token)
        roster.require_eligible(player.user_id, policy.game_code)
        with engine.begin() as connection:
            return submit(connection, policy, roster, player.user_id)

    @app.post(
        "/api/v1/tournaments/{tournament_id}/entries/{entry_id}/decision",
        dependencies=[Depends(browser_write)],
    )
    def make_decision(
        request: Request,
        tournament_id: UUID,
        entry_id: UUID,
        command: EntryDecision,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Entry:
        policy = tournament.policy(tournament_id)
        policy.require_owner(player.user_id)
        snapshot = None
        if command.decision == "accept":
            with engine.connect() as connection:
                entry = get_entry(connection, tournament_id, entry_id)
            if entry.status == "pending":
                policy.require_open()
                roster = team.roster(entry.team_id, team_token)
                roster.require_eligible(entry.submitted_by, policy.game_code)
                snapshot = identity.snapshot(roster, identity_token)
        with engine.begin() as connection:
            return decide(
                connection, policy, entry_id, command, snapshot, UUID(request.state.request_id)
            )

    @app.post(
        "/api/v1/tournaments/{tournament_id}/entries/{entry_id}/withdraw",
        dependencies=[Depends(browser_write)],
    )
    def withdraw_application(
        tournament_id: UUID,
        entry_id: UUID,
        _: WithdrawEntry,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Entry:
        policy = tournament.policy(tournament_id)
        with engine.begin() as connection:
            return withdraw(connection, policy, entry_id, player.user_id)

    return app
