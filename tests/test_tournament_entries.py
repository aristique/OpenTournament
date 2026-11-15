import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from threading import Barrier

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import create_team, decision_url, player, send
from test_tournament_publication import tournament_settings


def published_tournament(owner: Client, **settings: str | int) -> str:
    draft = owner.post("/api/v1/tournaments", json={**tournament_settings(), **settings})
    assert draft.status_code == 201
    identifier = str(draft.json()["id"])
    publication = owner.post(f"/api/v1/me/tournaments/{identifier}/publish", json={})
    assert publication.status_code == 200
    return identifier


def full_team(stack: ComposeStack, players: ExitStack, captain: Client) -> str:
    team = create_team(captain)
    for index in range(4):
        member, nickname, _ = players.enter_context(player(stack, f"Player {index}"))
        invitation = send(captain, team, nickname)
        assert member.post(decision_url(invitation), json={"decision": "accept"}).status_code == 200
    return team


def test_captain_applies_and_organiser_confirms_full_roster(stack: ComposeStack) -> None:
    with ExitStack() as players:
        owner, _, _ = players.enter_context(player(stack, "Organiser"))
        captain, _, captain_id = players.enter_context(player(stack, "Captain"))
        tournament = published_tournament(owner, team_capacity=4)
        team = full_team(stack, players, captain)
        path = f"/api/v1/tournaments/{tournament}/entries"
        submitted = captain.post(path, json={"team_id": team})
        assert submitted.status_code == 201
        entry = submitted.json()
        assert entry["status"] == "pending"
        assert captain.get(f"{path}/mine").json() == [entry]
        assert captain.get(f"{path}/manage").status_code == 403
        assert owner.get(f"{path}/manage").json() == [entry]
        assert owner.get(path).json() == {"capacity": 4, "accepted_teams": []}
        accepted = owner.post(f"{path}/{entry['id']}/decision", json={"decision": "accept"})
        assert accepted.status_code == 200
        result = accepted.json()
        assert result["status"] == "accepted"
        snapshot = result["roster_snapshot"]
        assert len({member["id"] for member in snapshot["players"]}) == 5
        assert {member["id"] for member in snapshot["players"]} == set(
            owner.get(f"/api/v1/teams/{team}").json()["member_ids"]
        )
        assert captain_id in {member["id"] for member in snapshot["players"]}
        assert snapshot["version"]
        assert "email" not in str(snapshot)
        assert owner.get(path).json() == {
            "capacity": 4,
            "accepted_teams": [{"team_id": team, "team_name": "Night Shift"}],
        }


def test_reject_with_reason_resubmit_and_release_a_place(stack: ComposeStack) -> None:
    with ExitStack() as players:
        owner, _, _ = players.enter_context(player(stack, "Organiser"))
        captain, _, _ = players.enter_context(player(stack, "Captain"))
        tournament = published_tournament(owner, team_capacity=4)
        team = full_team(stack, players, captain)
        path = f"/api/v1/tournaments/{tournament}/entries"
        first = captain.post(path, json={"team_id": team}).json()
        assert captain.post(path, json={"team_id": team}).json() == first
        decision = f"{path}/{first['id']}/decision"
        assert captain.post(decision, json={"decision": "accept"}).status_code == 403
        assert owner.post(decision, json={"decision": "reject"}).status_code == 422
        rejection = owner.post(
            decision, json={"decision": "reject", "reason": "Несогласованный состав"}
        )
        assert rejection.json()["status"] == "rejected"
        assert captain.get(f"{path}/mine").json()[0]["reason"] == "Несогласованный состав"
        second = captain.post(path, json={"team_id": team}).json()
        assert second["id"] != first["id"]
        decided = f"{path}/{second['id']}/decision"
        accepted = owner.post(decided, json={"decision": "accept"})
        assert accepted.status_code == 200
        assert owner.post(decided, json={"decision": "accept"}).json() == accepted.json()
        revoked = owner.post(decided, json={"decision": "revoke", "reason": "Команда снялась"})
        assert revoked.json()["status"] == "rejected"
        assert revoked.json()["roster_snapshot"] == accepted.json()["roster_snapshot"]
        assert captain.get(path).json()["accepted_teams"] == []
        third = captain.post(path, json={"team_id": team}).json()
        assert (
            owner.post(f"{path}/{third['id']}/decision", json={"decision": "accept"}).status_code
            == 200
        )
        withdrawal = f"{path}/{third['id']}/withdraw"
        assert owner.post(withdrawal, json={}).status_code == 404
        withdrawn = captain.post(withdrawal, json={})
        assert withdrawn.json()["status"] == "withdrawn"
        assert captain.post(withdrawal, json={}).json() == withdrawn.json()
        assert captain.get(path).json()["accepted_teams"] == []


