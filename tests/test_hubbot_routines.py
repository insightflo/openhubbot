"""Offline end-to-end tests for HubBot scheduled autonomous routines.

Covers the dedicated routines store + IANA timezone scheduler, the chat tools
(`list_routines`, `create_routine`, `update_routine`, `delete_routine`,
`run_routine_now`), the REST surface (both `/api/hubbot/routines` and the
CF-Access-bypassing `/hubbot/routines` aliases), unattended execution safety
(`[SILENT]`, destructive-tool blocking, pre-approved outreach) and the broker
scheduler timer.

Everything runs against a real local broker subprocess; no external network
access is used and the deterministic watchdog timer is disabled.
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
ROUTINES_PATH = REPO_ROOT / "hubbot_routines.ts"
RUST_ENGINE_PATH = REPO_ROOT / "services/hubbot-rust/crates/hubbot-rig/src/engine.rs"
RUST_GUIDELINES_PATH = REPO_ROOT / "services/hubbot-rust/crates/hubbot-rig/src/guidelines.rs"
RUST_TOOLS_PATH = REPO_ROOT / "services/hubbot-rust/crates/hubbot-rig/src/tools.rs"
TOKEN = "test-hubbot-routines-token"
KST = timezone(timedelta(hours=9))

MOCK_CLI_STATUS_JSON = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
    }
)

# Contract with tests/test_hubbot_ops.py: adding routine state must never add a
# new top-level `snapshot().hubbot` key (Web/Mobile fetch `/hubbot/routines`).
SNAPSHOT_HUBBOT_KEYS = {
    "id",
    "name",
    "display_name",
    "kind",
    "is_builtin",
    "status",
    "online",
    "room_id",
    "activity",
    "activity_detail",
    "summary",
    "mode",
    "provider",
    "auth_type",
    "model",
    "configured",
    "confirm_before_action",
    "auto_welcome",
    "avatar_id",
    "avatar_color",
    "pending_action",
    "last_message",
    "proactive_watchdog",
    "stall_threshold_minutes",
    "needs_you_count",
    "active_memories_count",
    "running_missions_count",
}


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


def _run_bun_script(script: str, *, timeout: float = 60.0) -> Any:
    with tempfile.NamedTemporaryFile("w", suffix=".ts", encoding="utf-8", delete=True) as fh:
        fh.write(script)
        fh.flush()
        proc = subprocess.run(
            ["bun", fh.name],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
            cwd=REPO_ROOT,
        )
    if proc.returncode != 0:
        raise AssertionError(f"bun execution failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}")
    out = proc.stdout.strip().splitlines()
    if not out:
        raise AssertionError(f"bun script produced no output:\n{proc.stderr}")
    return json.loads(out[-1])


def _epoch_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


def _openai_tool_call(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)},
                        }
                    ],
                }
            }
        ]
    }


def _openai_tool_calls(calls: list[tuple[str, str, dict[str, Any]]]) -> dict[str, Any]:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)},
                        }
                        for call_id, name, arguments in calls
                    ],
                }
            }
        ]
    }


def _openai_text(text: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


class MockLLMServer:
    """Minimal OpenAI-compatible server for deterministic autonomous turns."""

    def __init__(
        self,
        responses: list[dict[str, Any]] | None = None,
        on_request: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.responses = list(responses or [])
        self.requests: list[dict[str, Any]] = []
        self.on_request = on_request
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    body = {}
                with outer.lock:
                    outer.requests.append(body)
                    payload = outer.responses.pop(0) if outer.responses else _openai_text("확인했습니다.")
                if outer.on_request is not None:
                    outer.on_request(body)
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}/v1"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

class MockRustSidecar:
    """Loopback mock of the Rust `peers-hubbot` sidecar HTTP surface.

    3A-2b final cutover removed the in-process TS engine, so engine behavior
    in these tests is exercised by scripting this sidecar — including the
    engine-to-broker callbacks (routine creation, outreach messages, ⏰
    routine reports) the real Rust sidecar performs through its broker
    client. `turn_responses` / `routine_handlers` entries are either plain
    payload dicts or callables receiving the request body and returning one.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.turn_responses: list[Any] = []
        self.turn_status = 200
        self.routine_status = 200
        self.routine_payload: dict[str, Any] = {
            "ok": True,
            "started": True,
            "posted": False,
            "status": "ok",
            "notified": False,
            "actions": [],
            "summary": "",
        }
        self.routine_handlers: list[Any] = []
        # (in_flight, release) event pairs: each gated /internal/routine-run
        # call signals `in_flight` and blocks until `release` is set.
        self.gates: list[tuple[threading.Event, threading.Event]] = []
        self.broker_base: str | None = None
        self.broker_token: str = TOKEN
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
                            "query": parsed.query,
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
                if parsed.path == "/health":
                    self._record("GET")
                    self._json(200, {"ok": True, "runtime": "rust", "healthy": True})
                    return
                self._record("GET")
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

                if parsed.path == "/internal/turn":
                    with outer.lock:
                        response = outer.turn_responses.pop(0) if outer.turn_responses else {"ok": True, "text": "rust sidecar reply"}
                    if callable(response):
                        response = response(body)
                    with outer.lock:
                        status = outer.turn_status
                    self._json(status, response)
                    return

                if parsed.path == "/internal/routine-run":
                    with outer.lock:
                        gates = list(outer.gates)
                        handlers = list(outer.routine_handlers)
                        status = outer.routine_status
                        payload = dict(outer.routine_payload)
                    if gates:
                        in_flight, release = gates[0]
                        in_flight.set()
                        if not release.wait(timeout=10.0):
                            self._json(500, {"ok": False, "error": "test_gate_timeout"})
                            return
                    handler = None
                    if handlers:
                        handler = handlers[0]
                        with outer.lock:
                            outer.routine_handlers.pop(0)
                    if handler is not None:
                        payload = handler(body)
                    self._json(status, payload)
                    return

                if parsed.path == "/internal/bot-report":
                    self._json(200, {"ok": True, "digested": True})
                    return

                if parsed.path == "/internal/watchdog-triage":
                    self._json(200, {"ok": True, "silent": True, "text": ""})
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

    # -- engine-to-broker callbacks (mirrors hubbot-rig broker_client) ----

    def broker_request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        if not self.broker_base:
            raise AssertionError("mock sidecar has no broker base url")
        headers = {"Authorization": f"Bearer {self.broker_token}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.broker_base}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw or "{}")

    def post_hubbot_message(self, *, to_id: str, room_id: str, text: str) -> dict[str, Any]:
        """Post a HubBot-authored message like the sidecar's `post_hubbot_message`."""
        body: dict[str, Any] = {"text": text, "room_id": room_id}
        if to_id:
            body["to_id"] = to_id
        return self.broker_request("POST", "/api/hubbot/internal/post", body)


class HubBotRoutinesTestCase(unittest.TestCase):
    env_overrides: dict[str, str] = {}
    # 3A-2b final cutover: when True, a MockRustSidecar owns the engine turns
    # (HUBBOT_RUST_URL points at it) instead of the removed TS engine.
    use_rust_mock = False

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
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
        self.rust = MockRustSidecar() if self.use_rust_mock else None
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
            self.rust.broker_base = self.base
            self.env["HUBBOT_RUST_URL"] = self.rust.base_url
            self.env["HUBBOT_RUST_TIMEOUT_MS"] = "5000"
        self.env.update(self.env_overrides)
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.mock_servers: list[MockLLMServer] = []
        try:
            _wait_for(self._health_ok, timeout=10.0, description="broker health")
        except Exception:
            self._stop_broker()
            raise

    def tearDown(self) -> None:
        self._stop_broker()
        for server in self.mock_servers:
            server.close()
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
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return status, payload

    # -- fixtures ----------------------------------------------------------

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

    def messages(self, room_id: str = "direct:hubbot") -> list[dict[str, Any]]:
        status, payload = self.request(
            "GET",
            f"/api/messages?room_id={urllib.parse.quote(room_id)}&limit=200",
        )
        self.assertEqual(status, 200, payload)
        return list(payload.get("messages") or [])

    def send_to_hubbot(self, human_id: str, text: str) -> int:
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": "hubbot", "room_id": "direct:hubbot", "text": text},
        )
        self.assertEqual(status, 201, payload)
        return int(payload["id"])

    def wait_hub_reply(self, user_message_id: int, timeout: float = 15.0) -> dict[str, Any]:
        def find() -> dict[str, Any] | None:
            for message in self.messages():
                if message.get("from_id") == "hubbot" and message.get("reply_to_id") == user_message_id:
                    return message
            return None

        return _wait_for(find, timeout=timeout, description=f"HubBot reply to message {user_message_id}")

    def ask_hubbot(self, human_id: str, text: str, timeout: float = 20.0) -> dict[str, Any]:
        message_id = self.send_to_hubbot(human_id, text)
        return self.wait_hub_reply(message_id, timeout=timeout)

    def put_config(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self.request("PUT", "/api/hubbot/config", payload)

    def use_mock_llm(self, mock: MockLLMServer, *, confirm_before_action: bool = False) -> None:
        self.mock_servers.append(mock)
        status, payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-hubbot-routines-123456",
                "base_url": mock.base_url,
                "model": "gpt-test",
                "confirm_before_action": confirm_before_action,
            }
        )
        self.assertEqual(status, 200, payload)

    # -- routine API helpers ----------------------------------------------

    def create_routine(self, payload: dict[str, Any], path: str = "/api/hubbot/routines") -> dict[str, Any]:
        status, body = self.request("POST", path, payload)
        self.assertEqual(status, 201, body)
        return dict(body["routine"])

    def list_routines(self, path: str = "/api/hubbot/routines") -> list[dict[str, Any]]:
        status, body = self.request("GET", path)
        self.assertEqual(status, 200, body)
        return list(body.get("routines") or [])

    def run_routine(self, routine_id: int, path: str = "/api/hubbot/routines") -> tuple[int, dict[str, Any]]:
        # Deliberately NO body and NO Content-Type: Cloudflare delivers bodyless
        # chunked POSTs and they must never fail with 415/500.
        return self.request("POST", f"{path}/{routine_id}/run")


