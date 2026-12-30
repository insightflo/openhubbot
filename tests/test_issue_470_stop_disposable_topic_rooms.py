"""Issue #470 Phase 1 regression tests: stop disposable auto-created `task:*` topic rooms.

Verifies broker `POST /api/rooms` deduplication when `auto_created: true`:
1. Repeated auto-created `task:*` room requests with matching normalized title
   (case-insensitive, trimmed, ignoring `📋 #N` / `#N` prefixes) reuse the
   existing active `task:*` room instead of spawning duplicates, merging any
   newly added members.
2. Explicit manual room creation (`auto_created: false` or omitted) and
   distinct themes still create new rooms cleanly.
3. Completed or soft-deleted `task:*` rooms are NOT reused by subsequent
   auto-create requests.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-issue-470-topic-room-dedup-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Issue470DisposableTopicRoomDedupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "PEERS_SCHEDULE_WAKEUP_INTERVAL_MS": "0",
            }
        )
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Broker failed to start in time")

    def tearDown(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2.0)
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"raw": raw}
            return err.code, parsed

    def _register_bot(self, name: str, pid: int) -> str:
        status, reg = self._req(
            "POST",
            "/register",
            {
                "pid": pid,
                "cwd": "/tmp",
                "git_root": None,
                "tty": None,
                "summary": name,
                "logical_name": name,
            },
        )
        self.assertEqual(status, 200, reg)
        return str(reg["id"])

    def _rooms(self) -> dict[str, dict]:
        status, data = self._req("GET", "/api/rooms")
        self.assertEqual(status, 200, data)
        return {room["id"]: room for room in data["rooms"]}

    def test_auto_created_task_room_reuses_active_matching_title_and_preserves_explicit_creation(self) -> None:
        bot_a = self._register_bot("DedupBot470A", pid=47001)
        bot_b = self._register_bot("DedupBot470B", pid=47002)

        # 1. Initial auto-created task:* room creates cleanly with auto_created=True.
        status, first = self._req(
            "POST",
            "/api/rooms",
            {
                "id": "task:101",
                "name": "📋 #101 Shipmas Launch",
                "members": [bot_a],
                "auto_created": True,
            },
        )
        self.assertEqual(status, 201, first)
        self.assertEqual(first["id"], "task:101")
        self.assertIs(first["auto_created"], True)

        # 2. Second auto-created task:* room with same normalized title (different case,
        #    surrounding spaces, no emoji/prefix) reuses task:101 instead of creating task:102.
        status, reused = self._req(
            "POST",
            "/api/rooms",
            {
                "id": "task:102",
                "name": "  shipmas   LAUNCH  ",
                "members": [bot_b],
                "auto_created": True,
            },
        )
        self.assertEqual(status, 201, reused)
        self.assertEqual(reused["id"], "task:101")
        self.assertIn(bot_a, reused["members"])
        self.assertIn(bot_b, reused["members"])

        rooms = self._rooms()
        self.assertIn("task:101", rooms)
        self.assertNotIn("task:102", rooms)

        # 3. Distinct theme with auto_created=True still creates a new room cleanly.
        status, distinct = self._req(
            "POST",
            "/api/rooms",
            {
                "id": "task:103",
                "name": "Billing Migration",
                "members": [bot_a],
                "auto_created": True,
            },
        )
        self.assertEqual(status, 201, distinct)
        self.assertEqual(distinct["id"], "task:103")
        self.assertIs(distinct["auto_created"], True)

        # 4. Explicit manual creation (auto_created=False) with the same title still creates cleanly.
        status, explicit = self._req(
            "POST",
            "/api/rooms",
            {
                "id": "task:104",
                "name": "Shipmas Launch",
                "members": [bot_a],
                "auto_created": False,
            },
        )
        self.assertEqual(status, 201, explicit)
        self.assertEqual(explicit["id"], "task:104")
        self.assertIs(explicit["auto_created"], False)

        rooms = self._rooms()
        self.assertIn("task:101", rooms)
        self.assertIn("task:103", rooms)
        self.assertIn("task:104", rooms)
        self.assertNotIn("task:102", rooms)

    def test_auto_created_task_room_does_not_reuse_completed_or_deleted_rooms(self) -> None:
        bot = self._register_bot("LifecycleBot470", pid=47003)

        # Create active room, then complete it.
        status, created = self._req(
            "POST",
            "/api/rooms",
            {
                "id": "task:201",
                "name": "Weekly Ops Sync",
                "members": [bot],
                "auto_created": True,
            },
        )
        self.assertEqual(status, 201, created)

        encoded = urllib.parse.quote("task:201", safe="")
        status, patched = self._req("PATCH", f"/api/rooms/{encoded}", {"status": "completed"})
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched["status"], "completed")

        # Auto-creating the same title after completion must create a fresh active room.
        status, reopened = self._req(
            "POST",
            "/api/rooms",
            {
                "id": "task:202",
                "name": "weekly ops sync",
                "members": [bot],
                "auto_created": True,
            },
        )
        self.assertEqual(status, 201, reopened)
        self.assertEqual(reopened["id"], "task:202")
        self.assertEqual(reopened["status"], "active")

        # Delete task:202 -> next auto-create creates task:203 cleanly.
        encoded2 = urllib.parse.quote("task:202", safe="")
        status, deleted = self._req("DELETE", f"/api/rooms/{encoded2}")
        self.assertEqual(status, 200, deleted)

        status, after_delete = self._req(
            "POST",
            "/api/rooms",
            {
                "id": "task:203",
                "name": "Weekly Ops Sync",
                "members": [bot],
                "auto_created": True,
            },
        )
        self.assertEqual(status, 201, after_delete)
        self.assertEqual(after_delete["id"], "task:203")


if __name__ == "__main__":
    unittest.main()
