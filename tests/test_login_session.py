import time
from datetime import UTC, datetime
from http.cookies import SimpleCookie
from uuid import uuid4

import pytest
from conftest import IDENTITY_HEADERS, ComposeStack, compose_project
from httpx2 import Client

PASSWORD = "Tournament practice password 7"
COOKIE_NAME = "opentournament_session"


def register_account(client: Client) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"session_{uuid4().hex[:12]}@example.com",
            "display_name": "Ника",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 201
    return dict(response.json())


def test_unreadable_json_keeps_safe_error_contract(identity_client: Client) -> None:
    response = identity_client.post(
        "/api/v1/auth/login", content=b"\xff", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 400
    assert set(response.json()) == {"code", "message", "details", "request_id"}
    assert response.json()["details"] == {}
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers


def test_unsupported_method_keeps_error_contract_and_allow_header(identity_client: Client) -> None:
    response = identity_client.get("/api/v1/auth/login")

    assert response.status_code == 405
    assert set(response.json()) == {"code", "message", "details", "request_id"}
    assert response.headers["allow"] == "POST"
    assert response.headers["cache-control"] == "no-store"


def test_login_creates_server_session_and_private_cookie(identity_client: Client) -> None:
    account = register_account(identity_client)
    response = identity_client.post(
        "/api/v1/auth/login", json={"email": account["email"], "password": PASSWORD}
    )

    assert response.status_code == 200
    session = response.json()
    assert session["user"] == account
    assert len(session["csrf_token"]) >= 32
    assert datetime.fromisoformat(session["expires_at"]) > datetime.now(UTC)
    cookie = SimpleCookie()
    cookie.load(response.headers["set-cookie"])
    value = cookie[COOKIE_NAME]
    assert value["httponly"]
    assert value["samesite"].lower() == "lax"
    assert value["path"] == "/"
    assert not value["domain"]
    assert not value["max-age"]
    assert not value["expires"]
    assert not value["secure"]
    assert value.value not in response.text


def test_new_http_client_restores_current_account_from_cookie(identity_client: Client) -> None:
    account = register_account(identity_client)
    logged_in = identity_client.post(
        "/api/v1/auth/login", json={"email": account["email"], "password": PASSWORD}
    )
    assert logged_in.status_code == 200

    with Client(
        base_url=str(identity_client.base_url),
        cookies=identity_client.cookies,
        headers=IDENTITY_HEADERS,
        timeout=10,
        trust_env=False,
    ) as refreshed_client:
        restored = refreshed_client.get("/api/v1/auth/session")
        assert restored.status_code == 200
        assert restored.json() == logged_in.json()
        assert restored.headers["cache-control"] == "no-store"
        assert "cookie" in restored.headers["vary"].lower()
        profile = refreshed_client.get("/api/v1/auth/me")
        assert profile.status_code == 200
        assert profile.json() == account


@pytest.mark.parametrize("unknown_login", [False, True])
def test_invalid_credentials_do_not_create_session(
    identity_client: Client, unknown_login: bool
) -> None:
    account = register_account(identity_client)
    login = f"unknown_{uuid4().hex[:12]}@example.com" if unknown_login else account["email"]
    response = identity_client.post(
        "/api/v1/auth/login", json={"email": login, "password": "wrong password"}
    )

    assert response.status_code == 401
    assert response.json()["code"] == "invalid_credentials"
    assert response.json()["message"] == "Неверная почта или пароль."
    assert response.json()["details"] == {}
    assert "set-cookie" not in response.headers
    assert "wrong password" not in response.text
    assert identity_client.get("/api/v1/auth/session").status_code == 401


def test_logout_revokes_cookie_on_server(identity_client: Client) -> None:
    account = register_account(identity_client)
    logged_in = identity_client.post(
        "/api/v1/auth/login", json={"email": account["email"], "password": PASSWORD}
    )
    assert logged_in.status_code == 200
    old_secret = identity_client.cookies.get(COOKIE_NAME)
    assert isinstance(old_secret, str)
    response = identity_client.post(
        "/api/v1/auth/logout", headers={"X-CSRF-Token": logged_in.json()["csrf_token"]}
    )

    assert response.status_code == 204
    assert response.content == b""
    assert identity_client.cookies.get(COOKIE_NAME) is None
    with Client(
        base_url=str(identity_client.base_url),
        cookies={COOKIE_NAME: old_secret},
        timeout=10,
        trust_env=False,
    ) as replay_client:
        replay = replay_client.get("/api/v1/auth/session")
        assert replay.status_code == 401
        assert replay.json()["code"] == "session_invalid"


@pytest.mark.parametrize("path", ["/api/v1/auth/login", "/api/v1/auth/register"])
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "http://127.0.0.1:8002"},
        {"Origin": "http://evil.example", "X-CSRF-Protection": "1"},
        {"Origin": "null", "X-CSRF-Protection": "1"},
        {"Origin": "http://127.0.0.1:8002.evil.example", "X-CSRF-Protection": "1"},
        {"Origin": "http://127.0.0.1:8002@evil.example", "X-CSRF-Protection": "1"},
        {
            "Origin": "http://evil.example",
            "Referer": "http://127.0.0.1:8002/docs",
            "X-CSRF-Protection": "1",
        },
    ],
)
def test_credentials_require_trusted_origin_and_custom_header(
    identity_client: Client, path: str, headers: dict[str, str]
) -> None:
    account = register_account(identity_client)
    payload = {"email": account["email"], "password": PASSWORD}
    if path.endswith("register"):
        payload["email"] = f"untrusted_{uuid4().hex[:12]}@example.com"
        payload["display_name"] = "Ника"
    with Client(base_url=str(identity_client.base_url), timeout=10, trust_env=False) as untrusted:
        response = untrusted.post(path, json=payload, headers=headers)
        assert response.status_code == 403
        assert response.json()["code"] == "csrf_failed"
        assert "set-cookie" not in response.headers


