import asyncio
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from threading import Event
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Request, Response, Security
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from services.common.browser_security import configured_origins, source_is_allowed
from services.common.completion_queue import NOTIFICATION_QUEUE, consume_events
from services.common.request_logging import configure_request_logging, get_request_id
from services.common.service_client import IdentityContext, ServiceClient, ServiceError
from services.notification_service.database import database_url, notifications
from services.notification_service.inbox import (
    Inbox,
    NotificationEvent,
    deliver_notification,
    mark_read,
    read_inbox,
)


class EmptyCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")


def create_app() -> FastAPI:
    engine = create_engine(
        database_url(),
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 2, "options": "-c statement_timeout=2000"},
    )
    identity = ServiceClient("IDENTITY_URL")
    tournament = ServiceClient("TOURNAMENT_URL")
    identity_token = os.environ["NOTIFICATION_IDENTITY_TOKEN"]
    tournament_token = os.environ["NOTIFICATION_TOURNAMENT_TOKEN"]
    origins = configured_origins(
        os.environ["NOTIFICATION_ALLOWED_ORIGIN"], os.environ["WEB_ALLOWED_ORIGIN"]
    )
    cookie = APIKeyCookie(name="opentournament_session", auto_error=False)
    events = TypeAdapter[NotificationEvent](
        Annotated[NotificationEvent, Field(discriminator="event_type")]
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = asyncio.create_task(
            run_in_threadpool(
                consume_events,
                NOTIFICATION_QUEUE,
                stop,
                events.validate_json,
                partial(deliver_notification, engine, tournament, tournament_token),
            )
        )
        try:
            yield
        finally:
            stop.set()
            await worker
            engine.dispose()

    app = FastAPI(title="OpenTournament: notification service", version="0.17.0", lifespan=lifespan)

    @app.middleware("http")
    async def no_cache(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Cookie"
        return response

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
            request,
            ServiceError(
                503,
                "database_unavailable",
                "База уведомлений временно недоступна.",
            ),
        )

    def viewer(secret: Annotated[str | None, Security(cookie)]) -> IdentityContext:
        if secret is None or re.fullmatch(r"[A-Za-z0-9_-]{43}", secret) is None:
            raise ServiceError(401, "session_invalid", "Войдите в учётную запись.")
        return identity.session(secret, identity_token)

    def authorised_write(
        request: Request,
        person: Annotated[IdentityContext, Depends(viewer)],
        csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    ) -> IdentityContext:
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if (
            not source_is_allowed(request, origins)
            or content_type != "application/json"
            or csrf is None
            or re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf) is None
            or not secrets.compare_digest(csrf, person.csrf_token)
        ):
            raise ServiceError(403, "csrf_failed", "Запрос не прошёл проверку источника и CSRF.")
        return person

    @app.get("/health", include_in_schema=False)
    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": "notification-service"}

    @app.get("/ready", include_in_schema=False)
    @app.get("/health/ready")
    def ready() -> dict[str, str]:
        with engine.connect() as connection:
            connection.execute(select(notifications).limit(0))
        return {"status": "ready", "service": "notification-service"}

    @app.get("/api/v1/notifications")
    def inbox(
        person: Annotated[IdentityContext, Depends(viewer)], before: UUID | None = None
    ) -> Inbox:
        with engine.connect() as connection:
            connection.execution_options(isolation_level="REPEATABLE READ")
            return read_inbox(connection, person.user_id, before)

    @app.put("/api/v1/notifications/{event_id}/read", status_code=204)
    def read(
        event_id: UUID,
        _: EmptyCommand,
        person: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> None:
        with engine.begin() as connection:
            mark_read(connection, person.user_id, event_id)

    configure_request_logging(app, "notification-service")
    return app
