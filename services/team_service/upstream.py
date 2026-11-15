import json
import os
from http.client import HTTPException, HTTPResponse
from urllib.parse import urlsplit
from urllib.request import HTTPErrorProcessor, ProxyHandler, Request, build_opener
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError


class TeamError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


class IdentityContext(BaseModel):
    user_id: UUID
    csrf_token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class AccountReference(BaseModel):
    id: UUID
    display_name: str = Field(min_length=2, max_length=50)


class RemoteErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, str]
    request_id: UUID


def error_code(body: bytes) -> str | None:
    try:
        return RemoteErrorResponse.model_validate_json(body).code
    except ValidationError:
        return None


class CatalogGame(BaseModel):
    code: str
    name: str
    team_size: int


class ReturnStatus(HTTPErrorProcessor):
    # Handle status codes locally, without following redirects with service secrets.
    def http_response(self, request: Request, response: HTTPResponse) -> HTTPResponse:
        return response

    https_response = http_response


class ServiceClient:
    def __init__(self, setting: str) -> None:
        self.base_url = os.environ[setting].rstrip("/")
        parsed = urlsplit(self.base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise RuntimeError(f"{setting} must be an HTTP(S) origin")
        self.opener = build_opener(ProxyHandler({}), ReturnStatus())

    def request(
        self, path: str, *, data: bytes | None = None, headers: dict[str, str] | None = None
    ) -> tuple[int, bytes]:
        try:
            with self.opener.open(
                Request(self.base_url + path, data=data, headers=headers or {}), timeout=2
            ) as response:
                status: int = response.status
                body: bytes = response.read(16385)
                if len(body) > 16384:
                    raise ValueError("Response limit exceeded")
                return status, body
        except (OSError, HTTPException, ValueError):
            raise TeamError(
                503, "dependency_unavailable", "Соседний сервис временно недоступен."
            ) from None

    def session(self, secret: str, service_token: str) -> IdentityContext:
        status, body = self.request(
            "/internal/v1/sessions/introspect",
            data=json.dumps({"session_token": secret}).encode(),
            headers={"Content-Type": "application/json", "X-Service-Token": service_token},
        )
        if status == 401 and error_code(body) == "session_invalid":
            raise TeamError(401, "session_invalid", "Войдите в учётную запись.")
        if status == 200:
            try:
                return IdentityContext.model_validate_json(body)
            except ValidationError:
                pass
        raise TeamError(
            503, "dependency_unavailable", "Сервис учётных записей временно недоступен."
        )

    def account(self, nickname: str, service_token: str) -> AccountReference:
        status, body = self.request(
            "/internal/v1/accounts/lookup",
            data=json.dumps({"nickname": nickname}).encode(),
            headers={"Content-Type": "application/json", "X-Service-Token": service_token},
        )
        if status == 404 and error_code(body) == "account_not_found":
            raise TeamError(404, "account_not_found", "Игрок с таким никнеймом не найден.")
        if status == 200:
            try:
                return AccountReference.model_validate_json(body)
            except ValidationError:
                pass
        raise TeamError(
            503, "dependency_unavailable", "Сервис учётных записей временно недоступен."
        )

    def game(self, code: str) -> CatalogGame:
        status, body = self.request("/api/v1/games/" + code)
        if status == 404 and error_code(body) == "game_not_found":
            raise TeamError(404, "game_not_found", "Игра не найдена.")
        if status == 200:
            try:
                game = CatalogGame.model_validate_json(body)
                if game.code == code:
                    return game
            except ValidationError:
                pass
        raise TeamError(503, "dependency_unavailable", "Каталог игр временно недоступен.")
