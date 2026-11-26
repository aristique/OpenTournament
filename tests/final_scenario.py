"""Explicit acceptance run: python -m pytest -q -s tests/final_scenario.py."""

import json
import math
import platform
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timedelta
from time import monotonic, perf_counter, sleep
from typing import Any

from conftest import ROOT, ComposeStack
from httpx2 import Client
from test_chats import confirm_friendship
from test_team_invitations import decision_url, player, send
from test_tournament_entries import published_tournament


@dataclass
class TeamAccount:
    team_id: str
    captain: Client
    nickname: str
    player_id: str


def container_sample(stack: ComposeStack) -> dict[str, Any]:
    identifiers = stack.run("ps", "--quiet", "--status", "running").splitlines()
    output = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}", *identifiers],
        cwd=ROOT,
        env=stack.environment,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    ).stdout
    factors = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}
    rows = []
    for line in output.splitlines():
        item = json.loads(line)
        assert item["Name"].startswith(stack.project + "-")
        memory = item["MemUsage"].split("/")[0].strip()
        parsed = re.fullmatch(r"([\d.]+)\s*(\w+)", memory)
        assert parsed is not None and parsed[2] in factors
        rows.append(
            {
                "service": item["Name"].removeprefix(stack.project + "-").removesuffix("-1"),
                "memory_mib": round(float(parsed[1]) * factors[parsed[2]] / 1024**2, 2),
                "cpu_percent": float(item["CPUPerc"].rstrip("%")),
            }
        )
    assert len(rows) == 10
    return {
        "containers": sorted(rows, key=lambda row: row["service"]),
        "total_memory_mib": round(sum(row["memory_mib"] for row in rows), 2),
    }


def check_database_roles(stack: ComposeStack) -> None:
    roles = "'tournament','identity','team','registration','chat','match','notification'"
    databases = "'tournament_db','identity_db','team_db','registration_db','chat_db','match_db','notification_db'"
    result = stack.run(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "postgres",
        "-d",
        "postgres",
        "-At",
        "-F",
        "|",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        f"SELECT r.rolname, d.datname, has_database_privilege(r.oid,d.oid,'CONNECT') "
        f"FROM pg_roles r CROSS JOIN pg_database d "
        f"WHERE r.rolname IN ({roles}) AND d.datname IN ({databases})",
    )
    rows = [line.split("|") for line in result.splitlines()]
    assert len(rows) == 49
    for role, database, permitted in rows:
        assert (permitted == "t") == (database == role + "_db")


def read_measurements(client: Client, paths: dict[str, str]) -> list[dict[str, Any]]:
    measurements = []
    for name, path in paths.items():
        for _ in range(5):
            assert client.get(path).status_code == 200

        def read_once(_: int, target: str = path) -> float:
            started = perf_counter()
            response = client.get(target)
            elapsed = perf_counter() - started
            assert response.status_code == 200, (target, response.status_code)
            return elapsed

        started = perf_counter()
        with ThreadPoolExecutor(max_workers=20) as workers:
            durations = sorted(workers.map(read_once, range(200)))
        measurements.append(
            {
                "endpoint": name,
                "requests": 200,
                "concurrency": 20,
                "errors": 0,
                "p95_ms": round(durations[math.ceil(0.95 * len(durations)) - 1] * 1000, 2),
                "max_ms": round(max(durations) * 1000, 2),
                "elapsed_seconds": round(perf_counter() - started, 3),
            }
        )
    return measurements


