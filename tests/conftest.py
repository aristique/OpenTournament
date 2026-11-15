import os
import secrets
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

import pytest
from httpx2 import Client, HTTPError

ROOT = Path(__file__).resolve().parents[1]
IDENTITY_HEADERS = {
    "Origin": "http://127.0.0.1:8002",
    "X-CSRF-Protection": "1",
}
TEAM_HEADERS = {"Origin": "http://127.0.0.1:8003"}


@dataclass
class ComposeStack:
    project: str
    environment: dict[str, str] = field(repr=False)

    def run(self, *arguments: str) -> str:
        result = subprocess.run(
            ["docker", "compose", "-f", str(ROOT / "compose.yaml"), "-p", self.project, *arguments],
            cwd=ROOT,
            env=self.environment,
            capture_output=True,
            check=False,
            text=True,
            encoding="utf-8",
            timeout=300,
        )
        if result.returncode:
            output = result.stdout + result.stderr
            for name in (
                "POSTGRES_PASSWORD",
                "APP_DB_PASSWORD",
                "IDENTITY_DB_PASSWORD",
                "TEAM_DB_PASSWORD",
                "TEAM_IDENTITY_TOKEN",
                "TOURNAMENT_IDENTITY_TOKEN",
                "TOURNAMENT_REGISTRATION_TOKEN",
                "TOURNAMENT_MATCH_TOKEN",
                "MATCH_DB_PASSWORD",
                "RABBITMQ_PASSWORD",
                "NOTIFICATION_DB_PASSWORD",
                "NOTIFICATION_IDENTITY_TOKEN",
                "NOTIFICATION_TOURNAMENT_TOKEN",
                "REGISTRATION_DB_PASSWORD",
                "REGISTRATION_IDENTITY_TOKEN",
                "REGISTRATION_TEAM_TOKEN",
                "CHAT_DB_PASSWORD",
                "CHAT_IDENTITY_TOKEN",
            ):
                output = output.replace(self.environment[name], "<redacted>")
            raise RuntimeError(f"Compose {' '.join(arguments)} failed:\n{output}")
        return result.stdout.strip()

    def base_url(self, service: str = "tournament") -> str:
        address = self.run("port", service, "8000")
        return f"http://{address}"

    def wait_for_ok(self, client: Client, path: str) -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                if client.get(path).status_code == 200:
                    return
            except HTTPError:
                pass
            time.sleep(0.2)
        raise AssertionError(f"API did not return 200 for {path} within 30 seconds")

    @contextmanager
    def stopped_database(self, client: Client) -> Iterator[None]:
        self.run("stop", "--timeout", "5", "postgres")
        try:
            yield
        finally:
            self.run("start", "postgres")
            self.wait_for_ok(client, "/health/ready")


@contextmanager
def compose_project(*, settings: dict[str, str] | None = None) -> Iterator[ComposeStack]:
    project = f"opentournament-test-{uuid4().hex[:12]}"
    environment = dict(
        os.environ,
        COMPOSE_PROJECT_NAME=project,
        TOURNAMENT_PORT="0",
        IDENTITY_PORT="0",
        TEAM_PORT="0",
        REGISTRATION_PORT="0",
        CHAT_PORT="0",
        MATCH_PORT="0",
        NOTIFICATION_PORT="0",
        WEB_PORT="0",
        WEB_ALLOWED_ORIGIN="http://127.0.0.1:8080",
        TEAM_ALLOWED_ORIGIN="http://127.0.0.1:8003",
        TEAM_DB_PASSWORD=secrets.token_hex(32),
        TEAM_IDENTITY_TOKEN=secrets.token_hex(32),
        TOURNAMENT_ALLOWED_ORIGIN="http://127.0.0.1:8001",
        TOURNAMENT_IDENTITY_TOKEN=secrets.token_hex(32),
        TOURNAMENT_REGISTRATION_TOKEN=secrets.token_hex(32),
        TOURNAMENT_MATCH_TOKEN=secrets.token_hex(32),
        MATCH_DB_PASSWORD=secrets.token_hex(32),
        RABBITMQ_PASSWORD=secrets.token_hex(32),
        NOTIFICATION_DB_PASSWORD=secrets.token_hex(32),
        NOTIFICATION_IDENTITY_TOKEN=secrets.token_hex(32),
        NOTIFICATION_TOURNAMENT_TOKEN=secrets.token_hex(32),
        REGISTRATION_ALLOWED_ORIGIN="http://127.0.0.1:8004",
        REGISTRATION_DB_PASSWORD=secrets.token_hex(32),
        REGISTRATION_IDENTITY_TOKEN=secrets.token_hex(32),
        REGISTRATION_TEAM_TOKEN=secrets.token_hex(32),
        CHAT_DB_PASSWORD=secrets.token_hex(32),
        CHAT_IDENTITY_TOKEN=secrets.token_hex(32),
        TOURNAMENT_URL="http://tournament:8000",
        REGISTRATION_URL="http://registration:8000",
        MATCH_URL="http://match:8000",
        TEAM_URL="http://team:8000",
        IDENTITY_URL="http://identity:8000",
        CATALOG_URL="http://tournament:8000",
        POSTGRES_PASSWORD=secrets.token_hex(32),
        APP_DB_PASSWORD=secrets.token_hex(32),
        IDENTITY_DB_PASSWORD=secrets.token_hex(32),
        AUTH_ALLOWED_ORIGIN="http://127.0.0.1:8002",
        SESSION_COOKIE_SECURE="false",
        SESSION_TTL_SECONDS="28800",
        AUTH_RATE_LIMIT="1000",
        AUTH_RATE_WINDOW_SECONDS="60",
    )
    environment.update(settings or {})
    test_stack = ComposeStack(project, environment)
    try:
        yield test_stack
    finally:
        assert project.startswith("opentournament-test-")
        test_stack.run("down", "--volumes", "--remove-orphans", "--rmi", "local")


@pytest.fixture(scope="session")
def stack() -> Iterator[ComposeStack]:
    with compose_project() as test_stack:
        test_stack.run("up", "--build", "--detach", "--wait", "--wait-timeout", "90")
        yield test_stack


@pytest.fixture
def unprepared_stack() -> Iterator[ComposeStack]:
    with compose_project() as test_stack:
        test_stack.run("up", "--detach", "--wait", "--wait-timeout", "90", "postgres")
        test_stack.run("up", "--build", "--detach", "--no-deps", "tournament")
        yield test_stack


@pytest.fixture
def client(stack: ComposeStack) -> Iterator[Client]:
    with Client(base_url=stack.base_url(), timeout=10, trust_env=False) as test_client:
        yield test_client


@pytest.fixture
def identity_client(stack: ComposeStack) -> Iterator[Client]:
    with Client(
        base_url=stack.base_url("identity"), headers=IDENTITY_HEADERS, timeout=10, trust_env=False
    ) as test_client:
        yield test_client
