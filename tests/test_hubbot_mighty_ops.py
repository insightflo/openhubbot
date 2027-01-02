"""Offline end-to-end tests for HubBot mighty ops (Track M1).

Covers the 9x internal context diet, the SQLite FTS5 message search
(`GET /api/hubbot/rooms/search`), the 3-tier shared memory (provenance + TTL +
scoped upsert + false-positive suppression), the self-audit / internal settings
endpoints, and the Rust-first bot-report digestion. Everything runs against a
real local broker subprocess; a loopback mock stands in for the Rust sidecar
where needed. No external network access is used.
"""

from __future__ import annotations

import json
import os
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
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-hubbot-mighty-ops-token"

MOCK_CLI_STATUS_JSON = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
    }
)

SELF_AUDIT_KEYS = {
    "ok",
    "generated_at",
    "hub_version",
    "runtime",
    "hub_settings",
    "stale_hosts",
    "disconnected_hosts",
    "routine_failures",
    "routine_hygiene",
    "active_suppressions",
    "memory_hygiene",
    "pending_approvals_count",
    "hideable_completed_rooms_count",
    "org_review",
    "carry_on",
    "person_questions",
    "rust_health",
}

MEMORY_HYGIENE_KEYS = {
    "total_active",
    "expired_count",
    "duplicate_titles",
    "dossier_count",
    "suppression_count",
}

HUB_SETTINGS_KEYS = {"auto_task_enabled", "auto_split_task_enabled", "auto_hide_completed"}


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


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _json_utf8_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


