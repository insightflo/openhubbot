"""Offline end-to-end tests for HubBot proactive ops (Track H1).

Covers the needs-you briefing, deterministic stall watchdog, shared decision
memory CRUD + auto-injection, conductor missions and the additive snapshot
contract. Everything runs against a real local broker subprocess plus the real
``peers-hubbot`` Rust sidecar (Rust-only HubBot runtime); no external network
access is used and the background watchdog timer is disabled.

The sidecar binary is resolved from ``PEERS_HUBBOT_BIN`` or
``services/hubbot-rust/target/{release,debug}/peers-hubbot``. When it is
missing the real-sidecar harness skips gracefully unless
``PEERS_RSI_REQUIRE_BIN=1`` (CI safety) is set, in which case it fails loudly.
Test classes that drive their own sidecar endpoint via ``HUBBOT_RUST_URL`` in
``env_overrides`` (mock sidecars) are exempt from both.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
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
OPS_PATH = REPO_ROOT / "hubbot_ops.ts"
TOKEN = "test-hubbot-ops-token"

# The broker idempotently auto-seeds the public default operating guidelines once
# at startup (`hub_settings.hubbot_default_guidelines_seeded_v5`).
# v5 = 16 portable Rust/TS rules + cross-room read scope + service-style
# intake/checkpoint rule. Legacy rows on upgraded hubs are never mutated.
SEEDED_DEFAULT_GUIDELINE_COUNT = 18

MOCK_CLI_STATUS_JSON = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
    }
)


def _executable(path: Path) -> Path | None:
    return path if path.is_file() and os.access(path, os.X_OK) else None


def _resolve_hubbot_bin() -> Path | None:
    """Resolve the real peers-hubbot sidecar binary (env override first)."""
    configured = os.environ.get("PEERS_HUBBOT_BIN")
    if configured:
        resolved = _executable(Path(configured).expanduser())
        if resolved is not None:
            return resolved
    for candidate in (
        REPO_ROOT / "services/hubbot-rust/target/release/peers-hubbot",
        REPO_ROOT / "services/hubbot-rust/target/debug/peers-hubbot",
    ):
        resolved = _executable(candidate)
        if resolved is not None:
            return resolved
    return None


HUBBOT_BIN = _resolve_hubbot_bin()
PEERS_RSI_REQUIRE_BIN = os.environ.get("PEERS_RSI_REQUIRE_BIN") == "1"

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


def _run_bun_script(script: str, *, timeout: float = 60.0) -> dict[str, Any]:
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
    """One assistant turn emitting MULTIPLE parallel tool calls."""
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

    def __init__(self, responses: list[dict[str, Any]] | None = None) -> None:
        self.responses = list(responses or [])
        self.requests: list[dict[str, Any]] = []
        self.receipt_times: list[float] = []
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
                    outer.receipt_times.append(time.monotonic())
                    payload = outer.responses.pop(0) if outer.responses else _openai_text("확인했습니다.")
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


class HubBotOpsTestCase(unittest.TestCase):
    env_overrides: dict[str, str] = {}

    def setUp(self) -> None:
        # Rust-only HubBot runtime: turns need the real peers-hubbot sidecar.
        # Skip (or fail loudly with PEERS_RSI_REQUIRE_BIN=1) BEFORE allocating
        # any resources, because tearDown never runs after a setUp skip. Test
        # classes that point HUBBOT_RUST_URL at their own sidecar (mock) are
        # exempt and keep running without the binary.
        self._skip_if_hubbot_bin_missing()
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
            }
        )
        for key in (
            "HUBBOT_PROVIDER",
            "HUBBOT_AUTH_TYPE",
            "HUBBOT_MODEL",
            "HUBBOT_BASE_URL",
            "HUBBOT_API_KEY",
            "HUBBOT_TIMEZONE",
            "HUBBOT_RUNTIME",
            "HUBBOT_RUST_URL",
            "HUBBOT_RUST_TIMEOUT_MS",
            "HUBBOT_RUST_SCHEDULER",
            "HUBBOT_RUST_ROUTINE_TIMEOUT_MS",
        ):
            self.env.pop(key, None)
        self.env.update(self.env_overrides)
        # Deterministic single-turn behavior for every legacy test: no rapid
        # bubble coalescing delay (see RapidMessageCoalescingTests for the
        # real 700ms production default and the explicit 400ms variant).
        coalesce_env = getattr(self, "hubbot_input_coalesce_env", "0")
        if coalesce_env is None:
            self.env.pop("HUBBOT_INPUT_COALESCE_MS", None)
        else:
            self.env["HUBBOT_INPUT_COALESCE_MS"] = str(coalesce_env)
        self.mock_servers: list[MockLLMServer] = []
        self.rust_sidecar: subprocess.Popen | None = None
        self.rust_port: int | None = None
        if HUBBOT_BIN is not None and not self.env.get("HUBBOT_RUST_URL"):
            # Spawn the real Rust sidecar for the Rust-only runtime. Classes
            # that set HUBBOT_RUST_URL themselves (mock sidecars) keep theirs.
            # Kept until the sidecar starts. Otherwise any connection made while the
            # broker starts may be given this port, and the sidecar cannot listen.
            self.rust_port_hold = socket.socket()
            self.addCleanup(self.rust_port_hold.close)
            self.rust_port_hold.bind(("127.0.0.1", 0))
            self.rust_port = int(self.rust_port_hold.getsockname()[1])
            self.env["HUBBOT_RUST_URL"] = f"http://127.0.0.1:{self.rust_port}"
            self.env.setdefault("HUBBOT_RUST_TIMEOUT_MS", "30000")
        try:
            self._start_broker()
            self._start_rust_sidecar()
        except Exception:
            self._stop_rust_sidecar()
            self._stop_broker()
            raise

    def _skip_if_hubbot_bin_missing(self) -> None:
        if self.env_overrides.get("HUBBOT_RUST_URL"):
            return  # this class drives its own (mock) sidecar endpoint
        if HUBBOT_BIN is not None:
            return
        if PEERS_RSI_REQUIRE_BIN:
            self.fail(
                "PEERS_RSI_REQUIRE_BIN=1 but the peers-hubbot binary is missing: "
                "build services/hubbot-rust or set PEERS_HUBBOT_BIN"
            )
        self.skipTest(
            "peers-hubbot binary not built: set PEERS_HUBBOT_BIN or build "
            "services/hubbot-rust (Rust-only HubBot runtime)"
        )

    def _start_broker(self) -> None:
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(self._health_ok, timeout=10.0, description="broker health")

    def _start_rust_sidecar(self) -> None:
        if self.rust_port is None or HUBBOT_BIN is None:
            return
        rust_env = os.environ.copy()
        for key in list(rust_env):
            if key.startswith("HUBBOT_"):
                rust_env.pop(key, None)
        rust_env.update(
            {
                "HUBBOT_BIND_ADDR": f"127.0.0.1:{self.rust_port}",
                "HUBBOT_BROKER_URL": self.base,
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_DB_PATH": str(self.root / "hubbot-rust.db"),
                "HUBBOT_MAX_CONCURRENT_JOBS": "3",
            }
        )
        self.rust_port_hold.close()
        self.rust_sidecar = subprocess.Popen(
            [str(HUBBOT_BIN)],
            cwd=REPO_ROOT,
            env=rust_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(self._rust_sidecar_healthy, timeout=15.0, description="peers-hubbot sidecar health")

    def _rust_sidecar_healthy(self) -> bool:
        if self.rust_sidecar is None or self.rust_sidecar.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.rust_port}/health", timeout=0.5
            ) as resp:
                if resp.status != 200:
                    return False
                payload = json.loads(resp.read().decode("utf-8") or "{}")
                return payload.get("ok") is True
        except Exception:
            return False

    def tearDown(self) -> None:
        self._stop_broker()
        self._stop_rust_sidecar()
        for server in self.mock_servers:
            server.close()
        self.tmp.cleanup()

    def _stop_broker(self) -> None:
        if getattr(self, "broker", None) is not None and self.broker.poll() is None:
            self.broker.terminate()
            try:
                self.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait(timeout=2)

    def _stop_rust_sidecar(self) -> None:
        process = getattr(self, "rust_sidecar", None)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        self.rust_sidecar = None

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
            with urllib.request.urlopen(req, timeout=10) as resp:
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

    # -- OpenBot host + child agent fixtures -------------------------------
    # A server·host runtime (`kind: "openbot-host"`) with two child agent bots
    # whose aliases are raw `*-agent-<uuid>` codes and whose real names live in
    # `host_agents` (exactly how a real deployment looks).
    HOST_AGENTS = [{"id": "e7d1e4c4", "name": "헌터"}, {"id": "b2c3d4e5", "name": "비서"}]

    def register_host(self, alias: str = "OpenBot-Mac", agents: list[dict[str, Any]] | None = None) -> str:
        status, payload = self.request(
            "POST",
            "/register",
            {
                "pid": os.getpid(),
                "parent_pid": 1,
                "logical_name": alias,
                "cwd": f"/host/{alias}",
                "git_root": None,
                "tty": None,
                "summary": "OpenBot host runtime",
                "kind": "openbot-host",
                "agents": self.HOST_AGENTS if agents is None else agents,
            },
        )
        self.assertEqual(status, 200, payload)
        return str(payload["id"])

    def create_host_agent(self, host_id: str, agent_id: str, host_alias: str = "OpenBot-Mac") -> str:
        status, payload = self.request(
            "POST",
            "/api/peers",
            {
                "alias": f"{host_alias}-agent-{agent_id}",
                "kind": "openbot",
                "host_id": host_id,
                "agent_id": agent_id,
                "summary": f"managed openbot agent {agent_id}",
            },
        )
        self.assertEqual(status, 201, payload)
        return str(payload["id"])

    def host_fleet(self, host_alias: str = "OpenBot-Mac") -> dict[str, str]:
        """Host runtime + its two child agent bots (헌터 online, 비서 online)."""
        host_id = self.register_host(host_alias)
        hunter = self.create_host_agent(host_id, "e7d1e4c4", host_alias)
        assistant = self.create_host_agent(host_id, "b2c3d4e5", host_alias)
        return {"host": host_id, "hunter": hunter, "assistant": assistant}

    def peer_label(self, peer_id: str) -> str:
        for peer in self.request("GET", "/api/peers")[1]["peers"]:
            if peer["id"] == peer_id:
                return str(peer.get("display_name") or peer.get("alias") or peer_id)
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

    def sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return list(conn.execute(sql, params).fetchall())
        finally:
            conn.close()

    def snapshot(self) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200, payload)
        return payload

    def memories(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        query = "?active_only=1" if active_only else ""
        status, payload = self.request("GET", f"/api/hubbot/memories{query}")
        self.assertEqual(status, 200, payload)
        return list(payload.get("memories") or [])

    def user_memories(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        """Operator-created memories only (startup auto-seeded defaults filtered out)."""
        return [m for m in self.memories(active_only=active_only) if m.get("source_bot") != "hubbot-default"]

    def messages(self, room_id: str = "direct:hubbot") -> list[dict[str, Any]]:
        status, payload = self.request("GET", f"/api/messages?room_id={urllib.parse.quote(room_id)}&limit=200")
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

    def wait_hub_reply(self, user_message_id: int, timeout: float = 10.0) -> dict[str, Any]:
        def find() -> dict[str, Any] | None:
            for message in self.messages():
                if message.get("from_id") == "hubbot" and message.get("reply_to_id") == user_message_id:
                    return message
            return None

        return _wait_for(find, timeout=timeout, description=f"HubBot reply to message {user_message_id}")

    def ask_hubbot(self, human_id: str, text: str, timeout: float = 10.0) -> dict[str, Any]:
        message_id = self.send_to_hubbot(human_id, text)
        return self.wait_hub_reply(message_id, timeout=timeout)

    def put_config(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self.request("PUT", "/api/hubbot/config", payload)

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

    def scan(self, body: dict[str, Any] | None = None) -> dict[str, Any]:
        status, payload = self.request("POST", "/api/hubbot/watchdog/scan", body or {})
        self.assertEqual(status, 200, payload)
        return payload


class SnapshotAndConfigTests(HubBotOpsTestCase):
    def test_snapshot_carries_all_27_fields_and_ops_counts(self) -> None:
        snap = self.snapshot()
        hubbot = snap["hubbot"]
        self.assertEqual(set(hubbot.keys()), SNAPSHOT_HUBBOT_KEYS)
        self.assertEqual(len(hubbot.keys()), 27)
        self.assertTrue(hubbot["proactive_watchdog"])
        self.assertEqual(hubbot["stall_threshold_minutes"], 15)
        self.assertEqual(hubbot["needs_you_count"], 0)
        self.assertEqual(hubbot["active_memories_count"], SEEDED_DEFAULT_GUIDELINE_COUNT)
        self.assertEqual(hubbot["running_missions_count"], 0)
        # Existing contracts stay untouched.
        self.assertEqual(snap["peers"], [])
        self.assertEqual(snap["stats"]["peers_online"], 0)
        self.assertEqual(snap["stats"]["messages_total"], 0)

        human = self.create_peer("Owner", "human")
        bot = self.create_peer("OpsBot")
        self.create_memory("배포 규칙", "금요일 18시 이후 배포하지 않는다")
        self.create_task("진행 업무", [bot], status="in_progress", dispatch=False)
        self.sqlite_exec("UPDATE peers SET backend_status = 'degraded' WHERE id = ?", (bot,))
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": bot, "title": "배포 승인", "summary": "확인 부탁드립니다"},
        )
        self.assertEqual(status, 201, payload)
        self.create_task("멈춘 업무", [bot], status="in_progress", dispatch=False)
        self.sqlite_exec("UPDATE tasks SET updated_at = '2020-01-01T00:00:00.000Z' WHERE title = '멈춘 업무'")

        snap = self.snapshot()
        hubbot = snap["hubbot"]
        self.assertEqual(hubbot["active_memories_count"], SEEDED_DEFAULT_GUIDELINE_COUNT + 1)
        self.assertGreaterEqual(hubbot["needs_you_count"], 2)
        self.assertIsNotNone(human)

    def test_config_round_trip_and_clamp(self) -> None:
        status, payload = self.put_config({"proactive_watchdog": False, "stall_threshold_minutes": 60})
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["config"]["proactive_watchdog"])
        self.assertEqual(payload["config"]["stall_threshold_minutes"], 60)

        status, payload = self.put_config({"stall_threshold_minutes": 500})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["stall_threshold_minutes"], 240)
        status, payload = self.put_config({"stall_threshold_minutes": 1})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["stall_threshold_minutes"], 5)

        snap = self.snapshot()
        self.assertFalse(snap["hubbot"]["proactive_watchdog"])
        self.assertEqual(snap["hubbot"]["stall_threshold_minutes"], 5)

    def test_dockerfile_copies_hubbot_ops_module(self) -> None:
        lines = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
        self.assertIn("hubbot_ops.ts", lines[4])


class UserTimezoneConfigTests(HubBotOpsTestCase):
    def test_user_timezone_persists_and_resolves(self) -> None:
        # Default: unconfigured (auto).
        status, payload = self.request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"].get("user_timezone", ""), "")

        # A valid IANA timezone persists and updates resolved_timezone.
        status, payload = self.put_config({"user_timezone": "America/New_York"})
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["user_timezone"], "America/New_York")
        self.assertEqual(config["resolved_timezone"], "America/New_York")

        # The internal context carries the resolved current_time for the engine.
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        current_time = context.get("current_time") or {}
        self.assertEqual(current_time.get("timezone"), "America/New_York")
        self.assertTrue(str(current_time.get("formatted", "")).strip())
        self.assertEqual((context.get("config") or {}).get("user_timezone"), "America/New_York")

        # An invalid non-empty timezone is rejected with 400.
        status, bad = self.put_config({"user_timezone": "Mars/Olympus"})
        self.assertEqual(status, 400, bad)
        self.assertEqual(bad.get("error"), "invalid_timezone")

        # Empty string resets to auto.
        status, payload = self.put_config({"user_timezone": ""})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["user_timezone"], "")


class BriefingTests(HubBotOpsTestCase):
    def _fixture(self) -> dict[str, str]:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("StallBot")
        self.create_task("멈춘 업무", [bot], status="in_progress", dispatch=False)
        self.sqlite_exec("UPDATE tasks SET updated_at = '2020-01-01T00:00:00.000Z' WHERE id = 1")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = 'upstream 503' WHERE id = ?",
            (bot,),
        )
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": bot, "title": "릴리스 승인", "summary": "확인 필요"},
        )
        self.assertEqual(status, 201, payload)
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": bot, "room_id": f"direct:{bot}", "text": "상태 알려줘"},
        )
        self.assertEqual(status, 201, payload)
        message_id = int(payload["id"])
        self.sqlite_exec(
            "UPDATE messages SET delivered = 1, from_kind = 'peer', sent_at = '2020-01-01T00:00:00.000Z' WHERE id = ?",
            (message_id,),
        )
        return {"human": human, "bot": bot}

    def test_briefing_reports_every_needs_you_signal(self) -> None:
        ids = self._fixture()
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        briefing = payload["briefing"]
        self.assertTrue(briefing["summary"].startswith("지금 확인 필요"))
        self.assertGreaterEqual(briefing["needs_you_count"], 4)

        self.assertEqual(len(briefing["pending_approvals"]), 1)
        approval = briefing["pending_approvals"][0]
        self.assertEqual(approval["peer_id"], ids["bot"])
        self.assertEqual(approval["title"], "릴리스 승인")

        self.assertEqual(len(briefing["stalled_tasks"]), 1)
        stalled = briefing["stalled_tasks"][0]
        self.assertEqual(stalled["title"], "멈춘 업무")
        self.assertEqual(stalled["assignees"], [ids["bot"]])
        self.assertGreaterEqual(stalled["idle_minutes"], 15)
        self.assertEqual(stalled["room_id"], "task:1")

        self.assertEqual(len(briefing["degraded_bots"]), 1)
        self.assertEqual(briefing["degraded_bots"][0]["backend_error"], "upstream 503")

        self.assertEqual(len(briefing["unanswered_rooms"]), 1)
        unanswered = briefing["unanswered_rooms"][0]
        self.assertEqual(unanswered["peer_id"], ids["bot"])
        self.assertEqual(unanswered["count"], 1)
        self.assertEqual(unanswered["room_id"], f"direct:{ids['bot']}")

        self.assertEqual(briefing["idle_bots"], [])

    def test_briefing_respects_stall_threshold_config(self) -> None:
        bot = self.create_peer("ThresholdBot")
        self.create_task("최근 업무", [bot], status="in_progress", dispatch=False)
        stale = (datetime.now(timezone.utc) - timedelta(minutes=60)).isoformat().replace("+00:00", "Z")
        self.sqlite_exec("UPDATE tasks SET updated_at = ? WHERE id = 1", (stale,))
        self.put_config({"stall_threshold_minutes": 240})
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["briefing"]["stalled_tasks"], [])
        self.put_config({"stall_threshold_minutes": 5})
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["briefing"]["stalled_tasks"]), 1)

    def test_empty_hub_briefing_is_quiet(self) -> None:
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        briefing = payload["briefing"]
        self.assertEqual(briefing["needs_you_count"], 0)
        self.assertEqual(briefing["pending_approvals"], [])
        self.assertEqual(briefing["stalled_tasks"], [])
        self.assertEqual(briefing["degraded_bots"], [])
        self.assertEqual(briefing["unanswered_rooms"], [])
        scan = self.scan()
        self.assertFalse(scan["posted"])
        self.assertEqual(scan["new_alerts_count"], 0)
        self.assertIsNone(scan["message"])
        self.assertEqual(self.messages(), [])


class WatchdogScanTests(HubBotOpsTestCase):
    def _degraded_hub(self) -> dict[str, str]:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("BrokenBot")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = 'socket hang up' WHERE id = ?",
            (bot,),
        )
        return {"human": human, "bot": bot}

    def test_scan_posts_once_then_cooldown_suppresses_duplicates(self) -> None:
        self._degraded_hub()
        first = self.scan()
        self.assertTrue(first["posted"])
        self.assertEqual(first["new_alerts_count"], 1)
        self.assertIsNotNone(first["message"])
        self.assertEqual(first["message"]["from_id"], "hubbot")
        self.assertIn("[선택지]", first["message"]["text"])
        self.assertIn("끊긴 봇 복구", first["message"]["text"])
        self.assertEqual(len(self.messages()), 1)

        second = self.scan()
        self.assertFalse(second["posted"])
        self.assertEqual(second["new_alerts_count"], 0)
        self.assertIsNone(second["message"])
        self.assertEqual(len(self.messages()), 1)

        forced = self.scan({"force": True})
        self.assertTrue(forced["posted"])
        self.assertGreaterEqual(forced["new_alerts_count"], 1)
        self.assertEqual(len(self.messages()), 2)

    def test_scan_without_post_never_writes_chat(self) -> None:
        self._degraded_hub()
        result = self.scan({"post_to_chat": False})
        self.assertFalse(result["posted"])
        self.assertEqual(result["new_alerts_count"], 1)
        self.assertIsNone(result["message"])
        self.assertEqual(self.messages(), [])

    def test_disabled_watchdog_stays_silent_until_forced(self) -> None:
        self._degraded_hub()
        self.put_config({"proactive_watchdog": False})
        result = self.scan()
        self.assertFalse(result["posted"])
        self.assertEqual(result["new_alerts_count"], 1)
        self.assertEqual(self.messages(), [])
        forced = self.scan({"force": True})
        self.assertTrue(forced["posted"])
        self.assertEqual(len(self.messages()), 1)

    def test_scan_uses_stalled_task_and_approval_signals(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("SlowBot")
        self.create_task("멈춘 업무", [bot], status="in_progress", dispatch=False)
        self.sqlite_exec("UPDATE tasks SET updated_at = '2020-01-01T00:00:00.000Z' WHERE id = 1")
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": bot, "title": "검토 승인", "summary": "확인"},
        )
        self.assertEqual(status, 201, payload)
        result = self.scan()
        self.assertTrue(result["posted"])
        self.assertEqual(result["new_alerts_count"], 2)
        text = result["message"]["text"]
        self.assertIn("멈춤 의심", text)
        self.assertIn("승인 대기", text)
        snap = self.snapshot()
        self.assertGreaterEqual(snap["hubbot"]["needs_you_count"], 2)
        self.assertIsNotNone(human)


class SharedMemoryTests(HubBotOpsTestCase):
    def test_memory_crud_both_prefixes_and_parity_401(self) -> None:
        memory = self.create_memory("배포 규칙", "금요일 18시 이후 배포 금지", tags=["deploy"], source_bot="hubbot")
        self.assertEqual(memory["title"], "배포 규칙")
        self.assertEqual(memory["tags"], ["deploy"])
        self.assertTrue(memory["active"])

        status, payload = self.request("GET", "/api/hubbot/memories")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT + 1)
        self.assertEqual(len(self.user_memories()), 1)

        status, payload = self.request("GET", "/hubbot/memories")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["memories"][0]["id"], memory["id"])

        status, payload = self.request("PATCH", f"/api/hubbot/memories/{memory['id']}", {"active": False})
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["memory"]["active"])
        status, payload = self.request("GET", "/api/hubbot/memories?active_only=1")
        self.assertEqual(status, 200, payload)
        self.assertEqual(self.user_memories(active_only=True), [])
        self.assertEqual(len(payload["memories"]), SEEDED_DEFAULT_GUIDELINE_COUNT)

        status, payload = self.request("DELETE", f"/hubbot/memories/{memory['id']}")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload, {"ok": True, "deleted": True, "id": memory["id"]})
        status, payload = self.request("DELETE", f"/api/hubbot/memories/{memory['id']}")
        self.assertEqual(status, 404, payload)

        status, payload = self.request("POST", "/api/hubbot/memories", {"title": "", "rule": "x"})
        self.assertEqual(status, 400, payload)
        status, payload = self.request("POST", "/api/hubbot/memories", {"title": "t", "rule": "x" * 1001})
        self.assertEqual(status, 400, payload)

        for method, path in (
            ("GET", "/hubbot/memories"),
            ("GET", "/hubbot/briefing"),
            ("POST", "/hubbot/watchdog/scan"),
            ("GET", "/hubbot/missions"),
            ("POST", "/hubbot/missions/1/launch"),
            ("PATCH", "/hubbot/memories/1"),
            ("DELETE", "/hubbot/memories/1"),
        ):
            with self.subTest(path=path, method=method):
                status, payload = self.request(method, path, {} if method in ("POST", "PATCH") else None, token=None)
                self.assertEqual(status, 401, payload)
                self.assertEqual(payload.get("error"), "unauthorized")

    def test_dossier_memories_remain_available_outside_rule_injection(self) -> None:
        dossier = self.create_memory("Hackathon dossier", "Hackathon venue and schedule facts", kind="dossier")
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        self.assertIn(dossier["id"], {row["id"] for row in context["dossiers"]})
        status, search = self.request("GET", "/api/hubbot/memories/search?kind=dossier&q=Hackathon")
        self.assertEqual(status, 200, search)
        self.assertIn(dossier["id"], {row["id"] for row in search["memories"]})
class MissionTests(HubBotOpsTestCase):
    def _mission_fixture(self) -> dict[str, Any]:
        human = self.create_peer("Owner", "human")
        first = self.create_peer("MissionBotA")
        second = self.create_peer("MissionBotB")
        memory = self.create_memory("검증 규칙", "변경 후에는 반드시 테스트를 실행한다")
        return {"human": human, "bots": [first, second], "memory": memory}

    def _create_mission(self, goal: str, **extra: Any) -> dict[str, Any]:
        status, payload = self.request("POST", "/api/hubbot/missions", {"goal": goal, **extra})
        self.assertEqual(status, 201, payload)
        return payload["mission"]

    def test_auto_plan_assigns_round_robin_bots(self) -> None:
        ids = self._mission_fixture()
        mission = self._create_mission("결제 화면 개선, 알림 문구 정리")
        self.assertEqual(mission["status"], "draft")
        self.assertEqual(len(mission["steps"]), 2)
        self.assertEqual(mission["steps"][0]["assignee_id"], ids["bots"][0])
        self.assertEqual(mission["steps"][1]["assignee_id"], ids["bots"][1])
        self.assertEqual(mission["progress"]["pending"], 2)
        self.assertTrue(all(step["task_id"] is None for step in mission["steps"]))

        status, payload = self.request("GET", "/hubbot/missions")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["missions"][0]["id"], mission["id"])

    def test_mission_launch_creates_real_tasks_and_completes(self) -> None:
        ids = self._mission_fixture()
        mission = self._create_mission("결제 화면 개선, 알림 문구 정리")
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 200, payload)
        launched = payload["mission"]
        self.assertEqual(launched["status"], "running")
        self.assertEqual(launched["progress"]["in_progress"], 2)
        for step in launched["steps"]:
            self.assertIsNotNone(step["task_id"])
            self.assertEqual(step["room_id"], f"task:{step['task_id']}")

        snap = self.snapshot()
        self.assertEqual(snap["hubbot"]["running_missions_count"], 1)
        self.assertEqual(snap["hubbot"]["active_memories_count"], SEEDED_DEFAULT_GUIDELINE_COUNT + 1)
        task_ids = [step["task_id"] for step in launched["steps"]]
        tasks = {task["id"]: task for task in snap["tasks"]}
        rooms = {room["id"]: room for room in snap["rooms"]}
        for task_id in task_ids:
            self.assertIn(task_id, tasks)
            self.assertEqual(tasks[task_id]["status"], "in_progress")
            self.assertIn("[공유 운영 규칙]", tasks[task_id]["description"])
            self.assertIn(ids["memory"]["rule"], tasks[task_id]["description"])
            self.assertIn(f"task:{task_id}", rooms)

        for task_id in task_ids:
            status, payload = self.request("PATCH", f"/api/tasks/{task_id}", {"status": "done"})
            self.assertEqual(status, 200, payload)

        status, payload = self.request("GET", "/api/hubbot/missions")
        self.assertEqual(status, 200, payload)
        final = payload["missions"][0]
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["progress"]["done"], 2)
        self.assertIn("미션 완료", final["summary"])
        snap = self.snapshot()
        self.assertEqual(snap["hubbot"]["running_missions_count"], 0)
        reports = [message for message in self.messages() if "미션 완료" in message["text"]]
        self.assertEqual(len(reports), 1)
        self.assertIn("MissionBotA", reports[0]["text"])
        self.assertIn("MissionBotB", reports[0]["text"])
        self.assertIn("요약: 2/2 단계 완료", reports[0]["text"])
        self.assertIn("[선택지]", reports[0]["text"])

    def test_mission_cancel_marks_pending_steps(self) -> None:
        self._mission_fixture()
        mission = self._create_mission("문서 정리, 링크 점검")
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/cancel", {})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["mission"]["status"], "cancelled")
        self.assertTrue(all(step["status"] == "cancelled" for step in payload["mission"]["steps"]))
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 400, payload)
MISSION_DAG_DIRECT_HARNESS_SCRIPT = r"""
import { Database } from "bun:sqlite";
import { HubBotOps, ensureHubBotOpsSchema } from __OPS_PATH__;

