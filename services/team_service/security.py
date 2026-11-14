from urllib.parse import urlsplit

from starlette.requests import Request

from services.team_service.upstream import TeamError

Origin = tuple[str, str, int]


def parse_origin(value: str, *, referer: bool = False) -> Origin | None:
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


def require_origin(request: Request, allowed: Origin) -> None:
    origins = request.headers.getlist("origin")
    if origins:
        valid = len(origins) == 1 and parse_origin(origins[0]) == allowed
    else:
        referers = request.headers.getlist("referer")
        valid = len(referers) == 1 and parse_origin(referers[0], referer=True) == allowed
    if not valid:
        raise TeamError(403, "csrf_failed", "Запрос не прошёл проверку источника.")
