import os
from dataclasses import dataclass
from math import ceil
from threading import Lock
from time import monotonic

from starlette.requests import Request

from services.common.browser_security import Origin, configured_origins, source_is_allowed


class RequestRejected(Exception):
    """The browser request failed the source or CSRF policy."""


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many credential requests")
        self.retry_after = retry_after


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._lock = Lock()
        self._buckets: dict[tuple[str, str], tuple[float, int]] = {}

    def check(self, request: Request) -> None:
        key = (request.client.host if request.client else "unknown", request.url.path)
        now = monotonic()
        with self._lock:
            self._buckets = {
                bucket: value
                for bucket, value in self._buckets.items()
                if now - value[0] < self.window_seconds
            }
            started, count = self._buckets.get(key, (now, 0))
            if count >= self.limit or (key not in self._buckets and len(self._buckets) >= 1024):
                raise RateLimitExceeded(max(1, ceil(self.window_seconds - (now - started))))
            self._buckets[key] = started, count + 1


@dataclass(frozen=True)
class AuthSettings:
    allowed_origins: tuple[Origin, ...]
    cookie_secure: bool
    session_ttl_seconds: int
    rate_limit: int
    rate_window_seconds: int

    @classmethod
    def from_environment(cls) -> "AuthSettings":
        allowed = configured_origins(
            os.environ.get("AUTH_ALLOWED_ORIGIN", ""), os.environ.get("WEB_ALLOWED_ORIGIN", "")
        )
        secure = os.environ.get("SESSION_COOKIE_SECURE", "true").lower()
        if secure not in {"true", "false"}:
            raise RuntimeError("SESSION_COOKIE_SECURE must be true or false")
        cookie_secure = secure == "true"
        if not cookie_secure and any(
            origin[0] != "http" or origin[1] not in {"127.0.0.1", "localhost", "::1"}
            for origin in allowed
        ):
            raise RuntimeError("Insecure session cookies are allowed only for local HTTP")
        if cookie_secure and any(origin[0] != "https" for origin in allowed):
            raise RuntimeError("Secure session cookies require an HTTPS origin")
        try:
            ttl = int(os.environ.get("SESSION_TTL_SECONDS", "28800"))
        except ValueError:
            raise RuntimeError("SESSION_TTL_SECONDS must be an integer") from None
        if not 1 <= ttl <= 86400:
            raise RuntimeError("SESSION_TTL_SECONDS must be between 1 and 86400")
        try:
            limit = int(os.environ.get("AUTH_RATE_LIMIT", "30"))
            window = int(os.environ.get("AUTH_RATE_WINDOW_SECONDS", "60"))
        except ValueError:
            raise RuntimeError(
                "AUTH_RATE_LIMIT and AUTH_RATE_WINDOW_SECONDS must be integers"
            ) from None
        if not 1 <= limit <= 10000 or not 1 <= window <= 3600:
            raise RuntimeError("Invalid credential rate limit or time window")
        return cls(allowed, cookie_secure, ttl, limit, window)


def require_origin(request: Request, allowed: tuple[Origin, ...]) -> None:
    if not source_is_allowed(request, allowed):
        raise RequestRejected()


def require_json_write(request: Request, allowed: tuple[Origin, ...]) -> None:
    require_origin(request, allowed)
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise RequestRejected()


def require_public_write(
    request: Request, allowed: tuple[Origin, ...], protection: str | None
) -> None:
    require_json_write(request, allowed)
    if protection != "1":
        raise RequestRejected()
