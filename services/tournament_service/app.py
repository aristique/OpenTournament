import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from threading import Event

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from services.common.completion_event import TournamentCompleted
from services.common.completion_queue import QUEUE, consume_events
from services.common.request_logging import configure_request_logging, get_request_id
from services.common.service_client import ServiceError
from services.tournament_service.completion import apply_completion, create_audience_router
from services.tournament_service.database import completion_inbox, database_url, games, tournaments
from services.tournament_service.routes import create_router
from services.tournament_service.tournaments import TournamentSettings


class Game(BaseModel):
    code: str
    name: str
    team_size: int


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

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = asyncio.create_task(
            run_in_threadpool(
                consume_events,
                QUEUE,
                stop,
                TournamentCompleted.model_validate_json,
                partial(apply_completion, engine),
            )
        )
        try:
            yield
        finally:
            stop.set()
            await worker
            engine.dispose()

    app = FastAPI(title="OpenTournament: tournament service", version="0.8.0", lifespan=lifespan)
    app.include_router(create_router(engine))
    app.include_router(create_audience_router(engine))

    @app.middleware("http")
    async def private_responses(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        if request.url.path.startswith("/api/v1/me/") or request.method != "GET":
            response.headers["Cache-Control"] = "no-store"
            response.headers["Vary"] = "Cookie"
        return response

    @app.exception_handler(ServiceError)
    async def service_error(_: Request, exc: ServiceError) -> JSONResponse:
        request_id = get_request_id()
        if exc.status >= 500:
            logging.getLogger(__name__).warning(
                "Dependency error; service=tournament-service; request_id=%s; code=%s",
                request_id,
                exc.code,
            )
        error = ErrorResponse(code=exc.code, message=exc.message, details={}, request_id=request_id)
        return JSONResponse(status_code=exc.status, content=error.model_dump())

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        known_fields = set(TournamentSettings.model_fields) | {"tournament_id", "reason"}
        details = {}
        for error in exc.errors():
            location = error["loc"]
            field = str(location[-1]) if location and location[-1] in known_fields else "body"
            details[field] = "Неверное значение."
        error = ErrorResponse(
            code="validation_error",
            message="Проверьте настройки турнира.",
            details=details,
            request_id=get_request_id(),
        )
        return JSONResponse(status_code=422, content=error.model_dump())

    @app.exception_handler(SQLAlchemyError)
    async def database_unavailable(_: Request, exc: Exception) -> JSONResponse:
        request_id = get_request_id()
        logging.getLogger(__name__).warning(
            "Database unavailable; request_id=%s; error_type=%s",
            request_id,
            type(exc).__name__,
        )
        error = ErrorResponse(
            code="database_unavailable",
            message="База данных временно недоступна или не подготовлена.",
            details={},
            request_id=request_id,
        )
        return JSONResponse(status_code=503, content=error.model_dump())

    @app.get("/health", include_in_schema=False)
    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": "tournament-service"}

    @app.get("/ready", include_in_schema=False)
    @app.get("/health/ready", responses={503: {"model": ErrorResponse}})
    def ready() -> dict[str, str]:
        with engine.connect() as connection:
            connection.execute(select(games).limit(1))
            connection.execute(select(tournaments).limit(0))
            connection.execute(select(completion_inbox).limit(0))
        return {"status": "ready", "service": "tournament-service"}

    @app.get("/api/v1/games", responses={503: {"model": ErrorResponse}})
    def list_games() -> list[Game]:
        with engine.connect() as connection:
            rows = connection.execute(select(games).order_by(games.c.code)).mappings()
            return [Game.model_validate(row) for row in rows]

    @app.get(
        "/api/v1/games/{code}",
        response_model=Game,
        responses={404: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def get_game(code: str) -> Game | JSONResponse:
        with engine.connect() as connection:
            row = (
                connection.execute(select(games).where(games.c.code == code))
                .mappings()
                .one_or_none()
            )
        if row is not None:
            return Game.model_validate(row)

        error = ErrorResponse(
            code="game_not_found",
            message="Игра не найдена.",
            details={"game_code": code},
            request_id=get_request_id(),
        )
        return JSONResponse(status_code=404, content=error.model_dump())

    configure_request_logging(app, "tournament-service")
    return app
