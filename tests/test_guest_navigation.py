import os
from collections.abc import Iterator
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from conftest import ComposeStack, compose_project
from httpx2 import Client
from test_tournament_entries import published_tournament

from services.match_service.fixtures import CreateBracket, SnapshotTeam, draw

browser_api = pytest.importorskip(
    "playwright.sync_api", reason="Browser checks require Playwright and Microsoft Edge"
)
expect = browser_api.expect
ORIGIN = "http://127.0.0.1:18095"


def capture_ui(page: Any, filename: str, selector: str | None = None) -> None:
    folder = os.environ.get("OPENTOURNAMENT_UI_CAPTURE")
    if not folder:
        return
    destination = Path(folder)
    destination.mkdir(parents=True, exist_ok=True)
    if not page.locator("dialog[open]").count():
        page.evaluate("window.scrollTo(0, 0)")
        page.evaluate(
            "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
        )
    if selector:
        shell = page.locator(".topbar,.sidebar")
        hidden = shell.evaluate_all("nodes => nodes.map(node => node.hidden)")
        shell.evaluate_all("nodes => nodes.forEach(node => node.hidden = true)")
        try:
            page.locator(selector).screenshot(
                path=str(destination / filename),
                animations="disabled",
            )
        finally:
            shell.evaluate_all(
                "(nodes, values) => nodes.forEach((node, i) => node.hidden = values[i])", hidden
            )
    else:
        page.screenshot(path=str(destination / filename), full_page=True, animations="disabled")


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


def test_owner_extends_and_cancels_tournament_on_its_page(
    browser: Any, account: tuple[Client, dict[str, str]]
) -> None:
    client, _ = account
    tournament_id = published_tournament(client, team_capacity=4)
    public = f"/api/v1/tournaments/{tournament_id}"
    original = client.get(public).json()
    deadline = datetime.fromisoformat(original["registration_deadline"]) + timedelta(hours=1)
    with browser.new_context(timezone_id="UTC", viewport={"width": 390, "height": 844}) as context:
        use_session(context, client)
        page = context.new_page()
        page.goto(ORIGIN + f"/tournaments/{tournament_id}")
        expect(page.locator("#edit-registration-schedule")).to_be_visible()
        page.locator("#edit-registration-schedule").click()
        page.locator("#extended-deadline").fill(deadline.strftime("%Y-%m-%dT%H:%M"))
        with page.expect_response(
            lambda response: response.url.endswith("/extend-registration")
        ) as saved:
            page.locator("#registration-schedule-form button[type=submit]").click()
        assert saved.value.status == 200, saved.value.text()
        expect(page.locator("#registration-schedule-form")).to_be_hidden()
        assert client.get(public).json()["starts_at"] == original["starts_at"]
        page.reload()
        expect(page.locator("#tournament-cancellation")).to_be_visible()
        expect(page.locator("#cancel-published-tournament")).to_be_hidden()
        page.locator("#tournament-cancellation summary").click()
        page.locator("#tournament-cancellation-input").fill("Not enough teams")
        page.locator("#cancel-published-tournament").click()
        expect(page.locator("#tournament-status")).to_have_text("Турнир отменён")
        expect(page.locator("#tournament-cancellation-reason")).to_contain_text("Not enough teams")
        for identifier in (
            "registration-schedule",
            "tournament-cancellation",
            "close-registration",
            "start-tournament",
        ):
            expect(page.locator("#" + identifier)).to_be_hidden()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.reload()
        expect(page.locator("#tournament-status")).to_have_text("Турнир отменён")


def test_other_player_has_no_tournament_management_controls(
    browser: Any, account: tuple[Client, dict[str, str]]
) -> None:
    owner, _ = account
    tournament_id = published_tournament(owner)
    with (
        Client(
            base_url=ORIGIN,
            headers={"Origin": ORIGIN, "X-CSRF-Protection": "1"},
            trust_env=False,
            timeout=12,
        ) as other,
        browser.new_context() as context,
    ):
        create_account(other)
        use_session(context, other)
        page = context.new_page()
        page.goto(ORIGIN + f"/tournaments/{tournament_id}")
        expect(page.locator("#tournament-content")).to_be_visible()
        expect(page.locator("#registration-schedule")).to_be_hidden()
        expect(page.locator("#tournament-cancellation")).to_be_hidden()