def test_successful_relogin_rotates_only_current_browser_session(identity_client: Client) -> None:
    account = register_account(identity_client)
    credentials = {"email": account["email"], "password": PASSWORD}
    assert identity_client.post("/api/v1/auth/login", json=credentials).status_code == 200
    old_secret = identity_client.cookies.get(COOKIE_NAME)
    assert isinstance(old_secret, str)
    with Client(
        base_url=str(identity_client.base_url),
        headers=IDENTITY_HEADERS,
        timeout=10,
        trust_env=False,
    ) as other_browser:
        assert other_browser.post("/api/v1/auth/login", json=credentials).status_code == 200
        assert identity_client.post("/api/v1/auth/login", json=credentials).status_code == 200
        assert identity_client.cookies.get(COOKIE_NAME) != old_secret
        assert other_browser.get("/api/v1/auth/me").json() == account
        with Client(
            base_url=str(identity_client.base_url),
            cookies={COOKIE_NAME: old_secret},
            timeout=10,
            trust_env=False,
        ) as replay:
            assert replay.get("/api/v1/auth/me").status_code == 401


def test_rate_limits_credentials_and_recovers_after_window() -> None:
    with compose_project(
        settings={"AUTH_RATE_LIMIT": "2", "AUTH_RATE_WINDOW_SECONDS": "3"}
    ) as stack:
        stack.run("up", "--build", "--detach", "--wait", "--wait-timeout", "90", "identity")
        with Client(
            base_url=stack.base_url("identity"),
            headers=IDENTITY_HEADERS,
            timeout=10,
            trust_env=False,
        ) as client:
            account = register_account(client)
            wrong = {"email": account["email"], "password": "wrong password"}
            assert client.post("/api/v1/auth/login", json=wrong).status_code == 401
            assert client.post("/api/v1/auth/login", json=wrong).status_code == 401
            limited = client.post("/api/v1/auth/login", json=wrong)
            assert limited.status_code == 429
            assert limited.json()["code"] == "rate_limited"
            assert 1 <= int(limited.headers["retry-after"]) <= 3
            assert limited.headers["cache-control"] == "no-store"
            assert (
                client.post(
                    "/api/v1/auth/login", json=wrong, headers={"X-Forwarded-For": "203.0.113.99"}
                ).status_code
                == 429
            )
            deadline = time.monotonic() + 6
            response = limited
            while time.monotonic() < deadline:
                time.sleep(0.2)
                response = client.post(
                    "/api/v1/auth/login", json={"email": account["email"], "password": PASSWORD}
                )
                if response.status_code != 429:
                    break
            assert response.status_code == 200
            register_account(client)
            register_account(client)
            registration = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "limited_registration@example.com",
                    "display_name": "Ника",
                    "password": PASSWORD,
                },
            )
            assert registration.status_code == 429
            assert registration.json()["code"] == "rate_limited"


def test_session_expires_without_sliding_extension() -> None:
    with compose_project(settings={"SESSION_TTL_SECONDS": "3"}) as stack:
        stack.run("up", "--build", "--detach", "--wait", "--wait-timeout", "90", "identity")
        with Client(
            base_url=stack.base_url("identity"),
            headers=IDENTITY_HEADERS,
            timeout=10,
            trust_env=False,
        ) as client:
            account = register_account(client)
            response = client.post(
                "/api/v1/auth/login", json={"email": account["email"], "password": PASSWORD}
            )
            assert response.status_code == 200
            expires_at = response.json()["expires_at"]
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                response = client.get("/api/v1/auth/session")
                if response.status_code == 401:
                    break
                assert response.status_code == 200
                assert response.json()["expires_at"] == expires_at
                time.sleep(0.2)
            assert response.status_code == 401
            assert response.json()["code"] == "session_invalid"
            assert client.get("/api/v1/auth/me").status_code == 401


