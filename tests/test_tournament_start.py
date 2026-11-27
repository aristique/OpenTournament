from contextlib import ExitStack
from uuid import uuid4

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import player
from test_tournament_entries import full_team, published_tournament


def test_launch_uses_frozen_teams_and_keeps_draw_on_retry(stack: ComposeStack) -> None:
    with ExitStack() as users:
        owner, _, _ = users.enter_context(player(stack, "Organiser"))
        tournament = published_tournament(
            owner, team_capacity=4, bracket_format="double_elimination", final_best_of=5
        )
        public = f"/api/v1/tournaments/{tournament}"
        host = f"/api/v1/me/tournaments/{tournament}"
        assert owner.post(f"{host}/start", json={}).status_code == 409
        assert owner.get(f"{public}/bracket").status_code == 404
        teams = set()
        for index in range(4):
            captain, _, _ = users.enter_context(player(stack, f"Captain {index}"))
            team = full_team(stack, users, captain)
            teams.add(team)
            submitted = captain.post(f"{public}/entries", json={"team_id": team})
            assert submitted.status_code == 201
            accepted = owner.post(
                f"{public}/entries/{submitted.json()['id']}/decision", json={"decision": "accept"}
            )
            assert accepted.status_code == 200
        assert owner.post(f"{host}/close-registration", json={}).status_code == 200
        assert captain.post(f"{host}/start", json={}).status_code == 404
        stack.run("pause", "match")
        try:
            assert owner.post(f"{host}/start", json={}).status_code == 503
            assert owner.get(public).json()["status"] == "starting"
            assert owner.post(f"{host}/cancel", json={"reason": "Too late"}).status_code == 409
        finally:
            stack.run("unpause", "match")
        launched = owner.post(f"{host}/start", json={})
        assert launched.status_code == 200
        assert launched.json()["status"] == "in_progress"
        assert owner.post(f"{host}/cancel", json={"reason": "Too late"}).status_code == 409
        draw = owner.get(f"{public}/bracket").json()
        assert {team["team_id"] for team in draw["teams"]} == teams
        assert len(draw["matches"]) == 7
        assert [match["best_of"] for match in draw["matches"][-2:]] == [5, 5]
        assert sum(match["status"] == "ready" for match in draw["matches"]) == 2
        assert owner.post(f"{host}/start", json={}).json() == launched.json()
        assert owner.get(f"{public}/bracket").json() == draw
        assert len(owner.get(f"{public}/entries").json()["accepted_teams"]) == 4


def test_match_service_replays_a_saved_draw_and_rejects_changes(stack: ComposeStack) -> None:
    tournament = uuid4()
    launch_id = str(uuid4())
    path = f"/internal/v1/tournaments/{tournament}/bracket"
    command = {
        "snapshot_id": str(uuid4()),
        "launch_id": launch_id,
        "team_capacity": 32,
        "bracket_format": "double_elimination",
        "match_best_of": 3,
        "final_best_of": 5,
        "teams": [
            {
                "team_id": str(uuid4()),
                "team_name": f"Team {index}",
                "player_ids": [str(uuid4()) for _ in range(5)],
            }
            for index in range(32)
        ],
    }
    headers = {"X-Service-Token": stack.environment["TOURNAMENT_MATCH_TOKEN"]}
    with (
        Client(base_url=stack.base_url("match"), trust_env=False, timeout=7) as service,
        Client(base_url=stack.base_url("web"), trust_env=False, timeout=7) as browser,
    ):
        assert browser.post(path, json=command, headers=headers).status_code == 404
        assert service.post(path, json=command).status_code == 403
        assert service.post(path, json=command, headers=headers).json() == launch_id
        public = f"/api/v1/tournaments/{tournament}/bracket"
        original = browser.get(public).json()
        assert len(original["matches"]) == 63
        assert "player_ids" not in str(original)
        stack.run("restart", "match")
        with Client(base_url=stack.base_url("match"), trust_env=False, timeout=7) as restarted:
            stack.wait_for_ok(restarted, "/health/ready")
            assert restarted.post(path, json=command, headers=headers).json() == launch_id
            changed = restarted.post(path, json={**command, "final_best_of": 1}, headers=headers)
            assert changed.status_code == 409
        assert browser.get(public).json() == original
