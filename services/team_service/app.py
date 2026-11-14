import logging
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyCookie
from psycopg.errors import UndefinedColumn, UndefinedTable
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import create_engine, insert, select
from sqlalchemy.dialects.postgresql import insert as insert_membership
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint

from services.common.browser_security import configured_origins, source_is_allowed
from services.team_service.database import (
    SchemaNotReadyError,
    database_url,
    memberships,
    require_current_schema,
    teams,
)
from services.team_service.upstream import IdentityContext, ServiceClient, TeamError


class CreateTeam(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=80)
    game_code: str = Field(min_length=1, max_length=32, pattern=r"^[a-z0-9_]+$")

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class Team(BaseModel):
    id: UUID
    name: str
    game_code: str
    captain_id: UUID
    member_ids: list[UUID]


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, str]
    request_id: str


def create_app() -> FastAPI:
    engine = create_engine(
        database_url(),
        pool_pre_ping=True,
        connect_args={"connect_timeout": 2, "options": "-c statement_timeout=2000"},
    )
    identity = ServiceClient("IDENTITY_URL")
    catalog = ServiceClient("CATALOG_URL")
    service_token = os.environ["TEAM_IDENTITY_TOKEN"]
    allowed_origins = configured_origins(
        os.environ["TEAM_ALLOWED_ORIGIN"], os.environ.get("WEB_ALLOWED_ORIGIN", "")
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="OpenTournament: team service",
        version="0.5.0",
        lifespan=lifespan,
        swagger_ui_parameters={"withCredentials": True},
    )

    cookie_auth = APIKeyCookie(name="opentournament_session", auto_error=False)

    @app.middleware("http")
    async def private_responses(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        if request.url.path == "/api/v1/me/teams" or (
            request.url.path == "/api/v1/teams" and request.method == "POST"
        ):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Vary"] = "Cookie"
        return response

    def authenticated_person(request: Request) -> IdentityContext:
        secret = request.cookies.get("opentournament_session", "")
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", secret) is None:
            raise TeamError(401, "session_invalid", "Войдите в учётную запись.")
        return identity.session(secret, service_token)

    @app.exception_handler(TeamError)
    async def rejected(_: Request, exc: TeamError) -> JSONResponse:
        request_id = str(uuid4())
        if exc.status >= 500:
            logging.getLogger(__name__).warning(
                "Dependency error; service=team-service; request_id=%s; code=%s",
                request_id,
                exc.code,
            )
        return JSONResponse(
            status_code=exc.status,
            content={
                "code": exc.code,
                "message": exc.message,
                "details": {},
                "request_id": request_id,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = {}
        for error in exc.errors():
            location = error["loc"]
            field = (
                str(location[1])
                if len(location) > 1 and location[1] in CreateTeam.model_fields
                else "body"
            )
            details[field] = "Неверное значение."
        return JSONResponse(
            status_code=422,
            content={
                "code": "validation_error",
                "message": "Проверьте данные команды.",
                "details": details,
                "request_id": str(uuid4()),
            },
        )

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            headers=exc.headers,
            content={
                "code": "http_error",
                "message": "HTTP-запрос не может быть обработан.",
                "details": {},
                "request_id": str(uuid4()),
            },
        )

    @app.exception_handler(SchemaNotReadyError)
    @app.exception_handler(SQLAlchemyError)
    async def database_error(_: Request, exc: Exception) -> JSONResponse:
        unavailable = isinstance(exc, (OperationalError, SchemaNotReadyError)) or (
            isinstance(exc, ProgrammingError)
            and isinstance(exc.orig, (UndefinedTable, UndefinedColumn))
        )
        request_id = str(uuid4())
        logging.getLogger(__name__).log(
            logging.WARNING if unavailable else logging.ERROR,
            "Database error; service=team-service; request_id=%s; error_type=%s",
            request_id,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=503 if unavailable else 500,
            content={
                "code": "database_unavailable" if unavailable else "internal_error",
                "message": "База данных временно недоступна или не подготовлена."
                if unavailable
                else "Не удалось обработать запрос.",
                "details": {},
                "request_id": request_id,
            },
        )

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": "team-service"}

    @app.get("/health/ready", responses={code: {"model": ErrorResponse} for code in (500, 503)})
    def ready() -> dict[str, str]:
        with engine.connect() as connection:
            require_current_schema(connection)
            connection.execute(select(teams).limit(0))
            connection.execute(select(memberships).limit(0))
        return {"status": "ready", "service": "team-service"}

    def browser_write(request: Request) -> None:
        if not source_is_allowed(request, allowed_origins):
            raise TeamError(403, "csrf_failed", "Запрос не прошёл проверку источника.")
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            != "application/json"
        ):
            raise TeamError(403, "csrf_failed", "Для создания команды требуется JSON.")

    @app.post(
        "/api/v1/teams",
        status_code=201,
        response_model=Team,
        dependencies=[Depends(browser_write), Security(cookie_auth)],
        responses={
            code: {"model": ErrorResponse} for code in (400, 401, 403, 404, 409, 422, 500, 503)
        },
    )
    def create_team(
        command: CreateTeam,
        request: Request,
        csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> Team:
        person = authenticated_person(request)
        if (
            csrf_token is None
            or re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf_token) is None
            or not secrets.compare_digest(csrf_token, person.csrf_token)
        ):
            raise TeamError(403, "csrf_failed", "Запрос не прошёл проверку CSRF.")
        catalog.game(command.game_code)
        team_id = uuid4()
        with engine.begin() as connection:
            require_current_schema(connection)
            connection.execute(
                insert(teams).values(
                    id=team_id,
                    name=command.name,
                    game_code=command.game_code,
                    captain_id=person.user_id,
                )
            )
            added = connection.execute(
                insert_membership(memberships)
                .values(team_id=team_id, user_id=person.user_id, game_code=command.game_code)
                .on_conflict_do_nothing(
                    index_elements=[memberships.c.user_id, memberships.c.game_code]
                )
                .returning(memberships.c.user_id)
            ).scalar_one_or_none()
            if added is None:
                raise TeamError(409, "membership_conflict", "Вы уже состоите в команде этой игры.")
        return Team(
            id=team_id,
            name=command.name,
            game_code=command.game_code,
            captain_id=person.user_id,
            member_ids=[person.user_id],
        )

    @app.get(
        "/api/v1/me/teams",
        response_model=list[Team],
        dependencies=[Security(cookie_auth)],
        responses={code: {"model": ErrorResponse} for code in (401, 500, 503)},
    )
    def my_teams(request: Request) -> list[Team]:
        person = authenticated_person(request)
        own_memberships = memberships.alias("own_memberships")
        own_ids = select(own_memberships.c.team_id).where(
            own_memberships.c.user_id == person.user_id
        )
        result: dict[UUID, Team] = {}
        with engine.connect() as connection:
            require_current_schema(connection)
            rows = connection.execute(
                select(teams, memberships.c.user_id)
                .select_from(teams.join(memberships))
                .where(teams.c.id.in_(own_ids))
                .order_by(teams.c.game_code, memberships.c.user_id)
            ).mappings()
            for row in rows:
                if row["id"] not in result:
                    result[row["id"]] = Team(**row, member_ids=[])
                result[row["id"]].member_ids.append(row["user_id"])
        return list(result.values())

    @app.get(
        "/api/v1/teams/{team_id}",
        response_model=Team,
        responses={code: {"model": ErrorResponse} for code in (404, 422, 500, 503)},
    )
    def get_team(team_id: UUID) -> Team:
        with engine.connect() as connection:
            require_current_schema(connection)
            row = (
                connection.execute(select(teams).where(teams.c.id == team_id))
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise TeamError(404, "team_not_found", "Команда не найдена.")
            member_ids = list(
                connection.scalars(
                    select(memberships.c.user_id)
                    .where(memberships.c.team_id == team_id)
                    .order_by(memberships.c.user_id)
                )
            )
        return Team(**row, member_ids=member_ids)

    return app