function peer(id) {
  return {
    id,
    alias: id,
    name: id,
    display_name: id,
    kind: "peer",
    role: "bot",
    status: "online",
    activity: "idle",
    active_tasks: 0,
    unanswered_count: 0,
    is_host_container: false,
  };
}

const peers = [peer("bot-a"), peer("bot-b"), peer("bot-c")];

function makeEnv(options = {}) {
  const db = new Database(":memory:");
  ensureHubBotOpsSchema(db);
  const created = [];
  const posts = [];
  let flushCount = 0;
  let broadcastCount = 0;
  let createCount = 0;
  const host = {
    listPeers: () => peers,
    listTasks: () => [],
    listPendingApprovals: () => [],
    listUnansweredRooms: () => [],
    postToHubChat: (text, opts) => {
      posts.push(text);
      const row = { id: posts.length, from_id: "hubbot", text, created_at: new Date().toISOString() };
      if (opts?.deferNotifications === true) {
        return { ...row, flushNotifications: () => { flushCount += 1; } };
      }
      return row;
    },
    broadcastSnapshot: () => {
      broadcastCount += 1;
      if (options.throwBroadcast) throw new Error("snapshot boom");
    },
    getWatchdogConfig: () => ({
      proactive_watchdog: true,
      stall_threshold_minutes: 15,
      watchdog_cooldown_minutes: 30,
      watchdog_global_cooldown_minutes: 0,
    }),
    createMissionTask: (input) => {
      createCount += 1;
      if (options.failCreate && options.failCreate(input, created.length, createCount)) {
        throw new Error(options.createError || "create boom");
      }
      const id = created.length + 1;
      created.push({ id, ...input });
      return { task_id: id, room_id: `task:${id}`, flushNotifications: () => { flushCount += 1; } };
    },
  };
  return { db, host, ops: new HubBotOps(db, host), created, posts, counts: () => ({ flushCount, broadcastCount, createCount }) };
}

function missionStep(title, instruction, assignee, dependsOn = []) {
  return { title, instruction, assignee_id: assignee, depends_on: dependsOn };
}

const out = {};

// CAS reload interleaving: a winning cancel must survive a losing upstream sync unchanged.
{
  const env = makeEnv();
  const mission = env.ops.createMission({
    goal: "cas mission",
    steps: [missionStep("only step", "do it", "bot-a")],
  });
  env.ops.launchMission(mission.id);
  const launched = env.ops.getMission(mission.id);
  const taskId = launched.steps[0].task_id;
  const realRun = env.db.run.bind(env.db);
  let interleaved = false;
  let cancelSnapshot = null;
  env.db.run = (sql, ...args) => {
    const params = args[0];
    if (!interleaved && typeof sql === "string" && sql.includes("UPDATE hubbot_missions")
      && Array.isArray(params) && String(params[3] || "").includes("late completion")) {
      interleaved = true;
      env.ops.cancelMission(mission.id);
      cancelSnapshot = env.ops.getMission(mission.id);
    }
    return realRun(sql, ...args);
  };
  const completed = env.ops.syncForTask(taskId, "done", "late completion");
  env.db.run = realRun;
  const after = env.ops.getMission(mission.id);
  out.cas = {
    interleaved,
    completionReturns: completed.length,
    unchanged: JSON.stringify(after) === JSON.stringify(cancelSnapshot),
    status: after.status,
    version: after.version,
    cancelVersion: cancelSnapshot.version,
    stepStatus: after.steps[0].status,
    evidence: after.steps[0].evidence,
    latestUpdate: after.steps[0].latest_update,
  };
}

// A pre-commit failure after the claim is converted into durable retryable state;
// the deferred notification flush is never invoked for the rolled-back attempt.
{
  const env = makeEnv();
  env.db.run(`CREATE TRIGGER fail_effect_commit BEFORE UPDATE OF status ON hubbot_mission_effects
    WHEN NEW.step_index = 1 AND NEW.status = 'committed'
    BEGIN SELECT RAISE(ABORT, 'effect commit boom'); END`);
  const mission = env.ops.createMission({
    goal: "failure mission",
    steps: [missionStep("fragile step", "do it", "bot-a")],
  });
  let errorCode = "";
  let errorMessage = "";
  try {
    env.ops.launchMission(mission.id);
  } catch (error) {
    errorCode = String(error?.code || "");
    errorMessage = String(error?.message || error);
  }
  const current = env.ops.getMission(mission.id);
  const effects = env.ops.listMissionEffects(mission.id);
  out.precommit = {
    errorCode,
    errorMessage,
    stepStatus: current.steps[0].status,
    attempt: current.steps[0].attempt,
    taskId: current.steps[0].task_id,
    failedEffects: effects.filter((row) => row.status === "failed").length,
    failedAttempt: effects.find((row) => row.status === "failed")?.attempt || 0,
    failedEvidence: effects.find((row) => row.status === "failed")?.evidence_summary || "",
    ...env.counts(),
  };
}

