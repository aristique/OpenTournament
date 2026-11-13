import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg.errors import UndefinedColumn, UndefinedTable
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError

from services.identity_service.database import (
    SchemaNotReadyError,
    database_url,
    require_current_schema,
    users,
)


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    login: str = Field(min_length=3, max_length=32, pattern=r"^[a-z0-9_]+$")
    display_name: str = Field(min_length=2, max_length=50)
    password: SecretStr = Field(min_length=15, max_length=128)

    @field_validator("login", mode="before")
    @classmethod
    def normalize_login(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("display_name", mode="before")
    @classmethod
    def trim_display_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class Account(BaseModel):
    id: UUID
    login: str
    display_name: str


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

    app = FastAPI(title="OpenTournament: identity service", version="0.3.0", lifespan=lifespan)
    password_hasher = PasswordHasher()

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
            message="Проверьте данные регистрации.",
            details=details,
            request_id=str(uuid4()),
        )
        return JSONResponse(status_code=422, content=response.model_dump())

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
        return {"status": "ready", "service": "identity-service"}

    @app.post(
        "/api/v1/auth/register",
        status_code=201,
        response_model=Account,
        responses={
            409: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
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
                        login=registration.login,
                        display_name=registration.display_name,
                        password_hash=password_hash,
                    )
                    .on_conflict_do_nothing(index_elements=[users.c.login])
                    .returning(users.c.id, users.c.login, users.c.display_name)
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            response = ErrorResponse(
                code="login_taken",
                message="Этот логин уже занят.",
                details={"login": "already_exists"},
                request_id=str(uuid4()),
            )
            return JSONResponse(status_code=409, content=response.model_dump())
        return Account.model_validate(row)

    return app
