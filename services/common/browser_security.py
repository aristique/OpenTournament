from urllib.parse import urlsplit

from starlette.requests import Request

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


def configured_origins(primary: str, web: str = "") -> tuple[Origin, ...]:
    origins = []
    for value in (primary, web) if web else (primary,):
        origin = parse_origin(value)
        if origin is None:
            raise RuntimeError("Allowed browser origins must be HTTP(S) origins without path")
        origins.append(origin)
    if web:
        scheme, host, port = origins[-1]
        alias = {"127.0.0.1": "localhost", "localhost": "127.0.0.1"}.get(host)
        if scheme == "http" and alias is not None:
            alternate = (scheme, alias, port)
            if alternate not in origins:
                origins.append(alternate)
    return tuple(origins)


def source_is_allowed(request: Request, allowed: tuple[Origin, ...]) -> bool:
    origins = request.headers.getlist("origin")
    if origins:
        return len(origins) == 1 and parse_origin(origins[0]) in allowed
    referers = request.headers.getlist("referer")
    return len(referers) == 1 and parse_origin(referers[0], referer=True) in allowed