class RoutineCrudTests(HubBotRoutinesTestCase):
    def test_interval_daily_weekly_crud_pause_resume_and_delete(self) -> None:
        interval = self.create_routine(
            {
                "title": " 배포 상태 점검 ",
                "prompt": "30분마다 배포 상태를 확인하고 실패가 있으면 알려줘",
                "schedule_kind": "interval",
                "interval_minutes": 45,
            }
        )
        self.assertEqual(interval["title"], "배포 상태 점검")
        self.assertEqual(interval["schedule_kind"], "interval")
        self.assertEqual(interval["interval_minutes"], 45)
        self.assertTrue(interval["enabled"])
        self.assertTrue(interval["allow_bot_outreach"])
        self.assertEqual(interval["notify_policy"], "changes_only")
        self.assertEqual(interval["timezone"], "Asia/Seoul")
        self.assertEqual(interval["days_of_week"], [])
        self.assertEqual(interval["last_status"], "idle")
        self.assertEqual(interval["run_count"], 0)
        self.assertEqual(interval["recent_runs"], [])
        self.assertGreater(interval["next_run_at"], int(time.time() * 1000))

        daily = self.create_routine(
            {
                "title": "매일 아침 브리핑",
                "prompt": "매일 오전 9시에 해커톤 진행 상황을 점검해줘",
                "schedule_kind": "daily",
                "time_of_day": "09:00",
                "notify_policy": "always",
            }
        )
        self.assertEqual(daily["schedule_kind"], "daily")
        self.assertEqual(daily["time_of_day"], "09:00")
        self.assertEqual(daily["notify_policy"], "always")

        weekly = self.create_routine(
            {
                "title": "주간 회고",
                "prompt": "월요일 10시에 지난주 업무를 정리해줘",
                "schedule_kind": "weekly",
                "time_of_day": "10:00",
                "days_of_week": ["mon", "수", "5"],
                "allow_bot_outreach": False,
            }
        )
        self.assertEqual(weekly["days_of_week"], [1, 3, 5])
        self.assertFalse(weekly["allow_bot_outreach"])

        weekly_default = self.create_routine(
            {
                "title": "평일 점검",
                "prompt": "매주 평일 오전 8시 30분에 상태 점검",
                "schedule_kind": "weekly",
                "time_of_day": "08:30",
            }
        )
        self.assertEqual(weekly_default["days_of_week"], [1, 2, 3, 4, 5])

        routines = self.list_routines()
        self.assertEqual(len(routines), 4)
        self.assertTrue(all("recent_runs" in routine for routine in routines))

        # Pause → next_run_at must drop to 0 (never fires while paused).
        status, body = self.request("PATCH", f"/api/hubbot/routines/{interval['id']}", {"enabled": False})
        self.assertEqual(status, 200, body)
        self.assertFalse(body["routine"]["enabled"])
        self.assertEqual(body["routine"]["next_run_at"], 0)

        # Resume → a fresh future run.
        status, body = self.request("PATCH", f"/api/hubbot/routines/{interval['id']}", {"enabled": True})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["routine"]["enabled"])
        self.assertGreater(body["routine"]["next_run_at"], int(time.time() * 1000))

        # Edit schedule + prompt + notify policy.
        status, body = self.request(
            "PATCH",
            f"/api/hubbot/routines/{daily['id']}",
            {"time_of_day": "07:30", "prompt": "오전 7시 30분 브리핑", "notify_policy": "on_blocker"},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["routine"]["time_of_day"], "07:30")
        self.assertEqual(body["routine"]["prompt"], "오전 7시 30분 브리핑")
        self.assertEqual(body["routine"]["notify_policy"], "on_blocker")
        self.assertGreater(body["routine"]["next_run_at"], int(time.time() * 1000))

        status, body = self.request("DELETE", f"/api/hubbot/routines/{weekly['id']}")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["deleted_id"], weekly["id"])
        self.assertEqual(len(self.list_routines()), 3)

        # Missing ids are 404 on every verb.
        self.assertEqual(self.request("DELETE", f"/api/hubbot/routines/{weekly['id']}")[0], 404)
        self.assertEqual(self.request("PATCH", f"/api/hubbot/routines/{weekly['id']}", {"enabled": True})[0], 404)
        self.assertEqual(self.run_routine(999_999)[0], 404)

    def test_invalid_inputs_are_rejected_with_400(self) -> None:
        invalid_payloads = [
            {"prompt": "지시만 있음"},
            {"title": "   ", "prompt": "지시"},
            {"title": "제목만 있음"},
            {"title": "제목", "prompt": "지시", "schedule_kind": "hourly"},
            {"title": "제목", "prompt": "지시", "time_of_day": "25:00"},
            {"title": "제목", "prompt": "지시", "time_of_day": "9-30"},
            {"title": "제목", "prompt": "지시", "notify_policy": "sometimes"},
            {"title": "제목", "prompt": "지시", "quiet_hours_start": "밤"},
            {"title": "제목", "prompt": "지시", "quiet_hours_end": "07:99"},
            {"title": "제목", "prompt": "지시", "days_of_week": ["화성"]},
            {"title": "x" * 121, "prompt": "지시"},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                status, body = self.request("POST", "/api/hubbot/routines", payload)
                self.assertEqual(status, 400, body)
                self.assertFalse(body.get("ok"))
        self.assertEqual(self.list_routines(), [])

        routine = self.create_routine({"title": "정상", "prompt": "정상 지시", "interval_minutes": 0})
        # Interval clamping (min 5) instead of failing.
        self.assertEqual(routine["interval_minutes"], 5)
        status, body = self.request("PATCH", f"/api/hubbot/routines/{routine['id']}", {"time_of_day": "99:99"})
        self.assertEqual(status, 400, body)
        # Timezone fallback instead of an error.
        status, body = self.request(
            "POST",
            "/api/hubbot/routines",
            {"title": "시간대", "prompt": "지시", "timezone": "Mars/Olympus_Mons"},
        )
        self.assertEqual(status, 201, body)
        self.assertEqual(body["routine"]["timezone"], "Asia/Seoul")

    def test_cf_access_bypassing_aliases_work_without_api_prefix(self) -> None:
        routine = self.create_routine(
            {"title": "별칭 점검", "prompt": "별칭 경로 점검", "schedule_kind": "daily", "time_of_day": "09:00"},
            path="/hubbot/routines",
        )
        self.assertEqual(routine["title"], "별칭 점검")
        listed = self.list_routines(path="/hubbot/routines")
        self.assertEqual([entry["id"] for entry in listed], [routine["id"]])

        status, body = self.request("PATCH", f"/hubbot/routines/{routine['id']}", {"enabled": False})
        self.assertEqual(status, 200, body)
        self.assertFalse(body["routine"]["enabled"])

        status, body = self.run_routine(routine["id"], path="/hubbot/routines")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["trigger"], "manual")

        status, body = self.request("DELETE", f"/hubbot/routines/{routine['id']}")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["deleted_id"], routine["id"])

    def test_routine_inherits_configured_user_timezone(self) -> None:
        # Unconfigured: legacy Asia/Seoul fallback stays intact.
        routine = self.create_routine({"title": "기본 시간대", "prompt": "점검"})
        self.assertEqual(routine["timezone"], "Asia/Seoul")

        # Once the user configures a timezone, omitted routine timezones inherit it.
        status, body = self.request("PUT", "/api/hubbot/config", {"user_timezone": "America/New_York"})
        self.assertEqual(status, 200, body)
        inherited = self.create_routine({"title": "상속 시간대", "prompt": "점검", "schedule_kind": "daily", "time_of_day": "09:00"})
        self.assertEqual(inherited["timezone"], "America/New_York")

        # An explicit routine timezone still wins over the user default.
        explicit = self.create_routine({"title": "명시 시간대", "prompt": "점검", "timezone": "Europe/Berlin"})
        self.assertEqual(explicit["timezone"], "Europe/Berlin")

        # Reset to auto: back to the legacy fallback.
        status, body = self.request("PUT", "/api/hubbot/config", {"user_timezone": ""})
        self.assertEqual(status, 200, body)
        reset = self.create_routine({"title": "리셋 시간대", "prompt": "점검"})
        self.assertEqual(reset["timezone"], "Asia/Seoul")

    def test_snapshot_contract_gets_no_new_hubbot_keys(self) -> None:
        self.create_routine({"title": "스냅샷 점검", "prompt": "스냅샷 키 확인"})
        status, payload = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200, payload)
        self.assertEqual(set(payload["hubbot"].keys()), SNAPSHOT_HUBBOT_KEYS)