// Competing reserved claims survive untouched and produce no premature notification.
{
  const env = makeEnv();
  const mission = env.ops.createMission({
    goal: "claim race",
    steps: [missionStep("claimed step", "do it", "bot-a")],
  });
  env.db.run(
    `INSERT INTO hubbot_mission_effects
     (mission_id, step_index, attempt, effect_type, idempotency_key, task_id, status, evidence_summary, created_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    [mission.id, 1, 1, "launch", `mission:${mission.id}:step:1:attempt:1`, null, "reserved", "", new Date().toISOString()],
  );
  let errorCode = "";
  try {
    env.ops.launchMission(mission.id);
  } catch (error) {
    errorCode = String(error?.code || "");
  }
  const current = env.ops.getMission(mission.id);
  const effects = env.ops.listMissionEffects(mission.id);
  out.claim = {
    errorCode,
    stepStatus: current.steps[0].status,
    attempt: current.steps[0].attempt,
    effectCount: effects.length,
    effectStatus: effects[0]?.status || "",
    ...env.counts(),
  };
}

// Snapshot broadcasts are post-commit observers: launch, retry and sync still succeed when they throw.
{
  const successEnv = makeEnv({ throwBroadcast: true });
  const successMission = successEnv.ops.createMission({
    goal: "successful broadcast mission",
    steps: [missionStep("successful broadcast step", "do it", "bot-a")],
  });
  let successfulLaunchError = "";
  let successfulLaunch = null;
  try {
    successfulLaunch = successEnv.ops.launchMission(successMission.id);
  } catch (error) {
    successfulLaunchError = String(error?.code || error?.message || error);
  }
  const successfulEffects = successEnv.ops.listMissionEffects(successMission.id);

  let failFirstCreate = true;
  const env = makeEnv({
    throwBroadcast: true,
    failCreate: () => {
      if (!failFirstCreate) return false;
      failFirstCreate = false;
      return true;
    },
    createError: "first dispatch boom",
  });
  const mission = env.ops.createMission({
    goal: "broadcast mission",
    steps: [missionStep("broadcast step", "do it", "bot-a")],
  });
  let launchError = "";
  try {
    env.ops.launchMission(mission.id);
  } catch (error) {
    launchError = String(error?.code || "");
  }
  const retried = env.ops.retryMissionStep(mission.id, { step_index: 1 });
  const taskId = retried.steps[0].task_id;
  let syncThrew = false;
  let completedCount = -1;
  try {
    completedCount = env.ops.syncForTask(taskId, "done", "broadcast evidence").length;
  } catch {
    syncThrew = true;
  }
  const final = env.ops.getMission(mission.id);
  out.broadcast = {
    successfulLaunchError,
    successfulLaunchStatus: successfulLaunch?.status || "",
    successfulStepStatus: successfulLaunch?.steps?.[0]?.status || "",
    successfulEffectStatus: successfulEffects[0]?.status || "",
    successfulEffectCommitted: successfulEffects.filter((row) => row.status === "committed").length,
    launchError,
    retryStatus: retried.steps[0].status,
    syncThrew,
    completedCount,
    finalStatus: final.status,
    evidence: final.steps[0].evidence,
    ...env.counts(),
  };
}

// A UNIQUE failure in an unrelated table after the reservation insert is a genuine
// pre-commit failure, not a reservation-key collision worth a silent retry.
{
  const env = makeEnv();
  env.db.run("CREATE TABLE local_audit (id INTEGER PRIMARY KEY UNIQUE)");
  env.db.run("INSERT INTO local_audit(id) VALUES (1)");
  env.db.run(`CREATE TRIGGER unrelated_unique_on_effect_commit BEFORE UPDATE OF status ON hubbot_mission_effects
    WHEN NEW.step_index = 1 AND NEW.task_id = 1 AND NEW.status = 'committed'
    BEGIN INSERT INTO local_audit(id) VALUES (1); END`);
  const mission = env.ops.createMission({
    goal: "unrelated unique failure mission",
    steps: [missionStep("fragile unique step", "do it", "bot-a")],
  });
  let errorCode = "";
  let errorMessage = "";
  try {
    env.ops.launchMission(mission.id);
  } catch (error) {
    errorCode = String(error?.code || "");
    errorMessage = String(error?.message || error);
  }
  const first = env.ops.getMission(mission.id);
  const firstEffects = env.ops.listMissionEffects(mission.id);
  const firstCounts = env.counts();
  let retryError = "";
  let retried = null;
  try {
    retried = env.ops.retryMissionStep(mission.id, { step_index: 1 });
  } catch (error) {
    retryError = String(error?.code || error?.message || error);
  }
  const retryEffects = env.ops.listMissionEffects(mission.id);
  out.unrelatedUnique = {
    errorCode,
    errorMessage,
    firstStepStatus: first.steps[0].status,
    firstAttempt: first.steps[0].attempt,
    firstTaskId: first.steps[0].task_id,
    firstFailedEffects: firstEffects.filter((row) => row.status === "failed").length,
    firstFailedAttempt: firstEffects.find((row) => row.status === "failed")?.attempt || 0,
    firstCreateCount: firstCounts.createCount,
    firstFlushCount: firstCounts.flushCount,
    retryError,
    retryStatus: retried?.steps?.[0]?.status || "",
    retryAttempt: retried?.steps?.[0]?.attempt || 0,
    retryTaskId: retried?.steps?.[0]?.task_id || null,
    retryCommittedEffects: retryEffects.filter((row) => row.status === "committed" && row.attempt === 2).length,
  };
}

{
  const env = makeEnv();
  env.db.run("CREATE TABLE hubbot_mission_effects_audit (id INTEGER UNIQUE)");
  env.db.run("INSERT INTO hubbot_mission_effects_audit(id) VALUES (1)");
  env.db.run(`CREATE TRIGGER audit_unique_on_reservation_insert BEFORE INSERT ON hubbot_mission_effects
    WHEN NEW.step_index = 1 AND NEW.attempt = 1 AND NEW.status = 'reserved'
    BEGIN INSERT INTO hubbot_mission_effects_audit(id) VALUES (1); END`);
  const mission = env.ops.createMission({
    goal: "reservation trigger unique failure mission",
    steps: [missionStep("insert fragile step", "do it", "bot-a")],
  });
  const realRun = env.db.run.bind(env.db);
  const realQuery = env.db.query.bind(env.db);
  let reservationAttempts = 0;
  let rollbackSeen = false;
  env.db.query = (sql, ...args) => {
    if (typeof sql === "string" && sql.includes("INSERT INTO hubbot_mission_effects")) {
      reservationAttempts += 1;
    }
    return realQuery(sql, ...args);
  };
  env.db.run = (sql, ...args) => {
    const result = realRun(sql, ...args);
    const statement = typeof sql === "string" ? sql.trim().toUpperCase() : "";
    if (!rollbackSeen && statement === "ROLLBACK") {
      rollbackSeen = true;
      realRun("UPDATE hubbot_mission_effects_audit SET id = 2 WHERE id = 1");
    }
    return result;
  };
  let errorCode = "";
  let errorMessage = "";
  try {
    env.ops.launchMission(mission.id);
  } catch (error) {
    errorCode = String(error?.code || "");
    errorMessage = String(error?.message || error);
  }
  env.db.run = realRun;
  env.db.query = realQuery;
  const current = env.ops.getMission(mission.id);
  const effects = env.ops.listMissionEffects(mission.id);
  out.reservationInsertUnique = {
    errorCode,
    errorMessage,
    reservationAttempts,
    rollbackSeen,
    stepStatus: current.steps[0].status,
    attempt: current.steps[0].attempt,
    taskId: current.steps[0].task_id,
    failedEffects: effects.filter((row) => row.status === "failed").length,
    failedAttempt: effects.find((row) => row.status === "failed")?.attempt || 0,
    committedEffects: effects.filter((row) => row.status === "committed").length,
    ...env.counts(),
  };
}

{
  const env = makeEnv();
  const mission = env.ops.createMission({
    goal: "rebinding unique failure mission",
    steps: [missionStep("rebind fragile step", "do it", "bot-a")],
  });
  const key = `mission:${mission.id}:step:1:attempt:1`;
  env.db.run(
    `INSERT INTO hubbot_mission_effects
     (mission_id, step_index, attempt, effect_type, idempotency_key, task_id, status, evidence_summary, created_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    [mission.id, 1, 1, "launch", key, 42, "committed", "", new Date().toISOString()],
  );
  env.db.run("CREATE TABLE local_audit (id INTEGER PRIMARY KEY UNIQUE)");
  env.db.run("INSERT INTO local_audit(id) VALUES (1)");
  env.db.run(`CREATE TRIGGER audit_unique_on_mission_rebind BEFORE UPDATE ON hubbot_missions
    WHEN NEW.id = ${mission.id}
    BEGIN INSERT INTO local_audit(id) VALUES (1); END`);
  const realRun = env.db.run.bind(env.db);
  const realQuery = env.db.query.bind(env.db);
  let reservationAttempts = 0;
  let saveAttempts = 0;
  let rollbackSeen = false;
  env.db.query = (sql, ...args) => {
    if (typeof sql === "string" && sql.includes("INSERT INTO hubbot_mission_effects")) {
      reservationAttempts += 1;
    }
    return realQuery(sql, ...args);
  };
  env.db.run = (sql, ...args) => {
    const statement = typeof sql === "string" ? sql.trim().toUpperCase() : "";
    if (statement.startsWith("UPDATE HUBBOT_MISSIONS")) saveAttempts += 1;
    const result = realRun(sql, ...args);
    if (!rollbackSeen && statement === "ROLLBACK") {
      rollbackSeen = true;
      realRun("UPDATE local_audit SET id = 2 WHERE id = 1");
    }
    return result;
  };
  let errorCode = "";
  let errorMessage = "";
  try {
    env.ops.launchMission(mission.id);
  } catch (error) {
    errorCode = String(error?.code || "");
    errorMessage = String(error?.message || error);
  }
  env.db.run = realRun;
  env.db.query = realQuery;
  const current = env.ops.getMission(mission.id);
  const effects = env.ops.listMissionEffects(mission.id);
  out.rebindingUnique = {
    errorCode,
    errorMessage,
    reservationAttempts,
    saveAttempts,
    rollbackSeen,
    stepStatus: current.steps[0].status,
    attempt: current.steps[0].attempt,
    taskId: current.steps[0].task_id,
    effectCount: effects.length,
    committedEffects: effects.filter((row) => row.status === "committed").length,
    committedTaskId: effects.find((row) => row.status === "committed")?.task_id || null,
    failedEffects: effects.filter((row) => row.status === "failed").length,
    ...env.counts(),
  };
}

// A competing successful claim interleaves strictly after the failed attempt's
// ROLLBACK and before the loser opens its failure-persistence transaction.
{
  const env = makeEnv();
  env.db.run(`CREATE TRIGGER fail_rollback_boundary_commit BEFORE UPDATE OF status ON hubbot_mission_effects
    WHEN NEW.step_index = 1 AND NEW.status = 'committed'
    BEGIN SELECT RAISE(ABORT, 'rollback boundary boom'); END`);
  const mission = env.ops.createMission({
    goal: "rollback boundary race",
    steps: [missionStep("raced step", "do it", "bot-a")],
  });
  const realRun = env.db.run.bind(env.db);
  let interleaved = false;
  let winnerLaunchError = "";
  let winnerSnapshot = null;
  let winnerEffects = [];
  let winnerCompleted = false;
  let failureTxAfterWinner = false;
  env.db.run = (sql, ...args) => {
    const result = realRun(sql, ...args);
    const statement = typeof sql === "string" ? sql.trim().toUpperCase() : "";
    if (!interleaved && statement === "ROLLBACK") {
      interleaved = true;
      realRun("DROP TRIGGER IF EXISTS fail_rollback_boundary_commit");
      try {
        env.ops.launchMission(mission.id);
      } catch (error) {
        winnerLaunchError = String(error?.code || error?.message || error);
      }
      winnerSnapshot = env.ops.getMission(mission.id);
      winnerEffects = env.ops.listMissionEffects(mission.id);
      winnerCompleted = true;
    } else if (winnerCompleted && statement === "BEGIN IMMEDIATE" && !failureTxAfterWinner) {
      failureTxAfterWinner = true;
    }
    return result;
  };
  let errorCode = "";
  try {
    env.ops.launchMission(mission.id);
  } catch (error) {
    errorCode = String(error?.code || "");
  }
  env.db.run = realRun;
  const final = env.ops.getMission(mission.id);
  const finalEffects = env.ops.listMissionEffects(mission.id);
  out.rollbackRace = {
    interleaved,
    winnerLaunchError,
    errorCode,
    failureTxAfterWinner,
    unchanged: JSON.stringify(final) === JSON.stringify(winnerSnapshot),
    winnerVersion: winnerSnapshot?.version || 0,
    finalVersion: final.version,
    winnerStepStatus: winnerSnapshot?.steps?.[0]?.status || "",
    finalStepStatus: final.steps[0].status,
    winnerTaskId: winnerSnapshot?.steps?.[0]?.task_id || null,
    finalTaskId: final.steps[0].task_id,
    winnerEffectCount: winnerEffects.length,
    winnerCommittedEffects: winnerEffects.filter((row) => row.status === "committed").length,
    winnerEffectTaskId: winnerEffects.find((row) => row.status === "committed")?.task_id || null,
    finalEffectCount: finalEffects.length,
    loserFailedEffects: finalEffects.filter((row) => row.status === "failed").length,
    ...env.counts(),
  };
}

// Dependent-step instructions keep their exact multiline and whitespace prefix
// on both the automatic handoff path and an explicit retry.
function multilineReport(description) {
  const prefix = "Copy exactly:\nfirst line\n  second   line";
  const header = "\n[선행 단계 결과]";
  return {
    prefix: description.slice(0, prefix.length),
    prefixPreserved: description.slice(0, prefix.length) === prefix
      && description.slice(prefix.length, prefix.length + header.length) === header,
  };
}
function runMultilineMission(failJoinHandoff) {
  let joinFailureUsed = false;
  const env = makeEnv({
    failCreate: (input) => {
      if (!failJoinHandoff || joinFailureUsed || input.title !== "join step") return false;
      joinFailureUsed = true;
      return true;
    },
  });
  const mission = env.ops.createMission({
    goal: "multiline join",
    steps: [
      missionStep("parent step", "parent instruction", "bot-a"),
      missionStep("join step", "Copy exactly:\nfirst line\n  second   line", "bot-c", [1]),
    ],
  });
  env.ops.launchMission(mission.id);
  const launched = env.ops.getMission(mission.id);
  env.ops.syncForTask(launched.steps[0].task_id, "done", "parent evidence");
  if (failJoinHandoff) {
    env.ops.retryMissionStep(mission.id, { step_index: 2 });
  }
  const joinCreate = env.created.find((entry) => entry.title === "join step");
  return multilineReport(joinCreate?.description || "");
}
out.multiline = { handoff: runMultilineMission(false), retry: runMultilineMission(true) };

// Wide joins reserve equal evidence budget for every predecessor on both handoff and retry.
function wideReport(description) {
  return {
    length: description.length,
    markers: Array.from({ length: 11 }, (_, index) => description.includes(`EVIDENCE-${index + 1}-MARK`)),
  };
}
function runWideMission(failJoinHandoff) {
  let joinFailureUsed = false;
  const env = makeEnv({
    failCreate: (input) => {
      if (!failJoinHandoff || joinFailureUsed || input.title !== "join step") return false;
      joinFailureUsed = true;
      return true;
    },
  });
  const parents = Array.from({ length: 11 }, (_, index) => {
    const n = index + 1;
    return missionStep((`parent ${n}`).padEnd(80, "x").slice(0, 80), `parent instruction ${n}`, "bot-a");
  });
  const joinInstruction = (`join instruction ` + "j".repeat(2000)).slice(0, 2000);
  const mission = env.ops.createMission({
    goal: "wide join",
    steps: [...parents, missionStep("join step", joinInstruction, "bot-c", Array.from({ length: 11 }, (_, index) => index + 1))],
  });
  env.ops.launchMission(mission.id);
  const launched = env.ops.getMission(mission.id);
  for (const step of launched.steps.slice(0, 11)) {
    env.ops.syncForTask(step.task_id, "done", `EVIDENCE-${step.index}-MARK-` + "e".repeat(260));
  }
  if (failJoinHandoff) {
    env.ops.retryMissionStep(mission.id, { step_index: 12 });
  }
  const joinCreate = env.created.find((entry) => entry.title === "join step");
  return wideReport(joinCreate?.description || "");
}
out.wide = { handoff: runWideMission(false), retry: runWideMission(true) };

console.log(JSON.stringify(out));
"""


class MissionDagEffectTests(HubBotOpsTestCase):
    def _bots(self) -> dict[str, str]:
        return {
            "human": self.create_peer("Owner", "human"),
            "a": self.create_peer("MissionBotA"),
            "b": self.create_peer("MissionBotB"),
            "c": self.create_peer("MissionBotC"),
        }

    def _create_fanout_mission(self, bots: dict[str, str]) -> dict[str, Any]:
        status, payload = self.request(
            "POST",
            "/api/hubbot/missions",
            {
                "goal": "3단계 팬아웃 조인",
                "steps": [
                    {"title": "step one", "instruction": "do one", "assignee_id": bots["a"]},
                    {"title": "step two", "instruction": "do two", "assignee_id": bots["b"]},
                    {"title": "step three", "instruction": "join results", "assignee_id": bots["c"], "depends_on": [1, 2]},
                ],
            },
        )
        self.assertEqual(status, 201, payload)
        return payload["mission"]

    def _mission(self, mission_id: int) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/hubbot/missions")
        self.assertEqual(status, 200, payload)
        return next(m for m in payload["missions"] if m["id"] == mission_id)

    def _effects(self, mission_id: int) -> list[dict[str, Any]]:
        status, payload = self.request("GET", f"/api/hubbot/missions/{mission_id}/effects")
        self.assertEqual(status, 200, payload)
        return list(payload["effects"])

    def _patch_task(self, task_id: int, **body: Any) -> tuple[int, dict[str, Any]]:
        return self.request("PATCH", f"/api/tasks/{task_id}", body)

    def _write_mission_steps(self, mission_id: int, steps: list[dict[str, Any]], *, status: str | None = None) -> None:
        assignments = "steps_json = ?, version = version + 1"
        params: list[Any] = [json.dumps(steps)]
        if status is not None:
            assignments += ", status = ?"
            params.append(status)
        params.append(mission_id)
        self.sqlite_exec(f"UPDATE hubbot_missions SET {assignments} WHERE id = ?", tuple(params))

    def _mission_steps(self, mission_id: int) -> list[dict[str, Any]]:
        row = self.sqlite_one("SELECT steps_json FROM hubbot_missions WHERE id = ?", (mission_id,))
        self.assertIsNotNone(row)
        return list(json.loads(row[0]))

    def _run_direct_harness(self) -> dict[str, Any]:
        script = MISSION_DAG_DIRECT_HARNESS_SCRIPT.replace("__OPS_PATH__", json.dumps(OPS_PATH.resolve().as_uri()))
        return _run_bun_script(script, timeout=60.0)

    def test_direct_ops_concurrency_failure_broadcast_and_wide_join_contracts(self) -> None:
        out = self._run_direct_harness()

        cas = out["cas"]
        self.assertTrue(cas["interleaved"], cas)
        self.assertEqual(cas["completionReturns"], 0, cas)
        self.assertTrue(cas["unchanged"], cas)
        self.assertEqual(cas["status"], "cancelled", cas)
        self.assertEqual(cas["version"], cas["cancelVersion"], cas)
        self.assertEqual(cas["stepStatus"], "cancelled", cas)
        self.assertEqual(cas["evidence"], "", cas)
        self.assertNotIn("late completion", cas["latestUpdate"], cas)

        precommit = out["precommit"]
        self.assertEqual(precommit["errorCode"], "mission_partial_launch_failed", precommit)
        self.assertEqual(precommit["stepStatus"], "blocked", precommit)
        self.assertEqual(precommit["attempt"], 1, precommit)
        self.assertIsNone(precommit["taskId"], precommit)
        self.assertEqual(precommit["failedEffects"], 1, precommit)
        self.assertEqual(precommit["failedAttempt"], 1, precommit)
        self.assertEqual(precommit["failedEvidence"], "담당 봇 발송 실패 (내부 로그 확인 필요)", precommit)
        self.assertEqual(precommit["createCount"], 1, precommit)
        self.assertEqual(precommit["flushCount"], 0, precommit)

        claim = out["claim"]
        self.assertEqual(claim["errorCode"], "mission_effect_conflict", claim)
        self.assertEqual(claim["stepStatus"], "pending", claim)
        self.assertEqual(claim["attempt"], 0, claim)
        self.assertEqual(claim["effectCount"], 1, claim)
        self.assertEqual(claim["effectStatus"], "reserved", claim)
        self.assertEqual(claim["createCount"], 0, claim)
        self.assertEqual(claim["flushCount"], 0, claim)

        broadcast = out["broadcast"]
        self.assertEqual(broadcast["successfulLaunchError"], "", broadcast)
        self.assertEqual(broadcast["successfulLaunchStatus"], "running", broadcast)
        self.assertEqual(broadcast["successfulStepStatus"], "in_progress", broadcast)
        self.assertEqual(broadcast["successfulEffectStatus"], "committed", broadcast)
        self.assertEqual(broadcast["successfulEffectCommitted"], 1, broadcast)
        self.assertEqual(broadcast["launchError"], "mission_partial_launch_failed", broadcast)
        self.assertEqual(broadcast["retryStatus"], "in_progress", broadcast)
        self.assertFalse(broadcast["syncThrew"], broadcast)
        self.assertEqual(broadcast["completedCount"], 1, broadcast)
        self.assertEqual(broadcast["finalStatus"], "completed", broadcast)
        self.assertEqual(broadcast["evidence"], "broadcast evidence", broadcast)
        self.assertGreater(broadcast["broadcastCount"], 0, broadcast)

        for mode in ("handoff", "retry"):
            report = out["wide"][mode]
            self.assertLessEqual(report["length"], 3900, (mode, report))
            self.assertTrue(all(report["markers"]), (mode, report))

    def test_direct_ops_unrelated_unique_is_not_silent_reservation_retry(self) -> None:
        out = self._run_direct_harness()
        unique = out["unrelatedUnique"]
        self.assertEqual(unique["errorCode"], "mission_partial_launch_failed", unique)
        self.assertIn("담당 봇 발송 실패 (내부 로그 확인 필요)", unique["errorMessage"], unique)
        self.assertNotIn("local_audit", unique["errorMessage"], unique)
        self.assertEqual(unique["firstStepStatus"], "blocked", unique)
        self.assertEqual(unique["firstAttempt"], 1, unique)
        self.assertIsNone(unique["firstTaskId"], unique)
        self.assertEqual(unique["firstFailedEffects"], 1, unique)
        self.assertEqual(unique["firstFailedAttempt"], 1, unique)
        self.assertEqual(unique["firstCreateCount"], 1, unique)
        self.assertEqual(unique["firstFlushCount"], 0, unique)
        self.assertEqual(unique["retryError"], "", unique)
        self.assertEqual(unique["retryStatus"], "in_progress", unique)
        self.assertEqual(unique["retryAttempt"], 2, unique)
        self.assertIsNotNone(unique["retryTaskId"], unique)
        self.assertEqual(unique["retryCommittedEffects"], 1, unique)

    def test_direct_ops_reservation_insert_trigger_unique_is_not_retried(self) -> None:
        out = self._run_direct_harness()
        case = out["reservationInsertUnique"]
        self.assertEqual(case["errorCode"], "mission_partial_launch_failed", case)
        self.assertIn("담당 봇 발송 실패 (내부 로그 확인 필요)", case["errorMessage"], case)
        self.assertNotIn("hubbot_mission_effects_audit", case["errorMessage"], case)
        self.assertTrue(case["rollbackSeen"], case)
        self.assertEqual(case["reservationAttempts"], 1, case)
        self.assertEqual(case["stepStatus"], "blocked", case)
        self.assertEqual(case["attempt"], 1, case)
        self.assertIsNone(case["taskId"], case)
        self.assertEqual(case["failedEffects"], 1, case)
        self.assertEqual(case["failedAttempt"], 1, case)
        self.assertEqual(case["committedEffects"], 0, case)
        self.assertEqual(case["createCount"], 0, case)
        self.assertEqual(case["flushCount"], 0, case)

    def test_direct_ops_committed_rebind_update_unique_is_not_retried(self) -> None:
        out = self._run_direct_harness()
        case = out["rebindingUnique"]
        self.assertEqual(case["errorCode"], "mission_partial_launch_failed", case)
        self.assertIn("담당 봇 발송 실패 (내부 로그 확인 필요)", case["errorMessage"], case)
        self.assertNotIn("local_audit", case["errorMessage"], case)
        self.assertTrue(case["rollbackSeen"], case)
        self.assertEqual(case["reservationAttempts"], 0, case)
        self.assertEqual(case["saveAttempts"], 1, case)
        self.assertEqual(case["stepStatus"], "pending", case)
        self.assertEqual(case["attempt"], 0, case)
        self.assertIsNone(case["taskId"], case)
        self.assertEqual(case["effectCount"], 1, case)
        self.assertEqual(case["committedEffects"], 1, case)
        self.assertEqual(case["committedTaskId"], 42, case)
        self.assertEqual(case["failedEffects"], 0, case)
        self.assertEqual(case["createCount"], 0, case)
        self.assertEqual(case["flushCount"], 0, case)

    def test_direct_ops_multiline_instruction_prefix_is_preserved(self) -> None:
        out = self._run_direct_harness()
        expected = "Copy exactly:\nfirst line\n  second   line"
        for mode in ("handoff", "retry"):
            report = out["multiline"][mode]
            self.assertEqual(report["prefix"], expected, (mode, report))
            self.assertTrue(report["prefixPreserved"], (mode, report))

    def test_direct_ops_rollback_boundary_winner_race(self) -> None:
        out = self._run_direct_harness()
        race = out["rollbackRace"]
        self.assertTrue(race["interleaved"], race)
        self.assertEqual(race["winnerLaunchError"], "", race)
        self.assertEqual(race["errorCode"], "mission_partial_launch_failed", race)
        self.assertTrue(race["failureTxAfterWinner"], race)
        self.assertTrue(race["unchanged"], race)
        self.assertGreater(race["winnerVersion"], 0, race)
        self.assertEqual(race["finalVersion"], race["winnerVersion"], race)
        self.assertEqual(race["winnerStepStatus"], "in_progress", race)
        self.assertEqual(race["finalStepStatus"], "in_progress", race)
        self.assertIsNotNone(race["winnerTaskId"], race)
        self.assertEqual(race["finalTaskId"], race["winnerTaskId"], race)
        self.assertEqual(race["winnerEffectCount"], 1, race)
        self.assertEqual(race["winnerCommittedEffects"], 1, race)
        self.assertEqual(race["winnerEffectTaskId"], race["winnerTaskId"], race)
        self.assertEqual(race["finalEffectCount"], 1, race)
        self.assertEqual(race["loserFailedEffects"], 0, race)
        # Exactly one flush is the winner's post-commit flush; the rolled-back loser never flushes.
        self.assertEqual(race["flushCount"], 1, race)

    def test_fanout_join_handoff_completion_and_effects(self) -> None:
        bots = self._bots()
        mission = self._create_fanout_mission(bots)
        self.assertEqual([step["depends_on"] for step in mission["steps"]], [[], [], [1, 2]])
        self.assertTrue(all(step["attempt"] == 0 for step in mission["steps"]))

        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 200, payload)
        launched = payload["mission"]
        self.assertEqual(launched["status"], "running")
        self.assertEqual(launched["steps"][0]["status"], "in_progress")
        self.assertEqual(launched["steps"][1]["status"], "in_progress")
        self.assertEqual(launched["steps"][2]["status"], "pending")
        self.assertIsNone(launched["steps"][2]["task_id"])
        self.assertEqual(launched["steps"][2]["attempt"], 0)
        status, tasks_payload = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200, tasks_payload)
        self.assertEqual(len(tasks_payload["tasks"]), 2)

        task1 = int(launched["steps"][0]["task_id"])
        task2 = int(launched["steps"][1]["task_id"])
        status, _ = self._patch_task(task1, status="done", latest_update="result one")
        self.assertEqual(status, 200)
        current = self._mission(mission["id"])
        self.assertEqual(current["steps"][2]["status"], "pending")
        self.assertIsNone(current["steps"][2]["task_id"])
        status, tasks_payload = self.request("GET", "/api/tasks")
        self.assertEqual(len(tasks_payload["tasks"]), 2)

        # Duplicate completion of the same upstream task is inert.
        status, _ = self._patch_task(task1, status="done", latest_update="result one")
        self.assertEqual(status, 200)
        status, tasks_payload = self.request("GET", "/api/tasks")
        self.assertEqual(len(tasks_payload["tasks"]), 2)
        current = self._mission(mission["id"])
        self.assertEqual(current["steps"][0]["evidence"], "result one")

        status, _ = self._patch_task(task2, status="done", latest_update="result two")
        self.assertEqual(status, 200)
        current = self._mission(mission["id"])
        self.assertEqual(current["steps"][2]["status"], "in_progress")
        self.assertIsNotNone(current["steps"][2]["task_id"])
        self.assertEqual(current["steps"][2]["attempt"], 1)
        status, tasks_payload = self.request("GET", "/api/tasks")
        self.assertEqual(len(tasks_payload["tasks"]), 3)
        task3 = next(t for t in tasks_payload["tasks"] if t["id"] == current["steps"][2]["task_id"])
        self.assertIn("join results", task3["description"])
        self.assertIn("[선행 단계 결과]", task3["description"])
        self.assertIn("result one", task3["description"])
        self.assertIn("result two", task3["description"])

        status, _ = self._patch_task(int(task3["id"]), status="done", latest_update="joined")
        self.assertEqual(status, 200)
        final = self._mission(mission["id"])
        self.assertEqual(final["status"], "completed")
        reports = [m for m in self.messages() if "미션 완료" in m["text"]]
        self.assertEqual(len(reports), 1)
        effects = self._effects(mission["id"])
        self.assertEqual([row["id"] for row in effects], sorted(row["id"] for row in effects))
        complete = [row for row in effects if row["effect_type"] == "complete"]
        self.assertEqual(len(complete), 1)
        self.assertEqual(complete[0]["idempotency_key"], f"mission:{mission['id']}:complete")
        self.assertEqual(complete[0]["status"], "committed")
        self.assertEqual(complete[0]["step_index"], 0)

    def test_invalid_dependency_graph_matrix_persists_nothing(self) -> None:
        bots = self._bots()
        valid_a = {"title": "a", "assignee_id": bots["a"]}
        valid_b = {"title": "b", "assignee_id": bots["b"]}
        cases: list[tuple[str, dict[str, Any]]] = [
            ("self", {"goal": "g", "steps": [{"title": "a", "depends_on": [1]}]}),
            ("zero", {"goal": "g", "steps": [valid_a, {**valid_b, "depends_on": [0]}]}),
            ("negative", {"goal": "g", "steps": [valid_a, {**valid_b, "depends_on": [-1]}]}),
            ("float", {"goal": "g", "steps": [valid_a, {**valid_b, "depends_on": [1.5]}]}),
            ("string", {"goal": "g", "steps": [valid_a, {**valid_b, "depends_on": ["1"]}]}),
            ("duplicate", {"goal": "g", "steps": [valid_a, {**valid_b, "depends_on": [1, 1]}]}),
            ("unknown", {"goal": "g", "steps": [valid_a, {**valid_b, "depends_on": [99]}]}),
            (
                "cycle",
                {"goal": "g", "steps": [{"title": "a", "depends_on": [2]}, {"title": "b", "depends_on": [1]}]},
            ),
            ("too-many", {"goal": "g", "steps": [{"title": f"s{i}"} for i in range(1, 14)]}),
            ("auto-plan-deps", {"goal": "g", "auto_plan": True, "steps": [{"title": "a", "depends_on": []}]}),
            ("index-conflict", {"goal": "g", "steps": [{"title": "a", "index": 2}]}),
            ("null-deps", {"goal": "g", "steps": [{"title": "a", "depends_on": None}]}),
        ]
        for name, body in cases:
            with self.subTest(name=name):
                status, payload = self.request("POST", "/api/hubbot/missions", body)
                self.assertEqual(status, 400, payload)
                self.assertEqual(payload.get("error"), "invalid_dependency_graph")
                status, listed = self.request("GET", "/api/hubbot/missions")
                self.assertEqual(status, 200, listed)
                self.assertEqual(listed["missions"], [])

    def test_mid_launch_failure_is_durable_and_retry_recovers_only_failed_step(self) -> None:
        bots = self._bots()
        mission = self._create_fanout_mission(bots)
        self.sqlite_exec(
            "CREATE TRIGGER fail_step2_task BEFORE INSERT ON tasks "
            "WHEN NEW.title = 'step two' BEGIN SELECT RAISE(ABORT, 'step2 insert failed'); END"
        )
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 500, payload)
        self.assertEqual(payload.get("error"), "mission_partial_launch_failed")
        self.sqlite_exec("DROP TRIGGER fail_step2_task")

        current = self._mission(mission["id"])
        self.assertEqual(current["status"], "running")
        self.assertEqual(current["steps"][0]["status"], "in_progress")
        self.assertIsNotNone(current["steps"][0]["task_id"])
        self.assertEqual(current["steps"][1]["status"], "blocked")
        self.assertEqual(current["steps"][1]["attempt"], 1)
        self.assertIsNone(current["steps"][1]["task_id"])
        self.assertEqual(current["steps"][2]["status"], "pending")
        self.assertEqual(self.sqlite_one("SELECT COUNT(*) FROM tasks WHERE title = 'step two'")[0], 0)
        failed = [row for row in self._effects(mission["id"]) if row["status"] == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["step_index"], 2)
        self.assertEqual(failed[0]["evidence_summary"], "담당 봇 발송 실패 (내부 로그 확인 필요)")

        task1 = int(current["steps"][0]["task_id"])
        status, _ = self._patch_task(task1, status="done", latest_update="one evidence")
        self.assertEqual(status, 200)
        status, payload = self.request(
            "POST",
            f"/api/hubbot/missions/{mission['id']}/retry",
            {"step_index": 2, "assignee_id": bots["c"]},
        )
        self.assertEqual(status, 200, payload)
        retried = payload["mission"]
        self.assertEqual(retried["steps"][0]["status"], "done")
        self.assertEqual(retried["steps"][1]["status"], "in_progress")
        self.assertEqual(retried["steps"][1]["attempt"], 2)
        self.assertEqual(retried["steps"][1]["assignee_id"], bots["c"])
        self.assertEqual(retried["steps"][2]["status"], "pending")
        status, tasks_payload = self.request("GET", "/api/tasks")
        self.assertEqual(len([t for t in tasks_payload["tasks"] if t["title"] == "step two"]), 1)

        task2 = int(retried["steps"][1]["task_id"])
        status, _ = self._patch_task(task2, status="done", latest_update="two evidence")
        self.assertEqual(status, 200)
        current = self._mission(mission["id"])
        self.assertEqual(current["steps"][2]["status"], "in_progress")
        handoff_effects = [row for row in self._effects(mission["id"]) if row["step_index"] == 3 and row["effect_type"] == "handoff"]
        self.assertEqual(len(handoff_effects), 1)

    def test_late_effect_commit_failure_is_durable_and_explicit_retry_recovers(self) -> None:
        bots = self._bots()
        mission = self._create_fanout_mission(bots)
        self.sqlite_exec(
            "CREATE TRIGGER fail_step2_effect_commit BEFORE UPDATE OF status ON hubbot_mission_effects "
            "WHEN NEW.step_index = 2 AND NEW.status = 'committed' "
            "BEGIN SELECT RAISE(ABORT, 'step2 effect commit failed'); END"
        )
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 500, payload)
        self.assertEqual(payload.get("error"), "mission_partial_launch_failed")
        self.sqlite_exec("DROP TRIGGER fail_step2_effect_commit")

        current = self._mission(mission["id"])
        self.assertEqual(current["steps"][0]["status"], "in_progress")
        self.assertIsNotNone(current["steps"][0]["task_id"])
        self.assertEqual(current["steps"][1]["status"], "blocked")
        self.assertEqual(current["steps"][1]["attempt"], 1)
        self.assertIsNone(current["steps"][1]["task_id"])
        self.assertEqual(self.sqlite_one("SELECT COUNT(*) FROM tasks WHERE title = 'step two'")[0], 0)
        effects = self._effects(mission["id"])
        self.assertEqual(len([row for row in effects if row["step_index"] == 1 and row["status"] == "committed"]), 1)
        failed = [row for row in effects if row["step_index"] == 2 and row["status"] == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["attempt"], 1)
        self.assertEqual(failed[0]["evidence_summary"], "담당 봇 발송 실패 (내부 로그 확인 필요)")

        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/retry", {"step_index": 2})
        self.assertEqual(status, 200, payload)
        retried = payload["mission"]
        self.assertEqual(retried["steps"][0]["status"], "in_progress")
        self.assertEqual(retried["steps"][1]["status"], "in_progress")
        self.assertEqual(retried["steps"][1]["attempt"], 2)
        self.assertIsNotNone(retried["steps"][1]["task_id"])
        self.assertEqual(self.sqlite_one("SELECT COUNT(*) FROM tasks WHERE title = 'step two'")[0], 1)

    def test_post_insert_pre_commit_failure_rolls_back_task_room_and_message(self) -> None:
        bots = self._bots()
        mission = self._create_fanout_mission(bots)
        self.sqlite_exec(
            "CREATE TRIGGER fail_step2_message BEFORE INSERT ON messages "
            "WHEN NEW.text LIKE '%step two%' BEGIN SELECT RAISE(ABORT, 'step2 message failed'); END"
        )
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 500, payload)
        self.sqlite_exec("DROP TRIGGER fail_step2_message")
        self.assertEqual(self.sqlite_one("SELECT COUNT(*) FROM tasks WHERE title = 'step two'")[0], 0)
        self.assertEqual(self.sqlite_one("SELECT COUNT(*) FROM messages WHERE text LIKE '%step two%'")[0], 0)
        rooms = self.sqlite_all("SELECT id, name FROM chat_rooms WHERE name LIKE '%step two%'")
        self.assertEqual(rooms, [])
        current = self._mission(mission["id"])
        self.assertEqual(current["steps"][1]["status"], "blocked")
        self.assertEqual(current["steps"][1]["attempt"], 1)

    def test_downstream_handoff_failure_keeps_patch_200_and_retry_recovers(self) -> None:
        bots = self._bots()
        mission = self._create_fanout_mission(bots)
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 200, payload)
        launched = payload["mission"]
        task1 = int(launched["steps"][0]["task_id"])
        task2 = int(launched["steps"][1]["task_id"])
        status, _ = self._patch_task(task1, status="done", latest_update="first evidence")
        self.assertEqual(status, 200)
        self.sqlite_exec(
            "CREATE TRIGGER fail_step3_task BEFORE INSERT ON tasks "
            "WHEN NEW.title = 'step three' BEGIN SELECT RAISE(ABORT, 'step3 insert failed'); END"
        )
        status, patch_payload = self._patch_task(task2, status="done", latest_update="second evidence")
        self.assertEqual(status, 200, patch_payload)
        self.sqlite_exec("DROP TRIGGER fail_step3_task")

        current = self._mission(mission["id"])
        self.assertEqual(current["status"], "running")
        self.assertEqual(current["steps"][1]["status"], "done")
        self.assertEqual(current["steps"][1]["evidence"], "second evidence")
        self.assertEqual(current["steps"][2]["status"], "blocked")
        self.assertEqual(current["steps"][2]["attempt"], 1)
        self.assertIsNone(current["steps"][2]["task_id"])
        self.assertFalse(any(row["effect_type"] == "complete" for row in self._effects(mission["id"])))

        # Repeating the upstream completion does not emit another handoff attempt.
        status, _ = self._patch_task(task2, status="done", latest_update="second evidence")
        self.assertEqual(status, 200)
        effects_before = self._effects(mission["id"])
        self.assertEqual(len([e for e in effects_before if e["step_index"] == 3]), 1)

        # Bodyless client-direct alias is a valid implicit retry.
        req = urllib.request.Request(
            f"{self.base}/hubbot/missions/{mission['id']}/retry",
            data=b"",
            headers={"Authorization": f"Bearer {TOKEN}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            alias_payload = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(resp.status, 200)
        self.assertEqual(alias_payload["mission"]["steps"][2]["status"], "in_progress")
        self.assertEqual(alias_payload["mission"]["steps"][2]["attempt"], 2)

    def test_reserved_first_blocked_step_is_skipped_for_eligible_sibling(self) -> None:
        bots = self._bots()
        mission = self._create_fanout_mission(bots)
        steps = self._mission_steps(mission["id"])
        for index in (0, 1):
            steps[index]["status"] = "blocked"
            steps[index]["attempt"] = 1
            steps[index]["task_id"] = None
            steps[index]["room_id"] = ""
        self._write_mission_steps(mission["id"], steps, status="running")
        self.sqlite_exec(
            "INSERT INTO hubbot_mission_effects "
            "(mission_id, step_index, attempt, effect_type, idempotency_key, task_id, status, evidence_summary, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                mission["id"],
                1,
                2,
                "retry",
                f"mission:{mission['id']}:step:1:attempt:2",
                None,
                "reserved",
                "competing retry claim",
                datetime.now(timezone.utc).isoformat(),
            ),
        )

        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/retry", {})
        self.assertEqual(status, 200, payload)
        retried = payload["mission"]
        self.assertEqual(retried["steps"][0]["status"], "blocked")
        self.assertIsNone(retried["steps"][0]["task_id"])
        self.assertEqual(retried["steps"][1]["status"], "in_progress")
        self.assertEqual(retried["steps"][1]["attempt"], 2)
        self.assertIsNotNone(retried["steps"][1]["task_id"])

        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/retry", {"step_index": 1})
        self.assertEqual(status, 400, payload)
        current = self._mission(mission["id"])
        self.assertEqual(current["steps"][0]["status"], "blocked")
        self.assertIsNone(current["steps"][0]["task_id"])

    def test_retry_negative_matrix_and_stale_old_task_patch_is_ignored(self) -> None:
        bots = self._bots()
        mission = self._create_fanout_mission(bots)

        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/retry", {})
        self.assertEqual(status, 400, payload)

        req = urllib.request.Request(
            f"{self.base}/api/hubbot/missions/{mission['id']}/retry",
            data=b'{"step_index":',
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                malformed_status = resp.status
        except urllib.error.HTTPError as exc:
            malformed_status = exc.code
        self.assertEqual(malformed_status, 400)

        status, payload = self.request("POST", f"/hubbot/missions/{mission['id']}/retry", {}, token=None)
        self.assertEqual(status, 401, payload)

        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 200, payload)
        launched = payload["mission"]
        old_task = int(launched["steps"][0]["task_id"])
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/retry", {"step_index": 1})
        self.assertEqual(status, 400, payload)

        steps = self._mission_steps(mission["id"])
        steps[0]["status"] = "blocked"
        steps[0]["attempt"] = 1
        self._write_mission_steps(mission["id"], steps)
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/retry", {"step_index": 1})
        self.assertEqual(status, 200, payload)
        retried = payload["mission"]
        new_task = int(retried["steps"][0]["task_id"])
        self.assertNotEqual(new_task, old_task)

        status, _ = self._patch_task(old_task, status="done", latest_update="stale old-task evidence")
        self.assertEqual(status, 200)
        current = self._mission(mission["id"])
        self.assertEqual(current["steps"][0]["task_id"], new_task)
        self.assertEqual(current["steps"][0]["status"], "in_progress")
        self.assertEqual(current["steps"][0]["evidence"], "")
        self.assertNotIn("stale old-task evidence", current["steps"][0]["latest_update"])

        terminal = self._create_fanout_mission(bots)
        self.sqlite_exec("UPDATE hubbot_missions SET status = 'completed' WHERE id = ?", (terminal["id"],))
        status, payload = self.request("POST", f"/api/hubbot/missions/{terminal['id']}/retry", {})
        self.assertEqual(status, 400, payload)
        self.sqlite_exec("UPDATE hubbot_missions SET status = 'cancelled' WHERE id = ?", (terminal["id"],))
        status, payload = self.request("POST", f"/api/hubbot/missions/{terminal['id']}/retry", {})
        self.assertEqual(status, 400, payload)

    def _completion_crash_replays_exactly_once(self, trigger_timing: str) -> None:
        bots = self._bots()
        mission = self._create_fanout_mission(bots)
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 200, payload)
        launched = payload["mission"]
        for idx in (0, 1):
            status, _ = self._patch_task(int(launched["steps"][idx]["task_id"]), status="done", latest_update=f"e{idx}")
            self.assertEqual(status, 200)
        current = self._mission(mission["id"])
        task3 = int(current["steps"][2]["task_id"])
        trigger_name = f"fail_completion_{trigger_timing.lower()}"
        self.sqlite_exec(
            f"CREATE TRIGGER {trigger_name} {trigger_timing} INSERT ON messages "
            "WHEN NEW.text LIKE '%미션 완료%' BEGIN SELECT RAISE(ABORT, 'completion crash'); END"
        )
        status, _ = self._patch_task(task3, status="done", latest_update="joined")
        self.assertEqual(status, 200)

        # Before any replaying API is called, the crash must have left only the
        # reserved completion intent and no partially stored completion message.
        completion_message_sql = "SELECT COUNT(*) FROM messages WHERE text LIKE '%미션 완료%'"
        completion_effect_sql = (
            "SELECT COUNT(*) FROM hubbot_mission_effects "
            "WHERE mission_id = ? AND effect_type = 'complete' AND status = 'reserved'"
        )
        self.assertEqual(self.sqlite_one(completion_message_sql)[0], 0)
        self.assertEqual(self.sqlite_one(completion_effect_sql, (mission["id"],))[0], 1)

        # Restart with the crashing trigger still installed: startup replay fails
        # atomically too. Removing it afterwards lets two explicit replaying list
        # calls drain exactly once then zero additional times.
        self._stop_broker()
        self._start_broker()
        self.assertEqual(self.sqlite_one(completion_message_sql)[0], 0)
        self.assertEqual(self.sqlite_one(completion_effect_sql, (mission["id"],))[0], 1)
        self.sqlite_exec(f"DROP TRIGGER {trigger_name}")

        # A fresh ops instance on the reopened SQLite image drains exactly once,
        # then zero times, and a duplicate upstream completion returns no mission.
        replay_script = f"""
import {{ Database }} from "bun:sqlite";
import {{ HubBotOps }} from {json.dumps(OPS_PATH.resolve().as_uri())};
const db = new Database({json.dumps(str(self.db_path))});
db.run("PRAGMA busy_timeout = 3000");
const host = {{
  listPeers: () => [],
  listTasks: () => [],
  listPendingApprovals: () => [],
  listUnansweredRooms: () => [],
  postToHubChat: (text) => {{
    const inserted = db.run(
      `INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id, unanswered_cleared_at)
       VALUES (?, ?, ?, ?, 1, ?, ?, NULL, ?, NULL, NULL)`,
      ["hubbot", "dashboard", text, new Date().toISOString(), "허브봇", "peer", "direct:hubbot"],
    );
    return {{ id: Number(inserted.lastInsertRowid), from_id: "hubbot", text, created_at: new Date().toISOString(), flushNotifications: () => {{}} }};
  }},
  broadcastSnapshot: () => {{}},
  getWatchdogConfig: () => ({{ proactive_watchdog: false, stall_threshold_minutes: 15, watchdog_cooldown_minutes: 30 }}),
  createMissionTask: () => ({{ task_id: 1, room_id: "task:1" }}),
}};
const ops = new HubBotOps(db, host);
const drainCounts = [ops.drainPendingCompletionReports(), ops.drainPendingCompletionReports()];
const duplicateReturns = ops.syncForTask({task3}, "done", "joined").length;
console.log(JSON.stringify({{ drainCounts, duplicateReturns }}));
"""
        replay = _run_bun_script(replay_script)
        self.assertEqual(replay["drainCounts"], [1, 0], replay)
        self.assertEqual(replay["duplicateReturns"], 0, replay)
        self.assertEqual(self.sqlite_one(completion_message_sql)[0], 1)

        first = self._mission(mission["id"])
        self.assertEqual(first["status"], "completed")
        self.assertEqual(self.sqlite_one(completion_message_sql)[0], 1)
        second = self._mission(mission["id"])
        self.assertEqual(second["status"], "completed")
        self.assertEqual(self.sqlite_one(completion_message_sql)[0], 1)

        # The broker-path duplicate is inert as well.
        status, _ = self._patch_task(task3, status="done", latest_update="joined")
        self.assertEqual(status, 200)
        self.assertEqual(self.sqlite_one(completion_message_sql)[0], 1)
        committed = self.sqlite_one(
            "SELECT COUNT(*) FROM hubbot_mission_effects WHERE mission_id = ? AND effect_type = 'complete' AND status = 'committed'",
            (mission["id"],),
        )[0]
        self.assertEqual(committed, 1)
        self.assertEqual(self.sqlite_one(completion_effect_sql, (mission["id"],))[0], 0)

    def test_completion_report_crash_before_insert_replays_exactly_once(self) -> None:
        self._completion_crash_replays_exactly_once("BEFORE")

    def test_completion_report_crash_after_insert_before_commit_replays_exactly_once(self) -> None:
        self._completion_crash_replays_exactly_once("AFTER")


HOST_VS_AGENT_SCRIPT = """
import {{
  autoPlanMission,
  buildPeerLabelMap,
  listIdleBots,
  recommendIdleBot,
}} from {ops_path};
import {{
  classifyHubBotPeerCategory,
  hostAssignmentRejectionMessage,
  isAssignableWorkerBot,
  peerLabel,
}} from {engine_path};

const host = {{
  id: "host-mac",
  alias: "OpenBot-Mac",
  display_name: "OpenBot-Mac",
  name: "OpenBot-Mac",
  kind: "openbot-host",
  role: "openbot",
  status: "online",
  activity: "idle",
  summary: "OpenBot host runtime",
  active_tasks: 0,
  unanswered_count: 0,
}};
const hunter = {{
  id: "peer-hunter",
  alias: "OpenBot-Mac-agent-e7d1e4c4",
  agent_name: "헌터",
  display_name: "헌터",
  name: "헌터",
  kind: "openbot",
  role: "openbot",
  host_id: "host-mac",
  host_name: "OpenBot-Mac",
  status: "online",
  activity: "idle",
  summary: "Representative agent 헌터 on OpenBot-Mac",
  active_tasks: 0,
  unanswered_count: 0,
}};
const assistant = {{ ...hunter, id: "peer-assistant", alias: "OpenBot-Mac-agent-b2c3d4e5", agent_name: "비서", display_name: "비서", name: "비서", summary: "Representative agent 비서 on OpenBot-Mac" }};
const busy = {{ ...hunter, id: "peer-busy", alias: "BusyBot", agent_name: null, display_name: "BusyBot", name: "BusyBot", host_id: null, host_name: null, summary: "BusyBot test peer", active_tasks: 2 }};
const peers = [host, hunter, assistant, busy];
const labels = buildPeerLabelMap(peers);
const plan = autoPlanMission("결제 화면 개선, 알림 문구 정리, 배포 점검", peers);
console.log(JSON.stringify({{
  categories: peers.map((p) => classifyHubBotPeerCategory(p)),
  assignable: peers.filter(isAssignableWorkerBot).map((p) => p.id),
  labels: Object.fromEntries(labels),
  peerLabels: peers.map((p) => peerLabel(p)),
  idle: listIdleBots(peers).map((p) => p.id),
  idleWithCounts: listIdleBots(peers, new Map([["peer-hunter", 1]])).map((p) => p.id),
  recommended: recommendIdleBot(peers)?.id ?? null,
  recommendedAvoidingBusy: recommendIdleBot([host, busy])?.id ?? null,
  planAssignees: plan.map((s) => s.assignee_id),
  planNames: plan.map((s) => s.assignee_name),
  planTitles: plan.map((s) => s.title),
  rejection: hostAssignmentRejectionMessage(host, peers),
}}));
"""


class HostVsAgentBotTests(HubBotOpsTestCase):
    """Server·host runtimes must never look like assignable agent bots."""

    def _bun(self) -> dict[str, Any]:
        script = HOST_VS_AGENT_SCRIPT.format(
            ops_path=json.dumps(str(OPS_PATH)),
            engine_path=json.dumps(str(REPO_ROOT / "hubbot_shared.ts")),
        )
        return _run_bun_script(script)

    def test_pure_helpers_classify_and_plan_only_agent_bots(self) -> None:
        out = self._bun()
        self.assertEqual(out["categories"], ["host", "agent_bot", "agent_bot", "agent_bot"])
        self.assertNotIn("host-mac", out["assignable"])
        self.assertEqual(out["assignable"], ["peer-hunter", "peer-assistant", "peer-busy"])
        # Friendly labels only: the raw `*-agent-<uuid>` alias must never surface.
        self.assertEqual(out["peerLabels"][0], "OpenBot-Mac")
        self.assertEqual(out["peerLabels"][1], "헌터 (OpenBot-Mac)")
        self.assertNotIn("agent-e7d1e4c4", json.dumps(out))
        self.assertNotIn("agent-b2c3d4e5", json.dumps(out))
        self.assertIn(out["recommended"], {"peer-hunter", "peer-assistant"})
        # Only a host is left: no recommendation at all (never a host fallback).
        self.assertIsNone(out["recommendedAvoidingBusy"])
        self.assertNotIn("host-mac", out["idle"])
        self.assertNotIn("peer-busy", out["idle"])
        self.assertNotIn("peer-hunter", out["idleWithCounts"])
        self.assertNotIn("host-mac", out["planAssignees"])
        self.assertEqual(len(out["planAssignees"]), 3)
        self.assertTrue(all("agent-" not in name for name in out["planNames"]), out["planNames"])
        self.assertTrue(any("헌터" in name for name in out["planNames"]), out["planNames"])
        self.assertIn("서버·호스트", out["rejection"])
        self.assertIn("헌터", out["rejection"])
        self.assertIn("비서", out["rejection"])

    def test_briefing_idle_bots_exclude_host_runtimes(self) -> None:
        fleet = self.host_fleet()
        self.create_peer("PlainIdleBot")
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        briefing = payload["briefing"]
        idle_ids = {bot["id"] for bot in briefing["idle_bots"]}
        self.assertNotIn(fleet["host"], idle_ids)
        self.assertIn(fleet["hunter"], idle_ids)
        self.assertIn(fleet["assistant"], idle_ids)
        idle_names = {bot["name"] for bot in briefing["idle_bots"]}
        self.assertNotIn("OpenBot-Mac", idle_names)
        self.assertNotIn("OpenBot-Mac-agent-e7d1e4c4", idle_names)
        self.assertTrue(any("헌터" in name for name in idle_names), idle_names)

    def test_mission_auto_plan_never_assigns_a_host(self) -> None:
        fleet = self.host_fleet()
        status, payload = self.request("POST", "/api/hubbot/missions", {"goal": "결제 화면 개선, 알림 문구 정리"})
        self.assertEqual(status, 201, payload)
        mission = payload["mission"]
        assignees = [step["assignee_id"] for step in mission["steps"]]
        self.assertNotIn(fleet["host"], assignees)
        self.assertEqual(set(assignees), {fleet["hunter"], fleet["assistant"]})
        self.assertEqual(len(assignees), 2)
        names = [step["assignee_name"] for step in mission["steps"]]
        self.assertTrue(all("agent-" not in name for name in names), names)
        self.assertTrue(any("헌터" in name for name in names), names)

    def test_mission_rejects_explicit_host_assignee_with_child_bots(self) -> None:
        fleet = self.host_fleet()
        status, payload = self.request(
            "POST",
            "/api/hubbot/missions",
            {"goal": "결제 화면 개선", "steps": [{"title": "결제 화면 개선", "assignee_id": fleet["host"]}]},
        )
        self.assertEqual(status, 400, payload)
        message = str(payload.get("message") or payload.get("error") or "")
        self.assertIn("OpenBot-Mac", message)
        self.assertIn("서버·호스트", message)
        self.assertIn("헌터", message)
        self.assertIn("비서", message)
        self.assertIn("배정", message)
        self.assertNotIn("OpenBot-Mac-agent-e7d1e4c4", message)
        # Nothing was persisted.
        status, listed = self.request("GET", "/api/hubbot/missions")
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["missions"], [])

    def test_mission_launch_rejects_a_host_assignee(self) -> None:
        fleet = self.host_fleet()
        status, payload = self.request("POST", "/api/hubbot/missions", {"goal": "결제 화면 개선"})
        self.assertEqual(status, 201, payload)
        mission = payload["mission"]
        # Simulate a mission draft that was persisted with a host assignee.
        self.sqlite_exec(
            "UPDATE hubbot_missions SET steps_json = ? WHERE id = ?",
            (
                json.dumps([
                    {
                        "index": 1,
                        "title": "결제 화면 개선",
                        "instruction": "화면 개선",
                        "assignee_id": fleet["host"],
                        "assignee_name": "OpenBot-Mac",
                        "task_id": None,
                        "room_id": "",
                        "status": "pending",
                        "latest_update": "",
                    }
                ]),
                mission["id"],
            ),
        )
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission['id']}/launch", {})
        self.assertEqual(status, 400, payload)
        self.assertIn("헌터", str(payload.get("message") or ""))
        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200, tasks)
        self.assertEqual(tasks["tasks"], [])


class WorkingBotWatchdogTests(HubBotOpsTestCase):
    """Gate: an actively working bot must never be flagged as 미응답 / 멈춤."""

    def _pending_message(self, human: str, bot: str, text: str = "상태 알려줘") -> int:
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": bot, "room_id": f"direct:{bot}", "text": text},
        )
        self.assertEqual(status, 201, payload)
        message_id = int(payload["id"])
        self.sqlite_exec(
            "UPDATE messages SET delivered = 1, from_kind = 'peer', "
            "sent_at = '2020-01-01T00:00:00.000Z' WHERE id = ?",
            (message_id,),
        )
        return message_id

    def _briefing(self) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        return payload["briefing"]

    def _set_activity(self, peer_id: str, activity: str, updated_at: str | None) -> None:
        self.sqlite_exec(
            "UPDATE peers SET activity = ?, activity_updated_at = ? WHERE id = ?",
            (activity, updated_at, peer_id),
        )

    def test_working_peer_with_fresh_heartbeat_is_not_unanswered(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("BusyBot")
        self._pending_message(human, bot)
        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self._set_activity(bot, "working", now_iso)

        briefing = self._briefing()
        self.assertEqual(briefing["unanswered_rooms"], [])
        scan = self.scan({"post_to_chat": False})
        self.assertEqual(scan["new_alerts_count"], 0)

        # Idle again -> the same pending message must surface.
        self._set_activity(bot, "idle", None)
        briefing = self._briefing()
        self.assertEqual(len(briefing["unanswered_rooms"]), 1)
        self.assertEqual(briefing["unanswered_rooms"][0]["peer_id"], bot)

    def test_stale_working_heartbeat_is_unanswered_again(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("DeadBusyBot")
        self._pending_message(human, bot)
        # `working` but the heartbeat is far older than stall_threshold_minutes.
        self._set_activity(bot, "working", "2020-01-01T00:00:00.000Z")
        briefing = self._briefing()
        self.assertEqual([room["peer_id"] for room in briefing["unanswered_rooms"]], [bot])

    def test_working_peer_without_activity_timestamp_is_not_excluded_forever(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("LegacyBusyBot")
        self._pending_message(human, bot)
        # Legacy rows have activity='working' but no activity_updated_at: the
        # freshness fallback must be last_seen so a dead bot still surfaces.
        self.sqlite_exec(
            "UPDATE peers SET activity = 'working', activity_updated_at = NULL, "
            "last_seen = '2020-01-01T00:00:00.000Z' WHERE id = ?",
            (bot,),
        )
        briefing = self._briefing()
        self.assertEqual([room["peer_id"] for room in briefing["unanswered_rooms"]], [bot])

    def test_bot_to_bot_peer_rooms_are_excluded_from_unanswered(self) -> None:
        bot_a = self.create_peer("ChatterBotA")
        bot_b = self.create_peer("ChatterBotB")
        status, sent = self.request(
            "POST",
            "/send-message",
            {"from_id": bot_a, "to_id": bot_b, "text": "봇끼리 상태 공유"},
        )
        self.assertEqual(status, 200, sent)
        self.sqlite_exec(
            "UPDATE messages SET delivered = 1, sent_at = '2020-01-01T00:00:00.000Z' "
            "WHERE to_id = ? AND COALESCE(room_id, '') LIKE 'peer:%'",
            (bot_b,),
        )
        briefing = self._briefing()
        self.assertEqual(briefing["unanswered_rooms"], [])
        self.assertEqual(self.scan({"post_to_chat": False})["new_alerts_count"], 0)

    def test_working_peer_on_in_progress_task_is_not_stalled(self) -> None:
        bot = self.create_peer("LongRunner")
        self.create_task("장시간 실행 업무", [bot], status="in_progress", dispatch=False)
        self.sqlite_exec("UPDATE tasks SET updated_at = '2020-01-01T00:00:00.000Z' WHERE id = 1")
        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self._set_activity(bot, "working", now_iso)

        briefing = self._briefing()
        self.assertEqual(briefing["stalled_tasks"], [])

        # Stale working heartbeat -> the task is genuinely stalled again.
        self._set_activity(bot, "working", "2020-01-01T00:00:00.000Z")
        briefing = self._briefing()
        self.assertEqual(len(briefing["stalled_tasks"]), 1)
        self.assertEqual(briefing["stalled_tasks"][0]["id"], 1)

    def test_stalled_freshness_falls_back_to_last_seen_without_activity_timestamp(self) -> None:
        # Exercised directly against the ops module: the live broker's presence
        # sweep rewrites `working` -> `idle` when activity_updated_at is absent,
        # so the last_seen fallback can only be proven at the unit boundary.
        script = f"""
import {{ Database }} from "bun:sqlite";
import {{ HubBotOps, ensureHubBotOpsSchema }} from "{OPS_PATH.resolve().as_uri()}";

const now = Date.now();
const fresh = new Date(now - 60_000).toISOString();
const stale = "2020-01-01T00:00:00.000Z";
const task = {{
  id: 7,
  title: "긴 작업",
  status: "in_progress",
  assignees: ["bot1"],
  room_id: "task:7",
  latest_update: "",
  updated_at: stale,
}};
const basePeer = {{
  id: "bot1",
  alias: "Bot",
  name: "Bot",
  kind: "peer",
  role: "bot",
  status: "online",
  activity: "working",
  active_tasks: 1,
  unanswered_count: 0,
  is_host_container: false,
}};
function briefingFor(peer) {{
  const host = {{
    listPeers() {{ return [peer]; }},
    listTasks() {{ return [task]; }},
    listPendingApprovals() {{ return []; }},
    listUnansweredRooms() {{ return []; }},
    postToHubChat() {{ return {{ id: 1, from_id: "hubbot", text: "", created_at: "" }}; }},
    broadcastSnapshot() {{}},
    getWatchdogConfig() {{ return {{ proactive_watchdog: true, stall_threshold_minutes: 15, watchdog_cooldown_minutes: 30 }}; }},
    createMissionTask() {{ return {{ task_id: 1, room_id: "task:1" }}; }},
  }};
  const db = new Database(":memory:");
  ensureHubBotOpsSchema(db);
  return new HubBotOps(db, host).computeBriefing(now).stalled_tasks.length;
}}
console.log(JSON.stringify({{
  freshLastSeenOnly: briefingFor({{ ...basePeer, activity_updated_at: null, last_seen: fresh }}),
  staleLastSeenOnly: briefingFor({{ ...basePeer, activity_updated_at: null, last_seen: stale }}),
  freshActivityStamp: briefingFor({{ ...basePeer, activity_updated_at: fresh, last_seen: stale }}),
  staleActivityStamp: briefingFor({{ ...basePeer, activity_updated_at: stale, last_seen: fresh }}),
  idlePeer: briefingFor({{ ...basePeer, activity: "idle", activity_updated_at: fresh, last_seen: fresh }}),
}}));
"""
        result = _run_bun_script(script)
        self.assertEqual(result["freshLastSeenOnly"], 0, result)
        self.assertEqual(result["staleLastSeenOnly"], 1, result)
        self.assertEqual(result["freshActivityStamp"], 0, result)
        self.assertEqual(result["staleActivityStamp"], 1, result)
        self.assertEqual(result["idlePeer"], 1, result)


class AnsweredOngoingTaskNotStalledTests(HubBotOpsTestCase):
    """Ongoing `in_progress` tasks the bot ALREADY answered are not 멈춤 의심.

    Humans own task completion, so an answered task stays `in_progress` until the
    human closes it. That must never light the 확인 필요 banner forever.
    """

    def _briefing(self) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        return payload["briefing"]

    def _fixture(self) -> dict[str, Any]:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("GrokBot")
        task = self.create_task("peers-bridge 홍보", [bot], status="in_progress", dispatch=False)
        return {"human": human, "bot": bot, "task_id": int(task["id"])}

    def _bot_reply(self, bot: str, human: str, task_id: int, text: str = "홍보 문구 초안 완료했습니다.") -> int:
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot, "to_id": human, "room_id": f"task:{task_id}", "text": text},
        )
        self.assertEqual(status, 201, payload)
        return int(payload["id"])

    def _idle_bot(self, bot: str) -> None:
        self.sqlite_exec(
            "UPDATE peers SET status = 'online', activity = 'idle', activity_updated_at = NULL WHERE id = ?",
            (bot,),
        )

    def _make_task_stale(self, task_id: int, minutes: int = 74) -> str:
        stale = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
        self.sqlite_exec("UPDATE tasks SET updated_at = ? WHERE id = ?", (stale, task_id))
        return stale

    def _last_update(self, task_id: int) -> dict[str, Any]:
        raw = self.sqlite_one("SELECT updates_json, responded_json, status FROM tasks WHERE id = ?", (task_id,))
        self.assertIsNotNone(raw)
        updates = json.loads(raw[0] or "[]")
        self.assertTrue(updates, raw)
        return updates[-1]

    def test_already_answered_ongoing_task_is_not_flagged_as_stalled(self) -> None:
        ids = self._fixture()
        self._bot_reply(ids["bot"], ids["human"], ids["task_id"])
        self._idle_bot(ids["bot"])
        self._make_task_stale(ids["task_id"])

        last = self._last_update(ids["task_id"])
        self.assertEqual(last["kind"], "reply")
        self.assertEqual(last["by"], ids["bot"])
        # The task intentionally stays open until the human closes it.
        self.assertEqual(self.sqlite_one("SELECT status FROM tasks WHERE id = ?", (ids["task_id"],))[0], "in_progress")

        briefing = self._briefing()
        self.assertEqual(briefing["stalled_tasks"], [], briefing)
        self.assertEqual(briefing["needs_you_count"], 0, briefing)
        self.assertEqual(briefing["unanswered_rooms"], [], briefing)
        scan = self.scan({"post_to_chat": False})
        self.assertEqual(scan["new_alerts_count"], 0, scan)

    def test_human_followup_without_reply_is_flagged_again(self) -> None:
        ids = self._fixture()
        self._bot_reply(ids["bot"], ids["human"], ids["task_id"])
        self._idle_bot(ids["bot"])
        self._make_task_stale(ids["task_id"])
        self.assertEqual(self._briefing()["stalled_tasks"], [])

        status, payload = self.request(
            "POST",
            f"/api/tasks/{ids['task_id']}/followup",
            {"from_id": ids["human"], "text": "그 카피 좀 더 짧게 다시 써주세요"},
        )
        self.assertEqual(status, 201, payload)
        # The follow-up is dispatched but the bot does not answer for >15m.
        self.sqlite_exec(
            "UPDATE messages SET delivered = 1, from_kind = 'peer', sent_at = '2020-01-01T00:00:00.000Z' "
            "WHERE room_id = ? AND from_id = ?",
            (f"task:{ids['task_id']}", ids["human"]),
        )
        self._make_task_stale(ids["task_id"])

        last = self._last_update(ids["task_id"])
        self.assertEqual(last["kind"], "followup")

        briefing = self._briefing()
        self.assertEqual(len(briefing["stalled_tasks"]), 1, briefing)
        self.assertEqual(briefing["stalled_tasks"][0]["id"], ids["task_id"])
        self.assertEqual(briefing["stalled_tasks"][0]["room_id"], f"task:{ids['task_id']}")
        self.assertGreaterEqual(briefing["needs_you_count"], 1, briefing)

    def test_replied_task_with_stale_working_bot_is_still_flagged(self) -> None:
        # A genuinely hung mid-turn bot (`working` with a heartbeat older than the
        # stall threshold) stays stalled even after an earlier reply. Proven at the
        # ops-module boundary: the live broker's presence sweep rewrites stale
        # `working` to `idle` before the next briefing.
        script = f"""
import {{ Database }} from "bun:sqlite";
import {{ HubBotOps, ensureHubBotOpsSchema }} from "{OPS_PATH.resolve().as_uri()}";

const now = Date.now();
const stale = "2020-01-01T00:00:00.000Z";
const fresh = new Date(now - 60_000).toISOString();
const baseTask = {{
  id: 3,
  title: "peers-bridge 홍보",
  status: "in_progress",
  assignees: ["bot1"],
  room_id: "task:3",
  latest_update: "홍보 문구 초안 완료했습니다.",
  updated_at: stale,
}};
const repliedTask = {{
  ...baseTask,
  last_update_kind: "reply",
  last_update_by: "bot1",
  responded: ["bot1"],
  has_unanswered_human_message: false,
}};
const basePeer = {{
  id: "bot1",
  alias: "Grok Bot",
  name: "Grok Bot",
  kind: "peer",
  role: "bot",
  status: "online",
  activity: "idle",
  active_tasks: 0,
  unanswered_count: 0,
  is_host_container: false,
}};
function stalled(task, peer) {{
  const host = {{
    listPeers() {{ return [peer]; }},
    listTasks() {{ return [task]; }},
    listPendingApprovals() {{ return []; }},
    listUnansweredRooms() {{ return []; }},
    postToHubChat() {{ return {{ id: 1, from_id: "hubbot", text: "", created_at: "" }}; }},
    broadcastSnapshot() {{}},
    getWatchdogConfig() {{ return {{ proactive_watchdog: true, stall_threshold_minutes: 15, watchdog_cooldown_minutes: 30 }}; }},
    createMissionTask() {{ return {{ task_id: 1, room_id: "task:1" }}; }},
  }};
  const db = new Database(":memory:");
  ensureHubBotOpsSchema(db);
  return new HubBotOps(db, host).computeBriefing(now).stalled_tasks.length;
}}
console.log(JSON.stringify({{
  answeredReply: stalled(repliedTask, {{ ...basePeer }}),
  answeredAdminNote: stalled(
    {{ ...baseTask, last_update_kind: "note", last_update_by: "dashboard", responded: ["bot1"], has_unanswered_human_message: false }},
    {{ ...basePeer }},
  ),
  humanFollowup: stalled(
    {{ ...baseTask, last_update_kind: "followup", last_update_by: "human1", responded: [], has_unanswered_human_message: true }},
    {{ ...basePeer }},
  ),
  answeredButUnansweredHumanMessage: stalled(
    {{ ...repliedTask, has_unanswered_human_message: true }},
    {{ ...basePeer }},
  ),
  answeredButStaleWorking: stalled(
    repliedTask,
    {{ ...basePeer, activity: "working", activity_updated_at: stale, last_seen: stale }},
  ),
  answeredButFreshWorking: stalled(
    repliedTask,
    {{ ...basePeer, activity: "working", activity_updated_at: fresh, last_seen: fresh }},
  ),
  noReplyYet: stalled(
    {{ ...baseTask, last_update_kind: "created", last_update_by: "human1", responded: [] }},
    {{ ...basePeer }},
  ),
}}));
"""
        result = _run_bun_script(script)
        self.assertEqual(result["answeredReply"], 0, result)
        self.assertEqual(result["answeredAdminNote"], 0, result)
        self.assertEqual(result["humanFollowup"], 1, result)
        self.assertEqual(result["answeredButUnansweredHumanMessage"], 1, result)
        self.assertEqual(result["answeredButStaleWorking"], 1, result)
        self.assertEqual(result["answeredButFreshWorking"], 0, result)
        self.assertEqual(result["noReplyYet"], 1, result)


class WatchdogGlobalQuietTests(HubBotOpsTestCase):
    """Global quiet window: a burst of *brand-new* signals still cannot page
    the CEO more often than HUBBOT_WATCHDOG_GLOBAL_COOLDOWN_MINUTES."""

    env_overrides = {
        "HUBBOT_WATCHDOG_GLOBAL_COOLDOWN_MINUTES": "30",
        "HUBBOT_WATCHDOG_COOLDOWN_MINUTES": "240",
    }

    def test_brand_new_alert_within_global_quiet_window_is_held_until_forced(self) -> None:
        bot = self.create_peer("QuietBot")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = 'socket hang up' WHERE id = ?",
            (bot,),
        )
        first = self.scan()
        self.assertTrue(first["posted"])
        self.assertEqual(first["new_alerts_count"], 1)
        self.assertEqual(len(self.messages()), 1)

        # A brand-new, never-seen signal (fresh approval) lands inside the window.
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": bot, "title": "새 승인", "summary": "확인 필요"},
        )
        self.assertEqual(status, 201, payload)

        held = self.scan()
        self.assertFalse(held["posted"], held)
        self.assertGreaterEqual(held["new_alerts_count"], 1)
        self.assertIsNone(held["message"])
        # Suppression must NOT consume the alert: the first post plus the card HubBot fronted.
        self.assertEqual(len(self.messages()), 2)

        forced = self.scan({"force": True})
        self.assertTrue(forced["posted"], forced)
        self.assertGreaterEqual(forced["new_alerts_count"], 1)
        self.assertEqual(len(self.messages()), 3)


class WatchdogHeaderCountTests(HubBotOpsTestCase):
    """The header count must match the bullets below it.

    This gate is about the *per-alert* cooldown differential (one cooled-down
    alert + one fresh alert in the same scan), so the global quiet window is
    disabled here; `WatchdogGlobalQuietTests` covers the window itself.
    """

    env_overrides = {"HUBBOT_WATCHDOG_GLOBAL_COOLDOWN_MINUTES": "0"}

    def test_watchdog_header_count_matches_displayed_fresh_alerts(self) -> None:
        bot = self.create_peer("HeaderBot")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = 'socket hang up' WHERE id = ?",
            (bot,),
        )
        first = self.scan()
        self.assertTrue(first["posted"])
        self.assertEqual(first["new_alerts_count"], 1)

        # A second, brand-new signal while the first is still cooling down.
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": bot, "title": "새 승인", "summary": "확인 필요"},
        )
        self.assertEqual(status, 201, payload)

        second = self.scan()
        self.assertTrue(second["posted"])
        self.assertEqual(second["new_alerts_count"], 1)
        # needs_you_count still counts BOTH signals for snapshot/briefing callers.
        self.assertEqual(second["briefing"]["needs_you_count"], 2)
        text = second["message"]["text"]
        header = next(line for line in text.splitlines() if line.startswith("🐝"))
        bullets = [line for line in text.splitlines() if line.startswith("• ") and "그 외" not in line]
        self.assertIn("1건이에요", header)
        self.assertEqual(len(bullets), 1, text)


class DoneTaskHistoryAndHideToolsTests(HubBotOpsTestCase):
    """HubBot must see done-task history and be able to hide finished task rooms."""

    def _use_mock_llm(self, mock: MockLLMServer, *, confirm_before_action: bool) -> None:
        status, payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-hubbot-done-tasks-123456",
                "base_url": mock.base_url,
                "model": "gpt-test",
                "confirm_before_action": confirm_before_action,
            }
        )
        self.assertEqual(status, 200, payload)

    def _mock(self, responses: list[dict[str, Any]]) -> MockLLMServer:
        mock = MockLLMServer(responses=responses)
        self.mock_servers.append(mock)
        return mock

    def _hidden_room_ids(self) -> list[str]:
        status, payload = self.request("GET", "/api/rooms/hidden")
        self.assertEqual(status, 200, payload)
        return list(payload.get("hidden_room_ids") or [])

    def _tool_result(self, mock: MockLLMServer, index: int) -> str:
        body = mock.requests[index]
        messages = body.get("messages") or []
        tool_messages = [msg for msg in messages if msg.get("role") == "tool"]
        self.assertTrue(tool_messages, body)
        return str(tool_messages[-1].get("content") or "")
class LLMTimeoutDefaultsTests(unittest.TestCase):
    """Static contracts for the HubBot LLM timeout budget and fallback notice.

    Raising the default to 120s must not touch the 20s connectivity probe, and a
    timeout must never be reported as a broken AI connection. These are source
    contracts across hubbot_auth.ts and the Rust
    engine/config SSOT (voice timeout default).
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.auth_source = (REPO_ROOT / "hubbot_auth.ts").read_text(encoding="utf-8")
        cls.rust_config_source = (
            REPO_ROOT / "services/hubbot-rust/crates/hubbot-rig/src/config.rs"
        ).read_text(encoding="utf-8")
        cls.rust_engine_source = (
            REPO_ROOT / "services/hubbot-rust/crates/hubbot-rig/src/engine.rs"
        ).read_text(encoding="utf-8")

    def test_default_llm_timeout_constant_is_120_seconds(self) -> None:
        self.assertIn("export const HUBBOT_LLM_TIMEOUT_DEFAULT_MS = 120_000;", self.auth_source)
        self.assertIn(
            "const timeoutMs = opts.timeoutMs ?? HUBBOT_LLM_TIMEOUT_DEFAULT_MS;",
            self.auth_source,
        )
        self.assertNotIn("opts.timeoutMs ?? 45_000", self.auth_source)

    def test_voice_calls_use_a_non_aborting_90_second_budget(self) -> None:
        # Voice turns are non-aborting: a generous 90s budget keeps real work
        # (Rust job, long TTS/LLM stages) from being killed at 30s mid-turn.
        self.assertIn("export const HUBBOT_VOICE_LLM_TIMEOUT_MS = 90_000;", self.auth_source)
        self.assertIn(
            "pub const DEFAULT_VOICE_LLM_HTTP_TIMEOUT_MS: u64 = 90_000;",
            self.rust_config_source,
        )
        self.assertIn(
            "client.with_timeout(Duration::from_millis(DEFAULT_VOICE_LLM_HTTP_TIMEOUT_MS))",
            self.rust_engine_source,
        )

    def test_connection_probe_keeps_its_own_20_second_budget(self) -> None:
        self.assertIn("{ timeoutMs: 20_000, ...opts }", self.auth_source)
        probe_index = self.auth_source.index("export async function testHubBotConnection")
        probe_body = self.auth_source[probe_index:]
        self.assertIn("timeoutMs: 20_000", probe_body)
        self.assertNotIn("HUBBOT_LLM_TIMEOUT_DEFAULT_MS", probe_body.split("return {", 1)[0])

    def test_fetch_abort_becomes_an_explicit_timeout_error(self) -> None:
        self.assertIn("name === \"AbortError\"", self.auth_source)
        self.assertIn("/aborted/i.test(message)", self.auth_source)
        self.assertIn("(timeout)`", self.auth_source)
WATCHDOG_BACKGROUND_VERDICT_SCRIPT = """
import { parseWatchdogBackgroundVerdict } from __ENGINE_PATH__;

const cases = [
  "",
  "   \\n ",
  "[SILENT]",
  "silent",
  "  NO_ALERT  ",
  "[no_alert]",
  "[SILENT] — 이미 최근 대화에서 다룬 내용입니다",
  "결제봇 API가 503으로 끊겼어요. 재시작이 필요합니다.",
  "확인이 필요한 항목이 하나 있어요: 결제봇 API 끊김",
];
console.log(JSON.stringify(cases.map((raw) => parseWatchdogBackgroundVerdict(raw))));
"""


WATCHDOG_BACKGROUND_OPS_SCRIPT = """
import { Database } from "bun:sqlite";
import { HubBotOps, ensureHubBotOpsSchema } from __OPS_PATH__;

const db = new Database(":memory:");
ensureHubBotOpsSchema(db);

const peer = {
  id: "bot1",
  alias: "BrokenBot",
  name: "BrokenBot",
  kind: "peer",
  role: "bot",
  status: "online",
  activity: "idle",
  backend_status: "degraded",
  backend_error: "socket hang up",
  active_tasks: 0,
  unanswered_count: 0,
};

function stateRef(initial) {
  let current = initial;
  return { get: () => current, set: (value) => { current = value; } };
}

function makeOps(ref, chat) {
  const host = {
    listPeers: () => [peer],
    listTasks: () => [],
    listPendingApprovals: () => [],
    listUnansweredRooms: () => [],
    postToHubChat: (text) => {
      chat.push(text);
      return { id: chat.length, from_id: "hubbot", text, created_at: "" };
    },
    broadcastSnapshot: () => {},
    getWatchdogConfig: () => ({
      proactive_watchdog: true,
      stall_threshold_minutes: 15,
      watchdog_cooldown_minutes: 240,
      watchdog_global_cooldown_minutes: 0,
    }),
    createMissionTask: () => ({ task_id: 1, room_id: "task:1" }),
    getWatchdogState: () => ref.get(),
    saveWatchdogState: (state) => ref.set(state),
  };
  return new HubBotOps(db, host);
}

// (1) A non-posting scan returns the fresh signals but writes nothing to chat.
const refA = stateRef({ cooldowns: {}, last_post_at: 0 });
const chatA = [];
const opsA = makeOps(refA, chatA);
const scanNoPost = opsA.runWatchdogScan({ post_to_chat: false, force: false });
const handled = opsA.markWatchdogAlertsHandled(scanNoPost.fresh_alerts.map((alert) => alert.key));
const savedAfterHandled = refA.get();
const scanAfterHandled = opsA.runWatchdogScan({ post_to_chat: false, force: false });

// (2) A brand-new instance (broker restart) hydrates the persisted cooldowns.
const refB = stateRef(savedAfterHandled);
const chatB = [];
const opsB = makeOps(refB, chatB);
const scanAfterRestart = opsB.runWatchdogScan({ post_to_chat: false, force: false });
const postAfterRestart = opsB.runWatchdogScan({ post_to_chat: true, force: false });

// (3) Explicit `record_cooldowns` stamps without posting (autonomous contract).
const refC = stateRef({ cooldowns: {}, last_post_at: 0 });
const chatC = [];
const opsC = makeOps(refC, chatC);
const scanRecord = opsC.runWatchdogScan({ post_to_chat: false, record_cooldowns: true });
const savedRecord = refC.get();
const scanRecordedAgain = opsC.runWatchdogScan({ post_to_chat: false, force: false });

// (4) Stale (>24h) persisted entries are pruned on save.
const staleStamp = Date.now() - 25 * 60 * 60_000;
const refD = stateRef({ cooldowns: { "approval:9": staleStamp }, last_post_at: 0 });
const chatD = [];
const opsD = makeOps(refD, chatD);
const scanStale = opsD.runWatchdogScan({ post_to_chat: false, force: false });
opsD.markWatchdogAlertsHandled(["degraded:bot1"]);
const savedPruned = refD.get();

// (5) The mechanical 1단계 path still posts and stamps in one scan.
const refE = stateRef({ cooldowns: {}, last_post_at: 0 });
const chatE = [];
const opsE = makeOps(refE, chatE);
const postedScan = opsE.runWatchdogScan({ post_to_chat: true, force: false });
const savedPosted = refE.get();

console.log(JSON.stringify({
  scanNoPost: {
    posted: scanNoPost.posted,
    message: scanNoPost.message,
    new_alerts_count: scanNoPost.new_alerts_count,
    fresh_alerts: scanNoPost.fresh_alerts,
    briefing_needs_you: scanNoPost.briefing.needs_you_count,
    chatCount: chatA.length,
  },
  handled,
  savedAfterHandled,
  scanAfterHandled: { fresh_alerts: scanAfterHandled.fresh_alerts, posted: scanAfterHandled.posted },
  scanAfterRestart: { fresh_alerts: scanAfterRestart.fresh_alerts, posted: scanAfterRestart.posted },
  postAfterRestart: { posted: postAfterRestart.posted, fresh_alerts: postAfterRestart.fresh_alerts, chatCount: chatB.length },
  scanRecord: { posted: scanRecord.posted, message: scanRecord.message, fresh_alerts: scanRecord.fresh_alerts },
  chatRecordCount: chatC.length,
  savedRecord,
  scanRecordedAgain: scanRecordedAgain.fresh_alerts,
  scanStale: { fresh_alerts: scanStale.fresh_alerts, posted: scanStale.posted },
  savedPruned,
  postedScan: { posted: postedScan.posted, text: postedScan.message ? postedScan.message.text : "", fresh_alerts: postedScan.fresh_alerts },
  savedPosted,
}));
"""


class WatchdogAutonomousBackgroundTests(HubBotOpsTestCase):
    """Autonomous ticks triage through the Rust sidecar: never the mechanical template."""

    env_overrides = {
        "HUBBOT_WATCHDOG_INTERVAL_MS": "150",
        "HUBBOT_WATCHDOG_GLOBAL_COOLDOWN_MINUTES": "0",
        "HUBBOT_WATCHDOG_COOLDOWN_MINUTES": "240",
    }
    MECHANICAL_TEMPLATE = "🐝 확인이 필요한 항목"

    def setUp(self) -> None:
        # 3A-2b final cutover: the background watchdog triage is rust-only, so
        # these tests drive a mock peers-hubbot sidecar instead of the TS engine.
        self.rust = _MockRustSidecarServer()
        self.env_overrides = {
            **type(self).env_overrides,
            "HUBBOT_RUST_URL": self.rust.base_url,
            "HUBBOT_RUST_TIMEOUT_MS": "3000",
        }
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()
        self.rust.close()

    def _use_mock_llm(self, mock: MockLLMServer) -> dict[str, Any]:
        # The mock LLM only exists to switch the hub into autonomous mode; the
        # rust-only runtime must never call it directly.
        status, payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-hubbot-bg-watchdog-123456",
                "base_url": mock.base_url,
                "model": "gpt-test",
                "confirm_before_action": False,
            }
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["mode"], "autonomous")
        return payload

    def _degraded_bot(self) -> str:
        bot = self.create_peer("BrokenBot")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = 'socket hang up' WHERE id = ?",
            (bot,),
        )
        return bot

    def _watchdog_state(self) -> dict[str, Any]:
        row = self.sqlite_one(
            "SELECT value FROM hub_settings WHERE key = 'hubbot_watchdog_state_json'",
        )
        self.assertIsNotNone(row, "watchdog cooldown state was never persisted")
        return json.loads(str(row[0]))

    def _restart_broker(self) -> None:
        self._stop_broker()
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(self._health_ok, timeout=15.0, description="broker restart health")

    def test_silent_verdict_never_posts_and_cooldowns_survive_restart(self) -> None:
        mock = MockLLMServer(responses=[_openai_text("[SILENT]")])
        self.mock_servers.append(mock)
        self._use_mock_llm(mock)
        bot = self._degraded_bot()

        # The background tick must actually reach the Rust sidecar (proving
        # triage ran) and never the broker-internal LLM...
        _wait_for(lambda: self.rust.triages, timeout=10.0, description="background triage rust call")
        self.assertEqual(mock.requests, [], "rust-only runtime must never call the LLM directly")
        # ...and then stay absolutely quiet in the operator's chat room.
        time.sleep(0.5)
        self.assertEqual(self.messages(), [])

        state = self._watchdog_state()
        self.assertIn(f"degraded:{bot}", state["cooldowns"])

        # Broker restart must never reset the cooldown and re-spam the alert.
        self._restart_broker()
        time.sleep(0.8)
        self.assertEqual(self.messages(), [])
        status, scan = self.request("POST", "/api/hubbot/watchdog/scan", {"post_to_chat": False})
        self.assertEqual(status, 200, scan)
        self.assertEqual(scan["fresh_alerts"], [])
        # The signal itself is still visible to HubBot's autonomous watch:
        # it moved out of the human-only `needs_you_count` into `ops_watch_count`.
        self.assertEqual(scan["briefing"]["mode"], "autonomous")
        self.assertEqual(scan["briefing"]["needs_you_count"], 0)
        self.assertGreaterEqual(scan["briefing"]["ops_watch_count"], 1)
        self.assertEqual([b["id"] for b in scan["briefing"]["degraded_bots"]], [bot])
        self.assertEqual(self.messages(), [])

    def test_contextual_verdict_posts_one_natural_note_not_the_template(self) -> None:
        note = "결제봇 API가 503으로 끊겼어요. 재시작이 필요합니다."
        self.rust.watchdog_payload = {"ok": True, "silent": False, "text": note}
        mock = MockLLMServer(responses=[_openai_text(note)])
        self.mock_servers.append(mock)
        self._use_mock_llm(mock)
        bot = self._degraded_bot()

        message = _wait_for(
            lambda: next((m for m in self.messages() if m["from_id"] == "hubbot"), None),
            timeout=10.0,
            description="contextual background watchdog note",
        )
        self.assertEqual(message["text"], note)
        time.sleep(0.5)
        room = self.messages()
        self.assertEqual(len(room), 1, room)
        self.assertNotIn(self.MECHANICAL_TEMPLATE, room[0]["text"])
        self.assertNotIn("[선택지]", room[0]["text"])
        self.assertEqual(mock.requests, [], "rust-only runtime must never call the LLM directly")
        self.assertIn(f"degraded:{bot}", self._watchdog_state()["cooldowns"])

    def test_llm_failure_on_background_tick_stays_silent(self) -> None:
        # A broken LLM endpoint (HTTP 500) must never fall back to the template.
        mock = MockLLMServer(responses=[])
        mock.close()
        status, payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-hubbot-bg-watchdog-broken-123456",
                "base_url": mock.base_url,
                "model": "gpt-test",
                "confirm_before_action": False,
            }
        )
        self.assertEqual(status, 200, payload)
        bot = self._degraded_bot()
        time.sleep(2.5)
        self.assertEqual(self.messages(), [])
        self.assertIn(f"degraded:{bot}", self._watchdog_state()["cooldowns"])


