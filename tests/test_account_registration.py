from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from conftest import IDENTITY_HEADERS, ComposeStack, compose_project
from httpx2 import Client


def test_registration_creates_account_without_exposing_credentials(identity_client: Client) -> None:
    login = f"player_{uuid4().hex[:12]}@example.com"
    response = identity_client.post(
        "/api/v1/auth/register",
        json={"email": login, "display_name": "Ника", "password": "My tournament passphrase 7"},
    )

    assert response.status_code == 201
    account = response.json()
    assert UUID(account["id"]).version == 4
    assert account["nickname"].startswith("player_")
    assert account == {
        "id": account["id"],
        "email": login,
        "display_name": "Ника",
        "nickname": account["nickname"],
    }
    assert "set-cookie" not in response.headers


def test_registration_normalizes_email_but_preserves_display_name_case(
    identity_client: Client,
) -> None:
    suffix = uuid4().hex[:12]
    response = identity_client.post(
        "/api/v1/auth/register",
        json={
            "email": f"  Player_{suffix}@EXAMPLE.COM  ",
            "display_name": "  Ника Seven  ",
            "password": "My tournament passphrase 7",
        },
    )

    assert response.status_code == 201
    assert response.json()["email"] == f"player_{suffix}@example.com"
    assert response.json()["display_name"] == "Ника Seven"


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"email": "ab"}, "email"),
        ({"email": "x" * 255 + "@example.com"}, "email"),
        ({"email": "bad-name"}, "email"),
        ({"email": "player@localhost"}, "email"),
        ({"email": "first..last@example.com"}, "email"),
        ({"email": "first last@example.com"}, "email"),
        ({"display_name": "   "}, "display_name"),
        ({"display_name": "я" * 51}, "display_name"),
        ({"password": "12345"}, "password"),
        ({"password": "x" * 129}, "password"),
        ({"password": {"secret": "credential_never_echo_42"}}, "password"),
        ({"login": "obsolete_login"}, "body"),
    ],
)
def test_invalid_registration_reports_fields_without_echoing_password(
    identity_client: Client, changes: dict[str, object], field: str
) -> None:
    payload: dict[str, object] = {
        "email": f"validate_{uuid4().hex[:12]}@example.com",
        "display_name": "Ника",
        "password": "My tournament passphrase 7",
    }
    payload.update(changes)
    response = identity_client.post("/api/v1/auth/register", json=payload)

    assert response.status_code == 422
    error = response.json()
    assert error["code"] == "validation_error"
    assert field in error["details"]
    assert UUID(error["request_id"]).version == 4
    assert "credential_never_echo_42" not in response.text
    if isinstance(payload["password"], str):
        assert payload["password"] not in response.text


def test_registration_rejects_reused_canonical_email(identity_client: Client) -> None:
    login = f"unique_{uuid4().hex[:12]}@example.com"
    first = identity_client.post(
        "/api/v1/auth/register",
        json={"email": login, "display_name": "Ника", "password": "My tournament passphrase 7"},
    )
    assert first.status_code == 201

    duplicate = identity_client.post(
        "/api/v1/auth/register",
        json={
            "email": f" {login.upper()} ",
            "display_name": "Другое имя",
            "password": "Different tournament passphrase 8",
        },
    )

    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "email_taken"
    assert UUID(duplicate.json()["request_id"]).version == 4
    assert "Different tournament passphrase 8" not in duplicate.text


def test_registration_reports_database_outage_and_recovers(
    identity_client: Client, stack: ComposeStack
) -> None:
    payload = {
        "email": f"recover_{uuid4().hex[:12]}@example.com",
        "display_name": "Ника",
        "password": "My tournament passphrase 7",
    }
    with stack.stopped_database(identity_client):
        live = identity_client.get("/health/live")
        assert live.status_code == 200
        assert live.json() == {"status": "ok", "service": "identity-service"}
        readiness = identity_client.get("/health/ready")
        assert readiness.status_code == 503
        assert readiness.json()["code"] == "database_unavailable"

        response = identity_client.post("/api/v1/auth/register", json=payload)
        assert response.status_code == 503
        assert response.json()["code"] == "database_unavailable"
        assert response.json()["details"] == {}
        assert payload["password"] not in response.text

    ready = identity_client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "service": "identity-service"}
    assert identity_client.post("/api/v1/auth/register", json=payload).status_code == 201