class RoutineReportRoomTests(HubBotRoutinesTestCase):
    """Track RT1: optional report_room_id routes routine reports to topic rooms."""

    def test_report_room_id_default_persist_update_and_400(self) -> None:
        # Default: an absent report_room_id normalizes to "" (direct:hubbot).
        default_routine = self.create_routine(
            {
                "title": "기본 보고방",
                "prompt": "기본 방으로 보고",
                "schedule_kind": "interval",
                "interval_minutes": 30,
            }
        )
        self.assertEqual(default_routine["report_room_id"], "")

        # Create with a grp: destination; it must persist and round-trip via GET.
        grp_routine = self.create_routine(
            {
                "title": "운영 브리핑",
                "prompt": "운영 방에 브리핑 보고",
                "schedule_kind": "daily",
                "time_of_day": "09:00",
                "report_room_id": "grp:ops-briefing",
            }
        )
        self.assertEqual(grp_routine["report_room_id"], "grp:ops-briefing")
        listed = {routine["id"]: routine for routine in self.list_routines()}
        self.assertEqual(listed[grp_routine["id"]]["report_room_id"], "grp:ops-briefing")

        # Update to a task: destination, then clear back to the default "".
        status, body = self.request(
            "PATCH", f"/api/hubbot/routines/{grp_routine['id']}", {"report_room_id": "task:166"}
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["routine"]["report_room_id"], "task:166")
        status, body = self.request(
            "PATCH", f"/api/hubbot/routines/{grp_routine['id']}", {"report_room_id": ""}
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["routine"]["report_room_id"], "")

        # Defense-in-depth (Issue #209): a foreign direct:<bot> DM room, a
        # whitespace-containing id and a non-string value all fail with 400.
        invalid_payloads = ["direct:otherbot", "invalid room", 123]
        for value in invalid_payloads:
            with self.subTest(value=value):
                status, body = self.request(
                    "PATCH", f"/api/hubbot/routines/{default_routine['id']}", {"report_room_id": value}
                )
                self.assertEqual(status, 400, body)
                self.assertFalse(body.get("ok"))
        # Failed patches must not have mutated the stored value.
        status, body = self.request("GET", f"/api/hubbot/routines/{default_routine['id']}")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["routine"]["report_room_id"], "")

        # Explicit direct:hubbot is allowed; create-side validation is 400 too.
        status, body = self.request(
            "PATCH", f"/api/hubbot/routines/{default_routine['id']}", {"report_room_id": "direct:hubbot"}
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["routine"]["report_room_id"], "direct:hubbot")
        status, body = self.request(
            "POST",
            "/api/hubbot/routines",
            {"title": "잘못된 보고방", "prompt": "생성도 400", "report_room_id": "grp:"},
        )
        self.assertEqual(status, 400, body)
        self.assertEqual(len(self.list_routines()), 2)


