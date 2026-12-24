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


def _extract_js_block(html: str, start_marker: str, end_marker: str) -> str:
    start = html.index(start_marker)
    end = html.index(end_marker, start)
    return html[start:end]


def _extract_function_source(html: str, name: str) -> str:
    match = re.search(rf"(?:async\s+)?function\s+{re.escape(name)}\s*\(", html)
    if match is None:
        raise AssertionError(f"missing function {name}")
    start = match.start()
    open_paren = match.end() - 1
    paren_depth = 0
    close_paren = -1
    for pos in range(open_paren, len(html)):
        if html[pos] == "(":
            paren_depth += 1
        elif html[pos] == ")":
            paren_depth -= 1
            if paren_depth == 0:
                close_paren = pos
                break
    if close_paren < 0:
        raise AssertionError(f"unterminated parameter list for {name}")
    brace = html.index("{", close_paren)
    depth = 0
    for pos in range(brace, len(html)):
        if html[pos] == "{":
            depth += 1
        elif html[pos] == "}":
            depth -= 1
            if depth == 0:
                return html[start : pos + 1]
    raise AssertionError(f"unterminated function {name}")


def _run_bun_json(js_body: str) -> dict[str, Any]:
    bun = shutil.which("bun")
    if bun is None:
        raise unittest.SkipTest("bun is required for CEO inbox behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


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
            and (row.get("room_id") or "") == room_id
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

    def test_focus_approval_id_included_when_decide_list_is_capped(self) -> None:
        first = self._create_approval("oldest pending decision", target=self.ids["human"])
        self._create_approval("middle pending decision 1", target=self.ids["human"])
        self._create_approval("middle pending decision 2", target=self.ids["human"])
        newest = self._create_approval("newest pending decision", target=self.ids["human"])

        default = self._inbox(f"?limit=1&viewer_id={self.ids['human']}")
        self.assertEqual(default["counts"]["decide"], 4)
        self.assertEqual(len(default["decide"]), 1)
        self.assertEqual(default["decide"][0]["id"], first["id"])

        focused = self._inbox(
            f"?limit=1&viewer_id={self.ids['human']}&focus_approval_id={newest['id']}"
        )
        self.assertEqual(focused["counts"]["decide"], 4)
        self.assertEqual(len(focused["decide"]), 1)
        self.assertEqual(focused["decide"][0]["id"], newest["id"])
        self.assertEqual(focused["decide"][0]["key"], f"approval:{newest['id']}")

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


    def test_exact_task_lookup_api_and_direct_alias(self) -> None:
        _, created = self._req(
            "POST",
            "/api/tasks",
            {
                "title": "off-snapshot exact task",
                "description": "real task details",
                "status": "review",
                "priority": "high",
                "assignees": [self.ids["bot_a"]],
            },
            expected=201,
        )
        task = created["task"]

        for path in (f"/api/tasks/{task['id']}", f"/tasks/{task['id']}"):
            with self.subTest(path=path, authenticated=False):
                status, payload = self._req("GET", path, authenticated=False)
                self.assertEqual(status, 401)
                self.assertEqual(payload.get("error"), "unauthorized")
            with self.subTest(path=path, authenticated=True):
                status, payload = self._req("GET", path)
                self.assertEqual(status, 200, payload)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["task"]["id"], task["id"])
                self.assertEqual(payload["task"]["title"], "off-snapshot exact task")
                self.assertEqual(payload["task"]["description"], "real task details")
                self.assertEqual(payload["task"]["status"], "review")
                self.assertEqual(payload["task"]["priority"], "high")
                self.assertEqual(payload["task"]["assignees"], [self.ids["bot_a"]])

        for path in ("/api/tasks/999999", "/tasks/999999"):
            with self.subTest(path=path, missing=True):
                status, payload = self._req("GET", path)
                self.assertEqual(status, 404)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload.get("error"), "not_found")

    def test_exact_schedule_lookup_api_and_direct_alias(self) -> None:
        scheduled_at = _iso(datetime.now(timezone.utc) + timedelta(hours=3))
        _, created = self._req(
            "POST",
            "/api/schedules",
            {
                "bot_id": self.ids["bot_a"],
                "theme": "operations",
                "title": "exact schedule lookup",
                "why": "real operational reason",
                "details": "real schedule details",
                "scheduled_at": scheduled_at,
                "duration_min": 45,
            },
            expected=201,
        )
        schedule = created["schedule"]

        for path in (f"/api/schedules/{schedule['id']}", f"/schedules/{schedule['id']}"):
            with self.subTest(path=path, authenticated=False):
                status, payload = self._req("GET", path, authenticated=False)
                self.assertEqual(status, 401)
                self.assertEqual(payload.get("error"), "unauthorized")
            with self.subTest(path=path, authenticated=True):
                status, payload = self._req("GET", path)
                self.assertEqual(status, 200, payload)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["schedule"]["id"], schedule["id"])
                self.assertEqual(payload["schedule"]["theme"], "operations")
                self.assertEqual(payload["schedule"]["title"], "exact schedule lookup")
                self.assertEqual(payload["schedule"]["why"], "real operational reason")
                self.assertEqual(payload["schedule"]["details"], "real schedule details")
                self.assertEqual(payload["schedule"]["duration_min"], 45)
                self.assertIsInstance(payload.get("bots"), list)
                self.assertIn(self.ids["bot_a"], [row.get("id") for row in payload["bots"]])

        for path in ("/api/schedules/999999", "/schedules/999999"):
            with self.subTest(path=path, missing=True):
                status, payload = self._req("GET", path)
                self.assertEqual(status, 404)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload.get("error"), "not_found")

    def _msg_cleared_at(self, msg_id: int) -> str | None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            row = conn.execute("SELECT unanswered_cleared_at FROM messages WHERE id = ?", (msg_id,)).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def test_clear_unanswered_scope_respond_direct_pending_and_outbound_preservation(self) -> None:
        direct_room = f"direct:{self.ids['bot_a']}"
        legacy_dm_id = self._send_message("legacy direct msg", room_id="", from_id=self.ids["bot_a"], to_id=self.ids["human"])
        explicit_dm_id = self._send_message("explicit direct msg", room_id=direct_room, from_id=self.ids["bot_a"], to_id=self.ids["human"])
        other_room_id = self._send_message("other room msg", room_id="grp:other", from_id=self.ids["bot_b"], to_id=self.ids["human"])
        outbound_id = self._send_message("human waiting on bot", room_id=direct_room, from_id=self.ids["human"], to_id=self.ids["bot_a"])
        pending_src_id = self._send_message("pending approval source", room_id=direct_room, from_id=self.ids["bot_a"], to_id=self.ids["human"])
        approval = self._create_approval(
            "preserve pending approval",
            target=self.ids["human"],
            room=direct_room,
            source_message_id=pending_src_id,
        )

        # Missing room_id and from_peer_id returns 400
        status, err_payload = self._req("POST", "/api/messages/clear-unanswered", {"scope": "respond"})
        self.assertEqual(status, 400)
        self.assertEqual(err_payload.get("error"), "scope_required")

        # Clear only direct:<bot_a> respond items for human
        _, res = self._req(
            "POST",
            "/api/messages/clear-unanswered",
            {"scope": "respond", "room_id": direct_room, "viewer_id": self.ids["human"]},
            expected=200,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["cleared"], 2)
        self.assertTrue(res.get("cleared_at"))

        # Legacy empty-room DM and explicit direct DM are cleared
        self.assertIsNotNone(self._msg_cleared_at(legacy_dm_id))
        self.assertIsNotNone(self._msg_cleared_at(explicit_dm_id))
        # Other room, outbound human->bot, and pending approval messages are preserved!
        self.assertIsNone(self._msg_cleared_at(other_room_id))
        self.assertIsNone(self._msg_cleared_at(outbound_id))
        self.assertIsNone(self._msg_cleared_at(pending_src_id))
        if approval.get("relay_message_id"):
            self.assertIsNone(self._msg_cleared_at(int(approval["relay_message_id"])))

        inbox = self._inbox(f"?viewer_id={self.ids['human']}")
        respond_peers = [row["peer_id"] for row in inbox["respond"]]
        self.assertNotIn(self.ids["bot_a"], respond_peers)
        self.assertIn(self.ids["bot_b"], respond_peers)
        self.assertEqual(inbox["counts"]["decide"], 1)

    def test_clear_unanswered_scope_all_respond_preserves_outbound_pending_and_other_viewers(self) -> None:
        m1 = self._send_message("dm for human1", room_id="", from_id=self.ids["bot_a"], to_id=self.ids["human"])
        m2 = self._send_message("grp for human1", room_id="grp:r1", from_id=self.ids["bot_b"], to_id=self.ids["human"])
        other_viewer_msg = self._send_message("grp for human2", room_id="grp:r2", from_id=self.ids["bot_a"], to_id=self.ids["human2"])
        outbound_id = self._send_message("outbound human1 to bot_a", room_id="grp:r1", from_id=self.ids["human"], to_id=self.ids["bot_a"])
        pending_src_id = self._send_message("pending approval msg", room_id="grp:r1", from_id=self.ids["bot_a"], to_id=self.ids["human"])
        approval = self._create_approval(
            "pending in all_respond test",
            target=self.ids["human"],
            room="grp:r1",
            source_message_id=pending_src_id,
        )

        _, res = self._req(
            "POST",
            "/api/messages/clear-unanswered",
            {"scope": "all_respond", "viewer_id": self.ids["human"]},
            expected=200,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["cleared"], 2)

        self.assertIsNotNone(self._msg_cleared_at(m1))
        self.assertIsNotNone(self._msg_cleared_at(m2))
        self.assertIsNone(self._msg_cleared_at(other_viewer_msg))
        self.assertIsNone(self._msg_cleared_at(outbound_id))
        self.assertIsNone(self._msg_cleared_at(pending_src_id))
        if approval.get("relay_message_id"):
            self.assertIsNone(self._msg_cleared_at(int(approval["relay_message_id"])))

        inbox_h1 = self._inbox(f"?viewer_id={self.ids['human']}")
        self.assertEqual(inbox_h1["counts"]["respond"], 0)
        inbox_h2 = self._inbox(f"?viewer_id={self.ids['human2']}")
        self.assertEqual(inbox_h2["counts"]["respond"], 1)

        _, res_again = self._req(
            "POST",
            "/api/messages/clear-unanswered",
            {"scope": "all_respond", "viewer_id": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(res_again["cleared"], 0)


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
            "decide: t('승인', 'Approve')",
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

    def test_more_tools_dot_surfaces_ceo_badge_and_close_restores_visible_menu_focus(self) -> None:
        sync_source = _extract_function_source(self.html, "syncMoreToolsDot")
        self.assertIn("$('ceoInboxBadge')", sync_source)
        self.assertIn("hasCeoInbox", sync_source)
        self.assertIn("Number(ceoText || 0) > 0 || ceoText.length > 0", sync_source)
        self.assertIn("dot.hidden = !(hasUpdate || hasActivity || hasCeoInbox || hasSharedStates);", sync_source)

        badge_source = _extract_function_source(self.html, "updateCeoInboxBadge")
        self.assertIn("if (typeof syncMoreToolsDot === 'function') syncMoreToolsDot();", badge_source)

        close_source = _extract_function_source(self.html, "closeCeoInboxDrawer")
        self.assertIn("focusTarget.offsetParent === null", close_source)
        self.assertIn("$('mobileMenuBtn')", close_source)
        self.assertIn("$('moreToolsBtn')", close_source)
        self.assertIn("window.innerWidth", close_source)
        self.assertIn("<= 760", close_source)
        self.assertLess(close_source.index("$('mobileMenuBtn')"), close_source.index("focusTarget.focus()"))
        self.assertLess(close_source.index("$('moreToolsBtn')"), close_source.index("focusTarget.focus()"))


class CeoInboxDashboardBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def _sources(self, names: list[str]) -> str:
        return "\n\n".join(_extract_function_source(self.html, name) for name in names)

    def _build_revision_draft_harness(self) -> str:
        mini_dom = r"""
class MiniClassList {
 constructor(owner) { this.owner = owner; }
 _values() { return new Set((this.owner.className || '').split(/\s+/).filter(Boolean)); }
 _write(values) { this.owner.className = [...values].join(' '); }
 add(...names) { const values = this._values(); for (const name of names) values.add(name); this._write(values); }
 remove(...names) { const values = this._values(); for (const name of names) values.delete(name); this._write(values); }
 contains(name) { return this._values().has(name); }
 toggle(name, force) { const values = this._values(); const next = force === undefined ? !values.has(name) : Boolean(force); if (next) values.add(name); else values.delete(name); this._write(values); return next; }
}
class MiniNode {
 constructor(tag, ownerDocument) {
  this.tagName = String(tag).toUpperCase();
  this.ownerDocument = ownerDocument;
  this.parentNode = null;
  this.childNodes = [];
  this.attributes = {};
  this.dataset = {};
  this.listeners = {};
  this.className = '';
  this.id = '';
  this.hidden = false;
  this.textContent = '';
  this.value = '';
  this.title = '';
  this.type = '';
  this.placeholder = '';
  this.selectionStart = null;
  this.selectionEnd = null;
 }
 get classList() { if (!this._classList) this._classList = new MiniClassList(this); return this._classList; }
 append(...nodes) {
  for (const node of nodes) {
   if (!node) continue;
   if (node.parentNode) node.parentNode.childNodes = node.parentNode.childNodes.filter(row => row !== node);
   node.parentNode = this;
   this.childNodes.push(node);
  }
 }
 appendChild(node) { this.append(node); return node; }
 replaceChildren(...nodes) {
  for (const child of this.childNodes) child.parentNode = null;
  this.childNodes = [];
  this.append(...nodes);
 }
 setAttribute(name, value) {
  const textValue = String(value);
  this.attributes[name] = textValue;
  if (name === 'id') this.id = textValue;
 }
 getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 click() {
  const event = { target: this, key: null, stopPropagation() {}, preventDefault() {} };
  for (const fn of [...(this.listeners.click || [])]) fn(event);
 }
 focus() { this.ownerDocument.activeElement = this; }
 setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
 querySelectorAll(selector) { return querySelectorAllFrom(this, selector); }
 querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
class MiniDocument {
 constructor() { this.childNodes = []; this.activeElement = null; }
 createElement(tag) { return new MiniNode(tag, this); }
 append(...nodes) {
  for (const node of nodes) {
   node.parentNode = this;
   this.childNodes.push(node);
  }
 }
 querySelectorAll(selector) { return querySelectorAllFrom(this, selector); }
 querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
 getElementById(id) { return descendants(this).find(node => node.id === id) || null; }
}
function descendants(root, out = []) {
 for (const child of root.childNodes || []) {
  out.push(child);
  descendants(child, out);
 }
 return out;
}
function matchesSimple(node, simple) {
 let rest = simple.trim();
 if (!rest) return false;
 if (rest[0] === '#') {
  const match = /^#([A-Za-z0-9_-]+)/.exec(rest);
  if (!match || node.id !== match[1]) return false;
  rest = rest.slice(match[0].length);
 } else if (rest[0] === '.') {
  const match = /^\.([A-Za-z0-9_-]+)/.exec(rest);
  if (!match || !node.classList.contains(match[1])) return false;
  rest = rest.slice(match[0].length);
 } else {
  const match = /^([A-Za-z][A-Za-z0-9-]*)/.exec(rest);
  if (!match || node.tagName.toLowerCase() !== match[1].toLowerCase()) return false;
  rest = rest.slice(match[0].length);
 }
 while (rest.startsWith('[')) {
  const match = /^\[([A-Za-z0-9_-]+)(?:="([^"]*)")?\]/.exec(rest);
  if (!match) return false;
  const actual = node.getAttribute(match[1]);
  if (actual === null || (match[2] !== undefined && actual !== match[2])) return false;
  rest = rest.slice(match[0].length);
 }
 return rest.length === 0;
}
function querySelectorAllFrom(root, selector) {
 const parts = selector.trim().split(/\s+/).filter(Boolean);
 let current = [root];
 for (const part of parts) {
  const found = [];
  for (const base of current) {
   for (const node of descendants(base)) {
    if (matchesSimple(node, part) && !found.includes(node)) found.push(node);
   }
  }
  current = found;
 }
 return current;
}
const document = new MiniDocument();
globalThis.document = document;
function domNode(tag, id = '', className = '') {
 const node = document.createElement(tag);
 if (id) { node.id = id; node.setAttribute('id', id); }
 if (className) node.className = className;
 return node;
}
const openBtn = domNode('button', 'openCeoInboxBtn');
openBtn.append(domNode('span', 'openCeoInboxLabel'), domNode('span', 'ceoInboxBadge'));
const drawer = domNode('aside', 'ceoInboxDrawer');
drawer.append(domNode('h2', 'ceoInboxTitle'), domNode('p', 'ceoInboxSub'), domNode('button', 'ceoInboxClose'));
const tabs = domNode('div', 'ceoInboxTabs');
for (const lane of ['decide', 'unblock', 'respond', 'activity']) {
 const tab = domNode('button', '', 'ceo-inbox-tab');
 tab.setAttribute('data-lane', lane);
 const label = domNode('span', '', 'ceo-inbox-tab-label');
 const countId = 'ceoInboxCount' + lane[0].toUpperCase() + lane.slice(1);
 tab.append(label, domNode('span', countId));
 tabs.append(tab);
}
const list = domNode('div', 'ceoInboxList');
const empty = domNode('div', 'ceoInboxEmpty');
empty.hidden = true;
drawer.append(tabs, list, empty, domNode('div', 'ceoInboxStatus'));
document.append(openBtn, drawer);
"""
        parts = [
            mini_dom,
            "globalThis.requestAnimationFrame = cb => { cb(); return 1; };",
            "const $ = id => document.getElementById(id);",
            "const t = (ko, en) => ko;",
            "const text = value => value == null ? '' : String(value);",
            "const num = value => { const n = Number(value); return Number.isFinite(n) ? n : 0; };",
            "const el = (tag, className, content) => { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = String(content); return node; };",
            "let lang = 'ko';",
            "function mePeer() { return { id: 'human1' }; }",
            "function status() {}",
            "async function submitApprovalDecision() {}",
            "async function submitApprovalCancel() {}",
            self._sources(["approvalStatusInfo", "renderApprovalCard"]),
            "const ceoInboxState = { lane: 'decide', data: null, loading: false, open: true, refreshTimer: null, refreshInFlight: null };",
            self._sources([
                "ceoInboxViewerId",
                "ceoInboxFmtTime",
                "updateCeoInboxBadge",
                "syncCeoInboxText",
                "ceoInboxCounts",
                "renderCeoInboxTabs",
                "ceoInboxReasonLabel",
                "ceoInboxItemButton",
                "ceoInboxApprovalDrafts",
                "captureCeoInboxApprovalDrafts",
                "restoreCeoInboxApprovalDrafts",
                "renderCeoInboxItems",
                "renderCeoInbox",
                "refreshCeoInbox",
                "scheduleCeoInboxRefresh",
            ]),
            r"""
let inboxPayload = null;
async function api() { return JSON.parse(JSON.stringify(inboxPayload)); }
function inboxData(rows) {
 return {
  ok: true,
  generated_at: '2026-12-15T12:00:00Z',
  counts: { decide: rows.length, unblock: 0, respond: 0, activity: 0, total_action: rows.length },
  decide: rows,
  unblock: [], respond: [], activity: [],
 };
}
function approvalRow() {
 return { id: 77, title: 'Launch approval', summary: 'Please decide', status: 'pending', options: [] };
}
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const results = {};
inboxPayload = inboxData([approvalRow()]);
ceoInboxState.data = inboxData([approvalRow()]);
renderCeoInbox();
let card = document.querySelector('#ceoInboxList .kt-approval-card');
const revise = card.querySelector('.kt-approval-revise');
revise.click();
let input = card.querySelector('.kt-approval-note-input');
input.value = 'please revise';
input.focus();
input.setSelectionRange(2, 7);
const firstInput = input;
inboxPayload = inboxData([approvalRow()]);
scheduleCeoInboxRefresh(0);
await sleep(30);
card = document.querySelector('#ceoInboxList .kt-approval-card');
input = card ? card.querySelector('.kt-approval-note-input') : null;
const editor = card ? card.querySelector('.kt-approval-note-editor') : null;
results.sameData = {
 cardCount: document.querySelectorAll('#ceoInboxList .kt-approval-card').length,
 inputRecreated: input !== firstInput,
 noteOpen: Boolean(editor && !editor.hidden),
 noteValue: input ? input.value : null,
 focused: document.activeElement === input,
 selectionStart: input ? input.selectionStart : null,
 selectionEnd: input ? input.selectionEnd : null,
};
inboxPayload = inboxData([]);
scheduleCeoInboxRefresh(0);
await sleep(30);
results.resolved = {
 cardCount: document.querySelectorAll('#ceoInboxList .kt-approval-card').length,
 draftCount: ceoInboxState.approvalDrafts ? ceoInboxState.approvalDrafts.size : 0,
};
console.log(JSON.stringify(results));
""",
        ]
        return "\n\n".join(parts)

    def test_revision_draft_visibility_value_focus_and_cleanup_survive_silent_refresh(self) -> None:
        result = _run_bun_json(self._build_revision_draft_harness())
        same = result["sameData"]
        self.assertEqual(same["cardCount"], 1)
        self.assertTrue(same["inputRecreated"])
        self.assertTrue(same["noteOpen"])
        self.assertEqual(same["noteValue"], "please revise")
        self.assertTrue(same["focused"])
        self.assertEqual(same["selectionStart"], 2)
        self.assertEqual(same["selectionEnd"], 7)
        self.assertEqual(result["resolved"], {"cardCount": 0, "draftCount": 0})

    def _build_exact_record_harness(self) -> str:
        return "\n\n".join([
            "const calls = { api: [], toast: [], board: [], focus: [], inspector: [], scheduleInspector: [], loadSchedules: 0 };",
            "let displayed = { tasks: [] };",
            "let inspectorTaskId = null;",
            "let ceoInboxPinnedTask = null;",
            "const ceoInboxState = { open: true };",
            "const $ = () => null;",
            "const t = (ko, en) => ko;",
            "const text = value => value == null ? '' : String(value);",
            "globalThis.requestAnimationFrame = cb => { cb(); return 1; };",
            "function boardTasks() { return displayed && Array.isArray(displayed.tasks) ? displayed.tasks : []; }",
            "function showToast(message, kind) { calls.toast.push({ message, kind }); }",
            "function setBoardMode() { calls.board.push(true); }",
            "function focusBoardTask(id) { calls.focus.push(Number(id)); }",
            "function openTaskInspector(id) { calls.inspector.push(Number(id)); }",
            "function openScheduleInspector(item) { calls.scheduleInspector.push(JSON.parse(JSON.stringify(item))); }",
            "const scheduleState = { bots: [], schedules: [] };",
            "function getScheduleState() { return scheduleState; }",
            "async function loadSchedules() { calls.loadSchedules += 1; scheduleState.bots = [{ id: 'bot-fallback', name: 'Fallback Bot' }]; }",
            "let taskReply = null; let scheduleReply = null; let failTask = false; let failSchedule = false;",
            "async function api(path) { calls.api.push(path); if (path.startsWith('/api/tasks/')) { if (failTask) throw Object.assign(new Error('missing'), { status: 404 }); return { ok: true, task: taskReply }; } if (path.startsWith('/api/schedules/')) { if (failSchedule) throw Object.assign(new Error('missing'), { status: 404 }); return { ok: true, schedule: scheduleReply.schedule, bots: scheduleReply.bots }; } return { ok: true }; }",
            self._sources(["closeCeoInboxDrawer", "openCeoInboxTask", "openCeoInboxSchedule", "openCeoInboxActivity"]),
            r"""
const results = {};
async function reset() {
 calls.api.length = 0; calls.toast.length = 0; calls.board.length = 0; calls.focus.length = 0; calls.inspector.length = 0; calls.scheduleInspector.length = 0; calls.loadSchedules = 0;
 displayed = { tasks: [] };
 scheduleState.bots = [];
 scheduleState.schedules = [];
 failTask = false; failSchedule = false;
 ceoInboxState.open = true;
}
await reset();
taskReply = { id: 121, title: 'oldest off-snapshot review', status: 'review', assignees: ['bot-a'] };
await openCeoInboxTask({ id: 121, kind: 'task', title: 'oldest off-snapshot review' });
results.unblockTask = {
 api: [...calls.api], merged: displayed.tasks.map(row => row.id), focus: [...calls.focus], inspector: [...calls.inspector], boardCalls: calls.board.length,
};
await reset();
taskReply = { id: 122, title: 'activity off-snapshot task', status: 'review', assignees: ['bot-a'] };
await openCeoInboxActivity({ id: 122, kind: 'task', title: 'activity off-snapshot task' });
results.activityTask = {
 api: [...calls.api], merged: displayed.tasks.map(row => row.id), focus: [...calls.focus], inspector: [...calls.inspector], boardCalls: calls.board.length,
};
await reset();
failTask = true;
await openCeoInboxActivity({ id: 999, kind: 'task', title: 'missing task' });
results.missingTask = {
 api: [...calls.api], toast: [...calls.toast], focus: [...calls.focus], inspector: [...calls.inspector], boardCalls: calls.board.length, drawerOpen: ceoInboxState.open,
};
await reset();
scheduleReply = {
 schedule: { id: 55, bot_id: 'bot-a', theme: 'real theme', title: 'exact out-of-page schedule', why: 'real why', details: 'real details', scheduled_at: '2026-12-16T01:00:00Z', duration_min: 45, status: 'pending' },
 bots: [{ id: 'bot-a', name: 'Bot A' }],
};
await openCeoInboxSchedule({ id: 55, kind: 'schedule', title: 'inbox stale copy', reason: 'wakeup_max_reached' });
results.scheduleDirect = {
 api: [...calls.api], bots: scheduleState.bots.map(row => row.id), loadSchedules: calls.loadSchedules,
 opened: [...calls.scheduleInspector],
};
await reset();
scheduleReply = {
 schedule: { id: 56, bot_id: 'bot-b', theme: 'fallback theme', title: 'fallback bot schedule', why: 'why', details: '', scheduled_at: '2026-12-16T02:00:00Z', duration_min: 30, status: 'pending' },
 bots: undefined,
};
await openCeoInboxSchedule({ id: 56, kind: 'schedule' });
results.scheduleBotsFallback = {
 bots: scheduleState.bots.map(row => row.id), loadSchedules: calls.loadSchedules, openedId: calls.scheduleInspector[0] && calls.scheduleInspector[0].id,
};
await reset();
failSchedule = true;
scheduleReply = { schedule: null, bots: [] };
await openCeoInboxSchedule({ id: 999, kind: 'schedule', reason: 'wakeup_max_reached' });
results.missingSchedule = {
 api: [...calls.api], toast: [...calls.toast], openedCount: calls.scheduleInspector.length, drawerOpen: ceoInboxState.open,
};
console.log(JSON.stringify(results));
""",
        ])

    def test_off_snapshot_tasks_and_exact_schedules_are_loaded_without_fabrication(self) -> None:
        result = _run_bun_json(self._build_exact_record_harness())
        unblock = result["unblockTask"]
        self.assertEqual(unblock["api"], ["/api/tasks/121"])
        self.assertEqual(unblock["merged"], [121])
        self.assertEqual(unblock["focus"], [121])
        self.assertEqual(unblock["inspector"], [121])
        self.assertEqual(unblock["boardCalls"], 1)

        activity = result["activityTask"]
        self.assertEqual(activity["api"], ["/api/tasks/122"])
        self.assertEqual(activity["merged"], [122])
        self.assertEqual(activity["focus"], [122])
        self.assertEqual(activity["inspector"], [122])
        self.assertEqual(activity["boardCalls"], 1)

        missing_task = result["missingTask"]
        self.assertEqual(missing_task["api"], ["/api/tasks/999"])
        self.assertEqual(missing_task["toast"][0]["message"], "업무를 불러올 수 없습니다.")
        self.assertEqual(missing_task["focus"], [])
        self.assertEqual(missing_task["inspector"], [])
        self.assertEqual(missing_task["boardCalls"], 0)
        self.assertTrue(missing_task["drawerOpen"])

        direct = result["scheduleDirect"]
        self.assertEqual(direct["api"], ["/api/schedules/55"])
        self.assertEqual(direct["bots"], ["bot-a"])
        self.assertEqual(direct["loadSchedules"], 0)
        self.assertEqual(len(direct["opened"]), 1)
        opened = direct["opened"][0]
        self.assertEqual(opened["id"], 55)
        self.assertEqual(opened["theme"], "real theme")
        self.assertEqual(opened["why"], "real why")
        self.assertEqual(opened["duration_min"], 45)

        fallback = result["scheduleBotsFallback"]
        self.assertEqual(fallback["bots"], ["bot-fallback"])
        self.assertEqual(fallback["loadSchedules"], 1)
        self.assertEqual(fallback["openedId"], 56)

        missing_schedule = result["missingSchedule"]
        self.assertEqual(missing_schedule["api"], ["/api/schedules/999"])
        self.assertEqual(missing_schedule["toast"][0]["message"], "일정을 불러올 수 없습니다.")
        self.assertEqual(missing_schedule["openedCount"], 0)
        self.assertTrue(missing_schedule["drawerOpen"])

    def _build_gate3_r2_harness(self) -> str:
        mini_dom = r"""
class MiniClassList {
 constructor(owner) { this.owner = owner; }
 _values() { return new Set((this.owner.className || '').split(/\s+/).filter(Boolean)); }
 _write(values) { this.owner.className = [...values].join(' '); }
 add(...names) { const values = this._values(); for (const name of names) values.add(name); this._write(values); }
 remove(...names) { const values = this._values(); for (const name of names) values.delete(name); this._write(values); }
 contains(name) { return this._values().has(name); }
 toggle(name, force) { const values = this._values(); const next = force === undefined ? !values.has(name) : Boolean(force); if (next) values.add(name); else values.delete(name); this._write(values); return next; }
}
class MiniNode {
 constructor(tag, ownerDocument) {
  this.tagName = String(tag).toUpperCase();
  this.ownerDocument = ownerDocument;
  this.parentNode = null;
  this.childNodes = [];
  this.attributes = {};
  this.listeners = {};
  this.className = '';
  this.id = '';
  this.hidden = false;
  this.disabled = false;
  this.open = false;
  this.textContent = '';
  this.value = '';
  this.type = '';
 }
 get classList() { if (!this._classList) this._classList = new MiniClassList(this); return this._classList; }
 append(...nodes) {
  for (const node of nodes) {
   if (!node) continue;
   if (node.parentNode && node.parentNode.childNodes) node.parentNode.childNodes = node.parentNode.childNodes.filter(row => row !== node);
   node.parentNode = this;
   this.childNodes.push(node);
  }
 }
 appendChild(node) { this.append(node); return node; }
 replaceChildren(...nodes) {
  for (const child of this.childNodes) child.parentNode = null;
  this.childNodes = [];
  this.append(...nodes);
 }
 setAttribute(name, value) { this.attributes[name] = String(value); if (name === 'id') this.id = String(value); }
 getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 click() { const event = { target: this, preventDefault() {}, stopPropagation() {} }; return Promise.all((this.listeners.click || []).map(fn => fn(event))); }
 contains(node) {
  for (let cur = node && node.parentNode; cur; cur = cur.parentNode) {
   if (cur === this) return true;
  }
  return false;
 }
 focus() { this.ownerDocument.activeElement = this; }
 showModal() { this.open = true; }
 querySelectorAll() { return []; }
 querySelector() { return null; }
}
class MiniDocument {
 constructor() { this.activeElement = null; this.body = this.createElement('body'); }
 createElement(tag) { return new MiniNode(tag, this); }
 createTextNode(value) { return { textContent: String(value), parentNode: null }; }
}
const document = new MiniDocument();
globalThis.document = document;
const elements = new Map();
function ensureEl(id, tag = 'div') {
 if (!elements.has(id)) {
  const node = document.createElement(tag);
  node.id = String(id);
  elements.set(String(id), node);
 }
 return elements.get(String(id));
}
const $ = id => ensureEl(id);
"""
        delete_block = _extract_js_block(
            self.html,
            "if ($('taskInspectorDeleteBtn')) {",
            "if ($('taskInspectorFollowupForm')) {",
        )
        parts = [
            mini_dom,
            r"""
const calls = { api: [], toast: [], board: [], focus: [], scheduleInspector: [], loadSchedules: 0 };
const frameQueue = [];
globalThis.requestAnimationFrame = cb => { frameQueue.push(cb); return frameQueue.length; };
function drainFrames() {
 let count = 0;
 while (frameQueue.length) {
  const queued = frameQueue.splice(0);
  for (const cb of queued) { count += 1; cb(); }
 }
 return count;
}
const t = (ko, en) => ko;
const text = value => value == null ? '' : String(value);
const el = (tag, className, content) => { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = String(content); return node; };
let latest = null;
let displayed = { tasks: [] };
let paused = false;
let inspectorTaskId = null;
let inspectorEditDraft = null;
let ceoInboxPinnedTask = null;
let inspectorReturnFocus = null;
let lastKnownPendingApprovalIds = null;
let activeRoomId = 'all';
let boardOpen = false;
let scheduleOpen = false;
let boardAssigneeFilter = '';
let boardHighOnly = false;
let boardUnassignedOnly = false;
let boardHideDone = false;
let boardStatusFilter = '';
let boardSearchQuery = '';
let boardMobileStatus = '';
let boardMobilePicked = false;
let boardGroupBy = 'status';
let boardViewMode = 'board';
const ceoInboxState = { open: true };
const selectedTaskIds = { setSelected() {} };
globalThis.window = { confirm: () => true };
function normalize(data) { return data; }
function clearRecoveredRoomDeliveryFailures() {}
function shouldPlaySoundChime() { return false; }
function playNotificationChime() {}
function syncRecentMessagesIntoRoomCache() {}
function syncServerRooms() {}
let archivedGroupRoomIds = new Set();
function syncArchivedGroupRoomsFromPayload() { return false; }
function ensureHiddenTaskRoomPrefsLoaded() {}
function render() { if (boardOpen) renderBoard(); else renderTaskInspectorIfOpen(); }
function renderBoard() { renderTaskInspectorIfOpen(); }
function updateBoardBadge() {}
function setScheduleMode() {}
function markOnboardingMilestone() {}
function boardTasks() { return displayed && Array.isArray(displayed.tasks) ? displayed.tasks : []; }
function peers() { return []; }
function botPeers() { return []; }
function assignableBotsWithHubBot() { return []; }
function syncTaskInspectorSegPills() {}
function ensureInspectorDraft() { return null; }
function isMuted() { return false; }
function peerLabel(peer) { return String(peer && (peer.alias || peer.name || peer.id) || ''); }
function displayName(id) { return String(id || ''); }
function localHourMinute() { return ''; }
function relative() { return ''; }
function canSubmitTaskFollowup() { return false; }
function showToast(message, kind) { calls.toast.push({ message, kind }); }
async function refresh() {}
""",
            self._sources([
                "accept",
                "closeCeoInboxDrawer",
                "openCeoInboxTask",
                "openCeoInboxActivity",
                "openCeoInboxSchedule",
                "setBoardMode",
                "focusBoardTask",
                "closeTaskInspector",
                "renderTaskInspectorIfOpen",
                "openTaskInspector",
                "toDatetimeLocalString",
                "populateScheduleEditOptions",
                "syncScheduleEditDeferField",
                "openScheduleEditDialog",
            ]),
            delete_block,
            r"""
const scheduleState = { bots: [{ id: 'botA', alias: 'Bot A' }], themes: [], editingId: null };
function getScheduleState() { return scheduleState; }
async function loadSchedules() { calls.loadSchedules += 1; }
function openScheduleInspector(item) { calls.scheduleInspector.push(JSON.parse(JSON.stringify(item))); }
let taskReply = null;
let scheduleReply = null;
async function api(path, opts = {}) {
 const method = opts.method || 'GET';
 calls.api.push({ path, method });
 if (method === 'DELETE' && path.startsWith('/api/tasks/')) return { ok: true };
 if (path.startsWith('/api/tasks/')) return { ok: true, task: taskReply };
 if (path.startsWith('/api/schedules/')) return { ok: true, schedule: scheduleReply.schedule, bots: scheduleReply.bots };
 return { ok: true };
}
function cappedSnapshot() {
 return {
  tasks: Array.from({ length: 120 }, (_, idx) => ({ id: idx + 2, title: 'snapshot task ' + (idx + 2), status: 'queued' })),
  peers: [], approvals: [], recent_messages: [], rooms: [],
 };
}
function inspectorState() {
 return {
  inspectorTaskId,
  pinId: ceoInboxPinnedTask && Number(ceoInboxPinnedTask.id),
  pinTitle: ceoInboxPinnedTask && ceoInboxPinnedTask.title,
  hidden: $('taskInspectorDrawer').hidden,
  open: $('taskInspectorDrawer').classList.contains('open'),
 };
}
async function resetTaskScenario() {
 displayed = { tasks: [] };
 frameQueue.length = 0;
 inspectorTaskId = null;
 ceoInboxPinnedTask = null;
 inspectorReturnFocus = null;
 lastKnownPendingApprovalIds = null;
 activeRoomId = 'all';
 boardOpen = false;
 boardAssigneeFilter = '';
 boardHighOnly = false;
 boardUnassignedOnly = false;
 boardHideDone = false;
 boardStatusFilter = '';
 boardSearchQuery = '';
 boardMobileStatus = '';
 boardMobilePicked = false;
 $('taskInspectorDrawer').hidden = true;
 $('taskInspectorDrawer').classList.remove('open');
 $('taskInspectorId').value = '';
 taskReply = { id: 1, title: 'exact off-snapshot task', status: 'review', priority: 'high', assignees: ['botA'], updates: [] };
 ceoInboxState.open = true;
}
async function exerciseOffSnapshotLink(kind) {
 await resetTaskScenario();
 displayed = { tasks: [{ id: 2, title: 'already open task', status: 'in_progress', priority: 'normal', assignees: ['botA'], updates: [] }] };
 openTaskInspector(2);
 drainFrames();
 const alreadyOpen = inspectorState();
 const item = { id: 1, kind: 'task', title: 'inbox task' };
 if (kind === 'unblock') await openCeoInboxTask(item);
 else await openCeoInboxActivity(item);
 const queuedFrames = frameQueue.length;
 accept(cappedSnapshot());
 const beforeFrame = inspectorState();
 const drainedToOpen = drainFrames();
 const afterFrame = inspectorState();
 accept(cappedSnapshot());
 const afterPostOpenSnapshot = inspectorState();
 const fresh = cappedSnapshot();
 fresh.tasks.unshift({ ...taskReply, title: 'fresher snapshot title' });
 accept(fresh);
 const freshSnapshot = inspectorState();
 closeTaskInspector(false);
 const afterClose = inspectorState();
 return { alreadyOpen, queuedFrames, beforeFrame, drainedToOpen, afterFrame, afterPostOpenSnapshot, freshSnapshot, afterClose };
}
async function exerciseDelete() {
 await resetTaskScenario();
 await openCeoInboxTask({ id: 1, kind: 'task', title: 'inbox task' });
 drainFrames();
 accept(cappedSnapshot());
 const snapshotHasTask1 = boardTasks().some(row => Number(row.id) === 1);
 const beforeDelete = inspectorState();
 await $('taskInspectorDeleteBtn').click();
 return {
  snapshotHasTask1,
  beforeDelete,
  afterDelete: inspectorState(),
  deleteCalls: calls.api.filter(row => row.method === 'DELETE').map(row => row.path),
 };
}
const results = {};
scheduleReply = {
 schedule: { id: 55, bot_id: 'botB', theme: 'ops', title: 'bot B exact schedule', why: 'why', details: '', scheduled_at: '2026-12-16T01:00:00Z', duration_min: 45, status: 'pending' },
 bots: [{ id: 'botA', alias: 'Bot A' }, { id: 'botB', alias: 'Bot B' }],
};
await openCeoInboxSchedule({ id: 55, kind: 'schedule', title: 'inbox schedule' });
const optionValuesAfterInboxOpen = $('schedEditBot').childNodes.map(row => row.value);
openScheduleEditDialog(calls.scheduleInspector[0]);
results.schedule = {
 stateBots: scheduleState.bots.map(row => row.id),
 optionValuesAfterInboxOpen,
 optionValues: $('schedEditBot').childNodes.map(row => row.value),
 selectedBot: $('schedEditBot').value,
 dialogOpen: $('scheduleEditDialog').open,
 loadSchedules: calls.loadSchedules,
 openedBot: calls.scheduleInspector[0] && calls.scheduleInspector[0].bot_id,
};
scheduleState.bots = [{ id: 'botA', alias: 'Bot A' }];
populateScheduleEditOptions();
const staleEmptyBotOptionValues = $('schedEditBot').childNodes.map(row => row.value);
scheduleReply = {
 schedule: { id: 56, bot_id: 'botA', theme: 'ops', title: 'empty bot list schedule', why: 'why', details: '', scheduled_at: '2026-12-16T03:00:00Z', duration_min: 30, status: 'pending' },
 bots: [],
};
const loadSchedulesBeforeEmpty = calls.loadSchedules;
await openCeoInboxSchedule({ id: 56, kind: 'schedule', title: 'empty bot list inbox schedule' });
results.emptyBots = {
 staleOptionValues: staleEmptyBotOptionValues,
 stateBots: scheduleState.bots.map(row => row.id),
 optionValues: $('schedEditBot').childNodes.map(row => row.value),
 loadSchedulesDelta: calls.loadSchedules - loadSchedulesBeforeEmpty,
 openedId: calls.scheduleInspector[calls.scheduleInspector.length - 1] && calls.scheduleInspector[calls.scheduleInspector.length - 1].id,
};
results.unblock = await exerciseOffSnapshotLink('unblock');
results.activity = await exerciseOffSnapshotLink('activity');
results.deleteCase = await exerciseDelete();
console.log(JSON.stringify(results));
""",
        ]
        return "\n\n".join(parts)

    def test_schedule_bot_options_refresh_even_with_stale_nonempty_cache(self) -> None:
        result = _run_bun_json(self._build_gate3_r2_harness())["schedule"]
        self.assertEqual(result["stateBots"], ["botA", "botB"])
        self.assertIn("botB", result["optionValuesAfterInboxOpen"])
        self.assertIn("botB", result["optionValues"])
        self.assertEqual(result["selectedBot"], "botB")
        self.assertTrue(result["selectedBot"])
        self.assertTrue(result["dialogOpen"])
        self.assertEqual(result["openedBot"], "botB")
        self.assertEqual(result["loadSchedules"], 0)

    def test_empty_schedule_bot_response_clears_stale_cache(self) -> None:
        result = _run_bun_json(self._build_gate3_r2_harness())["emptyBots"]
        self.assertIn("botA", result["staleOptionValues"])
        self.assertEqual(result["stateBots"], [])
        self.assertNotIn("botA", result["optionValues"])
        self.assertEqual(result["optionValues"], [""])
        self.assertEqual(result["loadSchedulesDelta"], 0)
        self.assertEqual(result["openedId"], 56)

    def test_off_snapshot_inbox_tasks_open_while_another_inspector_is_already_open(self) -> None:
        result = _run_bun_json(self._build_gate3_r2_harness())
        for lane in ("unblock", "activity"):
            with self.subTest(lane=lane):
                scenario = result[lane]
                self.assertEqual(scenario["alreadyOpen"]["inspectorTaskId"], 2)
                self.assertEqual(scenario["alreadyOpen"]["pinId"], 2)
                self.assertTrue(scenario["alreadyOpen"]["open"])
                self.assertGreaterEqual(scenario["queuedFrames"], 1)
                self.assertIsNone(scenario["beforeFrame"]["inspectorTaskId"])
                self.assertEqual(scenario["beforeFrame"]["pinId"], 1)
                self.assertTrue(scenario["beforeFrame"]["hidden"])
                self.assertGreaterEqual(scenario["drainedToOpen"], 2)
                self.assertEqual(scenario["afterFrame"]["inspectorTaskId"], 1)
                self.assertFalse(scenario["afterFrame"]["hidden"])
                self.assertTrue(scenario["afterFrame"]["open"])
                self.assertEqual(scenario["afterPostOpenSnapshot"]["inspectorTaskId"], 1)
                self.assertFalse(scenario["afterPostOpenSnapshot"]["hidden"])
                self.assertTrue(scenario["afterPostOpenSnapshot"]["open"])
                self.assertEqual(scenario["freshSnapshot"]["pinTitle"], "fresher snapshot title")
                self.assertIsNone(scenario["afterClose"]["inspectorTaskId"])
                self.assertIsNone(scenario["afterClose"]["pinId"])

    def test_off_snapshot_pinned_task_delete_survives_capped_snapshot(self) -> None:
        result = _run_bun_json(self._build_gate3_r2_harness())
        delete_case = result["deleteCase"]
        self.assertFalse(delete_case["snapshotHasTask1"])
        self.assertEqual(delete_case["beforeDelete"]["inspectorTaskId"], 1)
        self.assertTrue(delete_case["beforeDelete"]["open"])
        self.assertEqual(delete_case["deleteCalls"], ["/api/tasks/1"])
        self.assertIsNone(delete_case["afterDelete"]["inspectorTaskId"])
        self.assertIsNone(delete_case["afterDelete"]["pinId"])
        self.assertTrue(delete_case["afterDelete"]["hidden"])

        delete_calls = list(re.finditer(r"api\('/api/tasks/'[\s\S]{0,80}?method:\s*'DELETE'", self.html))
        self.assertGreaterEqual(len(delete_calls), 3)
        for match in delete_calls:
            cleanup_window = self.html[match.start() : match.start() + 400]
            self.assertIn("ceoInboxPinnedTask", cleanup_window)

    def test_clear_all_respond_button_and_open_messenger_room_auto_clear(self) -> None:
        self.assertIn('id="ceoInboxClearAllRespondBtn"', self.html)
        self.assertIn("ceo-inbox-respond-row", self.html)
        self.assertIn("ceo-inbox-respond-clear", self.html)
        self.assertIn("t('모두 확인함', 'Clear all')", self.html)
        self.assertIn("t('확인함', 'Dismiss')", self.html)

        fns = [
            _extract_function_source(self.html, name)
            for name in (
                "ceoInboxFmtTime",
                "updateCeoInboxBadge",
                "syncCeoInboxText",
                "ceoInboxCounts",
                "renderCeoInboxTabs",
                "ceoInboxItemButton",
                "ceoInboxApprovalDrafts",
                "captureCeoInboxApprovalDrafts",
                "restoreCeoInboxApprovalDrafts",
                "renderCeoInboxItems",
                "renderCeoInbox",
                "clearCeoInboxRespondItem",
                "clearAllCeoInboxRespond",
                "initCeoInbox",
                "openMessengerRoom",
            )
        ]
        harness = "\n\n".join(
            [
                """
class MiniNode {
 constructor(tag, className = '', id = '') {
  this.tagName = String(tag).toUpperCase();
  this.className = className;
  this.id = id;
  this.textContent = '';
  this.hidden = false;
  this.disabled = false;
  this.open = false;
  this.attrs = {};
  this.dataset = {};
  this.childNodes = [];
  this.listeners = {};
  this.classList = {
   add: (...cls) => {
    const s = new Set(this.className.split(/\\s+/).filter(Boolean));
    for (const c of cls) s.add(c);
    this.className = [...s].join(' ');
   },
   remove: (...cls) => {
    const s = new Set(this.className.split(/\\s+/).filter(Boolean));
    for (const c of cls) s.delete(c);
    this.className = [...s].join(' ');
   },
   contains: (c) => this.className.split(/\\s+/).includes(c),
  };
 }
 setAttribute(k, v) { this.attrs[k] = String(v); }
 getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
 append(...nodes) { for (const n of nodes) if (n) this.childNodes.push(n); }
 replaceChildren(...nodes) { this.childNodes = []; this.append(...nodes); }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 click() { for (const fn of this.listeners.click || []) fn({ preventDefault() {}, stopPropagation() {} }); }
 querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
 querySelectorAll(sel) {
  const cls = sel.startsWith('.') ? sel.slice(1) : null;
  const out = [];
  const walk = (node) => {
   for (const child of node.childNodes || []) {
    if (cls && child.className && child.className.split(/\\s+/).includes(cls)) out.push(child);
    walk(child);
   }
  };
  walk(this);
  return out;
 }
 showModal() { this.open = true; }
 focus() {}
}
const nodes = new Map();
for (const id of [
 'ceoInboxDrawer', 'ceoInboxTitle', 'ceoInboxSub', 'ceoInboxClose',
 'ceoInboxRespondBar', 'ceoInboxClearAllRespondBtn', 'ceoInboxList',
 'ceoInboxEmpty', 'ceoInboxStatus', 'ceoInboxBadge', 'openCeoInboxBtn',
 'openCeoInboxLabel', 'ceoInboxCountDecide', 'ceoInboxCountUnblock',
 'ceoInboxCountRespond', 'ceoInboxCountActivity', 'messengerDialog', 'ktmInput'
]) {
 nodes.set(id, new MiniNode('div', '', id));
}
const $ = (id) => nodes.get(id) || null;
const document = {
 activeElement: null,
 querySelector: () => null,
 querySelectorAll: () => [],
 addEventListener: () => {},
};
const el = (tag, cls, txt) => {
 const n = new MiniNode(tag, cls || '');
 if (txt !== undefined && txt !== null) n.textContent = String(txt);
 return n;
};
let lang = 'ko';
const t = (ko, en) => (lang === 'en' ? en : ko);
const text = (v) => (v == null ? '' : String(v));
const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
const ceoInboxState = { lane: 'decide', data: null, loading: false, open: false, refreshTimer: null, refreshInFlight: null };
const ceoInboxViewerId = () => 'human1';
const apiCalls = [];
const toasts = [];
let refreshCount = 0;
async function api(path, opts = {}) {
 apiCalls.push({ path, method: opts.method || 'GET', body: opts.body ? JSON.parse(opts.body) : null });
 return { ok: true, cleared: 2 };
}
function showToast(msg, kind = 'ok') { toasts.push({ msg, kind }); }
async function refreshCeoInbox() { refreshCount += 1; }
function scheduleCeoInboxRefresh() {}
function openCeoInboxRespond() {}
function renderApprovalCard() { return new MiniNode('div', 'kt-approval-card'); }
// Minimal stubs for openMessengerRoom
let activeRoomId = 'all';
let ktmRoomOpenNonce = 0;
let ktmUnansweredJumpState = {};
let ktmUnansweredAutoJumpedNonce = 0;
let messengerGeom = null;
const HUBBOT_ROOM_ID = 'direct:hubbot';
const closePairPopover = () => {};
const closeHostPopover = () => {};
const clearRoomUnreadDivider = () => {};
const syncRoomDraftOnSwitch = () => {};
const hideGroupEditor = () => {};
const closeMentionMenu = () => {};
const clearKtmReply = () => {};
const isMobileViewport = () => false;
const renderMessenger = () => {};
const renderMessengerRooms = () => {};
const renderMessengerMain = () => {};
const markActiveRoomReadOnLeave = () => {};
const maybeSeedHubBotWelcome = async () => {};
const roomConfig = () => ({ type: 'direct' });
""",
                *fns,
                """
initCeoInbox();
ceoInboxState.data = {
 counts: { decide: 0, unblock: 0, respond: 2, activity: 0, total_action: 2 },
 decide: [],
 unblock: [],
 respond: [
  { key: 'respond:botA:', peer_id: 'botA', peer_alias: 'Bot A', room_id: '', count: 2, oldest_sent_at: '2026-01-01T00:00:00Z', preview: 'hello from botA' },
  { key: 'respond:botB:grp:team', peer_id: 'botB', peer_alias: 'Bot B', room_id: 'grp:team', count: 1, oldest_sent_at: '2026-01-01T00:01:00Z', preview: 'hello from botB' },
 ],
 activity: [],
};
renderCeoInbox();
const hiddenInDecide = $('ceoInboxClearAllRespondBtn').hidden;

ceoInboxState.lane = 'respond';
renderCeoInbox();
const shownInRespond = !$('ceoInboxClearAllRespondBtn').hidden;
const koClearAllText = $('ceoInboxClearAllRespondBtn').textContent;
const rows = $('ceoInboxList').querySelectorAll('.ceo-inbox-respond-row');
const firstRowChildren = rows[0].childNodes.map(n => n.className);
const firstRowClearTextKo = rows[0].querySelector('.ceo-inbox-respond-clear').textContent;

// Click per-item dismiss on botA (room_id="")
rows[0].querySelector('.ceo-inbox-respond-clear').click();
await new Promise(r => setTimeout(r, 10));

// Click Clear All button
$('ceoInboxClearAllRespondBtn').click();
await new Promise(r => setTimeout(r, 10));

// Auto-clear on openMessengerRoom for matching direct:botA (normalizes room_id="")
openMessengerRoom('direct:botA');
await new Promise(r => setTimeout(r, 10));

// Zero API calls for room with no respond items
const callsBeforeUnmatched = apiCalls.length;
openMessengerRoom('grp:no-respond');
await new Promise(r => setTimeout(r, 10));
const callsAfterUnmatched = apiCalls.length;

// Switch to EN and verify zero Hangul
lang = 'en';
renderCeoInbox();
const enClearAllText = $('ceoInboxClearAllRespondBtn').textContent;
const enClearItemText = $('ceoInboxList').querySelector('.ceo-inbox-respond-clear').textContent;

// Empty respond hides Clear All button
ceoInboxState.data.respond = [];
renderCeoInbox();
const hiddenWhenEmpty = $('ceoInboxClearAllRespondBtn').hidden;

console.log(JSON.stringify({
 hiddenInDecide,
 shownInRespond,
 koClearAllText,
 enClearAllText,
 firstRowChildren,
 firstRowClearTextKo,
 enClearItemText,
 hiddenWhenEmpty,
 apiCalls,
 callsBeforeUnmatched,
 callsAfterUnmatched,
 refreshCount,
 toasts,
}));
""",
            ]
        )
        result = _run_bun_json(harness)
        self.assertTrue(result["hiddenInDecide"])
        self.assertTrue(result["shownInRespond"])
        self.assertEqual(result["koClearAllText"], "모두 확인함")
        self.assertEqual(result["enClearAllText"], "Clear all")
        self.assertEqual(result["firstRowChildren"], ["ceo-inbox-item", "ceo-inbox-respond-clear"])
        self.assertEqual(result["firstRowClearTextKo"], "확인함")
        self.assertEqual(result["enClearItemText"], "Dismiss")
        self.assertNotRegex(result["enClearAllText"], r"[가-힣]")
        self.assertNotRegex(result["enClearItemText"], r"[가-힣]")
        self.assertTrue(result["hiddenWhenEmpty"])
        self.assertEqual(result["callsBeforeUnmatched"], result["callsAfterUnmatched"])
        self.assertGreaterEqual(result["refreshCount"], 3)
        self.assertEqual(len(result["toasts"]), 1)

        bodies = [call["body"] for call in result["apiCalls"]]
        self.assertEqual(
            bodies[0],
            {"scope": "respond", "room_id": "direct:botA", "from_peer_id": "botA", "viewer_id": "human1"},
        )
        self.assertEqual(
            bodies[1],
            {"scope": "all_respond", "viewer_id": "human1"},
        )
        self.assertEqual(
            bodies[2],
            {"scope": "respond", "room_id": "direct:botA", "viewer_id": "human1"},
        )


if __name__ == "__main__":
    unittest.main()