class MockRustSidecar:
    """Loopback mock of the Rust HubBot sidecar's bot-report + health surface."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.bot_report_status = 200
        self.bot_report_payload: dict[str, Any] = {"ok": True, "digested": True}
        self.health_failures_remaining = 0
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def _record(self, method: str, body: dict[str, Any] | None = None) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                with outer.lock:
                    outer.requests.append(
                        {
                            "method": method,
                            "path": parsed.path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "body": body or {},
                        }
                    )

            def _json(self, status: int, payload: dict[str, Any]) -> None:
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                self._record("GET")
                if parsed.path == "/health":
                    with outer.lock:
                        if outer.health_failures_remaining > 0:
                            outer.health_failures_remaining -= 1
                            fail = True
                        else:
                            fail = False
                    if fail:
                        self._json(503, {"ok": False, "error": "sidecar_busy"})
                    else:
                        self._json(200, {"ok": True, "runtime": "rust", "healthy": True})
                    return
                self._json(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    body = {}
                parsed = urllib.parse.urlsplit(self.path)
                self._record("POST", body)
                if parsed.path == "/internal/bot-report":
                    with outer.lock:
                        status = outer.bot_report_status
                        payload = dict(outer.bot_report_payload)
                    self._json(status, payload)
                    return
                if parsed.path == "/internal/turn":
                    self._json(200, {"ok": True, "text": "확인했습니다."})
                    return
                self._json(404, {"ok": False, "error": "not_found"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"
        self.closed = False

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def received(self, method: str, path: str) -> list[dict[str, Any]]:
        with self.lock:
            return [request for request in self.requests if request["method"] == method and request["path"] == path]


class MightyOpsTestCase(unittest.TestCase):
    env_overrides: dict[str, str] = {}
    use_rust_mock = False

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.rust = MockRustSidecar() if self.use_rust_mock else None
        self.env = os.environ.copy()
        self.env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "PEERS_UNANSWERED_THRESHOLD_MS": "1",
                "HUBBOT_CLI_PROBE_MOCK": MOCK_CLI_STATUS_JSON,
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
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
            self.env.pop(key, None)
        if self.rust is not None:
            self.env.update(
                {
                    "HUBBOT_RUNTIME": "rust",
                    "HUBBOT_RUST_URL": self.rust.base_url,
                    "HUBBOT_RUST_TIMEOUT_MS": "3000",
                }
            )
        self.env.update(self.env_overrides)
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(self._health_ok, timeout=10.0, description="broker health")
        except Exception:
            self._stop_broker()
            raise

    def tearDown(self) -> None:
        self._stop_broker()
        if self.rust is not None:
            self.rust.close()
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

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = TOKEN,
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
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
        return status, payload

    def sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def sqlite_many(self, sql: str, rows: list[tuple[Any, ...]]) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.executemany(sql, rows)
            conn.commit()
        finally:
            conn.close()

    def sqlite_one(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return conn.execute(sql, params).fetchone()
        finally:
            conn.close()

    def sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def create_peer(self, alias: str, role: str = "bot", **extra: Any) -> str:
        status, payload = self.request(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} test peer", **extra},
        )
        self.assertEqual(status, 201, payload)
        peer_id = str(payload["id"])
        if role != "human":
            self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (peer_id,))
        return peer_id

    def create_task(self, title: str, assignees: list[str], **extra: Any) -> dict[str, Any]:
        extra.setdefault("open_room", True)
        status, payload = self.request(
            "POST",
            "/api/tasks",
            {"title": title, "assignees": assignees, **extra},
        )
        self.assertEqual(status, 201, payload)
        return payload["task"]

    def create_memory(self, title: str, rule: str, **extra: Any) -> dict[str, Any]:
        status, payload = self.request(
            "POST",
            "/api/hubbot/memories",
            {"title": title, "rule": rule, **extra},
        )
        self.assertEqual(status, 201, payload)
        return payload["memory"]

    def memories(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        query = "?active_only=1" if active_only else ""
        status, payload = self.request("GET", f"/api/hubbot/memories{query}")
        self.assertEqual(status, 200, payload)
        return list(payload.get("memories") or [])

    def user_memories(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        """Operator-created memories only (startup auto-seeded defaults filtered out)."""
        return [m for m in self.memories(active_only=active_only) if m.get("source_bot") != "hubbot-default"]

    def briefing(self) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        return payload["briefing"]

    def messages(self, room_id: str = "direct:hubbot") -> list[dict[str, Any]]:
        status, payload = self.request(
            "GET",
            f"/api/messages?room_id={urllib.parse.quote(room_id)}&limit=200",
        )
        self.assertEqual(status, 200, payload)
        return list(payload.get("messages") or [])

    def insert_message(
        self,
        from_id: str,
        to_id: str,
        text: str,
        room_id: str,
        *,
        sent_at: str | None = None,
        from_kind: str = "peer",
        from_alias: str | None = None,
    ) -> int:
        stamp = sent_at or _now_iso()
        self.sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, NULL, ?, NULL)",
            (from_id, to_id, text, stamp, from_alias, from_kind, room_id),
        )
        row = self.sqlite_one(
            "SELECT id FROM messages WHERE from_id = ? AND to_id = ? AND text = ? ORDER BY id DESC LIMIT 1",
            (from_id, to_id, text),
        )
        self.assertIsNotNone(row)
        return int(row[0])

    # -- bot-report helpers (shared by the digestion test classes) ---------

    def outreach(self, bot_id: str, text: str = "Task #6 상태 알려줘") -> int:
        self.sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id) "
            "VALUES ('hubbot', ?, ?, ?, 1, '허브봇', 'peer', NULL, ?, NULL)",
            (bot_id, text, _now_iso(), f"direct:{bot_id}"),
        )
        row = self.sqlite_one(
            "SELECT id FROM messages WHERE from_id = 'hubbot' AND to_id = ? ORDER BY id DESC LIMIT 1",
            (bot_id,),
        )
        self.assertIsNotNone(row)
        return int(row[0])

    def bot_reply(self, bot_id: str, outreach_id: int, text: str) -> dict[str, Any]:
        status, payload = self.request(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": "hubbot",
                "room_id": "direct:hubbot",
                "text": text,
                "reply_to_id": outreach_id,
            },
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_report")
        return payload

    def relay_messages(self) -> list[dict[str, Any]]:
        return [
            message
            for message in self.messages("direct:hubbot")
            if message.get("from_id") == "hubbot" and "보고 도착" in str(message.get("text"))
        ]


class InternalContextDietTests(MightyOpsTestCase):
    """44 done tasks + 40 hidden rooms + 100 cross-room messages → slim context."""

    def _fixture(self) -> dict[str, Any]:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("WorkerBot")
        done_tasks = [
            self.create_task(f"완료 업무 {i}", [bot], status="done", dispatch=False)
            for i in range(44)
        ]
        done_rooms = [f"task:{task['id']}" for task in done_tasks]
        # 4 open tasks (one with an oversized description that must be clipped).
        long_description = "컨텍스트 다이어트 테스트용 아주 긴 설명입니다. " * 20
        open_tasks = [
            self.create_task(
                "진행 업무",
                [bot],
                status="in_progress",
                dispatch=False,
                description=long_description,
            ),
            self.create_task("대기 업무 A", [bot], status="queued", dispatch=False),
            self.create_task("대기 업무 B", [bot], status="queued", dispatch=False),
            self.create_task("검토 업무", [bot], status="review", dispatch=False),
        ]
        # Hide 40 of the 44 completed task rooms.
        status, payload = self.request("PUT", "/api/rooms/hidden", {"hidden_room_ids": done_rooms[:40]})
        self.assertEqual(status, 200, payload)
        # 100 cross-room messages (noise) + 28 direct:hubbot messages (signal).
        self.sqlite_many(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id) "
            "VALUES (?, ?, ?, ?, 1, NULL, 'peer', NULL, ?, NULL)",
            [
                (human, bot, f"noise message {i} about unrelated things", "2021-06-01T00:00:00.000Z", f"direct:{bot}")
                if i % 2 == 0
                else (bot, human, f"noise reply {i} about unrelated things", "2021-06-01T00:00:00.000Z", "grp:noise")
                for i in range(100)
            ],
        )
        for i in range(27):
            self.insert_message(human, "hubbot", f"직접 대화 {i}", "direct:hubbot")
        # The newest direct:hubbot message carries an oversized text body.
        self.insert_message(human, "hubbot", "긴 직접 메시지 " + "x" * 600, "direct:hubbot")
        return {
            "human": human,
            "bot": bot,
            "done_tasks": done_tasks,
            "done_rooms": done_rooms,
            "open_tasks": open_tasks,
        }

    def test_context_diet_slims_tasks_rooms_and_recent_messages(self) -> None:
        fixture = self._fixture()

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)

        # recent_messages: ONLY the last 24 direct:hubbot messages, clipped.
        recent = context["recent_messages"]
        self.assertTrue(recent)
        self.assertEqual(len(recent), 24)
        self.assertTrue(all(m.get("room_id") == "direct:hubbot" for m in recent), recent)
        for message in recent:
            self.assertLessEqual(len(str(message.get("text", ""))), 320, message)
        # Newest-first ordering, and none of the 100 noise messages leaked in.
        self.assertIn("긴 직접 메시지", recent[0]["text"])
        self.assertTrue(recent[0]["text"].endswith("…"))
        self.assertEqual(recent[0]["text"].count("x"), 310)
        for message in recent:
            self.assertNotIn("noise message", str(message.get("text", "")))
            self.assertNotIn("noise reply", str(message.get("text", "")))
        # Exactly the last 24 of the 28 direct messages (ids, newest-first).
        last_ids = [
            int(row[0])
            for row in self.sqlite_all(
                "SELECT id FROM messages WHERE room_id = 'direct:hubbot' ORDER BY id DESC LIMIT 24"
            )
        ]
        self.assertEqual([m["id"] for m in recent], last_ids)

        # tasks: all 4 open tasks + at most the 5 most recent done tasks.
        tasks = context["tasks"]
        self.assertEqual(len([t for t in tasks if t["status"] != "done"]), 4)
        self.assertEqual(len([t for t in tasks if t["status"] == "done"]), 5)
        for task in tasks:
            self.assertLessEqual(len(str(task.get("description") or "")), 120, task)
        in_progress = next(t for t in tasks if t["status"] == "in_progress")
        self.assertGreaterEqual(len(in_progress["description"]), 115)
        self.assertLessEqual(len(in_progress["description"]), 120)
        self.assertTrue(in_progress["description"].endswith("…"))
        # The 5 kept done tasks are the newest by id.
        kept_done_ids = [t["id"] for t in tasks if t["status"] == "done"]
        newest_done_ids = sorted(
            int(row[0])
            for row in self.sqlite_all(
                "SELECT id FROM tasks WHERE status = 'done' ORDER BY updated_at DESC, id DESC LIMIT 5"
            )
        )
        self.assertEqual(sorted(kept_done_ids), newest_done_ids)

        # rooms: the 40 hidden completed task rooms are excluded.
        room_ids = {room["id"] for room in context["rooms"]}
        hidden = fixture["done_rooms"][:40]
        visible_done = fixture["done_rooms"][40:]
        for room_id in hidden:
            self.assertNotIn(room_id, room_ids)
        for room_id in visible_done:
            self.assertIn(room_id, room_ids)
        for task in fixture["open_tasks"]:
            self.assertIn(task["room_id"], room_ids)

        # Additive keys present with sane shapes. Cross-room discovery is a
        # compact metadata-only summary and never includes direct:hubbot or text.
        self.assertEqual(context["pending_approvals"], [])
        direct_rooms = context["direct_rooms"]
        self.assertLessEqual(len(direct_rooms), 20)
        self.assertEqual({room["id"] for room in direct_rooms}, {f"direct:{fixture['bot']}"})
        for room in direct_rooms:
            self.assertEqual(set(room.keys()), {"id", "peer_id", "name", "updated_at"})
            self.assertNotIn("text", room)
            self.assertNotEqual(room["id"], "direct:hubbot")
        self.assertEqual(set(context["hub_settings"].keys()), HUB_SETTINGS_KEYS)
        self.assertFalse(context["hub_settings"]["auto_task_enabled"])
        self.assertFalse(context["hub_settings"]["auto_split_task_enabled"])
        self.assertFalse(context["hub_settings"]["auto_hide_completed"])
        self.assertEqual(context["dossiers"], [])

        # The dashboard alias serves the identical (slim) contract.
        status, alias_context = self.request("GET", "/hubbot/internal/context")
        self.assertEqual(status, 200, alias_context)
        self.assertEqual(
            [m["id"] for m in alias_context["recent_messages"]],
            [m["id"] for m in recent],
        )
        self.assertEqual(
            [t["id"] for t in alias_context["tasks"]],
            [t["id"] for t in tasks],
        )

        # 401 without a token on both spellings.
        for path in ("/api/hubbot/internal/context", "/hubbot/internal/context"):
            with self.subTest(path=path):
                status, payload = self.request("GET", path, token=None)
                self.assertEqual(status, 401, payload)

    def test_internal_context_compacts_reasoning_capabilities_without_wiping_peers(self) -> None:
        """Issue #248: compact the ~94KB reasoning matrices out of internal context."""
        self._fixture()

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)

        # Registered peers must never be wiped to [] by destructive compaction.
        self.assertGreaterEqual(len(context["peers"]), 1, context["peers"])
        payload_bytes = _json_utf8_bytes(context)
        self.assertLess(payload_bytes, 56_000, f"internal/context over hard budget: {payload_bytes}B")

        caps = context["config"]["reasoning_capabilities"]
        self.assertNotIn("by_provider", caps)
        self.assertNotIn("by_model", caps)
        self.assertIn("supported", caps)
        self.assertIn("levels", caps)
        self.assertIn("mechanism", caps)

        # Public config retains the full matrices for Web/Mobile UI pickers.
        status, public = self.request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, public)
        public_caps = public["config"]["reasoning_capabilities"]
        self.assertIn("by_provider", public_caps)
        self.assertIn("by_model", public_caps)
        self.assertIsInstance(public_caps["by_provider"], dict)
        self.assertIsInstance(public_caps["by_model"], dict)
        for key in ("supported", "levels", "mechanism"):
            self.assertEqual(caps[key], public_caps[key], key)

    def test_context_slims_skills_and_routines_payloads(self) -> None:
        fixture = self._fixture()

        # A routine with a recorded run so nested run history exists in the DB.
        status, body = self.request(
            "POST",
            "/api/hubbot/routines",
            {
                "title": "루틴 다이어트 검증",
                "prompt": "매시간 상태를 점검해줘",
                "schedule_kind": "interval",
                "interval_minutes": 30,
            },
        )
        self.assertEqual(status, 201, body)
        routine_id = body["routine"]["id"]
        status, run_body = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertIn(status, (200, 202), run_body)

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)

        # skills: compact {id, enabled} pairs only — no prompt/summary/source_url bloat.
        internal_skills = context["skills"]
        self.assertTrue(internal_skills)
        for skill in internal_skills:
            self.assertEqual(set(skill.keys()), {"id", "enabled"}, skill)
        self.assertTrue(all(isinstance(skill["enabled"], bool) for skill in internal_skills))

        # /api/hubbot/skills keeps the full metadata contract untouched.
        status, skills_payload = self.request("GET", "/api/hubbot/skills")
        self.assertEqual(status, 200, skills_payload)
        public_skills = {skill["id"]: skill for skill in skills_payload["skills"]}
        self.assertEqual({skill["id"] for skill in internal_skills}, set(public_skills))
        for skill_id, public_skill in public_skills.items():
            self.assertTrue(public_skill.get("prompt"), public_skill)
            self.assertTrue(public_skill.get("summary"), public_skill)
            self.assertTrue(public_skill.get("source_url"), public_skill)

        # routines: no nested recent_runs history, but top-level status metadata survives.
        routines = {routine["id"]: routine for routine in context["routines"]}
        self.assertIn(routine_id, routines)
        for routine in routines.values():
            self.assertIn("last_status", routine)
            self.assertIn("consecutive_failures", routine)
            self.assertEqual(routine["recent_runs"], [], routine)

        # The enabled flags in the internal payload match the public registry.
        for skill in internal_skills:
            self.assertEqual(skill["enabled"], public_skills[skill["id"]]["enabled"])

    def test_context_trims_task_updates_and_inactive_memories(self) -> None:
        """task.updates history and inactive memories never bloat the payload."""
        human = self.create_peer("Owner2", "human")
        bot = self.create_peer("UpdaterBot")
        task = self.create_task(
            "업데이트 폭탄 업무",
            [bot],
            status="in_progress",
            dispatch=False,
        )
        # 15 update entries of 500 chars each, written raw so the write-time
        # clip (240 chars) cannot mask the read-time trim under test.
        updates = [
            {
                "at": "2021-06-01T00:00:00.000Z",
                "by": "human",
                "kind": "note",
                "text": f"진행 메모 {i} " + "u" * 500,
            }
            for i in range(15)
        ]
        self.sqlite_exec(
            "UPDATE tasks SET updates_json = ?, latest_update = ? WHERE id = ?",
            (json.dumps(updates), "최종 상태 " + "L" * 500, task["id"]),
        )

        # One live memory + one superseded (deactivated) memory.
        live = self.create_memory("살아있는 규칙", "컨텍스트에 남아 있어야 한다.", kind="rule")
        stale = self.create_memory("폐기된 규칙 v1", "컨텍스트에서 빠져야 한다.", kind="rule")
        replacement = self.create_memory(
            "폐기된 규칙 v2",
            "대체 규칙",
            kind="rule",
            supersedes_id=stale["id"],
        )

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)

        trimmed = next(t for t in context["tasks"] if t["id"] == task["id"])
        # updates stays an array, capped at the LAST entry.
        self.assertIsInstance(trimmed["updates"], list)
        self.assertEqual(len(trimmed["updates"]), 1)
        kept_texts = [entry["text"] for entry in trimmed["updates"]]
        for text in kept_texts:
            self.assertLessEqual(len(text), 100, text)
            self.assertTrue(text.endswith("…"), text)
        # Only the newest update survives (index 14).
        self.assertTrue(kept_texts[0].startswith("진행 메모 14"), kept_texts[0])
        self.assertNotIn("진행 메모 13", "\n".join(kept_texts))
        self.assertNotIn("진행 메모 0", "\n".join(kept_texts))
        # latest_update string clipped to <= 100 chars.
        self.assertLessEqual(len(str(trimmed["latest_update"])), 100, trimmed["latest_update"])
        self.assertTrue(str(trimmed["latest_update"]).endswith("…"), trimmed["latest_update"])

        # Deactivated memories are excluded from the live context payload …
        memory_ids = {memory["id"] for memory in context["memories"]}
        self.assertIn(live["id"], memory_ids)
        self.assertIn(replacement["id"], memory_ids)
        self.assertNotIn(stale["id"], memory_ids)
        # … while GET /api/hubbot/memories still returns the full history.
        all_memory_ids = {memory["id"] for memory in self.user_memories()}
        self.assertIn(stale["id"], all_memory_ids)
        self.assertIn(live["id"], all_memory_ids)

    def test_context_carries_pending_approvals_and_dossiers(self) -> None:
        fixture = self._fixture()
        bot = fixture["bot"]
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {
                "requester_id": bot,
                "title": "릴리스 승인",
                "summary": "프로덕션 배포 여부를 확인해 주세요.",
                "options": ["지금 배포", "보류"],
            },
        )
        self.assertEqual(status, 201, payload)
        self.create_memory(
            "KBot 인물 도시에",
            "KBot은 결제 모듈 담당, 야간 배치 선호, 슬랙 알림 거부.",
            kind="dossier",
            scope="bot:kbot",
        )
        self.create_memory(
            "결제 정산 팩트",
            "정산 배치는 매일 02:00 KST에 실행된다.",
            kind="fact",
            scope="bot:kbot",
        )
        self.create_memory("일반 규칙", "보고는 간결하게", kind="rule")

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)

        approvals = context["pending_approvals"]
        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0]["title"], "릴리스 승인")
        self.assertEqual(approvals[0]["status"], "pending")
        self.assertEqual(approvals[0]["options"], ["지금 배포", "보류"])
        self.assertEqual(approvals[0]["requester_id"], bot)

        dossier_titles = {dossier["title"] for dossier in context["dossiers"]}
        self.assertEqual(dossier_titles, {"KBot 인물 도시에", "결제 정산 팩트"})
        for dossier in context["dossiers"]:
            self.assertIn(dossier["kind"], ("dossier", "fact"))
            self.assertTrue(dossier["active"])

    def test_context_diet_loaded_hub_stays_well_under_50kb(self) -> None:
        """A realistic loaded hub (28 peers, dossiers, active memories,
        9 tasks, 24 direct messages, 3 routines, 15 schedules) must satisfy
        the direct <=56KB hard contract on /api/hubbot/internal/context while
        preserving essential fields and leaving public endpoints untouched.
        """
        human = self.create_peer("OwnerLoaded", "human")
        bots: list[str] = []
        long_summary = "Representative agent worker handling production ops, deployment checks, and incident triage across services. " * 2
        for i in range(27):
            bot_id = self.create_peer(f"WorkerBot{i:02d}")
            summary = f"{i:02d} {long_summary}" if i < 6 else f"worker-{i:02d} ops agent"
            self.sqlite_exec(
                "UPDATE peers SET summary = ?, managed = 1 WHERE id = ?",
                (summary, bot_id),
            )
            if i < 22:
                display_alias = f"운영봇 {i + 1:02d}" if i < 8 else f"Ops Worker {i + 1:02d}"
                self.sqlite_exec(
                    "UPDATE peers SET alias = ?, alias_custom = ? WHERE id = ?",
                    (display_alias, 1 if i < 8 else 0, bot_id),
                )
            bots.append(bot_id)

        long_rule = "허브 운영 핵심 기준 및 상세 체크리스트: 배포 전 빌드/테스트 확인 후 간결하게 보고하고 이상 징후는 즉시 공유한다. " * 5
        dossier_ids: list[int] = []
        for i in range(14):
            kind = "dossier" if i % 2 == 0 else "fact"
            rule = f"브리프#{i:02d} {long_rule}" if i < 4 else f"WorkerBot{i:02d} owns service-{i:02d} (deploy window 02:00 KST, slack quiet)."
            card = self.create_memory(
                f"Bot{i:02d} brief",
                rule,
                kind=kind,
                scope=f"bot:worker-{i:02d}",
                tags=["ops", f"tag-{i}"],
                evidence="evidence-payload-" + "e" * 120,
                source_bot="worker-bot",
                source_message_id=1000 + i,
            )
            dossier_ids.append(card["id"])

        # Clear default seeded rows so the hub has exactly 15 active memories
        # (matching the 15-memory loaded-hub budget), including oversized ones.
        self.sqlite_exec("DELETE FROM hubbot_memories WHERE source_bot = 'hubbot-default'")
        memory_ids: list[int] = []
        for i in range(15):
            kind = ("canon", "rule", "mistake")[i % 3]
            rule = f"규칙#{i:02d} {long_rule}" if i < 4 else f"Rule #{i:02d}: keep status reports concise and verify before deploy."
            card = self.create_memory(
                f"Ops Rule {i:02d}",
                rule,
                kind=kind,
                scope="global" if i % 2 == 0 else "",
                tags=["policy", f"mem-{i}"],
                evidence="rule-evidence-" + "v" * 120,
                source_bot="hubbot-user",
            )
            memory_ids.append(card["id"])

        long_desc = "로디드 허브 컨텍스트 다이어트 검증용 상세 업무 설명입니다. " * 16
        task_ids: list[int] = []
        for i in range(9):
            status = "in_progress" if i < 5 else "done"
            desc = f"업무#{i:02d} {long_desc}" if i < 2 else f"Task #{i:02d}: verify rollout metrics and confirm worker health."
            task = self.create_task(
                f"Ops Task {i:02d}",
                [bots[i % len(bots)]],
                status=status,
                description=desc,
                dispatch=False,
            )
            updates = [
                {
                    "at": "2026-12-01T00:00:00.000Z",
                    "by": bots[i % len(bots)],
                    "kind": "note",
                    "text": (f"진행 로그 {j} " + "status-check-" * 25) if i < 2 else f"update {j}: step passed",
                }
                for j in range(4)
            ]
            latest = (f"최신요약#{i} " + "summary-" * 40) if i < 2 else f"latest: task {i:02d} ok"
            self.sqlite_exec(
                "UPDATE tasks SET updates_json = ?, latest_update = ? WHERE id = ?",
                (json.dumps(updates, ensure_ascii=False), latest, task["id"]),
            )
            task_ids.append(task["id"])

        for i in range(24):
            text = (f"직접 대화 메시지 {i:02d} " + "context-check-" * 40) if i >= 22 else f"direct chat message #{i:02d}: check fleet status"
            self.insert_message(
                human if i % 2 == 0 else "hubbot",
                "hubbot" if i % 2 == 0 else human,
                text,
                "direct:hubbot",
                from_alias="OwnerLoaded" if i % 2 == 0 else None,
            )

        # 22 cross-peer direct rooms exercise the <=20 compact room cap while
        # direct:hubbot remains exclusively in recent_messages.
        for i, bot_id in enumerate(bots[:22]):
            self.insert_message(
                human,
                bot_id,
                f"cross-peer direct room note {i:02d}",
                f"direct:{bot_id}",
                sent_at=f"2026-12-02T00:00:{i:02d}.000Z",
            )

        long_prompt = "Check all worker bots, stalled tasks, and pending approvals every hour and report concisely. " * 8
        long_routine_summary = "Previous hourly routine check summary: all workers healthy and tasks progressing normally. " * 5
        routine_ids: list[int] = []
        for i in range(3):
            status, body = self.request(
                "POST",
                "/api/hubbot/routines",
                {
                    "title": f"Routine {i}",
                    "prompt": f"Routine#{i} {long_prompt}" if i == 0 else f"Routine #{i}: check worker health.",
                    "schedule_kind": "interval",
                    "interval_minutes": 60,
                },
            )
            self.assertEqual(status, 201, body)
            rid = body["routine"]["id"]
            routine_ids.append(rid)
            if i == 0:
                self.sqlite_exec(
                    "UPDATE hubbot_routines SET last_summary = ? WHERE id = ?",
                    (long_routine_summary, rid),
                )

        for i in range(15):
            status, sched_body = self.request(
                "POST",
                "/api/schedules",
                {
                    "bot_id": bots[i % len(bots)],
                    "task_id": task_ids[i % len(task_ids)],
                    "theme": f"테마 {i:02d} 프로젝트 운영 점검",
                    "title": f"일정 작업 {i:02d} 배포 파이프라인 최종 검증 및 보고",
                    "why": "릴리스 일정 준수를 위해 사전 점검과 결과 공유가 필수적으로 필요합니다.",
                    "details": "담당 봇이 빌드와 테스트 결과를 확인하고 허브봇에 보고합니다.",
                    "scheduled_at": f"2026-12-20T{i % 24:02d}:00:00.000Z",
                    "duration_min": 60,
                },
            )
            self.assertEqual(status, 201, sched_body)

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)

        payload_bytes = _json_utf8_bytes(context)
        print(f"loaded-hub internal/context payload_bytes={payload_bytes}")
        self.assertLessEqual(payload_bytes, 56_000, f"internal/context over hard budget: {payload_bytes}B")
        self.assertLess(payload_bytes, 50_000, f"ordinary loaded hub regressed past 50KB: {payload_bytes}B")

        # Gate-1 #1: empty top-level arrays remain present; direct_rooms is
        # intentionally populated here so the byte budget includes capped rows.
        self.assertEqual(context["pending_approvals"], [])
        direct_rooms = context["direct_rooms"]
        self.assertEqual(len(direct_rooms), 20)
        expected_capped_room_ids = {f"direct:{bot_id}" for bot_id in bots[2:22]}
        self.assertEqual({room["id"] for room in direct_rooms}, expected_capped_room_ids)
        self.assertNotIn("direct:hubbot", {room["id"] for room in direct_rooms})
        for room in direct_rooms:
            self.assertEqual(set(room.keys()), {"id", "peer_id", "name", "updated_at"})
            self.assertNotIn("text", room)
        self.assertIn("운영봇 03", {room["name"] for room in direct_rooms})

        # Gate-1 #4: peers drop managed/is_host_container, keep numeric counters,
        # omit null/empty optional string fields, clip summary <= 80, and fit
        # the dedicated 12000-byte section budget (large enough that 30+
        # Korean-named peers never trigger destructive compaction).
        self.assertEqual(len(context["peers"]), 28)
        self.assertLessEqual(_json_utf8_bytes(context["peers"]), 12_000)
        for peer in context["peers"]:
            self.assertNotIn("managed", peer)
            self.assertNotIn("is_host_container", peer)
            self.assertIsInstance(peer["active_tasks"], int)
            self.assertIsInstance(peer["unanswered_count"], int)
            for opt_key in (
                "alias",
                "display_name",
                "agent_name",
                "host_id",
                "host_name",
                "activity",
                "activity_detail",
                "backend_status",
                "backend_error",
                "summary",
                "last_seen",
                "activity_updated_at",
            ):
                if opt_key in peer:
                    self.assertNotEqual(peer[opt_key], None, (opt_key, peer))
                    self.assertNotEqual(peer[opt_key], "", (opt_key, peer))
            if "summary" in peer:
                self.assertLessEqual(len(peer["summary"]), 80, peer["summary"])

        # Gate-1 #5: dossiers & memories keep exact Rust/test fields, drop bloat,
        # clip rule <= 200, and obey their per-section byte budgets. The byte
        # budgets may shed the oldest tail rows, so counts are upper bounds.
        self.assertLessEqual(len(context["dossiers"]), 14)
        self.assertLessEqual(len(context["memories"]), 15)
        self.assertGreater(len(context["dossiers"]), 0)
        self.assertGreater(len(context["memories"]), 0)
        self.assertLessEqual(_json_utf8_bytes(context["dossiers"]), 4_000)
        self.assertLessEqual(_json_utf8_bytes(context["memories"]), 6_000)
        bloat_keys = {"tags", "evidence", "source_bot", "coupled_tags", "hit_count", "last_used_at"}
        for bucket in (context["dossiers"], context["memories"]):
            for row in bucket:
                self.assertTrue(bloat_keys.isdisjoint(row.keys()), row)
                for req_key in ("id", "kind", "title", "rule", "verified", "active", "created_at", "updated_at"):
                    self.assertIn(req_key, row, row)
                self.assertLessEqual(len(row["rule"]), 200, row["rule"])
                for opt_key in ("scope", "expires_at", "superseded_by", "source_message_id"):
                    if opt_key in row:
                        self.assertNotEqual(row[opt_key], None, (opt_key, row))
                        self.assertNotEqual(row[opt_key], "", (opt_key, row))

        # Gate-1 #3: open task descriptions are clipped to 120 chars, only the
        # latest update entry survives at <=100 chars, and nulls are omitted.
        self.assertEqual(len(context["tasks"]), 9)
        self.assertLessEqual(_json_utf8_bytes(context["tasks"]), 14_000)
        open_tasks = [t for t in context["tasks"] if t["status"] == "in_progress"]
        self.assertEqual(len(open_tasks), 5)
        oversized_open = next(t for t in open_tasks if t["id"] == task_ids[0])
        self.assertLessEqual(len(oversized_open["description"]), 120)
        self.assertTrue(oversized_open["description"].endswith("…"), oversized_open["description"])
        for task in open_tasks:
            self.assertLessEqual(len(task["description"]), 120)
            self.assertNotIn("completed_at", task)
            self.assertNotIn("due_at", task)
            self.assertLessEqual(len(task["updates"]), 1)
            for entry in task["updates"]:
                self.assertLessEqual(len(entry["text"]), 100, entry["text"])

        # Gate-1 #2 & #6: routines keep recent_runs=[], omit empty optionals, clip prompt/last_summary,
        # and stay inside the 3000-byte routines budget.
        self.assertEqual(len(context["routines"]), 3)
        self.assertLessEqual(_json_utf8_bytes(context["routines"]), 3_000)
        for routine in context["routines"]:
            self.assertEqual(routine["recent_runs"], [])
            self.assertLessEqual(len(routine["prompt"]), 300)
            if "last_summary" in routine:
                self.assertTrue(routine["last_summary"])
                self.assertLessEqual(len(routine["last_summary"]), 180)
            self.assertNotIn("quiet_hours_start", routine)
            self.assertNotIn("quiet_hours_end", routine)

        # Gate-1 #6: recent_messages omit null/empty from_alias & reply_to_id,
        # clip text <= 320, and stay inside the 7000-byte section budget.
        self.assertEqual(len(context["recent_messages"]), 24)
        self.assertLessEqual(_json_utf8_bytes(context["recent_messages"]), 7_000)
        for message in context["recent_messages"]:
            self.assertLessEqual(len(message["text"]), 320)
            if "from_alias" in message:
                self.assertTrue(message["from_alias"])
            if "reply_to_id" in message:
                self.assertIsNotNone(message["reply_to_id"])

        # Schedules stay dieted <= 2000B.
        schedules_bytes = len(json.dumps(context["schedules"], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(schedules_bytes, 2000)

        # Public endpoints remain completely untouched (full rule/tags/description/prompt intact).
        public_memories = {m["id"]: m for m in self.user_memories()}
        sample_dossier = public_memories[dossier_ids[0]]
        self.assertGreater(len(sample_dossier["rule"]), 200)
        self.assertIn("tags", sample_dossier)
        self.assertIn("evidence", sample_dossier)
        status, tasks_pub = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200, tasks_pub)
        sample_task = next(t for t in tasks_pub["tasks"] if t["id"] == task_ids[0])
        self.assertGreater(len(sample_task["description"]), 280)
        status, routines_pub = self.request("GET", "/api/hubbot/routines")
        self.assertEqual(status, 200, routines_pub)
        sample_routine = next(r for r in routines_pub["routines"] if r["id"] == routine_ids[0])
        self.assertGreater(len(sample_routine["prompt"]), 300)

    def test_context_hard_budget_56kb_under_heavy_load(self) -> None:
        """60+ open tasks plus bloated rooms, briefing, memories, dossiers,
        approvals, routines, and direct messages still serialize <=56000 bytes.
        """
        human = self.create_peer("HeavyOwner", "human")
        bots = [self.create_peer(f"HeavyBot{i:02d}") for i in range(24)]
        long_text = "56KB 하드 상한 검증용 긴 운영 설명과 진행 메모입니다. " * 30
        task_ids: list[int] = []
        for i in range(65):
            task = self.create_task(
                f"Heavy Ops Task {i:02d} " + "room-name-padding-" * 4,
                [bots[i % len(bots)]],
                status="in_progress",
                description=f"업무#{i:02d} {long_text}",
                dispatch=False,
                due_at="2020-01-01T00:00:00.000Z",
            )
            updates = [
                {
                    "at": f"2020-01-{min(j + 1, 28):02d}T00:00:00.000Z",
                    "by": bots[i % len(bots)],
                    "kind": "note",
                    "text": f"업무#{i:02d} 진행#{j} {long_text}",
                }
                for j in range(3)
            ]
            self.sqlite_exec(
                "UPDATE tasks SET updates_json = ?, latest_update = ?, updated_at = ? WHERE id = ?",
                (json.dumps(updates, ensure_ascii=False), f"최신#{i:02d} {long_text}", "2020-02-01T00:00:00.000Z", task["id"]),
            )
            task_ids.append(task["id"])
        for i in range(20):
            self.create_task(
                f"Heavy Done Task {i:02d} " + "done-room-padding-" * 4,
                [bots[i % len(bots)]],
                status="done",
                description=f"완료#{i:02d} {long_text}",
                dispatch=False,
            )

        for i in range(30):
            self.insert_message(
                human if i % 2 == 0 else "hubbot",
                "hubbot" if i % 2 == 0 else human,
                f" heavy direct message {i:02d} " + long_text,
                "direct:hubbot",
                from_alias="HeavyOwner" if i % 2 == 0 else None,
            )
        for i, bot_id in enumerate(bots):
            self.insert_message(
                human,
                bot_id,
                f"heavy cross-room message {i:02d} " + long_text,
                f"direct:{bot_id}",
                sent_at=f"2020-03-01T00:00:{i:02d}.000Z",
            )

        for i in range(25):
            status, approval = self.request(
                "POST",
                "/api/approvals",
                {
                    "requester_id": bots[i % len(bots)],
                    "title": f"장기 승인 요청 {i:02d} " + "approval-title-padding-" * 3,
                    "summary": f"승인#{i:02d} {long_text}"[:1900],
                },
            )
            self.assertEqual(status, 201, approval)

        self.sqlite_exec("DELETE FROM hubbot_memories WHERE source_bot = 'hubbot-default'")
        for i in range(20):
            self.create_memory(
                f"Heavy dossier {i:02d}",
                f"도시에#{i:02d} {long_text}"[:950],
                kind="dossier" if i % 2 == 0 else "fact",
                scope=f"bot:heavy-{i:02d}",
            )
            self.create_memory(
                f"Heavy memory {i:02d}",
                f"메모리#{i:02d} {long_text}"[:950],
                kind="rule",
            )
        for i in range(8):
            status, routine = self.request(
                "POST",
                "/api/hubbot/routines",
                {
                    "title": f"Heavy routine {i:02d}",
                    "prompt": f"루틴#{i:02d} {long_text}",
                    "schedule_kind": "interval",
                    "interval_minutes": 30,
                },
            )
            self.assertEqual(status, 201, routine)
        for i in range(12):
            status, state = self.request(
                "POST",
                "/api/shared-states",
                {
                    "bot_id": bots[i % len(bots)],
                    "topic": f"heavy-ledger-{i:02d}",
                    "summary": f"원장#{i:02d} {long_text}"[:590],
                    "next_action": f"다음 조치 {i:02d} " + "next-" * 40,
                    "status": "in_progress",
                },
            )
            self.assertEqual(status, 201, state)

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        payload_bytes = _json_utf8_bytes(context)
        print(f"heavy-load internal/context payload_bytes={payload_bytes}")
        self.assertLessEqual(payload_bytes, 56_000, f"internal/context over hard budget: {payload_bytes}B")
        self.assertTrue(context.get("context_truncated"), "heavy-load context must report deterministic truncation")

        for key in (
            "hub_version",
            "hub_capabilities",
            "config",
            "current_time",
            "mode",
            "hub_settings",
            "peers",
            "tasks",
            "rooms",
            "direct_rooms",
            "memories",
            "skills",
            "routines",
            "schedules",
            "briefing",
            "recent_messages",
            "pending_approvals",
            "dossiers",
            "shared_states",
        ):
            self.assertIn(key, context)
        section_budgets = {
            "tasks": 14_000,
            "recent_messages": 7_000,
            "memories": 6_000,
            "dossiers": 4_000,
            "peers": 12_000,
            "routines": 3_000,
            "schedules": 2_000,
            "shared_states": 4_000,
        }
        for key, budget in section_budgets.items():
            self.assertLessEqual(_json_utf8_bytes(context[key]), budget, key)
        self.assertLessEqual(len(context["pending_approvals"]), 20)
        self.assertLessEqual(len(context["direct_rooms"]), 20)
        self.assertIsInstance(context["briefing"], dict)

    def test_recent_direct_messages_excludes_transient_fillers_before_slicing_24(self) -> None:
        human = self.create_peer("OwnerFiller", "human")
        fillers = [
            "확인·처리할 항목이 많아 별도 작업 세션(#41)으로 이어서 진행할게요.",
            "관련 내용을 확인하는 데 시간이 조금 더 걸리고 있어요.",
            "작업을 끊지 않고 계속 진행 중입니다.",
            "끊지 않고 계속 확인 중이에요.",
        ]
        # Insert 26 genuine messages interleaved with 8 transient filler rows.
        for i in range(26):
            self.insert_message(
                human if i % 2 == 0 else "hubbot",
                "hubbot" if i % 2 == 0 else human,
                f"실제 대화 메시지 #{i:02d}",
                "direct:hubbot",
            )
            if i >= 18:
                self.insert_message("hubbot", human, fillers[i % len(fillers)], "direct:hubbot")

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        recent = context["recent_messages"]
        self.assertEqual(len(recent), 24)
        for message in recent:
            for marker in (
                "확인·처리할 항목이 많아 별도 작업 세션",
                "관련 내용을 확인하는 데 시간이 조금 더 걸리고 있어요",
                "작업을 끊지 않고 계속 진행 중",
                "끊지 않고 계속 확인 중",
            ):
                self.assertNotIn(marker, message["text"])
        # Because fillers were excluded BEFORE slicing, all 24 slots carry genuine
        # messages #25 down to #02 (newest-first).
        self.assertEqual(recent[0]["text"], "실제 대화 메시지 #25")
        self.assertEqual(recent[-1]["text"], "실제 대화 메시지 #02")


class RoomMessageSearchTests(MightyOpsTestCase):
    """GET /api/hubbot/rooms/search: FTS5 multi-word + filters + Korean fallback."""

    def _fixture(self) -> dict[str, Any]:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("ReporterBot")
        recent = _now_iso()
        self.insert_message(human, bot, "deploy the rollback script now", "grp:ops", sent_at=recent)
        self.insert_message(bot, human, "deploy the config change", "grp:ops", sent_at=recent)
        self.insert_message(human, bot, "rollout checklist reviewed", "grp:ops", sent_at=recent)
        self.insert_message(human, bot, "deploy the legacy migration", "grp:ops", sent_at="2020-01-01T00:00:00.000Z")
        self.insert_message(human, bot, "모듈리팩터링완료", "grp:ops", sent_at=recent)
        self.insert_message(human, bot, "progress 80% done", "grp:ops", sent_at=recent)
        self.insert_message(
            human,
            bot,
            "very long message " + "y" * 600 + " end",
            "grp:ops",
            sent_at=recent,
        )
        return {"human": human, "bot": bot}

    def test_fts5_index_populated_and_multi_word_search(self) -> None:
        self._fixture()
        # The FTS5 external-content index exists and the triggers populated it.
        fts_rows = self.sqlite_one("SELECT COUNT(*) FROM messages_fts")
        self.assertGreater(int(fts_rows[0]), 0)
        triggers = self.sqlite_one(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' AND name IN ('messages_fts_ai', 'messages_fts_ad', 'messages_fts_au')"
        )
        self.assertEqual(int(triggers[0]), 3)

        # 401 without a token on both spellings.
        for path in ("/api/hubbot/rooms/search", "/hubbot/rooms/search"):
            with self.subTest(path=path):
                status, payload = self.request("GET", f"{path}?q=deploy", token=None)
                self.assertEqual(status, 401, payload)

        for path in ("/api/hubbot/rooms/search", "/hubbot/rooms/search"):
            with self.subTest(path=path):
                status, payload = self.request("GET", f"{path}?q=deploy%20rollback")
                self.assertEqual(status, 200, payload)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["query"], "deploy rollback")
                self.assertEqual(len(payload["hits"]), 1)
                hit = payload["hits"][0]
                self.assertIn("rollback", hit["text"])
                self.assertEqual(hit["room_id"], "grp:ops")
                self.assertEqual(set(hit.keys()), {"id", "room_id", "from_name", "text", "sent_at"})
                self.assertTrue(hit["sent_at"])

        status, payload = self.request("GET", "/api/hubbot/rooms/search?q=deploy")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["hits"]), 3)

    def test_from_id_since_hours_room_and_limit_filters(self) -> None:
        fixture = self._fixture()
        human = fixture["human"]

        # from_id keeps only the human-authored deploy messages (2 of 3).
        status, payload = self.request("GET", f"/api/hubbot/rooms/search?q=deploy&from_id={human}")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["hits"]), 2)
        self.assertTrue(all(hit["text"].startswith("deploy") for hit in payload["hits"]))

        # since_hours=1 drops the 2020 legacy message, keeps the recent ones.
        status, payload = self.request("GET", "/api/hubbot/rooms/search?q=deploy&since_hours=1")
        self.assertEqual(status, 200, payload)
        texts = [hit["text"] for hit in payload["hits"]]
        self.assertNotIn("deploy the legacy migration", texts)
        self.assertIn("deploy the rollback script now", texts)

        status, payload = self.request("GET", "/api/hubbot/rooms/search?q=deploy")
        self.assertIn("deploy the legacy migration", [hit["text"] for hit in payload["hits"]])

        status, payload = self.request("GET", "/api/hubbot/rooms/search?q=deploy&room_id=grp%3Aops")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["hits"])

        status, payload = self.request("GET", "/api/hubbot/rooms/search?q=deploy&limit=1")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["hits"]), 1)

    def test_korean_substring_and_symbol_queries_fall_back_to_like(self) -> None:
        self._fixture()
        # "팩터링" is a mid-token substring: FTS5 prefix matching cannot hit it,
        # so the search must fall back to the LIKE scan and still find it.
        status, payload = self.request("GET", "/api/hubbot/rooms/search?q=%ED%8C%A9%ED%84%B0%EB%A7%81")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["hits"]), 1)
        self.assertIn("모듈리팩터링완료", payload["hits"][0]["text"])

        # Whole-token Korean prefix works on the FTS fast path.
        status, payload = self.request("GET", "/api/hubbot/rooms/search?q=%EB%AA%A8%EB%93%88%EB%A6%AC")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["hits"]), 1)
        self.assertIn("모듈리팩터링완료", payload["hits"][0]["text"])

        # A pure-symbol query (only "%") cannot form an FTS term: LIKE with
        # wildcard escaping answers it.
        status, payload = self.request("GET", "/api/hubbot/rooms/search?q=%25")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["hits"]), 1)
        self.assertIn("progress 80% done", payload["hits"][0]["text"])

        # Hit text is clipped to <= 320 chars (plus the ellipsis).
        status, payload = self.request("GET", "/api/hubbot/rooms/search?q=very%20long")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["hits"]), 1)
        self.assertLessEqual(len(payload["hits"][0]["text"]), 321)

    def test_invalid_query_params_rejected(self) -> None:
        for query in ("", "q=", "q=deploy&since_hours=-1", "q=deploy&limit=0"):
            with self.subTest(query=query):
                status, payload = self.request("GET", f"/api/hubbot/rooms/search?{query}")
                self.assertEqual(status, 400, payload)


