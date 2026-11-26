from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from conftest import ComposeStack, compose_project
from httpx2 import Client

browser_api = pytest.importorskip(
    "playwright.sync_api", reason="Browser checks require Playwright and Microsoft Edge"
)
expect = browser_api.expect
ORIGIN = "http://127.0.0.1:18095"


@pytest.fixture(scope="module")
def browser_stack() -> Iterator[ComposeStack]:
    with compose_project(settings={"WEB_PORT": "18095", "WEB_ALLOWED_ORIGIN": ORIGIN}) as stack:
        stack.run("up", "--build", "--detach", "--wait", "--wait-timeout", "90")
        yield stack


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with browser_api.sync_playwright() as runtime:
        instance = runtime.chromium.launch(channel="msedge", headless=True)
        try:
            yield instance
        finally:
            instance.close()


def create_account(client: Client) -> dict[str, str]:
    nickname = f"guest_{uuid4().hex[:12]}"
    credentials = {"email": f"{nickname}@example.com", "password": "abcdef"}
    registered = client.post(
        "/api/v1/auth/register", json={**credentials, "display_name": nickname}
    )
    assert registered.status_code == 201
    logged = client.post("/api/v1/auth/login", json=credentials)
    assert logged.status_code == 200
    client.headers["X-CSRF-Token"] = logged.json()["csrf_token"]
    return credentials


@pytest.fixture
def account(browser_stack: ComposeStack) -> Iterator[tuple[Client, dict[str, str]]]:
    with Client(
        base_url=ORIGIN,
        headers={"Origin": ORIGIN, "X-CSRF-Protection": "1"},
        trust_env=False,
        timeout=12,
    ) as client:
        yield client, create_account(client)


def use_session(context: Any, client: Client, origin: str = ORIGIN) -> None:
    for name, value in client.cookies.items():
        context.add_cookies([{"name": name, "value": value, "url": origin}])


def sign_in(page: Any, credentials: dict[str, str]) -> None:
    page.locator("#auth-email").fill(credentials["email"])
    page.locator("#auth-password").fill(credentials["password"])
    page.locator("#auth-submit").click()


def test_guest_has_only_home_and_direct_links_open_login(
    browser_stack: ComposeStack, browser: Any
) -> None:
    with browser.new_context() as context:
        page = context.new_page()
        page.goto(ORIGIN)
        expect(page.locator("#guest-actions")).to_be_visible()
        expect(page.locator(".main-nav")).to_be_hidden()
        expect(page.locator(".sidebar-games")).to_be_hidden()
        expect(page.locator("#teams-page")).to_be_visible()
        expect(page.locator("#create-team-button")).to_be_hidden()
        for path in (
            "/games",
            "/friends",
            "/tournaments",
            f"/teams/{uuid4()}",
            f"/tournaments/{uuid4()}",
        ):
            page.goto(ORIGIN + path)
            expect(page).to_have_url(ORIGIN + "/")
            expect(page.locator("#auth-dialog")).to_be_visible()
            for identifier in (
                "games-page",
                "friends-page",
                "team-page",
                "tournaments-page",
                "tournament-page",
            ):
                expect(page.locator("#" + identifier)).to_be_hidden()
            page.locator('[data-close="auth-dialog"]').click()
            expect(page.locator("#teams-page")).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator(".main-nav")).to_be_hidden()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_login_resumes_direct_link_refresh_preserves_access_and_logout_closes_it(
    browser: Any, account: tuple[Client, dict[str, str]]
) -> None:
    _, credentials = account
    with browser.new_context() as context:
        page = context.new_page()
        page.goto(ORIGIN + "/friends")
        expect(page.locator("#auth-dialog")).to_be_visible()
        sign_in(page, credentials)
        expect(page).to_have_url(ORIGIN + "/friends")
        expect(page.locator("#friends-panel")).to_be_visible()
        expect(page.locator(".main-nav")).to_be_visible()
        page.locator('[data-nav="games"]').click()
        expect(page.locator("#games-page")).to_be_visible()
        page.reload()
        expect(page.locator("#games-page")).to_be_visible()
        expect(page.locator("#auth-dialog")).to_be_hidden()
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#logout-button").click()
        expect(page).to_have_url(ORIGIN + "/")
        expect(page.locator(".main-nav")).to_be_hidden()
        expect(page.locator("#auth-dialog")).to_be_hidden()
        page.go_back()
        expect(page).to_have_url(ORIGIN + "/")
        expect(page.locator("#friends-page")).to_be_hidden()
        expect(page.locator(".main-nav")).to_be_hidden()


