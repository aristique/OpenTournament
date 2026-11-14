import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from conftest import IDENTITY_HEADERS, TEAM_HEADERS, ComposeStack, compose_project
from httpx2 import Client, Response

PASSWORD = "Team practice passphrase 7"


def login_player(client: Client) -> tuple[dict[str, str], str]:
    login = f"captain_{uuid4().hex[:12]}@example.com"
    registered = client.post(
        "/api/v1/auth/register",
        json={"email": login, "display_name": "Ника", "password": PASSWORD},
    )
    assert registered.status_code == 201
    logged = client.post("/api/v1/auth/login", json={"email": login, "password": PASSWORD})
    assert logged.status_code == 200
    return dict(logged.json()["user"]), str(logged.json()["csrf_token"])


@pytest.fixture
def signed_in_team(identity_client: Client, stack: ComposeStack) -> Iterator[Client]:
    _, csrf_token = login_player(identity_client)
    with Client(
        base_url=stack.base_url("team"),
        cookies=identity_client.cookies,
        headers={**TEAM_HEADERS, "X-CSRF-Token": csrf_token},
        timeout=10,
        trust_env=False,
    ) as client:
        yield client


def test_created_team_has_public_card(signed_in_team: Client) -> None:
    created = signed_in_team.post(
        "/api/v1/teams", json={"name": "Команда Seven", "game_code": "cs2"}
    )
    assert created.status_code == 201
    with Client(base_url=str(signed_in_team.base_url), timeout=10, trust_env=False) as visitor:
        response = visitor.get(f"/api/v1/teams/{created.json()['id']}")

    assert response.status_code == 200
    assert response.json() == created.json()


def test_cannot_supply_captain_or_reflect_extra_credentials(signed_in_team: Client) -> None:
    response = signed_in_team.post(
        "/api/v1/teams",
        json={
            "name": "Подмена",
            "game_code": "cs2",
            "captain_id": str(uuid4()),
            "password": "do_not_echo_this_secret_7",
        },
    )

    assert response.status_code == 422
    assert set(response.json()) == {"code", "message", "details", "request_id"}
    assert response.json()["code"] == "validation_error"
    assert "do_not_echo_this_secret_7" not in response.text
    valid = signed_in_team.post("/api/v1/teams", json={"name": "Без подмены", "game_code": "cs2"})
    assert valid.status_code == 201


