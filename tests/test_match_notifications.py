from contextlib import ExitStack
from time import monotonic, sleep
from typing import Any

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import create_team, decision_url, player, send
from test_tournament_entries import full_team, published_tournament

REPLAY_READY = """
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
        if (delivery is not None and delivery.routing_key == "match.ready"
                and json.loads(body)["aggregate_id"] == sys.argv[1]):
            channel.basic_publish(EXCHANGE, delivery.routing_key, body, properties, mandatory=True)
            channel.basic_nack(delivery.delivery_tag, requeue=True)
            break
        broker.sleep(0.25)
    else:
        raise AssertionError("No ready match waiting in the broker")
"""


def ready_notifications(client: Client, expected: int) -> list[dict[str, Any]]:
    deadline = monotonic() + 20
    while monotonic() < deadline:
        response = client.get("/api/v1/notifications")
        assert response.status_code == 200
        items = [item for item in response.json()["items"] if item.get("match_ready")]
        if len(items) >= expected:
            return items
        sleep(0.25)
    raise AssertionError(f"Expected {expected} ready-match notifications, received {len(items)}")


def test_players_receive_only_their_ready_matches(stack: ComposeStack) -> None:
    with ExitStack() as users:
        owner, _, _ = users.enter_context(player(stack, "Organiser"))
        outsider, _, _ = users.enter_context(player(stack, "Spectator"))
        tournament = published_tournament(
            owner,
            name="Ready matches QA",
            team_capacity=4,
            bracket_format="single_elimination",
            match_best_of=3,
            final_best_of=5,
        )
        public = f"/api/v1/tournaments/{tournament}"
        host = f"/api/v1/me/tournaments/{tournament}"
        players: dict[str, list[Client]] = {}
        for index in range(4):
            captain, _, _ = users.enter_context(player(stack, f"Captain {index}"))
            team = create_team(captain)
            players[team] = [captain]
            for number in range(4):
                member, nickname, _ = users.enter_context(player(stack, f"Player {index} {number}"))
                invitation = send(captain, team, nickname)
                assert (
                    member.post(decision_url(invitation), json={"decision": "accept"}).status_code
                    == 200
                )
                players[team].append(member)
            entry = captain.post(f"{public}/entries", json={"team_id": team})
            assert entry.status_code == 201
            assert (
                owner.post(
                    f"{public}/entries/{entry.json()['id']}/decision", json={"decision": "accept"}
                ).status_code
                == 200
            )
        assert owner.post(f"{host}/close-registration", json={}).status_code == 200
        assert owner.post(f"{host}/start", json={}).status_code == 200
        assert owner.post(f"{host}/start", json={}).status_code == 200
        bracket = owner.get(f"{public}/bracket").json()
        matches = {match["id"]: match for match in bracket["matches"]}
        for match_id in ("U1.1", "U1.2"):
            match = matches[match_id]
            left, right = (slot["team_id"] for slot in match["slots"])
            for team in (left, right):
                for member in players[team]:
                    items = ready_notifications(member, 1)
                    assert len(items) == 1
                    assert items[0]["tournament_name"] == "Ready matches QA"
                    assert items[0]["match_ready"] == {
                        "match_id": match_id,
                        "best_of": 3,
                        "left_team_id": left,
                        "left_team_name": "Night Shift",
                        "right_team_id": right,
                        "right_team_name": "Night Shift",
                    }
        score = {"left_score": 2, "right_score": 0, "expected_version": 0}
        assert owner.put(f"{host}/matches/U1.1/result", json=score).status_code == 200
        assert owner.put(f"{host}/matches/U1.2/result", json=score).status_code == 200
        assert owner.put(f"{host}/matches/U1.2/result", json=score).status_code == 200
        final = {match["id"]: match for match in owner.get(f"{public}/bracket").json()["matches"]}[
            "U2.1"
        ]
        finalists = {slot["team_id"] for slot in final["slots"]}
        for team, members in players.items():
            for member in members:
                items = ready_notifications(member, 2 if team in finalists else 1)
                assert len(items) == (2 if team in finalists else 1)
                if team in finalists:
                    assert items[0]["match_ready"]["match_id"] == "U2.1"
                    assert items[0]["match_ready"]["best_of"] == 5
        assert owner.get("/api/v1/notifications").json()["items"] == []
        assert outsider.get("/api/v1/notifications").json()["items"] == []


