import json
import logging
import os
from http.client import HTTPException, HTTPResponse
from time import perf_counter
from urllib.parse import urlsplit
from urllib.request import HTTPErrorProcessor, ProxyHandler, Request, build_opener
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError

from services.common.request_logging import bind_request_id, get_request_id

logger = logging.getLogger(__name__)


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


class IdentityContext(BaseModel):
    user_id: UUID
    csrf_token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    display_name: str | None = Field(default=None, min_length=1, max_length=64)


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
        self.dependency = parsed.hostname

    def request(
        self,
        path: str,
        *,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        max_body_bytes: int = 16384,
    ) -> tuple[int, bytes]:
        with bind_request_id(get_request_id()):
            started = perf_counter()
            status = 503
            request_headers = dict(headers or {})
            request_headers["X-Request-ID"] = get_request_id()
            try:
                with self.opener.open(
                    Request(self.base_url + path, data=data, headers=request_headers), timeout=2
                ) as response:
                    status = response.status
                    body: bytes = response.read(max_body_bytes + 1)
                    if len(body) > max_body_bytes:
                        raise ValueError("Response limit exceeded")
                    return status, body
            except (OSError, HTTPException, ValueError):
                status = 503
                raise ServiceError(
                    503, "dependency_unavailable", "Соседний сервис временно недоступен."
                ) from None
            finally:
                level = (
                    logging.ERROR
                    if status >= 500
                    else logging.WARNING
                    if status >= 400
                    else logging.INFO
                )
                logger.log(
                    level,
                    "Dependency request completed",
                    extra={
                        "dependency": self.dependency,
                        "method": "POST" if data is not None else "GET",
                        "path": path.partition("?")[0],
                        "status": status,
                        "duration_seconds": round(perf_counter() - started, 6),
                    },
                )

    def session(self, secret: str, service_token: str) -> IdentityContext:
        status, body = self.request(
            "/internal/v1/sessions/introspect",
            data=json.dumps({"session_token": secret}).encode(),
            headers={"Content-Type": "application/json", "X-Service-Token": service_token},
        )
        if status == 401 and error_code(body) == "session_invalid":
            raise ServiceError(401, "session_invalid", "Войдите в учётную запись.")
        if status == 200:
            try:
                return IdentityContext.model_validate_json(body)
            except ValidationError:
                pass
        raise ServiceError(
            503, "dependency_unavailable", "Сервис учётных записей временно недоступен."
        )