class ThreeTierMemoryTests(MightyOpsTestCase):
    """Provenance, TTL, scoped upsert supersession and suppression ranking."""

    def test_dossier_upsert_by_scope_supersedes_prior_revision(self) -> None:
        first = self.create_memory(
            "KBot 프로필 v1",
            "KBot은 결제 모듈 담당.",
            kind="dossier",
            scope="bot:kbot",
            source_message_id=12345,
            upsert_by_scope=True,
        )
        second = self.create_memory(
            "KBot 프로필 v2",
            "KBot은 결제 모듈 담당, 2025년부터 정산도 담당.",
            kind="dossier",
            scope="bot:kbot",
            upsert_by_scope=True,
        )
        self.assertEqual(first["source_message_id"], 12345)
        self.assertTrue(first["active"])
        self.assertIsNone(first["superseded_by"])

        all_memories = {m["id"]: m for m in self.user_memories()}
        self.assertIn(first["id"], all_memories)
        self.assertIn(second["id"], all_memories)
        superseded = all_memories[first["id"]]
        self.assertFalse(superseded["active"])
        self.assertEqual(superseded["superseded_by"], second["id"])
        self.assertTrue(all_memories[second["id"]]["active"])
        self.assertIsNone(all_memories[second["id"]]["superseded_by"])

        active = {m["id"] for m in self.user_memories(active_only=True)}
        self.assertIn(second["id"], active)
        self.assertNotIn(first["id"], active)

        # Dossier context key exposes exactly the live revision.
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        self.assertEqual(
            [dossier["title"] for dossier in context["dossiers"]],
            ["KBot 프로필 v2"],
        )

        # Explicit single-row supersede without scope matching.
        standalone = self.create_memory("단독 규칙", "독립 실행 규칙", kind="rule")
        replacement = self.create_memory(
            "단독 규칙 v2",
            "대체된 독립 규칙",
            kind="rule",
            supersedes_id=standalone["id"],
        )
        all_memories = {m["id"]: m for m in self.user_memories()}
        self.assertFalse(all_memories[standalone["id"]]["active"])
        self.assertEqual(all_memories[standalone["id"]]["superseded_by"], replacement["id"])

    def test_context_memories_and_dossiers_have_zero_id_overlap(self) -> None:
        self.create_memory(
            "PiPi 상태 브리프",
            "PiPi 최신 상태 요약.",
            kind="dossier",
            scope="ckldym48",
            upsert_by_scope=True,
        )
        self.create_memory(
            "PiPi 팩트",
            "PiPi 관련 팩트.",
            kind="fact",
            scope="PiPi",
            upsert_by_scope=True,
        )
        self.create_memory("카논 규칙", "항상 지키는 규칙", kind="canon")
        self.create_memory("실수 교훈", "되풀이하지 말 것", kind="mistake")

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        memory_ids = {m["id"] for m in context["memories"]}
        dossier_ids = {d["id"] for d in context["dossiers"]}
        self.assertEqual(memory_ids & dossier_ids, set())

        dossier_kinds = {d.get("kind") for d in context["dossiers"]}
        self.assertIn("dossier", dossier_kinds)
        self.assertIn("fact", dossier_kinds)
        memory_kinds = {m.get("kind") for m in context["memories"]}
        self.assertIn("canon", memory_kinds)
        self.assertIn("mistake", memory_kinds)
        self.assertNotIn("dossier", memory_kinds)
        self.assertNotIn("fact", memory_kinds)

    def test_same_title_dossier_upsert_across_scopes_supersedes_older(self) -> None:
        first = self.create_memory(
            "PiPi 상태 브리프",
            "첫 브리프 (ckldym48 스코프).",
            kind="dossier",
            scope="ckldym48",
            upsert_by_scope=True,
        )
        # Same-title `fact` row must never be superseded by dossier logic.
        fact = self.create_memory(
            "PiPi 상태 브리프",
            "같은 제목의 팩트 행.",
            kind="fact",
            scope="fact-scope",
            upsert_by_scope=True,
        )
        second = self.create_memory(
            "PiPi 상태 브리프",
            "최신 브리프 (PiPi 스코프).",
            kind="dossier",
            scope="PiPi",
            upsert_by_scope=True,
        )

        all_memories = {m["id"]: m for m in self.user_memories()}
        self.assertFalse(all_memories[first["id"]]["active"])
        self.assertEqual(all_memories[first["id"]]["superseded_by"], second["id"])
        self.assertTrue(all_memories[second["id"]]["active"])
        self.assertIsNone(all_memories[second["id"]]["superseded_by"])
        self.assertTrue(all_memories[fact["id"]]["active"])
        self.assertIsNone(all_memories[fact["id"]]["superseded_by"])

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        active_dossier_titles = [d["title"] for d in context["dossiers"] if d.get("kind") == "dossier"]
        self.assertEqual(active_dossier_titles, ["PiPi 상태 브리프"])

    def test_ttl_and_expires_at_lifecycle(self) -> None:
        now_ms = int(time.time() * 1000)
        ttl_memory = self.create_memory("임시 규칙", "1시간 동안만 유효", ttl_hours=1)
        self.assertIsNotNone(ttl_memory["expires_at"])
        self.assertGreater(ttl_memory["expires_at"], now_ms)
        self.assertLess(ttl_memory["expires_at"], now_ms + 3_700_000)

        expired = self.create_memory(
            "만료된 규칙",
            "이미 지난 TTL",
            expires_at=now_ms - 100_000,
        )
        self.assertIsNotNone(expired["expires_at"])

        # Active view excludes the expired row; the full listing keeps it.
        active_ids = {m["id"] for m in self.user_memories(active_only=True)}
        self.assertIn(ttl_memory["id"], active_ids)
        self.assertNotIn(expired["id"], active_ids)
        all_ids = {m["id"] for m in self.user_memories()}
        self.assertIn(expired["id"], all_ids)

        # Hygiene reports the expired row.
        status, audit = self.request("GET", "/api/hubbot/internal/self-audit")
        self.assertEqual(status, 200, audit)
        self.assertEqual(set(audit["memory_hygiene"].keys()), MEMORY_HYGIENE_KEYS)
        self.assertGreaterEqual(audit["memory_hygiene"]["expired_count"], 1)

    def test_suppression_silences_briefing_false_positives(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("FlakyBot")
        # Stalled task (updated long ago) + degraded backend + unanswered room.
        stalled = self.create_task("멈춤 의심 업무", [bot], status="in_progress", dispatch=False)
        self.sqlite_exec("UPDATE tasks SET updated_at = '2020-01-01T00:00:00.000Z' WHERE id = ?", (stalled["id"],))
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = 'flaky upstream' WHERE id = ?",
            (bot,),
        )
        self.insert_message(human, bot, "상태 알려줘", f"direct:{bot}")

        before = self.briefing()
        self.assertEqual(len(before["degraded_bots"]), 1)
        self.assertEqual(len(before["stalled_tasks"]), 1)
        self.assertEqual(len(before["unanswered_rooms"]), 1)
        self.assertEqual(before.get("suppressed_count", 0), 0)
        baseline_needs = before["needs_you_count"]
        self.assertGreaterEqual(baseline_needs, 3)

        # peer:<bot> silences both the degraded bot and the unanswered room.
        self.create_memory(
            "FlakyBot 알림 억제",
            "FlakyBot의 일시적 알림은 무시한다.",
            kind="suppression",
            scope=f"peer:{bot}",
        )
        after_peer = self.briefing()
        self.assertEqual(after_peer["degraded_bots"], [])
        self.assertEqual(after_peer["unanswered_rooms"], [])
        self.assertEqual(len(after_peer["stalled_tasks"]), 1)
        self.assertGreaterEqual(after_peer["suppressed_count"], 2)
        self.assertLess(after_peer["needs_you_count"], baseline_needs)

        # task:<id> additionally silences the stalled task.
        self.create_memory(
            "멈춤 업무 억제",
            "해당 업무의 멈춤 알림은 무시한다.",
            kind="suppression",
            scope=f"task:{stalled['id']}",
        )
        after_task = self.briefing()
        self.assertEqual(after_task["stalled_tasks"], [])
        self.assertGreaterEqual(after_task["suppressed_count"], 3)
        self.assertEqual(after_task["needs_you_count"], 0)

        # room:<room_id> tokens silence signals living in a specific room.
        other = self.create_peer("QuietBot")
        stalled2 = self.create_task("두번째 멈춤 업무", [other], status="in_progress", dispatch=False)
        self.sqlite_exec("UPDATE tasks SET updated_at = '2020-01-01T00:00:00.000Z' WHERE id = ?", (stalled2["id"],))
        self.insert_message(human, other, "답변 부탁", f"direct:{other}")
        mid = self.briefing()
        self.assertEqual(len(mid["stalled_tasks"]), 1)
        self.assertEqual(len(mid["unanswered_rooms"]), 1)
        self.create_memory(
            "직접방 억제",
            "해당 봇 직접방 미응답은 무시한다.",
            kind="suppression",
            scope=f"room:direct:{other}",
        )
        self.create_memory(
            "업무방 억제",
            "해당 업무방의 멈춤 알림은 무시한다.",
            kind="suppression",
            scope=f"room:{stalled2['room_id']}",
        )
        final = self.briefing()
        self.assertEqual(final["stalled_tasks"], [])
        self.assertEqual(final["unanswered_rooms"], [])
        self.assertEqual(final["needs_you_count"], 0)
        self.assertGreaterEqual(final["suppressed_count"], 5)

        # An EXPIRED suppression no longer silences anything.
        ghost = self.create_peer("GhostBot")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = 'ghost upstream' WHERE id = ?",
            (ghost,),
        )
        self.create_memory(
            "만료된 억제",
            "이미 만료된 억제 규칙",
            kind="suppression",
            scope=f"peer:{ghost}",
            expires_at=int(time.time() * 1000) - 1,
        )
        revived = self.briefing()
        self.assertEqual([b["id"] for b in revived["degraded_bots"]], [ghost])
        self.assertEqual(revived["needs_you_count"], 1)

    def test_memory_search_ranking_filters_and_telemetry(self) -> None:
        title_hit = self.create_memory("결제 모듈 운영 규칙", "결제 모듈은 금요일 배포 금지", kind="rule")
        rule_hit = self.create_memory("배치 규칙", "결제 모듈은 야간 배치로 정산한다", kind="rule", verified=True)
        self.create_memory("무관 규칙", "회의록은 3분 안에 요약한다", kind="rule")
        dossier = self.create_memory("KBot 도시에", "KBot은 결제 모듈 담당", kind="dossier", scope="bot:kbot")

        for path in ("/api/hubbot/memories/search", "/hubbot/memories/search"):
            with self.subTest(path=path):
                status, payload = self.request("GET", f"{path}?q=%EA%B2%B0%EC%A0%9C")
                self.assertEqual(status, 200, payload)
                self.assertTrue(payload["ok"])
                titles = [memory["title"] for memory in payload["memories"]]
                self.assertEqual(titles[:2], [title_hit["title"], rule_hit["title"]])
                self.assertNotIn("무관 규칙", titles)

        status, payload = self.request("GET", "/api/hubbot/memories/search?q=%EA%B2%B0%EC%A0%9C&kind=dossier")
        self.assertEqual(status, 200, payload)
        self.assertEqual([m["title"] for m in payload["memories"]], [dossier["title"]])

        status, payload = self.request("GET", "/api/hubbot/memories/search?kind=suppression")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["memories"], [])

        status, payload = self.request("GET", "/api/hubbot/memories/search?q=%EA%B2%B0%EC%A0%9C&limit=1")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["memories"]), 1)
        self.assertEqual(payload["memories"][0]["title"], title_hit["title"])

        # hit_count / last_used_at telemetry accumulates across searches.
        status, first = self.request("GET", "/api/hubbot/memories/search?q=%EA%B2%B0%EC%A0%9C")
        self.assertEqual(status, 200, first)
        status, second = self.request("GET", "/api/hubbot/memories/search?q=%EA%B2%B0%EC%A0%9C")
        self.assertEqual(status, 200, second)
        by_title = {m["title"]: m for m in second["memories"]}
        self.assertGreaterEqual(by_title[title_hit["title"]]["hit_count"], 2)
        self.assertIsNotNone(by_title[title_hit["title"]]["last_used_at"])

        # Superseded/inactive rows never surface in search.
        self.create_memory(
            "결제 모듈 운영 규칙 v2",
            "결제 모듈은 주말 배포 금지",
            kind="rule",
            supersedes_id=title_hit["id"],
        )
        status, payload = self.request("GET", "/api/hubbot/memories/search?q=%EA%B2%B0%EC%A0%9C")
        self.assertEqual(status, 200, payload)
        titles = [m["title"] for m in payload["memories"]]
        self.assertNotIn(title_hit["title"], titles)
        self.assertIn("결제 모듈 운영 규칙 v2", titles)

        # Empty q degrades to a plain recent list; bad limit is rejected.
        status, payload = self.request("GET", "/api/hubbot/memories/search")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["memories"])
        status, payload = self.request("GET", "/api/hubbot/memories/search?limit=0")
        self.assertEqual(status, 400, payload)

        # 401 without a token.
        status, payload = self.request("GET", "/api/hubbot/memories/search?q=x", token=None)
        self.assertEqual(status, 401, payload)

    def test_memory_post_passes_through_tier_fields(self) -> None:
        now_ms = int(time.time() * 1000)
        memory = self.create_memory(
            "출처가 있는 규칙",
            "메시지 #99에서 추출한 규칙",
            kind="mistake",
            source_message_id=99,
            expires_at=now_ms + 60_000,
            tags=["provenance"],
        )
        self.assertEqual(memory["kind"], "mistake")
        self.assertEqual(memory["source_message_id"], 99)
        self.assertEqual(memory["expires_at"], now_ms + 60_000)
        self.assertEqual(memory["tags"], ["provenance"])
        # Junk values normalize safely instead of poisoning the row.
        junk = self.create_memory("정크 입력 규칙", "정크 필드 무시", kind="nonsense", source_message_id="abc", ttl_hours=-5)
        self.assertEqual(junk["kind"], "rule")
        self.assertIsNone(junk["source_message_id"])
        self.assertIsNone(junk["expires_at"])