def test_lower_bracket_and_reset_survive_broker_outage_and_redelivery(stack: ComposeStack) -> None:
    with ExitStack() as users:
        owner, _, _ = users.enter_context(player(stack, "Organiser"))
        tournament = published_tournament(
            owner,
            team_capacity=4,
            bracket_format="double_elimination",
            match_best_of=3,
            final_best_of=5,
        )
        public = f"/api/v1/tournaments/{tournament}"
        host = f"/api/v1/me/tournaments/{tournament}"
        captains: dict[str, Client] = {}
        for index in range(4):
            captain, _, _ = users.enter_context(player(stack, f"Captain {index}"))
            team = full_team(stack, users, captain)
            captains[team] = captain
            entry = captain.post(f"{public}/entries", json={"team_id": team})
            assert entry.status_code == 201
            assert (
                owner.post(
                    f"{public}/entries/{entry.json()['id']}/decision", json={"decision": "accept"}
                ).status_code
                == 200
            )
        assert owner.post(f"{host}/close-registration", json={}).status_code == 200

        stack.run("stop", "rabbitmq")
        try:
            assert owner.post(f"{host}/start", json={}).status_code == 200
            for captain in captains.values():
                assert not any(
                    item.get("match_ready")
                    for item in captain.get("/api/v1/notifications").json()["items"]
                )
            stack.run("restart", "match")
            stack.run("pause", "notification")
            try:
                stack.run("up", "--detach", "--wait", "rabbitmq")
                stack.run("exec", "-T", "match", "python", "-c", REPLAY_READY, tournament)
            finally:
                stack.run("unpause", "notification")
        finally:
            stack.run("start", "rabbitmq")

        for captain in captains.values():
            assert len(ready_notifications(captain, 1)) == 1
        score = {"left_score": 2, "right_score": 0, "expected_version": 0}
        for match in ("U1.1", "U1.2"):
            assert owner.put(f"{host}/matches/{match}/result", json=score).status_code == 200
        for captain in captains.values():
            assert len(ready_notifications(captain, 2)) == 2
        expected = {team: 2 for team in captains}

        def expect_new_match(identifier: str, best_of: int) -> None:
            matches = owner.get(f"{public}/bracket").json()["matches"]
            match = next(item for item in matches if item["id"] == identifier)
            assert match["status"] == "ready"
            participants = {slot["team_id"] for slot in match["slots"]}
            for team, captain in captains.items():
                if team in participants:
                    expected[team] += 1
                notifications = ready_notifications(captain, expected[team])
                assert len(notifications) == expected[team]
                if team in participants:
                    assert notifications[0]["match_ready"]["match_id"] == identifier
                    assert notifications[0]["match_ready"]["best_of"] == best_of

        for match in ("U2.1", "L1.1"):
            assert owner.put(f"{host}/matches/{match}/result", json=score).status_code == 200
        expect_new_match("L2.1", 3)
        assert owner.put(f"{host}/matches/L2.1/result", json=score).status_code == 200
        expect_new_match("GF", 5)
        grand_final = {"left_score": 2, "right_score": 3, "expected_version": 0}
        assert owner.put(f"{host}/matches/GF/result", json=grand_final).status_code == 200
        expect_new_match("GF-R", 5)
        # A retry must not send a second invitation to the same reset.
        assert owner.put(f"{host}/matches/GF/result", json=grand_final).status_code == 200
        assert owner.get("/api/v1/notifications").json()["items"] == []
        for team, captain in captains.items():
            assert len(ready_notifications(captain, expected[team])) == expected[team]
