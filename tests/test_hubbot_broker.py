"""Offline end-to-end tests for the built-in HubBot broker engine.

Everything here runs against a real local broker subprocess plus local mock
LLM HTTP servers and mock vendor CLIs. No external network access is used.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import stat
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

from tests.test_hubbot_ops import SEEDED_DEFAULT_GUIDELINE_COUNT

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-hubbot-broker-token"


def _executable(path: Path) -> Path | None:
    return path if path.is_file() and os.access(path, os.X_OK) else None


def _resolve_hubbot_bin() -> Path | None:
    """Locate the real peers-hubbot sidecar binary (same pattern as test_hubbot_rust_e2e.py)."""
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

MOCK_CLI_STATUS_JSON = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
    }
)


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


class MockLLMServer:
    """Tiny OpenAI/Anthropic-compatible local server for deterministic turns."""

    def __init__(self, style: str = "openai", responses: list[dict[str, Any]] | None = None,
                 fail_status: int | None = None) -> None:
        self.style = style
        self.responses = list(responses or [])
        self.fail_status = fail_status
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
                    body = {"raw": raw.decode("utf-8", errors="replace")}
                with outer.lock:
                    outer.requests.append(
                        {
                            "path": urllib.parse.urlsplit(self.path).path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "body": body,
                        }
                    )
                    if outer.fail_status is not None:
                        status = outer.fail_status
                        payload = {"error": {"message": "mock upstream failure"}}
                    else:
                        response = outer.responses.pop(0) if outer.responses else outer._default_response()
                        status = 200
                        payload = response
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"

    def _default_response(self) -> dict[str, Any]:
        if self.style == "anthropic":
            # The rig Anthropic wire decoder needs the full Messages envelope
            # (`type: message` + terminal `stop_reason`) to fold a reply.
            return _anthropic_text("확인했습니다. 처리 완료했습니다.")
        return {"choices": [{"message": {"role": "assistant", "content": "확인했습니다. 처리 완료했습니다."}}]}

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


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


def _openai_text(text: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def _anthropic_message(blocks: list[dict[str, Any]], stop_reason: str) -> dict[str, Any]:
    """A well-formed Anthropic Messages reply envelope."""
    return {
        "type": "message",
        "role": "assistant",
        "content": blocks,
        "stop_reason": stop_reason,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


def _anthropic_tool_use(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return _anthropic_message(
        [{"type": "tool_use", "id": call_id, "name": name, "input": arguments}],
        "tool_use",
    )


def _anthropic_text(text: str) -> dict[str, Any]:
    return _anthropic_message([{"type": "text", "text": text}], "end_turn")


def _content_text(content: Any) -> str:
    """Flatten one LLM message content (string or content-part list)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                value = item.get("text")
                if isinstance(value, str):
                    parts.append(value)
        return "\n".join(parts)
    return ""


def _system_prompt_text(request: dict[str, Any]) -> str:
    """The system prompt of one recorded LLM request, flattened to text.

    The rig OpenAI client sends it as the first `system` message with
    content parts; the Anthropic client sends it as the `system` body field.
    """
    body = request["body"]
    messages = body.get("messages")
    if isinstance(messages, list):
        for message in messages:
            if isinstance(message, dict) and str(message.get("role") or "") == "system":
                return _content_text(message.get("content"))
    system = body.get("system")
    if isinstance(system, list):
        return "\n".join(_content_text([part]) for part in system if isinstance(part, dict))
    return system if isinstance(system, str) else ""


def _tool_result_texts(request: dict[str, Any]) -> list[str]:
    """Tool result message contents of one recorded LLM request."""
    texts: list[str] = []
    messages = request["body"].get("messages")
    if not isinstance(messages, list):
        return texts
    for message in messages:
        if isinstance(message, dict) and message.get("role") == "tool":
            texts.append(_content_text(message.get("content")))
    return texts


def _mock_saw_text(mock: MockLLMServer, text: str) -> bool:
    """Whether any recorded request body carried `text` to the provider."""
    return any(
        text in json.dumps(request["body"], ensure_ascii=False)
        for request in mock.requests
    )


class HubBotBrokerTestCase(unittest.TestCase):
    env_overrides: dict[str, str] = {}

    def setUp(self) -> None:
        self.rust_process = None
        self.rust_log_handle = None
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.rust_port = _free_port()
        self.rust_base = f"http://127.0.0.1:{self.rust_port}"
        self.env = os.environ.copy()
        self.env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "PEERS_UNANSWERED_THRESHOLD_MS": "1",
                "HUBBOT_CLI_PROBE_MOCK": MOCK_CLI_STATUS_JSON,
                # Rust-only HubBot runtime: every turn is served by the real
                # peers-hubbot sidecar spawned below on this ephemeral port.
                "HUBBOT_RUST_URL": self.rust_base,
            }
        )
        # Start from a clean environment for every test: never leak a real key.
        self.env.pop("HUBBOT_PROVIDER", None)
        self.env.pop("HUBBOT_AUTH_TYPE", None)
        self.env.pop("HUBBOT_MODEL", None)
        self.env.pop("HUBBOT_BASE_URL", None)
        self.env.pop("HUBBOT_API_KEY", None)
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
            self._start_rust_sidecar()
        except Exception:
            self._stop_broker()
            self._stop_rust_sidecar()
            raise

    def tearDown(self) -> None:
        self._stop_broker()
        self._stop_rust_sidecar()
        for server in self.mock_servers:
            server.close()
        self.tmp.cleanup()

    def _start_rust_sidecar(self) -> None:
        if HUBBOT_BIN is None:
            raise unittest.SkipTest(
                "peers-hubbot binary not built; build services/hubbot-rust "
                "(cargo build -p peers-hubbot) or set PEERS_HUBBOT_BIN"
            )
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
                # Keep the turn loop deterministic: no background routine ticks.
                "HUBBOT_RUST_ROUTINE_INTERVAL_MS": "0",
            }
        )
        self.rust_log_handle = (self.root / "peers-hubbot.log").open("wb")
        self.rust_process = subprocess.Popen(
            [str(HUBBOT_BIN)],
            cwd=REPO_ROOT,
            env=rust_env,
            stdout=self.rust_log_handle,
            stderr=subprocess.STDOUT,
        )
        _wait_for(self._rust_health_ok, timeout=15.0, description="rust sidecar health")

    def _rust_health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.rust_base}/health", timeout=0.5) as resp:
                if resp.status != 200:
                    return False
                payload = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
                return payload.get("ok") is True
        except Exception:
            return False

    def _stop_rust_sidecar(self) -> None:
        process = getattr(self, "rust_process", None)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        handle = getattr(self, "rust_log_handle", None)
        if handle is not None and not handle.closed:
            handle.close()
        self.rust_log_handle = None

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
        raw_body: bytes | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = raw_body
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

    def sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    # -- OpenBot host + child agent fixtures -------------------------------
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
        host_id = self.register_host(host_alias)
        hunter = self.create_host_agent(host_id, "e7d1e4c4", host_alias)
        assistant = self.create_host_agent(host_id, "b2c3d4e5", host_alias)
        return {"host": host_id, "hunter": hunter, "assistant": assistant}

    def use_mock_llm(self, mock: MockLLMServer, *, confirm_before_action: bool = False) -> None:
        status, payload = self.put_config(
            {
                "provider": "openai-compat",
                "base_url": f"{mock.base_url}/v1",
                "model": "mock-model",
                "api_key": "sk-local-test-key-123456",
                "confirm_before_action": confirm_before_action,
            }
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["mode"], "autonomous")

    def snapshot(self) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200, payload)
        return payload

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

    def wait_pending(self, present: bool = True, timeout: float = 8.0) -> dict[str, Any] | None:
        def check() -> dict[str, Any] | None | bool:
            pending = (self.snapshot().get("hubbot") or {}).get("pending_action")
            if present:
                return pending or False
            return True if pending is None else False

        return _wait_for(check, timeout=timeout, description=f"pending_action present={present}")

    def put_config(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self.request("PUT", "/api/hubbot/config", payload)

    def start_mock(self, style: str = "openai", **kwargs: Any) -> MockLLMServer:
        server = MockLLMServer(style=style, **kwargs)
        self.mock_servers.append(server)
        return server


class SnapshotAndWelcomeTests(HubBotBrokerTestCase):
    def test_snapshot_hubbot_defaults_do_not_change_peers_or_messages_contract(self) -> None:
        snap = self.snapshot()
        self.assertEqual(snap["peers"], [])
        self.assertEqual(len(snap["peers"]), 0)
        self.assertEqual(snap["stats"]["peers_total"], 0)
        self.assertEqual(snap["stats"]["peers_online"], 0)
        self.assertEqual(snap["stats"]["messages_total"], 0)
        hubbot = snap["hubbot"]
        expected = {
            "id": "hubbot",
            "name": "허브봇",
            "display_name": "허브봇",
            "kind": "hubbot",
            "is_builtin": True,
            "status": "online",
            "online": True,
            "room_id": "direct:hubbot",
            "activity": "idle",
            "activity_detail": "기본 운영 모드 (API/구독 연결 가능)",
            "summary": "온보딩·봇 현황·업무 배분·장애 복구를 도와주는 내장 운영 비서",
            "mode": "builtin_stage1",
            "provider": "none",
            "auth_type": "none",
            "model": "",
            "configured": False,
            "confirm_before_action": True,
            "auto_welcome": True,
            "avatar_id": "spark",
            "avatar_color": "teal",
            "pending_action": None,
            "last_message": None,
            "proactive_watchdog": True,
            "stall_threshold_minutes": 15,
            "needs_you_count": 0,
            # The public default operating guidelines are auto-seeded once at startup.
            "active_memories_count": SEEDED_DEFAULT_GUIDELINE_COUNT,
            "running_missions_count": 0,
        }
        for key, value in expected.items():
            self.assertEqual(hubbot.get(key), value, key)
        self.assertEqual(set(hubbot.keys()), set(expected.keys()))

    def test_only_a_person_lets_hubbot_work_without_asking(self) -> None:
        for setting, off, on in (("action_autonomy", "ask_each", "operator"), ("deploy_autonomy", "ask", "verified")):
            with self.subTest(setting):
                self.only_a_person_turns_on(setting, off, on)

    def only_a_person_turns_on(self, setting: str, off: str, on: str) -> None:
        def current() -> str:
            status, payload = self.request("GET", "/api/hubbot/config")
            self.assertEqual(status, 200, payload)
            return payload["config"][setting]

        # Off until someone turns it on, and off for anything but the exact word.
        self.assertEqual(current(), off)
        for value in (on.capitalize(), "yes", ""):
            self.put_config({setting: value})
            self.assertEqual(current(), off, value)
        bot = self.create_peer(f"Worker {setting}", "bot")
        for claim in ({"actor": bot}, {"by": "hubbot"}, {"actor_role": "bot"}):
            status, payload = self.put_config({setting: on, **claim})
            self.assertEqual(status, 403, payload)
        self.assertEqual(current(), off)
        status, payload = self.put_config({setting: on})
        self.assertEqual(status, 200, payload)
        self.assertEqual(current(), on)
        # Another setting leaves it, and anyone may turn it off again.
        self.put_config({"auto_welcome": False})
        self.assertEqual(current(), on)
        self.put_config({setting: off, "actor": bot})
        self.assertEqual(current(), off)

    def test_welcome_is_idempotent(self) -> None:
        human_id = self.create_peer("Owner", "human")
        status, first = self.request("POST", "/api/hubbot/welcome", {})
        self.assertEqual(status, 200, first)
        self.assertTrue(first["seeded"])
        self.assertEqual(first["message"]["from_id"], "hubbot")
        self.assertIn("[선택지]", first["message"]["text"])
        status, second = self.request("POST", "/api/hubbot/welcome", {})
        self.assertEqual(status, 200, second)
        self.assertFalse(second["seeded"])
        self.assertIsNone(second["message"])
        hub_messages = [m for m in self.messages() if m["from_id"] == "hubbot"]
        self.assertEqual(len(hub_messages), 1)
        snap = self.snapshot()
        self.assertEqual(snap["hubbot"]["last_message"]["id"], first["message"]["id"])
        # Welcome is seeded lazily and never inserted at boot: total messages includes only this one.
        self.assertEqual(snap["stats"]["messages_total"], 1)
        self.assertIn(human_id, [m["to_id"] for m in hub_messages])

    def test_reserved_hubbot_identifier_protection(self) -> None:
        for alias in ("hubbot", "허브봇"):
            with self.subTest(alias=alias):
                status, payload = self.request(
                    "POST",
                    "/api/peers",
                    {"alias": alias, "kind": "peer", "role": "bot", "summary": "reserved"},
                )
                self.assertEqual(status, 400, payload)
        status, payload = self.request("POST", "/api/peers", {"alias": "x", "kind": "peer", "role": "bot"})
        self.assertEqual(status, 201, payload)
        peer_id = payload["id"]
        status, _ = self.request("DELETE", f"/api/peers/{peer_id}")
        self.assertEqual(status, 200)
        status, payload = self.request("POST", "/api/peers", {"peer_id": "hubbot", "alias": "Zed", "kind": "peer", "role": "bot"})
        self.assertEqual(status, 400, payload)
        status, payload = self.request("POST", "/unregister", {"id": "hubbot"})
        self.assertEqual(status, 200, payload)


class Stage1DeterministicTests(HubBotBrokerTestCase):
    """The no-external-API UX flows, executed by the Rust-only engine.

    The in-process TS stage-1 keyword engine was removed in the 3A-2b
    cutover: every HubBot turn now runs on the real peers-hubbot sidecar.
    Each flow below wires a loopback mock LLM that scripts the intent, then
    asserts the deterministic machinery around it — broker-side cards,
    confirmation staging, cancel, and real broker side effects.
    """

    def _fleet_fixture(self) -> dict[str, str]:
        human = self.create_peer("Owner", "human")
        idle = self.create_peer("IdleBot")
        working = self.create_peer("WorkingBot")
        degraded = self.create_peer("DegradedBot")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = ? WHERE id = ?",
            ("upstream 503 from mock", degraded),
        )
        offline = self.create_peer("OfflineBot")
        status, payload = self.request(
            "POST",
            "/api/tasks",
            {"title": "WorkingBot 진행 업무", "assignees": [working], "dispatch": True},
        )
        self.assertEqual(status, 201, payload)
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (offline,))
        return {"human": human, "idle": idle, "working": working, "degraded": degraded, "offline": offline}

    def test_onboarding_flow_lists_four_bot_types_and_choices(self) -> None:
        human = self.create_peer("Owner", "human")
        # The deterministic onboarding card is broker-side: /api/hubbot/welcome
        # seeds the four connection tracks and the choice menu without an LLM.
        status, payload = self.request("POST", "/api/hubbot/welcome", {})
        self.assertEqual(status, 200, payload)
        text = payload["message"]["text"]
        for keyword in ("앱봇", "클라우드 봇", "내 PC·서버 봇", "AI 데스크톱 앱"):
            self.assertIn(keyword, text)
        self.assertIn("[선택지]", text)
        self.assertIn("온보딩 시작", text)
        # Follow-up questions run through the Rust engine: the question must
        # reach the provider and its answer must come back to the room.
        mock = self.start_mock(
            "openai",
            responses=[_openai_text("앱봇은 피클·부이 앱에서 연결할 수 있습니다.")],
        )
        self.use_mock_llm(mock)
        detail = self.ask_hubbot(human, "앱봇(피클·부이) 안내", timeout=25.0)
        self.assertIn("피클", detail["text"])
        self.assertIn("연결", detail["text"])
        self.assertTrue(_mock_saw_text(mock, "앱봇(피클·부이) 안내"))

    def test_fleet_status_categories_and_workload(self) -> None:
        fixture = self._fleet_fixture()
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call("call_audit", "fleet_health_audit", {}),
                _openai_tool_call("call_peers", "list_peers", {}),
                _openai_tool_call("call_tasks", "list_tasks", {}),
                _openai_text("현황 요약을 전달했습니다."),
            ],
        )
        self.use_mock_llm(mock, confirm_before_action=False)
        reply = self.ask_hubbot(fixture["human"], "봇 현황 보여줘", timeout=25.0)
        self.assertIn("현황 요약을 전달했습니다", reply["text"])
        self.assertEqual(len(mock.requests), 4)
        tool_text = "\n".join(
            "\n".join(_tool_result_texts(mock.requests[index]))
            for index in (1, 2, 3)
        )
        # The categorized fleet facts reach the model through real tool
        # results: degraded (with cause), offline, workload and the roster.
        self.assertIn("DegradedBot", tool_text)
        self.assertIn("upstream 503 from mock", tool_text)
        self.assertIn("OfflineBot", tool_text)
        self.assertIn("IdleBot", tool_text)
        self.assertIn("WorkingBot", tool_text)
        self.assertIn("WorkingBot 진행 업무", tool_text)

    def test_idle_recommendation_dry_run_confirm_executes_real_task_and_room(self) -> None:
        human = self.create_peer("Owner", "human")
        idle = self.create_peer("IdleBot")
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call(
                    "call_task",
                    "create_and_assign_task",
                    {"title": "유휴 봇 배정 업무", "bot_id": idle},
                ),
            ],
        )
        self.use_mock_llm(mock, confirm_before_action=True)
        reply = self.ask_hubbot(human, "유휴 봇에 업무 배분해줘", timeout=25.0)
        self.assertIn("실행 전 확인이 필요합니다", reply["text"])
        self.assertIn("유휴 봇 배정 업무", reply["text"])
        self.assertIn("IdleBot", reply["text"])
        self.assertIn("✅ 확인 · 바로 실행", reply["text"])
        # The staged batch lives inside the sidecar (the snapshot contract
        # pins pending_action as null); nothing is created until confirmed.
        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200, tasks)
        self.assertEqual(tasks["tasks"], [])
        confirm = self.ask_hubbot(human, "확인", timeout=25.0)
        self.assertIn("모두 실행했습니다", confirm["text"])
        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200, tasks)
        self.assertEqual(len(tasks["tasks"]), 1)
        task = tasks["tasks"][0]
        self.assertEqual(task["assignees"], [idle])
        self.assertEqual(task["room_id"], f"direct:{idle}")
        status, rooms = self.request("GET", "/api/rooms")
        self.assertEqual(status, 200, rooms)
        self.assertNotIn(f"task:{task['id']}", [room["id"] for room in rooms["rooms"]])
        # Confirming the staged batch never calls the LLM again.
        self.assertEqual(len(mock.requests), 1)

    def test_cancel_clears_staged_action_without_side_effects(self) -> None:
        human = self.create_peer("Owner", "human")
        idle = self.create_peer("IdleBot")
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call(
                    "call_task",
                    "create_and_assign_task",
                    {"title": "취소될 업무", "bot_id": idle},
                ),
            ],
        )
        self.use_mock_llm(mock, confirm_before_action=True)
        staged = self.ask_hubbot(human, "유휴 봇에 업무 배분", timeout=25.0)
        self.assertIn("✅ 확인 · 바로 실행", staged["text"])
        cancelled = self.ask_hubbot(human, "취소", timeout=25.0)
        self.assertIn("취소했습니다", cancelled["text"])
        self.assertIn("실행되지 않았습니다", cancelled["text"])
        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200, tasks)
        self.assertEqual(tasks["tasks"], [])
        # Cancelling the staged batch never reaches the LLM.
        self.assertEqual(len(mock.requests), 1)

    def test_degraded_bot_diagnosis_and_real_reconnect(self) -> None:
        human = self.create_peer("Owner", "human")
        degraded = self.create_peer("DegradedBot")
        self.sqlite_exec(
            "UPDATE peers SET backend_status = 'degraded', backend_error = ? WHERE id = ?",
            ("oauth token expired", degraded),
        )
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call("call_audit", "fleet_health_audit", {}),
                _openai_tool_call("call_reconnect", "update_peer", {"peer_id": degraded}),
            ],
        )
        self.use_mock_llm(mock, confirm_before_action=True)
        reply = self.ask_hubbot(human, "끊긴 봇 재연결해줘", timeout=25.0)
        self.assertIn("실행 전 확인이 필요합니다", reply["text"])
        self.assertIn("DegradedBot", reply["text"])
        self.assertIn("✅ 확인 · 바로 실행", reply["text"])
        # The diagnosis the model worked from is the real audit result: the
        # degraded bot and its cause both come from the broker ledger.
        audit_text = "\n".join(_tool_result_texts(mock.requests[1]))
        self.assertIn("DegradedBot", audit_text)
        self.assertIn("oauth token expired", audit_text)
        result = self.ask_hubbot(human, "실행", timeout=25.0)
        self.assertIn("모두 실행했습니다", result["text"])
        self.assertIn("원격 업데이트를 요청했습니다", result["text"])
        # The real recovery side effect: the update/reconnect request lands
        # in the degraded bot's direct room even with no SSE client attached.
        status, room_messages = self.request(
            "GET",
            f"/api/messages?room_id={urllib.parse.quote(f'direct:{degraded}')}&limit=20",
        )
        self.assertEqual(status, 200, room_messages)
        self.assertTrue(
            any(
                "[peers-bridge 업데이트 요청]" in str(message.get("text") or "")
                for message in room_messages.get("messages", [])
            ),
            room_messages.get("messages"),
        )
        # Confirming the staged recovery never calls the LLM again.
        self.assertEqual(len(mock.requests), 2)

    def test_approvals_and_unanswered_digest_reach_the_model(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("BusyBot")
        status, approval = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": bot, "title": "배포 승인 필요", "summary": "release window"},
        )
        self.assertEqual(status, 201, approval)
        # Create an unanswered message from the human to the bot.
        status, sent = self.request(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": bot, "text": "확인 부탁드립니다"},
        )
        self.assertEqual(status, 201, sent)
        self.sqlite_exec("UPDATE messages SET delivered = 1 WHERE id = ?", (sent["id"],))
        _wait_for(
            lambda: next((p.get("unanswered_count") or 0) for p in self.snapshot()["peers"] if p["id"] == bot) >= 1,
            timeout=5.0,
            description="unanswered message count",
        )
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call("call_approvals", "list_pending_approvals", {}),
                _openai_tool_call("call_peers", "list_peers", {}),
                _openai_text("배포 승인 필요 카드 1건과 미응답 1건을 확인했습니다."),
            ],
        )
        self.use_mock_llm(mock, confirm_before_action=False)
        reply = self.ask_hubbot(human, "승인·미응답 확인", timeout=25.0)
        self.assertIn("배포 승인 필요", reply["text"])
        self.assertIn("미응답", reply["text"])
        # Round 0 already carries the pending approval card in the system
        # prompt, so a status question never needs a lookup to see it...
        self.assertIn("배포 승인 필요", _system_prompt_text(mock.requests[0]))
        # ...and the digest answers rest on real tool results.
        approvals_text = "\n".join(_tool_result_texts(mock.requests[1]))
        self.assertIn("배포 승인 필요", approvals_text)
        self.assertIn("release window", approvals_text)
        peers_text = "\n".join(_tool_result_texts(mock.requests[2]))
        self.assertIn("BusyBot", peers_text)
        self.assertIn("unanswered_count", peers_text)


