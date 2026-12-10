import asyncio
import logging
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from services.chat_service.conversations import (
    Conversation,
    Message,
    MessageDraft,
    MessagePage,
    get_conversation,
    history,
    open_conversation,
    purge_expired,
    send_direct,
    send_team,
)
from services.chat_service.database import database_url, direct_chats, messages
from services.common.browser_security import configured_origins, source_is_allowed
from services.common.request_logging import configure_request_logging
from services.common.service_client import IdentityContext, ServiceClient, ServiceError, error_code

SERVICE_NAME = "chat-service"
CLEANUP_SECONDS = 30


class OpenDirect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    friend_id: UUID


class TeamMembers(BaseModel):
    id: UUID
    member_ids: list[UUID]


def create_app() -> FastAPI:
    engine = create_engine(
        database_url(),
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 2, "options": "-c statement_timeout=2000"},
    )
    identity = ServiceClient("IDENTITY_URL")
    team = ServiceClient("TEAM_URL")
    identity_token = os.environ["CHAT_IDENTITY_TOKEN"]
    origins = configured_origins(
        os.environ["CHAT_ALLOWED_ORIGIN"], os.environ["WEB_ALLOWED_ORIGIN"]
    )
    cookie_auth = APIKeyCookie(name="opentournament_session", auto_error=False)

    def delete_expired() -> None:
        try:
            with engine.begin() as connection:
                purge_expired(connection)
        except SQLAlchemyError:
            logging.getLogger("uvicorn.error").warning("Chat cleanup could not reach the database.")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()
        await run_in_threadpool(delete_expired)

        async def clean_periodically() -> None:
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=CLEANUP_SECONDS)
                except TimeoutError:
                    await run_in_threadpool(delete_expired)

        worker = asyncio.create_task(clean_periodically())
        try:
            yield
        finally:
            stop.set()
            await worker
            engine.dispose()

    app = FastAPI(title="OpenTournament: chat service", version="0.10.0", lifespan=lifespan)

    @app.middleware("http")
    async def prepare_response(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Cookie"
        return response

    def error_response(request: Request, error: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=error.status,
            content={
                "code": error.code,
                "message": error.message,
                "details": {},
                "request_id": request.state.request_id,
            },
        )

    @app.exception_handler(ServiceError)
    async def service_error(request: Request, error: ServiceError) -> JSONResponse:
        return error_response(request, error)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, _: RequestValidationError) -> JSONResponse:
        return error_response(
            request, ServiceError(422, "validation_error", "Проверьте данные сообщения.")
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, _: SQLAlchemyError) -> JSONResponse:
        return error_response(
            request, ServiceError(503, "database_unavailable", "База чатов временно недоступна.")
        )

    def current_player(secret: Annotated[str | None, Security(cookie_auth)]) -> IdentityContext:
        if secret is None or re.fullmatch(r"[A-Za-z0-9_-]{43}", secret) is None:
            raise ServiceError(401, "session_invalid", "Войдите в учётную запись.")
        return identity.session(secret, identity_token)

    def authorised_write(
        request: Request,
        player: Annotated[IdentityContext, Depends(current_player)],
        csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    ) -> IdentityContext:
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if (
            not source_is_allowed(request, origins)
            or content_type != "application/json"
            or csrf_token is None
            or re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf_token) is None
            or not secrets.compare_digest(csrf_token, player.csrf_token)
        ):
            raise ServiceError(403, "csrf_failed", "Запрос не прошёл проверку источника и CSRF.")
        return player

    def require_friend(user: UUID, friend: UUID) -> None:
        status, body = identity.request(
            f"/internal/v1/friendships/{user}/{friend}",
            headers={"X-Service-Token": identity_token},
        )
        if status == 200 and body == b"true":
            return
        if status == 200 and body == b"false":
            raise ServiceError(404, "friend_not_found", "Чат можно начать с другом.")
        raise ServiceError(503, "dependency_unavailable", "Не удалось проверить дружбу.")

    def require_team_member(team_id: UUID, user: UUID) -> None:
        status, body = team.request(f"/api/v1/teams/{team_id}")
        if status == 200:
            try:
                roster = TeamMembers.model_validate_json(body)
                if roster.id == team_id:
                    if user in roster.member_ids:
                        return
                    raise ServiceError(404, "chat_not_found", "Чат команды недоступен.")
            except ValidationError:
                pass
        if status == 404 and error_code(body) == "team_not_found":
            raise ServiceError(404, "chat_not_found", "Чат команды недоступен.")
        raise ServiceError(503, "dependency_unavailable", "Не удалось проверить состав команды.")

    @app.get("/health", include_in_schema=False)
    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/ready", include_in_schema=False)
    @app.get("/health/ready")
    def ready() -> dict[str, str]:
        with engine.connect() as connection:
            connection.execute(select(direct_chats).limit(0))
            connection.execute(select(messages).limit(0))
        return {"status": "ready", "service": SERVICE_NAME}

    @app.post("/api/v1/chats/direct")
    def open_direct(
        payload: OpenDirect, player: Annotated[IdentityContext, Depends(authorised_write)]
    ) -> Conversation:
        require_friend(player.user_id, payload.friend_id)
        with engine.begin() as connection:
            return open_conversation(connection, player.user_id, payload.friend_id)

    @app.get("/api/v1/chats/direct/{chat_id}/messages")
    def direct_history(
        chat_id: UUID,
        player: Annotated[IdentityContext, Depends(current_player)],
        before: UUID | None = None,
    ) -> MessagePage:
        with engine.connect() as connection:
            chat = get_conversation(connection, chat_id, player.user_id)
            return history(connection, messages.c.chat_id == chat.id, chat.expires_at, before)

    @app.post("/api/v1/chats/direct/{chat_id}/messages", status_code=201)
    def post_direct(
        chat_id: UUID,
        draft: MessageDraft,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Message:
        with engine.begin() as connection:
            chat = get_conversation(connection, chat_id, player.user_id, lock=True)
            return send_direct(connection, chat, player, draft)

    @app.get("/api/v1/chats/teams/{team_id}/messages")
    def team_history(
        team_id: UUID,
        player: Annotated[IdentityContext, Depends(current_player)],
        before: UUID | None = None,
    ) -> MessagePage:
        require_team_member(team_id, player.user_id)
        with engine.connect() as connection:
            retained = (messages.c.team_id == team_id) & (messages.c.expires_at > datetime.now(UTC))
            return history(connection, retained, None, before)

    @app.post("/api/v1/chats/teams/{team_id}/messages", status_code=201)
    def post_team(
        team_id: UUID,
        draft: MessageDraft,
        player: Annotated[IdentityContext, Depends(authorised_write)],
    ) -> Message:
        require_team_member(team_id, player.user_id)
        with engine.begin() as connection:
            return send_team(connection, team_id, player, draft)

    configure_request_logging(app, "chat-service")
    return app
