from contextlib import ExitStack
from time import monotonic, sleep
from typing import Any

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import player
from test_tournament_entries import full_team, published_tournament


def test_organiser_scores_series_and_lower_winner_triggers_reset(stack: ComposeStack) -> None:
    with ExitStack() as users:
        owner, _, owner_id = users.enter_context(player(stack, "Organiser"))
        tournament = published_tournament(
            owner,
            team_capacity=4,
            bracket_format="double_elimination",
            match_best_of=3,
            final_best_of=5,
        )
        public = f"/api/v1/tournaments/{tournament}"
        host = f"/api/v1/me/tournaments/{tournament}"

        def result(match: str) -> str:
            return f"{host}/matches/{match}/result"

        expected = {"left_score": 2, "right_score": 1, "expected_version": 0}
        assert owner.put(result("U1.1"), json=expected).status_code == 409
        for index in range(4):
            captain, _, _ = users.enter_context(player(stack, f"Captain {index}"))
            team = full_team(stack, users, captain)
            submitted = captain.post(f"{public}/entries", json={"team_id": team})
            assert submitted.status_code == 201
            assert (
                owner.post(
                    f"{public}/entries/{submitted.json()['id']}/decision",
                    json={"decision": "accept"},
                ).status_code
                == 200
            )
        assert owner.post(f"{host}/close-registration", json={}).status_code == 200
        assert owner.post(f"{host}/start", json={}).status_code == 200
        assert captain.put(result("U1.1"), json=expected).status_code == 404
        assert owner.put(result("U2.1"), json=expected).status_code == 409
        assert owner.put(result("U1.1"), json={**expected, "left_score": 1}).status_code == 422
        assert (
            owner.put(result("U1.1"), json=expected, headers={"X-CSRF-Token": ""}).status_code
            == 403
        )
        first = owner.put(result("U1.1"), json=expected)
        assert first.status_code == 200
        assert owner.put(result("U1.1"), json=expected).json() == first.json()
        assert owner.put(result("U1.1"), json={**expected, "right_score": 0}).status_code == 409

        def bracket() -> dict[str, Any]:
            return dict(owner.get(f"{public}/bracket").json())

        initial = {match["id"]: match for match in bracket()["matches"]}
        assert initial["U1.1"]["result"]["left_score"] == 2
        assert initial["U2.1"]["slots"][0]["team_id"] == initial["U1.1"]["result"]["winner_id"]
        assert initial["L1.1"]["slots"][0]["team_id"] == initial["U1.1"]["slots"][1]["team_id"]
        correction = f"{host}/matches/U1.1/corrections"
        edit = {"left_score": 1, "right_score": 2, "expected_version": 1, "reason": "Уточнён счёт"}
        assert captain.post(correction, json=edit).status_code == 404
        assert owner.post(correction, json={**edit, "reason": " "}).status_code == 422
        corrected = owner.post(correction, json=edit)
        assert corrected.status_code == 200
        assert corrected.json()["version"] == 2
        assert owner.post(correction, json=edit).json() == corrected.json()
        projected = {match["id"]: match for match in bracket()["matches"]}
        assert projected["U1.1"]["history"] == [first.json()]
        assert projected["U2.1"]["slots"][0]["team_id"] == initial["U1.1"]["slots"][1]["team_id"]
        assert projected["L1.1"]["slots"][0]["team_id"] == initial["U1.1"]["slots"][0]["team_id"]
        for match_id in ("U1.2", "U2.1", "L1.1", "L2.1"):
            assert owner.put(result(match_id), json=expected).status_code == 200
        blocked = owner.post(correction, json={**edit, "left_score": 0, "expected_version": 2})
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "dependent_match_played"
        grand = {"left_score": 2, "right_score": 3, "expected_version": 0}
        assert owner.put(result("GF"), json={**grand, "right_score": 2}).status_code == 422
        assert owner.put(result("GF"), json=grand).status_code == 200
        view = bracket()
        assert view["champion_id"] is None
        assert view["matches"][-1]["status"] == "ready"
        # Simulate tournament going down after authorising the final result.
        stack.run("pause", "tournament")
        try:
            with Client(base_url=stack.base_url("match"), trust_env=False, timeout=7) as match:
                final = match.post(
                    f"/internal/v1/tournaments/{tournament}/matches/GF-R/result",
                    headers={"X-Service-Token": stack.environment["TOURNAMENT_MATCH_TOKEN"]},
                    json={**grand, "recorded_by": owner_id},
                )
                assert final.status_code == 200
            view = bracket()
            assert view["champion_id"] == final.json()["winner_id"]
            stack.run("restart", "match")
            with Client(base_url=stack.base_url("match"), trust_env=False, timeout=7) as match:
                stack.wait_for_ok(match, "/health/ready")
        finally:
            stack.run("unpause", "tournament")
        deadline = monotonic() + 12
        while monotonic() < deadline:
            catalog = owner.get("/api/v1/tournaments").json()
            if any(item["id"] == tournament and item["status"] == "completed" for item in catalog):
                break
            sleep(0.25)
        else:
            raise AssertionError("The catalog did not receive the tournament result")
        assert owner.get(public).json()["status"] == "completed"
        assert owner.put(result("GF-R"), json=grand).json() == final.json()
        assert (
            owner.post(correction, json={**edit, "left_score": 0, "expected_version": 2}).json()[
                "code"
            ]
            == "tournament_completed"
        )
