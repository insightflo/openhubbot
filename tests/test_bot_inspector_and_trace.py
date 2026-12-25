"""Live-broker tests for message `trace` persistence and the Bot Inspector API.

A real Bun broker subprocess (isolated temp SQLite DB + bearer token) is
exercised over HTTP for:

1. `POST /api/messages` with a valid `trace` -> `GET /api/messages` returns the
   parsed `trace` and never leaks the raw `trace_json` column; messages without
   a trace omit the key entirely (no `trace: null` / `trace_json: null`).
2. Oversize (>32 KiB) / malformed (>64 spans, non-object) traces are safely
   sanitized and clipped without a 500.
3. `POST /api/hubbot/internal/post` with `trace` persists and surfaces on
   `GET /api/messages`.
4. `GET /api/peers/:id/inspector` for a registered bot returns `peer`,
   `schedules` + `scheduled_count`, KST-bucketed `work_groups`
   (today/yesterday/earlier with `steps` from activity_events & trace),
   `approvals`, and `shared_states` with `Cache-Control: no-store`.
5. `GET /api/peers/hubbot/inspector` proxies the mock Rust sidecar
   `GET /internal/jobs` (Authorization header + `trace.spans` -> `steps`),
   skips job-attached messages, and fails soft when the sidecar is down.
6. 401 without the hub token; 404 `{ "error": "peer_not_found" }` for unknown ids.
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
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-bot-inspector-token"

KST = timezone(timedelta(hours=9))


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


def kst_noon_iso(days_ago: int) -> str:
    """ISO-8601 UTC instant for 12:00 KST `days_ago` days before today (KST)."""
    kst_now = datetime.now(timezone.utc).astimezone(KST)
    target = (kst_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    return target.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def valid_trace() -> dict[str, Any]:
    return {
        "version": 2,
        "duration_ms": 1234,
        "cost_usd": 0.0123,
        "cost_status": "ok",
        "input_tokens": 100,
        "output_tokens": 50,
        "total_tokens": 150,
        "cached_tokens": 10,
        "llm_calls": 2,
        "tool_calls": 3,
        "error_count": 0,
        "provider": "openai-compat",
        "model": "mock-model",
        "actor_label": "Inspector Bot",
        "spans": [
            {
                "id": "span-1",
                "kind": "llm",
                "label": "요청 분석",
                "start_ms": 0,
                "duration_ms": 800,
                "status": "ok",
                "summary": "모델 호출 완료",
                "detail": "temperature=0.2 로 1회 호출",
            },
            {
                "id": "span-2",
                "kind": "tool",
                "label": "list_peers 호출",
                "start_ms": 810,
                "duration_ms": 90,
                "status": "ok",
                "summary": "동료 목록 조회",
            },
        ],
        "junk_key": "must be dropped by the allow-list",
    }


class MockRustHubBotServer:
    """Loopback mock of the Rust sidecar endpoints used by the inspector."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.jobs_payload: dict[str, Any] = {"ok": True, "jobs": []}
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def _record(self, method: str) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                with outer.lock:
                    outer.requests.append(
                        {
                            "method": method,
                            "path": parsed.path,
                            "query": parsed.query,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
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
                    self._json(200, {"ok": True, "runtime": "rust", "healthy": True})
                    return
                if parsed.path == "/internal/jobs":
                    with outer.lock:
                        payload = dict(outer.jobs_payload)
                    self._json(200, payload)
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


class BotInspectorTraceTestCase(unittest.TestCase):
    """Base harness: real Bun broker subprocess + isolated DB + bearer token."""

    env_overrides: dict[str, str] = {}
    use_rust_mock = False

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.rust = MockRustHubBotServer() if self.use_rust_mock else None
        self.env = os.environ.copy()
        self.env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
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
            "HUBBOT_RUST_SCHEDULER",
            "HUBBOT_RUST_URL",
            "HUBBOT_RUST_TIMEOUT_MS",
            "HUBBOT_RUST_ROUTINE_TIMEOUT_MS",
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

    def request_raw(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = TOKEN,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            resp_headers = {k.lower(): v for k, v in exc.headers.items()}
            exc.close()
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return status, resp_headers, payload

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = TOKEN,
    ) -> tuple[int, dict[str, Any]]:
        status, _, payload = self.request_raw(method, path, body, token=token)
        return status, payload

    def sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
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

    def messages(self, limit: int = 200) -> list[dict[str, Any]]:
        status, payload = self.request("GET", f"/api/messages?limit={limit}")
        self.assertEqual(status, 200, payload)
        return list(payload.get("messages") or [])

    def message_by_id(self, message_id: int) -> dict[str, Any] | None:
        return next((m for m in self.messages() if int(m.get("id", 0)) == message_id), None)

    def create_task(self, title: str, bot_id: str) -> int:
        status, payload = self.request(
            "POST",
            "/api/tasks",
            {"title": title, "description": f"{title} 설명", "assignees": [bot_id], "dispatch": False},
        )
        self.assertEqual(status, 201, payload)
        return int(payload["task"]["id"])

    def inspector(self, peer_ref: str) -> tuple[int, dict[str, str], dict[str, Any]]:
        quoted = urllib.parse.quote(peer_ref, safe="")
        return self.request_raw("GET", f"/api/peers/{quoted}/inspector")


class MessageTracePersistenceTests(BotInspectorTraceTestCase):
    def test_post_message_trace_round_trip_and_no_raw_leak(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("Trace Bot")
        status, payload = self.request(
            "POST",
            "/api/messages",
            {
                "from_id": human,
                "to_id": bot,
                "room_id": f"direct:{bot}",
                "text": "trace 가 포함된 메시지",
                "trace": valid_trace(),
            },
        )
        self.assertEqual(status, 201, payload)
        message_id = int(payload["id"])

        message = self.message_by_id(message_id)
        self.assertIsNotNone(message)
        self.assertNotIn("trace_json", message, "raw trace_json column must never leak")
        trace = message.get("trace")
        self.assertIsInstance(trace, dict)
        self.assertEqual(trace["version"], 2)
        self.assertEqual(trace["duration_ms"], 1234)
        self.assertEqual(trace["cost_usd"], 0.0123)
        self.assertEqual(trace["cost_status"], "ok")
        self.assertEqual(trace["input_tokens"], 100)
        self.assertEqual(trace["total_tokens"], 150)
        self.assertEqual(trace["cached_tokens"], 10)
        self.assertEqual(trace["llm_calls"], 2)
        self.assertEqual(trace["tool_calls"], 3)
        self.assertEqual(trace["error_count"], 0)
        self.assertEqual(trace["provider"], "openai-compat")
        self.assertEqual(trace["model"], "mock-model")
        self.assertEqual(trace["actor_label"], "Inspector Bot")
        self.assertNotIn("junk_key", trace)
        spans = trace["spans"]
        self.assertEqual(len(spans), 2)
        self.assertEqual(spans[0]["id"], "span-1")
        self.assertEqual(spans[0]["kind"], "llm")
        self.assertEqual(spans[0]["status"], "ok")
        self.assertEqual(spans[1]["kind"], "tool")
        row = self.sqlite_one("SELECT trace_json FROM messages WHERE id = ?", (message_id,))
        self.assertIsNotNone(row[0])
        stored = json.loads(row[0])
        self.assertEqual(stored["spans"][0]["label"], "요청 분석")

    def test_message_without_trace_omits_key_completely(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("Plain Bot")
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": bot, "room_id": f"direct:{bot}", "text": "trace 없는 메시지"},
        )
        self.assertEqual(status, 201, payload)
        message_id = int(payload["id"])

        message = self.message_by_id(message_id)
        self.assertIsNotNone(message)
        self.assertNotIn("trace", message, "trace key must be omitted (not null) without a trace")
        self.assertNotIn("trace_json", message)
        row = self.sqlite_one("SELECT trace_json FROM messages WHERE id = ?", (message_id,))
        self.assertIsNone(row[0])

        # Non-object trace values are ignored (not 500, no key, no column write).
        for bad in ("just-a-string", [1, 2, 3], 42, None, True):
            with self.subTest(bad=bad):
                status, payload = self.request(
                    "POST",
                    "/api/messages",
                    {"from_id": human, "to_id": bot, "text": f"bad trace {bad!r}", "trace": bad},
                )
                self.assertEqual(status, 201, payload)
                message = self.message_by_id(int(payload["id"]))
                self.assertIsNotNone(message)
                self.assertNotIn("trace", message)
                self.assertNotIn("trace_json", message)
        # An empty object trace has nothing survivable: sanitized to NULL.
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": bot, "text": "empty trace", "trace": {}},
        )
        self.assertEqual(status, 201, payload)
        message = self.message_by_id(int(payload["id"]))
        self.assertIsNotNone(message)
        self.assertNotIn("trace", message)

    def test_oversize_and_overspan_trace_clipped_without_500(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("Big Trace Bot")

        # 80 spans -> capped to 64, no 500.
        many_spans = [
            {"id": f"s{i}", "kind": "tool", "label": f"스팬 {i}", "status": "ok", "summary": f"요약 {i}"}
            for i in range(80)
        ]
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": bot, "text": "스팬 초과", "trace": {"spans": many_spans, "provider": "openai-compat"}},
        )
        self.assertEqual(status, 201, payload)
        message = self.message_by_id(int(payload["id"]))
        self.assertIsNotNone(message)
        self.assertEqual(len(message["trace"]["spans"]), 64)
        self.assertEqual(message["trace"]["spans"][0]["id"], "s0")
        self.assertEqual(message["trace"]["spans"][63]["id"], "s63")
        self.assertEqual(message["trace"]["provider"], "openai-compat")

        # >32 KiB serialized payload: clipped under the budget, no 500.
        huge_detail = "x" * 60_000
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": bot, "text": "사이즈 초과", "trace": {"spans": [
                {"id": "big", "kind": "llm", "label": "거대 스팬", "status": "ok", "detail": huge_detail},
                {"id": "big2", "kind": "tool", "label": "거대 스팬 2", "status": "ok", "detail": huge_detail},
            ]}},
        )
        self.assertEqual(status, 201, payload)
        message_id = int(payload["id"])
        row = self.sqlite_one("SELECT LENGTH(trace_json) FROM messages WHERE id = ?", (message_id,))
        self.assertIsNotNone(row[0])
        self.assertLessEqual(int(row[0]), 32 * 1024)
        message = self.message_by_id(message_id)
        self.assertIsNotNone(message)
        stored_size = len(json.dumps(message["trace"], ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(stored_size, 32 * 1024)

        # Control characters in strings are stripped.
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": bot, "text": "제어 문자", "trace": {"spans": [
                {"id": "ctl", "kind": "event", "label": "a\x00b\x1fc", "status": "ok"},
            ]}},
        )
        self.assertEqual(status, 201, payload)
        message = self.message_by_id(int(payload["id"]))
        self.assertIsNotNone(message)
        label = message["trace"]["spans"][0]["label"]
        self.assertEqual(label, "a b c")
        self.assertNotIn("\x00", label)

    def test_hubbot_internal_post_trace_persists_and_surfaces(self) -> None:
        human = self.create_peer("Owner", "human")
        trace = valid_trace()
        status, payload = self.request(
            "POST",
            "/api/hubbot/internal/post",
            {"text": "Rust 잡 완료 보고 (trace 포함)", "room_id": "direct:hubbot", "trace": trace},
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        message_id = int(payload["message_id"])
        row = self.sqlite_one("SELECT from_id, trace_json IS NOT NULL FROM messages WHERE id = ?", (message_id,))
        self.assertEqual(row[0], "hubbot")
        self.assertEqual(row[1], 1)

        message = self.message_by_id(message_id)
        self.assertIsNotNone(message)
        self.assertNotIn("trace_json", message)
        self.assertIsInstance(message["trace"], dict)
        self.assertEqual(message["trace"]["provider"], "openai-compat")
        self.assertEqual(len(message["trace"]["spans"]), 2)
        self.assertEqual(message["trace"]["spans"][0]["label"], "요청 분석")

        # Without a trace the key is omitted entirely.
        status, payload = self.request(
            "POST",
            "/api/hubbot/internal/post",
            {"text": "Rust 잡 완료 보고 (trace 없음)", "room_id": "direct:hubbot"},
        )
        self.assertEqual(status, 200, payload)
        message = self.message_by_id(int(payload["message_id"]))
        self.assertIsNotNone(message)
        self.assertNotIn("trace", message)
        self.assertNotIn("trace_json", message)


class BotInspectorTests(BotInspectorTraceTestCase):
    def _create_task_at(self, title: str, bot_id: str, days_ago: int) -> int:
        task_id = self.create_task(title, bot_id)
        stamp = kst_noon_iso(days_ago)
        self.sqlite_exec(
            "UPDATE tasks SET created_at = ?, updated_at = ? WHERE id = ?",
            (stamp, stamp, task_id),
        )
        return task_id

    def _insert_activity_event(self, object_key: str, actor_id: str, summary: str, created_at: str) -> None:
        self.sqlite_exec(
            "INSERT INTO activity_events (kind, object_key, room_id, actor_id, revision, summary, payload_json, created_at)"
            " VALUES ('task', ?, ?, ?, 1, ?, '{}', ?)",
            (object_key, object_key, actor_id, summary, created_at),
        )

    def test_inspector_full_contract_for_registered_bot(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("Inspector Bot")

        # Schedules: one active upcoming + one cancelled (must be excluded).
        status, payload = self.request(
            "POST",
            "/api/schedules",
            {
                "bot_id": bot,
                "theme": "배포",
                "title": "릴리즈 노트 작성",
                "why": "출시 전 체크리스트",
                "scheduled_at": "2027-01-15T06:00:00Z",
                "duration_min": 60,
            },
        )
        self.assertEqual(status, 201, payload)
        active_schedule_id = int(payload["schedule"]["id"])
        status, payload = self.request(
            "POST",
            "/api/schedules",
            {
                "bot_id": bot,
                "theme": "배포",
                "title": "취소된 일정",
                "why": "필요 없음",
                "scheduled_at": "2027-01-16T06:00:00Z",
            },
        )
        self.assertEqual(status, 201, payload)
        self.sqlite_exec("UPDATE bot_schedules SET status = 'cancelled' WHERE id = ?", (int(payload["schedule"]["id"]),))

        # Tasks bucketed across KST today / yesterday / earlier.
        today_task = self._create_task_at("오늘 배포 준비", bot, 0)
        yesterday_task = self._create_task_at("어제 로그 정리", bot, 1)
        earlier_task = self._create_task_at("지난주 회고 작성", bot, 5)

        # Activity events become `steps` on the task work items.
        self._insert_activity_event(f"task:{today_task}", bot, "task:할당됨", kst_noon_iso(0))
        self._insert_activity_event(f"task:{today_task}", bot, "task:진행 중", kst_noon_iso(0))
        self._insert_activity_event(f"task:{yesterday_task}", bot, "task:완료 보고", kst_noon_iso(1))

        # A bot message carrying a trace becomes a `turn` work item (today).
        trace = valid_trace()
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot, "to_id": human, "text": "배포 리포트 완료", "trace": trace},
        )
        self.assertEqual(status, 201, payload)
        trace_message_id = int(payload["id"])

        # Approval requested by the bot + a shared state owned by the bot.
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": bot, "title": "배포 승인 요청", "summary": "프로덕션 배포 최종 승인이 필요합니다."},
        )
        self.assertEqual(status, 201, payload)
        status, payload = self.request(
            "POST",
            "/shared-states",
            {"bot_id": bot, "topic": "배포 상태", "summary": "배포 1단계 완료", "status": "in_progress", "next_action": "2단계 진행"},
        )
        self.assertIn(status, (200, 201), payload)

        status, headers, payload = self.inspector(bot)
        self.assertEqual(status, 200, payload)
        self.assertEqual(
            set(payload.keys()),
            {"peer", "scheduled_count", "schedules", "work_groups", "approvals", "shared_states"},
        )
        self.assertEqual(headers.get("cache-control"), "no-store")

        peer = payload["peer"]
        self.assertEqual(
            set(peer.keys()), {"id", "name", "summary", "status", "activity"},
        )
        self.assertEqual(peer["id"], bot)
        self.assertEqual(peer["name"], "Inspector Bot")
        self.assertIn(peer["status"], ("online", "busy", "offline"))
        self.assertEqual(peer["status"], "online")

        self.assertEqual(payload["scheduled_count"], 1)
        schedules = payload["schedules"]
        self.assertEqual(len(schedules), 1)
        self.assertEqual(int(schedules[0]["id"]), active_schedule_id)
        self.assertEqual(schedules[0]["bot_id"], bot)
        self.assertEqual(schedules[0]["title"], "릴리즈 노트 작성")

        work_groups = payload["work_groups"]
        self.assertEqual(set(work_groups.keys()), {"today", "yesterday", "earlier"})
        today_items = {item["id"]: item for item in work_groups["today"]}
        yesterday_items = {item["id"]: item for item in work_groups["yesterday"]}
        earlier_items = {item["id"]: item for item in work_groups["earlier"]}

        today_task_item = today_items.get(f"task:{today_task}")
        self.assertIsNotNone(today_task_item, today_items.keys())
        self.assertEqual(today_task_item["kind"], "task")
        self.assertEqual(today_task_item["title"], "오늘 배포 준비")
        steps = today_task_item.get("steps") or []
        # Broker-generated creation events plus this test's injected events.
        self.assertGreaterEqual(len(steps), 2)
        step_labels = [s["label"] for s in steps]
        self.assertIn("task:할당됨", step_labels)
        self.assertIn("task:진행 중", step_labels)
        injected = next(s for s in steps if s["label"] == "task:할당됨")
        self.assertEqual(injected["kind"], "task")
        self.assertTrue(injected["at"].startswith(kst_noon_iso(0)[:11]))

        turn_item = today_items.get(f"msg:{trace_message_id}")
        self.assertIsNotNone(turn_item, today_items.keys())
        self.assertEqual(turn_item["kind"], "turn")
        self.assertEqual(turn_item["title"], "배포 리포트 완료")
        self.assertEqual(turn_item["status"], "ok")
        turn_steps = turn_item.get("steps") or []
        self.assertEqual(len(turn_steps), 2)
        self.assertEqual(turn_steps[0]["label"], "요청 분석")
        self.assertEqual(turn_item["trace"]["provider"], "openai-compat")

        yesterday_item = yesterday_items.get(f"task:{yesterday_task}")
        self.assertIsNotNone(yesterday_item, yesterday_items.keys())
        yesterday_labels = [s["label"] for s in yesterday_item.get("steps") or []]
        self.assertIn("task:완료 보고", yesterday_labels)

        earlier_item = earlier_items.get(f"task:{earlier_task}")
        self.assertIsNotNone(earlier_item, earlier_items.keys())

        approvals = payload["approvals"]
        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0]["requester_id"], bot)
        self.assertEqual(approvals[0]["status"], "pending")

        shared_states = payload["shared_states"]
        self.assertEqual(len(shared_states), 1)
        self.assertEqual(shared_states[0]["bot_id"], bot)
        self.assertEqual(shared_states[0]["status"], "in_progress")
        self.assertEqual(shared_states[0]["topic"], "배포 상태")

        # Alias resolution also works.
        status, _, alias_payload = self.inspector("Inspector Bot")
        self.assertEqual(status, 200, alias_payload)
        self.assertEqual(alias_payload["peer"]["id"], bot)

    def test_hubbot_inspector_bun_runtime_shape(self) -> None:
        human = self.create_peer("Owner", "human")
        status, headers, payload = self.inspector("hubbot")
        self.assertEqual(status, 200, payload)
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertEqual(
            set(payload.keys()),
            {"peer", "scheduled_count", "schedules", "work_groups", "approvals", "shared_states"},
        )
        self.assertEqual(payload["peer"]["id"], "hubbot")
        self.assertEqual(payload["peer"]["name"], "허브봇")
        self.assertEqual(payload["peer"]["status"], "online")
        self.assertEqual(set(payload["work_groups"].keys()), {"today", "yesterday", "earlier"})
        self.assertEqual(payload["scheduled_count"], 0)
        # hubbot sees all pending approvals (none requested yet -> empty).
        self.assertEqual(payload["approvals"], [])
        _ = human

    def test_inspector_auth_and_not_found(self) -> None:
        status, payload = self.request("GET", "/api/peers/hubbot/inspector", token=None)
        self.assertEqual(status, 401, payload)

        self.create_peer("Known Bot")
        status, payload = self.request("GET", f"/api/peers/{urllib.parse.quote('ghost-peer')}/inspector")
        self.assertEqual(status, 404, payload)
        self.assertEqual(payload, {"error": "peer_not_found"})


