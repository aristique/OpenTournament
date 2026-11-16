from uuid import uuid4

import pytest
from conftest import IDENTITY_HEADERS, TEAM_HEADERS, ComposeStack
from httpx2 import Client

PASSWORD = "Web prototype passphrase 7"
WEB_HEADERS = {"Origin": "http://127.0.0.1:8080", "X-CSRF-Protection": "1"}


@pytest.mark.parametrize("web_origin", ["http://127.0.0.1:8080", "http://localhost:8080"])
def test_web_register_login_create_refresh_and_logout(stack: ComposeStack, web_origin: str) -> None:
    with Client(
        base_url=stack.base_url("web"),
        headers={**WEB_HEADERS, "Origin": web_origin},
        timeout=12,
        trust_env=False,
    ) as browser:
        login = f"site_{uuid4().hex[:12]}@example.com"
        registered = browser.post(
            "/api/v1/auth/register",
            json={"email": login, "display_name": "Капитан", "password": PASSWORD},
        )
        assert registered.status_code == 201
        logged = browser.post("/api/v1/auth/login", json={"email": login, "password": PASSWORD})
        assert logged.status_code == 200
        csrf = logged.json()["csrf_token"]
        assert browser.get("/api/v1/games").status_code == 200
        created = browser.post(
            "/api/v1/teams",
            json={"name": "Через сайт", "game_code": "dota2"},
            headers={"X-CSRF-Token": csrf},
        )
        assert created.status_code == 201
        assert login not in created.text
        with Client(
            base_url=str(browser.base_url), cookies=browser.cookies, timeout=12, trust_env=False
        ) as refreshed:
            assert refreshed.get("/api/v1/auth/session").json() == logged.json()
            assert refreshed.get("/api/v1/me/teams").json() == [created.json()]
            assert refreshed.get(f"/api/v1/teams/{created.json()['id']}").json() == created.json()
        assert (
            browser.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 204
        )
        assert browser.get("/api/v1/me/teams").status_code == 401


def test_site_and_local_assets_are_available(stack: ComposeStack) -> None:
    with Client(base_url=stack.base_url("web"), timeout=10, trust_env=False) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "text/html" in page.headers["content-type"]
        assert "OpenTournament" in page.text
        for asset in (
            "/assets/app.js",
            "/assets/styles.css",
            "/assets/games/cs2-cover.jpg",
            "/assets/games/cs2-logo.png",
            "/assets/games/dota2-cover.jpg",
            "/assets/games/dota2-logo.png",
            "/assets/games/valorant-cover.png",
            "/assets/games/valorant-logo.svg",
        ):
            assert client.get(asset).status_code == 200


def test_web_serves_direct_page_routes_and_blocks_private_routes(stack: ComposeStack) -> None:
    with Client(base_url=stack.base_url("web"), timeout=12, trust_env=False) as client:
        for path in ("/games", "/friends", f"/teams/{uuid4()}"):
            page = client.get(path)
            assert page.status_code == 200
            assert "text/html" in page.headers["content-type"]
            assert "script-src 'self'" in page.headers["content-security-policy"]
            assert page.headers["x-content-type-options"] == "nosniff"
        for path in (
            "/internal/v1/sessions/introspect",
            "/.env",
            "/compose.yaml",
            "/api/v1/unknown",
        ):
            assert client.get(path).status_code == 404


def test_my_teams_requires_session_and_is_not_cached(stack: ComposeStack) -> None:
    with Client(base_url=stack.base_url("web"), timeout=12, trust_env=False) as client:
        response = client.get("/api/v1/me/teams", headers={"X-User-ID": str(uuid4())})
        assert response.status_code == 401
        assert response.json()["code"] == "session_invalid"
        assert "no-store" in response.headers["cache-control"]


