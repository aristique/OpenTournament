from datetime import UTC, datetime, timedelta
from uuid import uuid4

from conftest import ComposeStack
from httpx2 import Client
from test_team_invitations import player


def tournament_settings() -> dict[str, str | int]:
    deadline = datetime.now(UTC) + timedelta(days=2)
    return {
        "name": f"Weekend Cup {uuid4().hex[:8]}",
        "description": "Любительский турнир",
        "game_code": "cs2",
        "bracket_format": "double_elimination",
        "team_capacity": 8,
        "match_best_of": 3,
        "final_best_of": 5,
        "registration_deadline": deadline.isoformat(),
        "starts_at": (deadline + timedelta(hours=2)).isoformat(),
    }


def test_draft_is_private_until_owner_publishes(stack: ComposeStack) -> None:
    with (
        player(stack, "Organiser") as (owner, _, owner_id),
        player(stack, "Another organiser") as (other, _, _),
        Client(base_url=stack.base_url("web"), timeout=12, trust_env=False) as visitor,
    ):
        settings = tournament_settings()
        created = owner.post("/api/v1/tournaments", json=settings)
        assert created.status_code == 201
        draft = created.json()
        tournament_id = draft["id"]
        public_path = f"/api/v1/tournaments/{tournament_id}"
        private_path = f"/api/v1/me/tournaments/{tournament_id}"
        assert draft["status"] == "draft"
        assert draft["owner_id"] == owner_id
        assert visitor.get(public_path).status_code == 404
        assert visitor.get(private_path).status_code == 401
        assert other.get(private_path).status_code == 404
        assert other.post(f"{private_path}/publish", json={}).status_code == 404
        assert owner.get(private_path).json() == draft
        assert owner.get("/api/v1/me/tournaments").json() == [draft]
        publication = owner.post(f"{private_path}/publish", json={})
        assert publication.status_code == 200
        assert publication.json()["status"] == "registration_open"
        assert visitor.get(public_path).json() == publication.json()
        assert publication.json() in visitor.get("/api/v1/tournaments").json()


def test_owner_edits_rules_in_draft_and_publication_freezes_them(stack: ComposeStack) -> None:
    with (
        player(stack, "Organiser") as (owner, _, _),
        player(stack, "Another organiser") as (other, _, _),
    ):
        settings = tournament_settings()
        draft = owner.post("/api/v1/tournaments", json=settings).json()
        path = f"/api/v1/me/tournaments/{draft['id']}"
        revised = {
            **settings,
            "game_code": "dota2",
            "team_capacity": 32,
            "bracket_format": "single_elimination",
            "match_best_of": 1,
            "final_best_of": 5,
        }
        assert other.put(path, json=revised).status_code == 404
        updated = owner.put(path, json=revised)
        assert updated.status_code == 200
        assert updated.json()["team_capacity"] == 32
        assert updated.json()["match_best_of"] == 1
        assert updated.json()["final_best_of"] == 5
        assert updated.json()["game_code"] == "dota2"
        first = owner.post(f"{path}/publish", json={})
        assert first.status_code == 200
        assert owner.post(f"{path}/publish", json={}).json() == first.json()
        frozen = owner.put(path, json=settings)
        assert frozen.status_code == 409
        assert frozen.json()["code"] == "tournament_published"
        assert owner.get(f"/api/v1/tournaments/{draft['id']}").json() == first.json()


def test_validates_schedule_capacity_and_game(stack: ComposeStack) -> None:
    with player(stack, "Organiser") as (owner, _, _):
        settings = tournament_settings()
        path = "/api/v1/tournaments"
        for invalid in (
            {"team_capacity": 12},
            {"registration_deadline": settings["starts_at"]},
            {"starts_at": "2030-11-15T20:00:00"},
            {"final_best_of": 7},
            {"match_best_of": True},
            {"owner_id": str(uuid4())},
        ):
            assert owner.post(path, json={**settings, **invalid}).status_code == 422
        unknown = owner.post(path, json={**settings, "game_code": "unknown"})
        assert unknown.status_code == 404
        assert unknown.json()["code"] == "game_not_found"
        yesterday = datetime.now(UTC) - timedelta(days=1)
        expired = owner.post(
            path, json={**settings, "registration_deadline": yesterday.isoformat()}
        )
        assert expired.status_code == 201
        draft_path = f"/api/v1/me/tournaments/{expired.json()['id']}"
        rejected = owner.post(f"{draft_path}/publish", json={})
        assert rejected.status_code == 409
        assert rejected.json()["code"] == "registration_deadline_passed"
        assert owner.get(draft_path).json()["status"] == "draft"


def test_private_requests_require_session_and_browser_protection(stack: ComposeStack) -> None:
    with (
        player(stack, "Organiser") as (owner, _, _),
        Client(
            base_url=stack.base_url("web"),
            headers={"Origin": "http://127.0.0.1:8080"},
            timeout=12,
            trust_env=False,
        ) as visitor,
    ):
        path = "/api/v1/tournaments"
        settings = tournament_settings()
        assert visitor.post(path, json=settings).status_code == 401
        assert owner.post(path, json=settings, headers={"X-CSRF-Token": ""}).status_code == 403
        assert (
            owner.post(path, json=settings, headers={"Origin": "https://example.com"}).status_code
            == 403
        )
        response = owner.get("/api/v1/me/tournaments")
        assert response.json() == []
        assert response.headers["cache-control"] == "no-store"


def test_published_tournament_remains_visible_during_identity_outage(stack: ComposeStack) -> None:
    with player(stack, "Organiser") as (owner, _, _):
        created = owner.post("/api/v1/tournaments", json=tournament_settings())
        assert created.status_code == 201
        tournament_id = created.json()["id"]
        published = owner.post(f"/api/v1/me/tournaments/{tournament_id}/publish", json={})
        assert published.status_code == 200
        stack.run("pause", "identity")
        try:
            assert owner.get(f"/api/v1/tournaments/{tournament_id}").json() == published.json()
            unavailable = owner.get("/api/v1/me/tournaments")
            assert unavailable.status_code == 503
            assert unavailable.json()["code"] == "dependency_unavailable"
        finally:
            stack.run("unpause", "identity")
