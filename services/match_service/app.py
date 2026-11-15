import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError

from services.common.match_result import SeriesResult
from services.common.service_client import ServiceError
from services.match_service.database import brackets, database_url, series_results
from services.match_service.fixtures import BracketView, CreateBracket, ensure_bracket
from services.match_service.results import RecordScore, record_score, visible_bracket


def create_app() -> FastAPI:
    engine = create_engine(
        database_url(),
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 2, "options": "-c statement_timeout=2000"},
    )
    token = os.environ["TOURNAMENT_MATCH_TOKEN"]
    if re.fullmatch(r"[a-f0-9]{64}", token) is None:
        raise RuntimeError("TOURNAMENT_MATCH_TOKEN must be a 64-character hex secret")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="OpenTournament: match service", version="0.13.0", lifespan=lifespan)

    @app.exception_handler(ServiceError)
    async def service_error(_: Request, error: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=error.status,
            content={
                "code": error.code,
                "message": error.message,
                "details": {},
                "request_id": str(uuid4()),
            },
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, _: SQLAlchemyError) -> JSONResponse:
        return await service_error(
            request, ServiceError(503, "database_unavailable", "База матчей временно недоступна.")
        )

    def require_tournament(
        supplied: Annotated[str | None, Header(alias="X-Service-Token")] = None,
    ) -> None:
        if supplied is None or not secrets.compare_digest(supplied.encode(), token.encode()):
            raise ServiceError(403, "internal_forbidden", "Доступ запрещён.")

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": "match-service"}

    @app.get("/health/ready")
    def ready() -> dict[str, str]:
        with engine.connect() as connection:
            connection.execute(select(brackets).limit(0))
            connection.execute(select(series_results).limit(0))
        return {"status": "ready", "service": "match-service"}

    @app.post(
        "/internal/v1/tournaments/{tournament_id}/bracket",
        include_in_schema=False,
        dependencies=[Depends(require_tournament)],
    )
    def create_bracket(tournament_id: UUID, command: CreateBracket) -> UUID:
        with engine.begin() as connection:
            return ensure_bracket(connection, tournament_id, command)

    @app.get("/api/v1/tournaments/{tournament_id}/bracket")
    def bracket(tournament_id: UUID) -> BracketView:
        with engine.connect() as connection:
            return visible_bracket(connection, tournament_id)

    @app.post(
        "/internal/v1/tournaments/{tournament_id}/matches/{match_id}/result",
        include_in_schema=False,
        dependencies=[Depends(require_tournament)],
    )
    def save_result(tournament_id: UUID, match_id: str, command: RecordScore) -> SeriesResult:
        with engine.begin() as connection:
            return record_score(connection, tournament_id, match_id, command)

    return app