class WatchdogStage1TimerTests(HubBotOpsTestCase):
    """Without an LLM the deterministic 1단계 alert path keeps working."""

    env_overrides = {
        "HUBBOT_WATCHDOG_INTERVAL_MS": "150",
        "HUBBOT_WATCHDOG_GLOBAL_COOLDOWN_MINUTES": "0",
        "HUBBOT_WATCHDOG_COOLDOWN_MINUTES": "240",
    }

    def test_timer_posts_mechanical_alert_once_and_persists_cooldown(self) -> None:
        bot = self.create_peer("Stage1Bot")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = 'socket hang up' WHERE id = ?",
            (bot,),
        )
        message = _wait_for(
            lambda: next((m for m in self.messages() if m["from_id"] == "hubbot"), None),
            timeout=10.0,
            description="mechanical stage1 watchdog alert",
        )
        self.assertIn("🐝 확인이 필요한 항목 1건이에요.", message["text"])
        self.assertIn("[선택지]", message["text"])

        row = self.sqlite_one(
            "SELECT value FROM hub_settings WHERE key = 'hubbot_watchdog_state_json'",
        )
        self.assertIsNotNone(row)
        state = json.loads(str(row[0]))
        self.assertIn(f"degraded:{bot}", state["cooldowns"])
        self.assertGreater(state["last_post_at"], 0)

        # Restarting the broker inside the 4h cooldown must not re-post.
        self._stop_broker()
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(self._health_ok, timeout=15.0, description="broker restart health")
        time.sleep(0.8)
        self.assertEqual(len(self.messages()), 1)
        status, scan = self.request("POST", "/api/hubbot/watchdog/scan", {"post_to_chat": False})
        self.assertEqual(status, 200, scan)
        self.assertEqual(scan["fresh_alerts"], [])
        self.assertEqual(scan["new_alerts_count"], 0)
        self.assertEqual(len(self.messages()), 1)