class NoBrainGuidedReplyTests(HubBotBrokerTestCase):
    """With no AI brain connected (mode builtin_stage1) HubBot must answer
    with guided replies, never the raw sidecar error. Regression for the
    3A-2b cutover, after which every no-LLM turn surfaced
    "rust sidecar turn failed: invalid_response"."""

    def _assert_guided(self, text: str) -> None:
        self.assertNotIn("요청 처리 중 오류", text)
        self.assertNotIn("rust sidecar", text)
        self.assertNotIn("invalid_response", text)
        self.assertIn("[선택지]", text)

    def test_welcome_choices_answer_without_llm(self) -> None:
        human = self.create_peer("Owner", "human")
        self.assertEqual(self.snapshot()["hubbot"]["mode"], "builtin_stage1")
        status, payload = self.request("POST", "/api/hubbot/welcome", {})
        self.assertEqual(status, 200, payload)
        onboarding = self.ask_hubbot(human, "온보딩 시작", timeout=15.0)["text"]
        self._assert_guided(onboarding)
        self.assertIn("⬜ 1. AI 두뇌 연결", onboarding)
        self.assertIn("⬜ 2. 첫 봇 연결", onboarding)
        self.assertIn("설정 진행 0/5 · 다음 단계: AI 두뇌 연결", onboarding)
        self.assertIn("허브봇 설정", onboarding)
        self.assertIn("봇부터 연결하셔도 돼요.", onboarding)
        self.assertIn("봇 연결 방법 알려줘", onboarding)
        connect = self.ask_hubbot(human, "봇 연결 방법 알려줘", timeout=15.0)["text"]
        self._assert_guided(connect)
        for keyword in ("앱봇", "클라우드 봇", "내 PC·서버 봇", "AI 데스크톱 앱"):
            self.assertIn(keyword, connect)
        brain = self.ask_hubbot(human, "AI 두뇌 연결하기", timeout=15.0)["text"]
        self._assert_guided(brain)
        self.assertIn("허브봇 설정", brain)
        usage = self.ask_hubbot(human, "허브봇 사용법", timeout=15.0)["text"]
        self._assert_guided(usage)
        free = self.ask_hubbot(human, "내일 회의 준비해줘", timeout=15.0)["text"]
        self._assert_guided(free)
        self.assertIn("AI 두뇌", free)

    def test_status_and_onboarding_reflect_connected_bots(self) -> None:
        human = self.create_peer("Owner", "human")
        self.create_peer("IdleBot")
        offline = self.create_peer("OfflineBot")
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (offline,))
        status_text = self.ask_hubbot(human, "봇 현황 보여줘", timeout=15.0)["text"]
        self._assert_guided(status_text)
        self.assertIn("연결된 봇 2대", status_text)
        self.assertIn("온라인 1대", status_text)
        self.assertIn("IdleBot", status_text)
        self.assertIn("OfflineBot", status_text)
        self.assertNotIn("Owner", status_text)
        onboarding = self.ask_hubbot(human, "온보딩 시작", timeout=15.0)["text"]
        self._assert_guided(onboarding)
        self.assertIn("⬜ 1. AI 두뇌 연결", onboarding)
        self.assertIn("✅ 2. 첫 봇 연결", onboarding)

    def test_guided_reply_reflects_onboarding_status(self) -> None:
        human = self.create_peer("Owner", "human")
        bot = self.create_peer("IdleBot")
        first = self.ask_hubbot(human, "온보딩 시작", timeout=15.0)["text"]
        self.assertIn("⬜ 1. AI 두뇌 연결", first)
        self.assertIn("✅ 2. 첫 봇 연결", first)
        self.assertIn("⬜ 3. 첫 주제방 만들기", first)
        self.assertIn("⬜ 4. 첫 업무 만들기", first)
        self.assertIn("⬜ 5. 알림 켜기", first)
        self.assertIn("설정 진행 1/5 · 다음 단계: AI 두뇌 연결", first)
        print(f"\n[sample, no AI brain] user: 온보딩 시작\nhubbot:\n{first}")

        status, room = self.request("POST", "/api/rooms", {"id": "grp:launch", "name": "Launch", "members": [bot]})
        self.assertEqual(status, 201, room)
        status, task = self.request("POST", "/api/tasks", {"title": "첫 업무"})
        self.assertIn(status, (200, 201), task)
        self.sqlite_exec(
            "INSERT INTO push_subscriptions (endpoint, p256dh, auth, created_at, updated_at) VALUES (?, 'p', 'a', ?, ?)",
            ("https://push.example/1", "2026-12-25T00:00:00Z", "2026-12-25T00:00:00Z"),
        )
        done = self.ask_hubbot(human, "온보딩 시작", timeout=15.0)["text"]
        self._assert_guided(done)
        for line in ("✅ 3. 첫 주제방 만들기", "✅ 4. 첫 업무 만들기", "✅ 5. 알림 켜기"):
            self.assertIn(line, done)
        self.assertIn("설정 진행 4/5 · 다음 단계: AI 두뇌 연결", done)
        free = self.ask_hubbot(human, "내일 회의 준비해줘", timeout=15.0)["text"]
        self.assertIn("설정 진행 4/5", free)


