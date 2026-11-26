from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from time import monotonic, sleep
from typing import Any

from conftest import ComposeStack
from httpx2 import Client
from test_match_notifications import REPLAY_READY
from test_team_invitations import create_team, decision_url, player, send
from test_tournament_entries import published_tournament


@contextmanager
def started_tournament(
    stack: ComposeStack,
) -> Iterator[tuple[Client, Client, str, dict[str, list[Client]]]]:
    with ExitStack() as users:
        owner, _, _ = users.enter_context(player(stack, "Organiser"))
        outsider, _, _ = users.enter_context(player(stack, "Spectator"))
        tournament = published_tournament(
            owner,
            name="Score correction QA",
            team_capacity=4,
            bracket_format="single_elimination",
            match_best_of=3,
            final_best_of=5,
        )
        public = f"/api/v1/tournaments/{tournament}"
        host = f"/api/v1/me/tournaments/{tournament}"
        teams: dict[str, list[Client]] = {}
        for index in range(4):
            captain, _, _ = users.enter_context(player(stack, f"Captain {index}"))
            team = create_team(captain)
            teams[team] = [captain]
            for number in range(4):
                member, nickname, _ = users.enter_context(player(stack, f"Player {index} {number}"))
                invitation = send(captain, team, nickname)
                joined = member.post(decision_url(invitation), json={"decision": "accept"})
                assert joined.status_code == 200
                teams[team].append(member)
            entry = captain.post(f"{public}/entries", json={"team_id": team})
            assert entry.status_code == 201
            accepted = owner.post(
                f"{public}/entries/{entry.json()['id']}/decision", json={"decision": "accept"}
            )
            assert accepted.status_code == 200
        assert owner.post(f"{host}/close-registration", json={}).status_code == 200
        assert owner.post(f"{host}/start", json={}).status_code == 200
        yield owner, outsider, tournament, teams


def corrections(client: Client, expected: int) -> list[dict[str, Any]]:
    deadline = monotonic() + 20
    while monotonic() < deadline:
        response = client.get("/api/v1/notifications")
        assert response.status_code == 200
        items = [item for item in response.json()["items"] if item.get("match_correction")]
        if len(items) >= expected:
            return items
        sleep(0.25)
    raise AssertionError(f"Expected {expected} corrections, received {len(items)}")


def test_all_match_players_receive_each_correction_once(stack: ComposeStack) -> None:
    with started_tournament(stack) as (owner, outsider, tournament, teams):
        host = f"/api/v1/me/tournaments/{tournament}"
        matches = owner.get(f"/api/v1/tournaments/{tournament}/bracket").json()["matches"]
        match = next(item for item in matches if item["id"] == "U1.1")
        left, right = (slot["team_id"] for slot in match["slots"])
        affected = {left, right}
        score = {"left_score": 2, "right_score": 0, "expected_version": 0}
        original = owner.put(f"{host}/matches/U1.1/result", json=score)
        assert original.status_code == 200
        path = f"{host}/matches/U1.1/corrections"
        edit = {
            "left_score": 2,
            "right_score": 1,
            "expected_version": 1,
            "reason": "Corrected map score",
        }
        first = owner.post(path, json=edit)
        assert first.status_code == 200
        assert owner.post(path, json=edit).json() == first.json()
        first_id = None
        for team, members in teams.items():
            for member in members:
                items = corrections(member, 1 if team in affected else 0)
                assert len(items) == (1 if team in affected else 0)
                if team in affected:
                    assert items[0]["tournament_id"] == tournament
                    assert items[0]["tournament_name"] == "Score correction QA"
                    assert items[0]["match_correction"] == {
                        "match_id": "U1.1",
                        "best_of": 3,
                        "left_team_id": left,
                        "left_team_name": "Night Shift",
                        "right_team_id": right,
                        "right_team_name": "Night Shift",
                        "previous_result": original.json(),
                        "result": first.json(),
                    }
                    first_id = items[0]["id"]
        assert first_id is not None
        assert corrections(owner, 0) == []
        assert corrections(outsider, 0) == []
        second_edit = {
            "left_score": 0,
            "right_score": 2,
            "expected_version": 2,
            "reason": "Winner corrected",
        }
        second = owner.post(path, json=second_edit)
        assert second.status_code == 200
        assert owner.post(path, json=second_edit).json() == second.json()
        captain = teams[left][0]
        items = corrections(captain, 2)
        assert len(items) == 2
        assert items[0]["id"] != first_id
        assert items[0]["match_correction"]["previous_result"] == first.json()
        assert items[0]["match_correction"]["result"] == second.json()
        assert items[1]["match_correction"]["previous_result"] == original.json()
        assert items[1]["match_correction"]["result"] == first.json()
        mark_read = f"/api/v1/notifications/{first_id}/read"
        assert outsider.put(mark_read, json={}).status_code == 404
        assert captain.put(mark_read, json={}).status_code == 204
        assert captain.put(mark_read, json={}).status_code == 204
        assert corrections(captain, 2)[1]["read_at"] is not None
        assert corrections(teams[left][1], 2)[1]["read_at"] is None
        assert owner.post(path, json=edit).status_code == 409
        assert len(corrections(captain, 2)) == 2
        for team, members in teams.items():
            if team not in affected:
                for member in members:
                    assert corrections(member, 0) == []