class HubBotInspectorRustProxyTests(BotInspectorTraceTestCase):
    use_rust_mock = True

    def test_hubbot_inspector_proxies_rust_jobs_with_bearer_and_span_steps(self) -> None:
        human = self.create_peer("Owner", "human")

        # A HubBot message with a trace, referenced by a Rust job message_id,
        # must be skipped as a `turn` work item (already attached to the job).
        status, attached = self.request(
            "POST",
            "/api/hubbot/internal/post",
            {"text": "잡 첨부 메시지", "room_id": "direct:hubbot", "trace": valid_trace()},
        )
        self.assertEqual(status, 200, attached)
        attached_message_id = int(attached["message_id"])
        # A second HubBot trace message with no referencing job stays as a turn.
        status, free_standing = self.request(
            "POST",
            "/api/hubbot/internal/post",
            {"text": "독립 턴 메시지", "room_id": "direct:hubbot", "trace": valid_trace()},
        )
        self.assertEqual(status, 200, free_standing)
        free_message_id = int(free_standing["message_id"])

        now_iso = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        self.rust.jobs_payload = {
            "ok": True,
            "jobs": [
                {
                    "id": "job-1",
                    "status": "running",
                    "title": "릴리스 노트 잡",
                    "summary": "릴리스 노트를 작성하는 중",
                    "updated_at": now_iso,
                    "trace": {
                        "version": 3,
                        "provider": "rust",
                        "spans": [
                            {"id": "rs-1", "kind": "tool", "label": "git log", "status": "ok", "detail": "커밋 목록 조회"},
                            {"id": "rs-2", "kind": "llm", "label": "초안 생성", "status": "running"},
                        ],
                    },
                },
                {
                    "id": 7,
                    "status": "done",
                    "message_id": attached_message_id,
                    "input": {"title": "배포 잡"},
                    "updated_at": now_iso,
                },
            ],
        }

        status, headers, payload = self.inspector("hubbot")
        self.assertEqual(status, 200, payload)
        self.assertEqual(headers.get("cache-control"), "no-store")

        # The hub also asks which jobs run (view=card), on its own account.
        job_requests = [row for row in self.rust.received("GET", "/internal/jobs") if "view=card" not in row["query"]]
        self.assertEqual(len(job_requests), 1, job_requests)
        request = job_requests[0]
        self.assertEqual(request["headers"].get("authorization"), f"Bearer {TOKEN}")
        self.assertEqual(request["query"], "limit=40")

        items = {
            item["id"]: item
            for bucket in ("today", "yesterday", "earlier")
            for item in payload["work_groups"][bucket]
        }
        job_item = items.get("job:job-1")
        self.assertIsNotNone(job_item, items.keys())
        self.assertEqual(job_item["kind"], "job")
        self.assertEqual(job_item["title"], "릴리스 노트 잡")
        self.assertEqual(job_item["status"], "running")
        self.assertEqual(job_item["summary"], "릴리스 노트를 작성하는 중")
        steps = job_item.get("steps") or []
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0]["id"], "rs-1")
        self.assertEqual(steps[0]["kind"], "tool")
        self.assertEqual(steps[0]["label"], "git log")
        self.assertEqual(steps[0]["detail"], "커밋 목록 조회")
        self.assertEqual(steps[1]["status"], "running")
        self.assertEqual(job_item["trace"]["provider"], "rust")

        done_job = items.get("job:7")
        self.assertIsNotNone(done_job, items.keys())
        self.assertEqual(done_job["status"], "done")
        done_steps = done_job.get("steps") or []
        self.assertEqual([s["id"] for s in done_steps], ["started", "completed"])

        # The job-attached message is skipped; the free-standing turn survives.
        self.assertNotIn(f"msg:{attached_message_id}", items)
        free_turn = items.get(f"msg:{free_message_id}")
        self.assertIsNotNone(free_turn, items.keys())
        self.assertEqual(free_turn["kind"], "turn")
        self.assertEqual(free_turn["title"], "독립 턴 메시지")
        self.assertEqual(free_turn["trace"]["provider"], "openai-compat")

        # hubbot approvals surface ALL pending approvals across requesters.
        bot = self.create_peer("Rust Approval Bot")
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": bot, "title": "사이드카 승인", "summary": "잡 실행 전 승인이 필요합니다."},
        )
        self.assertEqual(status, 201, payload)
        status, _, payload = self.inspector("hubbot")
        self.assertEqual(status, 200, payload)
        requester_ids = {approval["requester_id"] for approval in payload["approvals"]}
        self.assertIn(bot, requester_ids)