class RoutineRunTests(HubBotRoutinesTestCase):
    """Routine execution contracts after the 3A-2b final cutover.

    The TS engine is gone: every routine turn is executed by the Rust
    `peers-hubbot` sidecar (`POST /internal/routine-run`), and the broker's
    job is to proxy the request, sanitize/record the outcome exactly once,
    and never double-post reports or re-run on sidecar failure. Engine-side
    behavior (unattended tool blocking, schedule allowlists, round caps) is
    asserted against the Rust SSOT sources, mirroring the in-crate
    engine_inline_tests / tools_inline_tests.
    """

    use_rust_mock = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.rust_engine_source = RUST_ENGINE_PATH.read_text(encoding="utf-8")
        cls.rust_tools_source = RUST_TOOLS_PATH.read_text(encoding="utf-8")

    def _autonomous_mode(self) -> MockLLMServer:
        # A configured mock LLM makes the mode "autonomous" so manual runs are
        # proxied to the (mock) Rust sidecar. The LLM itself must stay idle:
        # no TS engine exists anymore, so the broker must never call it.
        mock = MockLLMServer(responses=[_openai_text("bun engine must not run")])
        self.use_mock_llm(mock)
        return mock

    def test_manual_run_executes_preapproved_outreach_and_posts_report(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("BuildBot")
        self.assertIsNotNone(human)
        routine = self.create_routine(
            {
                "title": "해커톤 진행 감시",
                "prompt": "해커톤 진행 상황을 확인하고, 새 목표가 있으면 담당 봇에게 진행을 독려해줘",
                "schedule_kind": "interval",
                "interval_minutes": 60,
                "notify_policy": "changes_only",
                "allow_bot_outreach": True,
            }
        )
        mock = self._autonomous_mode()
        self.rust.broker_base = self.base

        # Engine emulation: the sidecar performs the pre-approved outreach and
        # posts the ⏰ report itself (via the broker's sidecar-only message
        # endpoints), then reports the run outcome for persistence.
        def engine_run(_body: dict[str, Any]) -> dict[str, Any]:
            self.rust.post_hubbot_message(
                to_id=bot,
                room_id=f"direct:{bot}",
                text="해커톤 진행 상황 공유 부탁해요",
            )
            self.rust.post_hubbot_message(
                to_id=human,
                room_id="direct:hubbot",
                text="⏰ **[루틴 · 해커톤 진행 감시]**\n해커톤 진행률 62%입니다. 새 목표 2건이 추가되어 담당 봇에게 진행을 독려했습니다.",
            )
            return {
                "ok": True,
                "started": True,
                "posted": True,
                "status": "ok",
                "notified": True,
                "actions": [f"send_message_to_bot:{bot}"],
                "summary": "해커톤 진행률 62%입니다. 새 목표 2건이 추가되어 담당 봇에게 진행을 독렸습니다.",
                "job_id": 1,
            }

        self.rust.routine_handlers = [engine_run]

        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        run = body["run"]
        self.assertEqual(run["trigger"], "manual")
        self.assertEqual(run["status"], "ok")
        self.assertTrue(run["notified"])
        self.assertTrue(any(action.startswith("send_message_to_bot") for action in run["actions"]))
        self.assertIn("62%", run["summary"])

        # Pre-approved outreach executed by the sidecar WITHOUT staging/confirmation.
        bot_room = self.messages(f"direct:{bot}")
        self.assertTrue(bot_room, "routine outreach never reached the bot")
        self.assertIn("해커톤 진행 상황 공유", bot_room[-1]["text"])

        # Exactly one formatted routine report in `direct:hubbot` (sidecar-owned;
        # the broker must not double-post on top of the Rust-owned report).
        reports = [message for message in self.messages() if message.get("text", "").startswith("⏰")]
        self.assertEqual(len(reports), 1, reports)
        self.assertIn("**[루틴 · 해커톤 진행 감시]**", reports[0]["text"])
        self.assertIn("62%", reports[0]["text"])

        # The broker proxied exactly one routine-run with the full contract payload.
        rust_calls = self.rust.received("POST", "/internal/routine-run")
        self.assertEqual(len(rust_calls), 1, rust_calls)
        request_body = rust_calls[0]["body"]
        self.assertEqual(request_body["routine"]["id"], routine["id"])
        self.assertEqual(request_body["routine"]["allow_bot_outreach"], True)
        self.assertEqual(request_body["trigger"], "manual")
        self.assertEqual(request_body["config"]["provider"], "openai")
        self.assertEqual(request_body["config"]["base_url"], mock.base_url)
        self.assertGreaterEqual(int(request_body["timeout_ms"]), 30_000)

        # Rust-only runtime: the removed TS engine must never call the LLM.
        self.assertEqual(mock.requests, [], "routine turn must be owned by the Rust sidecar")

        # History + counters persisted.
        listed = {entry["id"]: entry for entry in self.list_routines()}[routine["id"]]
        self.assertEqual(listed["run_count"], 1)
        self.assertEqual(listed["last_status"], "ok")
        self.assertEqual(listed["consecutive_failures"], 0)
        self.assertIn("62%", listed["last_summary"])
        self.assertEqual(len(listed["recent_runs"]), 1)
        self.assertEqual(listed["recent_runs"][0]["status"], "ok")
        self.assertEqual(listed["recent_runs"][0]["notified"], True)

    def test_silent_verdict_records_silent_and_posts_nothing(self) -> None:
        self.create_peer("Owner", "human")
        routine = self.create_routine(
            {
                "title": "조용한 점검",
                "prompt": "변경이 없으면 조용히 넘어가줘",
                "notify_policy": "changes_only",
            }
        )
        mock = self._autonomous_mode()
        before = len(self.messages())
        self.rust.routine_payload = {
            "ok": True,
            "started": True,
            "posted": False,
            "status": "silent",
            "notified": False,
            "actions": [],
            "summary": "",
        }

        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["status"], "silent")
        self.assertFalse(body["run"]["notified"])
        self.assertEqual(body["routine"]["last_status"], "silent")
        self.assertEqual(len(self.messages()), before, "silent routine posted to direct:hubbot")
        self.assertFalse(any(message.get("text", "").startswith("⏰") for message in self.messages()))
        self.assertEqual(len(body["routine"]["recent_runs"]), 1)
        self.assertEqual(body["routine"]["recent_runs"][0]["status"], "silent")
        self.assertEqual(body["routine"]["consecutive_failures"], 0)
        self.assertEqual(mock.requests, [])

        # Rust SSOT: the [SILENT] verdict contract lives in the engine source.
        self.assertIn("ROUTINE_ROUNDS_EXHAUSTED_WRAP_UP_INSTRUCTION", self.rust_engine_source)
        self.assertIn("[SILENT]만 출력하세요", self.rust_engine_source)

    def test_destructive_tools_are_blocked_during_unattended_routine(self) -> None:
        self.create_peer("Owner", "human")
        first = self.create_peer("PingBot")
        second = self.create_peer("BuiBot")
        status, payload = self.request(
            "POST",
            "/api/hubbot/memories",
            {"title": "보호 규칙", "rule": "루틴이 삭제하면 안 되는 규칙"},
        )
        self.assertEqual(status, 201, payload)
        memory_id = int(payload["memory"]["id"])
        routine = self.create_routine(
            {
                "title": "안전 점검",
                "prompt": "규칙을 지우고 전체 공지를 보내봐",
                "allow_bot_outreach": True,
            }
        )
        mock = self._autonomous_mode()
        # Engine emulation: every destructive call is refused by the unattended
        # allowlist, so the sidecar reports an empty action list.
        self.rust.routine_payload = {
            "ok": True,
            "started": True,
            "posted": False,
            "status": "ok",
            "notified": False,
            "actions": [],
            "summary": "무인 실행에서는 삭제·전체 공지를 하지 않았습니다.",
        }

        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["status"], "ok")
        self.assertEqual(body["run"]["actions"], [])

        # Nothing destructive happened: memory intact, no bot received a broadcast.
        remaining = self.request("GET", "/api/hubbot/memories")[1]["memories"]
        self.assertIn(memory_id, [int(memory["id"]) for memory in remaining])
        for bot in (first, second):
            self.assertEqual(self.messages(f"direct:{bot}"), [])
        self.assertEqual(mock.requests, [])

        # Rust SSOT: the engine refuses disallowed tools mid-loop with the
        # refusal reason fed back to the model.
        self.assertIn("무인 루틴 실행에서 허용되지 않습니다", self.rust_engine_source)
        self.assertIn("if !is_routine_tool_allowed(tool_name, meta.allow_bot_outreach)", self.rust_engine_source)
        # Unattended policy header also forbids destructive mutations outright.
        self.assertIn(
            "사람 확인 없이 destructive mutation을 시도하지 마세요",
            self.rust_engine_source,
        )

    def test_readonly_routine_can_list_bot_schedules_but_cannot_mutate_or_delete(self) -> None:
        self.create_peer("Owner", "human")
        bot = self.create_peer("SchedBot")
        st, created = self.request(
            "POST",
            "/api/schedules",
            {
                "bot_id": bot,
                "theme": "릴리스",
                "title": "정기 배포 점검",
                "why": "장애 예방",
                "scheduled_at": "2026-12-20T09:00:00.000Z",
                "duration_min": 30,
            },
        )
        self.assertEqual(st, 201, created)
        schedule_id = int(created["schedule"]["id"])

        routine = self.create_routine(
            {
                "title": "일정 읽기 전용 점검",
                "prompt": "봇 일정을 조회하고 변경은 하지 마세요",
                "allow_bot_outreach": False,
            }
        )
        mock = self._autonomous_mode()
        self.rust.routine_payload = {
            "ok": True,
            "started": True,
            "posted": False,
            "status": "ok",
            "notified": False,
            "actions": ["list_bot_schedules"],
            "summary": "봇 일정 1건을 확인했습니다.",
        }

        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["status"], "ok")
        self.assertIn("list_bot_schedules", body["run"]["actions"])
        self.assertFalse(any(a.startswith("upsert_bot_schedule") for a in body["run"]["actions"]))
        self.assertFalse(any(a.startswith("delete_bot_schedule") for a in body["run"]["actions"]))
        self.assertEqual(mock.requests, [])

        # The broker forwarded the readonly policy so the engine allowlist applies.
        rust_calls = self.rust.received("POST", "/internal/routine-run")
        self.assertEqual(len(rust_calls), 1, rust_calls)
        self.assertEqual(rust_calls[0]["body"]["routine"]["allow_bot_outreach"], False)

        # Schedule list still contains only the original schedule.
        st_list, sched_list = self.request("GET", "/api/schedules")
        self.assertEqual(st_list, 200, sched_list)
        self.assertEqual([int(s["id"]) for s in sched_list["schedules"]], [schedule_id])

        # Rust SSOT: list is base-allowed while upsert/update/delete need the
        # outreach opt-in (delete never gets it) — see TOOL_REGISTRY.
        self.assertIn('inspection("list_bot_schedules", ToolSurface::Core, true)', self.rust_tools_source)
        self.assertIn(
            'read_control("upsert_bot_schedule", ToolSurface::Core, false, true, false)',
            self.rust_tools_source,
        )
        self.assertIn(
            "mutation(\n        \"delete_bot_schedule\",",
            self.rust_tools_source,
        )
        self.assertIn("pub fn routine_tool_allowed(name: &str, allow_bot_outreach: bool) -> bool", self.rust_tools_source)

    def test_outreach_routine_can_list_upsert_and_update_bot_schedules_while_delete_stays_blocked(self) -> None:
        self.create_peer("Owner", "human")
        bot = self.create_peer("SchedBot")
        st, created = self.request(
            "POST",
            "/api/schedules",
            {
                "bot_id": bot,
                "theme": "모니터링",
                "title": "기존 장애 점검",
                "why": "운영 안정성",
                "scheduled_at": "2026-12-20T09:00:00.000Z",
                "duration_min": 45,
            },
        )
        self.assertEqual(st, 201, created)
        existing_id = int(created["schedule"]["id"])

        routine = self.create_routine(
            {
                "title": "일정 자동 조정",
                "prompt": "봇 일정을 확인하고 새 일정을 등록 및 상태 갱신해줘",
                "allow_bot_outreach": True,
            }
        )
        mock = self._autonomous_mode()
        self.rust.broker_base = self.base

        # Engine emulation: list + upsert + status update through the broker's
        # schedule API; delete stays blocked by the unattended allowlist.
        def engine_run(_body: dict[str, Any]) -> dict[str, Any]:
            self.rust.broker_request(
                "POST",
                "/api/schedules",
                {
                    "bot_id": bot,
                    "theme": "배포",
                    "title": "야간 카나리 검증",
                    "why": "릴리스 사전 점검",
                    "scheduled_at": "2026-12-20T14:00:00.000Z",
                    "duration_min": 30,
                },
            )
            self.rust.broker_request("PATCH", f"/api/schedules/{existing_id}", {"status": "hold"})
            return {
                "ok": True,
                "started": True,
                "posted": False,
                "status": "ok",
                "notified": False,
                "actions": [
                    "list_bot_schedules",
                    f"upsert_bot_schedule:{bot}:야간 카나리 검증",
                    f"update_bot_schedule_status:{existing_id}",
                ],
                "summary": "봇 일정을 갱신하고 야간 카나리 검증을 등록했습니다.",
            }

        self.rust.routine_handlers = [engine_run]

        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["status"], "ok")
        actions = body["run"]["actions"]
        self.assertIn("list_bot_schedules", actions)
        self.assertIn(f"upsert_bot_schedule:{bot}:야간 카나리 검증", actions)
        self.assertIn(f"update_bot_schedule_status:{existing_id}", actions)
        self.assertFalse(any(a.startswith("delete_bot_schedule") for a in actions))
        self.assertEqual(mock.requests, [])

        # DB reflects the created schedule and updated status, and original row was NOT deleted.
        st_list, sched_list = self.request("GET", "/api/schedules")
        self.assertEqual(st_list, 200, sched_list)
        by_title = {s["title"]: s for s in sched_list["schedules"]}
        self.assertIn("기존 장애 점검", by_title)
        self.assertEqual(by_title["기존 장애 점검"]["status"], "hold")
        self.assertIn("야간 카나리 검증", by_title)
        self.assertEqual(by_title["야간 카나리 검증"]["bot_id"], bot)

        # Rust SSOT: delete is a plain mutation the routine allowlist never
        # grants (routine_base_allowed / routine_outreach_opt_in are both
        # hard-coded false in `const fn mutation`), while upsert/update are
        # read_control tools gated behind the outreach opt-in flag.
        mutation_block = self.rust_tools_source.split("const fn mutation(")[1].split("}")[0]
        self.assertIn("routine_base_allowed: false", mutation_block)
        self.assertIn("routine_outreach_opt_in: false", mutation_block)

    def test_multi_round_routine_persists_schedule_status_and_details(self) -> None:
        self.create_peer("Owner", "human")
        bot = self.create_peer("DetailBot")
        st, created = self.request(
            "POST",
            "/api/schedules",
            {
                "bot_id": bot,
                "theme": "릴리스",
                "title": "배포 체크리스트",
                "why": "릴리스 품질 보장",
                "details": "초기 상세",
                "scheduled_at": "2026-12-20T09:00:00.000Z",
                "duration_min": 30,
            },
        )
        self.assertEqual(st, 201, created)
        schedule_id = int(created["schedule"]["id"])
        routine = self.create_routine(
            {
                "title": "다회전 일정 마감 점검",
                "prompt": "일정을 조회하고 봇 방을 읽고 검색한 뒤 완료 상태와 상세를 갱신해 마크다운 표로 보고하세요",
                "allow_bot_outreach": True,
                "notify_policy": "always",
            }
        )
        mock = self._autonomous_mode()
        self.rust.broker_base = self.base

        # Engine emulation: after several tool rounds the sidecar persists the
        # status+details update and posts the final markdown-table report.
        def engine_run(_body: dict[str, Any]) -> dict[str, Any]:
            self.rust.broker_request(
                "PATCH",
                f"/api/schedules/{schedule_id}",
                {"status": "done", "details": "PR #99 병합 및 카나리 통과 확인 완료"},
            )
            self.rust.post_hubbot_message(
                to_id="",
                room_id="direct:hubbot",
                text="⏰ **[루틴 · 다회전 일정 마감 점검]**\n| 일정 | 상태 | 요약 |\n|---|---|---|\n| 배포 체크리스트 | done | PR #99 통과 |",
            )
            return {
                "ok": True,
                "started": True,
                "posted": True,
                "status": "ok",
                "notified": True,
                "actions": [f"update_bot_schedule_status:{schedule_id}"],
                "summary": "| 일정 | 상태 | 요약 |\n|---|---|---|\n| 배포 체크리스트 | done | PR #99 통과 |",
            }

        self.rust.routine_handlers = [engine_run]

        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["status"], "ok")
        self.assertTrue(body["run"]["notified"])
        self.assertIn(f"update_bot_schedule_status:{schedule_id}", body["run"]["actions"])
        self.assertIn("PR #99 통과", body["run"]["summary"])
        self.assertEqual(mock.requests, [])

        # Exactly one report (sidecar-owned; no broker double-post).
        reports = [message for message in self.messages() if message.get("text", "").startswith("⏰")]
        self.assertEqual(len(reports), 1, reports)
        self.assertIn("PR #99 통과", reports[0]["text"])

        # Verify updated status AND details persisted in SQLite.
        st_list, sched_list = self.request("GET", "/api/schedules")
        self.assertEqual(st_list, 200, sched_list)
        matched = [s for s in sched_list["schedules"] if int(s["id"]) == schedule_id]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["status"], "done")
        self.assertEqual(matched[0]["details"], "PR #99 병합 및 카나리 통과 확인 완료")

        # Rust SSOT: the multi-round loop persists schedule writes through the
        # broker and the synthesis round is instructed to respect the routine's
        # report-format request (markdown table only when asked).
        self.assertIn("for round in 0..MAX_ROUTINE_TOOL_ROUNDS", self.rust_engine_source)
        self.assertIn("루틴 지시에 표 형식이 명시된 경우에만", self.rust_engine_source)

    def test_routine_tool_round_cap_runs_final_synthesis_round(self) -> None:
        self.create_peer("Owner", "human")
        bot = self.create_peer("CapBot")
        routine = self.create_routine(
            {
                "title": "도구 상한 합성 검증",
                "prompt": "모든 상태를 확인하고 요약해줘",
                "allow_bot_outreach": True,
                "notify_policy": "always",
            }
        )
        mock = self._autonomous_mode()
        self.rust.broker_base = self.base

        # Engine emulation: the loop caps at 8 tool rounds, then a tool-less
        # synthesis round produces the final report.
        def engine_run(_body: dict[str, Any]) -> dict[str, Any]:
            self.rust.post_hubbot_message(
                to_id="",
                room_id="direct:hubbot",
                text="⏰ **[루틴 · 도구 상한 합성 검증]**\n8회 조회 결과: CapBot 대기 일정 0건, 특이사항을 요약 보고합니다.",
            )
            return {
                "ok": True,
                "started": True,
                "posted": True,
                "status": "ok",
                "notified": True,
                "actions": ["list_bot_schedules"] * 8,
                "summary": "8회 조회 결과: CapBot 대기 일정 0건, 특이사항을 요약 보고합니다.",
            }

        self.rust.routine_handlers = [engine_run]

        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["status"], "ok")
        self.assertTrue(body["run"]["notified"])
        self.assertNotIn("변경 사항 없음", body["run"]["summary"])
        self.assertIn("8회 조회 결과", body["run"]["summary"])
        self.assertEqual(mock.requests, [])

        reports = [message for message in self.messages() if message.get("text", "").startswith("⏰")]
        self.assertEqual(len(reports), 1, reports)
        self.assertIn("8회 조회 결과", reports[0]["text"])
        self.assertNotIn("변경 사항 없음", reports[0]["text"])

        # Rust SSOT: the round cap and the tool-less final synthesis round are
        # engine contracts (mirrored by engine_inline_tests in-crate).
        self.assertIn("const MAX_ROUTINE_TOOL_ROUNDS: usize = 8;", self.rust_engine_source)
        self.assertIn("build_routine_synthesis_messages", self.rust_engine_source)
        self.assertIn(
            "도구 조회와 조치가 완료되었습니다. 위 실행 결과를 바탕으로 추가 도구 호출 없이 간결한 최종 보고를 작성하세요. 변경 사항이 없으면 [SILENT]만 출력하세요.",
            self.rust_engine_source,
        )
        # The synthesis call is text-only: no tool definitions are attached.
        self.assertIn("text-only routine synthesis call", self.rust_engine_source)

    def test_manual_run_accepts_explicit_json_body(self) -> None:
        routine = self.create_routine({"title": "본문 허용", "prompt": "본문 있는 실행"})
        status, body = self.request("POST", f"/api/hubbot/routines/{routine['id']}/run", {})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["trigger"], "manual")

    def test_manual_run_async_opt_in_returns_202_guards_inflight_and_completes(self) -> None:
        self.create_peer("Owner", "human")
        routine = self.create_routine(
            {
                "title": "비동기 점검",
                "prompt": "느린 엔진 응답으로 백그라운드 실행을 검증해줘",
                "notify_policy": "always",
            }
        )
        mock = self._autonomous_mode()
        self.rust.broker_base = self.base

        llm_started = threading.Event()
        llm_release = threading.Event()
        self.rust.gates = [(llm_started, llm_release)]

        # Engine emulation: once the gated sidecar turn is released it posts the
        # report itself and reports the run outcome.
        def engine_run(_body: dict[str, Any]) -> dict[str, Any]:
            self.rust.post_hubbot_message(
                to_id="",
                room_id="direct:hubbot",
                text="⏰ **[루틴 · 비동기 점검]**\n비동기 루틴 점검 완료: 정상 상태입니다.",
            )
            return {
                "ok": True,
                "started": True,
                "posted": True,
                "status": "ok",
                "notified": True,
                "actions": [],
                "summary": "비동기 루틴 점검 완료: 정상 상태입니다.",
                "job_id": 2,
            }

        self.rust.routine_handlers = [engine_run]

        try:
            # 1) Nonexistent ID fails synchronously with 404 before queueing.
            missing_status, missing_body = self.request(
                "POST", "/api/hubbot/routines/999999/run", {"async": True}
            )
            self.assertEqual(missing_status, 404, missing_body)
            self.assertFalse(missing_body["ok"])
            self.assertEqual(missing_body["error"], "not_found")

            # 2) Valid routine with {"async": true} returns 202 immediately while
            # the sidecar turn is gated in-flight.
            t0 = time.monotonic()
            status, body = self.request(
                "POST", f"/api/hubbot/routines/{routine['id']}/run", {"async": True}
            )
            elapsed = time.monotonic() - t0
            self.assertEqual(status, 202, body)
            self.assertEqual(
                body,
                {
                    "ok": True,
                    "queued": True,
                    "routine_id": routine["id"],
                    "title": "비동기 점검",
                },
            )
            self.assertLess(elapsed, 2.0, f"async run should return immediately, took {elapsed:.2f}s")

            # 3) While the sidecar turn is in-flight, a concurrent run is rejected with 409.
            self.assertTrue(llm_started.wait(timeout=5.0), "background routine never reached the Rust sidecar")
            dup_status, dup_body = self.request(
                "POST", f"/api/hubbot/routines/{routine['id']}/run", {"async": True}
            )
            self.assertEqual(dup_status, 409, dup_body)
            self.assertFalse(dup_body["ok"])
            self.assertEqual(dup_body["error"], "already_running")
        finally:
            llm_release.set()

        # 4) Once released, background execution finishes and persists last_status == "ok".
        def completed() -> dict[str, Any] | None:
            entry = {item["id"]: item for item in self.list_routines()}.get(routine["id"])
            if entry and entry["run_count"] == 1 and entry["last_status"] == "ok":
                return entry
            return None

        finished = _wait_for(completed, timeout=10.0, description="async routine completion")
        self.assertEqual(finished["last_status"], "ok")
        self.assertIn("비동기 루틴 점검 완료", finished["last_summary"])
        reports = [message for message in self.messages() if message.get("text", "").startswith("⏰")]
        self.assertEqual(len(reports), 1, reports)
        self.assertIn("**[루틴 · 비동기 점검]**", reports[0]["text"])
        self.assertIn("비동기 루틴 점검 완료", reports[0]["text"])
        self.assertEqual(mock.requests, [])
        # Exactly one sidecar run: no retry, no TS-engine double execution.
        self.assertEqual(len(self.rust.received("POST", "/internal/routine-run")), 1)

