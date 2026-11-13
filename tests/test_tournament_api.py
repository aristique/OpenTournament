import pytest
from httpx2 import Client


def test_live_endpoint_reports_running_tournament_service(client: Client) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "tournament-service"}


def test_games_endpoint_lists_the_three_supported_disciplines(client: Client) -> None:
    response = client.get("/api/v1/games")

    assert response.status_code == 200
    assert response.json() == [
        {"code": "cs2", "name": "Counter-Strike 2", "team_size": 5},
        {"code": "dota2", "name": "Dota 2", "team_size": 5},
        {"code": "valorant", "name": "VALORANT", "team_size": 5},
    ]


@pytest.mark.parametrize(
    ("code", "name"),
    [("cs2", "Counter-Strike 2"), ("dota2", "Dota 2"), ("valorant", "VALORANT")],
)
def test_supported_game_can_be_retrieved_by_code(client: Client, code: str, name: str) -> None:
    response = client.get(f"/api/v1/games/{code}")

    assert response.status_code == 200
    assert response.json() == {"code": code, "name": name, "team_size": 5}


def test_unknown_game_returns_a_clear_not_found_error(client: Client) -> None:
    response = client.get("/api/v1/games/unknown")

    assert response.status_code == 404
    error = response.json()
    assert error["code"] == "game_not_found"
    assert error["message"] == "Игра не найдена."
    assert error["details"] == {"game_code": "unknown"}
    assert isinstance(error["request_id"], str) and error["request_id"]
    assert set(error) == {"code", "message", "details", "request_id"}