class _SupersedeLLMServer:
    """OpenAI-compatible server whose first turn is deliberately slow.

    The slow response is what a superseded HubBot turn would previously post
    late; the fast response is the turn the operator actually waits for.
    """

    def __init__(self) -> None:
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
                    outer.requests.append(body)
                messages = body.get("messages") if isinstance(body, dict) else None
                last_user = ""
                if isinstance(messages, list):
                    for message in messages:
                        if isinstance(message, dict) and message.get("role") == "user":
                            last_user = str(message.get("content") or "")
                if "첫 번째 질문" in last_user:
                    time.sleep(3.0)
                    text = "첫 번째 느린 답변입니다."
                else:
                    time.sleep(0.05)
                    text = "두 번째 빠른 답변입니다."
                encoded = json.dumps(_openai_text(text)).encode("utf-8")
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers()
                    self.wfile.write(encoded)
                except (BrokenPipeError, ConnectionResetError):
                    return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}/v1"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class ConcurrentTurnAndVoiceTests(HubBotOpsTestCase):
    """Per-room single-flight turns + natural spoken voice replies.

    3A-2b final cutover: turns are answered by a mock Rust sidecar (the TS
    engine is gone); single-flight/supersede and voice sanitization are
    broker-side contracts under test here.
    """

    def setUp(self) -> None:
        self.rust = _MockRustSidecarServer()
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.rust.base_url,
            "HUBBOT_RUST_TIMEOUT_MS": "6000",
        }
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()
        self.rust.close()

    def _use_llm(self, base_url: str) -> None:
        # Only exists to switch the hub into autonomous mode; never called.
        status, payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-hubbot-turns-123456",
                "base_url": base_url,
                "model": "gpt-test",
            }
        )
        self.assertEqual(status, 200, payload)

    def test_slow_turn_is_aborted_and_posts_nothing(self) -> None:
        server = _SupersedeLLMServer()
        self.mock_servers.append(server)  # type: ignore[arg-type]
        self._use_llm(server.base_url)

        def payload_fn(body: dict[str, Any]) -> dict[str, Any]:
            text = str(body.get("text") or "")
            if "첫 번째 질문" in text:
                return {"ok": True, "text": "첫 번째 느린 답변입니다."}
            return {"ok": True, "text": "두 번째 빠른 답변입니다."}

        def delay_fn(body: dict[str, Any]) -> float:
            return 3.0 if "첫 번째 질문" in str(body.get("text") or "") else 0.05

        self.rust.turn_payload_fn = payload_fn
        self.rust.delay_fn = delay_fn
        human = self.create_peer("ceo", role="human")

        first_id = self.send_to_hubbot(human, "첫 번째 질문")
        time.sleep(0.4)
        second_id = self.send_to_hubbot(human, "두 번째 질문")

        reply = self.wait_hub_reply(second_id, timeout=10.0)
        self.assertIn("두 번째 빠른 답변", reply["text"])
        # Give the abandoned sidecar call time to land if the abort never happened.
        time.sleep(3.5)

        replies = [m for m in self.messages() if m.get("from_id") == "hubbot"]
        self.assertEqual([m.get("reply_to_id") for m in replies], [second_id])
        self.assertFalse(any(m.get("reply_to_id") == first_id for m in replies))
        joined = "\n".join(str(m.get("text") or "") for m in replies)
        self.assertNotIn("첫 번째 느린 답변", joined)
        self.assertNotIn("제한 시간을 초과", joined)
        self.assertNotIn("1단계 기본 모드", joined)
        self.assertEqual(server.requests, [], "rust-only runtime must never call the LLM directly")

    def test_voice_prompt_is_spoken_and_explicit_false_overrides_ttl(self) -> None:
        card_only = (
            "**상태** 좋아요.\n"
            "```\n```hubbot-card\n"
            "{\"title\":\"상태\",\"callout\":{\"tone\":\"warn\",\"title\":\"주의\",\"body\":\"결제봇 확인 필요\"}}\n"
            "```\n```\n[선택지]\n- 현황 보기"
        )
        server = MockLLMServer(responses=[_openai_text("unused")])
        self.mock_servers.append(server)
        self._use_llm(server.base_url)

        def payload_fn(body: dict[str, Any]) -> dict[str, Any]:
            # The sidecar answers a markdown card for the voice turn and plain
            # text for the follow-up text turn.
            if body.get("voice_call") is True:
                return {"ok": True, "text": card_only}
            return {"ok": True, "text": "텍스트 모드 답변입니다."}

        self.rust.turn_payload_fn = payload_fn
        human = self.create_peer("ceo", role="human")

        # A voice call starts the 30-min server-side TTL.
        status, payload = self.request("POST", "/api/voice/call/token", {"peer_id": "hubbot"})
        self.assertEqual(status, 200, payload)

        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "음성 질문", "voice_call": True},
        )
        self.assertEqual(status, 201, payload)
        voice_reply = self.wait_hub_reply(int(payload["id"]))
        self.assertIn("상태 좋아요", voice_reply["text"])
        for forbidden in ("hubbot-card", "[선택지]", "**", "```"):
            self.assertNotIn(forbidden, voice_reply["text"])

        # The voice turn reached the sidecar flagged as a voice call.
        self.assertTrue(self.rust.turns, self.rust.turns)
        self.assertIs(self.rust.turns[0]["voice_call"], True)

        # Explicit voice_call=false must beat the lingering voice-call TTL.
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "텍스트 질문", "voice_call": False},
        )
        self.assertEqual(status, 201, payload)
        text_reply = self.wait_hub_reply(int(payload["id"]))
        self.assertIn("텍스트 모드 답변입니다", text_reply["text"])
        self.assertGreaterEqual(len(self.rust.turns), 2, self.rust.turns)
        self.assertIs(self.rust.turns[1]["voice_call"], False)
        self.assertEqual(server.requests, [], "rust-only runtime must never call the LLM directly")

    def test_plain_message_after_voice_token_runs_in_text_mode(self) -> None:
        # After POST /api/voice/call/token the 30-min server-side TTL is active,
        # but a plain /api/messages WITHOUT voice_call (Web/Mobile style) must
        # stay in text mode — only an explicit voice_call: true wins.
        server = MockLLMServer(responses=[_openai_text("unused")])
        self.mock_servers.append(server)
        self._use_llm(server.base_url)
        self.rust.turn_payloads = [{"ok": True, "text": "텍스트 모드 답변입니다."}]
        human = self.create_peer("ceo", role="human")

        status, payload = self.request("POST", "/api/voice/call/token", {"peer_id": "hubbot"})
        self.assertEqual(status, 200, payload)

        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "텍스트 질문"},
        )
        self.assertEqual(status, 201, payload)
        reply = self.wait_hub_reply(int(payload["id"]))
        self.assertIn("텍스트 모드 답변입니다", reply["text"])
        # The sidecar saw a plain text turn (voice_call omitted -> false).
        self.assertEqual(len(self.rust.turns), 1, self.rust.turns)
        self.assertIs(self.rust.turns[0]["voice_call"], False)
        self.assertEqual(server.requests, [], "rust-only runtime must never call the LLM directly")