def test_ineligible_teams_cannot_apply(stack: ComposeStack) -> None:
    with (
        player(stack, "Organiser") as (owner, _, _),
        player(stack, "Captain") as (captain, _, _),
    ):
        tournament = published_tournament(owner)
        team = create_team(captain)
        path = f"/api/v1/tournaments/{tournament}/entries"
        assert owner.post(path, json={"team_id": team}).status_code == 403
        response = captain.post(path, json={"team_id": team})
        assert response.status_code == 409
        assert response.json()["code"] == "roster_incomplete"
        wrong_game = create_team(captain, "dota2")
        response = captain.post(path, json={"team_id": wrong_game})
        assert response.status_code == 409
        assert response.json()["code"] == "team_game_mismatch"
        assert owner.get(f"{path}/manage").json() == []


def test_deadline_blocks_decision_and_withdrawal(stack: ComposeStack) -> None:
    with ExitStack() as players:
        owner, _, _ = players.enter_context(player(stack, "Organiser"))
        captain, _, _ = players.enter_context(player(stack, "Captain"))
        team = full_team(stack, players, captain)
        deadline = datetime.now(UTC) + timedelta(seconds=5)
        tournament = published_tournament(owner, registration_deadline=deadline.isoformat())
        path = f"/api/v1/tournaments/{tournament}/entries"
        response = captain.post(path, json={"team_id": team})
        assert response.status_code == 201
        entry = response.json()["id"]
        time.sleep(max(0, (deadline - datetime.now(UTC)).total_seconds()) + 0.05)
        refused = owner.post(f"{path}/{entry}/decision", json={"decision": "accept"})
        assert refused.status_code == 409
        assert refused.json()["code"] == "registration_deadline_passed"
        assert captain.post(f"{path}/{entry}/withdraw", json={}).status_code == 409
        assert owner.get(f"{path}/manage").json()[0]["status"] == "pending"