class SelfAuditAndSettingsTests(MightyOpsTestCase):
    """GET /internal/self-audit and POST /internal/settings contracts."""

    def test_self_audit_contract_and_counters(self) -> None:
        bot = self.create_peer("WorkerBot")
        for i in range(3):
            self.create_task(f"완료 업무 {i}", [bot], status="done", dispatch=False)
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": bot, "title": "배포 승인", "summary": "확인 부탁드립니다", "options": ["승인", "거절"]},
        )
        self.assertEqual(status, 201, payload)
        self.create_memory("억제 규칙", "일시적 알림 무시", kind="suppression", scope="peer:x")

        for path in ("/api/hubbot/internal/self-audit", "/hubbot/internal/self-audit"):
            with self.subTest(path=path):
                status, audit = self.request("GET", path)
                self.assertEqual(status, 200, audit)
                self.assertTrue(audit["ok"])
                self.assertEqual(set(audit.keys()), SELF_AUDIT_KEYS)
                self.assertEqual(audit["runtime"], "rust")
                self.assertIsInstance(audit["rust_health"], dict)
                self.assertIs(audit["rust_health"]["ok"], False)
                self.assertTrue(str(audit["rust_health"].get("error", "")).strip())
                self.assertEqual(set(audit["hub_settings"].keys()), HUB_SETTINGS_KEYS)
                self.assertEqual(set(audit["memory_hygiene"].keys()), MEMORY_HYGIENE_KEYS)
                self.assertEqual(audit["pending_approvals_count"], 1)
                self.assertEqual(audit["hideable_completed_rooms_count"], 3)
                self.assertEqual(audit["active_suppressions"], 1)
                self.assertGreaterEqual(audit["memory_hygiene"]["dossier_count"], 0)
                self.assertEqual(audit["routine_failures"], [])
                self.assertEqual(audit["stale_hosts"], [])
                self.assertEqual(audit["disconnected_hosts"], [])
                self.assertIsInstance(audit["generated_at"], str)
                self.assertIsInstance(audit["hub_version"], str)

        # 401 without a token on both spellings.
        for path in ("/api/hubbot/internal/self-audit", "/hubbot/internal/self-audit"):
            with self.subTest(path=path):
                status, payload = self.request("GET", path, token=None)
                self.assertEqual(status, 401, payload)

    def test_self_audit_routine_hygiene_findings(self) -> None:
        def create_routine(title: str, prompt: str, interval: int, enabled: bool = True) -> int:
            status, body = self.request(
                "POST",
                "/api/hubbot/routines",
                {
                    "title": title,
                    "prompt": prompt,
                    "schedule_kind": "interval",
                    "interval_minutes": interval,
                    "enabled": enabled,
                },
            )
            self.assertEqual(status, 201, body)
            return int(body["routine"]["id"])

        fast = create_routine("Fast probe", "Check server status", 15)
        slow = create_routine("Slow probe", "  check   SERVER status ", 120)
        stale = create_routine("Old paused", "Summarize weekly metrics", 240, enabled=False)
        fresh = create_routine("Fresh paused", "Collect release notes", 240, enabled=False)
        now_ms = int(time.time() * 1000)
        self.sqlite_exec(
            "UPDATE hubbot_routines SET updated_at = ? WHERE id = ?",
            (now_ms - 20 * 86_400_000, stale),
        )
        runs = (
            [(slow, "silent")] * 3 + [(slow, "ok")]
            + [(fast, "silent")] * 2 + [(fast, "ok")]
            + [(fresh, "silent")] * 2
        )
        self.sqlite_many(
            "INSERT INTO hubbot_routine_runs (routine_id, trigger, status, started_at, finished_at) "
            "VALUES (?, 'schedule', ?, ?, ?)",
            [(routine_id, run_status, now_ms, now_ms) for routine_id, run_status in runs],
        )

        for path in ("/api/hubbot/internal/self-audit", "/hubbot/internal/self-audit"):
            with self.subTest(path=path):
                status, audit = self.request("GET", path)
                self.assertEqual(status, 200, audit)
                hygiene = audit["routine_hygiene"]
                self.assertEqual(hygiene["total_routines"], 4)
                self.assertEqual(hygiene["active_routines"], 2)
                self.assertEqual(hygiene["paused_routines"], 2)
                self.assertEqual(
                    hygiene["over_frequent"],
                    [{"id": fast, "title": "Fast probe", "interval_minutes": 15}],
                )
                self.assertEqual(
                    hygiene["noisy_silent"],
                    [{"id": slow, "title": "Slow probe", "silent_runs": 3, "total_runs": 4, "silent_ratio": 0.75}],
                )
                self.assertEqual([item["id"] for item in hygiene["stale_paused"]], [stale])
                self.assertEqual(hygiene["stale_paused"][0]["title"], "Old paused")
                self.assertEqual(len(hygiene["duplicate_prompts"]), 1)
                duplicate = hygiene["duplicate_prompts"][0]
                self.assertEqual(sorted(duplicate["routine_ids"]), sorted([fast, slow]))
                self.assertEqual(sorted(duplicate["titles"]), ["Fast probe", "Slow probe"])
                self.assertEqual(duplicate["prompt_prefix"], "check server status")

    def test_settings_update_hide_completed_and_validation(self) -> None:
        bot = self.create_peer("WorkerBot")
        done = [self.create_task(f"완료 업무 {i}", [bot], status="done", dispatch=False) for i in range(2)]

        status, payload = self.request(
            "POST",
            "/api/hubbot/internal/settings",
            {"auto_task_enabled": True, "auto_split_task_enabled": True, "auto_hide_completed": True},
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["hidden_added_count"], 0)
        self.assertEqual(set(payload["hub_settings"].keys()), HUB_SETTINGS_KEYS)
        self.assertTrue(payload["hub_settings"]["auto_task_enabled"])
        self.assertTrue(payload["hub_settings"]["auto_split_task_enabled"])
        self.assertTrue(payload["hub_settings"]["auto_hide_completed"])

        status, snapshot = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200, snapshot)
        self.assertTrue(snapshot["auto_task_enabled"])
        self.assertTrue(snapshot["auto_split_task_enabled"])

        status, prefs = self.request("GET", "/api/rooms/hidden")
        self.assertEqual(status, 200, prefs)
        self.assertTrue(prefs["auto_hide_completed"])

        # hide_completed_rooms executes the bulk hide and reports the count.
        status, payload = self.request("POST", "/api/hubbot/internal/settings", {"hide_completed_rooms": True})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["hidden_added_count"], 2)
        self.assertEqual(set(self._hidden_ids()), {f"task:{task['id']}" for task in done})

        status, audit = self.request("GET", "/api/hubbot/internal/self-audit")
        self.assertEqual(status, 200, audit)
        self.assertEqual(audit["hideable_completed_rooms_count"], 0)

        # Idempotent second run adds nothing.
        status, payload = self.request("POST", "/api/hubbot/internal/settings", {"hide_completed_rooms": True})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["hidden_added_count"], 0)

        # The dashboard alias accepts a bodyless POST (Cloudflare-style).
        status, payload = self.request("POST", "/hubbot/internal/settings")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["hidden_added_count"], 0)

        # Invalid payloads are rejected cleanly.
        for body in ({"auto_task_enabled": "yes"}, {"auto_split_task_enabled": 1}, {"auto_hide_completed": None}):
            with self.subTest(body=body):
                status, payload = self.request("POST", "/api/hubbot/internal/settings", body)
                self.assertEqual(status, 400, payload)

        # 401 without a token on both spellings.
        for path in ("/api/hubbot/internal/settings", "/hubbot/internal/settings"):
            with self.subTest(path=path):
                status, payload = self.request("POST", path, {"auto_task_enabled": False}, token=None)
                self.assertEqual(status, 401, payload)

        # Toggling back off round-trips through the snapshot.
        status, payload = self.request("POST", "/api/hubbot/internal/settings", {"auto_task_enabled": False})
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["hub_settings"]["auto_task_enabled"])

    def _hidden_ids(self) -> list[str]:
        status, prefs = self.request("GET", "/api/rooms/hidden")
        self.assertEqual(status, 200, prefs)
        return list(prefs["hidden_room_ids"])


