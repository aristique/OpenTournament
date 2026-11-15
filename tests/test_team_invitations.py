from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from threading import Barrier
from uuid import uuid4

from conftest import ComposeStack
from httpx2 import Client

HEADERS = {"Origin": "http://127.0.0.1:8080", "X-CSRF-Protection": "1"}


@contextmanager
def player(stack: ComposeStack, name: str) -> Iterator[tuple[Client, str, str]]:
    email = f"{uuid4().hex}@example.com"
    with Client(
        base_url=stack.base_url("web"), headers=HEADERS, timeout=12, trust_env=False
    ) as client:
        credentials = {"email": email, "password": "abcdef"}
        registered = client.post(
            "/api/v1/auth/register", json={**credentials, "display_name": name}
        )
        assert registered.status_code == 201
        session = client.post("/api/v1/auth/login", json=credentials)
        assert session.status_code == 200
        client.headers["X-CSRF-Token"] = session.json()["csrf_token"]
        yield client, registered.json()["nickname"], registered.json()["id"]


def create_team(client: Client, game: str = "cs2") -> str:
    response = client.post("/api/v1/teams", json={"name": "Night Shift", "game_code": game})
    assert response.status_code == 201
    return str(response.json()["id"])


def test_captain_sends_invitation_and_recipient_sees_it(stack: ComposeStack) -> None:
    with (
        player(stack, "Captain") as (captain, _, _),
        player(stack, "Player") as (recipient, nickname, recipient_id),
    ):
        team_id = create_team(captain)
        path = f"/api/v1/teams/{team_id}/invitations"
        sent = captain.post(path, json={"nickname": nickname.upper()})
        assert sent.status_code == 201
        invitation = sent.json()
        assert invitation["status"] == "pending"
        assert invitation["team_name"] == "Night Shift"
        assert invitation["recipient_name"] == "Player"
        assert invitation["recipient_id"] == recipient_id
        assert "email" not in invitation
        assert captain.get(path).json() == [invitation]
        inbox = recipient.get("/api/v1/me/invitations")
        assert inbox.status_code == 200
        assert inbox.json() == [invitation]
        assert inbox.headers["cache-control"] == "no-store"


def send(client: Client, team: str, nickname: str) -> str:
    response = client.post(f"/api/v1/teams/{team}/invitations", json={"nickname": nickname})
    assert response.status_code == 201
    return str(response.json()["id"])


def decision_url(invitation: str) -> str:
    return f"/api/v1/invitations/{invitation}/decision"


def test_only_recipient_can_accept_and_repeated_accept_is_safe(stack: ComposeStack) -> None:
    with (
        player(stack, "Captain") as (captain, _, captain_id),
        player(stack, "Player") as (recipient, nickname, recipient_id),
        player(stack, "Stranger") as (stranger, _, _),
    ):
        team_id = create_team(captain)
        invitation_id = send(captain, team_id, nickname)
        url = decision_url(invitation_id)
        assert stranger.get("/api/v1/me/invitations").json() == []
        assert stranger.post(url, json={"decision": "accept"}).status_code == 404
        assert captain.post(url, json={"decision": "accept"}).status_code == 404
        assert (
            recipient.post(
                url, json={"decision": "accept"}, headers={"X-CSRF-Token": ""}
            ).status_code
            == 403
        )
        for _ in range(2):
            accepted = recipient.post(url, json={"decision": "accept"})
            assert accepted.status_code == 200
            assert accepted.json()["status"] == "accepted"
        assert recipient.get("/api/v1/me/invitations").json() == []
        card = stranger.get(f"/api/v1/teams/{team_id}")
        assert set(card.json()["member_ids"]) == {captain_id, recipient_id}
        assert "email" not in card.text
        assert recipient.get("/api/v1/me/teams").json() == [card.json()]


