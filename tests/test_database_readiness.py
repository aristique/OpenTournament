import pytest
from conftest import ComposeStack
from httpx2 import Client


def test_ready_endpoint_reports_prepared_database(client: Client) -> None:
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "service": "tournament-service"}


def test_database_outage_keeps_process_alive_and_catalog_recovers(
    client: Client, stack: ComposeStack
) -> None:
    with stack.stopped_database(client):
        assert client.get("/health/live").status_code == 200
        readiness = client.get("/health/ready")
        assert readiness.status_code == 503
        assert readiness.json()["code"] == "database_unavailable"

        catalog = client.get("/api/v1/games")
        assert catalog.status_code == 503
        assert catalog.json()["code"] == "database_unavailable"
        assert catalog.json()["details"] == {}
        assert catalog.json()["request_id"]

    assert client.get("/health/ready").status_code == 200
    restored = client.get("/api/v1/games")
    assert restored.status_code == 200
    assert [game["code"] for game in restored.json()] == ["cs2", "dota2", "valorant"]


@pytest.mark.parametrize("code", ["cs2", "unknown"])
def test_game_lookup_reports_database_outage_instead_of_guessing(
    client: Client, stack: ComposeStack, code: str
) -> None:
    with stack.stopped_database(client):
        response = client.get(f"/api/v1/games/{code}")
        assert response.status_code == 503
        assert response.json()["code"] == "database_unavailable"

    expected_status = 200 if code == "cs2" else 404
    assert client.get(f"/api/v1/games/{code}").status_code == expected_status


def test_migrations_prepare_fresh_database_and_can_be_repeated(
    unprepared_stack: ComposeStack,
) -> None:
    with Client(base_url=unprepared_stack.base_url(), timeout=10, trust_env=False) as client:
        unprepared_stack.wait_for_ok(client, "/health/live")
        assert client.get("/health/ready").status_code == 503
        assert client.get("/api/v1/games").status_code == 503

        unprepared_stack.run("run", "--rm", "--build", "migrate")
        unprepared_stack.wait_for_ok(client, "/health/ready")
        expected = [
            {"code": "cs2", "name": "Counter-Strike 2", "team_size": 5},
            {"code": "dota2", "name": "Dota 2", "team_size": 5},
            {"code": "valorant", "name": "VALORANT", "team_size": 5},
        ]
        assert client.get("/api/v1/games").json() == expected

        unprepared_stack.run("run", "--rm", "migrate")
        response = client.get("/api/v1/games")
        assert response.status_code == 200
        assert response.json() == expected