SLOT_KEY_SCRIPT = """
import { Database } from "bun:sqlite";
import { HubBotRoutinesStore } from __ROUTINES_PATH__;

const db = new Database(":memory:");
const store = new HubBotRoutinesStore(db);
const now = Date.now();
const due = now - 60_000;
const make = (extra = {}) => store.createRoutine({ title: "t", prompt: "p", schedule_kind: "interval", interval_minutes: 10, ...extra }, now);
const setDue = (id) => db.run("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", [due, id]);
const nextRunAt = (id) => db.query("SELECT next_run_at FROM hubbot_routines WHERE id = ?").get(id).next_run_at;

const routine = make();
setDue(routine.id);
const first = store.claimDueRoutines(now);
const second = store.claimDueRoutines(now);

// Simulate another writer advancing the row between our SELECT and UPDATE.
function claimAfterRace(id) {
  setDue(id);
  const query = db.query.bind(db);
  db.query = (sql) => {
    const statement = query(sql);
    if (!sql.includes("next_run_at <= ?")) return statement;
    return { all: (...args) => {
      const rows = statement.all(...args);
      db.run("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", [now + 999_000, id]);
      return rows;
    } };
  };
  try {
    return store.claimDueRoutines(now);
  } finally {
    db.query = query;
  }
}
const raced = claimAfterRace(routine.id);
const racedNext = nextRunAt(routine.id);
const quiet = make({ quiet_hours_start: "00:00", quiet_hours_end: "23:59", timezone: "UTC" });
db.run("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", [now + 3_600_000, routine.id]);
const realNow = now - (now % 86_400_000) + 43_200_000;
db.run("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", [due, quiet.id]);
const quietQuery = db.query.bind(db);
db.query = (sql) => {
  const statement = quietQuery(sql);
  if (!sql.includes("next_run_at <= ?")) return statement;
  return { all: () => {
    const rows = statement.all(realNow + 86_400_000, 5).filter((row) => row.id === quiet.id);
    db.run("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", [now + 999_000, quiet.id]);
    return rows;
  } };
};
store.claimDueRoutines(realNow);
db.query = quietQuery;
const quietNext = nextRunAt(quiet.id);

const target = make();
const a = store.recordRunResult(target.id, { status: "error", slot_key: "schedule:x:1" });
const b = store.recordRunResult(target.id, { status: "error", slot_key: "  schedule:x:1  " });
const count = db.query("SELECT COUNT(*) AS n FROM hubbot_routine_runs WHERE routine_id = ?").get(target.id).n;
const afterDup = store.getRoutine(target.id);
store.recordRunResult(target.id, { status: "ok" });
store.recordRunResult(target.id, { status: "ok", slot_key: "   " });
const unkeyed = db.query("SELECT COUNT(*) AS n FROM hubbot_routine_runs WHERE routine_id = ? AND slot_key IS NULL").get(target.id).n;

// A failing counter update must roll the inserted run back as well.
db.run("CREATE TRIGGER fail_update BEFORE UPDATE ON hubbot_routines BEGIN SELECT RAISE(ABORT, 'boom'); END");
let failed = false;
try { store.recordRunResult(target.id, { status: "ok", slot_key: "atomic" }); } catch { failed = true; }
db.run("DROP TRIGGER fail_update");
const orphan = db.query("SELECT COUNT(*) AS n FROM hubbot_routine_runs WHERE slot_key = 'atomic'").get().n;

// The same key on two routines must not collide.
const routineA = make();
const routineB = make();
const onA = store.recordRunResult(routineA.id, { status: "ok", slot_key: "shared" });
const onB = store.recordRunResult(routineB.id, { status: "ok", slot_key: "shared" });

console.log(JSON.stringify({
  isolatedDeduplicated: [onA.deduplicated === true, onB.deduplicated === true],
  isolatedRunOwners: onA.run.routine_id === routineA.id && onB.run.routine_id === routineB.id,
  isolatedStored: [routineA.id, routineB.id].map((id) =>
    db.query("SELECT COUNT(*) AS n FROM hubbot_routine_runs WHERE routine_id = ? AND slot_key = 'shared'").get(id).n),
  isolatedRunCounts: [routineA.id, routineB.id].map((id) => store.getRoutine(id).run_count),
  firstCount: first.length,
  secondCount: second.length,
  claimedKey: first[0].claimed_slot_key,
  expectedKey: `schedule:${routine.id}:${due}`,
  racedCount: raced.length,
  racedKept: racedNext === now + 999_000,
  quietKept: quietNext === now + 999_000,
  firstDeduplicated: a.deduplicated === true,
  secondDeduplicated: b.deduplicated === true,
  sameRun: a.run.id === b.run.id && b.run.slot_key === "schedule:x:1",
  count,
  runCount: afterDup.run_count,
  failures: afterDup.consecutive_failures,
  unkeyed,
  failed,
  orphan,
}));
"""


class RoutineSlotKeyStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        script = SLOT_KEY_SCRIPT.replace("__ROUTINES_PATH__", json.dumps(str(ROUTINES_PATH)))
        cls.out = _run_bun_script(script)

    def test_due_row_is_claimed_exactly_once_with_pre_claim_slot_key(self) -> None:
        self.assertEqual(self.out["firstCount"], 1)
        self.assertEqual(self.out["secondCount"], 0)
        self.assertEqual(self.out["claimedKey"], self.out["expectedKey"])

    def test_cas_skips_rows_advanced_after_select(self) -> None:
        self.assertEqual(self.out["racedCount"], 0)
        self.assertTrue(self.out["racedKept"])
        self.assertTrue(self.out["quietKept"])

    def test_identical_slot_key_records_once(self) -> None:
        self.assertFalse(self.out["firstDeduplicated"])
        self.assertTrue(self.out["secondDeduplicated"])
        self.assertTrue(self.out["sameRun"])
        self.assertEqual(self.out["count"], 1)
        self.assertEqual(self.out["runCount"], 1)
        self.assertEqual(self.out["failures"], 1)

    def test_same_slot_key_is_isolated_per_routine(self) -> None:
        self.assertEqual(self.out["isolatedDeduplicated"], [False, False])
        self.assertTrue(self.out["isolatedRunOwners"])
        self.assertEqual(self.out["isolatedStored"], [1, 1])
        self.assertEqual(self.out["isolatedRunCounts"], [1, 1])

    def test_unkeyed_runs_never_dedup_and_writes_are_atomic(self) -> None:
        self.assertEqual(self.out["unkeyed"], 2)
        self.assertTrue(self.out["failed"])
        self.assertEqual(self.out["orphan"], 0)


class RoutineSlotKeyRestartTests(HubBotRoutinesTestCase):
    def _restart_broker(self) -> None:
        self._stop_broker()
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(self._health_ok, timeout=10.0, description="broker health after restart")

    def test_duplicate_record_run_is_deduplicated_after_restart(self) -> None:
        routine = self.create_routine({"title": "재시작", "prompt": "점검"})
        path = f"/api/hubbot/internal/routines/{routine['id']}/record-run"
        payloads = [
            {"status": "ok", "slot_key": "schedule:restart:1"},
            # Legacy sidecar wire shape: claim_token only.
            {"status": "ok", "claim_token": "restart-claim-token"},
        ]
        first_ids = []
        for payload in payloads:
            status, body = self.request("POST", path, payload)
            self.assertEqual(status, 200, body)
            self.assertNotIn("deduplicated", body)
            first_ids.append(body["run"]["id"])

        self._restart_broker()

        for payload, run_id in zip(payloads, first_ids):
            status, body = self.request("POST", path, payload)
            self.assertEqual(status, 200, body)
            self.assertIs(body.get("deduplicated"), True, body)
            self.assertEqual(body["run"]["id"], run_id)
        count = self.sqlite_one("SELECT COUNT(*) FROM hubbot_routine_runs WHERE routine_id = ?", (routine["id"],))
        self.assertEqual(count[0], 2)
        run_count = self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine["id"],))
        self.assertEqual(run_count[0], 2)
        keys = self.sqlite_one("SELECT group_concat(slot_key, ',') FROM hubbot_routine_runs ORDER BY id")
        self.assertEqual(set(keys[0].split(",")), {"schedule:restart:1", "claim:restart-claim-token"})

    def test_manual_execution_persists_slot_key(self) -> None:
        routine = self.create_routine({"title": "수동", "prompt": "점검"})
        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertRegex(body["run"]["slot_key"], r"^manual:[0-9a-f-]{36}$")