def test_concurrent_registrations_reserve_email_once(identity_client: Client) -> None:
    payload = {
        "email": f"race_{uuid4().hex[:12]}@example.com",
        "display_name": "Ника",
        "password": "My tournament passphrase 7",
    }
    barrier = Barrier(2, timeout=10)

    def register() -> int:
        with Client(
            base_url=str(identity_client.base_url),
            headers=IDENTITY_HEADERS,
            timeout=15,
            trust_env=False,
        ) as client:
            barrier.wait()
            return client.post("/api/v1/auth/register", json=payload).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(register), pool.submit(register)]
        statuses = [attempt.result(timeout=20) for attempt in attempts]

    assert sorted(statuses) == [201, 409]


def test_account_survives_database_and_identity_restart(
    identity_client: Client, stack: ComposeStack
) -> None:
    payload = {
        "email": f"persist_{uuid4().hex[:12]}@example.com",
        "display_name": "Ника",
        "password": "My tournament passphrase 7",
    }
    assert identity_client.post("/api/v1/auth/register", json=payload).status_code == 201

    stack.run("restart", "postgres", "identity")
    # Docker may assign a different random host port when restarting the API.
    with Client(
        base_url=stack.base_url("identity"), headers=IDENTITY_HEADERS, timeout=10, trust_env=False
    ) as restarted_client:
        stack.wait_for_ok(restarted_client, "/health/ready")
        response = restarted_client.post("/api/v1/auth/register", json=payload)
        assert response.status_code == 409
        assert response.json()["code"] == "email_taken"


def test_tournament_catalog_works_while_identity_process_is_stopped(
    client: Client, stack: ComposeStack
) -> None:
    stack.run("stop", "--timeout", "5", "identity")
    try:
        response = client.get("/api/v1/games")
        assert response.status_code == 200
        assert [game["code"] for game in response.json()] == ["cs2", "dota2", "valorant"]
    finally:
        stack.run("start", "identity")
        with Client(
            base_url=stack.base_url("identity"), timeout=10, trust_env=False
        ) as restarted_client:
            stack.wait_for_ok(restarted_client, "/health/ready")


def test_malformed_registration_json_does_not_echo_credentials(identity_client: Client) -> None:
    response = identity_client.post(
        "/api/v1/auth/register",
        headers={"Content-Type": "application/json"},
        content='{"password": "credential_never_echo_42",',
    )

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert "credential_never_echo_42" not in response.text


def test_partial_identity_migration_is_unprepared_until_upgrade_completes() -> None:
    with compose_project() as partial_stack:
        partial_stack.run("up", "--detach", "--wait", "--wait-timeout", "90", "postgres")
        partial_stack.run("run", "--rm", "identity-db-init")
        partial_stack.run(
            "run",
            "--rm",
            "--build",
            "--no-deps",
            "identity-migrate",
            "python",
            "-m",
            "alembic",
            "-c",
            "identity-alembic.ini",
            "upgrade",
            "0001_accounts",
        )
        partial_stack.run("up", "--build", "--detach", "--no-deps", "identity")
        with Client(
            base_url=partial_stack.base_url("identity"),
            headers=IDENTITY_HEADERS,
            timeout=10,
            trust_env=False,
        ) as client:
            partial_stack.wait_for_ok(client, "/health/live")
            assert client.get("/health/ready").status_code == 503
            payload = {
                "email": "partial_schema_player@example.com",
                "display_name": "Ника",
                "password": "My tournament passphrase 7",
            }
            response = client.post("/api/v1/auth/register", json=payload)
            assert response.status_code == 503
            assert response.json()["code"] == "database_unavailable"

            partial_stack.run("run", "--rm", "--no-deps", "identity-migrate")
            partial_stack.wait_for_ok(client, "/health/ready")
            assert client.post("/api/v1/auth/register", json=payload).status_code == 201