def test_database_outage_does_not_fake_logout_or_destroy_session(
    identity_client: Client, stack: ComposeStack
) -> None:
    account = register_account(identity_client)
    credentials = {"email": account["email"], "password": PASSWORD}
    logged_in = identity_client.post("/api/v1/auth/login", json=credentials)
    assert logged_in.status_code == 200
    secret = identity_client.cookies.get(COOKIE_NAME)
    csrf = {"X-CSRF-Token": logged_in.json()["csrf_token"]}
    with stack.stopped_database(identity_client):
        for path in ("/api/v1/auth/me", "/api/v1/auth/session"):
            response = identity_client.get(path)
            assert response.status_code == 503
            assert response.json()["code"] == "database_unavailable"
            assert "set-cookie" not in response.headers
        login = identity_client.post("/api/v1/auth/login", json=credentials)
        assert login.status_code == 503
        assert "set-cookie" not in login.headers
        logout = identity_client.post("/api/v1/auth/logout", headers=csrf)
        assert logout.status_code == 503
        assert "set-cookie" not in logout.headers
        assert identity_client.cookies.get(COOKIE_NAME) == secret
    assert identity_client.get("/api/v1/auth/me").json() == account
    assert identity_client.post("/api/v1/auth/logout", headers=csrf).status_code == 204


def test_session_survives_api_and_database_restart(
    identity_client: Client, stack: ComposeStack
) -> None:
    account = register_account(identity_client)
    logged_in = identity_client.post(
        "/api/v1/auth/login", json={"email": account["email"], "password": PASSWORD}
    )
    assert logged_in.status_code == 200
    secret = identity_client.cookies.get(COOKIE_NAME)
    assert isinstance(secret, str)
    stack.run("restart", "postgres", "identity")
    with Client(
        base_url=stack.base_url("identity"),
        cookies={COOKIE_NAME: secret},
        headers=IDENTITY_HEADERS,
        timeout=10,
        trust_env=False,
    ) as restored:
        stack.wait_for_ok(restored, "/health/ready")
        assert restored.get("/api/v1/auth/session").json() == logged_in.json()
        assert restored.get("/api/v1/auth/me").json() == account


def test_referer_is_used_only_when_origin_is_absent(identity_client: Client) -> None:
    account = register_account(identity_client)
    with Client(
        base_url=str(identity_client.base_url),
        headers={"Referer": "http://127.0.0.1:8002/docs?view=login", "X-CSRF-Protection": "1"},
        timeout=10,
        trust_env=False,
    ) as client:
        response = client.post(
            "/api/v1/auth/login", json={"email": account["email"], "password": PASSWORD}
        )
        assert response.status_code == 200
        assert client.get("/api/v1/auth/me").json() == account


@pytest.mark.parametrize("path", ["/api/v1/auth/login", "/api/v1/auth/register"])
def test_credentials_reject_plain_text_forms(identity_client: Client, path: str) -> None:
    response = identity_client.post(
        path,
        content='{"email":"player","password":"credential_never_echo_42"}',
        headers={"Content-Type": "text/plain"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"
    assert "credential_never_echo_42" not in response.text


@pytest.mark.parametrize("token", [None, "A" * 43])
def test_wrong_csrf_does_not_log_user_out(identity_client: Client, token: str | None) -> None:
    account = register_account(identity_client)
    logged_in = identity_client.post(
        "/api/v1/auth/login", json={"email": account["email"], "password": PASSWORD}
    )
    assert logged_in.status_code == 200
    response = identity_client.post(
        "/api/v1/auth/logout", headers={} if token is None else {"X-CSRF-Token": token}
    )
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"
    assert "set-cookie" not in response.headers
    assert identity_client.get("/api/v1/auth/me").json() == account


def test_foreign_origin_cannot_logout_even_with_csrf(identity_client: Client) -> None:
    account = register_account(identity_client)
    logged_in = identity_client.post(
        "/api/v1/auth/login", json={"email": account["email"], "password": PASSWORD}
    )
    response = identity_client.post(
        "/api/v1/auth/logout",
        headers={"Origin": "http://evil.example", "X-CSRF-Token": logged_in.json()["csrf_token"]},
    )
    assert response.status_code == 403
    assert identity_client.get("/api/v1/auth/me").json() == account


@pytest.mark.parametrize("cookie", [None, "malformed", "A" * 43])
def test_invalid_cookie_cannot_read_profile(identity_client: Client, cookie: str | None) -> None:
    with Client(
        base_url=str(identity_client.base_url),
        cookies={} if cookie is None else {COOKIE_NAME: cookie},
        timeout=10,
        trust_env=False,
    ) as client:
        for path in ("/api/v1/auth/session", "/api/v1/auth/me"):
            response = client.get(path)
            assert response.status_code == 401
            assert response.json()["code"] == "session_invalid"
            assert response.headers["cache-control"] == "no-store"


def test_login_preserves_unicode_password_and_failed_login_keeps_session(
    identity_client: Client,
) -> None:
    password = "  Пароль для турнира 🔥  "
    login = f"unicode_{uuid4().hex[:12]}@example.com"
    account = identity_client.post(
        "/api/v1/auth/register", json={"email": login, "display_name": "Ника", "password": password}
    ).json()
    logged_in = identity_client.post(
        "/api/v1/auth/login", json={"email": f" {login.upper()} ", "password": password}
    )
    assert logged_in.status_code == 200
    failed = identity_client.post(
        "/api/v1/auth/login", json={"email": login, "password": password.strip()}
    )
    assert failed.status_code == 401
    assert "set-cookie" not in failed.headers
    assert identity_client.get("/api/v1/auth/me").json() == account
