import json
import logging
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_canonical_uuid = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
logger = logging.getLogger(__name__)


def get_request_id() -> str:
    return _request_id.get() or str(uuid4())


@contextmanager
def bind_request_id(value: str) -> Iterator[None]:
    token = _request_id.set(value)
    try:
        yield
    finally:
        _request_id.reset(token)


class JsonLogFormatter(logging.Formatter):
    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "service": self.service,
            "level": record.levelname,
            "request_id": _request_id.get(),
            "message": record.getMessage(),
        }
        for field in (
            "method",
            "path",
            "status",
            "duration_seconds",
            "dependency",
            "error_type",
            "event_id",
            "event_type",
            "queue",
            "routing_key",
        ):
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        return json.dumps(entry, ensure_ascii=False)


class RequestLoggingMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied = Headers(scope=scope).getlist("x-request-id")
        request_id = (
            supplied[0]
            if len(supplied) == 1 and _canonical_uuid.fullmatch(supplied[0])
            else str(uuid4())
        )
        MutableHeaders(scope=scope)["X-Request-ID"] = request_id
        scope.setdefault("state", {})["request_id"] = request_id
        started = perf_counter()
        status = 500
        response_started = False

        async def send_response(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        with bind_request_id(request_id):
            try:
                await self.app(scope, receive, send_response)
            except Exception as error:
                logger.error("Unhandled request error", extra={"error_type": type(error).__name__})
                if response_started:
                    raise
                response = JSONResponse(
                    status_code=500,
                    headers={"Cache-Control": "no-store"},
                    content={
                        "code": "internal_error",
                        "message": "Не удалось обработать запрос.",
                        "details": {},
                        "request_id": request_id,
                    },
                )
                await response(scope, receive, send_response)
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
                    "HTTP request completed",
                    extra={
                        "method": scope["method"],
                        "path": scope["path"],
                        "status": status,
                        "duration_seconds": round(perf_counter() - started, 6),
                    },
                )


def configure_request_logging(app: FastAPI, service: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter(service))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
    # The middleware logs paths without query strings and owns HTTP access records.
    logging.getLogger("uvicorn.access").disabled = True
    app.add_middleware(RequestLoggingMiddleware)