def test_guest_registers_from_game_card_and_creates_selected_team(
    browser_stack: ComposeStack, browser: Any
) -> None:
    nickname = f"new_{uuid4().hex[:12]}"
    with browser.new_context() as context:
        page = context.new_page()
        page.goto(ORIGIN)
        page.locator("#home-games .game-card").filter(has_text="Dota 2").locator("button").click()
        expect(page.locator("#auth-dialog")).to_be_visible()
        page.locator("#auth-display-name").fill(nickname)
        sign_in(page, {"email": f"{nickname}@example.com", "password": "abcdef"})
        expect(page.locator("#create-dialog")).to_be_visible()
        expect(page.locator('input[name="game_code"][value="dota2"]')).to_be_checked()
        expect(page.locator(".main-nav")).to_be_visible()
        page.locator("#team-name").fill("Welcome team")
        page.locator("#create-submit").click()
        expect(page.locator("#card-name")).to_have_text("Welcome team")
        expect(page.locator("#card-content")).to_be_visible()


def test_private_page_stays_hidden_until_session_check_finishes(
    browser: Any, account: tuple[Client, dict[str, str]]
) -> None:
    client, _ = account
    with browser.new_context() as context:
        use_session(context, client)
        page = context.new_page()
        held: list[Any] = []
        page.route("**/api/v1/auth/session", lambda route: held.append(route))
        page.goto(ORIGIN + "/friends", wait_until="domcontentloaded")
        expect(page.locator("#session-loading")).to_be_visible()
        expect(page.locator("#friends-page")).to_be_hidden()
        expect(page.locator(".main-nav")).to_be_hidden()
        expect(page).to_have_url(ORIGIN + "/friends")
        assert len(held) == 1
        held[0].continue_()
        expect(page.locator("#friends-panel")).to_be_visible()
        expect(page.locator(".main-nav")).to_be_visible()


def test_unavailable_session_check_keeps_page_closed_and_retry_restores_it(
    browser: Any, account: tuple[Client, dict[str, str]]
) -> None:
    client, _ = account
    with browser.new_context() as context:
        use_session(context, client)
        page = context.new_page()
        page.route(
            "**/api/v1/auth/session",
            lambda route: route.fulfill(status=503, json={"code": "dependency_unavailable"}),
        )
        page.goto(ORIGIN + "/friends")
        expect(page.locator("#notice-retry")).to_be_visible()
        expect(page.locator("#friends-page")).to_be_hidden()
        expect(page.locator(".main-nav")).to_be_hidden()
        expect(page.locator("#teams-page")).to_be_visible()
        page.unroute("**/api/v1/auth/session")
        page.locator("#notice-retry").click()
        expect(page.locator("#friends-panel")).to_be_visible()
        expect(page).to_have_url(ORIGIN + "/friends")


def test_revocation_closes_creation_and_preserves_draft_after_login(
    browser: Any, account: tuple[Client, dict[str, str]]
) -> None:
    client, credentials = account
    with browser.new_context() as context:
        use_session(context, client)
        page = context.new_page()
        page.goto(ORIGIN)
        page.locator("#create-team-button").click()
        page.locator("#team-name").fill("Preserved team")
        page.locator('.game-choice[data-game="dota2"]').click()
        assert client.post("/api/v1/auth/logout").status_code == 204
        expect(page.locator("#create-dialog")).to_be_hidden(timeout=12000)
        expect(page.locator(".main-nav")).to_be_hidden()
        expect(page.locator("#auth-dialog")).to_be_visible()
        sign_in(page, credentials)
        expect(page.locator("#create-dialog")).to_be_visible()
        expect(page.locator("#team-name")).to_have_value("Preserved team")
        expect(page.locator('input[name="game_code"][value="dota2"]')).to_be_checked()


def test_expired_session_closes_private_page_and_login_returns_to_it(browser: Any) -> None:
    origin = "http://127.0.0.1:18096"
    with compose_project(
        settings={
            "WEB_PORT": "18096",
            "WEB_ALLOWED_ORIGIN": origin,
            "SESSION_TTL_SECONDS": "5",
        }
    ) as stack:
        stack.run("up", "--build", "--detach", "--wait", "--wait-timeout", "90")
        with (
            Client(
                base_url=origin,
                headers={"Origin": origin, "X-CSRF-Protection": "1"},
                trust_env=False,
                timeout=12,
            ) as client,
            browser.new_context() as context,
        ):
            credentials = create_account(client)
            use_session(context, client, origin)
            page = context.new_page()
            page.goto(origin + "/friends")
            expect(page.locator("#friends-panel")).to_be_visible()
            expect(page).to_have_url(origin + "/", timeout=15000)
            expect(page.locator("#friends-page")).to_be_hidden()
            expect(page.locator(".main-nav")).to_be_hidden()
            expect(page.locator("#auth-dialog")).to_be_visible()
            assert client.get("/api/v1/auth/session").status_code == 401
            sign_in(page, credentials)
            expect(page).to_have_url(origin + "/friends")
            expect(page.locator("#friends-panel")).to_be_visible()