class AutonomousLLMTests(HubBotBrokerTestCase):
    def test_autonomous_multi_step_tool_loop_without_confirmation(self) -> None:
        human = self.create_peer("Owner", "human")
        idle = self.create_peer("IdleBot")
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call("call_status", "get_fleet_status", {}),
                _openai_tool_call("call_task", "create_and_assign_task", {"title": "자동 배정 업무", "bot_id": idle}),
                _openai_text("업무를 배정했습니다. 계속 지켜보겠습니다."),
            ],
        )
        status, payload = self.put_config(
            {
                "provider": "openai-compat",
                "base_url": f"{mock.base_url}/v1",
                "model": "mock-model",
                "api_key": "sk-local-test-key-123456",
                "confirm_before_action": False,
            }
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["mode"], "autonomous")
        reply = self.ask_hubbot(human, "유휴 봇에 업무 하나 배정해줘", timeout=15.0)
        self.assertIn("업무를 배정했습니다", reply["text"])
        self.assertEqual(len(mock.requests), 3)
        self.assertEqual(mock.requests[0]["path"], "/v1/chat/completions")
        self.assertTrue(mock.requests[0]["headers"].get("authorization", "").startswith("Bearer sk-local"))
        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200, tasks)
        self.assertEqual(len(tasks["tasks"]), 1)
        self.assertEqual(tasks["tasks"][0]["assignees"], [idle])
        self.assertEqual(tasks["tasks"][0]["title"], "자동 배정 업무")
        self.wait_pending(False)

    def test_autonomous_confirmation_stages_then_executes_exact_action(self) -> None:
        human = self.create_peer("Owner", "human")
        idle = self.create_peer("IdleBot")
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call("call_task", "create_and_assign_task", {"title": "확인 후 배정", "bot_id": idle}),
            ],
        )
        status, payload = self.put_config(
            {
                "provider": "openai-compat",
                "base_url": f"{mock.base_url}/v1",
                "model": "mock-model",
                "api_key": "sk-local-test-key-123456",
                "confirm_before_action": True,
            }
        )
        self.assertEqual(status, 200, payload)
        reply = self.ask_hubbot(human, "새 업무를 배정해줘", timeout=25.0)
        self.assertIn("실행 전 확인이 필요합니다", reply["text"])
        self.assertIn("확인 후 배정", reply["text"])
        self.assertIn("✅ 확인 · 바로 실행", reply["text"])
        self.assertEqual(len(mock.requests), 1)
        # The staged batch lives inside the sidecar (the snapshot contract pins
        # pending_action as null); the exact action is not executed yet.
        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(tasks["tasks"], [])
        confirmed = self.ask_hubbot(human, "✅ 확인 · 바로 실행", timeout=25.0)
        self.assertIn("모두 실행했습니다", confirmed["text"])
        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(len(tasks["tasks"]), 1)
        self.assertEqual(tasks["tasks"][0]["title"], "확인 후 배정")
        self.assertEqual(tasks["tasks"][0]["assignees"], [idle])
        # Confirming the staged action never calls the LLM again.
        self.assertEqual(len(mock.requests), 1)

    def test_autonomous_graceful_fallback_on_http_429(self) -> None:
        human = self.create_peer("Owner", "human")
        self.create_peer("IdleBot")
        mock = self.start_mock("openai", fail_status=429)
        status, payload = self.put_config(
            {
                "provider": "openai-compat",
                "base_url": f"{mock.base_url}/v1",
                "model": "mock-model",
                "api_key": "sk-local-test-key-123456",
                "confirm_before_action": True,
            }
        )
        self.assertEqual(status, 200, payload)
        reply = self.ask_hubbot(human, "봇 현황 보여줘", timeout=25.0)
        # The Rust engine surfaces provider failures as a graceful
        # user-facing error reply: the turn still gets an answer, the hub and
        # sidecar stay healthy, and the configured credential never leaks.
        self.assertIn("요청 처리 중 오류가 발생했습니다", reply["text"])
        self.assertIn("429", reply["text"])
        self.assertNotIn("sk-local-test-key-123456", reply["text"])
        self.assertNotIn("sk-local", reply["text"])
        status, runtime = self.request("GET", "/hubbot/runtime")
        self.assertEqual(status, 200, runtime)
        self.assertTrue(runtime["ok"], runtime)
        self.assertTrue(runtime["rust_healthy"], runtime)

    def test_anthropic_messages_tool_roundtrip(self) -> None:
        human = self.create_peer("Owner", "human")
        self.create_peer("IdleBot")
        mock = self.start_mock(
            "anthropic",
            responses=[
                _anthropic_tool_use("tool_1", "list_peers", {}),
                _anthropic_text("현재 유휴 봇 1대를 확인했습니다."),
            ],
        )
        status, payload = self.put_config(
            {
                "provider": "anthropic",
                "base_url": f"{mock.base_url}/v1",
                "model": "claude-test",
                "api_key": "sk-ant-local-test-key-123456",
                "confirm_before_action": False,
            }
        )
        self.assertEqual(status, 200, payload)
        reply = self.ask_hubbot(human, "현재 상태를 확인해줘", timeout=25.0)
        self.assertIn("유휴 봇 1대", reply["text"])
        self.assertEqual(len(mock.requests), 2)
        first = mock.requests[0]
        self.assertEqual(first["path"], "/v1/messages")
        self.assertEqual(first["headers"].get("x-api-key"), "sk-ant-local-test-key-123456")
        self.assertTrue(first["body"].get("tools"))
        second = mock.requests[1]["body"]
        roles = [message.get("role") for message in second.get("messages", [])]
        self.assertIn("assistant", roles)
        self.assertIn("user", roles)
        # The tool_use block roundtrips as an assistant message and its
        # result comes back as a user tool_result content block.
        assistant_blocks = [
            part
            for message in second.get("messages", [])
            if message.get("role") == "assistant"
            for part in (message.get("content") or [])
            if isinstance(part, dict)
        ]
        self.assertTrue(any(part.get("type") == "tool_use" for part in assistant_blocks), assistant_blocks)
        user_blocks = [
            part
            for message in second.get("messages", [])
            if message.get("role") == "user"
            for part in (message.get("content") or [])
            if isinstance(part, dict)
        ]
        self.assertTrue(any(part.get("type") == "tool_result" for part in user_blocks), user_blocks)

    def test_anthropic_base_url_resolution_matches_rig_core(self) -> None:
        mock = self.start_mock("anthropic")
        cases = (
            ("openscale_prefix", f"{mock.base_url}/anthropic", "/anthropic/v1/messages"),
            ("openscale_trailing_slash", f"{mock.base_url}/anthropic/", "/anthropic/v1/messages"),
            ("versionless_root", mock.base_url, "/v1/messages"),
            ("already_versioned", f"{mock.base_url}/anthropic/v1", "/anthropic/v1/messages"),
            ("full_endpoint", f"{mock.base_url}/anthropic/v1/messages", "/anthropic/v1/messages"),
            ("bare_messages_suffix", f"{mock.base_url}/anthropic/messages", "/anthropic/v1/messages"),
        )
        for label, base_url, expected_path in cases:
            with self.subTest(case=label, base_url=base_url):
                mock.requests.clear()
                status, payload = self.request(
                    "POST",
                    "/api/hubbot/test",
                    {
                        "provider": "anthropic",
                        "base_url": base_url,
                        "model": "claude-test",
                        "api_key": "sk-ant-local-test-key-123456",
                    },
                )
                self.assertEqual(status, 200, payload)
                self.assertTrue(payload.get("ok"), payload)
                self.assertEqual(len(mock.requests), 1)
                req = mock.requests[0]
                self.assertEqual(req["path"], expected_path)
                self.assertNotIn("/v1/v1", req["path"])
                self.assertNotEqual(req["path"], "/anthropic/messages")
                self.assertEqual(req["headers"].get("x-api-key"), "sk-ant-local-test-key-123456")
                self.assertEqual(req["headers"].get("anthropic-version"), "2023-06-01")


class HostEnvironmentSeparationTests(HubBotBrokerTestCase):
    """Engine context, tool data and policy denials must separate server·host
    runtimes from agent bots."""

    def test_fleet_status_separates_agent_bots_from_server_hosts(self) -> None:
        human = self.create_peer("Owner", "human")
        self.host_fleet()
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call("call_peers", "list_peers", {}),
                _openai_text("에이전트 봇 2대와 호스트 1대를 구분해 보고했습니다."),
            ],
        )
        self.use_mock_llm(mock)
        reply = self.ask_hubbot(human, "봇 현황 보여줘", timeout=25.0)
        tool_text = "\n".join(_tool_result_texts(mock.requests[1]))
        # Child agents and the host runtime stay categorically separated in
        # the fleet data the model reports from: real bot display names, never
        # raw internal aliases.
        self.assertIn("헌터", tool_text)
        self.assertIn("비서", tool_text)
        self.assertIn('"peer_category":"agent_bot"', tool_text)
        self.assertIn('"peer_category":"host"', tool_text)
        self.assertIn('"display_name":"헌터"', tool_text)
        self.assertIn('"kind":"openbot-host"', tool_text)
        # Only the two child agent bots are assignable candidates; the host
        # runtime is categorized separately and never counted among them.
        self.assertEqual(tool_text.count('"peer_category":"agent_bot"'), 2)
        self.assertEqual(tool_text.count('"peer_category":"host"'), 1)
        self.assertNotIn("OpenBot-Mac-agent-e7d1e4c4", reply["text"])
        self.assertNotIn("OpenBot-Mac-agent-b2c3d4e5", reply["text"])

    def test_host_only_hub_never_recommends_the_host(self) -> None:
        human = self.create_peer("Owner", "human")
        host_id = self.register_host("OpenBot-Mac", agents=[])
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call("call_task", "create_and_assign_task", {"title": "호스트에 배정", "bot_id": host_id}),
                _openai_text("지금 배정 가능한 에이전트 봇이 없습니다."),
            ],
        )
        self.use_mock_llm(mock)
        reply = self.ask_hubbot(human, "유휴 봇 추천해줘", timeout=25.0)
        # The host runtime is never an assignment target: the tool result
        # handed back to the LLM denies the host outright.
        tool_text = "\n".join(_tool_result_texts(mock.requests[1]))
        self.assertIn("OpenBot-Mac", tool_text)
        self.assertIn("서버·실행 환경 호스트", tool_text)
        self.assertIn("업무 배정·대화 대상이 아닙니다", tool_text)
        # A host-only hub has no assignable child bot to recommend instead.
        self.assertNotIn("사용하세요", tool_text)
        self.assertEqual(len(mock.requests), 2)
        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200, tasks)
        self.assertEqual(tasks["tasks"], [])

    def test_snapshot_propagates_display_names_and_categories(self) -> None:
        human = self.create_peer("Owner", "human")
        fleet = self.host_fleet()
        peers = self.request("GET", "/api/snapshot")[1]["peers"]
        host = next(peer for peer in peers if peer["kind"] == "openbot-host")
        self.assertEqual(host["display_name"], "OpenBot-Mac")
        self.assertEqual(host["id"], fleet["host"])
        child = next(peer for peer in peers if peer.get("id") == fleet["hunter"])
        self.assertEqual(child.get("host_id"), host["id"])
        self.assertEqual(child["display_name"], "헌터")
        self.assertEqual(child["agent_name"], "헌터")
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call("call_peers", "list_peers", {}),
                _openai_text("헌터와 비서를 확인했습니다."),
            ],
        )
        self.use_mock_llm(mock)
        reply = self.ask_hubbot(human, "봇 상태 알려줘", timeout=25.0)
        # Human-facing text never leaks the raw `*-agent-<uuid>` alias...
        self.assertNotIn(child["alias"], reply["text"])
        self.assertIn("헌터", reply["text"])
        # ...while the engine itself addresses the child bot by its
        # propagated display name in both tool data and prompt context.
        tool_text = "\n".join(_tool_result_texts(mock.requests[1]))
        self.assertIn('"display_name":"헌터"', tool_text)
        self.assertIn('"agent_name":"헌터"', tool_text)
        self.assertIn("헌터 (OpenBot-Mac)", _system_prompt_text(mock.requests[0]))

    def test_assign_task_to_host_is_rejected_with_child_bot_names(self) -> None:
        human = self.create_peer("Owner", "human")
        fleet = self.host_fleet()
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_tool_call("call_task", "create_and_assign_task", {"title": "호스트에 배정", "bot_id": fleet["host"]}),
                _openai_text("호스트 환경에는 업무를 배정할 수 없습니다."),
            ],
        )
        self.use_mock_llm(mock)
        reply = self.ask_hubbot(human, "OpenBot-Mac에 업무를 배정해줘", timeout=25.0)
        self.assertIn("호스트 환경", reply["text"])
        # The tool result handed back to the LLM explains why and names the
        # real child agent bots that can take the work instead.
        self.assertEqual(len(mock.requests), 2)
        tool_messages = [
            message for message in mock.requests[1]["body"]["messages"]
            if message.get("role") == "tool"
        ]
        self.assertTrue(tool_messages, mock.requests[1]["body"]["messages"])
        tool_text = " ".join(str(message.get("content") or "") for message in tool_messages)
        self.assertIn("서버·실행 환경 호스트", tool_text)
        self.assertIn("헌터", tool_text)
        self.assertIn("비서", tool_text)
        # No real task was created for the host runtime.
        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200, tasks)
        self.assertEqual(tasks["tasks"], [])

    def test_llm_prompt_splits_agent_bots_and_hosts_and_keeps_ops_guidance(self) -> None:
        human = self.create_peer("Owner", "human")
        fleet = self.host_fleet()
        mock = self.start_mock("openai", responses=[_openai_text("확인했습니다.")] * 2)
        self.use_mock_llm(mock)
        self.ask_hubbot(human, "봇 현황 보여줘", timeout=25.0)
        system_prompt = _system_prompt_text(mock.requests[0])
        # Agent bots and server hosts are split into dedicated sections.
        self.assertIn("[에이전트 봇]", system_prompt)
        self.assertIn("[실행 환경 호스트]", system_prompt)
        self.assertIn("헌터", system_prompt)
        self.assertIn("OpenBot-Mac", system_prompt)
        self.assertIn("현재 상태: 피어 전체", system_prompt)
        # Display names only: raw aliases and internal peer ids never appear.
        self.assertNotIn("OpenBot-Mac-agent-e7d1e4c4", system_prompt)
        self.assertNotIn(fleet["host"], system_prompt)
        self.assertNotIn(fleet["hunter"], system_prompt)
        # Built-in public ops knowledge is ALWAYS embedded...
        self.assertIn("[peers-bridge 운영 핵심 지식", system_prompt)
        self.assertIn("[허브 기본 운영 원칙]", system_prompt)
        # ...including the host-separation rule and the display-name rule that
        # forbids speaking internal codes to the user.
        self.assertIn("업무 배정 대상이 아니다", system_prompt)
        self.assertIn("표시 이름(display_name)", system_prompt)
        self.assertIn("-agent-<uuid>", system_prompt)

    def test_ops_guidance_survives_deleted_memories(self) -> None:
        human = self.create_peer("Owner", "human")
        self.host_fleet()
        status, listed = self.request("GET", "/api/hubbot/memories")
        self.assertEqual(status, 200, listed)
        for memory in listed["memories"]:
            self.request("DELETE", f"/api/hubbot/memories/{memory['id']}")
        self.assertEqual(self.request("GET", "/api/hubbot/memories")[1]["memories"], [])
        mock = self.start_mock("openai", responses=[_openai_text("확인했습니다.")] * 2)
        self.use_mock_llm(mock)
        self.ask_hubbot(human, "봇 현황 보여줘", timeout=25.0)
        system_prompt = _system_prompt_text(mock.requests[0])
        self.assertIn("[peers-bridge 운영 핵심 지식", system_prompt)
        self.assertIn("[허브 기본 운영 원칙]", system_prompt)
        self.assertIn("호스트/서버 환경", system_prompt)
        self.assertIn("표시 이름", system_prompt)