def test_only_captain_can_send_and_declined_invitation_never_adds_player(
    stack: ComposeStack,
) -> None:
    with (
        player(stack, "Captain") as (captain, _, captain_id),
        player(stack, "Player") as (recipient, nickname, _),
    ):
        team_id = create_team(captain)
        path = f"/api/v1/teams/{team_id}/invitations"
        assert recipient.get(path).status_code == 403
        assert recipient.post(path, json={"nickname": nickname}).status_code == 403
        response = captain.post(path, json={"nickname": "absent_player"})
        assert response.status_code == 404
        assert response.json()["code"] == "account_not_found"
        invitation = send(captain, team_id, nickname)
        assert send(captain, team_id, nickname) == invitation
        assert len(captain.get(path).json()) == 1
        declined = recipient.post(decision_url(invitation), json={"decision": "decline"})
        assert declined.status_code == 200
        assert declined.json()["status"] == "declined"
        assert captain.get(path).json()[0]["status"] == "declined"
        assert (
            recipient.post(decision_url(invitation), json={"decision": "accept"}).status_code == 409
        )
        assert recipient.get("/api/v1/me/invitations").json() == []
        assert captain.get(f"/api/v1/teams/{team_id}").json()["member_ids"] == [captain_id]


def test_last_roster_place_can_only_be_accepted_once(stack: ComposeStack) -> None:
    with ExitStack() as players:
        captain, _, _ = players.enter_context(player(stack, "Captain"))
        team = create_team(captain)
        contenders = []
        for index in range(5):
            client, nickname, _ = players.enter_context(player(stack, f"Player {index}"))
            url = decision_url(send(captain, team, nickname))
            if index < 3:
                assert client.post(url, json={"decision": "accept"}).status_code == 200
            else:
                contenders.append((client, url))
        gate = Barrier(2, timeout=5)

        def accept(client: Client, url: str) -> tuple[int, str | None]:
            gate.wait()
            response = client.post(url, json={"decision": "accept"})
            return response.status_code, response.json().get("code")

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(accept, client, url) for client, url in contenders]
            assert {result.result(timeout=15) for result in results} == {
                (200, None),
                (409, "team_full"),
            }
        assert len(captain.get(f"/api/v1/teams/{team}").json()["member_ids"]) == 5


def test_accept_rechecks_membership_when_player_joins_another_team(stack: ComposeStack) -> None:
    with (
        player(stack, "Captain") as (captain, _, _),
        player(stack, "Player") as (recipient, nickname, recipient_id),
    ):
        team = create_team(captain)
        invitation = send(captain, team, nickname)
        other = create_team(recipient)
        conflict = recipient.post(decision_url(invitation), json={"decision": "accept"})
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "membership_conflict"
        assert recipient_id not in captain.get(f"/api/v1/teams/{team}").json()["member_ids"]
        assert [item["id"] for item in recipient.get("/api/v1/me/teams").json()] == [other]
        assert (
            recipient.post(decision_url(invitation), json={"decision": "decline"}).status_code
            == 200
        )


def test_simultaneous_accepts_cannot_join_two_teams_for_the_same_game(stack: ComposeStack) -> None:
    with (
        player(stack, "First captain") as (first, _, _),
        player(stack, "Second captain") as (second, _, _),
        player(stack, "Player") as (recipient, nickname, _),
    ):
        teams = [create_team(first), create_team(second)]
        invitations = [send(first, teams[0], nickname), send(second, teams[1], nickname)]
        gate = Barrier(2, timeout=5)

        def accept(invitation: str) -> tuple[int, str | None]:
            with Client(
                base_url=recipient.base_url,
                cookies=recipient.cookies,
                headers=recipient.headers,
                timeout=12,
                trust_env=False,
            ) as browser:
                gate.wait()
                response = browser.post(decision_url(invitation), json={"decision": "accept"})
                return response.status_code, response.json().get("code")

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(accept, invitation) for invitation in invitations]
            assert {result.result(timeout=15) for result in results} == {
                (200, None),
                (409, "membership_conflict"),
            }
        own = recipient.get("/api/v1/me/teams").json()
        assert len(own) == 1
        assert own[0]["id"] in teams
