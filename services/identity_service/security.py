import os
from dataclasses import dataclass
from math import ceil
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from starlette.requests import Request

Origin = tuple[str, str, int]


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


def _origin(value: str, *, referer: bool = False) -> Origin | None:
    if any(character.isspace() for character in value):
        return None
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or (not referer and (parsed.path or parsed.query or parsed.fragment))
        ):
            return None
        port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
        if not 1 <= port <= 65535:
            return None
        return parsed.scheme, parsed.hostname, port
    except ValueError:
        return None


@dataclass(frozen=True)
class AuthSettings:
    allowed_origin: Origin
    cookie_secure: bool
    session_ttl_seconds: int
    rate_limit: int
    rate_window_seconds: int

    @classmethod
    def from_environment(cls) -> "AuthSettings":
        allowed = _origin(os.environ.get("AUTH_ALLOWED_ORIGIN", ""))
        if allowed is None:
            raise RuntimeError("AUTH_ALLOWED_ORIGIN must be an HTTP(S) origin without path")
        secure = os.environ.get("SESSION_COOKIE_SECURE", "true").lower()
        if secure not in {"true", "false"}:
            raise RuntimeError("SESSION_COOKIE_SECURE must be true or false")
        cookie_secure = secure == "true"
        if not cookie_secure and not (
            allowed[0] == "http" and allowed[1] in {"127.0.0.1", "localhost", "::1"}
        ):
            raise RuntimeError("Insecure session cookies are allowed only for local HTTP")
        if cookie_secure and allowed[0] != "https":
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


def require_origin(request: Request, allowed: Origin) -> None:
    origins = request.headers.getlist("origin")
    if origins:
        valid = len(origins) == 1 and _origin(origins[0]) == allowed
    else:
        referers = request.headers.getlist("referer")
        valid = len(referers) == 1 and _origin(referers[0], referer=True) == allowed
    if not valid:
        raise RequestRejected()


def require_public_write(request: Request, allowed: Origin, protection: str | None) -> None:
    require_origin(request, allowed)
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if protection != "1" or content_type != "application/json":
        raise RequestRejected()