class DualAuthAndSecurityTests(HubBotBrokerTestCase):
    def test_api_key_masking_redaction_and_snapshot_privacy(self) -> None:
        status, payload = self.put_config(
            {
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "api_key": "sk-super-secret-key-9876543210",
            }
        )
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertTrue(config["has_api_key"])
        self.assertTrue(config["api_key_hint"].startswith("sk-s"))
        self.assertNotIn("sk-super-secret-key-9876543210", json.dumps(config))
        status, fetched = self.request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, fetched)
        self.assertNotIn("sk-super-secret-key-9876543210", json.dumps(fetched))
        snap = self.snapshot()
        self.assertNotIn("sk-super-secret-key-9876543210", json.dumps(snap))
        self.assertEqual(snap["hubbot"]["mode"], "autonomous")
        self.assertEqual(snap["hubbot"]["provider"], "openai")
        self.assertEqual(snap["hubbot"]["auth_type"], "api_key")
        # Clearing the key drops back to Stage-1 without leaking the old value.
        status, cleared = self.put_config({"provider": "openai", "clear_api_key": True})
        self.assertEqual(status, 200, cleared)
        self.assertFalse(cleared["config"]["has_api_key"])
        self.assertEqual(cleared["config"]["mode"], "builtin_stage1")
        self.assertNotIn("sk-super-secret-key-9876543210", json.dumps(cleared))

    def test_ssrf_url_rejection_and_loopback_allow(self) -> None:
        # Cloud metadata / link-local / unspecified / non-http(s) targets are always
        # rejected FIRST, even for providers with allow_private_http: true.
        for bad_url in (
            "http://169.254.169.254/latest/meta-data",
            "http://169.254.170.2/v2/credentials",
            "http://[fe80::1]/v1",
            "http://[fd00:ec2::254]/latest/meta-data",
            "http://0.0.0.0/v1",
            "http://metadata.google.internal/computeMetadata/v1",
            "http://metadata/v1",
            "file:///etc/passwd",
            "ftp://example.com/v1",
            "javascript:alert(1)",
        ):
            for provider in ("ollama", "ocx-proxy"):
                with self.subTest(url=bad_url, provider=provider):
                    status, payload = self.put_config(
                        {"provider": provider, "base_url": bad_url, "model": "local"}
                    )
                    self.assertEqual(status, 400, payload)
                    self.assertIn("base_url", payload.get("message", ""))

        # Public cloud providers STILL reject private LAN / Docker http:// URLs.
        for bad_url in (
            "http://192.168.1.20/v1",
            "http://10.0.0.5/v1",
            "http://host.docker.internal:11434/v1",
            "http://example.com/v1",
        ):
            with self.subTest(url=bad_url):
                status, payload = self.put_config(
                    {"provider": "openai", "base_url": bad_url, "model": "local", "api_key": "sk-cloud-key-123456"}
                )
                self.assertEqual(status, 400, payload)
                self.assertIn("base_url", payload.get("message", ""))

        # Local / custom / proxy providers explicitly allow private LAN and Docker http://.
        for provider, good_url in (
            ("ollama", "http://192.168.1.50:11434/v1"),
            ("ollama", "http://host.docker.internal:11434/v1"),
            ("ocx-proxy", "http://192.168.1.50:8080/v1"),
            ("ocx-proxy", "http://host.docker.internal:8080/v1"),
        ):
            with self.subTest(provider=provider, url=good_url):
                status, payload = self.put_config(
                    {"provider": provider, "base_url": good_url, "model": "local-model"}
                )
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload["config"]["base_url"], good_url)

        status, payload = self.put_config(
            {"provider": "openai-compat", "base_url": "http://127.0.0.1:11434/v1", "model": "llama3.1"}
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["mode"], "autonomous")
        self.assertEqual(payload["config"]["provider"], "openai-compat")
        status, payload = self.put_config(
            {"provider": "oauth-bearer", "base_url": "http://localhost:9999/v1", "oauth_token": "oauth-token-abc"}
        )
        self.assertEqual(status, 200, payload)

    def test_provider_aliases_never_return_unknown_provider(self) -> None:
        cases = [
            ("ollama", "ollama"),
            ("ollama-compat", "ollama"),
            ("custom", "ollama"),
            ("litellm", "ollama"),
            ("vllm", "ollama"),
            ("zai", "zai"),
            ("z.ai", "zai"),
            ("glm", "zai"),
            ("glm-coding", "zai"),
            ("deepseek", "deepseek"),
            ("xai", "xai"),
            ("grok", "xai"),
            ("moonshot", "moonshot"),
            ("kimi", "kimi-coding"),
            ("kimi-coding", "kimi-coding"),
            ("qwen", "qwen-cloud"),
            ("dashscope", "qwen-cloud"),
            ("custom-anthropic", "anthropic-compat"),
            ("anthropic-compat", "anthropic-compat"),
            ("ocx", "ocx-proxy"),
            ("opencodex", "ocx-proxy"),
            ("ocx-proxy", "ocx-proxy"),
        ]
        # `openai-compat` is its own provider and `custom-openai` is its alias;
        # it has no default endpoint/model, so it needs explicit values.
        for requested in ("openai-compat", "custom-openai"):
            with self.subTest(provider=requested):
                status, payload = self.put_config({
                    "provider": requested,
                    "base_url": "http://127.0.0.1:11434/v1",
                    "model": "llama3.1",
                })
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload["config"]["provider"], "openai-compat",
                                 f"{requested} should normalize to openai-compat")
        # Reset to a provider with a default so the rest of the alias table can
        # be saved with a provider-only patch.
        status, payload = self.put_config({"provider": "ollama"})
        self.assertEqual(status, 200, payload)
        for requested, canonical in cases:
            with self.subTest(provider=requested):
                status, payload = self.put_config({"provider": requested})
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload["config"]["provider"], canonical,
                                 f"{requested} should normalize to {canonical}")

    def test_zai_coding_plan_config_strips_trailing_chat_completions(self) -> None:
        status, payload = self.put_config(
            {
                "provider": "zai",
                "base_url": "https://api.z.ai/api/coding/paas/v4/chat/completions",
                "model": "glm-5.3-flash",
                "api_key": "zai-test-key-123456",
            }
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["provider"], "zai")
        self.assertEqual(payload["config"]["base_url"], "https://api.z.ai/api/coding/paas/v4")
        self.assertEqual(payload["config"]["model"], "glm-5.3-flash")
        self.assertEqual(payload["config"]["mode"], "autonomous")
        # Trailing /messages suffix is stripped for Anthropic-style providers too.
        status, payload = self.put_config(
            {
                "provider": "custom-anthropic",
                "base_url": "https://api.anthropic.com/v1/messages/",
                "model": "claude-sonnet-4-5",
            }
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["provider"], "anthropic-compat")
        self.assertEqual(payload["config"]["base_url"], "https://api.anthropic.com/v1")

    def test_connection_test_supports_zai_and_ollama_overrides(self) -> None:
        mock = self.start_mock("openai")
        base_url = f"{mock.base_url}/api/coding/paas/v4"
        for provider in ("zai", "ollama"):
            with self.subTest(provider=provider):
                mock.requests.clear()
                status, payload = self.request(
                    "POST",
                    "/api/hubbot/test",
                    {
                        "provider": provider,
                        "base_url": base_url,
                        "model": "glm-5.3-flash",
                        "api_key": f"{provider}-test-key-123456",
                    },
                )
                self.assertEqual(status, 200, payload)
                self.assertTrue(payload.get("ok"), payload)
                self.assertEqual(payload.get("provider"), provider)
                self.assertEqual(len(mock.requests), 1)
                request = mock.requests[0]
                self.assertEqual(request["path"], "/api/coding/paas/v4/chat/completions")
                self.assertEqual(request["headers"].get("authorization"), f"Bearer {provider}-test-key-123456")

    def test_oauth_token_atomic_0600_storage_and_delete_reset(self) -> None:
        status, payload = self.put_config(
            {
                "provider": "oauth-bearer",
                "base_url": "https://api.example.com/v1",
                "model": "o4-mini",
                "oauth_token": "oauth-secret-token-abcdef",
                "oauth_refresh_token": "refresh-secret-token-abcdef",
            }
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["config"]["has_oauth_token"])
        credentials = self.root / "hubbot-credentials.json"
        self.assertTrue(credentials.exists())
        mode = stat.S_IMODE(credentials.stat().st_mode)
        self.assertEqual(mode, 0o600)
        raw = credentials.read_text(encoding="utf-8")
        self.assertIn("oauth-secret-token-abcdef", raw)
        status, fetched = self.request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, fetched)
        self.assertNotIn("oauth-secret-token-abcdef", json.dumps(fetched))
        self.assertNotIn("oauth-secret-token-abcdef", json.dumps(self.snapshot()))
        status, deleted = self.request("DELETE", "/api/hubbot/config")
        self.assertEqual(status, 200, deleted)
        self.assertEqual(deleted["config"]["mode"], "builtin_stage1")
        self.assertEqual(deleted["config"]["provider"], "none")
        self.assertEqual(deleted["config"]["auth_type"], "none")
        self.assertFalse(deleted["config"]["has_api_key"])
        self.assertFalse(deleted["config"]["has_oauth_token"])


