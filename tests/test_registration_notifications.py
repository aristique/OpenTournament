from contextlib import ExitStack
from time import monotonic, sleep

from conftest import ComposeStack
from test_team_invitations import player
from test_tournament_entries import full_team, published_tournament

REPLAY_DECISION = """
import json
import sys
from time import monotonic
from services.common.completion_queue import EXCHANGE, NOTIFICATION_QUEUE, connect

with connect() as broker:
    channel = broker.channel()
    channel.confirm_delivery()
    deadline = monotonic() + 15
    while monotonic() < deadline:
        delivery, properties, body = channel.basic_get(NOTIFICATION_QUEUE)
        if (delivery is not None and delivery.routing_key == "registration.decided"
                and json.loads(body)["payload"]["tournament_id"] == sys.argv[1]):
            channel.basic_publish(EXCHANGE, delivery.routing_key, body, properties, mandatory=True)
            channel.basic_nack(delivery.delivery_tag, requeue=True)
            break
        broker.sleep(0.25)
    else:
        raise AssertionError("No decision waiting in the broker")
"""


def test_captain_gets_each_decision_once_after_broker_outage(stack: ComposeStack) -> None:
    with ExitStack() as users:
        owner, _, _ = users.enter_context(player(stack, "Organiser"))
        captain, _, _ = users.enter_context(player(stack, "Captain"))
        outsider, _, _ = users.enter_context(player(stack, "Spectator"))
        tournament = published_tournament(owner, name="Captain notifications QA")
        team = full_team(stack, users, captain)
        entries = f"/api/v1/tournaments/{tournament}/entries"
        inbox = "/api/v1/notifications"
        first = captain.post(entries, json={"team_id": team}).json()
        stack.run("stop", "rabbitmq")
        try:
            rejection = {"decision": "reject", "reason": "Уточните состав"}
            decline = f"{entries}/{first['id']}/decision"
            assert owner.post(decline, json=rejection).status_code == 200
            assert owner.post(decline, json=rejection).status_code == 200
            second = captain.post(entries, json={"team_id": team}).json()
            decision_path = f"{entries}/{second['id']}/decision"
            assert owner.post(decision_path, json={"decision": "accept"}).status_code == 200
            revoke = {"decision": "revoke", "reason": "Команда снялась"}
            assert owner.post(decision_path, json=revoke).status_code == 200
            assert captain.get(inbox).json()["items"] == []
            assert captain.get(f"{entries}/mine").json()[0]["status"] == "rejected"
            stack.run("restart", "registration")
            stack.run("pause", "notification")
            try:
                stack.run("up", "--detach", "--wait", "rabbitmq")
                stack.run("exec", "-T", "registration", "python", "-c", REPLAY_DECISION, tournament)
            finally:
                stack.run("unpause", "notification")
        finally:
            stack.run("start", "rabbitmq")

        deadline = monotonic() + 30
        while monotonic() < deadline:
            received = captain.get(inbox).json()
            if received["unread_count"] >= 3:
                break
            sleep(0.25)
        else:
            raise AssertionError("Captain did not receive the decisions")
        assert received["unread_count"] == 3
        assert [item["entry_decision"] for item in received["items"]] == [
            {"decision": "revoke", "reason": "Команда снялась", "team_name": "Night Shift"},
            {"decision": "accept", "reason": None, "team_name": "Night Shift"},
            {"decision": "reject", "reason": "Уточните состав", "team_name": "Night Shift"},
        ]
        assert {item["tournament_id"] for item in received["items"]} == {tournament}
        assert {item["tournament_name"] for item in received["items"]} == {
            "Captain notifications QA"
        }
        assert outsider.get(inbox).json()["items"] == []
        assert owner.get(inbox).json()["items"] == []
