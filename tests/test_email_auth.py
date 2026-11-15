from uuid import uuid4

import pytest
from httpx2 import Client


def test_email_registration_and_login_accept_six_character_password(
    identity_client: Client,
) -> None:
    email = f"captain+{uuid4().hex[:12]}@example.com"
    registered = identity_client.post(
        "/api/v1/auth/register",
        json={"email": f"  {email.upper()}  ", "display_name": "Капитан", "password": "abcdef"},
    )
    assert registered.status_code == 201
    account = registered.json()
    assert account == {
        "id": account["id"],
        "email": email,
        "display_name": "Капитан",
        "nickname": account["nickname"],
    }
    logged = identity_client.post(
        "/api/v1/auth/login", json={"email": f" {email.upper()} ", "password": "abcdef"}
    )
    assert logged.status_code == 200
    assert logged.json()["user"] == account
    assert identity_client.get("/api/v1/auth/me").json() == account


@pytest.mark.parametrize("path", ["/api/v1/auth/register", "/api/v1/auth/login"])
def test_nickname_cannot_replace_email(identity_client: Client, path: str) -> None:
    payload = {"login": "old_nickname", "password": "abcdef"}
    if path.endswith("register"):
        payload["display_name"] = "Капитан"
    response = identity_client.post(path, json=payload)
    assert response.status_code == 422
    assert "email" in response.json()["details"]
    assert "set-cookie" not in response.headers
