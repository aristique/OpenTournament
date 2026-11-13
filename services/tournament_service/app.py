import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError

from services.tournament_service.database import database_url, games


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
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="OpenTournament: tournament service", version="0.2.0", lifespan=lifespan)

    @app.exception_handler(SQLAlchemyError)
    async def database_unavailable(_: Request, exc: Exception) -> JSONResponse:
        request_id = str(uuid4())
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

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": "tournament-service"}

    @app.get("/health/ready", responses={503: {"model": ErrorResponse}})
    def ready() -> dict[str, str]:
        with engine.connect() as connection:
            connection.execute(select(games).limit(1))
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
            request_id=str(uuid4()),
        )
        return JSONResponse(status_code=404, content=error.model_dump())

    return app