def test_gateway_preserves_origin_and_csrf_checks(stack: ComposeStack) -> None:
    with Client(
        base_url=stack.base_url("web"), headers=WEB_HEADERS, timeout=12, trust_env=False
    ) as client:
        for source in ("http://localhost:8081", "https://evil.example", "null"):
            rejected = client.post("/api/v1/auth/login", json={}, headers={"Origin": source})
            assert rejected.status_code == 403
            assert rejected.json()["code"] == "csrf_failed"
        session = sign_in(client)
        payload = {"name": "Защищённый состав", "game_code": "cs2"}
        assert client.post("/api/v1/teams", json=payload).status_code == 403
        foreign = client.post(
            "/api/v1/teams",
            json=payload,
            headers={"Origin": "https://evil.example", "X-CSRF-Token": str(session["csrf_token"])},
        )
        assert foreign.status_code == 403
        assert (
            client.post(
                "/api/v1/teams", json=payload, headers={"X-CSRF-Token": str(session["csrf_token"])}
            ).status_code
            == 201
        )


def test_gateway_dependency_error_is_json_and_static_page_remains(stack: ComposeStack) -> None:
    with Client(
        base_url=stack.base_url("web"), headers=WEB_HEADERS, timeout=12, trust_env=False
    ) as client:
        sign_in(client)
        stack.run("stop", "--timeout", "5", "identity")
        try:
            response = client.get("/api/v1/auth/session")
            assert response.status_code == 503
            assert set(response.json()) == {"code", "message", "details", "request_id"}
            assert "no-store" in response.headers["cache-control"]
            assert client.get("/api/v1/me/teams").status_code == 503
            assert client.get("/").status_code == 200
        finally:
            stack.run("start", "identity")
            stack.wait_for_ok(client, "/api/v1/auth/session")


def test_web_finds_recreated_team_service_without_restart(stack: ComposeStack) -> None:
    with Client(
        base_url=stack.base_url("web"), headers=WEB_HEADERS, timeout=12, trust_env=False
    ) as client:
        session = sign_in(client)
        created = client.post(
            "/api/v1/teams",
            json={"name": "После обновления", "game_code": "cs2"},
            headers={"X-CSRF-Token": str(session["csrf_token"])},
        )
        assert created.status_code == 201
        stack.run("up", "--detach", "--no-deps", "--force-recreate", "team")
        path = f"/api/v1/teams/{created.json()['id']}"
        stack.wait_for_ok(client, path)
        assert client.get(path).json() == created.json()
        assert client.get("/api/v1/me/teams").json() == [created.json()]


def sign_in(client: Client) -> dict[str, object]:
    login = f"web_{uuid4().hex[:12]}@example.com"
    assert (
        client.post(
            "/api/v1/auth/register",
            json={"email": login, "display_name": "Ника", "password": PASSWORD},
        ).status_code
        == 201
    )
    response = client.post("/api/v1/auth/login", json={"email": login, "password": PASSWORD})
    assert response.status_code == 200
    return dict(response.json())


def test_own_teams_are_restored_from_server_and_exclude_other_player(
    identity_client: Client,
    stack: ComposeStack,
) -> None:
    session = sign_in(identity_client)
    with Client(
        base_url=stack.base_url("team"),
        cookies=identity_client.cookies,
        headers={**TEAM_HEADERS, "X-CSRF-Token": str(session["csrf_token"])},
        timeout=10,
        trust_env=False,
    ) as player:
        created = player.post("/api/v1/teams", json={"name": "Своя команда", "game_code": "cs2"})
        assert created.status_code == 201
        with Client(
            base_url=stack.base_url("identity"),
            headers=IDENTITY_HEADERS,
            timeout=10,
            trust_env=False,
        ) as other_identity:
            other = sign_in(other_identity)
            with Client(
                base_url=stack.base_url("team"),
                cookies=other_identity.cookies,
                headers={**TEAM_HEADERS, "X-CSRF-Token": str(other["csrf_token"])},
                timeout=10,
                trust_env=False,
            ) as other_player:
                foreign = other_player.post(
                    "/api/v1/teams", json={"name": "Чужая команда", "game_code": "cs2"}
                )
                assert foreign.status_code == 201
        with Client(
            base_url=str(player.base_url), cookies=player.cookies, timeout=10, trust_env=False
        ) as refreshed:
            response = refreshed.get("/api/v1/me/teams")
        assert response.status_code == 200
        assert response.json() == [created.json()]
