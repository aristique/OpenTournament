import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from time import monotonic, sleep
from typing import Any
from uuid import UUID, uuid4

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import player
from test_tournament_entries import full_team, published_tournament
from test_web_app import PASSWORD, WEB_HEADERS, sign_in

SERVICES = ("tournament", "identity", "team", "registration", "chat", "match", "notification")


def log_records(stack: ComposeStack, service: str) -> list[dict[str, Any]]:
    output = stack.run("logs", "--no-color", "--no-log-prefix", service)
    records = []
    for line in output.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and "request_id" in record:
            records.append(record)
    return records


def test_each_service_returns_request_id_and_logs_structured_result(stack: ComposeStack) -> None:
    for service in SERVICES:
        request_id = str(uuid4())
        with Client(base_url=stack.base_url(service), timeout=10, trust_env=False) as client:
            response = client.get("/health/live", headers={"X-Request-ID": request_id})
        assert response.status_code == 200
        assert response.headers.get("x-request-id") == request_id
        matches = [
            record
            for record in log_records(stack, service)
            if record["request_id"] == request_id and record["message"] == "HTTP request completed"
        ]
        assert len(matches) == 1
        record = matches[0]
        assert datetime.fromisoformat(record["timestamp"]).tzinfo is not None
        assert record["service"] == f"{service}-service"
        assert record["level"] == "INFO"
        assert record["method"] == "GET"
        assert record["path"] == "/health/live"
        assert record["status"] == 200
        assert record["duration_seconds"] >= 0


def test_one_id_follows_team_creation_through_gateway_and_dependencies(stack: ComposeStack) -> None:
    with Client(
        base_url=stack.base_url("web"), headers=WEB_HEADERS, timeout=12, trust_env=False
    ) as client:
        session = sign_in(client)
        marker = f"private-query-{uuid4().hex}"
        created = client.post(
            f"/api/v1/teams?access_token={marker}",
            headers={"X-CSRF-Token": str(session["csrf_token"])},
            json={"name": "Trace team", "game_code": "cs2"},
        )
        assert created.status_code == 201
        request_id = created.headers["x-request-id"]
        expected = {
            "web": ("web-gateway", "POST", "/api/v1/teams", 201),
            "team": ("team-service", "POST", "/api/v1/teams", 201),
            "identity": ("identity-service", "POST", "/internal/v1/sessions/introspect", 200),
            "tournament": ("tournament-service", "GET", "/api/v1/games/cs2", 200),
        }
        secrets = (
            PASSWORD,
            marker,
            str(session["csrf_token"]),
            client.cookies["opentournament_session"],
            stack.environment["TEAM_IDENTITY_TOKEN"],
        )
        for service, (name, method, path, status) in expected.items():
            rows = [
                row
                for row in log_records(stack, service)
                if row["request_id"] == request_id and row["message"] == "HTTP request completed"
            ]
            assert len(rows) == 1, service
            assert (rows[0]["service"], rows[0]["method"], rows[0]["path"], rows[0]["status"]) == (
                name,
                method,
                path,
                status,
            )
            output = stack.run("logs", "--no-color", "--no-log-prefix", service)
            for secret in secrets:
                assert secret not in output


def test_dependency_failure_keeps_id_in_response_and_error_logs(stack: ComposeStack) -> None:
    with Client(
        base_url=stack.base_url("web"), headers=WEB_HEADERS, timeout=12, trust_env=False
    ) as client:
        session = sign_in(client)
        stack.run("stop", "--timeout", "5", "identity")
        try:
            response = client.post(
                "/api/v1/teams",
                json={"name": "Unavailable identity", "game_code": "cs2"},
                headers={"X-CSRF-Token": str(session["csrf_token"])},
            )
            assert response.status_code == 503
            request_id = response.headers["x-request-id"]
            assert response.json()["request_id"] == request_id
            for service in ("web", "team"):
                rows = [
                    row
                    for row in log_records(stack, service)
                    if row["request_id"] == request_id
                    and row["message"] == "HTTP request completed"
                ]
                assert len(rows) == 1
                assert rows[0]["level"] == "ERROR"
                assert rows[0]["status"] == 503
            dependencies = [
                row
                for row in log_records(stack, "team")
                if row["request_id"] == request_id
                and row["message"] == "Dependency request completed"
            ]
            assert len(dependencies) == 1
            assert dependencies[0]["dependency"] == "identity"
            assert dependencies[0]["status"] == 503
        finally:
            stack.run("start", "identity")
            stack.wait_for_ok(client, "/api/v1/auth/session")


