"""Live-broker tests for the additive decision-first CEO inbox API and drawer."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
DASHBOARD_PATH = REPO_ROOT / "dashboard.html"
TOKEN = "test-ceo-inbox-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate: Callable[[], Any], timeout: float = 10.0, interval: float = 0.05, description: str = "condition"):
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # noqa: BLE001 - retry loop
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}: {last_error}")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_function_source(html: str, name: str) -> str:
    start = html.index(f"function {name}(")
    brace = html.index("{", start)
    depth = 0
    for pos in range(brace, len(html)):
        if html[pos] == "{":
            depth += 1
        elif html[pos] == "}":
            depth -= 1
            if depth == 0:
                return html[start : pos + 1]
    raise AssertionError(f"unterminated function {name}")


class LiveCeoInboxTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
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
                "PEERS_SCHEDULE_WAKEUP_MAX_COUNT": "3",
            }
        )
        for key in (
            "HUBBOT_PROVIDER",
            "HUBBOT_AUTH_TYPE",
            "HUBBOT_MODEL",
            "HUBBOT_BASE_URL",
            "HUBBOT_API_KEY",
            "HUBBOT_RUNTIME",
            "HUBBOT_RUST_URL",
            "HUBBOT_RUST_TIMEOUT_MS",
        ):
            env.pop(key, None)
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(self._health_ok, timeout=10.0, description="broker health")
        except Exception:
            self._stop_broker()
            raise
        self.ids = {
            "human": self._create_peer("Owner", "human"),
            "human2": self._create_peer("SecondOwner", "human"),
            "bot_a": self._create_peer("BotA", "bot"),
            "bot_b": self._create_peer("BotB", "bot"),
        }

    def tearDown(self) -> None:
        self._stop_broker()
        self.tmp.cleanup()

    def _stop_broker(self) -> None:
        if getattr(self, "broker", None) is not None and self.broker.poll() is None:
            self.broker.terminate()
            try:
                self.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait(timeout=2)

    def _health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _req(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        expected: int | None = None,
        authenticated: bool = True,
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {}
        if authenticated:
            headers["Authorization"] = f"Bearer {TOKEN}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            exc.close()
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        if expected is not None:
            self.assertEqual(status, expected, payload)
        return status, payload

    def _create_peer(self, alias: str, role: str) -> str:
        _, payload = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} test peer"},
            expected=201,
        )
        return str(payload["id"])

    def _create_approval(
        self,
        title: str,
        *,
        target: str | None = None,
        room: str = "",
        source_message_id: int | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "requester_id": self.ids["bot_a"],
            "target_human_id": target or self.ids["human"],
            "title": title,
            "summary": f"{title} summary",
        }
        if room:
            body["source_room_id"] = room
        if source_message_id is not None:
            body["source_message_id"] = source_message_id
        _, payload = self._req("POST", "/api/approvals", body, expected=201)
        return payload["approval"]

    def _send_message(self, text: str, *, room_id: str, to_id: str | None = None, from_id: str | None = None) -> int:
        _, payload = self._req(
            "POST",
            "/send-message",
            {
                "from_id": from_id or self.ids["bot_a"],
                "to_id": to_id or self.ids["human"],
                "text": text,
                "room_id": room_id,
            },
            expected=200,
        )
        self.assertTrue(payload.get("ok"), payload)
        _, listing = self._req("GET", "/api/messages?limit=200", expected=200)
        matches = [
            int(row["id"])
            for row in listing.get("messages", [])
            if row.get("text") == text
            and row.get("from_id") == (from_id or self.ids["bot_a"])
            and row.get("to_id") == (to_id or self.ids["human"])
            and row.get("room_id") == room_id
        ]
        self.assertTrue(matches, payload)
        return max(matches)

    def _inbox(self, query: str = "") -> dict[str, Any]:
        _, payload = self._req("GET", "/api/inbox" + query, expected=200)
        self.assertTrue(payload["ok"])
        return payload

    def _sqlite_execmany(self, sql: str, rows: list[tuple[Any, ...]]) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.executemany(sql, rows)
            conn.commit()
        finally:
            conn.close()

    def _insert_resolved_approvals(self, count: int) -> None:
        now = _iso(datetime.now(timezone.utc))
        rows = [
            (
                self.ids["bot_a"],
                "BotA",
                self.ids["human"],
                f"resolved approval {idx}",
                "already resolved",
                "approved",
                now,
                now,
            )
            for idx in range(count)
        ]
        self._sqlite_execmany(
            """INSERT INTO human_approvals (
                 requester_id, requester_alias, target_human_id, title, summary,
                 status, created_at, decided_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )


class CeoInboxApiTests(LiveCeoInboxTestCase):
    def test_api_and_direct_alias_auth_parity(self) -> None:
        for path in ("/api/inbox", "/inbox"):
            with self.subTest(path=path, authenticated=False):
                status, payload = self._req("GET", path, authenticated=False)
                self.assertEqual(status, 401)
                self.assertEqual(payload.get("error"), "unauthorized")
            with self.subTest(path=path, authenticated=True):
                status, payload = self._req("GET", path)
                self.assertEqual(status, 200, payload)
                self.assertTrue(payload["ok"])
                for key in ("generated_at", "counts", "decide", "unblock", "respond", "activity"):
                    self.assertIn(key, payload)
                for key in ("decide", "unblock", "respond", "activity", "total_action"):
                    self.assertIn(key, payload["counts"])

    def test_decide_exact_count_order_viewer_filter_and_respond_exclusion(self) -> None:
        room = "grp:ceo-inbox-decisions"
        first = self._create_approval("first pending decision", target=self.ids["human"])
        second_viewer = self._create_approval("second viewer decision", target=self.ids["human2"])
        source_message_id = self._send_message("approval source context", room_id=room)
        off_page = self._create_approval(
            "off-page pending decision",
            target=self.ids["human"],
            room=room,
            source_message_id=source_message_id,
        )
        normal_message_id = self._send_message("ordinary same-room follow-up", room_id=room)
        self._insert_resolved_approvals(55)

        inbox = self._inbox(f"?limit=1&viewer_id={self.ids['human']}")
        self.assertEqual(inbox["counts"]["decide"], 2)
        self.assertEqual(len(inbox["decide"]), 1)
        self.assertEqual(inbox["decide"][0]["id"], first["id"])
        self.assertEqual(inbox["decide"][0]["key"], f"approval:{first['id']}")
        self.assertNotIn(second_viewer["id"], [row["id"] for row in inbox["decide"]])
        self.assertGreaterEqual(inbox["decide"][0]["age_ms"], 0)
        self.assertEqual(
            inbox["counts"]["total_action"],
            inbox["counts"]["decide"] + inbox["counts"]["unblock"] + inbox["counts"]["respond"],
        )

        groups = [
            row for row in inbox["respond"]
            if row["peer_id"] == self.ids["bot_a"] and row["room_id"] == room
        ]
        self.assertEqual(len(groups), 1, inbox["respond"])
        group = groups[0]
        self.assertEqual(group["key"], f"respond:{self.ids['bot_a']}:{room}")
        self.assertEqual(group["count"], 1)
        self.assertEqual(group["oldest_message_id"], normal_message_id)
        self.assertIn("ordinary same-room follow-up", group["preview"])
        self.assertNotEqual(group["oldest_message_id"], source_message_id)
        self.assertNotEqual(group["oldest_message_id"], off_page["relay_message_id"])

        all_viewers = self._inbox("?limit=1")
        self.assertEqual(all_viewers["counts"]["decide"], 3)
        viewer_two = self._inbox(f"?limit=1&viewer_id={self.ids['human2']}")
        self.assertEqual(viewer_two["counts"]["decide"], 1)
        self.assertEqual(viewer_two["decide"][0]["id"], second_viewer["id"])

        _, decided = self._req(
            "POST",
            f"/api/approvals/{first['id']}/decide",
            {"decision": "approved", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(decided["approval"]["status"], "approved")
        after_decision = self._inbox(f"?limit=10&viewer_id={self.ids['human']}")
        remaining_ids = [row["id"] for row in after_decision["decide"]]
        self.assertNotIn(first["id"], remaining_ids)
        self.assertIn(off_page["id"], remaining_ids)

        status, repeated = self._req(
            "POST",
            f"/api/approvals/{first['id']}/decide",
            {"decision": "rejected", "decided_by": self.ids["human"]},
        )
        self.assertEqual(status, 409)
        self.assertEqual(repeated.get("error"), "already_decided")

    def test_unblock_review_overdue_tasks_and_wakeup_limit_schedules(self) -> None:
        now = datetime.now(timezone.utc)
        past = _iso(now - timedelta(days=1))
        future = _iso(now + timedelta(days=1))
        stamp = _iso(now)
        assignees = json.dumps([self.ids["bot_a"]])

        def task_row(title: str, status: str, due: str | None) -> tuple[Any, ...]:
            return (title, status, assignees, f"task:{title}", self.ids["bot_a"], stamp, stamp, due)

        self._sqlite_execmany(
            """INSERT INTO tasks (
                 title, status, assignees_json, room_id, created_by, created_at, updated_at, due_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                task_row("review task", "review", None),
                task_row("overdue queued task", "queued", past),
                task_row("overdue active task", "in_progress", past),
                task_row("future queued task", "queued", future),
                task_row("done overdue task", "done", past),
                task_row("cancelled overdue task", "cancelled", past),
                task_row("invalid blocked task", "blocked", past),
            ],
        )
        self._sqlite_execmany(
            """INSERT INTO bot_schedules (
                 bot_id, theme, title, why, details, scheduled_at, duration_min, status,
                 room_id, created_by, updated_by, created_at, updated_at, wakeup_count
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (self.ids["bot_a"], "ops", "wakeup max schedule", "", "", stamp, 30, "pending", "grp:sched", "hubbot", "hubbot", stamp, stamp, 3),
                (self.ids["bot_a"], "ops", "wakeup below max", "", "", stamp, 30, "pending", "grp:sched", "hubbot", "hubbot", stamp, stamp, 2),
                (self.ids["bot_a"], "ops", "done wakeup max", "", "", stamp, 30, "done", "grp:sched", "hubbot", "hubbot", stamp, stamp, 4),
            ],
        )

        inbox = self._inbox("?limit=50")
        by_key = {row["key"]: row for row in inbox["unblock"]}
        self.assertIn("task:1", by_key)
        self.assertIn("task:2", by_key)
        self.assertIn("task:3", by_key)
        self.assertIn("schedule:1", by_key)
        self.assertEqual(by_key["task:1"]["reason"], "review")
        self.assertEqual(by_key["task:2"]["reason"], "overdue")
        self.assertEqual(by_key["task:3"]["reason"], "overdue")
        self.assertEqual(by_key["schedule:1"]["reason"], "wakeup_max_reached")
        for absent in ("task:4", "task:5", "task:6", "task:7", "schedule:2", "schedule:3"):
            self.assertNotIn(absent, by_key)
        for row in inbox["unblock"]:
            for key in ("kind", "id", "title", "owner_id", "owner_alias", "room_id", "reason", "due_at", "updated_at"):
                self.assertIn(key, row)
        self.assertEqual(inbox["counts"]["unblock"], len(inbox["unblock"]))


class CeoInboxDashboardStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_drawer_is_independent_outside_messenger_and_scripts_stay_valid(self) -> None:
        scripts = _extract_scripts(self.html)
        self.assertEqual(len(scripts), 2, f"Expected exactly 2 inline scripts, got {len(scripts)}")
        node = shutil.which("node")
        if node is not None:
            for idx, script in enumerate(scripts):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, f"script[{idx}] failed node --check:\n{proc.stderr}")

        messenger = re.search(r"<dialog\b[^>]*id=\"messengerDialog\"[\s\S]*?</dialog>", self.html)
        self.assertIsNotNone(messenger)
        assert messenger is not None
        drawer_pos = self.html.index('id="ceoInboxDrawer"')
        self.assertGreater(drawer_pos, messenger.end())
        self.assertIn('id="openCeoInboxBtn"', self.html)
        self.assertIn('id="ceoInboxBadge"', self.html)
        self.assertIn('id="messengerUnread"', self.html)
        self.assertIn("setTxt('#openCeoInboxLabel', '인박스', 'Inbox')", self.html)
        self.assertNotEqual(
            self.html.index('id="ceoInboxBadge"'),
            self.html.index('id="messengerUnread"'),
        )
        for label in (
            "t('인박스', 'Inbox')",
            "t('결정', 'Decide')",
            "t('막힘', 'Unblock')",
            "t('회신', 'Respond')",
            "t('활동', 'Activity')",
        ):
            self.assertIn(label, self.html)
        self.assertNotIn("innerHTML", self.html)

    def test_open_close_drawer_does_not_touch_unread_or_approval_snapshot_state(self) -> None:
        for fn_name in ("openCeoInboxDrawer", "closeCeoInboxDrawer"):
            source = _extract_function_source(self.html, fn_name)
            for forbidden in ("updateUnreadBadge", "displayed.approvals", "msgSig"):
                self.assertNotIn(forbidden, source, f"{fn_name} must not touch {forbidden}")
        self.assertIn("renderApprovalCard({...item, status: item.status || 'pending'})", self.html)
        self.assertIn("scheduleCeoInboxRefresh();", self.html)
        self.assertIn("void refreshCeoInbox();", self.html)


if __name__ == "__main__":
    unittest.main()