def test_tournament_cancellation_resumes_on_page_after_timeout(
    browser: Any, browser_stack: ComposeStack, account: tuple[Client, dict[str, str]]
) -> None:
    client, _ = account
    tournament_id = published_tournament(client)
    with browser.new_context() as context:
        use_session(context, client)
        page = context.new_page()
        page.goto(ORIGIN + f"/tournaments/{tournament_id}")
        expect(page.locator("#tournament-cancellation")).to_be_visible()
        page.locator("#tournament-cancellation summary").click()
        page.locator("#tournament-cancellation-input").fill("Not enough teams")
        browser_stack.run("pause", "registration")
        try:
            page.locator("#cancel-published-tournament").click()
            expect(page.locator("#tournament-status")).to_have_text("Отмена ожидает подтверждения")
            expect(page.locator("#cancel-published-tournament")).to_have_text("Завершить отмену")
            page.reload()
            expect(page.locator("#tournament-cancellation-input")).to_have_value("Not enough teams")
            expect(page.locator("#cancel-published-tournament")).to_be_visible()
            expect(page.locator("#start-tournament")).to_be_hidden()
        finally:
            browser_stack.run("unpause", "registration")
        page.locator("#cancel-published-tournament").click()
        expect(page.locator("#tournament-status")).to_have_text("Турнир отменён")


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


def another_web_player(users: ExitStack) -> tuple[Client, str]:
    client = users.enter_context(
        Client(
            base_url=ORIGIN,
            headers={"Origin": ORIGIN, "X-CSRF-Protection": "1"},
            trust_env=False,
            timeout=12,
        )
    )
    create_account(client)
    profile = client.get("/api/v1/auth/session").json()["user"]
    return client, str(profile["nickname"])


