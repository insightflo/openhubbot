"""Offline end-to-end tests for the Rust HubBot sidecar proxy layer.

A real Bun broker subprocess is paired with a local Python mock of the Rust
sidecar. The tests cover the opt-in `HUBBOT_RUNTIME=rust` turn path, seamless
fallback to the Bun engine, jobs proxying/auth, and the internal context/post
helper endpoints without using any external network access.
"""

from __future__ import annotations

import json
import os
import re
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-hubbot-rust-proxy-token"

MOCK_CLI_STATUS_JSON = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
    }
)

# Contract with tests/test_hubbot_ops.py: the Rust proxy must not widen the
# public `snapshot().hubbot` object.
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

INTERNAL_CONTEXT_KEYS = {
    "onboarding_status",
    "config",
    "mode",
    "peers",
    "tasks",
    "rooms",
    # additive cross-room discovery key
    "direct_rooms",
    "memories",
    "skills",
    "routines",
    "schedules",
    "briefing",
    "recent_messages",
    # Additive real-time cross-room activity digest (2h, labelled, redacted).
    "recent_cross_room_activity",
    # Additive mighty-ops context keys (context diet + 3-tier memory).
    "pending_approvals",
    "hub_settings",
    "dossiers",
    # v0.8.31 user-timezone context key.
    "current_time",
    # Additive compact cross-bot shared-state ledger.
    "shared_states",
    # Additive: schedules closed in the last 24h (issue #288).
    "recent_done_schedules",
    "today_summary",
    "hub_version",
    "hub_capabilities",
    "custom_skills",
    # What the owner took the confirmation card off (broker/ask_rules.ts).
    "ask_rules",
    # Deploys that went under the owner's setting (broker/verified_deploys.ts).
    "verified_deploys",
    # Approval requests that went by a rule (broker/approval_rules.ts).
    "ruled_approvals",
    "company",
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


def _openai_text(text: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


class MockLLMServer:
    """Tiny OpenAI-compatible server used to prove the Bun fallback completed."""

    def __init__(self, responses: list[dict[str, Any]] | None = None) -> None:
        self.responses = list(responses or [])
        self.requests: list[dict[str, Any]] = []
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
                    outer.requests.append(
                        {
                            "path": urllib.parse.urlsplit(self.path).path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "body": body,
                        }
                    )
                    payload = outer.responses.pop(0) if outer.responses else _openai_text("bun fallback reply")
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
        self.base_url = f"http://127.0.0.1:{port}"
        self.closed = False

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class MockRustHubBotServer:
    """Loopback mock implementing the Rust sidecar endpoints used by the broker."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.jobs: dict[str, dict[str, Any]] = {}
        self.job_seq = 0
        self.turn_status = 200
        self.turn_payload: dict[str, Any] = {"ok": True, "text": "rust sidecar reply"}
        self.watchdog_status = 200
        self.watchdog_payload: dict[str, Any] = {"ok": True, "silent": True, "text": ""}
        self.routine_status = 200
        self.routine_payload: dict[str, Any] = {
            "ok": True,
            "started": True,
            "posted": True,
            "status": "ok",
            "notified": True,
            "actions": ["list_bot_schedules"],
            "summary": "rust routine summary",
            "job_id": 101,
        }
        self.routine_delay_s = 0.0
        self.routine_run_gates: list[tuple[threading.Event, threading.Event]] = []
        self.gate_timeouts: list[int] = []
        self.routine_run_threads: list[threading.Thread] = []
        self.routine_run_count = 0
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
                if parsed.path == "/health":
                    self._record("GET")
                    self._json(200, {"ok": True, "runtime": "rust", "healthy": True})
                    return
                if parsed.path == "/internal/jobs":
                    self._record("GET")
                    with outer.lock:
                        jobs = list(outer.jobs.values())
                    self._json(200, {"ok": True, "jobs": jobs, "runtime": "rust", "query": parsed.query})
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
                        status = outer.turn_status
                        payload = dict(outer.turn_payload)
                    if status >= 500:
                        payload = {"ok": False, "error": "forced rust failure"}
                    self._json(status, payload)
                    return

                if parsed.path == "/internal/bot-report":
                    self._json(200, {"ok": True})
                    return

                if parsed.path == "/internal/watchdog-triage":
                    with outer.lock:
                        status = outer.watchdog_status
                        payload = dict(outer.watchdog_payload)
                    self._json(status, payload)
                    return

                if parsed.path == "/internal/routine-run":
                    with outer.lock:
                        outer.routine_run_count += 1
                        routine_run_ordinal = outer.routine_run_count
                        outer.routine_run_threads.append(threading.current_thread())
                        status = outer.routine_status
                        payload = dict(outer.routine_payload)
                        delay_s = outer.routine_delay_s
                        gates = list(outer.routine_run_gates)
                    if routine_run_ordinal <= len(gates):
                        in_flight, release = gates[routine_run_ordinal - 1]
                        in_flight.set()
                        released = release.wait(timeout=10.0)
                        if not released:
                            outer.gate_timeouts.append(routine_run_ordinal)
                            self._json(500, {"ok": False, "error": "test_gate_timeout"})
                            return
                    if delay_s > 0:
                        time.sleep(delay_s)
                    self._json(status, payload)
                    return

                if parsed.path == "/internal/jobs":
                    with outer.lock:
                        outer.job_seq += 1
                        job_id = f"job-{outer.job_seq}"
                        job = {"id": job_id, "status": "queued", "input": body}
                        outer.jobs[job_id] = job
                    self._json(200, {"ok": True, "job": job})
                    return

                action_match = re.match(r"^/internal/jobs/([^/]+)/(message|cancel)$", parsed.path)
                if action_match:
                    job_id, action = action_match.groups()
                    self._json(200, {"ok": True, "job_id": job_id, "action": action, "echo": body})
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


class HubBotRustProxyTestCase(unittest.TestCase):
    env_overrides: dict[str, str] = {}
    use_rust_mock = True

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
            "HUBBOT_RUST_SCHEDULER",
            "HUBBOT_RUST_URL",
            "HUBBOT_RUST_TIMEOUT_MS",
            "HUBBOT_RUST_ROUTINE_TIMEOUT_MS",
            "HUBBOT_ROUTINE_INFLIGHT_LEASE_MS",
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

    def ask_hubbot(self, human_id: str, text: str, timeout: float = 15.0) -> dict[str, Any]:
        message_id = self.send_to_hubbot(human_id, text)
        return self.wait_hub_reply(message_id, timeout=timeout)

    def put_config(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self.request("PUT", "/api/hubbot/config", payload)

    def use_mock_llm(self, mock: MockLLMServer) -> None:
        self.mock_servers.append(mock)
        status, payload = self.put_config(
            {
                "provider": "openai-compat",
                "base_url": f"{mock.base_url}/v1",
                "model": "mock-model",
                "api_key": "sk-local-rust-proxy-test",
                "confirm_before_action": False,
            }
        )
        self.assertEqual(status, 200, payload)


class RustTurnProxyTests(HubBotRustProxyTestCase):
    def test_rust_turn_forwarding_runtime_status_and_direct_reply(self) -> None:
        human = self.create_peer("Owner", "human")

        for path in ("/hubbot/runtime", "/api/hubbot/runtime"):
            status, runtime = self.request("GET", path)
            self.assertEqual(status, 200, runtime)
            self.assertTrue(runtime["ok"])
            self.assertEqual(runtime["runtime"], "rust")
            self.assertEqual(runtime["rust_url"], self.rust.base_url)
            self.assertTrue(runtime["rust_healthy"])
            self.assertEqual(runtime["rust_health"]["runtime"], "rust")

        text = "러스트 사이드카가 이 대화를 처리해줘"
        message_id = self.send_to_hubbot(human, text)
        reply = self.wait_hub_reply(message_id)
        self.assertEqual(reply["text"], "rust sidecar reply")
        self.assertEqual(reply["from_id"], "hubbot")
        self.assertEqual(reply["to_id"], human)
        self.assertEqual(reply["reply_to_id"], message_id)
        row = self.sqlite_one("SELECT room_id, delivered, from_alias FROM messages WHERE id = ?", (reply["id"],))
        self.assertEqual(row[0], "direct:hubbot")
        self.assertEqual(row[1], 0)
        self.assertEqual(row[2], "허브봇")
        # Issue #213: unread-until-read-ack; POST /api/messages/read flips to 1.
        status, ack = self.request("POST", "/api/messages/read", {"ids": [reply["id"]]})
        self.assertEqual(status, 200, ack)
        self.assertEqual(ack.get("marked"), 1, ack)
        self.assertEqual(self.sqlite_one("SELECT delivered FROM messages WHERE id = ?", (reply["id"],))[0], 1)

        turns = self.rust.received("POST", "/internal/turn")
        self.assertEqual(len(turns), 1, turns)
        turn = turns[0]
        self.assertEqual(turn["headers"].get("authorization"), f"Bearer {TOKEN}")
        body = turn["body"]
        self.assertEqual(body["sender_id"], human)
        self.assertEqual(body["text"], text)
        self.assertEqual(body["message_id"], message_id)
        self.assertIs(body["voice_call"], False)
        self.assertIsInstance(body["config"], dict)
        self.assertIsInstance(body["mode"], str)
        self.assertIsInstance(body["history"], list)

        health_checks = self.rust.received("GET", "/health")
        self.assertTrue(health_checks, "runtime probe never reached the Rust sidecar")
        self.assertEqual(health_checks[0]["headers"].get("authorization"), f"Bearer {TOKEN}")

    def test_rust_turn_history_excludes_current_user_message_id(self) -> None:
        # Issue #224: the broker stores the user message before calling
        # /internal/turn, so the history window must drop that row; the
        # current text travels only as `text`.
        human = self.create_peer("Owner", "human")
        first_id = self.send_to_hubbot(human, "1")
        self.wait_hub_reply(first_id)
        second_id = self.send_to_hubbot(human, "1")
        self.wait_hub_reply(second_id)
        stored = self.sqlite_one("SELECT id, text FROM messages WHERE id = ?", (second_id,))
        self.assertEqual(stored, (second_id, "1"))

        turns = self.rust.received("POST", "/internal/turn")
        self.assertEqual(len(turns), 2, turns)
        body = turns[1]["body"]
        self.assertEqual(body["message_id"], second_id)
        self.assertEqual(body["text"], "1")
        history_ids = [row.get("id") for row in body["history"]]
        self.assertNotIn(second_id, history_ids, body["history"])
        self.assertIn(first_id, history_ids, body["history"])
        self.assertTrue(
            any(row.get("id") == first_id and row.get("role") == "user" and row.get("content") == "1" for row in body["history"]),
            body["history"],
        )

    def test_messages_fronted_for_other_bots_are_not_hubbots_own_history(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("AskBot", "coder")
        for path, body in (
            ("/api/approvals", {"requester_id": bot, "title": "배포"}),
            ("/api/messages", {"from_id": bot, "to_id": human, "text": "[장애] 검색\n응답 없음"}),
        ):
            self.request("POST", path, body)
        fronted = self.sqlite_one("SELECT COUNT(*) FROM messages WHERE from_id = 'hubbot' AND room_id = 'direct:hubbot'")
        self.assertEqual(fronted, (2,))
        self.wait_hub_reply(self.send_to_hubbot(human, "방금 온 건 뭐야?"))
        history = self.rust.received("POST", "/internal/turn")[0]["body"]["history"]
        self.assertEqual([row for row in history if row["role"] == "assistant"], [], history)


class RustFallbackTests(HubBotRustProxyTestCase):
    def test_sidecar_500_surfaces_error_reply_without_ts_fallback(self) -> None:
        # 3A-2b final cutover: the TS engine is gone, so a failing sidecar must
        # surface a graceful error reply to the user without any LLM fallback.
        human = self.create_peer("Owner", "human")
        mock = MockLLMServer()
        self.use_mock_llm(mock)
        self.rust.turn_status = 500

        message_id = self.send_to_hubbot(human, "사이드카가 실패하면 어떻게 되나요?")
        reply = self.wait_hub_reply(message_id)
        self.assertEqual(reply["from_id"], "hubbot")
        self.assertEqual(reply["reply_to_id"], message_id)
        self.assertIn("오류가 발생했습니다", reply["text"])
        self.assertIn("rust sidecar turn failed", reply["text"])

        turns = self.rust.received("POST", "/internal/turn")
        self.assertEqual(len(turns), 1, turns)
        self.assertEqual(mock.requests, [], "no TS engine exists: the LLM must never be called")

    def test_detached_rust_turn_is_accepted_without_bun_fallback(self) -> None:
        human = self.create_peer("Owner", "human")
        mock = MockLLMServer()
        self.use_mock_llm(mock)
        self.rust.turn_payload = {"ok": True, "text": "", "detached": True, "job_id": 42}

        message_id = self.send_to_hubbot(human, "오래 걸리는 작업을 백그라운드로 시작해줘")
        _wait_for(
            lambda: self.rust.received("POST", "/internal/turn"),
            timeout=5.0,
            description="detached Rust turn",
        )
        time.sleep(0.75)

        self.assertFalse(mock.requests, "detached Rust turn duplicated into the Bun engine")
        self.assertFalse(
            any(
                message.get("from_id") == "hubbot" and message.get("reply_to_id") == message_id
                for message in self.messages()
            ),
            "detached Rust turn produced an unexpected immediate reply",
        )

    def test_cancelled_rust_turn_ack_posts_no_empty_response_error(self) -> None:
        # Issue #222: a turn superseded by a newer turn in the same room comes
        # back as an explicit `cancelled` ack. It must never fall through to the
        # `empty_response` failure path and post a spurious error reply.
        human = self.create_peer("Owner", "human")
        mock = MockLLMServer()
        self.use_mock_llm(mock)
        self.rust.turn_payload = {"ok": True, "text": "", "cancelled": True}

        message_id = self.send_to_hubbot(human, "주제방 진행 상황 알려줘")
        _wait_for(
            lambda: self.rust.received("POST", "/internal/turn"),
            timeout=5.0,
            description="cancelled Rust turn",
        )
        time.sleep(0.75)

        self.assertFalse(mock.requests, "cancelled Rust turn duplicated into the Bun engine")
        hub_replies = [
            message
            for message in self.messages()
            if message.get("from_id") == "hubbot" and message.get("reply_to_id") == message_id
        ]
        self.assertEqual(hub_replies, [], "cancelled Rust turn produced an unexpected reply")
        self.assertFalse(
            any("empty_response" in str(message.get("text", "")) for message in self.messages()),
            "cancelled Rust turn surfaced an empty_response error",
        )


class RustJobsProxyTests(HubBotRustProxyTestCase):
    def test_jobs_aliases_require_bearer_and_proxy_list_create_message_cancel(self) -> None:
        for method, path, body in (
            ("GET", "/hubbot/jobs", None),
            ("GET", "/api/hubbot/jobs", None),
            ("POST", "/hubbot/jobs", {"title": "unauth"}),
            ("POST", "/api/hubbot/jobs/job-1/message", {"text": "unauth"}),
            ("POST", "/hubbot/jobs/job-1/cancel", None),
        ):
            with self.subTest(method=method, path=path):
                status, payload = self.request(method, path, body, token=None)
                self.assertEqual(status, 401, payload)

        status, hub_list = self.request("GET", "/hubbot/jobs?status=running&limit=7")
        self.assertEqual(status, 200, hub_list)
        self.assertTrue(hub_list["ok"])
        self.assertEqual(hub_list["runtime"], "rust")
        self.assertEqual(hub_list["jobs"], [])
        self.assertEqual(hub_list["query"], "status=running&limit=7")

        status, api_list = self.request("GET", "/api/hubbot/jobs?limit=3&status=done")
        self.assertEqual(status, 200, api_list)
        self.assertEqual(api_list["query"], "status=done&limit=3")

        status, cards = self.request("GET", "/api/hubbot/jobs?view=card&limit=20")
        self.assertEqual(status, 200, cards)
        self.assertEqual(cards["query"], "limit=20&view=card")

        status, created = self.request("POST", "/hubbot/jobs", {"title": "write release notes", "input": "draft"})
        self.assertEqual(status, 200, created)
        self.assertTrue(created["ok"])
        job_id = created["job"]["id"]
        self.assertEqual(created["job"]["input"]["title"], "write release notes")

        status, created_via_api = self.request("POST", "/api/hubbot/jobs", {})
        self.assertEqual(status, 200, created_via_api)
        self.assertTrue(created_via_api["ok"])

        status, messaged = self.request("POST", f"/hubbot/jobs/{job_id}/message", {"text": "continue"})
        self.assertEqual(status, 200, messaged)
        self.assertEqual(messaged["job_id"], job_id)
        self.assertEqual(messaged["action"], "message")
        self.assertEqual(messaged["echo"]["text"], "continue")

        # Cloudflare-style bodyless POSTs must also proxy cleanly.
        status, cancelled = self.request("POST", f"/api/hubbot/jobs/{job_id}/cancel")
        self.assertEqual(status, 200, cancelled)
        self.assertEqual(cancelled["job_id"], job_id)
        self.assertEqual(cancelled["action"], "cancel")

        proxied_paths = [(request["method"], request["path"]) for request in self.rust.requests]
        self.assertIn(("GET", "/internal/jobs"), proxied_paths)
        self.assertIn(("POST", "/internal/jobs"), proxied_paths)
        self.assertIn(("POST", f"/internal/jobs/{job_id}/message"), proxied_paths)
        self.assertIn(("POST", f"/internal/jobs/{job_id}/cancel"), proxied_paths)
        for request in self.rust.requests:
            self.assertEqual(request["headers"].get("authorization"), f"Bearer {TOKEN}")


class DeprecatedBunEnvStillRustTests(HubBotRustProxyTestCase):
    """3A-2b final cutover: HUBBOT_RUNTIME=bun is a deprecated no-op — the
    runtime must stay "rust" so jobs proxy to the (unreachable) sidecar."""

    use_rust_mock = False
    env_overrides = {"HUBBOT_RUNTIME": "bun"}

    def test_bun_env_keeps_rust_runtime_active(self) -> None:
        status, payload = self.request("GET", "/hubbot/runtime")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["runtime"], "rust")
        self.assertFalse(payload["rust_healthy"])

        for path in ("/hubbot/jobs", "/api/hubbot/jobs"):
            status, jobs = self.request("GET", path)
            self.assertEqual(status, 200, jobs)
            self.assertEqual(jobs, {"ok": True, "jobs": [], "runtime": "rust"})

        # Clients keep the cards they show, so an outage must not look like "none".
        status, cards = self.request("GET", "/hubbot/jobs?view=card")
        self.assertEqual(status, 503, cards)

        for path in ("/hubbot/jobs", "/api/hubbot/jobs"):
            status, denied = self.request("POST", path, {"title": "no ts engine"})
            self.assertEqual(status, 503, denied)
            self.assertEqual(denied["error"], "rust_runtime_unavailable")

        status, denied = self.request("POST", "/hubbot/jobs/job-1/cancel")
        self.assertEqual(status, 503, denied)
        self.assertEqual(denied["error"], "rust_runtime_unavailable")


class RustInternalEndpointTests(HubBotRustProxyTestCase):
    def test_internal_context_post_and_snapshot_hubbot_contract(self) -> None:
        human = self.create_peer("Owner", "human")

        status, payload = self.request("GET", "/hubbot/internal/context", token=None)
        self.assertEqual(status, 401, payload)
        status, payload = self.request("POST", "/hubbot/internal/post", {"text": "unauth"}, token=None)
        self.assertEqual(status, 401, payload)

        status, context = self.request("GET", "/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        self.assertEqual(set(context.keys()), INTERNAL_CONTEXT_KEYS)
        self.assertIsInstance(context["config"], dict)
        self.assertIsInstance(context["mode"], str)
        self.assertIsInstance(context["current_time"], dict)
        self.assertTrue(context["current_time"]["timezone"])
        self.assertTrue(context["current_time"]["formatted"])
        self.assertTrue(any(peer.get("id") == human for peer in context["peers"]))

        status, api_context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, api_context)
        self.assertEqual(set(api_context.keys()), INTERNAL_CONTEXT_KEYS)

        status, posted = self.request(
            "POST",
            "/hubbot/internal/post",
            {"text": "Rust job completion feedback", "room_id": "direct:hubbot"},
        )
        self.assertEqual(status, 200, posted)
        self.assertTrue(posted["ok"])
        message_id = int(posted["message_id"])
        row = self.sqlite_one(
            "SELECT from_id, to_id, text, room_id, delivered, from_alias FROM messages WHERE id = ?",
            (message_id,),
        )
        self.assertEqual(row[0], "hubbot")
        self.assertEqual(row[1], human)
        self.assertEqual(row[2], "Rust job completion feedback")
        self.assertEqual(row[3], "direct:hubbot")
        self.assertEqual(row[4], 0)
        self.assertEqual(row[5], "허브봇")
        # Issue #213: unread-until-read-ack; POST /api/messages/read flips to 1.
        status, ack = self.request("POST", "/api/messages/read", {"ids": [message_id]})
        self.assertEqual(status, 200, ack)
        self.assertEqual(ack.get("marked"), 1, ack)
        self.assertEqual(
            self.sqlite_one("SELECT delivered FROM messages WHERE id = ?", (message_id,))[0],
            1,
        )

        status, api_posted = self.request(
            "POST",
            "/api/hubbot/internal/post",
            {"text": "API alias feedback", "room_id": "direct:hubbot"},
        )
        self.assertEqual(status, 200, api_posted)
        self.assertTrue(api_posted["ok"])

        status, snapshot = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200, snapshot)
        self.assertEqual(set(snapshot["hubbot"].keys()), SNAPSHOT_HUBBOT_KEYS)


class HubBotVirtualSenderTests(HubBotRustProxyTestCase):
    """POST /api/messages with the virtual built-in `hubbot` sender.

    Rust `peers-hubbot` posts `{"from_id": "hubbot", ...}`; the sender is a
    virtual peer (no `peers` row), so the endpoint must resolve it inline,
    inject the active shared-memory block, and default the room to the
    target's 1:1 room — mirroring hubBotHostObject.sendMessageToBot.
    """

    def _create_memory(self, title: str, rule: str, **extra: Any) -> dict[str, Any]:
        status, payload = self.request(
            "POST",
            "/api/hubbot/memories",
            {"title": title, "rule": rule, "active": True, **extra},
        )
        self.assertEqual(status, 201, payload)
        return payload["memory"]

    def test_hubbot_sender_single_target_direct_room_no_auto_task(self) -> None:
        bot = self.create_peer("Rust Bot")
        before_tasks = self.sqlite_one("SELECT COUNT(*) FROM tasks")[0]
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": "hubbot", "to_id": bot, "text": "hubbot sender direct message"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["from_id"], "hubbot")
        self.assertEqual(payload["from_alias"], "허브봇")
        self.assertEqual(payload["to_id"], bot)
        self.assertEqual(payload["room_id"], f"direct:{bot}")
        message_id = int(payload["id"])
        row = self.sqlite_one(
            "SELECT from_id, to_id, text, room_id, from_alias, from_kind FROM messages WHERE id = ?",
            (message_id,),
        )
        self.assertEqual(row[0], "hubbot")
        self.assertEqual(row[1], bot)
        self.assertTrue(
            str(row[2]).startswith("hubbot sender direct message"),
            row[2],
        )
        self.assertEqual(row[3], f"direct:{bot}")
        self.assertEqual(row[4], "허브봇")
        self.assertEqual(row[5], "peer")
        # HubBot-authored messages must not create auto-tasks (human-only rule).
        after_tasks = self.sqlite_one("SELECT COUNT(*) FROM tasks")[0]
        self.assertEqual(after_tasks, before_tasks)

    def test_hubbot_sender_explicit_room_id_preserved(self) -> None:
        bot = self.create_peer("Room Bot")
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": "hubbot", "to_id": bot, "room_id": "all", "text": "hubbot sender room broadcast"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["room_id"], "all")
        row = self.sqlite_one(
            "SELECT room_id FROM messages WHERE id = ?",
            (int(payload["id"]),),
        )
        self.assertEqual(row[0], "all")

    def test_hubbot_sender_to_ids_batch(self) -> None:
        bot_a = self.create_peer("Batch Bot A")
        bot_b = self.create_peer("Batch Bot B")
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": "hubbot", "to_ids": [bot_a, bot_b], "text": "hubbot sender batch message"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["count"], 2)
        sent_ids = {item["to_id"] for item in payload["sent"]}
        self.assertEqual(sent_ids, {bot_a, bot_b})
        for target in (bot_a, bot_b):
            row = self.sqlite_one(
                "SELECT from_id, from_alias, from_kind, text FROM messages WHERE to_id = ? ORDER BY id DESC LIMIT 1",
                (target,),
            )
            self.assertEqual(row[0], "hubbot")
            self.assertEqual(row[1], "허브봇")
            self.assertEqual(row[2], "peer")
            self.assertTrue(
                str(row[3]).startswith("hubbot sender batch message"),
                row[3],
            )

    def test_hubbot_sender_to_ids_public_rooms_exclude_scoped_memories(self) -> None:
        self._create_memory("공용 배포 규칙", "공용 배포 전에 테스트한다", scope="global")
        self._create_memory("Room Bot A 전용 규칙", "alpha scoped secret", scope="Room Bot A / 인박스")
        self._create_memory("Room Bot B 전용 규칙", "beta scoped secret", scope="Room Bot B / 인박스")
        bot_a = self.create_peer("Room Bot A")
        bot_b = self.create_peer("Room Bot B")

        for room_id in ("all", "grp:ops-memory-test"):
            with self.subTest(room_id=room_id):
                status, payload = self.request(
                    "POST",
                    "/api/messages",
                    {"from_id": "hubbot", "to_ids": [bot_a, bot_b], "room_id": room_id, "text": f"public room probe {room_id}"},
                )
                self.assertEqual(status, 201, payload)
                self.assertEqual(payload["count"], 2)
                for target in (bot_a, bot_b):
                    row = self.sqlite_one(
                        "SELECT text FROM messages WHERE to_id = ? AND room_id = ? ORDER BY id DESC LIMIT 1",
                        (target, room_id),
                    )
                    self.assertIsNotNone(row)
                    text = str(row[0])
                    self.assertIn("공용 배포 규칙", text)
                    self.assertIn("공용 배포 전에 테스트한다", text)
                    self.assertNotIn("Room Bot A 전용 규칙", text)
                    self.assertNotIn("alpha scoped secret", text)
                    self.assertNotIn("Room Bot B 전용 규칙", text)
                    self.assertNotIn("beta scoped secret", text)

    def test_hubbot_sender_self_loop_rejected(self) -> None:
        for body in (
            {"from_id": "hubbot", "to_id": "hubbot", "text": "self loop"},
            {"from_id": "hubbot", "room_id": "direct:hubbot", "to_id": "", "text": "self loop room"},
            {"from_id": "hubbot", "to_id": "dashboard", "room_id": "direct:hubbot", "text": "self loop via room"},
        ):
            with self.subTest(body=body):
                status, payload = self.request("POST", "/api/messages", body)
                self.assertEqual(status, 400, payload)

    def test_unknown_from_id_still_404(self) -> None:
        bot = self.create_peer("Some Bot")
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": "nonexistent-peer", "to_id": bot, "text": "ghost sender"},
        )
        self.assertEqual(status, 404, payload)
        error_text = f"{payload.get('error', '')} {payload.get('message', '')}"
        self.assertIn("Sender peer not found", error_text)

    def test_fresh_hubbot_defaults_are_not_injected_without_user_rules(self) -> None:
        bot = self.create_peer("Default Only Bot")
        status, defaults = self.request("GET", "/api/hubbot/memories?active_only=1")
        self.assertEqual(status, 200, defaults)
        self.assertEqual(len(defaults["memories"]), 18)
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": "hubbot", "to_id": bot, "text": "fresh hub message"},
        )
        self.assertEqual(status, 201, payload)
        row = self.sqlite_one("SELECT text FROM messages WHERE id = ?", (int(payload["id"]),))
        self.assertNotIn("[공유 운영 규칙]", row[0])

    def test_hubbot_sender_injects_active_shared_memories(self) -> None:
        self._create_memory("배포 규칙", "배포 전 반드시 허브봇에게 보고한다")
        bot = self.create_peer("Inject Bot")
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": "hubbot", "to_id": bot, "text": "hubbot sender with memories"},
        )
        self.assertEqual(status, 201, payload)
        row = self.sqlite_one(
            "SELECT text FROM messages WHERE id = ?",
            (int(payload["id"]),),
        )
        self.assertIn("hubbot sender with memories", row[0])
        self.assertIn("[공유 운영 규칙]", row[0])
        self.assertIn("배포 규칙", row[0])
        self.assertIn("배포 전 반드시 허브봇에게 보고한다", row[0])

    def test_peer_delivery_filters_internal_and_scoped_memories(self) -> None:
        self._create_memory(
            "허브봇 권한 경계: 내부 운영",
            "허브봇은 오케스트레이션만 수행한다",
            scope="global",
            tags=["권한경계", "허브봇"],
        )
        self._create_memory(
            "부이 인박스 확인 루틴",
            "인박스를 먼저 확인하고 보고한다",
            scope="부이 / 인박스 확인 루틴",
        )
        self._create_memory("배포 규칙", "배포 전 반드시 허브봇에게 보고한다", scope="global")
        bui = self.create_peer("부이")
        pipi = self.create_peer("PiPi")
        grok = self.create_peer("Grok Bot")

        def send_text(target: str) -> str:
            status, payload = self.request(
                "POST",
                "/api/messages",
                {"from_id": "hubbot", "to_id": target, "text": "peer memory filter probe"},
            )
            self.assertEqual(status, 201, payload)
            row = self.sqlite_one("SELECT text FROM messages WHERE id = ?", (int(payload["id"]),))
            return str(row[0])

        bui_text = send_text(bui)
        self.assertIn("부이 인박스 확인 루틴", bui_text)
        self.assertIn("인박스를 먼저 확인하고 보고한다", bui_text)
        self.assertIn("배포 규칙", bui_text)
        self.assertIn("배포 전 반드시 허브봇에게 보고한다", bui_text)
        self.assertNotIn("허브봇 권한 경계: 내부 운영", bui_text)
        self.assertNotIn("허브봇은 오케스트레이션만 수행한다", bui_text)

        for other in (pipi, grok):
            with self.subTest(other=other):
                text = send_text(other)
                self.assertIn("배포 규칙", text)
                self.assertIn("배포 전 반드시 허브봇에게 보고한다", text)
                self.assertNotIn("부이 인박스 확인 루틴", text)
                self.assertNotIn("인박스를 먼저 확인하고 보고한다", text)
                self.assertNotIn("허브봇 권한 경계: 내부 운영", text)
                self.assertNotIn("허브봇은 오케스트레이션만 수행한다", text)

    def test_peer_delivery_matches_openbot_host_agent_name(self) -> None:
        self._create_memory(
            "부이 인박스 확인 루틴",
            "인박스를 먼저 확인하고 보고한다",
            scope="부이 / 인박스 확인 루틴",
        )
        status, host = self.request(
            "POST",
            "/register",
            {
                "pid": os.getpid(),
                "parent_pid": 1,
                "logical_name": "OpenBot-Mac",
                "cwd": "/host/OpenBot-Mac",
                "git_root": None,
                "tty": None,
                "summary": "OpenBot host runtime",
                "kind": "openbot-host",
                "agents": [{"id": "bui001", "name": "부이"}],
            },
        )
        self.assertEqual(status, 200, host)
        bui = self.create_peer(
            "OpenBot-Mac-agent-bui001",
            kind="openbot",
            host_id=str(host["id"]),
            agent_id="bui001",
        )
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": "hubbot", "to_id": bui, "text": "host agent memory filter probe"},
        )
        self.assertEqual(status, 201, payload)
        row = self.sqlite_one("SELECT text FROM messages WHERE id = ?", (int(payload["id"]),))
        text = str(row[0])
        self.assertIn("부이 인박스 확인 루틴", text)
        self.assertIn("인박스를 먼저 확인하고 보고한다", text)

    def test_only_operational_user_rules_are_injected(self) -> None:
        bot = self.create_peer("Filtered Memory Bot")
        now_ms = int(time.time() * 1000)
        excluded = [
            {"title": "Dossier leak token", "rule": "dossier detail", "kind": "dossier", "expires_at": now_ms + 48 * 60 * 60 * 1000},
            {"title": "Fact leak token", "rule": "fact detail", "kind": "fact"},
            {"title": "Suppression leak token", "rule": "suppression detail", "kind": "suppression"},
            {"title": "Expired rule leak token", "rule": "expired detail", "kind": "rule", "expires_at": now_ms - 1},
            {"title": "Old dossier leak token", "rule": "old dossier detail", "kind": "dossier"},
        ]
        ids = []
        for memory in excluded:
            status, payload = self.request(
                "POST", "/api/hubbot/memories", {"title": memory["title"], "rule": memory["rule"], **memory}
            )
            self.assertEqual(status, 201, payload)
            ids.append(payload["memory"]["id"])
        status, superseded = self.request(
            "POST", f"/api/hubbot/memories/{ids[-1]}/supersede", {"title": "New dossier", "rule": "current dossier", "kind": "dossier"}
        )
        self.assertEqual(status, 201, superseded)

        status, payload = self.request(
            "POST", "/api/messages", {"from_id": "hubbot", "to_id": bot, "text": "dossier leak token"}
        )
        self.assertEqual(status, 201, payload)
        row = self.sqlite_one("SELECT text FROM messages WHERE id = ?", (int(payload["id"]),))
        text = str(row[0])
        self.assertNotIn("[공유 운영 규칙]", text)
        for memory in excluded:
            self.assertNotIn(memory["title"], text)
        self.assertEqual(superseded["superseded"]["kind"], "dossier")

    def test_regular_bot_sender_not_injected(self) -> None:
        self._create_memory("배포 규칙", "배포 전 반드시 허브봇에게 보고한다")
        sender = self.create_peer("Ordinary Bot")
        receiver = self.create_peer("Receiver Bot")
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": sender, "to_id": receiver, "text": "plain bot message"},
        )
        self.assertEqual(status, 201, payload)
        row = self.sqlite_one(
            "SELECT text FROM messages WHERE id = ?",
            (int(payload["id"]),),
        )
        self.assertEqual(row[0], "plain bot message")

    def test_hubbot_sender_can_post_to_peer_room(self) -> None:
        bot_a = self.create_peer("Room Peer A")
        bot_b = self.create_peer("Room Peer B")
        peer_room = f"peer:{bot_a}:{bot_b}"
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": "hubbot", "to_id": bot_a, "room_id": peer_room, "text": "hubbot joins the peer room"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["room_id"], peer_room)


class ManualInspectionRegressionTests(HubBotRustProxyTestCase):
    """Manual '지금 점검' must include stalled/watch items from scan.briefing
    even when fresh_alerts is empty due to cooldowns or non-alert watch items,
    and must only emit '현재 경보 신호 없음' when both alerts and briefing
    watch signals are empty.
    """

    def _rust_turns(self) -> list[dict[str, Any]]:
        with self.rust.lock:
            return [req for req in self.rust.requests if req.get("path") == "/internal/turn"]

    def _create_stalled_task_49(self, bot_id: str, title: str = "DevEco Code 배포 점검") -> None:
        status, payload = self.request(
            "POST",
            "/api/tasks",
            {
                "title": title,
                "description": "수동 점검 회귀 테스트용 멈춤 업무",
                "assignees": [bot_id],
                "status": "in_progress",
                "dispatch": False,
            },
        )
        self.assertEqual(status, 201, payload)
        created_id = int(payload["task"]["id"])
        self.sqlite_exec(
            "UPDATE tasks SET id = 49, room_id = 'task:49', updated_at = '2020-01-01T00:00:00.000Z' WHERE id = ?",
            (created_id,),
        )

    def test_manual_inspection_includes_stalled_task_under_cooldown_and_due_soon_with_empty_fresh_alerts(self) -> None:
        self.create_peer("Owner", "human")
        bot_id = self.create_peer("Min")
        self.use_mock_llm(MockLLMServer(responses=[_openai_text("unused bun fallback")]))
        self._create_stalled_task_49(bot_id)

        # Stamp cooldown on stalled:49 and prove a non-forced scan has fresh_alerts == []
        # while briefing.stalled_tasks still holds Task #49.
        status, first_scan = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": False, "record_cooldowns": True},
        )
        self.assertEqual(status, 200, first_scan)
        status, cooled_scan = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": False},
        )
        self.assertEqual(status, 200, cooled_scan)
        self.assertEqual(cooled_scan["fresh_alerts"], [])
        self.assertEqual([t["id"] for t in cooled_scan["briefing"]["stalled_tasks"]], [49])

        # Trigger manual '지금 점검' (force=True) while stalled:49 is in cooldown.
        self.rust.turn_payload = {"ok": True, "text": "#49 DevEco Code 배포 점검 업무가 멈춰 있습니다."}
        before_turns = len(self._rust_turns())
        status, manual_scan = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": True, "force": True},
        )
        self.assertEqual(status, 200, manual_scan)
        self.assertTrue(manual_scan["delegated_to_background"])

        turn = _wait_for(
            lambda: (
                self._rust_turns()[before_turns]
                if len(self._rust_turns()) > before_turns
                else None
            ),
            timeout=10.0,
            description="Rust /internal/turn for manual inspection with stalled task #49",
        )
        prompt = str(turn["body"].get("text") or "")
        self.assertIn("[멈춤 의심 업무] #49 DevEco Code 배포 점검", prompt)
        self.assertIn("Min", prompt)
        self.assertIn("분 무응답", prompt)
        self.assertIn("task:49", prompt)
        self.assertNotIn("현재 경보 신호 없음", prompt)
        # Clean dedup: #49 is emitted once (not duplicated between briefing & fresh_alerts).
        self.assertEqual(prompt.count("#49"), 1, prompt)

        # Wait until the manual inspection reply lands so hubBotWatchdogTriageInFlight releases.
        _wait_for(
            lambda: any(
                m.get("from_id") == "hubbot" and "#49 DevEco Code" in str(m.get("text") or "")
                for m in self.messages()
            ),
            timeout=10.0,
            description="manual inspection reply for #49",
        )

        # Now close #49 and create ONLY a due-soon task: collectAlertKeys does not
        # emit a fresh_alert for due_soon_tasks, so scan.fresh_alerts is literally []
        # even with force=True, yet the manual inspection prompt MUST still include it.
        self.sqlite_exec("UPDATE tasks SET status = 'done' WHERE id = 49")
        due_soon_iso = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + 3 * 3600))
        status, due_payload = self.request(
            "POST",
            "/api/tasks",
            {
                "title": "긴급 마감 보고",
                "description": "3시간 내 제출",
                "assignees": [bot_id],
                "status": "in_progress",
                "due_at": due_soon_iso,
                "dispatch": False,
            },
        )
        self.assertEqual(status, 201, due_payload)
        due_task_id = int(due_payload["task"]["id"])

        self.rust.turn_payload = {"ok": True, "text": "마감 임박 업무 확인 완료."}
        before_turns = len(self._rust_turns())
        status, due_scan = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": True, "force": True},
        )
        self.assertEqual(status, 200, due_scan)
        self.assertEqual(due_scan["fresh_alerts"], [])
        self.assertTrue(due_scan["briefing"].get("due_soon_tasks"), due_scan["briefing"])

        due_turn = _wait_for(
            lambda: (
                self._rust_turns()[before_turns]
                if len(self._rust_turns()) > before_turns
                else None
            ),
            timeout=10.0,
            description="Rust /internal/turn for manual inspection with empty fresh_alerts + due_soon_tasks",
        )
        due_prompt = str(due_turn["body"].get("text") or "")
        self.assertIn(f"[마감 임박 업무] #{due_task_id} 긴급 마감 보고", due_prompt)
        self.assertNotIn("현재 경보 신호 없음", due_prompt)

        _wait_for(
            lambda: any(
                m.get("from_id") == "hubbot" and "마감 임박 업무 확인 완료" in str(m.get("text") or "")
                for m in self.messages()
            ),
            timeout=10.0,
            description="manual inspection reply for due-soon task",
        )

        # When BOTH fresh_alerts AND all briefing watch arrays are empty, emit '현재 경보 신호 없음'.
        self.sqlite_exec("UPDATE tasks SET status = 'done' WHERE id = ?", (due_task_id,))
        self.rust.turn_payload = {"ok": True, "text": "모든 봇과 업무가 정상입니다."}
        before_turns = len(self._rust_turns())
        status, clean_scan = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": True, "force": True},
        )
        self.assertEqual(status, 200, clean_scan)
        self.assertEqual(clean_scan["fresh_alerts"], [])
        clean_turn = _wait_for(
            lambda: (
                self._rust_turns()[before_turns]
                if len(self._rust_turns()) > before_turns
                else None
            ),
            timeout=10.0,
            description="Rust /internal/turn for clean manual inspection",
        )
        self.assertIn("현재 경보 신호 없음", str(clean_turn["body"].get("text") or ""))

    def test_manual_inspection_rust_failure_degrades_quietly_without_ts_fallback(self) -> None:
        # 3A-2b final cutover: with the TS engine removed, a failing Rust turn
        # during manual inspection must degrade quietly — no LLM call, no report.
        self.create_peer("Owner", "human")
        bot_id = self.create_peer("Min")
        mock_llm = MockLLMServer()
        self.use_mock_llm(mock_llm)
        self._create_stalled_task_49(bot_id)
        self.rust.turn_status = 500
        self.rust.turn_payload = {"ok": False, "error": "boom"}

        status, scan = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": True, "force": True},
        )
        self.assertEqual(status, 200, scan)
        self.assertTrue(scan["report_requested"])

        # The background inspection turn runs detached: give it a moment, then
        # confirm no LLM request and no hubbot report were ever produced.
        time.sleep(1.0)
        self.assertEqual(mock_llm.requests, [], "no TS engine exists: the LLM must never be called")
        self.assertFalse(
            any(
                message.get("from_id") == "hubbot" and "#49" in str(message.get("text") or "")
                for message in self.messages()
            ),
            "manual inspection failure must not post a report",
        )


class RustWatchdogTriageProxyTests(HubBotRustProxyTestCase):
    """Non-force autonomous watchdog scans must use the Rust triage endpoint
    without silently re-entering the Bun LLM watchdog path."""

    def _triage_requests(self) -> list[dict[str, Any]]:
        return self.rust.received("POST", "/internal/watchdog-triage")

    def _create_stalled_task(self, bot_id: str) -> int:
        status, payload = self.request(
            "POST",
            "/api/tasks",
            {
                "title": "Rust watchdog triage fixture",
                "description": "non-force autonomous scan fixture",
                "assignees": [bot_id],
                "status": "in_progress",
                "dispatch": False,
            },
        )
        self.assertEqual(status, 201, payload)
        task_id = int(payload["task"]["id"])
        self.sqlite_exec(
            "UPDATE tasks SET updated_at = '2020-01-01T00:00:00.000Z' WHERE id = ?",
            (task_id,),
        )
        return task_id

    def _prepare_nonforce_fixture(self) -> tuple[MockLLMServer, int]:
        self.create_peer("Owner", "human")
        bot_id = self.create_peer("WatchBot")
        mock = MockLLMServer()
        self.use_mock_llm(mock)
        task_id = self._create_stalled_task(bot_id)
        return mock, task_id

    def _post_nonforce_scan(self, task_id: int) -> dict[str, Any]:
        status, scan = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": True},
        )
        self.assertEqual(status, 200, scan)
        self.assertTrue(scan["fresh_alerts"], scan)
        self.assertIn(f"stalled:{task_id}", {alert["key"] for alert in scan["fresh_alerts"]})
        self.assertTrue(scan["delegated_to_background"], scan)
        return scan

    def _trigger_nonforce_scan(self) -> tuple[MockLLMServer, int, dict[str, Any]]:
        mock, task_id = self._prepare_nonforce_fixture()
        baseline_count = len(self.messages())
        scan = self._post_nonforce_scan(task_id)
        return mock, baseline_count, scan

    def _assert_triage_request_contract(self, request: dict[str, Any], scan: dict[str, Any]) -> None:
        self.assertEqual(request["headers"].get("authorization"), f"Bearer {TOKEN}")
        body = request["body"]
        for key in ("prompt", "trigger_text", "room_id", "recent_messages", "config"):
            self.assertIn(key, body)
        first_line = str(scan["fresh_alerts"][0]["line"])
        self.assertIn(first_line, str(body["prompt"]))
        self.assertIn(first_line, str(body["trigger_text"]))
        self.assertIn("[SILENT]", str(body["prompt"]))
        self.assertEqual(body["room_id"], "direct:hubbot")
        self.assertIsInstance(body["recent_messages"], list)
        config = body.get("config")
        self.assertIsInstance(config, dict)
        self.assertEqual(config.get("provider"), "openai-compat")
        self.assertEqual(config.get("model"), "mock-model")
        self.assertEqual(config.get("api_key"), "sk-local-rust-proxy-test")

    def test_nonforce_scan_routes_to_rust_and_silent_response_posts_nothing(self) -> None:
        self.rust.watchdog_payload = {"ok": True, "silent": True, "text": ""}
        mock, baseline_count, scan = self._trigger_nonforce_scan()

        request = _wait_for(
            lambda: self._triage_requests()[0] if self._triage_requests() else None,
            timeout=10.0,
            description="Rust /internal/watchdog-triage request",
        )
        self._assert_triage_request_contract(request, scan)
        time.sleep(0.75)

        self.assertEqual(len(self.messages()), baseline_count, self.messages())
        self.assertFalse(mock.requests, "silent Rust watchdog triage fell back to the Bun LLM")

    def test_nonforce_scan_posts_nonempty_rust_alert_to_hubbot_room(self) -> None:
        self.rust.watchdog_payload = {"ok": True, "silent": False, "text": "Watchdog alert"}
        mock, _baseline_count, scan = self._trigger_nonforce_scan()

        request = _wait_for(
            lambda: self._triage_requests()[0] if self._triage_requests() else None,
            timeout=10.0,
            description="Rust /internal/watchdog-triage request",
        )
        self._assert_triage_request_contract(request, scan)
        message = _wait_for(
            lambda: next(
                (
                    row
                    for row in self.messages()
                    if row.get("from_id") == "hubbot" and row.get("text") == "Watchdog alert"
                ),
                None,
            ),
            timeout=10.0,
            description="HubBot watchdog alert post",
        )
        self.assertEqual(message["room_id"], "direct:hubbot")
        self.assertFalse(mock.requests, "successful Rust watchdog triage fell back to the Bun LLM")

    def test_nonforce_scan_rust_http_500_fails_quiet_without_bun_fallback(self) -> None:
        self.rust.watchdog_status = 500
        self.rust.watchdog_payload = {"ok": False, "silent": True, "text": "", "error": "forced rust failure"}
        mock, baseline_count, _scan = self._trigger_nonforce_scan()

        _wait_for(
            lambda: self._triage_requests()[0] if self._triage_requests() else None,
            timeout=10.0,
            description="failed Rust /internal/watchdog-triage request",
        )
        time.sleep(0.75)

        self.assertEqual(len(self.messages()), baseline_count, self.messages())
        self.assertFalse(mock.requests, "HTTP 500 Rust watchdog triage fell back to the Bun LLM")

    def test_nonforce_scan_unreachable_rust_fails_quiet_without_bun_fallback(self) -> None:
        mock, task_id = self._prepare_nonforce_fixture()
        baseline_count = len(self.messages())
        self.rust.close()
        self._post_nonforce_scan(task_id)

        time.sleep(1.0)

        self.assertTrue(self.broker.poll() is None, "broker crashed after Rust watchdog triage became unreachable")
        self.assertEqual(len(self.messages()), baseline_count, self.messages())
        self.assertFalse(mock.requests, "unreachable Rust watchdog triage fell back to the Bun LLM")


class RustRoutineProxyTests(HubBotRustProxyTestCase):
    """End-to-end broker -> Rust `/internal/routine-run` proxy & fallback contracts."""

    def _create_routine(
        self,
        title: str = "아침 함대 점검",
        prompt: str = "봇 상태를 점검하고 보고해줘",
        *,
        allow_bot_outreach: bool = False,
    ) -> int:
        status, payload = self.request(
            "POST",
            "/api/hubbot/routines",
            {
                "title": title,
                "prompt": prompt,
                "schedule_kind": "daily",
                "time_of_day": "09:00",
                "notify_policy": "changes_only",
                "allow_bot_outreach": allow_bot_outreach,
            },
        )
        self.assertEqual(status, 201, payload)
        return int(payload["routine"]["id"])

    def _routine_reports(self) -> list[dict[str, Any]]:
        return [
            message
            for message in self.messages()
            if str(message.get("text") or "").startswith("⏰")
        ]

    def test_sync_and_async_routine_run_proxy_to_rust_without_bun_double_post(self) -> None:
        self.create_peer("Owner", "human")
        mock = MockLLMServer(responses=[_openai_text("bun should not run")])
        self.use_mock_llm(mock)
        routine_id = self._create_routine()

        # Sync manual run proxies to Rust /internal/routine-run.
        status, payload = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["run"]["status"], "ok")
        self.assertTrue(payload["run"]["notified"])
        self.assertEqual(payload["run"]["actions"], ["list_bot_schedules"])
        self.assertEqual(payload["run"]["summary"], "rust routine summary")

        rust_calls = self.rust.received("POST", "/internal/routine-run")
        self.assertEqual(len(rust_calls), 1, rust_calls)
        body = rust_calls[0]["body"]
        self.assertEqual(body["routine"]["id"], routine_id)
        self.assertEqual(body["trigger"], "manual")
        self.assertEqual(body["config"]["provider"], "openai-compat")
        self.assertEqual(body["config"]["base_url"], f"{mock.base_url}/v1")
        # Default routine timeout is 300_000ms, independent of HUBBOT_RUST_TIMEOUT_MS=3000.
        self.assertEqual(body["timeout_ms"], 300_000)
        self.assertEqual(mock.requests, [], "Rust-handled routine must not invoke Bun LLM")
        self.assertEqual(
            self._routine_reports(),
            [],
            "broker must not double-post when Rust owns the routine report",
        )

        # Async manual run returns 202 and completes through Rust without Bun fallback.
        self.rust.routine_payload = {
            "ok": True,
            "started": True,
            "posted": False,
            "status": "silent",
            "notified": False,
            "actions": ["list_tasks"],
            "summary": "아침 함대 점검 · 변경 사항 없음",
            "job_id": 102,
        }
        status, queued = self.request(
            "POST",
            f"/api/hubbot/routines/{routine_id}/run",
            {"async": True},
        )
        self.assertEqual(status, 202, queued)
        self.assertTrue(queued["queued"])
        self.assertEqual(queued["routine_id"], routine_id)

        _wait_for(
            lambda: len(self.rust.received("POST", "/internal/routine-run")) >= 2,
            timeout=10.0,
            description="async Rust /internal/routine-run call",
        )
        _wait_for(
            lambda: self.sqlite_one(
                "SELECT run_count, last_status FROM hubbot_routines WHERE id = ?",
                (routine_id,),
            )
            == (2, "silent"),
            timeout=10.0,
            description="async routine run recorded",
        )
        self.assertEqual(mock.requests, [], "async Rust routine must not invoke Bun LLM")

        # Invalid status & non-string actions from Rust are sanitized cleanly (Gate 1 Nit #4).
        self.rust.routine_payload = {
            "ok": True,
            "started": True,
            "posted": False,
            "status": "unknown_status",
            "notified": False,
            "actions": ["list_peers", 42, "", None],
            "summary": "sanitized payload",
        }
        status, sanitized = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(status, 200, sanitized)
        self.assertEqual(sanitized["run"]["status"], "error")
        self.assertEqual(sanitized["run"]["actions"], ["list_peers"])
        self.assertEqual(mock.requests, [])

    def test_pre_execution_rust_failures_record_error_without_ts_fallback(self) -> None:
        # 3A-2b final cutover: the TS engine is gone, so pre-execution Rust
        # failures (503/404/started=false/unreachable) must record an error run
        # exactly once — no bun retry, no LLM call, no routine report.
        self.create_peer("Owner", "human")
        mock = MockLLMServer()
        self.use_mock_llm(mock)
        routine_id = self._create_routine(title="폴백 점검")

        cases = [
            ("503", 503, {"ok": False, "error": "service_unavailable"}),
            ("404", 404, {"ok": False, "error": "not_found"}),
            (
                "started=false",
                200,
                {
                    "ok": False,
                    "started": False,
                    "posted": False,
                    "status": "error",
                    "notified": False,
                    "actions": [],
                    "summary": "LLM config unavailable",
                },
            ),
        ]
        for label, rust_status, rust_payload in cases:
            with self.subTest(case=label):
                self.rust.routine_status = rust_status
                self.rust.routine_payload = rust_payload
                status, payload = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload["run"]["status"], "error")
                self.assertFalse(payload["run"]["notified"])
                self.assertEqual(payload["run"]["actions"], ["rust_routine_unavailable_no_ts_fallback"])
                self.assertIn("TS 폴백 없음", payload["run"]["summary"])
        self.assertEqual(mock.requests, [], "no TS engine exists: the LLM must never be called")
        self.assertEqual(self._routine_reports(), [])

        # Case 4: Connection refused (Rust sidecar down) — same no-retry contract.
        self.rust.close()
        status, payload = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["run"]["status"], "error")
        self.assertFalse(payload["run"]["notified"])
        self.assertEqual(payload["run"]["actions"], ["rust_routine_unavailable_no_ts_fallback"])
        self.assertEqual(mock.requests, [])
        self.assertEqual(self._routine_reports(), [])
        row = self.sqlite_one(
            "SELECT run_count FROM hubbot_routines WHERE id = ?",
            (routine_id,),
        )
        self.assertEqual(row[0], 4)

    def test_post_start_error_and_unknown_5xx_never_fall_back_to_bun(self) -> None:
        self.create_peer("Owner", "human")
        mock = MockLLMServer(responses=[_openai_text("bun must not duplicate")])
        self.use_mock_llm(mock)
        routine_id = self._create_routine(title="중복 방지 점검")

        # Post-start error (started=true, ok=false) must record error without Bun retry.
        self.rust.routine_status = 200
        self.rust.routine_payload = {
            "ok": False,
            "started": True,
            "posted": False,
            "status": "error",
            "notified": False,
            "actions": ["send_message_to_bot:bot-1"],
            "summary": "LLM timeout after partial outreach",
            "job_id": 201,
        }
        status, post_start = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(status, 200, post_start)
        self.assertEqual(post_start["run"]["status"], "error")
        self.assertFalse(post_start["run"]["notified"])
        self.assertEqual(post_start["run"]["actions"], ["send_message_to_bot:bot-1"])
        self.assertIn("LLM timeout after partial outreach", post_start["run"]["summary"])
        self.assertEqual(mock.requests, [], "post-start Rust error must NOT fall back to Bun")
        self.assertEqual(self._routine_reports(), [])

        # Unknown 5xx (HTTP 500) must record Case 3 no-retry error without Bun fallback.
        self.rust.routine_status = 500
        self.rust.routine_payload = {"ok": False, "error": "unexpected panic"}
        status, server_err = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(status, 200, server_err)
        self.assertEqual(server_err["run"]["status"], "error")
        self.assertFalse(server_err["run"]["notified"])
        self.assertEqual(server_err["run"]["actions"], ["rust_routine_aborted_no_retry"])
        self.assertIn("중복 방지를 위해 재실행 생략", server_err["run"]["summary"])
        self.assertEqual(mock.requests, [], "unknown 5xx must NOT fall back to Bun")
        self.assertEqual(self._routine_reports(), [])

    def test_internal_claim_due_and_record_run_auth_mode_inflight_and_404(self) -> None:
        self.create_peer("Owner", "human")
        routine_id = self._create_routine(title="내부 스케줄 계약 점검")
        past = int(time.time() * 1000) - 60_000
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", (past, routine_id))

        # 1. Auth check: missing or wrong bearer token must be rejected with 401.
        for bad_token in (None, "wrong-token"):
            st_claim, _ = self.request(
                "POST",
                "/api/hubbot/internal/routines/claim-due",
                {"max_concurrency": 2},
                token=bad_token,
            )
            self.assertEqual(st_claim, 401)
            st_rec, _ = self.request(
                "POST",
                f"/api/hubbot/internal/routines/{routine_id}/record-run",
                {"trigger": "schedule", "status": "ok", "notified": False, "actions": [], "summary": ""},
                token=bad_token,
            )
            self.assertEqual(st_rec, 401)

        # 2. Non-autonomous mode (no LLM configured) returns empty without claiming or advancing next_run_at.
        st, non_auto = self.request(
            "POST",
            "/api/hubbot/internal/routines/claim-due",
            {"max_concurrency": 2},
        )
        self.assertEqual(st, 200, non_auto)
        self.assertTrue(non_auto["ok"])
        self.assertNotEqual(non_auto["mode"], "autonomous")
        self.assertEqual(non_auto["routines"], [])
        row_before = self.sqlite_one("SELECT next_run_at FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertEqual(row_before[0], past, "non-autonomous claim-due must not advance next_run_at")

        # 3. Autonomous mode claims due routine atomically, blocks concurrent manual /run with 409,
        #    and releases + persists history on record-run.
        mock = MockLLMServer(responses=[_openai_text("unused")])
        self.use_mock_llm(mock)
        st, claimed = self.request(
            "POST",
            "/api/hubbot/internal/routines/claim-due",
            {"max_concurrency": 2},
        )
        self.assertEqual(st, 200, claimed)
        self.assertTrue(claimed["ok"])
        self.assertEqual(claimed["mode"], "autonomous")
        self.assertEqual(len(claimed["routines"]), 1, claimed)
        self.assertEqual(claimed["routines"][0]["id"], routine_id)
        self.assertEqual(claimed["config"]["provider"], "openai-compat")

        row_claimed = self.sqlite_one("SELECT next_run_at FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertGreater(row_claimed[0], past, "claim-due must atomically advance next_run_at")

        # Second claim returns empty (no double claim).
        st2, second_claim = self.request(
            "POST",
            "/api/hubbot/internal/routines/claim-due",
            {"max_concurrency": 2},
        )
        self.assertEqual(st2, 200, second_claim)
        self.assertEqual(second_claim["routines"], [])

        # Concurrent manual /run (sync and async) must be rejected with 409 while claimed by Rust.
        st_sync, err_sync = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(st_sync, 409, err_sync)
        self.assertEqual(err_sync.get("error"), "already_running")
        st_async, err_async = self.request("POST", f"/api/hubbot/routines/{routine_id}/run", {"async": True})
        self.assertEqual(st_async, 409, err_async)
        self.assertEqual(err_async.get("error"), "already_running")

        # record-run persists run history and releases the in-flight lock.
        claim_token = str(claimed["claim_tokens"][str(routine_id)])
        self.assertTrue(claim_token, claimed)
        now_ms = int(time.time() * 1000)
        st_rec, saved = self.request(
            "POST",
            f"/api/hubbot/internal/routines/{routine_id}/record-run",
            {
                "trigger": "schedule",
                "status": "ok",
                "notified": True,
                "actions": ["list_missions", "diagnose_stuck_task"],
                "summary": "Rust 스케줄러 실행 완료",
                "started_at": now_ms - 500,
                "finished_at": now_ms,
                "claim_token": claim_token,
            },
        )
        self.assertEqual(st_rec, 200, saved)
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["run"]["status"], "ok")
        self.assertTrue(saved["run"]["notified"])
        self.assertEqual(saved["run"]["actions"], ["list_missions", "diagnose_stuck_task"])
        self.assertEqual(saved["routine"]["run_count"], 1)

        # In-flight lock released -> manual /run now succeeds (200 via Rust proxy).
        st_after, after_run = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(st_after, 200, after_run)
        self.assertEqual(after_run["routine"]["run_count"], 2)

        # Deleted / unknown routine ID returns clean 404 (never 500).
        st_404, body_404 = self.request(
            "POST",
            "/api/hubbot/internal/routines/999999/record-run",
            {"trigger": "schedule", "status": "ok", "notified": False, "actions": [], "summary": "missing"},
        )
        self.assertEqual(st_404, 404, body_404)
        self.assertFalse(body_404["ok"])
        self.assertEqual(body_404["error"], "not_found")


class RustRoutineClaimLeaseTests(HubBotRustProxyTestCase):
    """Regression tests for per-claim leases, renewal, and idempotent record-run."""

    env_overrides = {
        # Scale the 15-minute production lease down so the test can pass the
        # original expiry window in about a second while exercising the same logic.
        "HUBBOT_ROUTINE_INFLIGHT_LEASE_MS": "1500",
    }

    def _create_due_routine(self, title: str = "리스 안전 점검") -> int:
        status, payload = self.request(
            "POST",
            "/api/hubbot/routines",
            {
                "title": title,
                "prompt": "상태를 점검해줘",
                "schedule_kind": "daily",
                "time_of_day": "09:00",
                "notify_policy": "changes_only",
            },
        )
        self.assertEqual(status, 201, payload)
        routine_id = int(payload["routine"]["id"])
        past = int(time.time() * 1000) - 60_000
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", (past, routine_id))
        return routine_id

    def _claim_one(self, routine_id: int) -> str:
        status, claimed = self.request(
            "POST",
            "/api/hubbot/internal/routines/claim-due",
            {"max_concurrency": 1},
        )
        self.assertEqual(status, 200, claimed)
        self.assertEqual([row["id"] for row in claimed["routines"]], [routine_id], claimed)
        token = str(claimed.get("claim_tokens", {}).get(str(routine_id), ""))
        self.assertTrue(token, claimed)
        return token

    def _record(self, routine_id: int, token: str, summary: str = "완료") -> tuple[int, dict[str, Any]]:
        now_ms = int(time.time() * 1000)
        return self.request(
            "POST",
            f"/api/hubbot/internal/routines/{routine_id}/record-run",
            {
                "trigger": "schedule",
                "status": "ok",
                "notified": False,
                "actions": [],
                "summary": summary,
                "started_at": now_ms - 100,
                "finished_at": now_ms,
                "claim_token": token,
            },
        )

    def _raw_record_request(self, routine_id: int, raw_body: bytes) -> tuple[int, dict[str, Any]]:
        req = urllib.request.Request(
            f"{self.base}/api/hubbot/internal/routines/{routine_id}/record-run",
            data=raw_body,
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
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

    def test_lease_renewal_keeps_manual_run_409_past_original_expiry(self) -> None:
        self.create_peer("Owner", "human")
        mock = MockLLMServer(responses=[_openai_text("must not execute while lease renewed")])
        self.use_mock_llm(mock)
        routine_id = self._create_due_routine()
        token = self._claim_one(routine_id)

        time.sleep(0.5)
        st, heartbeat = self.request(
            "POST",
            "/api/hubbot/internal/routines/claim-due",
            {"max_concurrency": 0, "renew_claim_tokens": [token]},
        )
        self.assertEqual(st, 200, heartbeat)
        self.assertEqual(heartbeat["routines"], [])
        self.assertEqual(heartbeat["claim_tokens"], {})

        # The scaled original lease (1.5s from the first claim) has now elapsed,
        # but the renewal at +0.5s keeps the claim active for another slice.
        time.sleep(1.15)
        st_run, manual = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(st_run, 409, manual)
        self.assertEqual(manual.get("error"), "already_running")
        self.assertEqual(mock.requests, [])

        st_rec, saved = self._record(routine_id, token)
        self.assertEqual(st_rec, 200, saved)

    def test_record_run_claim_token_dedup_stale_retry_and_invalid_json(self) -> None:
        self.create_peer("Owner", "human")
        mock = MockLLMServer(responses=[_openai_text("unused")])
        self.use_mock_llm(mock)
        routine_id = self._create_due_routine()
        token1 = self._claim_one(routine_id)

        st1, first = self._record(routine_id, token1, "첫 번째 기록")
        self.assertEqual(st1, 200, first)
        self.assertTrue(first["ok"])
        self.assertNotIn("deduplicated", first)
        st2, duplicate = self._record(routine_id, token1, "중복 재시도")
        self.assertEqual(st2, 200, duplicate)
        self.assertTrue(duplicate["ok"])
        self.assertTrue(duplicate.get("deduplicated"), duplicate)
        row = self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertEqual(row[0], 1)
        count = self.sqlite_one("SELECT COUNT(*) FROM hubbot_routine_runs WHERE routine_id = ?", (routine_id,))
        self.assertEqual(count[0], 1)

        # Start a newer claimed run. A stale completion for token1 must not
        # release token2's lock or write another run row.
        past = int(time.time() * 1000) - 60_000
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", (past, routine_id))
        token2 = self._claim_one(routine_id)
        self.assertNotEqual(token1, token2)
        st_stale, stale = self._record(routine_id, token1, "늦게 도착한 stale 기록")
        self.assertEqual(st_stale, 409, stale)
        self.assertEqual(stale.get("error"), "stale_claim_token")
        st_manual, manual = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(st_manual, 409, manual)
        self.assertEqual(manual.get("error"), "already_running")

        # Malformed JSON is a clean 400 and also leaves the newer claim intact.
        st_bad, bad = self._raw_record_request(routine_id, b'{"claim_token":')
        self.assertEqual(st_bad, 400, bad)
        self.assertEqual(bad.get("error"), "invalid_json")
        st_manual2, manual2 = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(st_manual2, 409, manual2)

        st_final, final = self._record(routine_id, token2, "새 실행 기록")
        self.assertEqual(st_final, 200, final)
        row = self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertEqual(row[0], 2)
        count = self.sqlite_one("SELECT COUNT(*) FROM hubbot_routine_runs WHERE routine_id = ?", (routine_id,))
        self.assertEqual(count[0], 2)

    def test_blank_record_run_body_rejected_and_keeps_live_claim(self) -> None:
        self.create_peer("Owner", "human")
        mock = MockLLMServer(responses=[_openai_text("unused")])
        self.use_mock_llm(mock)
        routine_id = self._create_due_routine()
        token = self._claim_one(routine_id)

        for blank in (b"", b"   \n\t  "):
            st_blank, blank_body = self._raw_record_request(routine_id, blank)
            self.assertEqual(st_blank, 400, blank_body)
            self.assertEqual(blank_body.get("error"), "invalid_json")
            self.assertEqual(blank_body.get("message"), "Expected non-empty JSON object body.")

        row = self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertEqual(row[0], 0, "blank record-run must not write run history")
        count = self.sqlite_one("SELECT COUNT(*) FROM hubbot_routine_runs WHERE routine_id = ?", (routine_id,))
        self.assertEqual(count[0], 0)

        # Live claim survives blank-body attempts: manual /run is still blocked.
        st_manual, manual = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(st_manual, 409, manual)
        self.assertEqual(manual.get("error"), "already_running")

        st_rec, saved = self._record(routine_id, token)
        self.assertEqual(st_rec, 200, saved)

    def test_tokenless_record_run_rejected_and_keeps_live_claim(self) -> None:
        self.create_peer("Owner", "human")
        mock = MockLLMServer(responses=[_openai_text("unused")])
        self.use_mock_llm(mock)
        routine_id = self._create_due_routine()
        token = self._claim_one(routine_id)

        st_tokenless, tokenless = self._raw_record_request(routine_id, b'{"status": "ok"}')
        self.assertEqual(st_tokenless, 409, tokenless)
        self.assertEqual(tokenless.get("error"), "stale_claim_token")
        self.assertEqual(tokenless.get("message"), "Active claim token is required and must match.")

        row = self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertEqual(row[0], 0, "tokenless record-run must not write run history")
        count = self.sqlite_one("SELECT COUNT(*) FROM hubbot_routine_runs WHERE routine_id = ?", (routine_id,))
        self.assertEqual(count[0], 0)

        # Tokenless attempt must not release the live claim's lock.
        st_manual, manual = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
        self.assertEqual(st_manual, 409, manual)
        self.assertEqual(manual.get("error"), "already_running")

        st_rec, saved = self._record(routine_id, token)
        self.assertEqual(st_rec, 200, saved)
        row = self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertEqual(row[0], 1)

    def test_expired_manual_run_finally_does_not_release_newer_run_lock(self) -> None:
        self.create_peer("Owner", "human")
        mock = MockLLMServer(responses=[_openai_text("unused")])
        self.use_mock_llm(mock)
        routine_id = self._create_due_routine()

        a_in_flight = threading.Event()
        a_release = threading.Event()
        b_in_flight = threading.Event()
        b_release = threading.Event()
        self.rust.routine_run_gates = [
            (a_in_flight, a_release),
            (b_in_flight, b_release),
        ]
        gate_timeouts = self.rust.gate_timeouts

        try:
            st_a, queued_a = self.request("POST", f"/api/hubbot/routines/{routine_id}/run", {"async": True})
            self.assertEqual(st_a, 202, queued_a)
            self.assertTrue(a_in_flight.wait(timeout=10), "run A must reach the mock Rust server")

            queued_b: dict[str, Any] | None = None
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                st_b, queued_b = self.request("POST", f"/api/hubbot/routines/{routine_id}/run", {"async": True})
                if st_b == 202:
                    break
                self.assertEqual(st_b, 409, queued_b)
                self.assertEqual(queued_b.get("error"), "already_running")
                time.sleep(0.05)
            else:
                self.fail(f"run B was not admitted after run A's lease expired: {queued_b}")
            self.assertTrue(b_in_flight.wait(timeout=10), "run B must reach the mock Rust server")

            a_release.set()
            a_thread = self.rust.routine_run_threads[0]
            a_thread.join(timeout=10)
            self.assertFalse(a_thread.is_alive(), "run A mock response thread must finish")
            _wait_for(
                lambda: self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine_id,))[0] >= 1,
                timeout=10.0,
                description="run A recorded",
            )
            st_barrier, barrier = self.request("GET", "/api/hubbot/routines")
            self.assertEqual(st_barrier, 200, barrier)

            st_c, err_c = self.request("POST", f"/api/hubbot/routines/{routine_id}/run")
            self.assertEqual(st_c, 409, err_c)
            self.assertEqual(err_c.get("error"), "already_running")

            b_release.set()
            b_thread = self.rust.routine_run_threads[1]
            b_thread.join(timeout=10)
            self.assertFalse(b_thread.is_alive(), "run B mock response thread must finish")
            _wait_for(
                lambda: self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine_id,))[0] >= 2,
                timeout=10.0,
                description="run B recorded",
            )
            self.assertEqual(gate_timeouts, [])
            self.assertEqual(len(self.rust.received("POST", "/internal/routine-run")), 2)
            final_row = self.sqlite_one(
                "SELECT run_count, last_status FROM hubbot_routines WHERE id = ?",
                (routine_id,),
            )
            self.assertEqual(final_row, (2, "ok"))
        finally:
            a_release.set()
            b_release.set()


class RustSchedulerYieldTests(HubBotRustProxyTestCase):
    """Verify Bun timer yields when HUBBOT_RUNTIME=rust has a fresh Rust claim-due heartbeat."""

    env_overrides = {
        "HUBBOT_ROUTINE_INTERVAL_MS": "250",
        "HUBBOT_RUST_SCHEDULER": "1",
    }

    def test_bun_scheduler_yields_while_rust_heartbeat_is_fresh_zero_double_fire(self) -> None:
        self.create_peer("Owner", "human")
        mock = MockLLMServer(responses=[_openai_text("bun timer must yield")])
        self.use_mock_llm(mock)

        # Refresh Rust scheduler heartbeat in autonomous mode.
        st, hb = self.request("POST", "/api/hubbot/internal/routines/claim-due", {"max_concurrency": 2})
        self.assertEqual(st, 200, hb)
        self.assertEqual(hb["mode"], "autonomous")

        # Create a due routine and wait across several 250ms Bun ticks.
        st_create, created = self.request(
            "POST",
            "/api/hubbot/routines",
            {
                "title": "무중복 스케줄 루틴",
                "prompt": "점검해줘",
                "schedule_kind": "interval",
                "interval_minutes": 10,
                "notify_policy": "changes_only",
            },
        )
        self.assertEqual(st_create, 201, created)
        routine_id = int(created["routine"]["id"])
        past = int(time.time() * 1000) - 60_000
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ? WHERE id = ?", (past, routine_id))

        time.sleep(1.2)
        # Bun timer MUST have yielded -> zero runs, zero Bun LLM calls, zero /internal/routine-run calls.
        row = self.sqlite_one("SELECT run_count, next_run_at FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertEqual(row[0], 0, "Bun timer must yield while Rust scheduler heartbeat is fresh")
        self.assertEqual(row[1], past, "Bun timer must not claim due routine while Rust owns scheduler")
        self.assertEqual(mock.requests, [])
        self.assertEqual(self.rust.received("POST", "/internal/routine-run"), [])

        # Rust scheduler claims the due routine once and records it cleanly (zero double-fire).
        st_claim, claimed = self.request("POST", "/api/hubbot/internal/routines/claim-due", {"max_concurrency": 2})
        self.assertEqual(st_claim, 200, claimed)
        self.assertEqual([r["id"] for r in claimed["routines"]], [routine_id])

        now_ms = int(time.time() * 1000)
        st_rec, saved = self.request(
            "POST",
            f"/api/hubbot/internal/routines/{routine_id}/record-run",
            {
                "trigger": "schedule",
                "status": "silent",
                "notified": False,
                "actions": [],
                "summary": "변경 사항 없음",
                "started_at": now_ms - 100,
                "finished_at": now_ms,
                "claim_token": str(claimed["claim_tokens"][str(routine_id)]),
            },
        )
        self.assertEqual(st_rec, 200, saved)
        time.sleep(0.8)
        row_after = self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine_id,))
        self.assertEqual(row_after[0], 1, "routine must execute exactly once with zero double-fire")
        self.assertEqual(mock.requests, [])


if __name__ == "__main__":
    unittest.main()
