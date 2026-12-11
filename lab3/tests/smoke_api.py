"""Run the same black-box API checks against Compose and Kubernetes."""
import json
import os
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler

BASE_URL = os.environ.get("LAB3_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
OPENER = build_opener(ProxyHandler({}))


class GatewaySmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        deadline = time.monotonic() + 90
        last_error = "not ready"
        while time.monotonic() < deadline:
            try:
                with OPENER.open(f"{BASE_URL}/api/v1/games", timeout=5) as response:
                    if response.status == 200:
                        return
                    last_error = f"HTTP {response.status}"
            except (URLError, TimeoutError) as exc:
                last_error = str(exc)
            time.sleep(2)
        raise AssertionError(f"Gateway never became ready: {last_error}")

    def get_json(self, path, expected_status):
        try:
            response = OPENER.open(f"{BASE_URL}{path}", timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            self.assertEqual(response.status, expected_status, path)
            self.assertEqual(response.headers.get_content_type(), "application/json", path)
            self.assertTrue(response.headers.get("X-Request-ID"), path)
            return json.load(response)

    def test_games_catalog(self):
        games = self.get_json("/api/v1/games", 200)
        self.assertIsInstance(games, list)
        self.assertEqual({game["code"] for game in games}, {"cs2", "dota2", "valorant"})
        self.assertTrue(all(game["team_size"] == 5 for game in games))

    def test_public_tournaments(self):
        self.assertIsInstance(self.get_json("/api/v1/tournaments", 200), list)

    def test_anonymous_session(self):
        error = self.get_json("/api/v1/auth/session", 401)
        self.assertEqual(set(error), {"code", "message", "details", "request_id"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