def test_two_organiser_requests_cannot_take_the_last_place(stack: ComposeStack) -> None:
    with ExitStack() as players:
        owner, _, _ = players.enter_context(player(stack, "Organiser"))
        tournament = published_tournament(owner, team_capacity=4)
        path = f"/api/v1/tournaments/{tournament}/entries"
        close_path = f"/api/v1/me/tournaments/{tournament}/close-registration"
        early = owner.post(close_path, json={})
        assert early.status_code == 409
        assert early.json()["code"] == "registration_not_full"
        contenders = []
        first_entry = None
        first_captain = None
        for index in range(5):
            captain, _, _ = players.enter_context(player(stack, f"Captain {index}"))
            team = full_team(stack, players, captain)
            submitted = captain.post(path, json={"team_id": team})
            assert submitted.status_code == 201
            decision = f"{path}/{submitted.json()['id']}/decision"
            if index < 3:
                assert owner.post(decision, json={"decision": "accept"}).status_code == 200
                if index == 0:
                    first_entry = submitted.json()["id"]
                    first_captain = captain
            else:
                contenders.append(decision)

        gate = Barrier(2, timeout=5)

        def accept(url: str) -> tuple[int, str | None]:
            with Client(
                base_url=owner.base_url,
                cookies=owner.cookies,
                headers=owner.headers,
                timeout=12,
                trust_env=False,
            ) as browser:
                gate.wait()
                response = browser.post(url, json={"decision": "accept"})
                return response.status_code, response.json().get("code")

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(accept, url) for url in contenders]
            assert {result.result(timeout=15) for result in results} == {
                (200, None),
                (409, "tournament_full"),
            }
        assert len(owner.get(path).json()["accepted_teams"]) == 4
        states = [item["status"] for item in owner.get(f"{path}/manage").json()]
        assert states.count("accepted") == 4
        assert states.count("pending") == 1

        assert first_captain is not None and first_entry is not None
        assert first_captain.post(close_path, json={}).status_code == 404
        stack.run("pause", "registration")
        try:
            assert owner.post(close_path, json={}).status_code == 503
            assert (
                owner.get(f"/api/v1/tournaments/{tournament}").json()["status"]
                == "registration_open"
            )
        finally:
            stack.run("unpause", "registration")
        before = owner.get(f"{path}/manage").json()

        # Simulate a committed freeze whose confirmation never reached the tournament service.
        internal = f"/internal/v1/tournaments/{tournament}/close-registration"
        assert owner.post(internal, json={"capacity": 4}).status_code == 404
        with Client(base_url=stack.base_url("registration"), trust_env=False) as service:
            assert service.post(internal, json={"capacity": 4}).status_code == 403
            headers = {"X-Service-Token": stack.environment["TOURNAMENT_REGISTRATION_TOKEN"]}
            frozen = service.post(internal, json={"capacity": 4}, headers=headers)
            assert frozen.status_code == 200
            assert (
                service.post(internal, json={"capacity": 4}, headers=headers).json()
                == frozen.json()
            )
        assert (
            owner.get(f"/api/v1/tournaments/{tournament}").json()["status"] == "registration_open"
        )
        blocked = first_captain.post(f"{path}/{first_entry}/withdraw", json={})
        assert blocked.status_code == 409 and blocked.json()["code"] == "registration_closed"

        closed = owner.post(close_path, json={})
        assert closed.status_code == 200
        assert closed.json()["status"] == "registration_closed"
        assert owner.post(close_path, json={}).json() == closed.json()
        assert (
            owner.post(f"/api/v1/me/tournaments/{tournament}/publish", json={}).json()
            == closed.json()
        )
        assert first_captain.get(f"/api/v1/tournaments/{tournament}").json() == closed.json()
        assert first_captain.get(f"{path}/mine").json()[0]["id"] == first_entry
        blocked = first_captain.post(f"{path}/{first_entry}/withdraw", json={})
        assert blocked.status_code == 409 and blocked.json()["code"] == "registration_closed"
        blocked = owner.post(
            f"{path}/{first_entry}/decision", json={"decision": "revoke", "reason": "test"}
        )
        assert blocked.status_code == 409 and blocked.json()["code"] == "registration_closed"
        assert owner.get(f"{path}/manage").json() == before


def test_if_team_service_is_unavailable_entry_stays_pending(stack: ComposeStack) -> None:
    with ExitStack() as players:
        owner, _, _ = players.enter_context(player(stack, "Organiser"))
        captain, _, _ = players.enter_context(player(stack, "Captain"))
        team = full_team(stack, players, captain)
        tournament = published_tournament(owner)
        path = f"/api/v1/tournaments/{tournament}/entries"
        submitted = captain.post(path, json={"team_id": team})
        assert submitted.status_code == 201
        decision = f"{path}/{submitted.json()['id']}/decision"
        stack.run("pause", "team")
        try:
            response = owner.post(decision, json={"decision": "accept"})
            assert response.status_code == 503
            assert response.json()["code"] == "dependency_unavailable"
            assert owner.get(f"{path}/manage").json()[0]["status"] == "pending"
            assert owner.get(path).json()["accepted_teams"] == []
        finally:
            stack.run("unpause", "team")
        assert owner.post(decision, json={"decision": "accept"}).status_code == 200