class RapidMessageCoalescingTests(HubBotOpsTestCase):
    """Rapid multi-bubble text turns are coalesced (Hermes turn-lease debounce).

    Legacy tests pin HUBBOT_INPUT_COALESCE_MS=0; these subclasses spawn the
    broker with the env var UNSET (production 700ms default) or explicitly
    400ms to exercise the real debounce path. 3A-2b final cutover: the merged
    turn is delivered to a mock Rust sidecar instead of the TS engine.
    """

    hubbot_input_coalesce_env: str | None = None

    def setUp(self) -> None:
        self.rust = _MockRustSidecarServer()
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.rust.base_url,
            "HUBBOT_RUST_TIMEOUT_MS": "6000",
        }
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()
        self.rust.close()

    def _use_llm(self, base_url: str) -> None:
        # Only exists to switch the hub into autonomous mode; never called.
        status, payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-hubbot-coalesce-123456",
                "base_url": base_url,
                "model": "gpt-test",
            }
        )
        self.assertEqual(status, 200, payload)

    def _turn_texts(self) -> list[str]:
        return [str(body.get("text") or "") for body in self.rust.turns]

    def test_two_rapid_bubbles_merge_into_one_turn(self) -> None:
        self.rust.turn_payloads = [{"ok": True, "text": "합친 답변입니다."}]
        server = MockLLMServer(responses=[_openai_text("unused")])
        self.mock_servers.append(server)
        self._use_llm(server.base_url)
        human = self.create_peer("ceo", role="human")

        first_id = self.send_to_hubbot(human, "첫 번째 버블")
        time.sleep(0.1)
        second_id = self.send_to_hubbot(human, "두 번째 버블")

        reply = self.wait_hub_reply(second_id, timeout=15.0)
        self.assertIn("합친 답변입니다", reply["text"])

        # EXACTLY 1 sidecar turn, containing BOTH bubbles joined by a newline.
        self.assertEqual(len(self.rust.turns), 1, self.rust.turns)
        self.assertIn("첫 번째 버블\n두 번째 버블", self._turn_texts()[0])
        self.assertEqual(server.requests, [], "rust-only runtime must never call the LLM directly")

        # EXACTLY 1 HubBot reply, anchored to bubble 2's id.
        replies = [m for m in self.messages() if m.get("from_id") == "hubbot"]
        self.assertEqual([m.get("reply_to_id") for m in replies], [second_id])
        self.assertFalse(any(m.get("reply_to_id") == first_id for m in replies))

    def test_voice_call_bypasses_debounce_immediately(self) -> None:
        self.rust.turn_payloads = [{"ok": True, "text": "음성 모드 답변입니다."}]
        server = MockLLMServer(responses=[_openai_text("unused")])
        self.mock_servers.append(server)
        self._use_llm(server.base_url)
        human = self.create_peer("ceo", role="human")

        # A text bubble opens the debounce window...
        self.send_to_hubbot(human, "버퍼된 텍스트 질문")
        time.sleep(0.05)
        sent_at = time.monotonic()
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "지금 상태 어때", "voice_call": True},
        )
        self.assertEqual(status, 201, payload)
        voice_id = int(payload["id"])

        reply = self.wait_hub_reply(voice_id, timeout=15.0)
        self.assertIn("음성 모드 답변입니다", reply["text"])

        # EXACTLY 1 sidecar turn: the voice turn itself, NOT merged with the
        # pending text bubble and NOT delayed behind the 700ms debounce.
        self.assertEqual(len(self.rust.turns), 1, self.rust.turns)
        final_user = self._turn_texts()[-1]
        self.assertIn("지금 상태 어때", final_user)
        self.assertNotIn("버퍼된 텍스트 질문", final_user)
        self.assertLess(self.rust.receipt_times[0] - sent_at, 0.65)
        self.assertEqual(server.requests, [], "rust-only runtime must never call the LLM directly")

        # The pending burst was cleared: exactly 1 reply, anchored to the voice id.
        replies = [m for m in self.messages() if m.get("from_id") == "hubbot"]
        self.assertEqual([m.get("reply_to_id") for m in replies], [voice_id])

    def test_explicit_confirmation_bypasses_debounce_immediately(self) -> None:
        self.rust.turn_payloads = [{"ok": True, "text": "확인 처리했습니다."}]
        server = MockLLMServer(responses=[_openai_text("unused")])
        self.mock_servers.append(server)
        self._use_llm(server.base_url)
        human = self.create_peer("ceo", role="human")

        self.send_to_hubbot(human, "버퍼된 텍스트 질문")
        time.sleep(0.05)
        sent_at = time.monotonic()
        confirm_id = self.send_to_hubbot(human, "확인")

        reply = self.wait_hub_reply(confirm_id, timeout=15.0)
        self.assertIn("확인 처리했습니다", reply["text"])

        # EXACTLY 1 sidecar turn with the confirmation alone: no merge with the
        # pending bubble, no 700ms debounce delay.
        self.assertEqual(len(self.rust.turns), 1, self.rust.turns)
        final_user = self._turn_texts()[-1]
        self.assertIn("확인", final_user)
        self.assertNotIn("버퍼된 텍스트 질문", final_user)
        self.assertLess(self.rust.receipt_times[0] - sent_at, 0.65)
        self.assertEqual(server.requests, [], "rust-only runtime must never call the LLM directly")

        replies = [m for m in self.messages() if m.get("from_id") == "hubbot"]
        self.assertEqual([m.get("reply_to_id") for m in replies], [confirm_id])


class RapidExplicit400CoalesceTests(RapidMessageCoalescingTests):
    """Explicit HUBBOT_INPUT_COALESCE_MS=400 debounce (same suite, 400ms)."""

    hubbot_input_coalesce_env = "400"


class _MockRustSidecarServer:
    """Configurable loopback Rust sidecar mock for the rust-only HubBot runtime.

    Handles /health, /internal/turn (recorded + answered from a payload list or
    payload_fn), /internal/watchdog-triage and /internal/bot-report. Used by the
    3A-2b-final-cutover broker tests that previously drove the TS engine.
    """

    def __init__(
        self,
        turn_payloads: list[dict[str, Any]] | None = None,
        turn_payload_fn: Any = None,
        watchdog_payload: dict[str, Any] | None = None,
        delay_fn: Any = None,
    ) -> None:
        self.turn_payloads = list(turn_payloads or [])
        self.turn_payload_fn = turn_payload_fn
        self.watchdog_payload = watchdog_payload if watchdog_payload is not None else {"ok": True, "silent": True}
        self.delay_fn = delay_fn
        self.turns: list[dict[str, Any]] = []
        self.receipt_times: list[float] = []
        self.triages: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def _json(self, status: int, payload: dict[str, Any]) -> None:
                encoded = json.dumps(payload).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers()
                    self.wfile.write(encoded)
                except (BrokenPipeError, ConnectionResetError):
                    return

            def do_GET(self) -> None:
                if urllib.parse.urlsplit(self.path).path == "/health":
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
                path = urllib.parse.urlsplit(self.path).path
                with outer.lock:
                    if path == "/internal/turn":
                        outer.turns.append(body)
                        outer.receipt_times.append(time.monotonic())
                        payload = dict(body)
                        if outer.turn_payload_fn is not None:
                            payload = dict(outer.turn_payload_fn(body))
                        elif outer.turn_payloads:
                            payload = dict(outer.turn_payloads.pop(0) if len(outer.turn_payloads) > 1 else outer.turn_payloads[0])
                        delay = outer.delay_fn(body) if outer.delay_fn is not None else 0.0
                        if path == "/internal/turn" and delay:
                            time.sleep(delay)
                        self._json(200, payload)
                        return
                    if path == "/internal/watchdog-triage":
                        outer.triages.append(body)
                        self._json(200, dict(outer.watchdog_payload))
                        return
                self._json(200, {"ok": True})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class _MockRustDetachedServer:
    """Loopback Rust sidecar that returns a detached job with interim guidance text."""

    def __init__(self, turn_payload: dict[str, Any]) -> None:
        self.turn_payload = turn_payload
        self.turns: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def _json(self, status: int, payload: dict[str, Any]) -> None:
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self) -> None:
                if urllib.parse.urlsplit(self.path).path == "/health":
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
                path = urllib.parse.urlsplit(self.path).path
                with outer.lock:
                    if path == "/internal/turn":
                        outer.turns.append(body)
                        self._json(200, dict(outer.turn_payload))
                        return
                self._json(200, {"ok": True})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class RustDetachedGuidanceTests(HubBotOpsTestCase):
    """Rust 200 { ok, detached, job_id, text } posts the guidance once, no Bun fallback."""

    def setUp(self) -> None:
        self.rust = _MockRustDetachedServer(
            {"ok": True, "detached": True, "job_id": 42, "text": "계속 확인 중입니다."}
        )
        self.env_overrides = {
            "HUBBOT_RUNTIME": "rust",
            "HUBBOT_RUST_URL": self.rust.base_url,
            "HUBBOT_RUST_TIMEOUT_MS": "3000",
        }
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()
        self.rust.close()

    def test_detached_turn_with_text_posts_guidance_once_without_bun_fallback(self) -> None:
        human = self.create_peer("ceo", role="human")
        mock = MockLLMServer()
        self.mock_servers.append(mock)
        status, payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-detached-guidance",
                "base_url": mock.base_url,
                "model": "gpt-test",
            }
        )
        self.assertEqual(status, 200, payload)

        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "오래 걸리는 작업 시작해줘"},
        )
        self.assertEqual(status, 201, payload)
        reply = self.wait_hub_reply(int(payload["id"]))
        self.assertIn("계속 확인 중입니다", reply["text"])

        _wait_for(lambda: self.rust.turns, timeout=5.0, description="detached Rust turn")
        time.sleep(0.75)

        self.assertEqual(len(self.rust.turns), 1, self.rust.turns)
        self.assertIs(self.rust.turns[0]["voice_call"], False)
        self.assertFalse(mock.requests, "detached guidance turn duplicated into the Bun engine")
        hub_replies = [
            m for m in self.messages()
            if m.get("from_id") == "hubbot" and m.get("reply_to_id") == int(payload["id"])
        ]
        self.assertEqual(len(hub_replies), 1, hub_replies)