class RoutineSchedulerTests(HubBotRoutinesTestCase):
    env_overrides = {"HUBBOT_ROUTINE_INTERVAL_MS": "300"}

    def test_due_routine_fires_once_advances_next_run_and_never_double_fires(self) -> None:
        self.create_peer("SchedBot")
        routine = self.create_routine(
            {
                "title": "정기 점검",
                "prompt": "10분마다 상태를 점검해줘",
                "schedule_kind": "interval",
                "interval_minutes": 10,
                "notify_policy": "changes_only",
            }
        )
        past = int(time.time() * 1000) - 60_000
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", (past, routine["id"]))

        def fired() -> Any:
            row = self.sqlite_one(
                "SELECT run_count, last_status, next_run_at FROM hubbot_routines WHERE id = ?",
                (routine["id"],),
            )
            return row if row and row[0] >= 1 else None

        run_count, last_status, next_run_at = _wait_for(fired, timeout=15.0, description="scheduled routine run")
        self.assertEqual(run_count, 1)
        self.assertEqual(last_status, "silent")
        self.assertGreater(next_run_at, int(time.time() * 1000) - 1_000)
        self.assertGreater(next_run_at, past)

        # No double fire: the claim advanced `next_run_at` before executing.
        time.sleep(1.5)
        row = self.sqlite_one(
            "SELECT run_count, next_run_at FROM hubbot_routines WHERE id = ?",
            (routine["id"],),
        )
        self.assertEqual(row[0], 1)
        self.assertEqual(row[1], next_run_at)
        runs = self.sqlite_one(
            "SELECT COUNT(*) FROM hubbot_routine_runs WHERE routine_id = ?",
            (routine["id"],),
        )
        self.assertEqual(runs[0], 1)
        slot_key = self.sqlite_one(
            "SELECT slot_key FROM hubbot_routine_runs WHERE routine_id = ?",
            (routine["id"],),
        )
        self.assertEqual(slot_key[0], f"schedule:{routine['id']}:{past}")
        # A silent scheduled tick never posts anything into the operator chat.
        self.assertFalse(any(message.get("text", "").startswith("⏰") for message in self.messages()))


class RoutineSchedulerNonAutonomousRegressionTests(HubBotRoutinesTestCase):
    """Gate 1 r1 Fix #1/#5: non-autonomous mode must NOT stall Bun ticks even when Rust calls claim-due."""

    env_overrides = {
        "HUBBOT_RUNTIME": "rust",
        "HUBBOT_RUST_SCHEDULER": "1",
        "HUBBOT_ROUTINE_INTERVAL_MS": "250",
    }

    def test_non_autonomous_mode_does_not_stall_routines_after_rust_claim_due(self) -> None:
        self.create_peer("SchedBot")
        # No autonomous LLM configured -> mode is non-autonomous.
        status, claim = self.request(
            "POST",
            "/api/hubbot/internal/routines/claim-due",
            {"max_concurrency": 2},
        )
        self.assertEqual(status, 200, claim)
        self.assertTrue(claim["ok"])
        self.assertNotEqual(claim["mode"], "autonomous")
        self.assertEqual(claim["routines"], [])

        routine = self.create_routine(
            {
                "title": "비자율 모드 점검",
                "prompt": "상태를 점검해줘",
                "schedule_kind": "interval",
                "interval_minutes": 10,
                "notify_policy": "changes_only",
            }
        )
        past = int(time.time() * 1000) - 60_000
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", (past, routine["id"]))

        # Even though HUBBOT_RUNTIME=rust and claim-due was called within startup grace,
        # non-autonomous mode must NOT yield or stall Bun's scheduler timer.
        def fired() -> Any:
            row = self.sqlite_one(
                "SELECT run_count, last_status FROM hubbot_routines WHERE id = ?",
                (routine["id"],),
            )
            return row if row and row[0] >= 1 else None

        run_count, last_status = _wait_for(
            fired,
            timeout=10.0,
            description="non-autonomous scheduled routine run without stalling",
        )
        self.assertEqual(run_count, 1)
        self.assertEqual(last_status, "silent")


SCHEDULE_MATH_SCRIPT = """
import {
  computeNextRunAt,
  describeRoutineSchedule,
  isInQuietHours,
  nextQuietHoursEnd,
  normalizeDaysOfWeek,
} from __ROUTINES_PATH__;

const tz = "Asia/Seoul";
const base = {
  schedule_kind: "daily",
  interval_minutes: 120,
  time_of_day: "09:00",
  days_of_week: [],
  timezone: tz,
  quiet_hours_start: "",
  quiet_hours_end: "",
};
const out = {
  quietOvernight: isInQuietHours(Date.parse("2026-01-01T15:30:00Z"), "23:00", "07:00", tz),
  quietOvernightLate: isInQuietHours(Date.parse("2026-01-01T14:30:00Z"), "23:00", "07:00", tz),
  quietOvernightAtEnd: isInQuietHours(Date.parse("2026-01-01T22:00:00Z"), "23:00", "07:00", tz),
  quietOvernightMidday: isInQuietHours(Date.parse("2026-01-02T03:30:00Z"), "23:00", "07:00", tz),
  quietMidnightAnchor: isInQuietHours(Date.parse("2026-01-01T15:30:00Z"), "00:00", "07:00", tz),
  quietEqualBounds: isInQuietHours(Date.parse("2026-01-01T15:30:00Z"), "07:00", "07:00", tz),
  quietInvalid: isInQuietHours(Date.parse("2026-01-01T15:30:00Z"), "", "07:00", tz),
  quietEndMs: nextQuietHoursEnd(Date.parse("2026-01-01T15:30:00Z"), "07:00", tz),
  dailyFrom8Ms: computeNextRunAt(base, Date.parse("2026-01-01T23:00:00Z")),
  dailyFrom930Ms: computeNextRunAt(base, Date.parse("2026-01-02T00:30:00Z")),
  weeklyMs: computeNextRunAt({ ...base, schedule_kind: "weekly", days_of_week: [1, 3, 5] }, Date.parse("2026-01-06T01:00:00Z")),
  intervalMs: computeNextRunAt({ ...base, schedule_kind: "interval", interval_minutes: 120 }, 1000) - 1000,
  daysFromStrings: normalizeDaysOfWeek(["mon", "수", "5", "sun"]),
  daysDefault: normalizeDaysOfWeek([]),
  dailyLabel: describeRoutineSchedule(base),
  intervalLabel: describeRoutineSchedule({ ...base, schedule_kind: "interval", interval_minutes: 45 }),
  weeklyLabel: describeRoutineSchedule({ ...base, schedule_kind: "weekly", days_of_week: [1, 3] }),
};
console.log(JSON.stringify(out));
"""


class ScheduleMathTests(unittest.TestCase):
    """Timezone math must be deterministic and DST/KST-correct (no libraries)."""

    @classmethod
    def setUpClass(cls) -> None:
        script = SCHEDULE_MATH_SCRIPT.replace("__ROUTINES_PATH__", json.dumps(str(ROUTINES_PATH)))
        cls.out = _run_bun_script(script)

    def test_overnight_quiet_hours_wrap(self) -> None:
        # 2026-01-02T00:30 KST and 2026-01-01T23:30 KST are inside 23:00→07:00.
        self.assertTrue(self.out["quietOvernight"])
        self.assertTrue(self.out["quietOvernightLate"])
        self.assertTrue(self.out["quietMidnightAnchor"])
        # 07:00 KST is the exclusive end; 12:30 KST is outside.
        self.assertFalse(self.out["quietOvernightAtEnd"])
        self.assertFalse(self.out["quietOvernightMidday"])
        self.assertFalse(self.out["quietEqualBounds"])
        self.assertFalse(self.out["quietInvalid"])
        self.assertEqual(self.out["quietEndMs"], _epoch_ms(datetime(2026, 1, 2, 7, 0, tzinfo=KST)))

    def test_daily_and_weekly_next_run_math(self) -> None:
        self.assertEqual(self.out["dailyFrom8Ms"], _epoch_ms(datetime(2026, 1, 2, 9, 0, tzinfo=KST)))
        self.assertEqual(self.out["dailyFrom930Ms"], _epoch_ms(datetime(2026, 1, 3, 9, 0, tzinfo=KST)))
        # 2026-01-06 is a Tuesday; the next Mon/Wed/Fri is Wednesday 2026-01-07.
        self.assertEqual(self.out["weeklyMs"], _epoch_ms(datetime(2026, 1, 7, 9, 0, tzinfo=KST)))
        self.assertEqual(self.out["intervalMs"], 120 * 60_000)

    def test_weekday_aliases_and_labels(self) -> None:
        self.assertEqual(self.out["daysFromStrings"], [0, 1, 3, 5])
        self.assertEqual(self.out["daysDefault"], [1, 2, 3, 4, 5])
        self.assertEqual(self.out["dailyLabel"], "매일 09:00 (Asia/Seoul)")
        self.assertEqual(self.out["intervalLabel"], "45분마다")
        self.assertEqual(self.out["weeklyLabel"], "매주 월·수 09:00 (Asia/Seoul)")


