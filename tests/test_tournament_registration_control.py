from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from time import sleep

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import player
from test_tournament_entries import full_team, published_tournament
from test_tournament_publication import tournament_settings


def test_cancellation_requires_and_preserves_public_reason(stack: ComposeStack) -> None:
    with player(stack, "Organiser") as (owner, _, _):
        tournament_id = published_tournament(owner)
        host = f"/api/v1/me/tournaments/{tournament_id}"
        public = f"/api/v1/tournaments/{tournament_id}"
        for body in ({}, {"reason": "   "}, {"reason": "x" * 501}, {"reason": "bad\x00reason"}):
            assert owner.post(f"{host}/cancel", json=body).status_code == 422
        assert owner.get(public).json()["status"] == "registration_open"
        command = {"reason": "  Not enough teams  "}
        cancelled = owner.post(f"{host}/cancel", json=command)
        assert cancelled.status_code == 200
        assert cancelled.json()["cancellation_reason"] == "Not enough teams"
        assert owner.post(f"{host}/cancel", json=command).json() == cancelled.json()
        assert owner.post(f"{host}/cancel", json={"reason": "Different reason"}).status_code == 409
        assert owner.get(public).json() == cancelled.json()


def test_expired_registration_accepts_entries_again_after_extension(stack: ComposeStack) -> None:
    with ExitStack() as players:
        owner, _, _ = players.enter_context(player(stack, "Organiser"))
        captain, _, _ = players.enter_context(player(stack, "Captain"))
        team = full_team(stack, players, captain)
        deadline = datetime.now(UTC) + timedelta(seconds=2)
        starts = deadline + timedelta(hours=3)
        tournament_id = published_tournament(
            owner,
            registration_deadline=deadline.isoformat(),
            starts_at=starts.isoformat(),
        )
        while datetime.now(UTC) <= deadline:
            sleep(0.05)
        path = f"/api/v1/tournaments/{tournament_id}/entries"
        expired = captain.post(path, json={"team_id": team})
        assert expired.status_code == 409
        assert expired.json()["code"] == "registration_deadline_passed"
        extended = owner.post(
            f"/api/v1/me/tournaments/{tournament_id}/extend-registration",
            json={
                "registration_deadline": (deadline + timedelta(hours=1)).isoformat(),
                "starts_at": starts.isoformat(),
            },
        )
        assert extended.status_code == 200
        assert captain.post(path, json={"team_id": team}).status_code == 201


def test_cancellation_can_resume_after_registration_service_timeout(stack: ComposeStack) -> None:
    with player(stack, "Organiser") as (owner, _, _):
        tournament_id = published_tournament(owner)
        host = f"/api/v1/me/tournaments/{tournament_id}"
        public = f"/api/v1/tournaments/{tournament_id}"
        stack.run("pause", "registration")
        try:
            uncertain = owner.post(f"{host}/cancel", json={"reason": "Not enough teams"})
            assert uncertain.status_code == 503
            assert owner.get(public).json()["status"] == "cancelling"
            assert owner.post(f"{host}/start", json={}).status_code == 409
            stack.run("restart", "tournament")
            stack.wait_for_ok(owner, public)
            assert owner.get(public).json()["status"] == "cancelling"
        finally:
            stack.run("unpause", "registration")
        resumed = owner.post(f"{host}/cancel", json={"reason": "Not enough teams"})
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "cancelled"
        assert (
            owner.post(f"{host}/cancel", json={"reason": "Not enough teams"}).json()
            == resumed.json()
        )


def test_cancellation_of_closed_registration_preserves_frozen_teams(stack: ComposeStack) -> None:
    with ExitStack() as players:
        owner, _, _ = players.enter_context(player(stack, "Organiser"))
        tournament_id = published_tournament(owner, team_capacity=4)
        public = f"/api/v1/tournaments/{tournament_id}"
        host = f"/api/v1/me/tournaments/{tournament_id}"
        for index in range(4):
            captain, _, _ = players.enter_context(player(stack, f"Captain {index}"))
            team = full_team(stack, players, captain)
            entry = captain.post(f"{public}/entries", json={"team_id": team}).json()
            assert (
                owner.post(
                    f"{public}/entries/{entry['id']}/decision",
                    json={
                        "decision": "accept",
                    },
                ).status_code
                == 200
            )
        closed = owner.post(f"{host}/close-registration", json={})
        assert closed.status_code == 200
        accepted = owner.get(f"{public}/entries").json()
        assert len(accepted["accepted_teams"]) == 4
        cancelled = owner.post(f"{host}/cancel", json={"reason": "Organiser unavailable"})
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        assert owner.get(f"{public}/entries").json() == accepted
        assert owner.post(f"{host}/start", json={}).status_code == 409
        assert owner.get(f"{public}/bracket").status_code == 404