class HubBotInspectorSidecarDownTests(BotInspectorTraceTestCase):
    """HUBBOT_RUNTIME=rust with an unreachable sidecar: fail soft, never 5xx."""

    env_overrides = {
        "HUBBOT_RUNTIME": "rust",
        "HUBBOT_RUST_URL": "http://127.0.0.1:1",
    }

    def test_hubbot_inspector_fails_soft_when_sidecar_down(self) -> None:
        self.create_peer("Owner", "human")
        started = time.time()
        status, headers, payload = self.inspector("hubbot")
        elapsed = time.time() - started
        self.assertEqual(status, 200, payload)
        self.assertLess(elapsed, 10.0, "sidecar failure must return promptly (bounded 2.5s timeout)")
        self.assertEqual(
            set(payload.keys()),
            {"peer", "scheduled_count", "schedules", "work_groups", "approvals", "shared_states"},
        )
        self.assertEqual(payload["peer"]["id"], "hubbot")
        self.assertEqual(set(payload["work_groups"].keys()), {"today", "yesterday", "earlier"})
        # Local (non-sidecar) data still flows: a hubbot-authored traced message.
        status, posted = self.request(
            "POST",
            "/api/hubbot/internal/post",
            {"text": "사이드카 다운 중 로컬 턴", "room_id": "direct:hubbot", "trace": valid_trace()},
        )
        self.assertEqual(status, 200, posted)
        status, _, payload = self.inspector("hubbot")
        self.assertEqual(status, 200, payload)
        ids = {
            item["id"]
            for bucket in ("today", "yesterday", "earlier")
            for item in payload["work_groups"][bucket]
        }
        self.assertIn(f"msg:{int(posted['message_id'])}", ids)
        self.assertEqual(payload["peer"]["id"], "hubbot")


if __name__ == "__main__":
    unittest.main()
