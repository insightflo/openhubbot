from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests.test_alerts_stream import SSEClient
from tests.test_broker_aliases import BROKER_PATH, REPO_ROOT, TOKEN, _create_legacy_db, _free_port

HUBBOT_NOTIFY_MUTED_KEY = "hubbot_notify_muted"


class HubBotNotifyMuteTests(unittest.TestCase):
    """Track M1: persisted notify_muted for the built-in virtual hubbot peer.

    HubBot never gets a `peers` row, so its notify_muted lives in the
    hub_settings key-value store and is surfaced through the synthesized
    `hubbot_peer` view of GET /api/peers, the alert peers list, and
    PATCH /api/peers/hubbot. The registered-peer `peers` array contract stays
    byte-identical (hubbot must never appear inside it).
    """

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "peers.db"
        _create_legacy_db(self.db_path)
        self.streams = []
        self.process = None
        self.start_broker()

    def start_broker(self, token=TOKEN):
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = dict(os.environ, CLAUDE_PEERS_PORT=str(self.port),
                   CLAUDE_PEERS_DB=str(self.db_path), CLAUDE_PEERS_HUB_TOKEN=token,
                   CLAUDE_PEERS_STALE_TIMEOUT_MS="60000")
        self.process = subprocess.Popen(["bun", str(BROKER_PATH)], cwd=REPO_ROOT,
                                        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.fail(f"broker exited: {self.process.communicate()!r}")
            try:
                with urllib.request.urlopen(self.base + "/health", timeout=0.2):
                    return
            except OSError:
                time.sleep(0.02)
        self.fail("broker did not become healthy")

    def stop_broker(self):
        if self.process:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    try:
                        self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
            try:
                self.process.communicate(timeout=1)
            except Exception:
                for pipe in (self.process.stdout, self.process.stderr):
                    if pipe is not None:
                        try:
                            pipe.close()
                        except Exception:
                            pass
            self.process = None

    def tearDown(self):
        for stream in self.streams:
            stream.close()
        self.stop_broker()
        self.tempdir.cleanup()

    def request(self, method, path, body=None, status=200):
        request_headers = {"Authorization": f"Bearer {TOKEN}"}
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data,
                                     headers=request_headers, method=method)
        try:
            response = urllib.request.urlopen(req, timeout=2)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            content = response.read()
            self.assertEqual(status, response.status, content)
            result_headers = response.headers
        if path.startswith("/api/"):
            self.assertEqual("no-store", result_headers.get("Cache-Control"))
        return json.loads(content)

    def hubbot_peer(self):
        return self.request("GET", "/api/peers")["hubbot_peer"]

    def sql(self, query, args=()):
        with sqlite3.connect(self.db_path) as db:
            return db.execute(query, args).fetchall()

    def stored_mute_value(self):
        rows = self.sql("SELECT value FROM hub_settings WHERE key = ?", (HUBBOT_NOTIFY_MUTED_KEY,))
        return rows[0][0] if rows else None

    # --- defaults ---

    def test_default_hubbot_peer_is_unmuted_and_peers_array_unchanged(self) -> None:
        payload = self.request("GET", "/api/peers")
        # Exact registered-peers contract preserved: hubbot never rides inside it.
        self.assertEqual([], payload["peers"])
        hubbot = payload["hubbot_peer"]
        self.assertEqual("hubbot", hubbot["id"])
        self.assertEqual("hubbot", hubbot["role"])
        self.assertIs(False, hubbot["notify_muted"])
        # No persistence row until the first explicit write (default is false).
        self.assertIsNone(self.stored_mute_value())

    def test_alert_stream_default_hubbot_notify_muted_false(self) -> None:
        stream = SSEClient(f"{self.base}/api/stream?mode=alerts", headers={"Authorization": f"Bearer {TOKEN}"})
        self.streams.append(stream)
        ev, payload, _ = stream.next_event()
        self.assertEqual("alert_init", ev)
        hubbot = next(p for p in payload["peers"] if p["id"] == "hubbot")
        self.assertEqual({"id", "role", "notify_muted"}, set(hubbot.keys()))
        self.assertEqual("hubbot", hubbot["role"])
        self.assertIs(False, hubbot["notify_muted"])

    # --- mute / unmute round trip ---

    def test_patch_hubbot_notify_muted_persists_and_unmutes(self) -> None:
        patched = self.request("PATCH", "/api/peers/hubbot", {"notify_muted": True})
        self.assertEqual("hubbot", patched["id"])
        self.assertTrue(patched["ok"])
        self.assertIs(True, patched["notify_muted"])
        self.assertIs(True, self.hubbot_peer()["notify_muted"])
        self.assertEqual("1", self.stored_mute_value())

        # Persisted across a broker restart (hub_settings KV, not in-memory state).
        self.stop_broker()
        self.start_broker()
        self.assertIs(True, self.hubbot_peer()["notify_muted"])

        # Numeric 1/0 forms follow the same write contract as regular peer PATCH.
        patched = self.request("PATCH", "/api/peers/hubbot", {"notify_muted": 0})
        self.assertIs(False, patched["notify_muted"])
        self.assertIs(False, self.hubbot_peer()["notify_muted"])
        self.assertEqual("0", self.stored_mute_value())

        patched = self.request("PATCH", "/api/peers/hubbot", {"notify_muted": False})
        self.assertIs(False, patched["notify_muted"])
        self.assertIs(False, self.hubbot_peer()["notify_muted"])

    def test_alert_stream_reflects_hubbot_mute_after_patch(self) -> None:
        self.request("PATCH", "/api/peers/hubbot", {"notify_muted": True})
        stream = SSEClient(f"{self.base}/api/stream?mode=alerts", headers={"Authorization": f"Bearer {TOKEN}"})
        self.streams.append(stream)
        ev, payload, _ = stream.next_event()
        self.assertEqual("alert_init", ev)
        hubbot = next(p for p in payload["peers"] if p["id"] == "hubbot")
        self.assertIs(True, hubbot["notify_muted"])

    # --- validation ---

    def test_patch_hubbot_notify_muted_invalid_value_rejected(self) -> None:
        patched = self.request("PATCH", "/api/peers/hubbot", {"notify_muted": "yes"}, status=400)
        self.assertIn("error", patched)
        self.assertIs(False, self.hubbot_peer()["notify_muted"])
        self.assertIsNone(self.stored_mute_value())
        for bad in ("true", 2, None, [True]):
            self.request("PATCH", "/api/peers/hubbot", {"notify_muted": bad}, status=400)
        self.assertIs(False, self.hubbot_peer()["notify_muted"])
        self.assertIsNone(self.stored_mute_value())


if __name__ == "__main__":
    unittest.main()