class BotToHubBotReportTests(HubBotOpsTestCase):
    """Bounded bot→HubBot replies and zero-loop CEO raw-relay fallback.

    Exercises the broker's confirmed pre-connect fallback (`ECONNREFUSED` when
    no Rust sidecar is listening): reports are stored in `direct:<bot>`, rate
    limits and reply caps hold, `replied_at` is stamped, zero bot-to-bot reply
    is emitted, and the CEO receives the `📩 **<Bot> 보고 도착**` fallback relay.
    Live G1-B sidecar staging (`202 awaiting_config` -> 0 premature raw relays)
    is verified separately in `BotToHubBotReportG1bStagingTests`.
    """

    def setUp(self) -> None:
        self.env_overrides = {
            "HUBBOT_RUST_URL": f"http://127.0.0.1:{_free_port()}",
            "HUBBOT_RUST_TIMEOUT_MS": "2000",
        }
        super().setUp()

    def _outreach(self, bot_id: str, text: str = "Task #6 상태 알려줘") -> int:
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self.sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id) "
            "VALUES ('hubbot', ?, ?, ?, 1, '허브봇', 'peer', NULL, ?, NULL)",
            (bot_id, text, now, f"direct:{bot_id}"),
        )
        row = self.sqlite_one(
            "SELECT id FROM messages WHERE from_id = 'hubbot' AND to_id = ? ORDER BY id DESC LIMIT 1",
            (bot_id,),
        )
        self.assertIsNotNone(row)
        return int(row[0])

    def test_proactive_bot_report_accepted_relayed_and_rate_limited(self) -> None:
        self.create_peer("ceo", role="human")
        bot = self.create_peer("Hunter")

        # 1. First unsolicited report from a registered agent bot succeeds.
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "배포 헬스체크 실패 감지"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_proactive_report")

        # Stored in bot's own direct room with reply_to_id IS NULL.
        stored = self.sqlite_one(
            "SELECT to_id, room_id, reply_to_id FROM messages WHERE id = ?",
            (int(payload["id"]),),
        )
        self.assertIsNotNone(stored)
        self.assertEqual(stored[0], "hubbot")
        self.assertEqual(stored[1], f"direct:{bot}")
        self.assertIsNone(stored[2])

        # Relayed to CEO in direct:hubbot without replying back to the bot.
        # The relay is posted asynchronously after the Rust sidecar digestion
        # round-trip (digested: false in non-autonomous mode), so wait for it
        # instead of racing the immediate message list read.
        relay = _wait_for(
            lambda: next(
                (
                    message
                    for message in self.messages("direct:hubbot")
                    if message.get("from_id") == "hubbot" and "보고 도착" in str(message.get("text"))
                ),
                None,
            ),
            timeout=10.0,
            description="bot report relay to CEO",
        )
        ceo_messages = self.messages("direct:hubbot")
        relays = [m for m in ceo_messages if m.get("from_id") == "hubbot" and "보고 도착" in str(m.get("text"))]
        self.assertEqual(len(relays), 1, ceo_messages)
        self.assertIn("Hunter", relay["text"])
        self.assertIn("배포 헬스체크 실패 감지", relay["text"])
        to_bot = self.sqlite_one(
            "SELECT COUNT(*) FROM messages WHERE from_id = 'hubbot' AND to_id = ?",
            (bot,),
        )
        self.assertEqual(int(to_bot[0]), 0)

        # 2. Duplicate identical proactive report within 60s returns HTTP 429.
        dup_status, dup_payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "  배포 헬스체크 실패 감지  "},
        )
        self.assertEqual(dup_status, 429, dup_payload)
        self.assertIn("hubbot_bot_report_rate_limited", str(dup_payload.get("error")))

        # 3. 2nd & 3rd distinct proactive reports succeed; 4th within 60m returns HTTP 429.
        for idx, text in enumerate(("오류율 12% 상승", "자동 롤백 완료"), start=2):
            st, body = self.request(
                "POST",
                "/api/messages",
                {"from_id": bot, "to_id": "hubbot", "room_id": "direct:hubbot", "text": text},
            )
            self.assertEqual(st, 201, (idx, body))
            self.assertEqual(body.get("accepted_as"), "bot_proactive_report")

        fourth_status, fourth_payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "네 번째 별도 보고"},
        )
        self.assertEqual(fourth_status, 429, fourth_payload)
        self.assertIn("hubbot_bot_report_rate_limited", str(fourth_payload.get("error")))

        # Zero loop invariant: HubBot still never sent anything back to the bot.
        to_bot_after = self.sqlite_one(
            "SELECT COUNT(*) FROM messages WHERE from_id = 'hubbot' AND to_id = ?",
            (bot,),
        )
        self.assertEqual(int(to_bot_after[0]), 0)

        # Proactive reports (reply_to_id IS NULL) must NOT consume subsequent outreach-reply slots.
        outreach_id = self._outreach(bot, "롤백 후 상태 재확인 부탁")
        for idx, reply_text in enumerate(("정상 복구 1차 확인", "정상 복구 2차 확인"), start=1):
            st, body = self.request(
                "POST",
                "/api/messages",
                {
                    "from_id": bot,
                    "to_id": "hubbot",
                    "room_id": "direct:hubbot",
                    "text": reply_text,
                    "reply_to_id": outreach_id,
                },
            )
            self.assertEqual(st, 201, (idx, body))
            self.assertEqual(body.get("accepted_as"), "bot_report")

    def test_unsolicited_host_and_unknown_senders_are_rejected_with_400(self) -> None:
        host = self.register_host("ServerHost")
        custom_host = self.create_peer("EdgeHost")
        self.sqlite_exec("UPDATE peers SET kind = 'worker-host' WHERE id = ?", (custom_host,))

        # Host peers are rejected with HTTP 400 + hubbot_human_only on /api/messages.
        for sender in (host, custom_host):
            with self.subTest(endpoint="/api/messages", sender=sender):
                status, payload = self.request(
                    "POST",
                    "/api/messages",
                    {"from_id": sender, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "그냥 끼어들기"},
                )
                self.assertEqual(status, 400, payload)
                self.assertIn("hubbot_human_only", str(payload.get("error")))

        # Unknown sender is rejected on both /api/messages (404 peer_not_found)
        # and /send-message (HTTP 200 ok=False + hubbot_human_only via Guard 1).
        unknown_status, unknown_payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": "unknown-ghost-bot", "to_id": "hubbot", "room_id": "direct:hubbot", "text": "그냥 끼어들기"},
        )
        self.assertEqual(unknown_status, 404, unknown_payload)

        send_status, send_payload = self.request(
            "POST",
            "/send-message",
            {"from_id": "unknown-ghost-bot", "to_id": "hubbot", "room_id": "direct:hubbot", "text": "그냥 끼어들기"},
        )
        self.assertEqual(send_status, 200, send_payload)
        self.assertIs(send_payload.get("ok"), False, send_payload)
        self.assertIn("hubbot_human_only", str(send_payload.get("error")))

        # Empty-string peer.kind does not trip .endsWith("-host") and works safely.
        blank_kind_bot = self.create_peer("BlankKindBot")
        self.sqlite_exec("UPDATE peers SET kind = '' WHERE id = ?", (blank_kind_bot,))
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": blank_kind_bot, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "빈 kind 안전 보고"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_proactive_report")

    def test_bounded_reply_relays_to_ceo_without_answering_back(self) -> None:
        bot = self.create_peer("Hunter")
        self.create_peer("ceo", role="human")
        outreach_id = self._outreach(bot)

        status, payload = self.request(
            "POST",
            "/api/messages",
            {
                "from_id": bot,
                "to_id": "hubbot",
                "room_id": "direct:hubbot",
                "text": "Task #6은 80% 진행 중입니다.",
                "reply_to_id": outreach_id,
            },
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_report")

        # The bot reply itself is stored out of the CEO stream.
        stored = self.sqlite_one(
            "SELECT to_id, room_id FROM messages WHERE id = ?",
            (int(payload["id"]),),
        )
        self.assertIsNotNone(stored)
        self.assertEqual(stored[0], "hubbot")
        self.assertEqual(stored[1], f"direct:{bot}")

        # Outreach is marked answered and the CEO gets a concise relay.
        replied = self.sqlite_one("SELECT replied_at FROM messages WHERE id = ?", (outreach_id,))
        self.assertIsNotNone(replied[0])
        # The relay is posted asynchronously after the Rust sidecar digestion
        # round-trip (digested: false in non-autonomous mode), so wait for it
        # instead of racing the immediate message list read.
        relay = _wait_for(
            lambda: next(
                (
                    message
                    for message in self.messages("direct:hubbot")
                    if message.get("from_id") == "hubbot" and "보고 도착" in str(message.get("text"))
                ),
                None,
            ),
            timeout=10.0,
            description="bot report relay to CEO",
        )
        ceo_messages = self.messages("direct:hubbot")
        relays = [m for m in ceo_messages if m.get("from_id") == "hubbot" and "보고 도착" in str(m.get("text"))]
        self.assertEqual(len(relays), 1, ceo_messages)
        self.assertIn("Hunter", relay["text"])
        self.assertIn("80% 진행 중", relay["text"])

        # A second reply is still within the cap, a third without new outreach is not.
        for attempt in ("추가 보고 1", "추가 보고 2"):
            status, payload2 = self.request(
                "POST",
                "/api/messages",
                {"from_id": bot, "to_id": "hubbot", "room_id": "direct:hubbot", "text": attempt},
            )
            if attempt == "추가 보고 1":
                self.assertEqual(status, 201, payload2)
            else:
                self.assertEqual(status, 400, payload2)
                self.assertIn("hubbot_human_only", str(payload2.get("error")))

        # Zero loop: HubBot never posted anything back to Hunter.
        to_bot = self.sqlite_one(
            "SELECT COUNT(*) FROM messages WHERE from_id = 'hubbot' AND to_id = ?",
            (bot,),
        )
        self.assertEqual(int(to_bot[0]), 1)  # only the original outreach


class BotToHubBotReportG1bStagingTests(HubBotOpsTestCase):
    """Live G1-B Rust sidecar (`#507` + `#508`) with no LLM configured:
    bot reports are durably staged in `hubbot_pending_report_inbox` (`pending`)
    and the broker suppresses premature raw `보고 도착` fallback relays so
    subsequent credential restoration digests once without duplicate reports.
    """

    def test_live_sidecar_awaiting_config_stages_durably_without_raw_fallback(self) -> None:
        self.create_peer("ceo", role="human")
        bot = self.create_peer("HunterG1b")

        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "G1-B 대기 스테이징 확인"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_proactive_report")
        report_id = int(payload["id"])

        rust_db = self.root / "hubbot-rust.db"

        def _staged_pending() -> bool:
            if not rust_db.exists():
                return False
            with sqlite3.connect(rust_db) as rconn:
                row = rconn.execute(
                    "SELECT status FROM hubbot_pending_report_inbox WHERE report_message_id = ?",
                    (report_id,),
                ).fetchone()
            return bool(row and row[0] == "pending")

        _wait_for(_staged_pending, timeout=10.0, description="G1-B durable pending staging")
        time.sleep(0.5)
        relays = [
            m for m in self.messages("direct:hubbot")
            if m.get("from_id") == "hubbot" and "보고 도착" in str(m.get("text"))
        ]
        self.assertEqual(relays, [], "202 staged pending must not emit premature raw fallback relay")
        to_bot = self.sqlite_one(
            "SELECT COUNT(*) FROM messages WHERE from_id = 'hubbot' AND to_id = ?",
            (bot,),
        )
        self.assertEqual(int(to_bot[0]), 0)


class CardNormalizationTests(HubBotOpsTestCase):
    def test_nested_fence_string_items_and_string_callout(self) -> None:
        script = """
import { extractHubBotCard, normalizeHubBotCardSpec, sanitizeHubBotVoiceReply } from __ENGINE_PATH__;

const nested = "```\\n```hubbot-card\\n" +
  JSON.stringify({ title: "상태", items: ["✅ 배포 완료", "⚠️ 결제봇 지연"], callout: "확인 필요" }) +
  "\\n```\\n```";
const parsed = extractHubBotCard(nested);
const standard = extractHubBotCard('요약\\n```hubbot-card\\n{"title":"T"}\\n```\\n[선택지]\\n확인');
console.log(JSON.stringify({
  card: parsed.card,
  remaining: parsed.remainingText,
  standard,
  stringCallout: normalizeHubBotCardSpec({ title: "T", callout: "본문" }),
  voice: sanitizeHubBotVoiceReply('**좋아요**\\n```hubbot-card\\n{"title":"상태","callout":{"tone":"warn","title":"주의","body":"확인 필요"}}\\n```\\n[선택지]\\n- 보기'),
  voiceCardOnly: sanitizeHubBotVoiceReply('```hubbot-card\\n{"title":"상태","callout":{"tone":"warn","title":"주의","body":"확인 필요"}}\\n```'),
}));
""".replace(
            "__ENGINE_PATH__", json.dumps(str(REPO_ROOT / "hubbot_shared.ts"))
        )
        out = _run_bun_script(script)
        card = out["card"]
        self.assertIsNotNone(card)
        self.assertEqual(card["title"], "상태")
        self.assertEqual(len(card["items"]), 2)
        self.assertEqual(card["items"][0]["tone"], "success")
        self.assertEqual(card["items"][1]["tone"], "warn")
        self.assertEqual(card["callout"]["tone"], "warning")
        self.assertEqual(card["callout"]["title"], "요약")
        self.assertEqual(card["callout"]["body"], "확인 필요")
        self.assertEqual(out["remaining"], "")
        self.assertEqual(out["standard"]["card"]["title"], "T")
        self.assertNotIn("hubbot-card", out["standard"]["remainingText"])
        self.assertIn("선택지", out["standard"]["remainingText"])
        self.assertEqual(out["stringCallout"]["callout"]["tone"], "warning")
        self.assertEqual(out["voice"], "좋아요")
        self.assertIn("상태", out["voiceCardOnly"])
        self.assertIn("확인 필요", out["voiceCardOnly"])


class AutonomousWatchdogScanRouteTests(HubBotOpsTestCase):
    """POST /api/hubbot/watchdog/scan must never post mechanical alerts in autonomous mode
    and unanswered alert lines must render human-readable room labels instead of direct:<peerId>.
    """

    MECHANICAL_TEMPLATE = "🐝 확인이 필요한 항목"

    def setUp(self) -> None:
        self.rust = _MockRustSidecarServer()
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.rust.base_url,
            "HUBBOT_RUST_TIMEOUT_MS": "3000",
        }
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()
        self.rust.close()

    def _create_unanswered_direct_fixture(self, bot_name: str = "QuietBot") -> dict[str, str]:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer(bot_name)
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": bot, "room_id": f"direct:{bot}", "text": "확인 부탁해요"},
        )
        self.assertEqual(status, 201, payload)
        message_id = int(payload["id"])
        self.sqlite_exec(
            "UPDATE messages SET delivered = 1, from_kind = 'peer', sent_at = '2020-01-01T00:00:00.000Z' WHERE id = ?",
            (message_id,),
        )
        return {"human": human, "bot": bot}

    def test_autonomous_scan_blocks_mechanical_template_and_delegates_to_background(self) -> None:
        # 3A-2b final cutover: the manual inspection turn runs on a mock Rust
        # sidecar; the broker must post its reply verbatim — never a template.
        note = "QuietBot 1:1 대화에 미응답이 있어 확인이 필요합니다."
        self.rust.turn_payloads = [{"ok": True, "text": note}]
        mock = MockLLMServer(responses=[_openai_text(note)])
        self.mock_servers.append(mock)
        status, cfg_payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-autonomous-watchdog-scan-123456",
                "base_url": mock.base_url,
                "model": "gpt-test",
                "confirm_before_action": False,
            }
        )
        self.assertEqual(status, 200, cfg_payload)
        self.assertEqual(cfg_payload["config"]["mode"], "autonomous")

        ids = self._create_unanswered_direct_fixture("QuietBot")
        bot = ids["bot"]
        self._run_autonomous_scan_delegation(note, bot, mock, self.rust)

    def _run_autonomous_scan_delegation(self, note, bot, mock, rust) -> None:

        status, scan = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": True, "force": True},
        )
        self.assertEqual(status, 200, scan)
        self.assertFalse(scan["posted"])
        self.assertTrue(scan["delegated_to_background"])
        self.assertIsNone(scan["message"])
        self.assertEqual(len(scan["fresh_alerts"]), 1, scan["fresh_alerts"])
        alert_line = scan["fresh_alerts"][0]["line"]
        self.assertIn("1:1 대화", alert_line)
        self.assertNotIn(f"direct:{bot}", alert_line)
        self.assertEqual(scan["briefing"]["unanswered_rooms"][0]["room_id"], f"direct:{bot}")

        # The manual inspection turn reaches the mock Rust sidecar, never the LLM.
        _wait_for(lambda: rust.turns, timeout=10.0, description="autonomous scan rust inspection turn")
        self.assertEqual(mock.requests, [], "rust-only runtime must never call the LLM directly")
        posted = _wait_for(
            lambda: next((m for m in self.messages() if m["from_id"] == "hubbot"), None),
            timeout=10.0,
            description="autonomous background triage message",
        )
        self.assertEqual(posted["text"], note)
        all_msgs = self.messages()
        self.assertEqual(len(all_msgs), 1, all_msgs)
        for msg in all_msgs:
            self.assertNotIn(self.MECHANICAL_TEMPLATE, msg["text"])
            self.assertNotIn(f"direct:{bot}", msg["text"])

        # Cooldown must be stamped so immediate follow-up non-forced scan has no duplicate alerts.
        status2, scan2 = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": False},
        )
        self.assertEqual(status2, 200, scan2)
        self.assertEqual(scan2["fresh_alerts"], [])

    def test_stage1_unanswered_alert_line_uses_human_readable_label(self) -> None:
        ids = self._create_unanswered_direct_fixture("Stage1QuietBot")
        bot = ids["bot"]
        result = self.scan({"post_to_chat": True, "force": True})
        self.assertTrue(result["posted"])
        self.assertIsNotNone(result["message"])
        self.assertEqual(result["briefing"]["unanswered_rooms"][0]["room_id"], f"direct:{bot}")
        alert_line = result["fresh_alerts"][0]["line"]
        self.assertIn("1:1 대화", alert_line)
        self.assertNotIn(f"direct:{bot}", alert_line)
        self.assertIn("1:1 대화", result["message"]["text"])
        self.assertNotIn(f"direct:{bot}", result["message"]["text"])


class AutonomousNeedsYouBriefingTests(HubBotOpsTestCase):
    """Autonomous mode: ops watch signals never inflate the human needs_you_count."""

    def _use_autonomous_llm(self) -> MockLLMServer:
        mock = MockLLMServer(responses=[_openai_text("확인했습니다.")])
        self.mock_servers.append(mock)
        status, payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-needs-you-autonomy-123456",
                "base_url": mock.base_url,
                "model": "gpt-test",
                "confirm_before_action": False,
            }
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["mode"], "autonomous")
        return mock

    def _create_ops_signals(self) -> None:
        self.create_peer("Owner", "human")
        stalled_bot = self.create_peer("SlowBot")
        self.create_task("멈춘 업무", [stalled_bot], status="in_progress", dispatch=False)
        self.sqlite_exec("UPDATE tasks SET updated_at = '2020-01-01T00:00:00.000Z' WHERE id = 1")
        quiet_bot = self.create_peer("QuietBot")
        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": self.human_id, "to_id": quiet_bot, "room_id": f"direct:{quiet_bot}", "text": "확인 부탁해요"},
        )
        self.assertEqual(status, 201, payload)
        self.sqlite_exec(
            "UPDATE messages SET delivered = 1, from_kind = 'peer', sent_at = '2020-01-01T00:00:00.000Z' WHERE id = ?",
            (int(payload["id"]),),
        )
        broken_bot = self.create_peer("BrokenBot")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = 'socket hang up' WHERE id = ?",
            (broken_bot,),
        )

    @property
    def human_id(self) -> str:
        row = self.sqlite_one(
            "SELECT id FROM peers WHERE LOWER(role) = 'human' ORDER BY last_seen DESC LIMIT 1"
        )
        assert row is not None
        return str(row[0])

    def test_autonomous_briefing_isolates_ops_watch_count(self) -> None:
        self._use_autonomous_llm()
        self._create_ops_signals()

        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        briefing = payload["briefing"]
        self.assertEqual(briefing["mode"], "autonomous")
        self.assertEqual(briefing["needs_you_count"], 0, briefing)
        self.assertGreaterEqual(briefing["ops_watch_count"], 3, briefing)
        self.assertGreaterEqual(len(briefing["stalled_tasks"]), 1)
        self.assertGreaterEqual(len(briefing["degraded_bots"]), 1)
        self.assertGreaterEqual(len(briefing["unanswered_rooms"]), 1)
        self.assertIn("허브봇 자율 감시", briefing["summary"])

        # One human-decision approval is the ONLY thing that moves needs_you_count.
        approval_bot = self.create_peer("ApproverBot")
        status, approval = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": approval_bot, "title": "검토 승인", "summary": "확인"},
        )
        self.assertEqual(status, 201, approval)
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["briefing"]["needs_you_count"], 1)
        self.assertGreaterEqual(payload["briefing"]["ops_watch_count"], 3)
        self.assertIn("승인 대기 1건", payload["briefing"]["summary"])

    def test_stage1_briefing_counts_all_alerts(self) -> None:
        # No LLM configured: stage-1 keeps the legacy sum of every alert.
        self._create_ops_signals()
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        briefing = payload["briefing"]
        self.assertEqual(briefing["mode"], "builtin_stage1")
        self.assertGreaterEqual(briefing["needs_you_count"], 3, briefing)
        self.assertEqual(
            briefing["needs_you_count"],
            briefing["ops_watch_count"],
        )
        self.assertIn("지금 확인 필요", briefing["summary"])


class ManualInspectionScanTests(HubBotOpsTestCase):
    """A user-tapped `force:true` scan delegates to the Rust inspection turn.

    3A-2b final cutover: the report text comes from the (mocked) Rust sidecar;
    the former TS-engine forceReport fallback ("점검 결과: ") was retired with
    the engine — a failing sidecar now degrades quietly instead.
    """

    MECHANICAL_TEMPLATE = "🐝 확인이 필요한 항목"

    def setUp(self) -> None:
        self.rust = _MockRustSidecarServer()
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.rust.base_url,
            "HUBBOT_RUST_TIMEOUT_MS": "3000",
        }
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()
        self.rust.close()

    def _use_mock_llm(self, responses: list[dict[str, Any]]) -> MockLLMServer:
        mock = MockLLMServer(responses=responses)
        self.mock_servers.append(mock)
        status, payload = self.put_config(
            {
                "provider": "openai",
                "api_key": "sk-test-manual-inspection-123456",
                "base_url": mock.base_url,
                "model": "gpt-test",
                "confirm_before_action": False,
            }
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["mode"], "autonomous")
        return mock

    def test_forced_scan_with_zero_alerts_still_delegates_and_reports(self) -> None:
        report = "현재 모든 봇과 업무가 정상입니다. 멈춤 의심 업무도 없습니다."
        self.rust.turn_payloads = [{"ok": True, "text": report}]
        mock = self._use_mock_llm([_openai_text(report)])

        status, scan = self.request(
            "POST",
            "/api/hubbot/watchdog/scan",
            {"post_to_chat": True, "force": True},
        )
        self.assertEqual(status, 200, scan)
        self.assertFalse(scan["posted"])
        self.assertIsNone(scan["message"])
        self.assertEqual(scan["fresh_alerts"], [])
        self.assertTrue(scan["delegated_to_background"])
        self.assertTrue(scan["report_requested"])

        _wait_for(lambda: self.rust.turns, timeout=10.0, description="manual inspection rust turn")
        self.assertEqual(mock.requests, [], "rust-only runtime must never call the LLM directly")
        _wait_for(lambda: self.messages(), timeout=10.0, description="manual inspection report")
        posted = self.messages()
        self.assertEqual(len(posted), 1, posted)
        self.assertEqual(posted[0]["from_id"], "hubbot")
        self.assertEqual(posted[0]["text"], report)
        self.assertNotIn(self.MECHANICAL_TEMPLATE, posted[0]["text"])