def test_organiser_launches_and_scores_real_tournament_in_browser(
    browser: Any,
    account: tuple[Client, dict[str, str]],
) -> None:
    owner, _ = account
    tournament_id = published_tournament(owner, team_capacity=4, name="Evening Cup")
    public = f"/api/v1/tournaments/{tournament_id}"
    with ExitStack() as users:
        for index in range(4):
            captain, _ = another_web_player(users)
            team = captain.post(
                "/api/v1/teams",
                json={
                    "name": f"Evening Squad {index + 1}",
                    "game_code": "cs2",
                },
            ).json()
            for _ in range(4):
                member, nickname = another_web_player(users)
                invitation = captain.post(
                    f"/api/v1/teams/{team['id']}/invitations",
                    json={
                        "nickname": nickname,
                    },
                )
                assert invitation.status_code == 201
                assert (
                    member.post(
                        f"/api/v1/invitations/{invitation.json()['id']}/decision",
                        json={
                            "decision": "accept",
                        },
                    ).status_code
                    == 200
                )
            entry = captain.post(f"{public}/entries", json={"team_id": team["id"]}).json()
            assert (
                owner.post(
                    f"{public}/entries/{entry['id']}/decision",
                    json={
                        "decision": "accept",
                    },
                ).status_code
                == 200
            )
        with browser.new_context() as context:
            use_session(context, owner)
            page = context.new_page()
            page.goto(ORIGIN + f"/tournaments/{tournament_id}")
            expect(page.locator("#accepted-teams-list li")).to_have_count(4)
            page.locator("#close-registration").click()
            expect(page.locator("#start-tournament")).to_be_visible()
            page.locator("#start-tournament").click()
            expect(page.locator("#tournament-status")).to_have_text("Турнир идёт")
            card = page.locator('[data-match-id="U1.1"]')
            card.get_by_role("button", name="Внести счёт").click()
            page.locator("#score-left").fill("2")
            page.locator("#score-right").fill("0")
            expect(page.locator("#score-preview")).to_contain_text("Победитель")
            page.locator("#score-submit").click()
            expect(page.locator("#score-dialog")).not_to_be_visible()
            expect(card).to_have_attribute("data-status", "completed")
            card.get_by_role("button", name="Исправить счёт").click()
            page.locator("#score-left").fill("0")
            page.locator("#score-right").fill("2")
            page.locator("#score-reason").fill("Исправлена ошибка при вводе")
            page.locator("#score-submit").click()
            expect(card.locator(".score-history")).to_be_visible()
            card.locator("summary").click()
            expect(card.locator(".score-history")).to_contain_text("2:0")
            expect(card.locator(".score-history")).to_contain_text("0:2")
            for width in (390, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                capture_ui(page, f"t025-tournament-{width}.png")


def test_friends_invitation_bell_and_chat_fit_mobile_screen(
    browser: Any,
    account: tuple[Client, dict[str, str]],
) -> None:
    owner, _ = account
    with ExitStack() as users:
        friend, nickname = another_web_player(users)
        submitted = owner.post("/api/v1/me/friend-requests", json={"nickname": nickname})
        assert submitted.status_code == 201, submitted.text
        pending = submitted.json()
        assert (
            friend.post(
                f"/api/v1/me/friend-requests/{pending['id']}/decision",
                json={
                    "decision": "accept",
                },
            ).status_code
            == 204
        )
        team = owner.post("/api/v1/teams", json={"name": "Warmup", "game_code": "valorant"}).json()
        with browser.new_context(viewport={"width": 390, "height": 844}) as context:
            use_session(context, owner)
            page = context.new_page()
            page.goto(ORIGIN + "/friends")
            expect(page.locator("#friend-list li")).to_have_count(1)
            page.locator("#friend-list").get_by_role("button").click()
            expect(page.locator("#chat-dialog")).to_be_visible()
            page.locator("#chat-text").fill("Готовы к турниру?")
            expect(page.locator("#chat-send")).to_be_enabled()
            page.locator("#chat-send").click()
            expect(page.locator("#chat-history")).to_contain_text("Готовы к турниру?")
            capture_ui(page, "t025-friends-chat.png")
            assert page.locator("#chat-dialog").evaluate(
                "node => node.scrollWidth <= node.clientWidth"
            )
            page.locator('[data-close="chat-dialog"]').click()
            page.goto(ORIGIN + f"/teams/{team['id']}")
            invite = page.locator("#invite-friend-list button")
            expect(invite).to_have_count(1)
            invite.click()
            expect(invite).to_have_class("friend-invite-action is-invited")
            expect(invite).to_be_disabled()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            capture_ui(page, "t025-team-invitation.png")
        with browser.new_context(viewport={"width": 390, "height": 844}) as context:
            use_session(context, friend)
            page = context.new_page()
            page.goto(ORIGIN + "/friends")
            page.locator("#inbox-toggle").click()
            expect(page.locator("#inbox-list")).to_contain_text("Warmup")
            assert page.locator("#inbox").evaluate("node => node.scrollWidth <= node.clientWidth")
            capture_ui(page, "t025-notifications.png")


def bracket_preview() -> dict[str, Any]:
    command = CreateBracket(
        snapshot_id=uuid4(),
        launch_id=uuid4(),
        team_capacity=32,
        bracket_format="double_elimination",
        match_best_of=3,
        final_best_of=5,
        teams=[
            SnapshotTeam(
                team_id=UUID(int=index + 1),
                team_name=f"Команда {index + 1:02} с длинным названием для проверки сетки",
                player_ids=[UUID(int=1000 + index * 5 + player) for player in range(5)],
            )
            for index in range(32)
        ],
    )
    view, _ = draw(uuid4(), command)
    return view.model_dump(mode="json")


def test_32_team_bracket_has_round_navigation_and_source_links(
    browser_stack: ComposeStack,
    browser: Any,
) -> None:
    with browser.new_context(
        viewport={"width": 390, "height": 844}, reduced_motion="reduce"
    ) as context:
        page = context.new_page()
        page.goto(ORIGIN)
        expect(page.locator("#guest-actions")).to_be_visible()
        page.evaluate(
            """async data => {
          const { renderBracket } = await import('/assets/bracket.js');
          const container = document.createElement('section');
          container.id = 'bracket-preview';
          document.querySelector('main').append(container);
          window.preview = data;
          renderBracket(container, data);
        }""",
            bracket_preview(),
        )
        preview = page.locator("#bracket-preview")
        upper = preview.get_by_label("Раунд — Верхняя сетка", exact=True)
        expect(upper).to_be_visible()
        upper.select_option("5")
        final = preview.locator('[data-match-id="U5.1"]')
        expect(final).to_be_visible()
        expect(preview.locator('[data-match-id="U1.1"]')).to_be_hidden()
        origin = final.get_by_role("button", name="Победитель U4.1", exact=True)
        origin.focus()
        origin.press("Enter")
        expect(upper).to_have_value("4")
        expect(preview.locator('[data-match-id="U4.1"]')).to_be_focused()
        page.evaluate("""async () => {
          const { renderBracket } = await import('/assets/bracket.js');
          renderBracket(document.querySelector('#bracket-preview'), window.preview);
        }""")
        expect(upper).to_have_value("4")
        preview.get_by_label("Раунд — Нижняя сетка", exact=True).select_option("8")
        expect(preview.locator('[data-match-id="L8.1"]')).to_be_visible()
        upper.focus()
        upper.press("Home")
        expect(upper).to_have_value("1")
        upper.press("End")
        expect(upper).to_have_value("5")
        upper.select_option("4")
        for width in (360, 390, 768, 1440):
            page.set_viewport_size({"width": width, "height": 900})
            page.evaluate(
                "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
            )
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width
            expect(preview.locator(".bracket-rounds")).to_have_count(3)
            assert preview.locator(".bracket-rounds").evaluate_all("""tracks => tracks.every(track => {
              const selected = track.querySelector('.is-selected').getBoundingClientRect();
              const bounds = track.getBoundingClientRect();
              return selected.left >= bounds.left - 1 && selected.right <= bounds.right + 1;
            })"""), width
        page.locator("#teams-page").evaluate("node => node.hidden = true")
        for width in (390, 1440):
            page.set_viewport_size({"width": width, "height": 1000})
            capture_ui(page, f"t025-bracket32-{width}.png", "#bracket-preview")