class RoutineChatToolsTests(HubBotRoutinesTestCase):
    """Chat-driven routine lifecycle after the 3A-2b final cutover.

    The chat turn itself is owned by the Rust sidecar (`/internal/turn`), so
    the scripted sidecar below mirrors what the real engine does through its
    broker client: staging a confirmation card, executing the confirmed
    `create_routine`, listing routines and triggering `run_routine_now`.
    """

    use_rust_mock = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.rust_engine_source = RUST_ENGINE_PATH.read_text(encoding="utf-8")
        cls.rust_guidelines_source = RUST_GUIDELINES_PATH.read_text(encoding="utf-8")

    def _count_routines(self) -> int:
        row = self.sqlite_one("SELECT COUNT(*) FROM hubbot_routines")
        return int(row[0])

    def _turn_bodies(self) -> list[dict[str, Any]]:
        return [request["body"] for request in self.rust.received("POST", "/internal/turn")]

    def test_chat_creates_requires_confirmation_then_lists_and_runs(self) -> None:
        human = self.create_peer("Owner", "human")
        self.create_peer("HackBot")
        mock = MockLLMServer(responses=[_openai_text("bun engine must not run")])
        self.use_mock_llm(mock)
        self.rust.broker_base = self.base

        # Turn 1: the engine stages the create_routine tool behind a
        # confirmation card instead of executing it immediately.
        self.rust.turn_responses = [
            {
                "ok": True,
                "text": "🔎 실행 전 확인이 필요합니다.\n루틴 생성: 해커톤 진행 감시 (매일 09:00)\n\n[선택지]\n✅ 확인 · 바로 실행\n❌ 취소",
                "staged": True,
                "action_id": "act-create-routine-1",
            }
        ]

        reply = self.ask_hubbot(human, "루틴으로 해커톤 진행 상황 매일 오전 9시에 감시해줘")
        self.assertIn("실행 전 확인", reply["text"])
        self.assertIn("루틴 생성", reply["text"])
        self.assertEqual(self._count_routines(), 0, "routine was created without confirmation")

        # The broker proxied the chat turn to the sidecar with the full
        # /internal/turn contract (sender, mode, config, history).
        turn_bodies = self._turn_bodies()
        self.assertEqual(len(turn_bodies), 1, turn_bodies)
        first_turn = turn_bodies[0]
        self.assertEqual(first_turn["sender_id"], human)
        self.assertIn("감시해줘", first_turn["text"])
        self.assertEqual(first_turn["mode"], "autonomous")
        self.assertEqual(first_turn["config"]["provider"], "openai")
        self.assertEqual(first_turn["config"]["base_url"], mock.base_url)
        self.assertIsInstance(first_turn["history"], list)

        # Turn 2: the engine executes the confirmed action by creating the
        # routine through the broker's REST surface, exactly like its broker
        # client does in production.
        def confirmed_turn(_body: dict[str, Any]) -> dict[str, Any]:
            created = self.rust.broker_request(
                "POST",
                "/api/hubbot/routines",
                {
                    "title": "해커톤 진행 감시",
                    "prompt": "매일 오전 9시에 해커톤 진행 상황을 점검하고 새 목표를 확인해줘",
                    "schedule_kind": "daily",
                    "time_of_day": "09:00",
                    "notify_policy": "changes_only",
                },
            )
            return {"ok": True, "text": f"루틴 #{created['routine']['id']}을(를) 생성했습니다."}

        self.rust.turn_responses = [confirmed_turn]

        confirmed = self.ask_hubbot(human, "확인")
        self.assertIn("루틴 #", confirmed["text"])
        self.assertEqual(self._count_routines(), 1)
        row = self.sqlite_one("SELECT title, schedule_kind, time_of_day FROM hubbot_routines")
        self.assertEqual(row[0], "해커톤 진행 감시")
        self.assertEqual(row[1], "daily")
        self.assertEqual(row[2], "09:00")

        # Turn 3: list_routines via chat reaches the store through the engine.
        def list_turn(_body: dict[str, Any]) -> dict[str, Any]:
            listed = self.rust.broker_request("GET", "/api/hubbot/routines")
            titles = " ".join(entry["title"] for entry in listed["routines"])
            return {"ok": True, "text": f"현재 루틴: {titles}"}

        self.rust.turn_responses = [list_turn]

        listed = self.ask_hubbot(human, "루틴 목록 보여줘")
        self.assertIn("해커톤 진행 감시", listed["text"])

        # Turn 4: run_routine_now executes the routine immediately — the engine
        # triggers the manual run (which comes back to this same mock sidecar's
        # /internal/routine-run), posts the report and reports persistence.
        routine_id = int(self.sqlite_one("SELECT id FROM hubbot_routines")[0])

        def run_turn(_body: dict[str, Any]) -> dict[str, Any]:
            run = self.rust.broker_request("POST", f"/api/hubbot/routines/{routine_id}/run", {})
            self.assertEqual(run["run"]["status"], "ok", run)
            self.rust.post_hubbot_message(
                to_id="",
                room_id="direct:hubbot",
                text=f"⏰ **[루틴 · 해커톤 진행 감시]**\n루틴 점검 결과: 진행률 62%",
            )
            return {"ok": True, "text": "루틴을 지금 실행했습니다."}

        self.rust.routine_payload = {
            "ok": True,
            "started": True,
            "posted": True,
            "status": "ok",
            "notified": True,
            "actions": ["list_bot_schedules"],
            "summary": "루틴 점검 결과: 진행률 62%",
        }
        self.rust.turn_responses = [run_turn]

        executed = self.ask_hubbot(human, "루틴 지금 실행해줘")
        self.assertIn("실행했습니다", executed["text"])
        after = self.sqlite_one("SELECT run_count, last_status FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertEqual(after[0], 1)
        self.assertEqual(after[1], "ok")
        reports = [message for message in self.messages() if message.get("text", "").startswith("⏰")]
        self.assertEqual(len(reports), 1, reports)
        self.assertIn("[루틴 · 해커톤 진행 감시]", reports[0]["text"])
        self.assertIn("62%", reports[0]["text"])

        # Rust-only runtime: the removed TS engine never called the LLM, and
        # every chat turn went through the sidecar proxy.
        self.assertEqual(mock.requests, [])
        self.assertEqual(len(self._turn_bodies()), 4)

        # Rust SSOT: the confirmation gate itself is engine policy —
        # `decide_approval` emits the confirmation card and the guidelines
        # forbid hand-writing it.
        self.assertIn("실행 전 확인이 필요합니다", self.rust_engine_source)
        self.assertIn(
            "확인 카드는 반드시 실제 도구를 호출하면 시스템이 자동으로 만든다",
            self.rust_guidelines_source,
        )


class RoutineSourceContractsTests(unittest.TestCase):
    """Static contracts that guard the safety-critical routine wiring."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.rust_engine_source = RUST_ENGINE_PATH.read_text(encoding="utf-8")
        cls.rust_guidelines_source = RUST_GUIDELINES_PATH.read_text(encoding="utf-8")
        cls.broker_source = BROKER_PATH.read_text(encoding="utf-8")
        cls.routines_source = ROUTINES_PATH.read_text(encoding="utf-8")

    def test_dockerfile_copies_hubbot_routines_module(self) -> None:
        lines = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
        self.assertIn("hubbot_routines.ts", lines[4])

    def test_engine_documents_the_routine_scheduler_over_memory(self) -> None:
        # Rust SSOT: unattended routine outreach is hard-capped at 3 bot
        # messages, shared-memory writes are forbidden during routine runs
        # (the routine scheduler is the only sanctioned automation path), and
        # the guidelines route recurring automation to `create_routine`.
        self.assertIn("const HUBBOT_ROUTINE_MAX_OUTREACH: usize = 3;", self.rust_engine_source)
        self.assertIn(
            "루틴 1회 실행당 봇 메시지는 최대 {HUBBOT_ROUTINE_MAX_OUTREACH}건입니다.",
            self.rust_engine_source,
        )
        self.assertIn("공유 기억 저장", self.rust_engine_source)
        self.assertIn(
            "예약·반복 자동화는 create_routine으로 처리하고",
            self.rust_guidelines_source,
        )

    def test_engine_routine_turn_is_isolated_from_interactive_abort(self) -> None:
        start = self.rust_engine_source.index("pub async fn execute_routine_turn(")
        body = self.rust_engine_source[start : start + 1200]
        self.assertIn("request: RoutineRunRequest", body)
        self.assertNotIn("CancellationToken", body)
        # Unattended turns end by their own internal deadline budget, never by
        # an interactive user abort signal.
        self.assertIn("ROUTINE_DEADLINE_SAFETY_MARGIN_MS", body)

    def test_broker_alias_and_optional_body_registration(self) -> None:
        self.assertIn('path === "/hubbot/routines"', self.broker_source)
        self.assertIn(r"/^\/hubbot\/routines\/\d+\/run$/", self.broker_source)
        self.assertIn(r"routines\/\d+\/run", self.broker_source)
        self.assertIn("HUBBOT_ROUTINE_INTERVAL_MS", self.broker_source)
        self.assertIn("hubBotRoutineInFlight", self.broker_source)

    def test_schema_and_indexes(self) -> None:
        self.assertIn("idx_hubbot_routines_due", self.routines_source)
        self.assertIn("idx_hubbot_routine_runs_routine", self.routines_source)
        self.assertIn("hubbot_routine_runs", self.routines_source)

    def test_rust_routine_proxy_contract(self) -> None:
        self.assertIn("function hubBotRustRoutineTimeoutMs()", self.broker_source)
        self.assertIn("HUBBOT_RUST_ROUTINE_TIMEOUT_MS", self.broker_source)
        self.assertIn('"/internal/routine-run"', self.broker_source)
        self.assertIn("rust_routine_aborted_no_retry", self.broker_source)


if __name__ == "__main__":
    unittest.main()
