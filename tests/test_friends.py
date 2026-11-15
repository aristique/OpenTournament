from uuid import uuid4

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import HEADERS, create_team, player


def test_nickname_is_unique_without_considering_case(stack: ComposeStack) -> None:
    nickname = f"Night_{uuid4().hex[:12]}"
    with Client(
        base_url=stack.base_url("web"), headers=HEADERS, timeout=12, trust_env=False
    ) as client:
        payload = {
            "email": f"{uuid4().hex}@example.com",
            "password": "abcdef",
            "display_name": "Player",
            "nickname": nickname,
        }
        first = client.post("/api/v1/auth/register", json=payload)
        assert first.status_code == 201
        assert first.json()["nickname"] == nickname.lower()
        duplicate = client.post(
            "/api/v1/auth/register",
            json={**payload, "email": f"{uuid4().hex}@example.com", "nickname": nickname.upper()},
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "nickname_taken"


def test_friendship_requires_recipient_confirmation(stack: ComposeStack) -> None:
    with (
        player(stack, "Sender") as (sender, sender_nick, _),
        player(stack, "Receiver") as (receiver, receiver_nick, _),
        player(stack, "Stranger") as (stranger, _, _),
    ):
        path = "/api/v1/me/friend-requests"
        sent = sender.post(path, json={"nickname": f" {receiver_nick.upper()} "})
        assert sent.status_code == 201
        request_id = sent.json()["id"]
        assert sender.post(path, json={"nickname": receiver_nick}).json()["id"] == request_id
        assert sender.get("/api/v1/me/friends").json() == []
        assert receiver.get(path).json()[0]["player"]["nickname"] == sender_nick
        assert stranger.get(path).json() == []
        decision = f"{path}/{request_id}/decision"
        assert stranger.post(decision, json={"decision": "accept"}).status_code == 404
        assert sender.post(decision, json={"decision": "accept"}).status_code == 404
        assert (
            receiver.post(
                decision, json={"decision": "accept"}, headers={"X-CSRF-Token": ""}
            ).status_code
            == 403
        )
        assert receiver.post(decision, json={"decision": "accept"}).status_code == 204
        assert receiver.post(decision, json={"decision": "accept"}).status_code == 204
        assert [item["nickname"] for item in sender.get("/api/v1/me/friends").json()] == [
            receiver_nick
        ]
        friends = receiver.get("/api/v1/me/friends")
        assert [item["nickname"] for item in friends.json()] == [sender_nick]
        assert "email" not in friends.json()[0]
        assert friends.headers["cache-control"] == "no-store"
        assert receiver.get(path).json() == []


def test_incoming_request_is_not_accepted_by_sending_one_back(stack: ComposeStack) -> None:
    with (
        player(stack, "Sender") as (sender, sender_nick, _),
        player(stack, "Receiver") as (receiver, receiver_nick, _),
    ):
        path = "/api/v1/me/friend-requests"
        assert sender.post(path, json={"nickname": sender_nick}).status_code == 409
        assert sender.post(path, json={"nickname": "nosuch_player"}).status_code == 404
        sent = sender.post(path, json={"nickname": receiver_nick})
        assert sent.status_code == 201
        reversed_request = receiver.post(path, json={"nickname": sender_nick})
        assert reversed_request.status_code == 409
        assert reversed_request.json()["code"] == "friend_request_incoming"
        decision = f"{path}/{sent.json()['id']}/decision"
        assert receiver.post(decision, json={"decision": "decline"}).status_code == 204
        assert sender.get(path).json() == []
        assert receiver.get("/api/v1/me/friends").json() == []


def test_captain_can_invite_using_nickname_from_confirmed_friends(stack: ComposeStack) -> None:
    with (
        player(stack, "Captain") as (captain, _, _),
        player(stack, "Friend") as (friend, nickname, _),
    ):
        request_path = "/api/v1/me/friend-requests"
        sent = captain.post(request_path, json={"nickname": nickname})
        assert sent.status_code == 201
        decision = f"{request_path}/{sent.json()['id']}/decision"
        assert friend.post(decision, json={"decision": "accept"}).status_code == 204
        selected = captain.get("/api/v1/me/friends").json()[0]
        team = create_team(captain)
        invite_path = f"/api/v1/teams/{team}/invitations"
        assert captain.post(invite_path, json={"email": "player@example.com"}).status_code == 422
        invited = captain.post(invite_path, json={"nickname": selected["nickname"]})
        assert invited.status_code == 201
        assert friend.get("/api/v1/me/invitations").json() == [invited.json()]