MISSION_GUARDRAIL_SCENARIOS = r"""
const out = {};
function launch(spec, options = {}) {
  const env = makeEnv(options);
  const mission = env.ops.createMission({ goal: "guardrail", steps: [{ ...missionStep("report", "write it", "bot-a"), ...spec }] });
  env.ops.launchMission(mission.id);
  env.id = mission.id;
  env.step = () => env.ops.getMission(mission.id).steps[0];
  env.escalations = () => env.posts.filter((text) => text.includes("재계획 필요"));
  return env;
}
const expected = "HTML 보고서 URL과 핵심 수치 3건";

// Bare completion: one redispatch, then blocked + exactly one CEO report.
{
  const env = launch({ expected_output: expected });
  const firstDescription = env.created[0].description;
  env.ops.syncForTask(1, "done", "완료");
  const retried = env.step();
  env.ops.syncForTask(1, "done", "보고서 https://example.test/r 수치 3건");
  const afterStaleTask = env.step().status;
  env.ops.syncForTask(2, "done", "done");
  const exhausted = env.step();
  env.ops.syncForTask(2, "done", "ok");
  env.ops.syncForTask(2, "in_progress", "still going");
  env.ops.drainPendingCompletionReports();
  const held = env.step().status;
  const reports = env.escalations();
  const keys = env.ops.listMissionEffects(env.id).map((row) => row.idempotency_key);
  env.ops.retryMissionStep(env.id, { step_index: 1 });
  const manual = env.step();
  env.ops.syncForTask(manual.task_id, "done", "https://example.test/r 수치 3건");
  out.reject = {
    firstDescription, retried, retryDescription: env.created[1].description, afterStaleTask,
    exhausted, held, reports, keys, manual,
    final: env.ops.getMission(env.id).status, finalStep: env.step(),
  };
}

// Every bare/short form is rejected; a real result is accepted.
{
  out.forms = {};
  for (const text of ["", "  ", "완료", "Done.", "ok", "끝", "12345", "완료했습니다.", "작업 완료", "허브봇 미션 단계 실행"]) {
    const env = launch({ expected_output: expected, max_attempts: 1 });
    env.ops.syncForTask(1, "done", text);
    out.forms[text] = env.step().status;
  }
  const good = launch({ expected_output: expected });
  good.ops.syncForTask(1, "done", "URL 3건 https://a.test");
  out.good = good.ops.getMission(good.id).status;
  const legacy = launch({});
  legacy.ops.syncForTask(1, "done", "완료");
  out.legacy = { status: legacy.ops.getMission(legacy.id).status, step: legacy.step(), description: legacy.created[0].description };
}

// A failed redispatch is escalated instead of being left silent.
{
  const env = launch({ expected_output: expected }, { failCreate: (_i, _n, count) => count > 1 });
  env.ops.syncForTask(1, "done", "완료");
  out.retryFail = { step: env.step(), reports: env.escalations() };
}

// A human confirming done is authoritative: no rejection, no redispatch.
{
  const env = launch({ expected_output: expected });
  env.ops.syncForTask(1, "done", "완료", { byHuman: true });
  out.human = {
    status: env.ops.getMission(env.id).status, step: env.step(),
    tasks: env.created.length, reports: env.escalations().length,
  };
}

// Cancelled missions never post a queued escalation or redispatch.
{
  const env = launch({ expected_output: expected, max_attempts: 1 });
  const drain = env.ops.drainPendingCompletionReports.bind(env.ops);
  env.ops.drainPendingCompletionReports = () => 0;
  env.ops.syncForTask(1, "done", "완료");
  const queued = env.ops.listMissionEffects(env.id).filter((row) => row.effect_type === "escalate").length;
  env.ops.cancelMission(env.id);
  const drained = drain();
  const statuses = env.ops.listMissionEffects(env.id).filter((row) => row.effect_type === "escalate").map((row) => row.status);
  out.cancelledReport = { queued, drained, reports: env.escalations().length, statuses };

  const retry = launch({ expected_output: expected });
  const original = retry.ops.retryRejectedStep.bind(retry.ops);
  retry.ops.retryRejectedStep = (...args) => {
    retry.ops.cancelMission(retry.id);
    original(...args);
  };
  retry.ops.syncForTask(1, "done", "완료");
  out.cancelledRetry = {
    status: retry.ops.getMission(retry.id).status, step: retry.step().status,
    tasks: retry.created.length, reports: retry.escalations().length,
  };
}

// Stall counting: once per window, block + report at max_stalls.
{
  const env = launch({});
  const t0 = 1_000_000;
  const record = (now) => env.ops.recordMissionStall(env.id, 1, "무응답", { now, windowMs: 1000 });
  const first = record(t0);
  const repeat = record(t0 + 999);
  const second = record(t0 + 1000);
  const after = record(t0 + 5000);
  env.ops.syncForTask(1, "in_progress", "late ping");
  const blocked = env.step();
  const reports = env.escalations();
  env.ops.retryMissionStep(env.id, { step_index: 1 });
  out.stall = { first, repeat, second, after, blocked, reports, retried: env.step(), summary: env.ops.getMission(env.id).summary };
}

// The watchdog scan feeds stalled tasks into the bound mission step.
{
  const env = launch({ max_stalls: 1 });
  env.host.listTasks = () => [{ id: 1, title: "report", status: "in_progress", assignees: ["bot-a"], updated_at: new Date(Date.now() - 3_600_000).toISOString() }];
  env.ops.computeBriefing();
  const readOnly = env.step().status;
  env.ops.runWatchdogScan({ post_to_chat: false });
  env.ops.runWatchdogScan({ post_to_chat: false, force: true });
  out.watchdog = { readOnly, step: env.step(), reports: env.escalations().length };
}

// Legacy stored JSON loads unchanged; bad limits are rejected at creation.
{
  const env = makeEnv();
  env.db.run("INSERT INTO hubbot_missions (title, goal, status, steps_json, summary, created_at, updated_at) VALUES ('old','old','draft',?, '', 1, 1)",
    [JSON.stringify([{ index: 1, title: "old step", instruction: "x", assignee_id: "bot-a" }])]);
  out.oldKeys = Object.keys(env.ops.listMissions()[0].steps[0]).sort();
  out.invalid = [{ max_attempts: 0 }, { max_attempts: 6 }, { max_stalls: 1.5 }, { expected_output: "x".repeat(301) }, { expected_output: 7 }].map((bad) => {
    try {
      env.ops.createMission({ goal: "g", steps: [{ ...missionStep("s", "i", "bot-a"), ...bad }] });
      return 0;
    } catch (error) {
      return error.status;
    }
  });
}
console.log(JSON.stringify(out));
"""


class MissionGuardrailActorTests(HubBotOpsTestCase):
    def _launch(self) -> tuple[str, int, int]:
        bot = self.create_peer("GuardBot")
        status, payload = self.request("POST", "/api/hubbot/missions", {
            "goal": "guardrail actor",
            "steps": [{"title": "report", "instruction": "write it", "assignee_id": bot,
                       "expected_output": "HTML 보고서 URL과 핵심 수치 3건"}],
        })
        self.assertIn(status, (200, 201), payload)
        mission_id = payload["mission"]["id"]
        status, payload = self.request("POST", f"/api/hubbot/missions/{mission_id}/launch", {})
        self.assertEqual(status, 200, payload)
        return bot, mission_id, self._step(mission_id)["task_id"]

    def _step(self, mission_id: int) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/hubbot/missions")
        self.assertEqual(status, 200, payload)
        return next(m for m in payload["missions"] if m["id"] == mission_id)["steps"][0]

    def test_human_patch_done_is_accepted_without_retry(self) -> None:
        _, mission_id, task_id = self._launch()
        status, payload = self.request("PATCH", f"/api/tasks/{task_id}", {"status": "done", "latest_update": "완료"})
        self.assertEqual(status, 200, payload)
        step = self._step(mission_id)
        self.assertEqual((step["status"], step["attempt"], step["task_id"]), ("done", 1, task_id))

    def test_bot_patch_done_stays_guarded(self) -> None:
        bot, mission_id, task_id = self._launch()
        # Mission tasks are user-owned, so the CEO guard 403s a bot `done`;
        # an auto-created task is the case where a bot can reach the guardrail.
        self.sqlite_exec("UPDATE tasks SET auto_created = 1 WHERE id = ?", (task_id,))
        status, payload = self.request(
            "PATCH", f"/api/tasks/{task_id}", {"status": "done", "latest_update": "완료", "actor": bot},
        )
        self.assertEqual(status, 200, payload)
        step = self._step(mission_id)
        self.assertEqual((step["status"], step["attempt"]), ("in_progress", 2))
        self.assertNotEqual(step["task_id"], task_id)


    def test_bot_review_on_user_owned_task_is_guarded(self) -> None:
        bot, mission_id, task_id = self._launch()
        status, payload = self.request(
            "PATCH", f"/api/tasks/{task_id}", {"status": "review", "latest_update": "완료", "actor": bot},
        )
        self.assertEqual(status, 200, payload)
        step = self._step(mission_id)
        self.assertEqual((step["status"], step["attempt"]), ("in_progress", 2))
        retry_id = step["task_id"]
        self.assertNotEqual(retry_id, task_id)

        status, payload = self.request(
            "PATCH", f"/api/tasks/{retry_id}",
            {"status": "review", "latest_update": "보고서 https://example.test/r 수치 3건", "actor": bot},
        )
        self.assertEqual(status, 200, payload)
        tasks = {task["id"]: task for task in self.snapshot()["tasks"]}
        self.assertEqual(tasks[retry_id]["status"], "review")
        step = self._step(mission_id)
        self.assertEqual((step["status"], step["attempt"], step["task_id"]), ("in_progress", 2, retry_id))

        # A short follow-up on a task already in review is not a new submission.
        for follow_up in ({"add_update": "ok"}, {"latest_update": "ok"}):
            status, payload = self.request("PATCH", f"/api/tasks/{retry_id}", {**follow_up, "actor": bot})
            self.assertEqual(status, 200, payload)
            tasks = {task["id"]: task for task in self.snapshot()["tasks"]}
            self.assertEqual(tasks[retry_id]["status"], "review")
            step = self._step(mission_id)
            self.assertEqual((step["status"], step["attempt"], step["task_id"]), ("in_progress", 2, retry_id))

    def test_ceo_confirmed_done_with_bot_actor_skips_guardrail(self) -> None:
        bot, mission_id, task_id = self._launch()
        status, payload = self.request(
            "PATCH", f"/api/tasks/{task_id}",
            {"status": "done", "latest_update": "완료", "actor": bot, "ceo_confirmed": True},
        )
        self.assertEqual(status, 200, payload)
        step = self._step(mission_id)
        self.assertEqual((step["status"], step["attempt"], step["task_id"]), ("done", 1, task_id))


MEMBER_FAILURE_SCENARIOS = r"""
const cases = {
  timeout: "request timed out after 30s sk-fake-secret-999\n    at dispatch (/srv/app/secret.ts:1:1)",
  auth: "401 Unauthorized: token sk-fake-secret-999 rejected by https://internal.example.test/v1",
  offline: "connect ECONNREFUSED 10.0.0.1:9999\n    at dispatch (/srv/app/secret.ts:1:1)",
  conflict: "409 conflict on lease sk-fake-secret-999",
  dispatch_failed: "kaboom sk-fake-secret-999\n    at dispatch (/srv/app/secret.ts:1:1)",
};
const out = {};
for (const [kind, raw] of Object.entries(cases)) {
  const env = makeEnv();
  env.host.createMissionTask = () => { throw new Error(raw); };
  const mission = env.ops.createMission({ goal: "fail " + kind, steps: [missionStep("s", "do it", "bot-a")] });
  const thrown = [];
  for (const run of [() => env.ops.launchMission(mission.id), () => env.ops.retryMissionStep(mission.id, { step_index: 1 })]) {
    try { run(); } catch (error) { thrown.push(String(error.message)); }
  }
  const step = env.ops.getMission(mission.id).steps[0];
  out[kind] = {
    thrown,
    latestUpdate: step.latest_update,
    evidence: step.evidence,
    summaries: env.ops.listMissionEffects(mission.id).map((row) => row.evidence_summary),
  };
}
console.log(JSON.stringify(out));
"""


class MemberFailureTemplateTests(unittest.TestCase):
    TEMPLATES = {
        "timeout": "담당 봇 응답 시간 초과 (자동 재시도 보류)",
        "auth": "인증 오류로 발송 실패 (토큰/권한 확인 필요)",
        "offline": "담당 봇 연결 불가로 발송 실패 (상태 확인 필요)",
        "conflict": "동시 실행 충돌로 발송 실패 (재시도 필요)",
        "dispatch_failed": "담당 봇 발송 실패 (내부 로그 확인 필요)",
    }

    @classmethod
    def setUpClass(cls) -> None:
        preamble = MISSION_DAG_DIRECT_HARNESS_SCRIPT.split("const out = {};")[0]
        script = (preamble + MEMBER_FAILURE_SCENARIOS).replace("__OPS_PATH__", json.dumps(OPS_PATH.resolve().as_uri()))
        proc = subprocess.run(["bun", "-e", script], capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])
        cls.log = proc.stderr

    def test_failures_persist_and_throw_only_fixed_templates(self) -> None:
        for kind, template in self.TEMPLATES.items():
            with self.subTest(kind=kind):
                case = self.out[kind]
                self.assertEqual(case["latestUpdate"], template)
                self.assertEqual(case["evidence"], "")
                self.assertEqual(case["summaries"], [template, template])
                self.assertEqual(case["thrown"], [
                    f"mission partially failed to launch: {template}",
                    f"mission step retry failed: {template}",
                ])
                visible = json.dumps(case, ensure_ascii=False)
                for leak in ("sk-fake-secret-999", "ECONNREFUSED", "10.0.0.1", "secret.ts", "internal.example.test", "kaboom"):
                    self.assertNotIn(leak, visible)

    def test_operator_log_keeps_cause_and_masks_secrets(self) -> None:
        self.assertIn("ECONNREFUSED", self.log)
        self.assertNotIn("sk-fake-secret-999", self.log)
        self.assertNotIn("internal.example.test", self.log)

    def test_redacted_diagnostic_masks_extended_secret_patterns(self) -> None:
        jwt_token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        cases = {
            "query_tokens": (
                "err access_token=tok_access_123&refresh_token=tok_refresh_456"
                "&api_key=key_789&client_secret=csec_012&id_token=idt_345"
                "&token_count=42&max_tokens=100&api_key_id=123&ok=1"
            ),
            "json_keys": (
                '{"api_key":"json_api_1","access_token": "json_acc_2","token":"json_tok_3",'
                '"authorization":"Bearer json_auth_4","secret":"json_sec_5","password":"json_pwd_6","author":"alice"}'
            ),
            "truncated_json": '{"api_key":"sk_live_truncated_999',
            "basic_auth": "Authorization: Basic dXNlcjpwYXNzMTIz rejected",
            "token_auth": "Authorization: Token tok_hdr_777 rejected",
            "auth_eq_quoted": 'authorization="Basic ZG90OnBhc3M=" failed',
            "auth_eq_form": "authorization=auth_form_888&ok=1",
            "bare_jwt": f"upstream rejected {jwt_token} expired",
        }
        preamble = MISSION_DAG_DIRECT_HARNESS_SCRIPT.split("const out = {};")[0]
        script = (
            preamble
            + f"const redactionCases = {json.dumps(cases)};\n"
            + """
for (const [name, raw] of Object.entries(redactionCases)) {
  const env = makeEnv();
  env.host.createMissionTask = () => { throw new Error(`[${name}] ${raw}`); };
  const mission = env.ops.createMission({ goal: "redact " + name, steps: [missionStep("s", "do it", "bot-a")] });
  try { env.ops.launchMission(mission.id); } catch {}
}
console.log(JSON.stringify({ ok: true }));
"""
        ).replace("__OPS_PATH__", json.dumps(OPS_PATH.resolve().as_uri()))
        proc = subprocess.run(["bun", "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        log = proc.stderr
        for leaked in (
            "tok_access_123",
            "tok_refresh_456",
            "key_789",
            "csec_012",
            "idt_345",
            "json_api_1",
            "json_acc_2",
            "json_tok_3",
            "json_auth_4",
            "json_sec_5",
            "json_pwd_6",
            "sk_live_truncated_999",
            "dXNlcjpwYXNzMTIz",
            "tok_hdr_777",
            "ZG90OnBhc3M=",
            "auth_form_888",
            jwt_token,
        ):
            self.assertNotIn(leaked, log, f"secret leaked in diagnostic log: {leaked}")
        self.assertIn('"author":"alice"', log)
        self.assertIn("&token_count=42&max_tokens=100&api_key_id=123&ok=1", log)
        self.assertIn('{"api_key":"[secret]"', log)
        self.assertIn("Authorization: Basic [secret]", log)
        self.assertIn("Authorization: Token [secret]", log)
        self.assertIn('authorization="[secret]"', log)
        self.assertIn("authorization=[secret]&ok=1", log)

    def test_classify_member_failure_kind_boundaries(self) -> None:
        script = (
            f'import {{ classifyMemberFailureKind }} from {json.dumps(OPS_PATH.resolve().as_uri())};\n'
            """
const samples = [
  ["task 401 failed", "dispatch_failed"],
  ["order #503", "dispatch_failed"],
  ["count=404", "dispatch_failed"],
  ["task 409", "dispatch_failed"],
  ["author updated tokenizer", "dispatch_failed"],
  ["HTTP 401", "auth"],
  ["status 401", "auth"],
  ["status: 403", "auth"],
  ["status_code=401", "auth"],
  ["statusCode=401", "auth"],
  ["error 401", "auth"],
  ["401 Unauthorized", "auth"],
  ["authentication failed", "auth"],
  ["unauthenticated", "auth"],
  ["auth_failed", "auth"],
  ["bad_auth", "auth"],
  ["invalid_token", "auth"],
  ["token_expired", "auth"],
  ["access_token expired", "auth"],
  ["api_token invalid", "auth"],
  ["HTTP/1.1 502", "offline"],
  ["status: 503", "offline"],
  ["status=504", "offline"],
  ["status_code=503", "offline"],
  ["statusCode: 503", "offline"],
  ["502: bad gateway", "offline"],
  ["error: 502", "offline"],
  ["HTTP 409", "conflict"],
  ["status: 409", "conflict"],
  ["409: conflict", "conflict"],
  ["409 conflict", "conflict"],
  ["mission_effect_conflict", "conflict"],
  ["request timed out", "timeout"],
];
const actual = samples.map(([msg]) => classifyMemberFailureKind(new Error(msg)));
console.log(JSON.stringify({ expected: samples.map(([, kind]) => kind), actual }));
"""
        )
        proc = subprocess.run(["bun", "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(data["actual"], data["expected"])


class MissionGuardrailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        preamble = MISSION_DAG_DIRECT_HARNESS_SCRIPT.split("const out = {};")[0]
        script = (preamble + MISSION_GUARDRAIL_SCENARIOS).replace("__OPS_PATH__", json.dumps(OPS_PATH.resolve().as_uri()))
        proc = subprocess.run(["bun", "-e", script], capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])

    def test_rejected_output_redispatches_then_blocks_and_reports_once(self) -> None:
        r = self.out["reject"]
        self.assertIn("[기대 산출물] HTML 보고서 URL", r["firstDescription"])
        self.assertEqual((r["retried"]["status"], r["retried"]["attempt"], r["retried"]["task_id"]), ("in_progress", 2, 2))
        self.assertIn("[이전 반려 사유]", r["retryDescription"])
        self.assertEqual(r["afterStaleTask"], "in_progress")
        self.assertEqual((r["exhausted"]["status"], r["exhausted"]["replan_required"]), ("blocked", True))
        self.assertIn("기대 산출물 미충족", r["exhausted"]["last_guardrail_reason"])
        self.assertEqual(r["held"], "blocked")
        self.assertEqual(len(r["reports"]), 1, r["reports"])
        self.assertIn("mission:1:step:1:attempt:2:escalate", r["keys"])
        self.assertEqual(r["manual"]["attempt"], 3)
        self.assertNotIn("replan_required", r["manual"])
        self.assertEqual(r["final"], "completed")
        self.assertNotIn("last_guardrail_reason", r["finalStep"])

    def test_bare_completions_rejected_and_legacy_unchanged(self) -> None:
        self.assertEqual(set(self.out["forms"].values()), {"blocked"}, self.out["forms"])
        self.assertEqual(self.out["good"], "completed")
        legacy = self.out["legacy"]
        self.assertEqual((legacy["status"], legacy["step"]["evidence"]), ("completed", "완료"))
        self.assertEqual(legacy["description"], "write it")

    def test_failed_redispatch_is_reported(self) -> None:
        r = self.out["retryFail"]
        self.assertEqual((r["step"]["status"], r["step"]["replan_required"]), ("blocked", True))
        self.assertEqual(len(r["reports"]), 1)

    def test_human_done_bypasses_guardrail(self) -> None:
        r = self.out["human"]
        self.assertEqual((r["status"], r["step"]["status"], r["step"]["task_id"]), ("completed", "done", 1))
        self.assertEqual((r["step"]["attempt"], r["tasks"], r["reports"]), (1, 1, 0))

    def test_cancelled_mission_emits_no_late_escalation_or_retry(self) -> None:
        self.assertEqual(
            self.out["cancelledReport"],
            {"queued": 1, "drained": 0, "reports": 0, "statuses": ["cancelled"]},
        )
        self.assertEqual(
            self.out["cancelledRetry"],
            {"status": "cancelled", "step": "cancelled", "tasks": 1, "reports": 0},
        )

    def test_stall_counts_once_per_window_then_blocks(self) -> None:
        r = self.out["stall"]
        self.assertEqual((r["first"]["counted"], r["first"]["stall_count"], r["first"]["blocked"]), (True, 1, False))
        self.assertEqual((r["repeat"]["counted"], r["repeat"]["stall_count"]), (False, 1))
        self.assertEqual((r["second"]["counted"], r["second"]["blocked"]), (True, True))
        self.assertEqual((r["after"]["counted"], r["after"]["stall_count"]), (False, 2))
        self.assertEqual((r["blocked"]["status"], r["blocked"]["replan_required"]), ("blocked", True))
        self.assertEqual(len(r["reports"]), 1)
        self.assertNotIn("stall_count", r["retried"])
        self.assertIn("재계획 필요", r["summary"])

    def test_watchdog_scan_records_stall_but_briefing_is_read_only(self) -> None:
        r = self.out["watchdog"]
        self.assertEqual(r["readOnly"], "in_progress")
        self.assertEqual((r["step"]["status"], r["step"]["stall_count"], r["reports"]), ("blocked", 1, 1))

    def test_legacy_json_loads_and_invalid_limits_rejected(self) -> None:
        self.assertNotIn("expected_output", self.out["oldKeys"])
        self.assertNotIn("stall_count", self.out["oldKeys"])
        self.assertEqual(self.out["invalid"], [400] * 5)


if __name__ == "__main__":
    unittest.main()