class SubscriptionAuthTests(HubBotBrokerTestCase):
    def _install_mock_cli(self, name: str, script: str) -> Path:
        bin_dir = self.root / "bin"
        bin_dir.mkdir(exist_ok=True)
        path = bin_dir / name
        path.write_text(script, encoding="utf-8")
        path.chmod(0o755)
        return bin_dir

    def _env_for_mock_cli(self, bin_dir: Path) -> None:
        # The broker is already running in setUp; restart it with PATH + no probe mock.
        self._stop_broker()
        env = self.env.copy()
        env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
        env.pop("HUBBOT_CLI_PROBE_MOCK", None)
        self.env = env
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(self._health_ok, timeout=10.0, description="broker health after PATH change")

    def test_device_code_flow_parses_allow_listed_url_and_code(self) -> None:
        script = """#!/bin/sh
if [ "$1" = "--version" ]; then echo "codex 9.9.9"; exit 0; fi
if [ "$1" = "login" ] && [ "$2" = "status" ]; then echo '{"logged_in":false}'; exit 0; fi
if [ "$1" = "login" ] && [ "$2" = "--device-auth" ]; then
  echo "Open https://auth.openai.com/device"
  echo "Enter code: WXYZ-1234"
  sleep 1
  exit 0
fi
exit 1
"""
        bin_dir = self._install_mock_cli("codex", script)
        self._env_for_mock_cli(bin_dir)
        status, payload = self.request("POST", "/api/hubbot/auth/start", {"provider": "chatgpt-sub"})
        self.assertEqual(status, 200, payload)
        flow = payload["flow"]
        self.assertEqual(flow["provider"], "chatgpt-sub")
        self.assertFalse(flow["accepts_code_paste"])
        self.assertEqual(flow["authorization_url"], "https://auth.openai.com/device")
        self.assertEqual(flow["user_code"], "WXYZ-1234")
        _wait_for(
            lambda: self.request("GET", f"/api/hubbot/auth/status?flow_id={flow['flow_id']}")[1]["flow"]["phase"] == "succeeded",
            timeout=6.0,
            description="device auth success",
        )
        status, config = self.request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, config)
        self.assertEqual(config["config"]["provider"], "chatgpt-sub")
        self.assertEqual(config["config"]["auth_type"], "subscription")
        self.assertEqual(config["config"]["mode"], "autonomous")

    def test_paste_code_claude_flow_accepts_sanitized_code(self) -> None:
        script = """#!/bin/sh
if [ "$1" = "--version" ]; then echo "claude 9.9.9"; exit 0; fi
if [ "$1" = "auth" ] && [ "$2" = "status" ]; then echo '{"logged_in":false}'; exit 0; fi
if [ "$1" = "auth" ] && [ "$2" = "login" ]; then
  echo "Open https://claude.ai/oauth/authorize?client=test"
  echo "Paste code:"
  read CODE
  echo "accepted:$CODE"
  exit 0
fi
exit 1
"""
        bin_dir = self._install_mock_cli("claude", script)
        self._env_for_mock_cli(bin_dir)
        status, payload = self.request("POST", "/api/hubbot/auth/start", {"provider": "claude-sub"})
        self.assertEqual(status, 200, payload)
        flow = payload["flow"]
        self.assertTrue(flow["accepts_code_paste"])
        self.assertEqual(flow["authorization_url"], "https://claude.ai/oauth/authorize?client=test")
        _wait_for(lambda: bool(flow["flow_id"]), description="flow id")
        status, submitted = self.request(
            "POST",
            "/api/hubbot/auth/submit-code",
            {"flow_id": flow["flow_id"], "code": "abc-123\nmalicious\r\nline"},
        )
        self.assertEqual(status, 200, submitted)
        _wait_for(
            lambda: self.request("GET", f"/api/hubbot/auth/status?flow_id={flow['flow_id']}")[1]["flow"]["phase"] == "succeeded",
            timeout=6.0,
            description="paste code auth success",
        )
        status, config = self.request("GET", "/api/hubbot/config")
        self.assertEqual(config["config"]["provider"], "claude-sub")
        self.assertEqual(config["config"]["auth_type"], "subscription")

    def test_cli_login_preserves_vault_and_other_settings(self) -> None:
        script = """#!/bin/sh
if [ "$1" = "--version" ]; then echo "codex 9.9.9"; exit 0; fi
if [ "$1" = "login" ] && [ "$2" = "status" ]; then echo '{"logged_in":false}'; exit 0; fi
if [ "$1" = "login" ] && [ "$2" = "--device-auth" ]; then
  echo "Open https://auth.openai.com/device"
  echo "Enter code: KEEP-1234"
  sleep 1
  exit 0
fi
exit 1
"""
        bin_dir = self._install_mock_cli("codex", script)
        self._env_for_mock_cli(bin_dir)
        status, payload = self.request(
            "PUT",
            "/api/hubbot/config",
            {
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "api_key": "sk-openai-hostset-vault-1234",
                "decision_mode": "shadow",
                "decision_provider": "openai-nano",
                "decision_model": "gpt-5-nano",
                "frontier_provider": "anthropic",
                "frontier_model": "claude-opus-4-1",
                "fallback_provider": "openai",
                "fallback_model": "gpt-4.1-mini",
                "web_search_provider": "tavily",
                "tavily_api_key": "tvly-hostset-key-12345",
            },
        )
        self.assertEqual(status, 200, payload)
        status, start = self.request("POST", "/api/hubbot/auth/start", {"provider": "chatgpt-sub"})
        self.assertEqual(status, 200, start)
        flow_id = start["flow"]["flow_id"]
        _wait_for(
            lambda: self.request("GET", f"/api/hubbot/auth/status?flow_id={flow_id}")[1]["flow"]["phase"] == "succeeded",
            timeout=6.0,
            description="device auth success with preserved settings",
        )
        status, config = self.request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, config)
        cfg = config["config"]
        self.assertEqual(cfg["provider"], "chatgpt-sub")
        self.assertEqual(cfg["decision_mode"], "shadow")
        self.assertEqual(cfg["decision_provider"], "openai-nano")
        self.assertEqual(cfg["frontier_provider"], "anthropic")
        self.assertEqual(cfg["frontier_model"], "claude-opus-4-1")
        self.assertEqual(cfg["fallback_provider"], "openai")
        self.assertEqual(cfg["web_search_provider"], "tavily")
        providers = {p["id"]: p for p in config["providers"]}
        self.assertTrue(providers["openai"]["connected"], "CLI login must preserve provider vault")
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        self.assertNotIn("provider_credentials", json.dumps(context))

    def test_cancel_and_signout_subscription_flow(self) -> None:
        script = """#!/bin/sh
if [ "$1" = "--version" ]; then echo "codex 9.9.9"; exit 0; fi
if [ "$1" = "login" ] && [ "$2" = "status" ]; then echo '{"logged_in":false}'; exit 0; fi
if [ "$1" = "login" ] && [ "$2" = "--device-auth" ]; then
  echo "Open https://auth.openai.com/device"
  echo "Enter code: HOLD-9999"
  sleep 20
  exit 0
fi
exit 1
"""
        bin_dir = self._install_mock_cli("codex", script)
        self._env_for_mock_cli(bin_dir)
        status, payload = self.request("POST", "/api/hubbot/auth/start", {"provider": "chatgpt-sub"})
        self.assertEqual(status, 200, payload)
        flow_id = payload["flow"]["flow_id"]
        status, cancelled = self.request("POST", "/api/hubbot/auth/cancel", {"flow_id": flow_id})
        self.assertEqual(status, 200, cancelled)
        self.assertEqual(cancelled["flow"]["phase"], "cancelled")
        status, final = self.request("GET", f"/api/hubbot/auth/status?flow_id={flow_id}")
        self.assertEqual(final["flow"]["phase"], "cancelled")
        status, signed_out = self.request("POST", "/api/hubbot/auth/signout", {"provider": "chatgpt-sub"})
        self.assertEqual(status, 200, signed_out)
        self.assertEqual(signed_out["config"]["provider"], "none")
        self.assertEqual(signed_out["config"]["mode"], "builtin_stage1")


class DirectAliasRouteTests(HubBotBrokerTestCase):
    def test_non_api_hubbot_routes_enforce_auth_and_match_api_payloads(self) -> None:
        cases = [
            ("GET", "/hubbot/config", None),
            ("PUT", "/hubbot/config", {"provider": "openai", "api_key": "sk-noauth-test-key-123456"}),
            ("POST", "/hubbot/welcome", {}),
            ("POST", "/hubbot/test", {}),
            ("GET", "/hubbot/auth/status", None),
        ]
        for method, path, body in cases:
            with self.subTest(method=method, path=path):
                status, payload = self.request(method, path, body, token=None)
                self.assertEqual(status, 401, payload)
                self.assertEqual(payload.get("error"), "unauthorized")

        status, alias_config = self.request("GET", "/hubbot/config")
        self.assertEqual(status, 200, alias_config)
        status, api_config = self.request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, api_config)
        self.assertEqual(alias_config["config"], api_config["config"])
        self.assertEqual(alias_config["providers"], api_config["providers"])

        status, alias_welcome = self.request("POST", "/hubbot/welcome", {})
        self.assertEqual(status, 200, alias_welcome)
        self.assertTrue(alias_welcome["seeded"])
        status, second = self.request("POST", "/api/hubbot/welcome", {})
        self.assertEqual(status, 200, second)
        self.assertFalse(second["seeded"])

        status, test_result = self.request("POST", "/hubbot/test", {})
        self.assertEqual(status, 200, test_result)
        self.assertIn("mode", test_result)
        self.assertEqual(test_result["mode"], "builtin_stage1")