class RuntimeHealthProbeRetryTests(MightyOpsTestCase):
    use_rust_mock = True

    def test_single_transient_health_failure_recovers_on_retry(self) -> None:
        assert self.rust is not None
        with self.rust.lock:
            self.rust.requests.clear()
        self.rust.health_failures_remaining = 1

        status, payload = self.request("GET", "/api/hubbot/runtime")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["runtime"], "rust")
        self.assertTrue(payload["rust_healthy"], payload)
        self.assertEqual(payload["rust_health"]["runtime"], "rust")
        probes = self.rust.received("GET", "/health")
        self.assertEqual(len(probes), 2, probes)

    def test_consecutive_health_failures_report_unhealthy(self) -> None:
        assert self.rust is not None
        with self.rust.lock:
            self.rust.requests.clear()
        self.rust.health_failures_remaining = 2

        status, payload = self.request("GET", "/api/hubbot/runtime")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["runtime"], "rust")
        self.assertFalse(payload["rust_healthy"])
        self.assertNotIn("rust_health", payload)
        probes = self.rust.received("GET", "/health")
        self.assertEqual(len(probes), 2, probes)


class BotReportDigestionTests(MightyOpsTestCase):
    """Rust-first bot-report digestion with graceful raw-relay fallback."""

    use_rust_mock = True

    def test_digested_true_suppresses_raw_relay(self) -> None:
        self.create_peer("ceo", role="human")
        bot = self.create_peer("Hunter")
        self.rust.bot_report_payload = {"ok": True, "digested": True}
        outreach_id = self.outreach(bot)

        self.bot_reply(bot, outreach_id, "Task #6은 80% 진행 중입니다.")

        reports = _wait_for(
            lambda: self.rust.received("POST", "/internal/bot-report"),
            timeout=5.0,
            description="Rust bot-report forward",
        )
        self.assertEqual(len(reports), 1)
        report = reports[0]
        self.assertEqual(report["headers"].get("authorization"), f"Bearer {TOKEN}")
        body = report["body"]
        self.assertEqual(body["bot_id"], bot)
        self.assertEqual(body["bot_name"], "Hunter")
        self.assertEqual(body["text"], "Task #6은 80% 진행 중입니다.")
        self.assertEqual(body["room_id"], f"direct:{bot}")
        self.assertIsInstance(body["report_message_id"], int)
        self.assertIsInstance(body.get("config"), dict, body)
        self.assertIn("provider", body["config"])
        self.assertIn("model", body["config"])

        # Give the deferred relay path ample time to (wrongly) fire.
        time.sleep(0.75)
        self.assertEqual(self.relay_messages(), [], "digested report must not produce a raw relay")

    def test_digested_false_falls_back_to_raw_relay(self) -> None:
        self.create_peer("ceo", role="human")
        bot = self.create_peer("Hunter")
        self.rust.bot_report_payload = {"ok": True, "digested": False}
        outreach_id = self.outreach(bot)

        self.bot_reply(bot, outreach_id, "Task #7은 검토 중입니다.")

        relay = _wait_for(
            self.relay_messages,
            timeout=5.0,
            description="raw relay fallback",
        )
        self.assertEqual(len(relay), 1)
        self.assertIn("Hunter", relay[0]["text"])
        self.assertIn("검토 중", relay[0]["text"])

    def test_sidecar_503_falls_back_to_raw_relay(self) -> None:
        self.create_peer("ceo", role="human")
        bot = self.create_peer("Hunter")
        self.rust.bot_report_status = 503
        # Explicit typed G1-B Rust 503 backpressure rejection proves the sidecar
        # did not stage the report (untyped proxy 503s stay in durable `unknown`
        # reconciliation so a proxy error after stage commit never double-relays).
        self.rust.bot_report_payload = {
            "ok": False,
            "accepted": False,
            "staged": False,
            "digested": False,
            "reason": "backpressure_capacity",
        }
        outreach_id = self.outreach(bot)

        self.bot_reply(bot, outreach_id, "Task #8은 완료했습니다.")

        relay = _wait_for(
            self.relay_messages,
            timeout=5.0,
            description="raw relay after 503",
        )
        self.assertEqual(len(relay), 1)
        self.assertIn("완료했습니다", relay[0]["text"])

    def test_rust_turn_history_sends_24_clean_entries_with_id_and_sent_at(self) -> None:
        human = self.create_peer("ceo", role="human")
        fillers = [
            "확인·처리할 항목이 많아 별도 작업 세션(#77)으로 이어서 진행할게요.",
            "관련 내용을 확인하는 데 시간이 조금 더 걸리고 있어요.",
            "작업을 끊지 않고 계속 진행 중입니다.",
            "끊지 않고 계속 확인 중입니다.",
        ]
        # Seed 25 genuine messages interleaved with transient fillers.
        for i in range(25):
            self.insert_message(
                human if i % 2 == 0 else "hubbot",
                "hubbot" if i % 2 == 0 else human,
                f"히스토리 본문 #{i:02d}",
                "direct:hubbot",
            )
            if i >= 17:
                self.insert_message("hubbot", human, fillers[i % len(fillers)], "direct:hubbot")

        status, sent = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "지금 상태 알려줘"},
        )
        self.assertEqual(status, 201, sent)

        turns = _wait_for(
            lambda: self.rust.received("POST", "/internal/turn"),
            timeout=5.0,
            description="Rust /internal/turn history payload",
        )
        history = turns[0]["body"]["history"]
        self.assertEqual(len(history), 24, history)
        # Chronological order (oldest -> newest). Issue #224: the just-sent
        # prompt travels as `text`/`message_id` and is excluded from history,
        # so the window holds the 24 prior entries (#01..#24).
        ids = [entry["id"] for entry in history]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(history[-1]["content"], "히스토리 본문 #24")
        self.assertEqual(history[0]["content"], "히스토리 본문 #01")
        self.assertEqual(turns[0]["body"]["text"], "지금 상태 알려줘")
        self.assertNotIn(turns[0]["body"]["message_id"], ids)
        for entry in history:
            self.assertIsInstance(entry.get("id"), int)
            self.assertGreater(entry["id"], 0)
            self.assertIsInstance(entry.get("sent_at"), str)
            self.assertTrue(entry["sent_at"].strip())
            self.assertIn(entry.get("role"), ("user", "assistant"))
            for marker in (
                "확인·처리할 항목이 많아 별도 작업 세션",
                "관련 내용을 확인하는 데 시간이 조금 더 걸리고 있어요",
                "작업을 끊지 않고 계속 진행 중",
                "끊지 않고 계속 확인 중",
            ):
                self.assertNotIn(marker, entry["content"])