def test_correction_delivery_recovers_and_rejects_invalid_changes(stack: ComposeStack) -> None:
    with started_tournament(stack) as (owner, outsider, tournament, teams):
        host = f"/api/v1/me/tournaments/{tournament}"
        public = f"/api/v1/tournaments/{tournament}"
        matches = owner.get(f"{public}/bracket").json()["matches"]
        match = next(item for item in matches if item["id"] == "U1.1")
        affected = {slot["team_id"] for slot in match["slots"]}
        score = {"left_score": 2, "right_score": 0, "expected_version": 0}
        for identifier in ("U1.1", "U1.2"):
            assert owner.put(f"{host}/matches/{identifier}/result", json=score).status_code == 200
        path = f"{host}/matches/U1.1/corrections"
        edit = {
            "left_score": 0,
            "right_score": 2,
            "expected_version": 1,
            "reason": "Winner corrected during outage",
        }
        stack.run("stop", "rabbitmq")
        try:
            corrected = owner.post(path, json=edit)
            assert corrected.status_code == 200
            assert owner.post(path, json=edit).json() == corrected.json()
            for members in teams.values():
                assert corrections(members[0], 0) == []
            stack.run("restart", "match")
            stack.run("pause", "notification")
            try:
                stack.run("up", "--detach", "--wait", "rabbitmq")
                replay = REPLAY_READY.replace("match.ready", "match.corrected")
                stack.run("exec", "-T", "match", "python", "-c", replay, tournament)
            finally:
                stack.run("unpause", "notification")
        finally:
            stack.run("start", "rabbitmq")
        for team, members in teams.items():
            items = corrections(members[0], 1 if team in affected else 0)
            assert len(items) == (1 if team in affected else 0)
            if team in affected:
                assert items[0]["match_correction"]["result"] == corrected.json()

        assert outsider.post(path, json={**edit, "expected_version": 2}).status_code == 404
        unchanged = owner.post(path, json={**edit, "expected_version": 2})
        assert unchanged.status_code == 422
        stale = owner.post(path, json={**edit, "left_score": 2, "right_score": 1})
        assert stale.status_code == 409
        final = {"left_score": 3, "right_score": 0, "expected_version": 0}
        assert owner.put(f"{host}/matches/U2.1/result", json=final).status_code == 200
        late = owner.post(
            path, json={**edit, "left_score": 2, "right_score": 1, "expected_version": 2}
        )
        assert late.status_code == 409
        assert late.json()["code"] == "tournament_completed"
        for team, members in teams.items():
            assert len(corrections(members[0], 1 if team in affected else 0)) == (
                1 if team in affected else 0
            )
        assert corrections(owner, 0) == []
        assert corrections(outsider, 0) == []
