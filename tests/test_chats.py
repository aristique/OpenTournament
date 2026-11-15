from datetime import datetime, timedelta
from uuid import UUID

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import create_team, decision_url, player, send


def confirm_friendship(sender: Client, receiver: Client, nickname: str) -> None:
    path = "/api/v1/me/friend-requests"
    pending = sender.post(path, json={"nickname": nickname})
    assert pending.status_code == 201
    assert (
        receiver.post(
            f"{path}/{pending.json()['id']}/decision", json={"decision": "accept"}
        ).status_code
        == 204
    )


def chat_database(stack: ComposeStack, sql: str) -> str:
    # Advance just the seeded records in the isolated test stack.
    return stack.run(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "postgres",
        "-d",
        "chat_db",
        "-At",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        sql,
    )


def test_friends_share_one_private_chat(stack: ComposeStack) -> None:
    with (
        player(stack, "Sender") as (sender, _, sender_id),
        player(stack, "Receiver") as (receiver, receiver_nick, receiver_id),
        player(stack, "Stranger") as (stranger, _, _),
    ):
        direct = "/api/v1/chats/direct"
        assert sender.post(direct, json={"friend_id": receiver_id}).status_code == 404
        confirm_friendship(sender, receiver, receiver_nick)
        opened = sender.post(direct, json={"friend_id": receiver_id})
        assert opened.status_code == 200
        chat = opened.json()
        start = datetime.fromisoformat(chat["created_at"])
        assert datetime.fromisoformat(chat["expires_at"]) == start + timedelta(hours=24)
        assert receiver.post(direct, json={"friend_id": sender_id}).json()["id"] == chat["id"]
        messages = f"{direct}/{chat['id']}/messages"
        assert stranger.get(messages).status_code == 404
        assert (
            receiver.post(
                messages, json={"text": "hello"}, headers={"X-CSRF-Token": ""}
            ).status_code
            == 403
        )
        assert sender.post(messages, json={"text": " hello "}).status_code == 201
        history = receiver.get(messages).json()["messages"]
        assert len(history) == 1
        assert (history[0]["author_id"], history[0]["text"]) == (sender_id, "hello")


def test_direct_chat_extends_once_per_window_then_expires(stack: ComposeStack) -> None:
    with (
        player(stack, "Sender") as (sender, _, _),
        player(stack, "Receiver") as (receiver, receiver_nick, receiver_id),
    ):
        confirm_friendship(sender, receiver, receiver_nick)
        path = "/api/v1/chats/direct"
        chat = sender.post(path, json={"friend_id": receiver_id}).json()
        chat_id = UUID(chat["id"])
        endpoint = f"{path}/{chat_id}/messages"

        for extension_number in (0, 1):
            chat_database(
                stack,
                f"""
                UPDATE messages SET created_at = now() - interval '3 hours'
                WHERE chat_id = '{chat_id}';
                UPDATE direct_chats
                SET created_at = now() - interval '23 hours 45 minutes' - interval '3 hours' * {extension_number},
                    expires_at = now() + interval '15 minutes'
                WHERE id = '{chat_id}';
            """,
            )
            first_deadline = sender.get(endpoint).json()["expires_at"]
            assert sender.post(endpoint, json={"text": "first"}).status_code == 201
            assert sender.get(endpoint).json()["expires_at"] == first_deadline
            assert receiver.post(endpoint, json={"text": "reply"}).status_code == 201
            extended = sender.get(endpoint).json()["expires_at"]
            assert datetime.fromisoformat(extended) == (
                datetime.fromisoformat(first_deadline) + timedelta(hours=3)
            )
            assert sender.post(endpoint, json={"text": "still talking"}).status_code == 201
            assert sender.get(endpoint).json()["expires_at"] == extended

        chat_database(
            stack,
            f"""
            UPDATE direct_chats SET expires_at = now() - interval '1 second'
            WHERE id = '{chat_id}';
        """,
        )
        assert sender.get(endpoint).status_code == 404
        assert receiver.post(endpoint, json={"text": "too late"}).status_code == 404
        reopened = sender.post(path, json={"friend_id": receiver_id}).json()
        assert reopened["id"] != str(chat_id)
        assert sender.get(f"{path}/{reopened['id']}/messages").json()["messages"] == []
        assert (
            chat_database(stack, f"SELECT count(*) FROM messages WHERE chat_id = '{chat_id}'")
            == "0"
        )


def test_team_message_expires_independently_and_membership_is_checked(stack: ComposeStack) -> None:
    with (
        player(stack, "Captain") as (captain, _, _),
        player(stack, "Member") as (member, member_nick, _),
        player(stack, "Stranger") as (stranger, _, _),
    ):
        team = create_team(captain)
        endpoint = f"/api/v1/chats/teams/{team}/messages"
        assert member.get(endpoint).status_code == 404
        assert stranger.post(endpoint, json={"text": "outside"}).status_code == 404
        invitation = send(captain, team, member_nick)
        accepted = member.post(decision_url(invitation), json={"decision": "accept"})
        assert accepted.status_code == 200
        assert accepted.json()["status"] == "accepted"
        posted = captain.post(endpoint, json={"text": "old"})
        assert posted.status_code == 201
        old = posted.json()
        assert datetime.fromisoformat(old["expires_at"]) - datetime.fromisoformat(
            old["created_at"]
        ) == timedelta(days=7)
        assert member.post(endpoint, json={"text": "new"}).status_code == 201
        assert [item["text"] for item in captain.get(endpoint).json()["messages"]] == ["old", "new"]
        old_id = UUID(old["id"])
        chat_database(
            stack,
            f"""
            UPDATE messages
            SET created_at = now() - interval '7 days 1 second',
                expires_at = now() - interval '1 second'
            WHERE id = '{old_id}';
        """,
        )
        assert [item["text"] for item in member.get(endpoint).json()["messages"]] == ["new"]
        assert stranger.get(endpoint).status_code == 404
        stack.run("restart", "chat")
        with Client(base_url=stack.base_url("chat"), timeout=5, trust_env=False) as chat:
            stack.wait_for_ok(chat, "/health/ready")
        assert chat_database(stack, f"SELECT count(*) FROM messages WHERE id = '{old_id}'") == "0"