class DeprecatedBunEnvWithSidecarTests(MightyOpsTestCase):
    """3A-2b final cutover: HUBBOT_RUNTIME=bun is a deprecated no-op — the
    runtime stays "rust", so a reachable sidecar still digests bot reports."""

    use_rust_mock = True
    env_overrides = {"HUBBOT_RUNTIME": "bun"}

    def test_bun_env_still_rust_digests_bot_reports(self) -> None:
        # The mock sidecar stays reachable and answers digested=true, so the
        # deprecated env override must NOT disable Rust digestion.
        self.create_peer("ceo", role="human")
        bot = self.create_peer("Hunter")
        outreach_id = self.outreach(bot)

        self.bot_reply(bot, outreach_id, "Task #9 요약입니다.")

        _wait_for(
            lambda: self.rust.received("POST", "/internal/bot-report"),
            timeout=5.0,
            description="rust-mode bot report digestion",
        )
        reports = self.rust.received("POST", "/internal/bot-report")
        self.assertEqual(len(reports), 1, reports)
        self.assertEqual(self.relay_messages(), [], "digested report must not produce a raw relay")


class UnreachableSidecarBotReportTests(MightyOpsTestCase):
    """No reachable sidecar: the legacy relay stays byte-identical (the rust
    runtime probes the sidecar and falls back to the raw relay when down)."""

    def test_sidecar_down_relays_immediately(self) -> None:
        self.create_peer("ceo", role="human")
        bot = self.create_peer("Hunter")
        outreach_id = self.outreach(bot)
        self.bot_reply(bot, outreach_id, "Task #10 결과 보고")
        relay = self.relay_messages()
        self.assertEqual(len(relay), 1)
        self.assertTrue(relay[0]["text"].startswith("📩 **Hunter 보고 도착**"))
        self.assertIn("Task #10 결과 보고", relay[0]["text"])
        # Zero loop: HubBot never wrote back to the bot beyond the outreach.
        to_bot = self.sqlite_one(
            "SELECT COUNT(*) FROM messages WHERE from_id = 'hubbot' AND to_id = ?",
            (bot,),
        )
        self.assertEqual(int(to_bot[0]), 1)


if __name__ == "__main__":
    unittest.main()