def test_plain_text_request_cannot_create_team(signed_in_team: Client) -> None:
    response = signed_in_team.post(
        "/api/v1/teams",
        content='{"name":"Form","game_code":"cs2"}',
        headers={"Content-Type": "text/plain"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"


@pytest.mark.parametrize(
    ("method", "content", "status"), [("POST", b"\xff", 400), ("GET", None, 405)]
)
def test_framework_errors_keep_error_contract(
    signed_in_team: Client, method: str, content: bytes | None, status: int
) -> None:
    response = signed_in_team.request(
        method, "/api/v1/teams", content=content, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == status
    assert set(response.json()) == {"code", "message", "details", "request_id"}
    if status == 405:
        assert response.headers["allow"] == "POST"


def test_database_failure_returns_503_and_recovers(
    signed_in_team: Client, stack: ComposeStack
) -> None:
    created = signed_in_team.post("/api/v1/teams", json={"name": "Сохранённая", "game_code": "cs2"})
    assert created.status_code == 201
    path = f"/api/v1/teams/{created.json()['id']}"
    with stack.stopped_database(signed_in_team):
        response = signed_in_team.get(path)
        assert response.status_code == 503
        assert response.json()["code"] == "database_unavailable"
        assert signed_in_team.get("/health/ready").status_code == 503
        assert signed_in_team.get("/health/live").status_code == 200
    assert signed_in_team.get(path).json() == created.json()


def test_player_cannot_create_second_team_in_same_game(signed_in_team: Client) -> None:
    first = signed_in_team.post("/api/v1/teams", json={"name": "Первая", "game_code": "cs2"})
    assert first.status_code == 201
    duplicate = signed_in_team.post("/api/v1/teams", json={"name": "Вторая", "game_code": "cs2"})

    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "membership_conflict"
    assert signed_in_team.get(f"/api/v1/teams/{first.json()['id']}").json() == first.json()


@pytest.mark.parametrize("token", [None, "A" * 43])
def test_create_requires_csrf_of_current_session(
    signed_in_team: Client,
    identity_client: Client,
    token: str | None,
) -> None:
    del signed_in_team.headers["X-CSRF-Token"]
    headers = {} if token is None else {"X-CSRF-Token": token}
    response = signed_in_team.post(
        "/api/v1/teams", json={"name": "Защищённая", "game_code": "cs2"}, headers=headers
    )

    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"
    session = identity_client.get("/api/v1/auth/session")
    assert session.status_code == 200
    allowed = signed_in_team.post(
        "/api/v1/teams",
        json={"name": "Разрешённая", "game_code": "cs2"},
        headers={"X-CSRF-Token": session.json()["csrf_token"]},
    )
    assert allowed.status_code == 201


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:80030"},
        {"Origin": "http://127.0.0.1:8003@evil.example"},
        {"Origin": "https://evil.example", "Referer": "http://127.0.0.1:8003/docs"},
    ],
)
def test_foreign_page_cannot_create_team(signed_in_team: Client, headers: dict[str, str]) -> None:
    del signed_in_team.headers["Origin"]
    response = signed_in_team.post(
        "/api/v1/teams", json={"name": "Чужой запрос", "game_code": "cs2"}, headers=headers
    )

    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"
    allowed = signed_in_team.post(
        "/api/v1/teams", json={"name": "Своя страница", "game_code": "cs2"}, headers=TEAM_HEADERS
    )
    assert allowed.status_code == 201


def test_creator_becomes_captain_and_first_member(
    identity_client: Client,
    stack: ComposeStack,
) -> None:
    player, csrf_token = login_player(identity_client)
    with Client(
        base_url=stack.base_url("team"),
        cookies=identity_client.cookies,
        headers={**TEAM_HEADERS, "X-CSRF-Token": csrf_token},
        timeout=10,
        trust_env=False,
    ) as team:
        response = team.post(
            "/api/v1/teams", json={"name": "  Пять мидеров  ", "game_code": "dota2"}
        )

        assert response.status_code == 201
        created = response.json()
        assert UUID(created["id"]).version == 4
        assert created["name"] == "Пять мидеров"
        assert created["game_code"] == "dota2"
        assert created["captain_id"] == player["id"]
        assert created["member_ids"] == [player["id"]]
        assert "csrf_token" not in created


@pytest.mark.parametrize("cookie", [None, "malformed", "A" * 43])
def test_no_active_session_cannot_create_team(stack: ComposeStack, cookie: str | None) -> None:
    with Client(
        base_url=stack.base_url("team"),
        cookies={} if cookie is None else {"opentournament_session": cookie},
        headers={**TEAM_HEADERS, "X-CSRF-Token": "B" * 43, "X-User-ID": str(uuid4())},
        timeout=10,
        trust_env=False,
    ) as visitor:
        response = visitor.post(
            "/api/v1/teams", json={"name": "Подмена личности", "game_code": "cs2"}
        )
    assert response.status_code == 401
    assert response.json()["code"] == "session_invalid"
    assert "set-cookie" not in response.headers


def test_logout_is_seen_by_next_team_request(
    signed_in_team: Client, identity_client: Client
) -> None:
    csrf = identity_client.get("/api/v1/auth/session").json()["csrf_token"]
    assert (
        identity_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code
        == 204
    )
    response = signed_in_team.post(
        "/api/v1/teams", json={"name": "После выхода", "game_code": "cs2"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == "session_invalid"


def test_one_player_can_create_teams_for_different_games(signed_in_team: Client) -> None:
    ids = set()
    for code in ("cs2", "dota2", "valorant"):
        response = signed_in_team.post(
            "/api/v1/teams", json={"name": "Одна игра — одна команда", "game_code": code}
        )
        assert response.status_code == 201
        ids.add(response.json()["id"])
    assert len(ids) == 3


def test_other_player_can_create_team_with_same_game_and_name(
    signed_in_team: Client, stack: ComposeStack
) -> None:
    original = signed_in_team.post("/api/v1/teams", json={"name": "Seven", "game_code": "cs2"})
    assert original.status_code == 201
    with Client(
        base_url=stack.base_url("identity"), headers=IDENTITY_HEADERS, timeout=10, trust_env=False
    ) as account:
        player, csrf = login_player(account)
        with Client(
            base_url=str(signed_in_team.base_url),
            cookies=account.cookies,
            headers={**TEAM_HEADERS, "X-CSRF-Token": csrf},
            timeout=10,
            trust_env=False,
        ) as other:
            response = other.post("/api/v1/teams", json={"name": "Seven", "game_code": "cs2"})
    assert response.status_code == 201
    assert response.json()["captain_id"] == player["id"]
    assert response.json()["member_ids"] == [player["id"]]
    assert response.json()["captain_id"] != original.json()["captain_id"]


def test_concurrent_creations_allow_only_one_membership(signed_in_team: Client) -> None:
    barrier = Barrier(2)

    def create(name: str) -> Response:
        with Client(
            base_url=str(signed_in_team.base_url),
            cookies=signed_in_team.cookies,
            headers=signed_in_team.headers,
            timeout=10,
            trust_env=False,
        ) as attempt:
            barrier.wait(timeout=10)
            return attempt.post("/api/v1/teams", json={"name": name, "game_code": "cs2"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(create, ["Первая попытка", "Вторая попытка"]))
    assert sorted(response.status_code for response in responses) == [201, 409]
    winner = next(response.json() for response in responses if response.status_code == 201)
    assert signed_in_team.get(f"/api/v1/teams/{winner['id']}").json() == winner
    loser = next(response.json() for response in responses if response.status_code == 409)
    assert loser["code"] == "membership_conflict"


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "   "},
        {"name": "a" * 81},
        {"game_code": "CS2"},
        {"game_code": "../cs2"},
        {"game_code": ""},
    ],
)
def test_invalid_fields_do_not_create_team(signed_in_team: Client, changes: dict[str, str]) -> None:
    payload = {"name": "Имя", "game_code": "cs2", **changes}
    response = signed_in_team.post("/api/v1/teams", json=payload)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert (
        signed_in_team.post(
            "/api/v1/teams", json={"name": "Корректная", "game_code": "cs2"}
        ).status_code
        == 201
    )


def test_unknown_game_is_not_found(signed_in_team: Client) -> None:
    response = signed_in_team.post(
        "/api/v1/teams", json={"name": "Неизвестная игра", "game_code": "unknown"}
    )
    assert response.status_code == 404
    assert response.json()["code"] == "game_not_found"


def test_unknown_team_is_not_found_and_invalid_uuid_is_rejected(signed_in_team: Client) -> None:
    missing = signed_in_team.get(f"/api/v1/teams/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["code"] == "team_not_found"
    invalid = signed_in_team.get("/api/v1/teams/not-a-uuid")
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "validation_error"


def test_team_accepts_matching_referer_without_origin(signed_in_team: Client) -> None:
    del signed_in_team.headers["Origin"]
    response = signed_in_team.post(
        "/api/v1/teams",
        json={"name": "Referer", "game_code": "cs2"},
        headers={"Referer": "http://127.0.0.1:8003/docs"},
    )
    assert response.status_code == 201


@pytest.mark.parametrize("key", [None, "0" * 64])
def test_browser_session_does_not_authorize_internal_api(
    identity_client: Client, key: str | None
) -> None:
    login_player(identity_client)
    secret = identity_client.cookies.get("opentournament_session")
    response = identity_client.post(
        "/internal/v1/sessions/introspect",
        json={"session_token": secret},
        headers={} if key is None else {"X-Service-Token": key},
    )
    assert response.status_code == 403
    assert "csrf_token" not in response.json()
    assert response.headers["cache-control"] == "no-store"
    assert (
        "/internal/v1/sessions/introspect"
        not in identity_client.get("/openapi.json").json()["paths"]
    )


@pytest.mark.parametrize("service", ["identity", "tournament"])
@pytest.mark.parametrize("mode", ["stop", "pause"])
def test_dependency_failure_is_503_and_public_card_remains_available(
    signed_in_team: Client,
    stack: ComposeStack,
    service: str,
    mode: str,
) -> None:
    created = signed_in_team.post("/api/v1/teams", json={"name": "Карточка", "game_code": "cs2"})
    assert created.status_code == 201
    stack.run(mode, service)
    try:
        started = time.monotonic()
        unavailable = signed_in_team.post(
            "/api/v1/teams", json={"name": "После восстановления", "game_code": "dota2"}
        )
        assert unavailable.status_code == 503
        assert unavailable.json()["code"] == "dependency_unavailable"
        assert time.monotonic() - started < 8
        assert "set-cookie" not in unavailable.headers
        assert signed_in_team.get(f"/api/v1/teams/{created.json()['id']}").json() == created.json()
        assert signed_in_team.get("/health/ready").status_code == 200
    finally:
        stack.run("unpause" if mode == "pause" else "start", service)
        with Client(base_url=stack.base_url(service), timeout=10, trust_env=False) as restored:
            stack.wait_for_ok(restored, "/health/ready")
    assert (
        signed_in_team.post(
            "/api/v1/teams", json={"name": "После восстановления", "game_code": "dota2"}
        ).status_code
        == 201
    )


def test_team_and_membership_survive_restart(signed_in_team: Client, stack: ComposeStack) -> None:
    created = signed_in_team.post("/api/v1/teams", json={"name": "Перезапуск", "game_code": "cs2"})
    assert created.status_code == 201
    stack.run("restart", "postgres", "team")
    with Client(
        base_url=stack.base_url("team"),
        cookies=signed_in_team.cookies,
        headers=signed_in_team.headers,
        timeout=10,
        trust_env=False,
    ) as restored:
        stack.wait_for_ok(restored, "/health/ready")
        assert restored.get(f"/api/v1/teams/{created.json()['id']}").json() == created.json()
        duplicate = restored.post("/api/v1/teams", json={"name": "Не дубликат", "game_code": "cs2"})
        assert duplicate.status_code == 409


def test_unprepared_team_database_is_503_until_migrated() -> None:
    with compose_project() as stack:
        stack.run("up", "--detach", "--wait", "postgres")
        stack.run("run", "--rm", "team-db-init")
        stack.run("up", "--build", "--detach", "--no-deps", "team")
        with Client(base_url=stack.base_url("team"), timeout=10, trust_env=False) as client:
            stack.wait_for_ok(client, "/health/live")
            for path in ("/health/ready", f"/api/v1/teams/{uuid4()}"):
                response = client.get(path)
                assert response.status_code == 503
                assert response.json()["code"] == "database_unavailable"
            stack.run("run", "--rm", "team-migrate")
            stack.wait_for_ok(client, "/health/ready")
            assert client.get(f"/api/v1/teams/{uuid4()}").status_code == 404


def test_wrong_catalog_address_is_dependency_error_not_unknown_game() -> None:
    # An actual different service answers 404: it is not the catalogue's game_not_found.
    with compose_project(settings={"CATALOG_URL": "http://identity:8000"}) as stack:
        stack.run("up", "--build", "--detach", "--wait", "--wait-timeout", "90")
        with Client(
            base_url=stack.base_url("identity"),
            headers=IDENTITY_HEADERS,
            timeout=10,
            trust_env=False,
        ) as identity:
            _, csrf = login_player(identity)
            with Client(
                base_url=stack.base_url("team"),
                cookies=identity.cookies,
                headers={**TEAM_HEADERS, "X-CSRF-Token": csrf},
                timeout=10,
                trust_env=False,
            ) as client:
                response = client.post(
                    "/api/v1/teams", json={"name": "Ошибка конфигурации", "game_code": "cs2"}
                )
        assert response.status_code == 503
        assert response.json()["code"] == "dependency_unavailable"
