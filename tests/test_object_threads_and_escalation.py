"""Live-broker regression tests for Huly A6/A7 object threads and escalation.

The suite intentionally exercises the real Bun broker against isolated temporary
SQLite databases.  It covers object-thread creation/routing, monotonic activity
catch-up, once-per-revision escalation, schema upgrade persistence, and the
static safety contract of the dashboard implementation.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
DASHBOARD_PATH = REPO_ROOT / "dashboard.html"
BOT_SCHEDULE_TEST_PATH = REPO_ROOT / "tests" / "test_bot_schedules.py"
TOKEN = "test-object-threads-token"

T_DUE = "2027-01-15T06:00:00Z"
T_WAKE_1 = "2027-01-15T06:01:00Z"
T_WAKE_2 = "2027-01-15T06:02:00Z"
T_WAKE_3 = "2027-01-15T06:03:00Z"
T_WAKE_4 = "2027-01-15T06:04:00Z"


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
        except Exception as exc:  # noqa: BLE001 - polling helper
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}: {last_error}")


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


class SSEClient:
    """Small threaded SSE reader so stream assertions cannot hang forever."""

    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        req = urllib.request.Request(url, headers=headers or {})
        self.resp = urllib.request.urlopen(req, timeout=5.0)
        self.events: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._closed = False
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self) -> None:
        event_name = ""
        data_lines: list[str] = []
        try:
            while not self._closed:
                raw = self.resp.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    if event_name or data_lines:
                        raw_data = "\n".join(data_lines)
                        try:
                            payload = json.loads(raw_data) if raw_data else {}
                        except json.JSONDecodeError:
                            payload = {"raw": raw_data}
                        self.events.put((event_name or "message", payload))
                    event_name = ""
                    data_lines = []
                    continue
                if line.startswith(":"):
                    continue
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
        except Exception:
            pass

    def next_event(self, timeout: float = 4.0) -> tuple[str, dict[str, Any]]:
        return self.events.get(timeout=timeout)

    def wait_event(self, name: str, predicate: Callable[[dict[str, Any]], bool] = lambda _p: True, timeout: float = 5.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            event, payload = self.next_event(timeout=max(0.1, deadline - time.time()))
            if event == name and predicate(payload):
                return payload
        raise AssertionError(f"timed out waiting for SSE event {name}")

    def close(self) -> None:
        self._closed = True
        try:
            self.resp.close()
        except Exception:
            pass


class ObjectThreadLiveTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.streams: list[SSEClient] = []
        self.broker: subprocess.Popen[Any] | None = None
        self._start_broker()

    def tearDown(self) -> None:
        for stream in self.streams:
            stream.close()
        self._stop_broker()
        self.tmp.cleanup()

    def _start_broker(self) -> None:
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
                "PEERS_SCHEDULE_WAKEUP_MAX_COUNT": "1",
                "PEERS_SCHEDULE_WAKEUP_COOLDOWN_MS": "0",
                "PEERS_SCHEDULE_WAKEUP_BOT_COOLDOWN_MS": "0",
                "PEERS_SCHEDULE_WAKEUP_DUPLICATE_TOPIC_COOLDOWN_MS": "0",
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

    def _stop_broker(self) -> None:
        if self.broker is not None and self.broker.poll() is None:
            self.broker.terminate()
            try:
                self.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait(timeout=2)
        self.broker = None

    def _restart_broker(self) -> None:
        self._stop_broker()
        self._start_broker()

    def _health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    def req(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        expected: int | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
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

    def sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return list(conn.execute(sql, params).fetchall())
        finally:
            conn.close()

    def sqlite_one(self, sql: str, params: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        rows = self.sqlite_all(sql, params)
        return rows[0] if rows else None

    def create_peer(self, alias: str, role: str = "bot") -> str:
        _, payload = self.req(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} test peer"},
            expected=201,
        )
        peer_id = str(payload["id"])
        if role != "human":
            self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (peer_id,))
        return peer_id

    def create_schedule(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "bot_id": bot_id,
            "theme": "객체 스레드",
            "title": "A6/A7 회귀 일정",
            "why": "객체 스레드와 에스컬레이션을 검증해야 함",
            "details": "live broker regression fixture",
            "scheduled_at": T_DUE,
            "duration_min": 30,
        }
        body.update(overrides)
        _, payload = self.req("POST", "/api/schedules", body, expected=201)
        return payload["schedule"]

    def create_approval(self, requester_id: str, target_human_id: str, title: str = "A7 승인") -> dict[str, Any]:
        _, payload = self.req(
            "POST",
            "/api/approvals",
            {
                "requester_id": requester_id,
                "target_human_id": target_human_id,
                "title": title,
                "summary": f"{title} summary",
            },
            expected=201,
        )
        return payload["approval"]

    def create_task(self, bot_id: str, title: str = "A7 검토 업무") -> dict[str, Any]:
        _, payload = self.req(
            "POST",
            "/api/tasks",
            {"title": title, "description": "review escalation fixture", "assignees": [bot_id], "status": "in_progress"},
            expected=201,
        )
        return payload["task"]

    def open_dashboard_stream(self) -> SSEClient:
        stream = SSEClient(f"{self.base}/api/stream", headers={"Authorization": f"Bearer {TOKEN}"})
        self.streams.append(stream)
        return stream

    def open_alert_stream(self) -> SSEClient:
        stream = SSEClient(f"{self.base}/api/stream?mode=alerts", headers={"Authorization": f"Bearer {TOKEN}"})
        self.streams.append(stream)
        return stream

    def room_messages(self, room_id: str) -> list[dict[str, Any]]:
        encoded = urllib.parse.quote(room_id, safe="")
        _, payload = self.req("GET", f"/api/rooms/{encoded}/messages", expected=200)
        return list(payload["messages"])

    def messages_for_room(self, room_id: str) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({"room_id": room_id})
        _, payload = self.req("GET", f"/api/messages?{query}", expected=200)
        return list(payload["messages"])

    def escalations(self, object_key: str) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({"object_key": object_key, "limit": 100})
        _, payload = self.req("GET", f"/api/escalations?{query}", expected=200)
        return list(payload["escalations"])

    def task_revision(self, task_id: int) -> int:
        row = self.sqlite_one("SELECT revision FROM tasks WHERE id = ?", (task_id,))
        self.assertIsNotNone(row)
        return int(row[0])

    def insert_dummy_push_subscription(self, endpoint: str = "https://push.example.invalid/subscription") -> None:
        self.sqlite_exec(
            "INSERT INTO push_subscriptions (endpoint, p256dh, auth, label, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (endpoint, "x" * 88, "y" * 24, "test", "2027-01-01T00:00:00Z", "2027-01-01T00:00:00Z"),
        )


class ObjectThreadApiTests(ObjectThreadLiveTestCase):
    def test_object_thread_creation_validation_idempotence_and_room_list_isolation(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("ObjectBot")
        schedule = self.create_schedule(bot)
        approval = self.create_approval(bot, human)

        for kind, object_id, worker in (("schedule", schedule["id"], bot), ("approval", approval["id"], bot)):
            body = {"kind": kind, "id": object_id}
            _, first = self.req("POST", "/api/rooms/object-thread", body, expected=200)
            _, second = self.req("POST", "/api/rooms/object-thread", body, expected=200)
            self.assertEqual(first["room_id"], f"{kind}:{object_id}")
            self.assertEqual(second["room_id"], first["room_id"])
            self.assertEqual(first["kind"], kind)
            self.assertEqual(first["id"], object_id)
            self.assertIn(worker, first["target_peer_ids"])
            self.assertEqual(len(first["target_peer_ids"]), len(set(first["target_peer_ids"])))
            self.assertTrue(first["name"])

        _, missing = self.req("POST", "/api/rooms/object-thread", {"kind": "schedule", "id": 999999}, expected=404)
        self.assertIn("not found", json.dumps(missing).lower())
        self.req("POST", "/api/rooms/object-thread", {"kind": "project", "id": 1}, expected=400)
        self.req("POST", "/api/rooms/object-thread", {"kind": "schedule", "id": 0}, expected=400)

        _, unassigned_task_payload = self.req(
            "POST",
            "/api/tasks",
            {"title": "assignee-less task", "description": "must not become note mode", "assignees": []},
            expected=201,
        )
        unassigned_task = unassigned_task_payload["task"]
        self.assertEqual(unassigned_task["assignees"], ["hubbot"])
        self.req("POST", "/api/rooms/object-thread", {"kind": "task", "id": unassigned_task["id"]}, expected=400)

        _, rooms = self.req("GET", "/api/rooms", expected=200)
        room_ids = {row["id"] for row in rooms["rooms"]}
        self.assertNotIn(f"schedule:{schedule['id']}", room_ids)
        self.assertNotIn(f"approval:{approval['id']}", room_ids)

    def test_equal_numeric_object_ids_do_not_collide_across_kinds_or_hidden_room_preferences(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("CollisionBot")
        task = self.create_task(bot, "kind collision task")
        schedule = self.create_schedule(bot, title="kind collision schedule")
        approval = self.create_approval(bot, human, "kind collision approval")
        self.assertEqual(task["id"], schedule["id"])
        self.assertEqual(schedule["id"], approval["id"])

        for kind, object_id in (("task", task["id"]), ("schedule", schedule["id"]), ("approval", approval["id"])):
            _, thread = self.req("POST", "/api/rooms/object-thread", {"kind": kind, "id": object_id}, expected=200)
            self.assertEqual(thread["kind"], kind)
            self.assertEqual(thread["room_id"], f"{kind}:{object_id}")

        _, hidden = self.req(
            "PUT",
            "/api/rooms/hidden",
            {"hidden_room_ids": [f"task:{task['id']}", f"schedule:{schedule['id']}", f"approval:{approval['id']}"], "auto_hide_completed": False},
            expected=200,
        )
        self.assertEqual(hidden["hidden_room_ids"], [f"task:{task['id']}"])
        self.assertNotIn(f"schedule:{schedule['id']}", hidden["hidden_room_ids"])
        self.assertNotIn(f"approval:{approval['id']}", hidden["hidden_room_ids"])

    def test_object_local_note_is_preserved_in_object_room_before_hubbot_and_streams_to_dashboard(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("NoteBot")
        schedule = self.create_schedule(bot)
        room_id = f"schedule:{schedule['id']}"
        self.req("POST", "/api/rooms/object-thread", {"kind": "schedule", "id": schedule["id"]}, expected=200)

        # Once the assigned worker is gone/offline, a dashboard post is an object-local
        # note. It must never fall through into HubBot routing.
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (bot,))
        stream = self.open_dashboard_stream()
        event, _snapshot = stream.next_event()
        self.assertEqual(event, "snapshot")

        note_text = "운영자 로컬 메모: 담당 봇이 offline이어도 객체에 남겨야 함"
        _, posted = self.req(
            "POST",
            "/api/messages",
            {"text": note_text, "room_id": room_id},
            expected=201,
        )
        self.assertTrue(posted["object_note"])
        self.assertEqual(posted["room_id"], room_id)
        self.assertEqual(posted["object_key"], room_id)

        room_rows = self.room_messages(room_id)
        api_rows = self.messages_for_room(room_id)
        self.assertEqual([row["id"] for row in room_rows], [posted["id"]])
        self.assertEqual([row["id"] for row in api_rows], [posted["id"]])
        self.assertEqual(room_rows[0]["text"], note_text)
        self.assertEqual(room_rows[0]["room_id"], room_id)

        matching_elsewhere = self.sqlite_all(
            "SELECT id, room_id FROM messages WHERE text = ?",
            (note_text,),
        )
        self.assertEqual(len(matching_elsewhere), 1)
        self.assertEqual(matching_elsewhere[0][1], room_id)

        message_event = stream.wait_event("message", lambda payload: payload.get("id") == posted["id"])
        self.assertEqual(message_event["room_id"], room_id)
        self.assertEqual(message_event["text"], note_text)

        # The note is itself an activity event attached to the object, not a stray bot wake.
        _, activity = self.req("GET", f"/api/activity?object_key={urllib.parse.quote(room_id)}", expected=200)
        self.assertTrue(any(row.get("payload", {}).get("message_id") == posted["id"] for row in activity["events"]))

    def test_object_thread_target_enforcement_and_active_owner_delivery(self) -> None:
        human = self.create_peer("Owner", "human")
        owner = self.create_peer("OwnerBot")
        unrelated = self.create_peer("UnrelatedBot")
        schedule = self.create_schedule(owner)
        room_id = f"schedule:{schedule['id']}"

        _, sent = self.req(
            "POST",
            "/api/messages",
            {"text": "현재 담당자에게 전달", "room_id": room_id, "to_id": owner},
            expected=201,
        )
        self.assertNotIn("object_note", sent)
        self.assertEqual(sent["to_id"], owner)
        self.assertEqual(sent["room_id"], room_id)

        status, invalid = self.req(
            "POST",
            "/api/messages",
            {"text": "무관한 봇 호출", "room_id": room_id, "to_id": unrelated},
        )
        self.assertEqual(status, 400, invalid)
        self.assertIn("object_thread_target_invalid", json.dumps(invalid))

        # The assigned-but-now-inactive owner is not woken; human note fallback is used instead.
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (owner,))
        _, note = self.req(
            "POST",
            "/api/messages",
            {"text": "inactive owner note", "room_id": room_id, "to_id": owner},
            expected=201,
        )
        self.assertTrue(note["object_note"])
        self.assertNotEqual(note["to_id"], owner)
        self.assertFalse(any(row["to_id"] == owner and row["text"] == "inactive owner note" for row in self.messages_for_room(room_id)))

    def test_reply_fallback_inferred_object_room_reenforces_target_and_note_rules(self) -> None:
        def seed_owner_thread(owner: str, marker: str) -> tuple[dict[str, Any], str, int]:
            schedule = self.create_schedule(owner, title=f"reply fallback {marker}")
            room_id = f"schedule:{schedule['id']}"
            _, parent = self.req(
                "POST",
                "/api/messages",
                {"from_id": owner, "text": f"parent {marker}", "room_id": room_id},
                expected=201,
            )
            return schedule, room_id, int(parent["id"])

        def fallback_body(path: str, text: str, parent_id: int) -> dict[str, Any]:
            body: dict[str, Any] = {"text": text, "reply_to_id": parent_id}
            if path == "/send-message":
                body["from_id"] = "dashboard"
            return body

        for path, label in (("/api/messages", "api"), ("/send-message", "send")):
            with self.subTest(path=path, scenario="reassigned_owner"):
                owner = self.create_peer(f"ReassignedOwner{label}")
                replacement = self.create_peer(f"ReplacementOwner{label}")
                schedule, room_id, parent_id = seed_owner_thread(owner, f"reassigned {label}")
                self.sqlite_exec("UPDATE bot_schedules SET bot_id = ? WHERE id = ?", (replacement, schedule["id"]))
                text = f"reassigned fallback reply {label}"
                status, payload = self.req("POST", path, fallback_body(path, text, parent_id))
                self.assertEqual(status, 400, payload)
                self.assertIn("object_thread_target_invalid", json.dumps(payload))
                self.assertEqual(self.sqlite_all("SELECT id FROM messages WHERE text = ?", (text,)), [])

            with self.subTest(path=path, scenario="offline_owner_note"):
                owner = self.create_peer(f"OfflineOwner{label}")
                _schedule, room_id, parent_id = seed_owner_thread(owner, f"offline {label}")
                self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (owner,))
                text = f"offline fallback reply {label}"
                status, payload = self.req("POST", path, fallback_body(path, text, parent_id))
                self.assertIn(status, (200, 201), payload)
                if path == "/api/messages":
                    self.assertTrue(payload["object_note"])
                else:
                    self.assertEqual(payload["accepted_as"], "object_note")
                self.assertEqual(payload["room_id"], room_id)
                self.assertNotEqual(payload["to_id"], owner)
                stored = self.sqlite_all("SELECT to_id, room_id FROM messages WHERE text = ?", (text,))
                self.assertEqual(len(stored), 1, stored)
                self.assertNotEqual(stored[0][0], owner)
                self.assertEqual(stored[0][1], room_id)

    def test_activity_forward_pagination_and_device_cursor_monotonicity(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("CursorBot")
        first = self.create_schedule(bot, title="cursor fixture 1")
        second = self.create_schedule(bot, title="cursor fixture 2")
        approval = self.create_approval(bot, human, "cursor approval")
        self.assertGreater(second["id"], first["id"])
        self.assertGreater(approval["id"], 0)

        _, all_forward = self.req("GET", "/api/activity?since_seq=0&limit=200", expected=200)
        seqs = [row["seq"] for row in all_forward["events"]]
        self.assertGreaterEqual(len(seqs), 3)
        self.assertEqual(seqs, sorted(seqs))
        self.assertGreaterEqual(all_forward["latest_seq"], seqs[-1])

        _, page1 = self.req("GET", "/api/activity?since_seq=0&limit=1", expected=200)
        self.assertTrue(page1["has_more"])
        self.assertEqual(len(page1["events"]), 1)
        next_seq = page1["next_since_seq"]
        _, page2 = self.req("GET", f"/api/activity?since_seq={next_seq}&limit=1", expected=200)
        self.assertEqual(len(page2["events"]), 1)
        self.assertGreater(page2["events"][0]["seq"], page1["events"][0]["seq"])
        self.assertLessEqual(page2["events"][0]["seq"], page2["latest_seq"])

        _, latest_window = self.req("GET", "/api/activity?limit=2", expected=200)
        self.assertLessEqual(len(latest_window["events"]), 2)
        self.assertEqual([row["seq"] for row in latest_window["events"]], sorted(row["seq"] for row in latest_window["events"]))

        self.req("GET", "/api/messages?before_id=1&since_id=0", expected=400)

        device = "device-test-1"
        _, initial = self.req("GET", f"/api/devices/{device}/cursor", expected=200)
        self.assertEqual(initial["last_seq"], 0)
        latest = int(initial["latest_seq"])
        _, high = self.req("POST", f"/api/devices/{device}/cursor", {"last_seq": latest + 100}, expected=200)
        self.assertEqual(high["last_seq"], latest)
        _, stale = self.req("POST", f"/api/devices/{device}/cursor", {"last_seq": 1}, expected=200)
        self.assertEqual(stale["last_seq"], latest)
        self.assertEqual(stale["unread_count"], 0)
        _, reset = self.req("POST", f"/api/devices/{device}/cursor", {"last_seq": 1, "reset": True}, expected=200)
        self.assertEqual(reset["last_seq"], 1)
        self.req("POST", f"/api/devices/{device}/cursor", {"last_seq": -1}, expected=400)
        self.req("POST", f"/api/devices/{device}/cursor", {"last_seq": 1.5}, expected=400)

        # A second device is independent and can advance without regressing the first.
        other = "device-test-2"
        _, other_ack = self.req("POST", f"/api/devices/{other}/cursor", {"last_seq": latest}, expected=200)
        self.assertEqual(other_ack["last_seq"], latest)
        _, first_after = self.req("GET", f"/api/devices/{device}/cursor", expected=200)
        self.assertEqual(first_after["last_seq"], 1)

    def test_activity_omitted_since_seq_returns_latest_window_cursor_and_has_more(self) -> None:
        bot = self.create_peer("LatestWindowBot")
        self.create_schedule(bot, title="latest window fixture 1")
        self.create_schedule(bot, title="latest window fixture 2")

        _, first_page = self.req("GET", "/api/activity?limit=1", expected=200)
        first_events = first_page["events"]
        self.assertEqual(len(first_events), 1, first_page)
        self.assertEqual([row["seq"] for row in first_events], sorted(row["seq"] for row in first_events))
        self.assertEqual(first_page["next_since_seq"], first_events[-1]["seq"])
        self.assertTrue(first_page["has_more"])

        _, all_page = self.req("GET", "/api/activity?limit=200", expected=200)
        all_events = all_page["events"]
        self.assertGreaterEqual(len(all_events), 2, all_page)
        self.assertEqual([row["seq"] for row in all_events], sorted(row["seq"] for row in all_events))
        self.assertEqual(all_page["next_since_seq"], all_events[-1]["seq"])
        self.assertFalse(all_page["has_more"])


class EscalationTests(ObjectThreadLiveTestCase):
    def _sweep(self, now: str, **extra: Any) -> dict[str, Any]:
        body = {"now": now, **extra}
        _, payload = self.req("POST", "/api/schedules/wakeup-sweep", body, expected=200)
        return payload

    def test_schedule_escalation_is_once_per_revision_and_never_gates_repeat_or_force_wakes(self) -> None:
        bot = self.create_peer("WakeBot")
        schedule = self.create_schedule(bot)
        object_key = f"schedule:{schedule['id']}"
        alerts = self.open_alert_stream()
        event, _init = alerts.next_event()
        self.assertEqual(event, "alert_init")

        first = self._sweep(T_WAKE_1)
        self.assertEqual(len(first["woken"]), 1, first)
        self.assertEqual(first["woken"][0]["wakeup_count"], 1)
        self.assertEqual(self.escalations(object_key), [])

        second = self._sweep(T_WAKE_2)
        self.assertEqual(len(second["woken"]), 0, second)
        self.assertEqual(second["skipped"][0]["reason"], "max_wakeups_reached")
        escalation_event = alerts.wait_event(
            "schedule_escalation",
            lambda payload: payload.get("id") == schedule["id"] and payload.get("revision") == 1,
        )
        self.assertEqual(escalation_event["object_key"], object_key)
        rows = self.escalations(object_key)
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["channel"], "schedule_escalation_sse")
        self.assertEqual(rows[0]["revision"], 1)

        third = self._sweep(T_WAKE_3)
        self.assertEqual(third["skipped"][0]["reason"], "max_wakeups_reached")
        self.assertEqual(len(self.escalations(object_key)), 1)

        forced = self._sweep(T_WAKE_3, force=True)
        self.assertEqual(len(forced["woken"]), 1, forced)
        self.assertEqual(forced["woken"][0]["wakeup_count"], 2)
        row = self.sqlite_one("SELECT revision, wakeup_count FROM bot_schedules WHERE id = ?", (schedule["id"],))
        self.assertIsNotNone(row)
        self.assertEqual((row[0], row[1]), (1, 2))

        _, rearmed = self.req(
            "PATCH",
            f"/api/schedules/{schedule['id']}",
            {"status": "pending", "scheduled_at": T_DUE, "re_arm": True},
            expected=200,
        )
        self.assertEqual(rearmed["schedule"]["revision"], 2)
        self.assertEqual(rearmed["schedule"]["wakeup_count"], 0)

        rearm_wake = self._sweep(T_WAKE_3)
        self.assertEqual(len(rearm_wake["woken"]), 1, rearm_wake)
        exhaust_again = self._sweep(T_WAKE_4)
        self.assertEqual(exhaust_again["skipped"][0]["reason"], "max_wakeups_reached")
        alerts.wait_event(
            "schedule_escalation",
            lambda payload: payload.get("id") == schedule["id"] and payload.get("revision") == 2,
        )
        rows = self.escalations(object_key)
        self.assertEqual(len(rows), 2, rows)
        self.assertEqual({row["revision"] for row in rows}, {1, 2})

    def test_schedule_escalation_has_zero_claims_without_active_listeners_or_push_subscriptions(self) -> None:
        bot = self.create_peer("SilentWakeBot")
        schedule = self.create_schedule(bot)
        object_key = f"schedule:{schedule['id']}"
        first = self._sweep(T_WAKE_1)
        self.assertEqual(len(first["woken"]), 1, first)
        second = self._sweep(T_WAKE_2)
        self.assertEqual(second["skipped"][0]["reason"], "max_wakeups_reached")
        self.assertEqual(self.escalations(object_key), [])

    def test_hard_or_host_muted_exhaustion_never_claims_or_alerts_but_notify_mute_still_wakes(self) -> None:
        hard_bot = self.create_peer("HardMutedExhaustedBot")
        hard_schedule = self.create_schedule(hard_bot, title="hard-muted exhaustion")
        host = self.create_peer("HardMutedScheduleHost")
        host_child = self.create_peer("HostMutedExhaustedBot")
        self.sqlite_exec("UPDATE peers SET host_id = ? WHERE id = ?", (host, host_child))
        host_schedule = self.create_schedule(host_child, title="host-muted exhaustion")
        notify_bot = self.create_peer("NotifyMutedExhaustedBot")
        self.sqlite_exec("UPDATE peers SET notify_muted = 1 WHERE id = ?", (notify_bot,))
        notify_schedule = self.create_schedule(notify_bot, title="notify-muted exhaustion")

        for bot, schedule in ((hard_bot, hard_schedule), (host_child, host_schedule), (notify_bot, notify_schedule)):
            with self.subTest(bot=bot, stage="initial_wake"):
                first = self._sweep(T_WAKE_1, bot_id=bot)
                self.assertEqual(len(first["woken"]), 1, first)
                self.assertEqual(first["woken"][0]["schedule_id"], schedule["id"])

        self.sqlite_exec("UPDATE peers SET muted = 1 WHERE id = ?", (hard_bot,))
        self.sqlite_exec("UPDATE peers SET muted = 1 WHERE id = ?", (host,))
        self.insert_dummy_push_subscription()
        alerts = self.open_alert_stream()
        event, _init = alerts.next_event()
        self.assertEqual(event, "alert_init")

        for bot, schedule in ((hard_bot, hard_schedule), (host_child, host_schedule), (notify_bot, notify_schedule)):
            with self.subTest(bot=bot, stage="exhaustion"):
                second = self._sweep(T_WAKE_2, bot_id=bot)
                self.assertEqual(len(second["woken"]), 0, second)
                self.assertEqual(second["skipped"][0]["reason"], "max_wakeups_reached")
                self.assertEqual(self.escalations(f"schedule:{schedule['id']}"), [])

        with self.assertRaises(queue.Empty):
            alerts.next_event(timeout=0.2)

    def test_task_review_escalation_channels_are_independent_and_reopen_cycle_gets_new_revision(self) -> None:
        bot = self.create_peer("ReviewBot")
        task = self.create_task(bot)
        object_key = f"task:{task['id']}"
        self.insert_dummy_push_subscription()
        alerts = self.open_alert_stream()
        event, _init = alerts.next_event()
        self.assertEqual(event, "alert_init")

        _, first_review = self.req("PATCH", f"/api/tasks/{task['id']}", {"status": "review", "by": bot}, expected=200)
        self.assertEqual(self.task_revision(task["id"]), 2)
        alerts.wait_event("task_review", lambda payload: payload.get("id") == task["id"] and payload.get("revision") == 2)
        rows = self.escalations(object_key)
        self.assertEqual({(row["revision"], row["channel"]) for row in rows}, {(2, "web_push"), (2, "alert_sse")})

        # Repeating the identical review state is not a meaningful mutation and cannot re-claim.
        _, repeated = self.req("PATCH", f"/api/tasks/{task['id']}", {"status": "review", "by": bot}, expected=200)
        self.assertEqual(self.task_revision(task["id"]), 2)
        self.assertEqual(len(self.escalations(object_key)), 2)

        _, progress = self.req("PATCH", f"/api/tasks/{task['id']}", {"status": "in_progress", "by": bot}, expected=200)
        self.assertEqual(self.task_revision(task["id"]), 3)
        _, second_review = self.req("PATCH", f"/api/tasks/{task['id']}", {"status": "review", "by": bot}, expected=200)
        self.assertEqual(self.task_revision(task["id"]), 4)
        alerts.wait_event("task_review", lambda payload: payload.get("id") == task["id"] and payload.get("revision") == 4)
        rows = self.escalations(object_key)
        self.assertEqual(len(rows), 4, rows)
        self.assertEqual(
            {(row["revision"], row["channel"]) for row in rows},
            {(2, "web_push"), (2, "alert_sse"), (4, "web_push"), (4, "alert_sse")},
        )

    def test_task_review_muted_or_zero_listener_channels_record_zero_claims(self) -> None:
        bot = self.create_peer("MutedReviewBot")
        task = self.create_task(bot, "muted review fixture")
        object_key = f"task:{task['id']}"
        self.sqlite_exec("UPDATE peers SET notify_muted = 1 WHERE id = ?", (bot,))
        _, review = self.req("PATCH", f"/api/tasks/{task['id']}", {"status": "review", "by": bot}, expected=200)
        self.assertEqual(self.task_revision(task["id"]), 2)
        self.assertEqual(self.escalations(object_key), [])

    def test_approval_push_is_exactly_once_per_revision_and_zero_without_subscription(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("ApprovalBot")

        no_push_approval = self.create_approval(bot, human, "no subscription approval")
        self.assertEqual(self.escalations(f"approval:{no_push_approval['id']}"), [])

        self.insert_dummy_push_subscription()
        approval = self.create_approval(bot, human, "exactly once approval")
        object_key = f"approval:{approval['id']}"
        rows = self.escalations(object_key)
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["channel"], "web_push")
        self.assertEqual(rows[0]["revision"], 1)
        self.assertEqual(rows[0]["target_id"], "human")

        # Deciding and cancelling are revision transitions but must not duplicate the original pending push claim.
        self.req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"decision": "approved", "decided_by": human},
            expected=200,
        )
        self.assertEqual(len(self.escalations(object_key)), 1)


class SchemaUpgradeAndPersistenceTests(ObjectThreadLiveTestCase):
    def test_revision_upgrade_survives_serial_restarts_and_preserves_rows_wake_history_and_cursor_tables(self) -> None:
        bot = self.create_peer("UpgradeBot")
        schedule = self.create_schedule(bot)
        self.sqlite_exec(
            "UPDATE bot_schedules SET wakeup_count = 1, last_wakeup_at = ?, last_wakeup_message_id = 77 WHERE id = ?",
            (T_WAKE_1, schedule["id"]),
        )
        self.req("POST", "/api/devices/upgrade-device/cursor", {"last_seq": 1}, expected=200)
        self._stop_broker()

        # Simulate a partially upgraded pre-A6 database. SQLite supports DROP COLUMN on
        # this development platform; if an older SQLite is ever used, skip rather than
        # weakening the live-broker assertions.
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            for table in ("tasks", "human_approvals", "bot_schedules"):
                conn.execute(f"ALTER TABLE {table} DROP COLUMN revision")
            conn.commit()
        except sqlite3.OperationalError as exc:
            conn.close()
            self._start_broker()
            self.skipTest(f"SQLite DROP COLUMN unavailable for upgrade fixture: {exc}")
        finally:
            try:
                conn.close()
            except Exception:
                pass

        self._start_broker()
        self._stop_broker()
        self._start_broker()

        for table in ("tasks", "human_approvals", "bot_schedules"):
            cols = {row[1] for row in self.sqlite_all(f"PRAGMA table_info({table})")}
            self.assertIn("revision", cols)
        row = self.sqlite_one("SELECT revision, wakeup_count, last_wakeup_at, last_wakeup_message_id FROM bot_schedules WHERE id = ?", (schedule["id"],))
        self.assertIsNotNone(row)
        self.assertEqual(row, (1, 1, T_WAKE_1, 77))

        _, fetched = self.req("GET", "/api/schedules", expected=200)
        restored = next(item for item in fetched["schedules"] if item["id"] == schedule["id"])
        self.assertEqual(restored["revision"], 1)
        _, thread = self.req("POST", "/api/rooms/object-thread", {"kind": "schedule", "id": schedule["id"]}, expected=200)
        self.assertEqual(thread["room_id"], f"schedule:{schedule['id']}")
        _, cursor = self.req("GET", "/api/devices/upgrade-device/cursor", expected=200)
        self.assertGreaterEqual(cursor["last_seq"], 1)
        for table in ("activity_events", "device_cursors", "escalation_dispatches"):
            self.assertIsNotNone(self.sqlite_one("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)))


class DashboardStaticSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.broker = BROKER_PATH.read_text(encoding="utf-8")
        cls.schedule_tests = BOT_SCHEDULE_TEST_PATH.read_text(encoding="utf-8")

    def test_inline_scripts_pass_node_check_and_forbidden_dom_sinks_are_absent(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for inline script syntax checks")
        scripts = _extract_scripts(self.html)
        self.assertEqual(len(scripts), 2)
        for index, script in enumerate(scripts, start=1):
            with tempfile.NamedTemporaryFile("w", suffix=f"-dash-{index}.js", encoding="utf-8", delete=True) as fh:
                fh.write(script)
                fh.flush()
                proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"script {index} failed node --check:\n{proc.stderr}")
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(sink, self.html)

    def test_object_thread_and_activity_feed_wiring_markers_are_present(self) -> None:
        required = [
            "function parseObjectThreadRoomId",
            "async function openObjectThread",
            "type: 'object_thread'",
            "object-thread-btn",
            "스레드 열기",
            "Open Thread",
            "peers_bridge.deviceId",
            "function activityFeedAckEligibility",
            "reason: 'filtered'",
            "reason: 'offline'",
            "reason: 'partial'",
            "acknowledgeActivityFeedCursor",
            "/api/devices/",
            "/api/activity?since_seq=",
        ]
        for marker in required:
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)
        # The ack path is only wired to the explicit button handler.
        ack_pos = self.html.index("function acknowledgeActivityFeedCursor")
        click_pos = self.html.index("$('activityFeedAckBtn').addEventListener")
        self.assertLess(ack_pos, click_pos)
        self.assertIn("event.preventDefault();", self.html[click_pos:click_pos + 500])

    def test_schedule_public_keys_include_revision_but_compact_hubbot_context_does_not(self) -> None:
        schedule_match = re.search(r"SCHEDULE_KEYS\s*=\s*\{([\s\S]*?)\n\}", self.schedule_tests)
        compact_match = re.search(r"COMPACT_CONTEXT_SCHEDULE_KEYS\s*=\s*\{([\s\S]*?)\n\}", self.schedule_tests)
        self.assertIsNotNone(schedule_match)
        self.assertIsNotNone(compact_match)
        self.assertIn('"revision"', schedule_match.group(1))
        self.assertNotIn('"revision"', compact_match.group(1))
        self.assertIn('revision: Number.isInteger(Number(row.revision))', self.broker)

    def test_broker_exposes_object_thread_activity_cursor_and_escalation_surfaces(self) -> None:
        for marker in (
            "parseObjectThreadRoomId",
            "ensureObjectThreadRoom",
            "planObjectThreadMessage",
            "insertObjectThreadActivityForMessage",
            "INSERT OR IGNORE INTO escalation_dispatches",
            "ON CONFLICT(device_id) DO UPDATE SET",
            "case \"/api/activity\"",
            "case \"/api/escalations\"",
            "case \"/api/rooms/object-thread\"",
            "freshPendingBotScheduleFence",
            "WHERE id = ? AND status = 'pending' AND revision = ? AND bot_id = ?",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.broker)
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(sink, self.html)


if __name__ == "__main__":
    unittest.main()
