from contextlib import ExitStack
from time import monotonic, sleep
from typing import Any

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import player
from test_tournament_entries import full_team, published_tournament

REDELIVER_COMPLETION = """
from time import monotonic
from pika import BasicProperties
from services.common.completion_queue import EXCHANGE, QUEUE, ROUTING_KEY, connect

with connect() as broker:
    channel = broker.channel()
    deadline = monotonic() + 15
    while monotonic() < deadline:
        delivery, properties, body = channel.basic_get(QUEUE)
        if delivery is not None:
            break
        broker.sleep(0.25)
    else:
        raise AssertionError("No preserved completion event")
    channel.confirm_delivery()
    channel.basic_publish(EXCHANGE, ROUTING_KEY, body, properties, mandatory=True)
    channel.basic_nack(delivery.delivery_tag, requeue=True)
    channel.basic_publish(
        EXCHANGE, ROUTING_KEY, b'{}',
        BasicProperties(content_type='application/json', delivery_mode=2), mandatory=True,
    )
"""


def test_organiser_scores_series_and_lower_winner_triggers_reset(stack: ComposeStack) -> None:
    with ExitStack() as users:
        owner, _, _ = users.enter_context(player(stack, "Organiser"))
        outsider, _, _ = users.enter_context(player(stack, "Spectator"))
        assert owner.get("/api/v1/notifications").json()["items"] == []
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
        stack.run("stop", "rabbitmq")
        try:
            final = owner.put(result("GF-R"), json=grand)
            assert final.status_code == 200
            view = bracket()
            assert view["champion_id"] == final.json()["winner_id"]
            assert owner.get(public).json()["status"] == "in_progress"
            stack.run("restart", "match")
            with Client(base_url=stack.base_url("match"), trust_env=False, timeout=7) as match:
                stack.wait_for_ok(match, "/health/ready")
            assert bracket()["champion_id"] == final.json()["winner_id"]
            # Observe the queued event with the consumer held, then simulate a duplicate.
            stack.run("pause", "tournament")
            try:
                stack.run("up", "--detach", "--wait", "rabbitmq")
                stack.run("exec", "-T", "match", "python", "-c", REDELIVER_COMPLETION)
                stack.run("restart", "rabbitmq")
            finally:
                stack.run("unpause", "tournament")
        finally:
            stack.run("start", "rabbitmq")
        deadline = monotonic() + 30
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
        deadline = monotonic() + 20
        while monotonic() < deadline:
            queues = stack.run(
                "exec",
                "-T",
                "rabbitmq",
                "rabbitmqctl",
                "-q",
                "list_queues",
                "-p",
                "opentournament",
                "name",
                "messages",
            )
            counts = dict(line.split() for line in queues.splitlines() if "\t" in line)
            if (
                counts.get("tournament.completions") == "0"
                and counts.get("tournament.completions.dead-letter") == "1"
            ):
                break
            sleep(0.25)
        else:
            raise AssertionError(
                "Expected duplicate acknowledged and invalid message dead-lettered"
            )
        deadline = monotonic() + 25
        while monotonic() < deadline:
            inbox = owner.get("/api/v1/notifications").json()
            if inbox["unread_count"] == 1:
                break
            sleep(0.25)
        else:
            raise AssertionError("Organiser did not receive the result notification")
        assert len(inbox["items"]) == 1
        notification = inbox["items"][0]
        assert notification["tournament_id"] == tournament
        assert notification["champion_name"] == "Night Shift"
        captain_inbox = captain.get("/api/v1/notifications").json()
        assert [item for item in captain_inbox["items"] if item["champion_name"] is not None] == [
            notification
        ]
        assert captain_inbox["unread_count"] == len(captain_inbox["items"])
        assert outsider.get("/api/v1/notifications").json()["items"] == []
        mark_read = f"/api/v1/notifications/{notification['id']}/read"
        assert outsider.put(mark_read, json={}).status_code == 404
        assert owner.put(mark_read, json={}, headers={"X-CSRF-Token": ""}).status_code == 403
        assert owner.put(mark_read, json={}).status_code == 204
        assert owner.put(mark_read, json={}).status_code == 204
        assert owner.get("/api/v1/notifications").json()["unread_count"] == 0
        captain_inbox = captain.get("/api/v1/notifications").json()
        assert captain_inbox["unread_count"] == len(captain_inbox["items"])
        assert (
            next(item for item in captain_inbox["items"] if item["id"] == notification["id"])[
                "read_at"
            ]
            is None
        )