def test_parallel_requests_have_separate_ids_and_keep_their_dependency_logs(
    stack: ComposeStack,
) -> None:
    with Client(
        base_url=stack.base_url("web"), headers=WEB_HEADERS, timeout=12, trust_env=False
    ) as client:
        sign_in(client)
        with ThreadPoolExecutor(max_workers=8) as workers:
            responses = list(workers.map(lambda _: client.get("/api/v1/me/teams"), range(8)))
        assert all(response.status_code == 200 for response in responses)
        request_ids = {response.headers["x-request-id"] for response in responses}
        assert len(request_ids) == 8
        for request_id in request_ids:
            assert UUID(request_id).version == 4
        for service, path in (
            ("web", "/api/v1/me/teams"),
            ("team", "/api/v1/me/teams"),
            ("identity", "/internal/v1/sessions/introspect"),
        ):
            rows = [
                row
                for row in log_records(stack, service)
                if row["request_id"] in request_ids and row["message"] == "HTTP request completed"
            ]
            assert len(rows) == 8
            assert {row["request_id"] for row in rows} == request_ids
            assert {row["path"] for row in rows} == {path}


def test_invalid_request_id_is_replaced_and_errors_use_the_response_id(stack: ComposeStack) -> None:
    for service in SERVICES:
        with Client(base_url=stack.base_url(service), timeout=10, trust_env=False) as client:
            response = client.get("/health/live", headers={"X-Request-ID": 'untrusted-"identifier'})
            assert response.status_code == 200
            assert UUID(response.headers["x-request-id"]).version == 4
            assert response.headers["x-request-id"] != 'untrusted-"identifier'
            failure_path = {
                "tournament": "/api/v1/games/unknown",
                "identity": "/api/v1/auth/session",
                "team": "/api/v1/me/teams",
                "registration": "/api/v1/tournaments/not-a-uuid/entries/mine",
                "chat": "/api/v1/chats/direct",
                "match": f"/api/v1/tournaments/{uuid4()}/bracket",
                "notification": "/api/v1/notifications",
            }[service]
            request_id = str(uuid4())
            error = client.get(failure_path, headers={"X-Request-ID": request_id})
            assert error.status_code in (401, 404, 405, 422)
            assert error.headers["x-request-id"] == request_id
            if "request_id" in error.json():
                assert error.json()["request_id"] == request_id


def test_event_delivery_keeps_the_original_http_request_id(stack: ComposeStack) -> None:
    with ExitStack() as users:
        owner, _, _ = users.enter_context(player(stack, "Organiser"))
        captain, _, _ = users.enter_context(player(stack, "Captain"))
        tournament = published_tournament(owner, team_capacity=4)
        team = full_team(stack, users, captain)
        path = f"/api/v1/tournaments/{tournament}/entries"
        submitted = captain.post(path, json={"team_id": team})
        assert submitted.status_code == 201
        decision = owner.post(
            f"{path}/{submitted.json()['id']}/decision", json={"decision": "accept"}
        )
        assert decision.status_code == 200
        request_id = decision.headers["x-request-id"]
        deadline = monotonic() + 25
        while monotonic() < deadline:
            items = captain.get("/api/v1/notifications").json()["items"]
            found = [item for item in items if item["tournament_id"] == tournament]
            if found:
                break
            sleep(0.25)
        else:
            raise AssertionError("Decision notification did not arrive")
        for service, message in (
            ("registration", "Event published"),
            ("notification", "Event processed"),
        ):
            rows = [
                row
                for row in log_records(stack, service)
                if row["request_id"] == request_id
                and row["message"] == message
                and row.get("event_id") == found[0]["id"]
            ]
            assert len(rows) == 1, service
            assert rows[0]["event_type"] == "RegistrationDecided"