def test_registration_controls_require_session_csrf_and_published_tournament(
    stack: ComposeStack,
) -> None:
    with (
        player(stack, "Organiser") as (owner, _, _),
        Client(base_url=stack.base_url("web"), timeout=12, trust_env=False) as guest,
    ):
        tournament_id = published_tournament(owner)
        host = f"/api/v1/me/tournaments/{tournament_id}"
        command = {
            "registration_deadline": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
            "starts_at": (datetime.now(UTC) + timedelta(days=4)).isoformat(),
        }
        for action, body in (
            ("cancel", {"reason": "Not enough teams"}),
            ("extend-registration", command),
        ):
            path = f"{host}/{action}"
            assert (
                guest.post(
                    path,
                    json=body,
                    headers={
                        "Origin": "http://127.0.0.1:8080",
                    },
                ).status_code
                == 401
            )
            assert owner.post(path, json=body, headers={"X-CSRF-Token": "wrong"}).status_code == 403
            assert (
                owner.post(path, json=body, headers={"Origin": "https://outsider.test"}).status_code
                == 403
            )
        assert (
            owner.get(f"/api/v1/tournaments/{tournament_id}").json()["status"]
            == "registration_open"
        )
        draft = owner.post("/api/v1/tournaments", json=tournament_settings()).json()
        draft_host = f"/api/v1/me/tournaments/{draft['id']}"
        assert (
            owner.post(f"{draft_host}/cancel", json={"reason": "Not enough teams"}).status_code
            == 409
        )
        assert owner.post(f"{draft_host}/extend-registration", json=command).status_code == 409
        assert owner.get(f"/api/v1/tournaments/{draft['id']}").status_code == 404


def test_owner_extends_registration_without_changing_rules(stack: ComposeStack) -> None:
    with (
        player(stack, "Organiser") as (owner, _, _),
        player(stack, "Other organiser") as (other, _, _),
    ):
        tournament_id = published_tournament(owner, team_capacity=4)
        public = f"/api/v1/tournaments/{tournament_id}"
        path = f"/api/v1/me/tournaments/{tournament_id}/extend-registration"
        before = owner.get(public).json()
        deadline = datetime.fromisoformat(before["registration_deadline"]) + timedelta(days=1)
        command = {
            "registration_deadline": deadline.isoformat(),
            "starts_at": (deadline + timedelta(hours=2)).isoformat(),
        }
        assert other.post(path, json=command).status_code == 404
        extended = owner.post(path, json=command)
        assert extended.status_code == 200, extended.text
        after = extended.json()
        for field in before.keys() - command.keys():
            assert after[field] == before[field]
        assert datetime.fromisoformat(after["registration_deadline"]) == deadline
        assert owner.post(path, json=command).json() == after
        assert owner.get(public).json() == after
        assert owner.post(path, json={**command, "team_capacity": 8}).status_code == 422
        assert (
            owner.post(
                path,
                json={
                    "registration_deadline": (deadline + timedelta(minutes=1)).isoformat(),
                    "starts_at": (deadline + timedelta(hours=1)).isoformat(),
                },
            ).status_code
            == 409
        )
        assert (
            owner.post(
                path,
                json={
                    **command,
                    "registration_deadline": before["registration_deadline"],
                },
            ).status_code
            == 409
        )
        assert (
            owner.post(
                path,
                json={
                    **command,
                    "starts_at": command["registration_deadline"],
                },
            ).status_code
            == 422
        )
        assert (
            owner.post(
                path,
                json={
                    **command,
                    "registration_deadline": datetime.now(UTC).isoformat(),
                },
            ).status_code
            == 409
        )
        stack.run("restart", "tournament")
        stack.wait_for_ok(owner, public)
        assert owner.get(public).json() == after


def test_cancellation_preserves_entries_and_blocks_further_changes(stack: ComposeStack) -> None:
    with ExitStack() as players:
        owner, _, _ = players.enter_context(player(stack, "Organiser"))
        captain, _, _ = players.enter_context(player(stack, "Captain"))
        tournament_id = published_tournament(owner, team_capacity=4)
        public = f"/api/v1/tournaments/{tournament_id}"
        host = f"/api/v1/me/tournaments/{tournament_id}"
        path = f"{public}/entries"
        team = full_team(stack, players, captain)
        entry = captain.post(path, json={"team_id": team}).json()
        assert (
            owner.post(
                f"{path}/{entry['id']}/decision",
                json={
                    "decision": "accept",
                },
            ).status_code
            == 200
        )
        history = owner.get(f"{path}/manage").json()
        before = owner.get(public).json()
        command = {"reason": "Not enough teams"}
        assert captain.post(f"{host}/cancel", json=command).status_code == 404
        cancelled = owner.post(f"{host}/cancel", json=command)
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json() == {
            **before,
            "status": "cancelled",
            "cancellation_reason": "Not enough teams",
        }
        assert owner.post(f"{host}/cancel", json=command).json() == cancelled.json()
        assert owner.get(public).json() == cancelled.json()
        assert owner.get(f"{path}/manage").json() == history
        assert captain.get(f"{path}/mine").json() == history
        for url, client, command in (
            (path, captain, {"team_id": team}),
            (f"{path}/{entry['id']}/withdraw", captain, {}),
            (f"{path}/{entry['id']}/decision", owner, {"decision": "revoke", "reason": "Late"}),
            (f"{host}/start", owner, {}),
            (f"{host}/close-registration", owner, {}),
            (
                f"{host}/extend-registration",
                owner,
                {
                    "registration_deadline": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
                    "starts_at": (datetime.now(UTC) + timedelta(days=4)).isoformat(),
                },
            ),
        ):
            assert client.post(url, json=command).status_code == 409
        assert owner.post(f"{host}/publish", json={}).json()["status"] == "cancelled"
        stack.run("restart", "tournament", "registration")
        stack.wait_for_ok(owner, public)
        stack.wait_for_ok(owner, f"{path}/manage")
        assert (
            owner.post(f"{host}/cancel", json={"reason": "Not enough teams"}).json()
            == cancelled.json()
        )
        assert owner.get(f"{path}/manage").json() == history
