import logging
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, FastAPI, Header, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyCookie
from psycopg.errors import UndefinedColumn, UndefinedTable
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
)
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint

from services.common.email_address import EmailAddress
from services.identity_service.database import (
    SchemaNotReadyError,
    database_url,
    require_current_schema,
    sessions,
    users,
)
from services.identity_service.security import (
    AuthSettings,
    RateLimiter,
    RateLimitExceeded,
    RequestRejected,
    require_origin,
    require_public_write,
)


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailAddress
    display_name: str = Field(min_length=2, max_length=50)
    password: SecretStr = Field(min_length=6, max_length=128)

    @field_validator("display_name", mode="before")
    @classmethod
    def trim_display_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class Account(BaseModel):
    id: UUID
    email: str
    display_name: str


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailAddress
    password: SecretStr = Field(min_length=1, max_length=128)


class SessionInfo(BaseModel):
    user: Account
    csrf_token: str
    expires_at: datetime


class SessionLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_token: SecretStr = Field(min_length=1, max_length=128)


class IdentityContext(BaseModel):
    user_id: UUID
    csrf_token: str


class AccountLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailAddress


class AccountReference(BaseModel):
    id: UUID
    display_name: str


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, str]
    request_id: str


SESSION_COOKIE_NAME = "opentournament_session"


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

    app = FastAPI(
        title="OpenTournament: identity service",
        version="0.4.0",
        lifespan=lifespan,
        swagger_ui_parameters={"withCredentials": True},
    )
    cookie_auth = APIKeyCookie(name=SESSION_COOKIE_NAME, auto_error=False)
    password_hasher = PasswordHasher()
    dummy_password_hash = password_hasher.hash(secrets.token_urlsafe(32))
    settings = AuthSettings.from_environment()
    service_token = os.environ["TEAM_IDENTITY_TOKEN"]
    if re.fullmatch(r"[a-f0-9]{64}", service_token) is None:
        raise RuntimeError("TEAM_IDENTITY_TOKEN must contain 64 lowercase hexadecimal characters")
    rate_limiter = RateLimiter(settings.rate_limit, settings.rate_window_seconds)

    def public_write(
        request: Request,
        protection: str | None = Header(default=None, alias="X-CSRF-Protection", examples=["1"]),
    ) -> None:
        require_public_write(request, settings.allowed_origins, protection)
        rate_limiter.check(request)

    @app.middleware("http")
    async def private_auth_responses(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        response = await call_next(request)
        if request.url.path.startswith(("/api/v1/auth/", "/internal/")):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Vary"] = "Cookie"
        return response

    def current_session(secret: str) -> SessionInfo | None:
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", secret) is None:
            return None
        with engine.connect() as connection:
            require_current_schema(connection)
            row = (
                connection.execute(
                    select(
                        users.c.id,
                        users.c.email,
                        users.c.display_name,
                        sessions.c.csrf_token,
                        sessions.c.expires_at,
                    )
                    .select_from(sessions.join(users, sessions.c.user_id == users.c.id))
                    .where(
                        sessions.c.session_hash == sha256(secret.encode()).hexdigest(),
                        sessions.c.revoked_at.is_(None),
                        sessions.c.expires_at > func.now(),
                        users.c.email.is_not(None),
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        return SessionInfo(
            user=Account.model_validate(row),
            csrf_token=row["csrf_token"],
            expires_at=row["expires_at"],
        )

    def invalid_session() -> JSONResponse:
        error = ErrorResponse(
            code="session_invalid",
            message="Войдите в учётную запись.",
            details={},
            request_id=str(uuid4()),
        )
        return JSONResponse(status_code=401, content=error.model_dump())

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        error = ErrorResponse(
            code="http_error",
            message="HTTP-запрос не может быть обработан.",
            details={},
            request_id=str(uuid4()),
        )
        return JSONResponse(
            status_code=exc.status_code, content=error.model_dump(), headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = {}
        for error in exc.errors():
            location = error["loc"]
            field = (
                str(location[1])
                if len(location) > 1 and location[1] in Registration.model_fields
                else "body"
            )
            details[field] = error["msg"]
        response = ErrorResponse(
            code="validation_error",
            message="Проверьте данные запроса.",
            details=details,
            request_id=str(uuid4()),
        )
        return JSONResponse(status_code=422, content=response.model_dump())

    @app.exception_handler(RequestRejected)
    async def rejected_request(_: Request, exc: RequestRejected) -> JSONResponse:
        error = ErrorResponse(
            code="csrf_failed",
            message="Запрос не прошёл проверку источника.",
            details={},
            request_id=str(uuid4()),
        )
        return JSONResponse(status_code=403, content=error.model_dump())

    @app.exception_handler(RateLimitExceeded)
    async def too_many_attempts(_: Request, exc: RateLimitExceeded) -> JSONResponse:
        error = ErrorResponse(
            code="rate_limited",
            message="Слишком много попыток. Повторите позже.",
            details={},
            request_id=str(uuid4()),
        )
        return JSONResponse(
            status_code=429,
            content=error.model_dump(),
            headers={"Retry-After": str(exc.retry_after)},
        )

    @app.exception_handler(InvalidHashError)
    @app.exception_handler(VerificationError)
    async def invalid_stored_hash(_: Request, exc: Exception) -> JSONResponse:
        request_id = str(uuid4())
        logging.getLogger(__name__).error(
            "Credential verification failed; request_id=%s; error_type=%s",
            request_id,
            type(exc).__name__,
        )
        error = ErrorResponse(
            code="internal_error",
            message="Не удалось обработать запрос.",
            details={},
            request_id=request_id,
        )
        return JSONResponse(status_code=500, content=error.model_dump())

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
            "Database error; request_id=%s; error_type=%s",
            request_id,
            type(exc).__name__,
        )
        response = ErrorResponse(
            code="database_unavailable" if unavailable else "internal_error",
            message=(
                "База данных временно недоступна или не подготовлена."
                if unavailable
                else "Не удалось обработать запрос."
            ),
            details={},
            request_id=request_id,
        )
        return JSONResponse(status_code=503 if unavailable else 500, content=response.model_dump())

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": "identity-service"}

    @app.get(
        "/health/ready", responses={503: {"model": ErrorResponse}, 500: {"model": ErrorResponse}}
    )
    def ready() -> dict[str, str]:
        with engine.connect() as connection:
            require_current_schema(connection)
            connection.execute(select(users).limit(0))
            connection.execute(select(sessions).limit(0))
        return {"status": "ready", "service": "identity-service"}

    @app.post(
        "/api/v1/auth/register",
        status_code=201,
        response_model=Account,
        dependencies=[Depends(public_write)],
        responses={
            400: {"model": ErrorResponse},
            403: {"model": ErrorResponse},
            409: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
        },
    )
    def register(registration: Registration) -> Account | JSONResponse:
        password_hash = password_hasher.hash(registration.password.get_secret_value())
        with engine.begin() as connection:
            require_current_schema(connection)
            row = (
                connection.execute(
                    insert(users)
                    .values(
                        id=uuid4(),
                        email=registration.email,
                        display_name=registration.display_name,
                        password_hash=password_hash,
                    )
                    .on_conflict_do_nothing(index_elements=[users.c.email])
                    .returning(users.c.id, users.c.email, users.c.display_name)
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            response = ErrorResponse(
                code="email_taken",
                message="Этот адрес почты уже используется.",
                details={"email": "already_exists"},
                request_id=str(uuid4()),
            )
            return JSONResponse(status_code=409, content=response.model_dump())
        return Account.model_validate(row)

    @app.post(
        "/api/v1/auth/login",
        response_model=SessionInfo,
        dependencies=[Depends(public_write)],
        responses={
            400: {"model": ErrorResponse},
            401: {"model": ErrorResponse},
            403: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
        },
    )
    def login(
        credentials: Login, response: Response, request: Request
    ) -> SessionInfo | JSONResponse:
        with engine.connect() as connection:
            require_current_schema(connection)
            account = (
                connection.execute(select(users).where(users.c.email == credentials.email))
                .mappings()
                .one_or_none()
            )
        verified = False
        try:
            verified = password_hasher.verify(
                account["password_hash"] if account is not None else dummy_password_hash,
                credentials.password.get_secret_value(),
            )
        except VerifyMismatchError:
            pass
        if account is None or not verified:
            error = ErrorResponse(
                code="invalid_credentials",
                message="Неверная почта или пароль.",
                details={},
                request_id=str(uuid4()),
            )
            return JSONResponse(status_code=401, content=error.model_dump())
        secret = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        with engine.begin() as connection:
            require_current_schema(connection)
            old_secret = request.cookies.get(SESSION_COOKIE_NAME, "")
            if re.fullmatch(r"[A-Za-z0-9_-]{43}", old_secret) is not None:
                connection.execute(
                    update(sessions)
                    .where(
                        sessions.c.session_hash == sha256(old_secret.encode()).hexdigest(),
                        sessions.c.revoked_at.is_(None),
                    )
                    .values(revoked_at=func.now())
                )
            expires_at = connection.execute(
                insert(sessions)
                .values(
                    session_hash=sha256(secret.encode()).hexdigest(),
                    user_id=account["id"],
                    csrf_token=csrf_token,
                    expires_at=func.now() + timedelta(seconds=settings.session_ttl_seconds),
                )
                .returning(sessions.c.expires_at)
            ).scalar_one()
        response.set_cookie(
            SESSION_COOKIE_NAME,
            secret,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            path="/",
        )
        return SessionInfo(
            user=Account.model_validate(account), csrf_token=csrf_token, expires_at=expires_at
        )

    @app.get(
        "/api/v1/auth/session",
        response_model=SessionInfo,
        dependencies=[Security(cookie_auth)],
        responses={
            401: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
        },
    )
    def get_session(request: Request) -> SessionInfo | JSONResponse:
        session = current_session(request.cookies.get(SESSION_COOKIE_NAME, ""))
        return session if session is not None else invalid_session()

    @app.get(
        "/api/v1/auth/me",
        response_model=Account,
        dependencies=[Security(cookie_auth)],
        responses={
            401: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
        },
    )
    def get_me(request: Request) -> Account | JSONResponse:
        session = current_session(request.cookies.get(SESSION_COOKIE_NAME, ""))
        return session.user if session is not None else invalid_session()

    @app.post(
        "/api/v1/auth/logout",
        status_code=204,
        dependencies=[Security(cookie_auth)],
        responses={
            401: {"model": ErrorResponse},
            403: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
        },
    )
    def logout(
        request: Request, csrf_token: str | None = Header(default=None, alias="X-CSRF-Token")
    ) -> Response:
        require_origin(request, settings.allowed_origins)
        session = current_session(request.cookies.get(SESSION_COOKIE_NAME, ""))
        if session is None:
            return invalid_session()
        if (
            csrf_token is None
            or re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf_token) is None
            or not secrets.compare_digest(csrf_token, session.csrf_token)
        ):
            error = ErrorResponse(
                code="csrf_failed",
                message="Запрос не прошёл проверку источника.",
                details={},
                request_id=str(uuid4()),
            )
            return JSONResponse(status_code=403, content=error.model_dump())
        secret = request.cookies[SESSION_COOKIE_NAME]
        with engine.begin() as connection:
            require_current_schema(connection)
            result = connection.execute(
                update(sessions)
                .where(
                    sessions.c.session_hash == sha256(secret.encode()).hexdigest(),
                    sessions.c.revoked_at.is_(None),
                    sessions.c.expires_at > func.now(),
                )
                .values(revoked_at=func.now())
            )
            if result.rowcount != 1:
                return invalid_session()
        response = Response(status_code=204)
        response.delete_cookie(
            SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
        )
        return response

    def require_service(
        token: str | None = Header(default=None, alias="X-Service-Token"),
    ) -> None:
        if (
            token is None
            or re.fullmatch(r"[a-f0-9]{64}", token) is None
            or not secrets.compare_digest(token, service_token)
        ):
            raise RequestRejected()

    @app.post(
        "/internal/v1/sessions/introspect",
        response_model=IdentityContext,
        dependencies=[Depends(require_service)],
        include_in_schema=False,
    )
    def introspect(lookup: SessionLookup) -> IdentityContext | JSONResponse:
        session = current_session(lookup.session_token.get_secret_value())
        if session is None:
            return invalid_session()
        return IdentityContext(user_id=session.user.id, csrf_token=session.csrf_token)

    @app.post(
        "/internal/v1/accounts/lookup",
        response_model=AccountReference,
        dependencies=[Depends(require_service)],
        include_in_schema=False,
    )
    def lookup_account(lookup: AccountLookup) -> AccountReference | JSONResponse:
        with engine.connect() as connection:
            require_current_schema(connection)
            row = (
                connection.execute(
                    select(users.c.id, users.c.display_name).where(users.c.email == lookup.email)
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            error = ErrorResponse(
                code="account_not_found",
                message="Аккаунт с этой почтой не найден.",
                details={},
                request_id=str(uuid4()),
            )
            return JSONResponse(status_code=404, content=error.model_dump())
        return AccountReference.model_validate(row)

    return app