def complete_tournament(owner: Client, tournament: str, expected_matches: int) -> dict[str, Any]:
    public = f"/api/v1/tournaments/{tournament}"
    host = f"/api/v1/me/tournaments/{tournament}"
    played = 0
    while True:
        bracket = owner.get(f"{public}/bracket").json()
        if bracket["champion_id"]:
            break
        ready = [match for match in bracket["matches"] if match["status"] == "ready"]
        assert ready
        for match in ready:
            required = match["best_of"] // 2 + 1
            score = {"left_score": required, "right_score": 0, "expected_version": 0}
            if match["id"] == "GF":
                score.update(left_score=required - 1, right_score=required)
            saved = owner.put(f"{host}/matches/{match['id']}/result", json=score)
            assert saved.status_code == 200
            assert (
                owner.put(f"{host}/matches/{match['id']}/result", json=score).json() == saved.json()
            )
            played += 1
    assert played == expected_matches
    deadline = monotonic() + 30
    while owner.get(public).json()["status"] != "completed":
        assert monotonic() < deadline, "Tournament completion was not delivered"
        sleep(0.2)
    return {"played_matches": played, "champion_id": bracket["champion_id"]}


def test_public_scenario_and_local_measurements(stack: ComposeStack) -> None:
    report: dict[str, Any] = {
        "host_python": sys.version.split()[0],
        "host_system": platform.system(),
        "sampling": "docker stats memory, excluding the Docker VM and other projects",
        "data": {"users": 162, "players": 160, "teams": 32, "tournaments": 2, "game": "cs2"},
    }
    metadata = subprocess.run(
        ["docker", "info", "--format", "{{json .}}"],
        cwd=ROOT,
        env=stack.environment,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    docker = json.loads(metadata.stdout)
    report["docker"] = {
        key: docker[key] for key in ("ServerVersion", "NCPU", "MemTotal", "OSType", "Architecture")
    }
    report["idle"] = container_sample(stack)
    check_database_roles(stack)
    report["separate_database_roles"] = 7
    for service in (
        "tournament",
        "identity",
        "team",
        "registration",
        "chat",
        "match",
        "notification",
    ):
        with Client(base_url=stack.base_url(service), trust_env=False, timeout=10) as api:
            assert api.get("/health/ready").status_code == 200
            assert api.get("/docs").status_code == 200
            assert "/health/live" in api.get("/openapi.json").json()["paths"]

    with ExitStack() as users:
        owner, _, _ = users.enter_context(player(stack, "QA organiser"))
        outsider, _, _ = users.enter_context(player(stack, "QA spectator"))
        tournament = published_tournament(
            owner,
            name="Acceptance double 32",
            team_capacity=32,
            bracket_format="double_elimination",
            match_best_of=3,
            final_best_of=5,
        )
        public = f"/api/v1/tournaments/{tournament}"
        host = f"/api/v1/me/tournaments/{tournament}"
        accounts = []
        print("Preparing 32 complete teams through public HTTP", flush=True)
        for index in range(32):
            captain, nickname, identifier = users.enter_context(
                player(stack, f"QA captain {index}")
            )
            created = captain.post(
                "/api/v1/teams", json={"name": f"QA Squad {index + 1:02}", "game_code": "cs2"}
            )
            assert created.status_code == 201
            team = created.json()["id"]
            for member_index in range(4):
                member, nick, _ = users.enter_context(
                    player(stack, f"QA player {index} {member_index}")
                )
                invitation = send(captain, team, nick)
                assert (
                    member.post(decision_url(invitation), json={"decision": "accept"}).status_code
                    == 200
                )
            submitted = captain.post(f"{public}/entries", json={"team_id": team})
            assert submitted.status_code == 201
            accepted = owner.post(
                f"{public}/entries/{submitted.json()['id']}/decision", json={"decision": "accept"}
            )
            assert accepted.status_code == 200
            accounts.append(TeamAccount(team, captain, nickname, identifier))
            if index == 0:
                assert owner.post(f"{host}/close-registration", json={}).status_code == 409
            if (index + 1) % 8 == 0:
                print(f"Prepared {index + 1}/32 teams", flush=True)
        assert outsider.post(f"{host}/start", json={}).status_code == 404
        assert owner.post(f"{host}/close-registration", json={}).status_code == 200
        started = perf_counter()
        assert owner.post(f"{host}/start", json={}).status_code == 200
        report["launch_32_seconds"] = round(perf_counter() - started, 4)
        saved_draw = owner.get(f"{public}/bracket").json()
        assert len(saved_draw["matches"]) == 63
        assert owner.post(f"{host}/start", json={}).status_code == 200
        assert owner.get(f"{public}/bracket").json() == saved_draw
        report["reads"] = read_measurements(
            owner,
            {
                "catalogue": "/api/v1/tournaments",
                "tournament_32": public,
                "bracket_32": f"{public}/bracket",
            },
        )
        print("Measured 600 reads at concurrency 20", flush=True)

        first, second = accounts[:2]
        confirm_friendship(first.captain, second.captain, second.nickname)
        direct = first.captain.post("/api/v1/chats/direct", json={"friend_id": second.player_id})
        assert direct.status_code == 200
        chat = direct.json()
        assert datetime.fromisoformat(chat["expires_at"]) - datetime.fromisoformat(
            chat["created_at"]
        ) == timedelta(hours=24)
        messages = f"/api/v1/chats/direct/{chat['id']}/messages"
        assert first.captain.post(messages, json={"text": "Ready for the match"}).status_code == 201
        assert second.captain.get(messages).json()["messages"][0]["text"] == "Ready for the match"
        assert outsider.get(messages).status_code == 404
        team_messages = f"/api/v1/chats/teams/{first.team_id}/messages"
        posted = first.captain.post(team_messages, json={"text": "Squad ready"})
        assert posted.status_code == 201
        stored = posted.json()
        assert datetime.fromisoformat(stored["expires_at"]) - datetime.fromisoformat(
            stored["created_at"]
        ) == timedelta(days=7)
        assert outsider.get(team_messages).status_code == 404
        report["double_32"] = complete_tournament(owner, tournament, 63)
        print("Completed double elimination with 32 teams and a reset", flush=True)

        single = published_tournament(
            owner,
            name="Acceptance single 4",
            team_capacity=4,
            bracket_format="single_elimination",
            match_best_of=1,
            final_best_of=5,
        )
        for account in accounts[:4]:
            path = f"/api/v1/tournaments/{single}/entries"
            entry = account.captain.post(path, json={"team_id": account.team_id})
            assert entry.status_code == 201
            assert (
                owner.post(
                    f"{path}/{entry.json()['id']}/decision", json={"decision": "accept"}
                ).status_code
                == 200
            )
        assert (
            owner.post(f"/api/v1/me/tournaments/{single}/close-registration", json={}).status_code
            == 200
        )
        assert owner.post(f"/api/v1/me/tournaments/{single}/start", json={}).status_code == 200
        report["single_4"] = complete_tournament(owner, single, 3)
        deadline = monotonic() + 30
        while True:
            notifications = owner.get("/api/v1/notifications").json()["items"]
            results = {item["tournament_id"] for item in notifications if item["champion_name"]}
            if results == {tournament, single}:
                break
            assert monotonic() < deadline, "Result notifications were not delivered"
            sleep(0.2)
        report["result_notifications"] = len(results)
        report["after_workload"] = container_sample(stack)
        stack.run(
            "restart",
            "tournament",
            "identity",
            "team",
            "registration",
            "chat",
            "match",
            "notification",
        )
        for service in (
            "tournament",
            "identity",
            "team",
            "registration",
            "chat",
            "match",
            "notification",
        ):
            with Client(base_url=stack.base_url(service), trust_env=False, timeout=10) as api:
                stack.wait_for_ok(api, "/health/ready")
        assert owner.get("/api/v1/auth/session").status_code == 200
        assert owner.get(public).json()["status"] == "completed"
        assert (
            owner.get(f"{public}/bracket").json()["champion_id"]
            == report["double_32"]["champion_id"]
        )
        assert first.captain.get(team_messages).json()["messages"][0]["text"] == "Squad ready"
        report["restart_persistence"] = True
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
