import asyncio
import logging
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pika.exceptions import AMQPError
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from services.common.match_result import SeriesResult
from services.common.request_logging import configure_request_logging, get_request_id
from services.common.service_client import ServiceError
from services.match_service.completion import publish_completions
from services.match_service.database import (
    brackets,
    completion_outbox,
    database_url,
    ready_outbox,
    result_history,
    series_results,
)
from services.match_service.events import publish_match_events
from services.match_service.fixtures import BracketView, CreateBracket, ensure_bracket
from services.match_service.results import (
    CorrectScore,
    RecordScore,
    correct_score,
    record_score,
    visible_bracket,
)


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
        stop = asyncio.Event()

        async def send_pending() -> None:
            while not stop.is_set():
                try:
                    await run_in_threadpool(publish_completions, engine)
                    await run_in_threadpool(publish_match_events, engine)
                except (AMQPError, OSError, SQLAlchemyError) as error:
                    logging.getLogger(__name__).warning(
                        "Match event publishing will retry: %s", type(error).__name__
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

    app = FastAPI(title="OpenTournament: match service", version="0.13.0", lifespan=lifespan)

    @app.exception_handler(ServiceError)
    async def service_error(_: Request, error: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=error.status,
            content={
                "code": error.code,
                "message": error.message,
                "details": {},
                "request_id": get_request_id(),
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

    @app.get("/health", include_in_schema=False)
    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": "match-service"}

    @app.get("/ready", include_in_schema=False)
    @app.get("/health/ready")
    def ready() -> dict[str, str]:
        with engine.connect() as connection:
            connection.execute(select(brackets).limit(0))
            connection.execute(select(series_results).limit(0))
            connection.execute(select(result_history).limit(0))
            connection.execute(select(completion_outbox).limit(0))
            connection.execute(select(ready_outbox).limit(0))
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
            connection.execution_options(isolation_level="REPEATABLE READ")
            return visible_bracket(connection, tournament_id)

    @app.post(
        "/internal/v1/tournaments/{tournament_id}/matches/{match_id}/result",
        include_in_schema=False,
        dependencies=[Depends(require_tournament)],
    )
    def save_result(
        tournament_id: UUID,
        match_id: str,
        command: RecordScore,
        request_id: Annotated[UUID | None, Header(alias="X-Request-ID")] = None,
    ) -> SeriesResult:
        with engine.begin() as connection:
            return record_score(connection, tournament_id, match_id, command, request_id or uuid4())

    @app.post(
        "/internal/v1/tournaments/{tournament_id}/matches/{match_id}/corrections",
        include_in_schema=False,
        dependencies=[Depends(require_tournament)],
    )
    def correct_result(
        tournament_id: UUID,
        match_id: str,
        command: CorrectScore,
        request_id: Annotated[UUID | None, Header(alias="X-Request-ID")] = None,
    ) -> SeriesResult:
        with engine.begin() as connection:
            return correct_score(
                connection, tournament_id, match_id, command, request_id or uuid4()
            )

    configure_request_logging(app, "match-service")
    return app