class EmptyChunkedBodyAndConfigHardeningTests(HubBotBrokerTestCase):
    """Gate: Cloudflare-Tunnel bodyless POSTs (empty chunked) must never 500."""

    def raw_post(self, path: str, *, body: bytes | None = None, chunked: bool = True) -> tuple[int, bytes]:
        head = [
            f"POST {path} HTTP/1.1",
            f"Host: 127.0.0.1:{self.port}",
            f"Authorization: Bearer {TOKEN}",
            "Content-Type: application/json",
            "Connection: close",
        ]
        if chunked:
            head.append("Transfer-Encoding: chunked")
            payload = b"0\r\n\r\n"
        else:
            data = body or b""
            head.append(f"Content-Length: {len(data)}")
            payload = data
        request = ("\r\n".join(head) + "\r\n\r\n").encode("ascii") + payload
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as conn:
            conn.sendall(request)
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
            header_blob, _, rest = buf.partition(b"\r\n\r\n")
            parts = header_blob.split(b" ", 2)
            status = int(parts[1]) if len(parts) > 1 else 0
            length = 0
            for line in header_blob.split(b"\r\n")[1:]:
                if line.lower().startswith(b"content-length:"):
                    try:
                        length = int(line.split(b":", 1)[1].strip())
                    except ValueError:
                        length = 0
            body_bytes = rest
            while len(body_bytes) < length:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                body_bytes += chunk
            return status, body_bytes

    def test_empty_chunked_body_never_returns_500(self) -> None:
        # Mobile sends a bodyless POST that Cloudflare Tunnel delivers as an empty
        # chunked stream (`0\r\n\r\n`); Bun resolves `req.json()` to null there.
        for path in (
            "/hubbot/test",
            "/api/hubbot/test",
            "/hubbot/welcome",
            "/api/hubbot/welcome",
            "/hubbot/watchdog/scan",
            "/api/hubbot/watchdog/scan",
            "/hubbot/dream",
            "/api/hubbot/dream",
            "/api/hubbot/neverstuck/diagnose",
            "/api/rooms/hide-completed",
        ):
            with self.subTest(path=path):
                status, raw = self.raw_post(path)
                self.assertNotIn(status, (400, 500), f"{path} -> {status} {raw[:200]!r}")
                self.assertEqual(status, 200, f"{path} -> {status} {raw[:200]!r}")

    def test_json_null_body_never_returns_500(self) -> None:
        for path in ("/hubbot/test", "/api/hubbot/test", "/hubbot/watchdog/scan"):
            with self.subTest(path=path):
                status, raw = self.raw_post(path, body=b"null", chunked=False)
                self.assertNotIn(status, (400, 500), f"{path} -> {status} {raw[:200]!r}")
                self.assertEqual(status, 200, f"{path} -> {status} {raw[:200]!r}")

    def test_invalid_json_body_on_optional_routes_degrades_to_empty_object(self) -> None:
        status, raw = self.raw_post("/hubbot/test", body=b"{not-json", chunked=False)
        self.assertEqual(status, 200, raw[:200])

    def test_configured_requires_a_real_credential(self) -> None:
        # zai autopopulates base_url, but without an api_key it is NOT connected.
        status, payload = self.put_config({"provider": "zai"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["mode"], "builtin_stage1")
        self.assertFalse(payload["config"]["configured"])

        status, payload = self.put_config({"provider": "zai", "api_key": "zai-live-key-123456"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["mode"], "autonomous")
        self.assertTrue(payload["config"]["configured"])

        # Keyless local gateway (ocx-proxy): a base_url alone is enough.
        status, payload = self.put_config(
            {"provider": "ocx-proxy", "base_url": "http://127.0.0.1:8080/v1", "clear_api_key": True}
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["provider"], "ocx-proxy")
        self.assertEqual(payload["config"]["mode"], "autonomous")
        self.assertTrue(payload["config"]["configured"])
        self.assertFalse(payload["config"]["has_oauth_token"])

    def test_corrupted_non_string_config_fields_never_crash(self) -> None:
        corrupted = {
            "provider": 12345,
            "auth_type": ["api_key"],
            "model": {"nested": True},
            "base_url": 42,
            "api_key": ["not", "a", "string"],
            "oauth_refresh_url": False,
            "stall_threshold_minutes": "not-a-number",
            "system_prompt_extra": 9,
            "confirm_before_action": "yes",
            "auto_welcome": 0,
            "proactive_watchdog": {},
        }
        self.sqlite_exec(
            "INSERT INTO hub_settings (key, value) VALUES ('hubbot_config', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(corrupted),),
        )
        status, payload = self.request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["provider"], "none")
        self.assertEqual(payload["config"]["mode"], "builtin_stage1")
        self.assertFalse(payload["config"]["configured"])

        status, payload = self.put_config({})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["provider"], "none")

        status, payload = self.put_config({"provider": "zai", "api_key": "recovered-key-123456"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["provider"], "zai")
        self.assertEqual(payload["config"]["mode"], "autonomous")


OPENAI_COMPAT_TS = r'''
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { RequestValidationError } from "./broker/link_preview.ts";
import {
  HUBBOT_CONFIG_SETTING_KEY,
  deleteHubBotConfig,
  deriveHubBotMode,
  getHubBotProvider,
  hubBotProviderConnection,
  loadHubBotConfig,
  normalizeHubBotProviderId,
  publicHubBotConfig,
  publicHubBotProviders,
  saveHubBotConfig,
  testHubBotConnection,
  testHubBotDecisionConnection,
} from "./hubbot_auth.ts";

function assert(cond: unknown, msg: string): void {
  if (!cond) throw new Error("ASSERT: " + msg);
}
function eq(actual: unknown, expected: unknown, msg: string): void {
  if (actual !== expected) {
    throw new Error(`ASSERT ${msg}: expected ${JSON.stringify(expected)} got ${JSON.stringify(actual)}`);
  }
}
async function rejects(fn: () => unknown, msg: string, contains?: string): Promise<void> {
  let threw = false;
  try {
    await fn();
  } catch (error) {
    threw = true;
    assert(error instanceof RequestValidationError, msg + " must throw RequestValidationError");
    const err = error as { message?: string };
    if (contains) assert((err.message ?? "").includes(contains), `${msg} message: ${err.message}`);
  }
  assert(threw, msg + " should throw");
}
function makeHost() {
  const settings = new Map<string, string>();
  const dir = mkdtempSync(join(tmpdir(), "hubbot-oc-"));
  return {
    getSetting: (key: string) => (settings.has(key) ? settings.get(key)! : null),
    setSetting: (key: string, value: string) => settings.set(key, value),
    deleteSetting: (key: string) => settings.delete(key),
    credentialsPath: join(dir, "hubbot-credentials.json"),
    settings,
  };
}

// --- 1. Provider catalog + aliases -----------------------------------------
const spec = getHubBotProvider("openai-compat");
assert(Boolean(spec), "openai-compat provider must exist in catalog");
eq(spec!.label, "Custom OpenAI 호환", "openai-compat label");
eq(spec!.default_base_url, "", "openai-compat has empty default base_url");
eq(spec!.default_model, "", "openai-compat has empty default model");
eq(getHubBotProvider("ollama")!.label, "Ollama (로컬)", "ollama label");
eq(normalizeHubBotProviderId("openai-compat"), "openai-compat", "openai-compat stays openai-compat");
eq(normalizeHubBotProviderId("custom-openai"), "openai-compat", "custom-openai -> openai-compat");
for (const alias of ["vllm", "litellm", "custom", "ollama-compat"]) {
  eq(normalizeHubBotProviderId(alias), "ollama", `${alias} -> ollama`);
}

// deriveHubBotMode requires BOTH base_url and model for openai-compat.
const bare = loadHubBotConfig(makeHost());
eq(deriveHubBotMode({ ...bare, provider: "openai-compat", base_url: "", model: "m" }), "builtin_stage1", "openai-compat without base_url");
eq(deriveHubBotMode({ ...bare, provider: "openai-compat", base_url: "http://127.0.0.1:9000/v1", model: "" }), "builtin_stage1", "openai-compat without model");
eq(deriveHubBotMode({ ...bare, provider: "openai-compat", base_url: "http://127.0.0.1:9000/v1", model: "m" }), "autonomous", "openai-compat with base_url+model");

// --- 2. saveHubBotConfig validation (400 before any store mutation) -------
{
  const host = makeHost();
  await rejects(() => saveHubBotConfig(host, { provider: "openai-compat", base_url: "", model: "m" }), "empty base_url", "base_url");
  await rejects(() => saveHubBotConfig(host, { provider: "openai-compat", base_url: "http://127.0.0.1:9000/v1", model: "   " }), "empty model", "model");
  eq(host.getSetting(HUBBOT_CONFIG_SETTING_KEY), null, "rejected save must not write settings");
}
// Stale inherited model rejected when switching TO openai-compat.
{
  const host = makeHost();
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-main-key" });
  const before = host.getSetting(HUBBOT_CONFIG_SETTING_KEY);
  await rejects(() => saveHubBotConfig(host, { provider: "openai-compat", base_url: "http://127.0.0.1:9100/v1" }), "stale inherited model on provider switch", "model");
  eq(host.getSetting(HUBBOT_CONFIG_SETTING_KEY), before, "rejected provider switch must not mutate config");
  saveHubBotConfig(host, { provider: "openai-compat", base_url: "http://127.0.0.1:9100/v1", model: "fresh-model" });
  eq(loadHubBotConfig(host).model, "fresh-model", "explicit model accepted on switch");
}

// --- 3. loadHubBotConfig env key guard -------------------------------------.
{
  const host = makeHost();
  saveHubBotConfig(host, { provider: "openai-compat", base_url: "http://127.0.0.1:9100/v1", model: "local-m" });
  process.env.HUBBOT_API_KEY = "sk-env-secret-key";
  process.env.HUBBOT_BASE_URL = "http://127.0.0.1:9200/v1";
  process.env.HUBBOT_PROVIDER = "openai-compat";
  eq(loadHubBotConfig(host).api_key, "", "env key not backfilled for different base_url");
  process.env.HUBBOT_BASE_URL = "http://127.0.0.1:9100/v1/";
  eq(loadHubBotConfig(host).api_key, "sk-env-secret-key", "env key backfilled for same normalized base_url");
  process.env.HUBBOT_PROVIDER = "openai";
  eq(loadHubBotConfig(host).api_key, "", "env key not backfilled when env provider is not openai-compat");
  delete process.env.HUBBOT_PROVIDER;
  eq(loadHubBotConfig(host).api_key, "sk-env-secret-key", "env key backfilled when env provider unset and URL matches");
  delete process.env.HUBBOT_API_KEY;
  delete process.env.HUBBOT_BASE_URL;
  eq(loadHubBotConfig(host).api_key, "", "no env key -> no api_key");
}

// --- 4. saveHubBotConfig base_url credential scoping ----------------------
{
  const host = makeHost();
  const urlA = "http://127.0.0.1:9100/v1";
  const urlB = "http://127.0.0.1:9200/v1";
  saveHubBotConfig(host, { provider: "openai-compat", base_url: urlA, model: "m", api_key: "sk-key-a" });
  saveHubBotConfig(host, { model: "m2" });
  eq(loadHubBotConfig(host).api_key, "sk-key-a", "same URL save preserves key");
  saveHubBotConfig(host, { base_url: urlB });
  eq(loadHubBotConfig(host).api_key, "", "base_url change drops stored key");
  const storedAfterMove = JSON.parse(String(host.getSetting(HUBBOT_CONFIG_SETTING_KEY) ?? "{}"));
  assert(storedAfterMove.api_key === undefined, "dropped key must not remain in the active stored config");
  // The per-provider vault keeps the old key bound to the OLD endpoint (so
  // switching back restores it) but must never rebind it to the new endpoint
  // when the user did not supply a new key.
  const keptVaultEntry = storedAfterMove.provider_credentials?.["openai-compat"];
  eq(keptVaultEntry?.api_key, "sk-key-a", "endpoint move keeps the old key in the vault");
  assert(
    !String(keptVaultEntry?.base_url ?? "").includes("9200"),
    "vault entry must not be rebound to the new endpoint without a new key",
  );
  saveHubBotConfig(host, { api_key: "sk-key-b" });
  eq(loadHubBotConfig(host).api_key, "sk-key-b", "explicit key saved for URL B");
  saveHubBotConfig(host, { base_url: urlA, api_key: "sk-key-a2" });
  eq(loadHubBotConfig(host).api_key, "sk-key-a2", "new key saved alongside base_url change");
  saveHubBotConfig(host, { base_url: urlA + "/" });
  eq(loadHubBotConfig(host).api_key, "sk-key-a2", "trailing-slash equivalent URL preserves key");
}

// --- 5. testHubBotConnection key scoping + blank guard ---------------------
{
  const host = makeHost();
  const urlA = "http://127.0.0.1:9100/v1";
  const urlB = "http://127.0.0.1:9200/v1";
  saveHubBotConfig(host, { provider: "openai-compat", base_url: urlA, model: "m", api_key: "sk-saved-a" });
  const seen: Array<{ url: string; auth: string | null; body: string }> = [];
  const fetchImpl = async (input: RequestInfo | URL, init?: RequestInit) => {
    const headers = new Headers(init?.headers);
    seen.push({ url: String(input), auth: headers.get("authorization"), body: String(init?.body ?? "") });
    return new Response(JSON.stringify({ choices: [{ message: { content: "OK" } }] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  // Different base_url override: stored key must NOT be forwarded.
  const different = await testHubBotConnection(host, { overrideConfig: { base_url: urlB, model: "m" }, fetchImpl: fetchImpl as typeof fetch });
  assert(different.ok, "probe to other URL should still succeed: " + different.message);
  eq(seen[seen.length - 1].auth, null, "different base_url probe must not send stored key");
  // Same base_url: stored key IS forwarded.
  const same = await testHubBotConnection(host, { fetchImpl: fetchImpl as typeof fetch });
  assert(same.ok, "same URL probe ok: " + same.message);
  eq(seen[seen.length - 1].auth, "Bearer sk-saved-a", "same base_url probe sends stored key");

  // Blank base_url/model on provider switch: ok:false BEFORE mode check.
  const blankHost = makeHost();
  saveHubBotConfig(blankHost, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-cloud-key" });
  const blankBase = await testHubBotConnection(blankHost, {
    overrideConfig: { provider: "openai-compat", model: "m" },
    fetchImpl: fetchImpl as typeof fetch,
  });
  eq(blankBase.ok, false, "blank base_url probe must fail");
  assert(blankBase.message.includes("base_url"), "blank base_url message: " + blankBase.message);
  const blankModel = await testHubBotConnection(blankHost, {
    overrideConfig: { provider: "openai-compat", base_url: urlA },
    fetchImpl: fetchImpl as typeof fetch,
  });
  eq(blankModel.ok, false, "blank model probe must fail");
  assert(blankModel.message.includes("model"), "blank model message: " + blankModel.message);

  // env HUBBOT_API_KEY forwarding gate on provider-switch probes.
  const envHost = makeHost();
  saveHubBotConfig(envHost, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-cloud-key" });
  process.env.HUBBOT_API_KEY = "sk-env-probe-key";
  process.env.HUBBOT_BASE_URL = urlA;
  process.env.HUBBOT_PROVIDER = "openai";
  await testHubBotConnection(envHost, { overrideConfig: { provider: "openai-compat", base_url: urlA, model: "m" }, fetchImpl: fetchImpl as typeof fetch });
  eq(seen[seen.length - 1].auth, null, "env key not forwarded when env provider is not openai-compat");
  process.env.HUBBOT_PROVIDER = "openai-compat";
  process.env.HUBBOT_BASE_URL = urlB;
  await testHubBotConnection(envHost, { overrideConfig: { provider: "openai-compat", base_url: urlA, model: "m" }, fetchImpl: fetchImpl as typeof fetch });
  eq(seen[seen.length - 1].auth, null, "env key not forwarded when env base_url differs");
  process.env.HUBBOT_BASE_URL = urlA + "/";
  await testHubBotConnection(envHost, { overrideConfig: { provider: "openai-compat", base_url: urlA, model: "m" }, fetchImpl: fetchImpl as typeof fetch });
  eq(seen[seen.length - 1].auth, "Bearer sk-env-probe-key", "env key forwarded when provider and normalized base_url match");
  delete process.env.HUBBOT_API_KEY;
  delete process.env.HUBBOT_BASE_URL;
  delete process.env.HUBBOT_PROVIDER;
}

// --- 6. fallback_base_url change drops fallback_api_key --------------------
{
  const host = makeHost();
  const urlA = "http://127.0.0.1:9300/v1";
  const urlB = "http://127.0.0.1:9301/v1";
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-main" });
  saveHubBotConfig(host, { fallback_provider: "openai-compat", fallback_base_url: urlA, fallback_model: "fb", fallback_api_key: "sk-fb-a" });
  eq(loadHubBotConfig(host).fallback_api_key, "sk-fb-a", "fallback key saved");
  saveHubBotConfig(host, { fallback_model: "fb2" });
  eq(loadHubBotConfig(host).fallback_api_key, "sk-fb-a", "fallback key kept on same base_url");
  saveHubBotConfig(host, { fallback_base_url: urlB });
  eq(loadHubBotConfig(host).fallback_api_key, "", "fallback_base_url change drops fallback_api_key without fallback_provider in patch");
}

// --- 7. Frontier/fallback openai-compat validation only when touched ------
{
  const host = makeHost();
  const urlA = "http://127.0.0.1:9400/v1";
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-main" });
  // Inject a legacy incomplete frontier+fallback slot directly.
  const stored = JSON.parse(host.getSetting(HUBBOT_CONFIG_SETTING_KEY)!);
  stored.frontier_provider = "openai-compat";
  stored.frontier_model = "fm";
  stored.frontier_base_url = "";
  stored.fallback_provider = "openai-compat";
  stored.fallback_model = "fbm";
  stored.fallback_base_url = "";
  host.setSetting(HUBBOT_CONFIG_SETTING_KEY, JSON.stringify(stored));
  // Loads and unrelated saves must NOT fail.
  eq(loadHubBotConfig(host).frontier_provider, "openai-compat", "legacy config loads");
  saveHubBotConfig(host, { model: "gpt-4.1" });
  // Touching frontier slot must reject blank base_url.
  await rejects(() => saveHubBotConfig(host, { frontier_provider: "openai-compat", frontier_model: "fm", frontier_base_url: "" }), "frontier blank base_url", "frontier_base_url");
  // Touching fallback slot must reject blank base_url.
  await rejects(() => saveHubBotConfig(host, { fallback_provider: "openai-compat", fallback_base_url: "" }), "fallback blank base_url", "fallback_base_url");
  await rejects(() => saveHubBotConfig(host, { fallback_models: [{ provider: "openai-compat", model: "fbm", base_url: "" }] }), "fallback_models blank base_url", "base_url");
  // canonicalize custom-openai -> openai-compat in frontier/fallback slots.
  saveHubBotConfig(host, { frontier_provider: "custom-openai", frontier_model: "fm", frontier_base_url: urlA });
  eq(loadHubBotConfig(host).frontier_provider, "openai-compat", "custom-openai frontier normalizes");
  saveHubBotConfig(host, { fallback_provider: "custom-openai", fallback_model: "fbm", fallback_base_url: urlA });
  eq(loadHubBotConfig(host).fallback_provider, "openai-compat", "custom-openai fallback normalizes");
}

// --- 8. decision_base_url save scoping + testHubBotDecisionConnection -----
{
  const host = makeHost();
  const recordedA: Array<{ path: string; auth: string | null }> = [];
  const recordedB: Array<{ path: string; auth: string | null }> = [];
  const mkServer = (sink: Array<{ path: string; auth: string | null }>) => Bun.serve({
    port: 0,
    hostname: "127.0.0.1",
    fetch(req) {
      const parsed = new URL(req.url);
      sink.push({ path: parsed.pathname, auth: req.headers.get("authorization") });
      return new Response(JSON.stringify({ data: [] }), { status: 200, headers: { "content-type": "application/json" } });
    },
  });
  const serverA = mkServer(recordedA);
  const serverB = mkServer(recordedB);
  const urlA = `http://127.0.0.1:${serverA.port}/v1`;
  const urlB = `http://127.0.0.1:${serverB.port}/v1`;
  try {
    saveHubBotConfig(host, {
      provider: "openai",
      model: "gpt-4.1-mini",
      api_key: "sk-main",
      decision_provider: "custom-gw",
      decision_base_url: urlA,
      decision_model: "dec-model",
      decision_api_key: "sk-dec-a",
    });
    eq(loadHubBotConfig(host).decision_api_key, "sk-dec-a", "decision key saved");
    saveHubBotConfig(host, { decision_model: "dec-model-2" });
    eq(loadHubBotConfig(host).decision_api_key, "sk-dec-a", "decision key kept on same decision_base_url");

    // Stored decision key forwarded only to the stored decision_base_url.
    const resSame = await testHubBotDecisionConnection(host);
    assert(resSame.ok, "decision probe same URL ok: " + resSame.message);
    assert(recordedA.length > 0, "server A received probe");
    eq(recordedA[recordedA.length - 1].auth, "Bearer sk-dec-a", "stored decision key sent to same URL");

    const resDifferent = await testHubBotDecisionConnection(host, { override: { base_url: urlB } });
    assert(resDifferent.ok, "decision probe other URL ok: " + resDifferent.message);
    assert(recordedB.length > 0, "server B received probe");
    eq(recordedB[recordedB.length - 1].auth, null, "overriding decision base_url must not forward stored key");

    // Changing decision_base_url on save drops the stored decision key.
    saveHubBotConfig(host, { decision_base_url: urlB });
    eq(loadHubBotConfig(host).decision_api_key, "", "decision_base_url change drops decision_api_key");
    saveHubBotConfig(host, { decision_base_url: urlB, decision_api_key: "sk-dec-b" });
    eq(loadHubBotConfig(host).decision_api_key, "sk-dec-b", "explicit decision key saved for URL B");
    saveHubBotConfig(host, { decision_base_url: urlB + "/" });
    eq(loadHubBotConfig(host).decision_api_key, "sk-dec-b", "equivalent decision_base_url preserves key");
  } finally {
    serverA.stop(true);
    serverB.stop(true);
  }
}

// --- 9. Per-provider credential vault --------------------------------------
{
  const host = makeHost();
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-openai-vault-key" });
  saveHubBotConfig(host, { provider: "anthropic", model: "claude-sonnet-4-5", api_key: "sk-ant-vault-key-1234" });
  eq(loadHubBotConfig(host).provider, "anthropic", "primary switched to anthropic");
  eq(loadHubBotConfig(host).api_key, "sk-ant-vault-key-1234", "anthropic primary key loaded");
  const providers = publicHubBotProviders({ config: loadHubBotConfig(host) });
  const byId = new Map(providers.map((entry) => [String(entry.id), entry]));
  eq(byId.get("openai")?.connected, true, "openai stays connected via vault");
  eq(byId.get("anthropic")?.connected, true, "anthropic is connected via vault");
  eq(byId.get("openai")?.saved_model, "gpt-4.1-mini", "openai saved_model exposed");
  eq(byId.get("openai")?.saved_base_url, "https://api.openai.com/v1", "openai saved_base_url exposed");
  assert(String(byId.get("openai")?.connection_hint).includes("••••"), "vault key hint masked");

  // Switching the primary back resolves the vaulted key + endpoint.
  saveHubBotConfig(host, { provider: "openai" });
  eq(loadHubBotConfig(host).provider, "openai", "primary switched back to openai");
  eq(loadHubBotConfig(host).api_key, "sk-openai-vault-key", "openai vault key restored");
  eq(loadHubBotConfig(host).base_url, "https://api.openai.com/v1", "openai endpoint restored");

  // Frontier/fallback slots resolve the vaulted key for their provider.
  saveHubBotConfig(host, { frontier_provider: "anthropic", frontier_model: "claude-opus-4-1" });
  eq(loadHubBotConfig(host).frontier_api_key, "sk-ant-vault-key-1234", "frontier resolved anthropic key from vault");
  saveHubBotConfig(host, { fallback_provider: "anthropic", fallback_model: "claude-sonnet-4-5" });
  eq(loadHubBotConfig(host).fallback_api_key, "sk-ant-vault-key-1234", "fallback resolved anthropic key from vault");

  // Vault never leaks through public config surfaces.
  const pub = publicHubBotConfig(host) as unknown as Record<string, unknown>;
  assert(!("provider_credentials" in pub), "publicHubBotConfig must not expose provider_credentials");
  const loaded = loadHubBotConfig(host) as unknown as Record<string, unknown>;
  assert(!("provider_credentials" in loaded), "HubBotConfig must not carry provider_credentials");
  const providersJson = JSON.stringify(providers);
  assert(!providersJson.includes("sk-openai-vault-key"), "vault raw key never leaves server");

  // testHubBotConnection uses vault key for a non-primary registered provider.
  const seen: Array<{ url: string; auth: string | null; apiKey: string | null }> = [];
  const fetchImpl = async (input: RequestInfo | URL, init?: RequestInit) => {
    const headers = new Headers(init?.headers);
    seen.push({ url: String(input), auth: headers.get("authorization"), apiKey: headers.get("x-api-key") });
    return new Response(JSON.stringify({ choices: [{ message: { content: "OK" } }] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const probe = await testHubBotConnection(host, { overrideConfig: { provider: "anthropic" }, fetchImpl: fetchImpl as typeof fetch });
  assert(probe.ok, "vault probe ok: " + probe.message);
  eq(seen[seen.length - 1].apiKey, "sk-ant-vault-key-1234", "probe used anthropic vault key");
  eq(seen[seen.length - 1].auth, null, "anthropic probe does not forward Bearer");
  assert(seen[seen.length - 1].url.startsWith("https://api.anthropic.com"), "probe used anthropic endpoint");

  // clear_api_key clears only the vaulted key for the primary provider.
  saveHubBotConfig(host, { clear_api_key: true });
  eq(loadHubBotConfig(host).api_key, "", "clear_api_key wipes primary key");
  const afterClear = publicHubBotProviders({ config: loadHubBotConfig(host) });
  const openaiAfterClear = afterClear.find((entry) => entry.id === "openai");
  eq(openaiAfterClear?.connected, false, "cleared provider disconnected in vault");
  const anthropicAfterClear = afterClear.find((entry) => entry.id === "anthropic");
  eq(anthropicAfterClear?.connected, true, "other provider vault key survives clear_api_key");

  // deleteHubBotConfig clears the whole vault.
  deleteHubBotConfig(host);
  eq(host.getSetting(HUBBOT_CONFIG_SETTING_KEY), null, "deleteHubBotConfig removes stored blob/vault");
  const resetProviders = publicHubBotProviders({ config: loadHubBotConfig(host) });
  eq(resetProviders.find((entry) => entry.id === "anthropic")?.connected, false, "delete clears anthropic vault");
}

// First-save legacy migration preserves a pre-vault key across a switch.
{
  const host = makeHost();
  const settings = (host as unknown as { settings: Map<string, string> }).settings;
  settings.set(HUBBOT_CONFIG_SETTING_KEY, JSON.stringify({
    provider: "openai",
    auth_type: "api_key",
    model: "gpt-4.1-mini",
    base_url: "https://api.openai.com/v1",
    api_key: "sk-legacy-vault-key",
  }));
  saveHubBotConfig(host, { provider: "anthropic", model: "claude-sonnet-4-5", api_key: "sk-ant-new-key-9999" });
  eq(loadHubBotConfig(host).api_key, "sk-ant-new-key-9999", "anthropic key saved after legacy migration");
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini" });
  eq(loadHubBotConfig(host).api_key, "sk-legacy-vault-key", "legacy key survived first-save migration");
}

// P0 regression: an UNRELATED save must never wipe the stored frontier/fallback
// keys of a legacy record whose endpoints are blank. The incoming side backfills
// the catalog default base_url, which used to read as an "endpoint change" and
// drop every endpoint-bound key it did not just receive.
{
  const host = makeHost();
  const settings = (host as unknown as { settings: Map<string, string> }).settings;
  settings.set(HUBBOT_CONFIG_SETTING_KEY, JSON.stringify({
    provider: "openai",
    auth_type: "api_key",
    model: "gpt-4.1-mini",
    base_url: "",
    api_key: "sk-legacy-primary-key",
    auto_welcome: true,
    frontier_provider: "anthropic",
    frontier_model: "claude-opus-4-1",
    frontier_base_url: "",
    frontier_api_key: "sk-legacy-frontier-key",
    fallback_provider: "gemini",
    fallback_model: "gemini-2.5-pro",
    fallback_base_url: "",
    fallback_api_key: "sk-legacy-fallback-key",
    fallback_models: [{ provider: "gemini", model: "gemini-2.5-pro", base_url: "", api_key: "sk-legacy-fallback-key" }],
  }));
  saveHubBotConfig(host, { auto_welcome: false });
  const after = loadHubBotConfig(host);
  eq(after.auto_welcome, false, "unrelated save applied the toggle");
  eq(after.api_key, "sk-legacy-primary-key", "unrelated save keeps the primary key");
  eq(after.frontier_api_key, "sk-legacy-frontier-key", "unrelated save keeps the frontier key");
  eq(after.fallback_api_key, "sk-legacy-fallback-key", "unrelated save keeps the fallback key");
  eq(after.fallback_models[0]?.api_key, "sk-legacy-fallback-key", "unrelated save keeps the fallback chain key");
  const storedBlob = String(host.getSetting(HUBBOT_CONFIG_SETTING_KEY) ?? "");
  assert(storedBlob.includes("sk-legacy-frontier-key"), "frontier key still persisted");
  assert(storedBlob.includes("sk-legacy-fallback-key"), "fallback key still persisted");
}

// P1 regression: switching provider from `모델 설정` (no base_url / no api_key in
// the patch) must restore the custom endpoint + key saved for that provider
// instead of falling back to the catalog default and deleting the vault row.
{
  const host = makeHost();
  const customBase = "https://gw.example.com/v1";
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", base_url: customBase, api_key: "sk-openai-gw-key" });
  eq(loadHubBotConfig(host).base_url, customBase, "custom openai endpoint saved");
  saveHubBotConfig(host, { provider: "anthropic", model: "claude-sonnet-4-5", api_key: "sk-ant-switch-key" });
  eq(loadHubBotConfig(host).provider, "anthropic", "switched to anthropic");
  eq(loadHubBotConfig(host).base_url, "https://api.anthropic.com", "anthropic default endpoint applied");
  eq(loadHubBotConfig(host).api_key, "sk-ant-switch-key", "anthropic key applied");

  saveHubBotConfig(host, { provider: "openai" });
  const back = loadHubBotConfig(host);
  eq(back.provider, "openai", "switched back to openai");
  eq(back.base_url, customBase, "custom endpoint restored from the vault, not the catalog default");
  eq(back.api_key, "sk-openai-gw-key", "openai key restored from the vault");
  const vault = JSON.parse(String(host.getSetting(HUBBOT_CONFIG_SETTING_KEY) ?? "{}")).provider_credentials ?? {};
  eq(vault["openai"]?.api_key, "sk-openai-gw-key", "openai vault row preserved");
  eq(vault["openai"]?.base_url, customBase, "openai vault endpoint not rebound");
  eq(vault["anthropic"]?.api_key, "sk-ant-switch-key", "anthropic vault row preserved");
}

// Spec 2d regression: a frontier/fallback key typed in one save is also stored
// in the per-provider vault, so promoting or switching that provider never loses
// it (and a save without a new key never overwrites another provider's row).
{
  const host = makeHost();
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-primary-key" });
  saveHubBotConfig(host, { frontier_provider: "deepseek", frontier_model: "deepseek-chat", frontier_api_key: "sk-frontier-ds" });
  eq(loadHubBotConfig(host).frontier_api_key, "sk-frontier-ds", "frontier key saved on provider change");
  const vault = JSON.parse(String(host.getSetting(HUBBOT_CONFIG_SETTING_KEY) ?? "{}")).provider_credentials ?? {};
  eq(vault["deepseek"]?.api_key, "sk-frontier-ds", "frontier key mirrored into the vault");
  eq(vault["openai"]?.api_key, "sk-primary-key", "unrelated frontier save keeps the primary vault row");
  saveHubBotConfig(host, { provider: "deepseek" });
  eq(loadHubBotConfig(host).api_key, "sk-frontier-ds", "frontier key reused when promoted to primary");
  saveHubBotConfig(host, { fallback_provider: "moonshot", fallback_model: "kimi-k2", fallback_api_key: "sk-fb-moonshot" });
  const vaultAfterFallback = JSON.parse(String(host.getSetting(HUBBOT_CONFIG_SETTING_KEY) ?? "{}"));
  eq(vaultAfterFallback.provider_credentials?.["moonshot"]?.api_key, "sk-fb-moonshot", "fallback key mirrored into the vault");
  eq(vaultAfterFallback.provider_credentials?.["deepseek"]?.api_key, "sk-frontier-ds", "fallback save keeps the frontier vault row");
}

// Gate 3 Round 2 P0-1: after a base_url change without a new key, unrelated
// saves must never rebind the existing vault key to the new endpoint.
{
  const host = makeHost();
  const urlA = "https://proxy-a.example.com/v1";
  const urlB = "https://proxy-b.example.com/v1";
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", base_url: urlA, api_key: "sk-key-a" });
  saveHubBotConfig(host, { base_url: urlB });
  saveHubBotConfig(host, { auto_welcome: false });
  saveHubBotConfig(host, { auto_welcome: true });
  const after = loadHubBotConfig(host);
  const blob = JSON.parse(String(host.getSetting(HUBBOT_CONFIG_SETTING_KEY) ?? "{}"));
  const vaultEntry = blob.provider_credentials?.["openai"] ?? {};
  eq(vaultEntry.api_key, "sk-key-a", "P0-1 vault key preserved");
  eq(vaultEntry.base_url, urlA, "P0-1 vault endpoint stays A");
  eq(after.base_url, urlB, "P0-1 active base_url stays B");
  eq(after.api_key, "", "P0-1 active config does not bind the old key to B");
  assert(blob.api_key === undefined, "P0-1 stored active key stays absent after the endpoint move");
}

// Gate 3 Round 2 P0-2: a legacy blank stored endpoint resolves to the catalog
// default, never to another tier's custom vault endpoint.
{
  const host = makeHost();
  const settings = (host as unknown as { settings: Map<string, string> }).settings;
  const primaryProxy = "https://proxy.example.com/v1";
  const openaiDefault = "https://api.openai.com/v1";
  settings.set(HUBBOT_CONFIG_SETTING_KEY, JSON.stringify({
    provider: "openai",
    auth_type: "api_key",
    model: "gpt-4.1-mini",
    base_url: primaryProxy,
    api_key: "sk-proxy-key",
    auto_welcome: true,
    frontier_provider: "openai",
    frontier_model: "gpt-4.1",
    frontier_base_url: "",
    frontier_api_key: "sk-real-frontier",
    fallback_provider: "openai",
    fallback_model: "gpt-4.1-mini",
    fallback_base_url: "",
    fallback_api_key: "sk-real-fallback",
    fallback_models: [
      { provider: "openai", model: "gpt-4.1-mini", base_url: "", api_key: "sk-real-fallback" },
      { provider: "openai", model: "o4-mini", base_url: "", api_key: "sk-real-chain-tail" },
    ],
    provider_credentials: {
      openai: { api_key: "sk-proxy-key", base_url: primaryProxy, model: "gpt-4.1-mini" },
    },
  }));
  saveHubBotConfig(host, { auto_welcome: false });
  const after = loadHubBotConfig(host);
  eq(after.base_url, primaryProxy, "P0-2 primary custom endpoint kept");
  eq(after.api_key, "sk-proxy-key", "P0-2 primary proxy key kept");
  eq(after.frontier_base_url, openaiDefault, "P0-2 frontier blank endpoint uses catalog default");
  eq(after.frontier_api_key, "sk-real-frontier", "P0-2 frontier key preserved");
  eq(after.fallback_base_url, openaiDefault, "P0-2 fallback blank endpoint uses catalog default");
  eq(after.fallback_api_key, "sk-real-fallback", "P0-2 fallback key preserved");
  eq(after.fallback_models[0]?.base_url, openaiDefault, "P0-2 chain head blank endpoint uses catalog default");
  eq(after.fallback_models[0]?.api_key, "sk-real-fallback", "P0-2 chain head key preserved");
  eq(after.fallback_models[1]?.base_url, openaiDefault, "P0-2 chain tail blank endpoint uses catalog default");
  eq(after.fallback_models[1]?.api_key, "sk-real-chain-tail", "P0-2 chain tail key preserved");
  assert(!after.frontier_base_url.includes("proxy"), "P0-2 frontier endpoint never inherits vault custom URL");
}

// Gate 3 Round 2 P0-3: a frontier key on another endpoint must never overwrite
// the vault row or leak into the primary slot on the next save.
{
  const host = makeHost();
  const urlA = "https://primary-a.example.com/v1";
  const urlB = "https://frontier-b.example.com/v1";
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", base_url: urlA });
  saveHubBotConfig(host, {
    frontier_provider: "openai",
    frontier_model: "gpt-4.1",
    frontier_base_url: urlB,
    frontier_api_key: "sk-frontier-key",
  });
  saveHubBotConfig(host, { auto_welcome: false });
  const after = loadHubBotConfig(host);
  const blob = JSON.parse(String(host.getSetting(HUBBOT_CONFIG_SETTING_KEY) ?? "{}"));
  const vaultEntry = blob.provider_credentials?.["openai"] ?? {};
  eq(vaultEntry.api_key, "sk-frontier-key", "P0-3 vault keeps the frontier key");
  eq(vaultEntry.base_url, urlB, "P0-3 vault endpoint stays B");
  eq(after.base_url, urlA, "P0-3 primary endpoint stays A");
  eq(after.api_key, "", "P0-3 primary at A does not receive the frontier key");
  eq(after.frontier_base_url, urlB, "P0-3 frontier endpoint stays B");
  eq(after.frontier_api_key, "sk-frontier-key", "P0-3 frontier key preserved");
}

// Gate 3 Round 2 P1: explicitly cleared frontier/fallback keys must not
// resurrect from provider_credentials on later unrelated saves.
{
  const host = makeHost();
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-primary-key" });
  saveHubBotConfig(host, { frontier_provider: "openai", frontier_model: "gpt-4.1", frontier_api_key: "sk-frontier-key" });
  saveHubBotConfig(host, { fallback_provider: "openai", fallback_model: "gpt-4.1-mini", fallback_api_key: "sk-fallback-key" });
  saveHubBotConfig(host, { clear_frontier_api_key: true });
  saveHubBotConfig(host, { clear_fallback_api_key: true });
  eq(loadHubBotConfig(host).frontier_api_key, "", "P1 frontier key cleared");
  eq(loadHubBotConfig(host).fallback_api_key, "", "P1 fallback key cleared");
  saveHubBotConfig(host, { auto_welcome: false });
  const after = loadHubBotConfig(host);
  eq(after.frontier_api_key, "", "P1 frontier key stays cleared after unrelated save");
  eq(after.fallback_api_key, "", "P1 fallback key stays cleared after unrelated save");
  eq(after.fallback_models[0]?.api_key, "", "P1 fallback chain key stays cleared");
}

// Gate 3 Round 2 P2: a frontier provider switch must drop the previous
// provider's key even when the caller passes the same explicit base_url.
{
  const host = makeHost();
  const sharedUrl = "https://shared-gateway.example.com/v1";
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-primary-key" });
  saveHubBotConfig(host, {
    frontier_provider: "openai",
    frontier_model: "gpt-4.1",
    frontier_base_url: sharedUrl,
    frontier_api_key: "sk-old-frontier-key",
  });
  eq(loadHubBotConfig(host).frontier_api_key, "sk-old-frontier-key", "P2 old frontier key saved");
  saveHubBotConfig(host, {
    frontier_provider: "deepseek",
    frontier_model: "deepseek-chat",
    frontier_base_url: sharedUrl,
  });
  const after = loadHubBotConfig(host);
  eq(after.frontier_provider, "deepseek", "P2 frontier provider switched");
  eq(after.frontier_base_url, sharedUrl, "P2 explicit same base_url applied");
  eq(after.frontier_api_key, "", "P2 previous provider key cleared on switch with same base_url");
}

// Gate 3 Round 3 P1 (identity matching): removing an unrelated chain tier must
// not resurrect a cleared key by borrowing the removed tier's index slot.
{
  const host = makeHost();
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-primary-r3" });
  saveHubBotConfig(host, {
    fallback_models: [
      { provider: "gemini", model: "gemini-2.5-pro", api_key: "sk-gemini-r3" },
      { provider: "anthropic", model: "claude-sonnet-4-5", api_key: "sk-anthropic-r3" },
    ],
  });
  eq(loadHubBotConfig(host).fallback_models[1]?.api_key, "sk-anthropic-r3", "R3 case1 chain B key saved");
  const vaultBefore = JSON.parse(String(host.getSetting(HUBBOT_CONFIG_SETTING_KEY) ?? "{}")).provider_credentials ?? {};
  eq(vaultBefore["anthropic"]?.api_key, "sk-anthropic-r3", "R3 case1 B key present in vault");
  saveHubBotConfig(host, {
    fallback_models: [
      { provider: "gemini", model: "gemini-2.5-pro" },
      { provider: "anthropic", model: "claude-sonnet-4-5", clear_api_key: true },
    ],
  });
  eq(loadHubBotConfig(host).fallback_models[1]?.api_key, "", "R3 case1 B key cleared");
  saveHubBotConfig(host, {
    fallback_models: [{ provider: "anthropic", model: "claude-sonnet-4-5" }],
  });
  const after = loadHubBotConfig(host);
  eq(after.fallback_models.length, 1, "R3 case1 only B remains");
  eq(after.fallback_models[0]?.provider, "anthropic", "R3 case1 B provider kept");
  eq(after.fallback_models[0]?.api_key, "", "R3 case1 removing A keeps B key cleared");
}

// Gate 3 Round 3 P1 (identity matching): reordering [A, B] -> [B, A] with B's
// base_url omitted must keep B's stored endpoint and cleared key, never the
// provider's different vault/frontier URL or key.
{
  const host = makeHost();
  const vaultUrl = "https://frontier-vault.example.com/v1";
  const openaiDefault = "https://api.openai.com/v1";
  saveHubBotConfig(host, {
    provider: "openai",
    model: "gpt-4.1-mini",
    base_url: vaultUrl,
    api_key: "sk-vault-openai-r3",
  });
  saveHubBotConfig(host, {
    fallback_models: [
      { provider: "gemini", model: "gemini-2.5-pro", api_key: "sk-gemini-r3" },
      { provider: "openai", model: "gpt-4.1-mini", base_url: openaiDefault, clear_api_key: true },
    ],
  });
  const before = loadHubBotConfig(host);
  eq(before.fallback_models[1]?.base_url, openaiDefault, "R3 case2 B stored endpoint");
  eq(before.fallback_models[1]?.api_key, "", "R3 case2 B key cleared");
  saveHubBotConfig(host, {
    fallback_models: [
      { provider: "openai", model: "gpt-4.1-mini" },
      { provider: "gemini", model: "gemini-2.5-pro" },
    ],
  });
  const after = loadHubBotConfig(host);
  eq(after.fallback_models[0]?.provider, "openai", "R3 case2 reordered B first");
  eq(after.fallback_models[0]?.api_key, "", "R3 case2 omitted base_url keeps B key cleared");
  eq(after.fallback_models[0]?.base_url, openaiDefault, "R3 case2 omitted base_url keeps B endpoint, not vault URL");
  eq(after.fallback_models[1]?.api_key, "sk-gemini-r3", "R3 case2 A key preserved through reorder");
}

// Gate 3 Round 3 P1 (identity matching): reordering with an explicit base_url
// on B matching its stored endpoint must still keep B's key cleared.
{
  const host = makeHost();
  const vaultUrl = "https://frontier-vault.example.com/v1";
  const openaiDefault = "https://api.openai.com/v1";
  saveHubBotConfig(host, {
    provider: "openai",
    model: "gpt-4.1-mini",
    base_url: vaultUrl,
    api_key: "sk-vault-openai-r3",
  });
  saveHubBotConfig(host, {
    fallback_models: [
      { provider: "gemini", model: "gemini-2.5-pro", api_key: "sk-gemini-r3" },
      { provider: "openai", model: "gpt-4.1-mini", base_url: openaiDefault, clear_api_key: true },
    ],
  });
  saveHubBotConfig(host, {
    fallback_models: [
      { provider: "openai", model: "gpt-4.1-mini", base_url: openaiDefault },
      { provider: "gemini", model: "gemini-2.5-pro" },
    ],
  });
  const after = loadHubBotConfig(host);
  eq(after.fallback_models[0]?.api_key, "", "R3 case2b explicit base_url keeps B key cleared");
  eq(after.fallback_models[0]?.base_url, openaiDefault, "R3 case2b explicit base_url keeps B endpoint");
  eq(after.fallback_models[1]?.api_key, "sk-gemini-r3", "R3 case2b A key preserved");
}

// Gate 3 Round 3 P1 (identity matching): same-provider [m1, m2] where m1 is
// removed must not hand m1's key to the remaining cleared m2.
{
  const host = makeHost();
  saveHubBotConfig(host, { provider: "openai", model: "gpt-4.1-mini", api_key: "sk-primary-r3" });
  saveHubBotConfig(host, {
    fallback_models: [
      { provider: "moonshot", model: "kimi-k2", api_key: "sk-m1-r3" },
      { provider: "moonshot", model: "kimi-k2-thinking", clear_api_key: true },
    ],
  });
  const before = loadHubBotConfig(host);
  eq(before.fallback_models[0]?.api_key, "sk-m1-r3", "R3 case3 m1 key saved");
  eq(before.fallback_models[1]?.api_key, "", "R3 case3 m2 key cleared");
  const vaultBefore = JSON.parse(String(host.getSetting(HUBBOT_CONFIG_SETTING_KEY) ?? "{}")).provider_credentials ?? {};
  eq(vaultBefore["moonshot"]?.api_key, "sk-m1-r3", "R3 case3 m1 key present in vault");
  saveHubBotConfig(host, {
    fallback_models: [{ provider: "moonshot", model: "kimi-k2-thinking" }],
  });
  const after = loadHubBotConfig(host);
  eq(after.fallback_models.length, 1, "R3 case3 only m2 remains");
  eq(after.fallback_models[0]?.model, "kimi-k2-thinking", "R3 case3 m2 model kept");
  eq(after.fallback_models[0]?.api_key, "", "R3 case3 m2 does not inherit m1 key");
}

console.log("OPENAI_COMPAT_OK");
'''


ONBOARDING_STATUS_TS = r'''
import { computeHubBotOnboardingStatus } from "./hubbot_shared.ts";

function eq(actual: unknown, expected: unknown, msg: string): void {
  if (actual !== expected) throw new Error(`${msg}: ${actual} !== ${expected}`);
}
const peer = (id: string, role: string, status: "online" | "offline") =>
  ({ id, alias: id, role, status, active_tasks: 0, unanswered_count: 0 });
const input = {
  mode: "builtin_stage1",
  peers: [peer("hubbot", "peer", "online"), peer("owner", "Human", "online"), peer("off", "peer", "offline")],
  rooms: [{ id: "hubbot" }, { id: "direct:hubbot" }, { id: "direct:a" }, { id: "task:1" }, { id: "peer:a:b" }, { id: "schedule:1" }, { id: "approval:1" }, { id: "all" }],
  task_count: 0,
  push_subscription_count: 0,
};
let s = computeHubBotOnboardingStatus(input);
eq(s.next_step, "ai_brain", "first step");
eq(s.completed_count, 0, "nothing done");
eq(s.total_steps, 5, "total");
eq(s.online_external_bot_count, 0, "hubbot/human/offline excluded");
eq(s.has_first_room, false, "system rooms excluded");

input.mode = "autonomous";
eq(computeHubBotOnboardingStatus(input).next_step, "connect_bot", "after brain");
input.peers.push(peer("bot", "peer", "online"));
eq(computeHubBotOnboardingStatus(input).next_step, "first_room", "after bot");
input.rooms.push({ id: "grp:a" });
eq(computeHubBotOnboardingStatus(input).next_step, "first_task", "after room");
input.task_count = 1;
s = computeHubBotOnboardingStatus(input);
eq(s.next_step, "notifications", "after task");
eq(s.has_notifications, false, "no subscription");
input.push_subscription_count = 1;
s = computeHubBotOnboardingStatus(input);
eq(s.has_notifications, true, "subscribed");
eq(s.next_step, null, "complete");
eq(s.completed_count, 5, "all done");
console.log("ONBOARDING_OK");
'''


@unittest.skipUnless(shutil.which("bun"), "bun not installed")
class OnboardingStatusTests(unittest.TestCase):
    def test_compute_onboarding_status(self) -> None:
        proc = subprocess.run(
            ["bun", "-e", ONBOARDING_STATUS_TS], cwd=REPO_ROOT, capture_output=True, text=True, timeout=60
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn("ONBOARDING_OK", proc.stdout)


@unittest.skipUnless(shutil.which("bun"), "bun not installed")
class OpenAICompatBrokerRegressionTests(unittest.TestCase):
    """Regression tests for Issue #238: openai-compat provider + credential isolation.

    Runs against `hubbot_auth.ts` directly with bun so each TS key-scoping path
    is exercised without paying for a full broker+sidecar spawn per case.
    """

    def test_openai_compat_provider_and_credential_isolation(self) -> None:
        proc = subprocess.run(
            ["bun", "-e", OPENAI_COMPAT_TS],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn("OPENAI_COMPAT_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
