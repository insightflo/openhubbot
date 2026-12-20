"""Telegram broker module tests (comma-t2 track).

Runs a small Bun harness script against the real ``broker/telegram.ts`` module
with a local loopback fake Telegram Bot API server, so the suite makes zero
network calls. Covers:

- Secret hygiene: ``getPublicConfig`` never leaks ``bot_token``.
- ``handleTestConnection`` calls ``/bot<token>/getMe`` and returns the bot
  identity (unsaved token and saved token paths).
- ``pollOnce`` rejects unallowed chat IDs (records ``last_seen_chat_id``,
  zero inbound callbacks, polite refusal while the allowlist is empty), then
  delivers inbound text once the chat is allowlisted and advances
  ``last_update_id`` (offset moves with it).
- ``mirrorHubBotOutbound`` formats ``[[report:<id>|<title>]]`` markers into
  readable Korean lines and chunks messages over 4000 chars on newline
  boundaries into multiple ``sendMessage`` calls.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
TELEGRAM_MODULE_PATH = REPO_ROOT / "broker" / "telegram.ts"
BOT_TOKEN = "7100224488:AAF-comma-t2-loopback-token"
BOT_USERNAME = "comma_t2_hub_bot"
BOT_ID = 7001001
BOT_FIRST_NAME = "Comma T2 Bot"
SETTINGS_KEY = "hubbot_telegram_config"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class FakeTelegramApiHandler(BaseHTTPRequestHandler):
    """Loopback stand-in for api.telegram.org (Bot API POST surface only)."""

    server: "FakeTelegramApiServer"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except Exception:
            return {"_unparseable": True}
        return parsed if isinstance(parsed, dict) else {"_unparseable": True}

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        body = self._read_body()
        self.server.requests.append({"method": "POST", "path": self.path, "body": body})
        expected_prefix = f"/bot{self.server.bot_token}/"
        if not self.path.startswith(expected_prefix):
            self._send_json(
                {"ok": False, "error_code": 401, "description": "Unauthorized"},
                status=401,
            )
            return
        method = self.path[len(expected_prefix):]
        if method == "getMe":
            self._send_json(
                {
                    "ok": True,
                    "result": {
                        "id": BOT_ID,
                        "is_bot": True,
                        "username": self.server.bot_username,
                        "first_name": BOT_FIRST_NAME,
                    },
                }
            )
        elif method == "getUpdates":
            self._send_json({"ok": True, "result": self.server.pop_updates()})
        elif method == "sendMessage":
            self.server.sent_messages.append(
                {"chat_id": body.get("chat_id"), "text": body.get("text")}
            )
            self._send_json({"ok": True, "result": {"message_id": self.server.next_message_id()}})
        else:
            self._send_json(
                {"ok": False, "error_code": 404, "description": f"Not Found: {method}"},
                status=404,
            )


class FakeTelegramApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, bot_token: str, bot_username: str) -> None:
        super().__init__(("127.0.0.1", 0), FakeTelegramApiHandler)
        self.bot_token = bot_token
        self.bot_username = bot_username
        self.requests: list[dict] = []
        self.sent_messages: list[dict] = []
        self.updates_queue: list[list[dict]] = []
        self._message_id = 0
        self._lock = threading.Lock()

    def pop_updates(self) -> list[dict]:
        with self._lock:
            return self.updates_queue.pop(0) if self.updates_queue else []

    def queue_updates(self, updates: list[dict]) -> None:
        with self._lock:
            self.updates_queue.append(updates)

    def next_message_id(self) -> int:
        with self._lock:
            self._message_id += 1
            return self._message_id

    def api_requests(self, method_fragment: str) -> list[dict]:
        return [r for r in self.requests if method_fragment in r["path"]]

    def get_updates_bodies(self) -> list[dict]:
        return [r["body"] for r in self.api_requests("/getUpdates")]


def _run_bun_harness(script: str, timeout: float = 30.0) -> Any:
    bun = shutil.which("bun")
    if bun is None:
        raise unittest.SkipTest("bun is required for telegram broker tests")
    with tempfile.NamedTemporaryFile("w", suffix=".ts", encoding="utf-8", delete=True) as fh:
        fh.write(script)
        fh.flush()
        proc = subprocess.run(
            [bun, fh.name],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
            cwd=REPO_ROOT,
        )
    if proc.returncode != 0:
        raise AssertionError(f"bun harness failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}")
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    if not lines:
        raise AssertionError(f"bun harness produced no output:\n{proc.stderr}")
    return json.loads(lines[-1])


def _harness_preamble(base_url: str) -> str:
    return (
        "import { createTelegramModule } from "
        + json.dumps(TELEGRAM_MODULE_PATH.as_posix())
        + ";\n"
        + """
const settings = new Map<string, string>();
const inbound: any[] = [];
const deps = {
  getSetting: (key: string) => (settings.has(key) ? settings.get(key)! : null),
  setSetting: (key: string, value: string) => { settings.set(key, value); },
  deleteSetting: (key: string) => { settings.delete(key); },
  maskSecret: (secret: string) => (secret.length >= 10 ? secret.slice(0, 4) + "\u2022\u2022\u2022\u2022" + secret.slice(-4) : "\u2022\u2022\u2022\u2022"),
  onInboundMessage: (evt: any) => { inbound.push(evt); },
  apiBaseUrl: """
        + json.dumps(base_url)
        + """,
};
const mod = createTelegramModule(deps);
const stored = () => JSON.parse(settings.get("hubbot_telegram_config") ?? "{}");
"""
    )


class TelegramBrokerModuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeTelegramApiServer(BOT_TOKEN, BOT_USERNAME)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2.0)

    # --- Secret hygiene ------------------------------------------------------

    def test_public_config_never_leaks_bot_token(self) -> None:
        script = (
            _harness_preamble(self.base)
            + """
const put = mod.handlePutConfig({
  enabled: true,
  bot_token: """
            + json.dumps(BOT_TOKEN)
            + """,
  allowed_chat_ids: ["-100200"],
});
const pollingAfterPut = mod.isPollingActive();
mod.stop();
const disable = mod.handlePutConfig({ enabled: false });
const pollingAfterDisable = mod.isPollingActive();
const storedRaw = settings.get("hubbot_telegram_config") ?? "";
const deleted = mod.handleDeleteConfig();
const afterDelete = mod.getPublicConfig();
const out = {
  put,
  pollingAfterPut,
  disable,
  pollingAfterDisable,
  storedHasToken: storedRaw.includes("""
            + json.dumps(BOT_TOKEN)
            + """),
  deleted,
  afterDelete,
};
console.log(JSON.stringify(out));
process.exit(0);
"""
        )
        result = _run_bun_harness(script)

        put = result["put"]
        self.assertTrue(put["ok"])
        # The public view has no bot_token key and no token text anywhere.
        self.assertNotIn("bot_token", put)
        serialized_views = json.dumps([put, result["disable"], result["deleted"], result["afterDelete"]])
        self.assertNotIn(BOT_TOKEN, serialized_views)
        # Only the masked hint and the boolean flag are exposed.
        self.assertTrue(put["has_bot_token"])
        self.assertTrue(put["token_hint"])
        self.assertNotIn(BOT_TOKEN, put["token_hint"])
        self.assertNotEqual(put["token_hint"], BOT_TOKEN)
        # Secret IS persisted server-side; the view is what masks it.
        self.assertTrue(result["storedHasToken"])
        # Defaults round-trip through the public view.
        self.assertEqual(put["allowed_chat_ids"], ["-100200"])
        self.assertTrue(put["mirror_proactive"])
        self.assertTrue(put["enabled"])
        self.assertFalse(put["last_error"])
        # PUT with enabled+token restarts polling; disabling stops it.
        self.assertTrue(result["pollingAfterPut"])
        self.assertFalse(result["pollingAfterDisable"])
        self.assertFalse(result["disable"]["polling_active"])
        # DELETE stops polling and clears everything.
        self.assertTrue(result["deleted"]["ok"])
        self.assertFalse(result["afterDelete"]["has_bot_token"])
        self.assertFalse(result["afterDelete"]["enabled"])
        self.assertEqual(result["afterDelete"]["allowed_chat_ids"], [])
        self.assertFalse(result["afterDelete"]["polling_active"])
        # Nothing was ever delivered to Telegram in this scenario.
        self.assertEqual(self.server.sent_messages, [])

    def test_put_config_validates_input_types(self) -> None:
        script = (
            _harness_preamble(self.base)
            + """
const badEnabled = mod.handlePutConfig({ enabled: "yes" });
const badToken = mod.handlePutConfig({ bot_token: 12345 });
const badAllowed = mod.handlePutConfig({ allowed_chat_ids: "nope" });
const badAdd = mod.handlePutConfig({ add_allowed_chat_id: true });
const emptyAdd = mod.handlePutConfig({ add_allowed_chat_id: "  " });
const out = { badEnabled, badToken, badAllowed, badAdd, emptyAdd };
console.log(JSON.stringify(out));
process.exit(0);
"""
        )
        result = _run_bun_harness(script)
        for key in ("badEnabled", "badToken", "badAllowed", "badAdd", "emptyAdd"):
            self.assertFalse(result[key]["ok"], key)
            self.assertTrue(result[key]["error"], key)
        # Nothing should have been stored or sent for invalid payloads.
        self.assertEqual(self.server.sent_messages, [])

    # --- Connection test -----------------------------------------------------

    def test_handle_test_connection_calls_get_me(self) -> None:
        script = (
            _harness_preamble(self.base)
            + """
const unsaved = await mod.handleTestConnection({ bot_token: """
            + json.dumps(BOT_TOKEN)
            + """ });
const put = mod.handlePutConfig({ bot_token: """
            + json.dumps(BOT_TOKEN)
            + """ });
const saved = await mod.handleTestConnection({});
const pubAfterSaved = mod.getPublicConfig();
const bad = await mod.handleTestConnection({ bot_token: "123456:wrong-token" });
const deleted = mod.handleDeleteConfig();
const none = await mod.handleTestConnection({});
const out = { unsaved, saved, bad, none, put, deleted, pubAfterSaved };
console.log(JSON.stringify(out));
process.exit(0);
"""
        )
        # The saved-token variant must be tested before the stored config is
        # wiped, so seed a config first via the harness itself (done above).
        result = _run_bun_harness(script)

        self.assertTrue(result["unsaved"]["ok"])
        self.assertEqual(result["unsaved"]["bot_id"], BOT_ID)
        self.assertEqual(result["unsaved"]["bot_username"], BOT_USERNAME)
        self.assertEqual(result["unsaved"]["first_name"], BOT_FIRST_NAME)

        self.assertTrue(result["saved"]["ok"])
        self.assertEqual(result["saved"]["bot_username"], BOT_USERNAME)
        # getMe identity of the saved token is cached into the public view.
        self.assertEqual(result["pubAfterSaved"]["bot_username"], BOT_USERNAME)
        self.assertTrue(result["pubAfterSaved"]["has_bot_token"])

        self.assertFalse(result["bad"]["ok"])
        self.assertTrue(result["bad"]["error"])
        self.assertFalse(result["none"]["ok"])
        self.assertEqual(result["none"]["error"], "no_bot_token")

        # The fake API actually saw /bot<token>/getMe calls.
        get_me_paths = [r["path"] for r in self.server.api_requests("/getMe")]
        self.assertIn(f"/bot{BOT_TOKEN}/getMe", get_me_paths)
        # A wrong token hits the API and gets an Unauthorized shape back.
        wrong_token_calls = [r for r in self.server.requests if r["path"].startswith("/bot123456:wrong-token/")]
        self.assertTrue(wrong_token_calls)

    # --- Allowlist gate + offset advance -------------------------------------

    def test_poll_once_rejects_unallowed_chat_then_delivers_after_allow(self) -> None:
        update_one = {
            "update_id": 501,
            "message": {
                "message_id": 11,
                "chat": {"id": -100999, "type": "private"},
                "from": {"id": 42, "username": "kwak", "first_name": "Kwak", "last_name": "User"},
                "text": "허브봇에게 첫 인사",
            },
        }
        update_two = {
            "update_id": 502,
            "message": {
                "message_id": 12,
                "chat": {"id": -100999, "type": "private"},
                "from": {"id": 42, "username": "kwak", "first_name": "Kwak", "last_name": "User"},
                "text": "이제 허용된 채팅에서 보냅니다",
            },
        }
        self.server.queue_updates([update_one])
        self.server.queue_updates([update_two])

        script = (
            _harness_preamble(self.base)
            + """
const seed = {
  enabled: true,
  bot_token: """
            + json.dumps(BOT_TOKEN)
            + """,
  allowed_chat_ids: [],
};
settings.set("hubbot_telegram_config", JSON.stringify(seed));
const r1 = await mod.pollOnce(0);
const inboundAfterPhase1 = inbound.length;
const stored1 = stored();
const pub1 = mod.getPublicConfig();
// add_allowed_chat_id + stop in one synchronous block: the polling loop that
// PUT restarts never gets a tick before stop(), so the fake queue is untouched.
const put = mod.handlePutConfig({ add_allowed_chat_id: "-100999" });
mod.stop();
const r2 = await mod.pollOnce(0);
const stored2 = stored();
const out = { r1, r2, inbound, inboundAfterPhase1, stored1, stored2, pub1, put };
console.log(JSON.stringify(out));
process.exit(0);
"""
        )
        result = _run_bun_harness(script)

        # Phase 1: allowlist empty, chat unapproved.
        self.assertEqual(result["r1"], {"ok": True, "processed": 0})
        self.assertEqual(result["inboundAfterPhase1"], 0)
        self.assertEqual(result["stored1"]["last_update_id"], 501)
        self.assertEqual(result["pub1"]["last_seen_chat_id"], "-100999")
        self.assertEqual(result["pub1"]["last_seen_from"], "@kwak")
        self.assertTrue(result["pub1"]["last_seen_at"])
        # Polite refusal was sent to the unapproved chat, HubBot never pinged.
        self.assertEqual(len(self.server.sent_messages), 1)
        self.assertEqual(str(self.server.sent_messages[0]["chat_id"]), "-100999")
        self.assertIn("HubBot", self.server.sent_messages[0]["text"])

        # Phase 2: chat allowlisted, message delivered.
        self.assertTrue(result["r2"]["ok"])
        self.assertEqual(result["r2"]["processed"], 1)
        self.assertEqual(len(result["inbound"]), 1)
        event = result["inbound"][0]
        self.assertEqual(event["chatId"], "-100999")
        self.assertEqual(event["userId"], "42")
        self.assertEqual(event["username"], "kwak")
        self.assertEqual(event["displayName"], "Kwak User")
        self.assertEqual(event["text"], "이제 허용된 채팅에서 보냅니다")
        self.assertEqual(event["messageId"], 12)
        self.assertEqual(result["stored2"]["last_update_id"], 502)
        self.assertEqual(result["put"]["allowed_chat_ids"], ["-100999"])

        # Offset advanced between the two getUpdates calls (1 then 502), and
        # the loop long-poll shape is exactly what the spec requires.
        updates_bodies = self.server.get_updates_bodies()
        self.assertEqual(len(updates_bodies), 2)
        self.assertEqual(updates_bodies[0]["offset"], 1)
        self.assertEqual(updates_bodies[1]["offset"], 502)
        for body in updates_bodies:
            self.assertEqual(body["allowed_updates"], ["message"])
            self.assertIsInstance(body["timeout"], int)

    # --- Outbound mirror: formatting + chunking ------------------------------

    def test_mirror_formats_report_markers_and_chunks_long_text(self) -> None:
        script = (
            _harness_preamble(self.base)
            + """
const noopBeforeConfig = await mod.mirrorHubBotOutbound("미러 비활성 상태에서는 전송되지 않아야 합니다");
const put = mod.handlePutConfig({
  enabled: true,
  bot_token: """
            + json.dumps(BOT_TOKEN)
            + """,
  allowed_chat_ids: ["-100888", "-100777"],
});
const pollingAfterPut = mod.isPollingActive();
mod.stop();
const markerText = "[[report:7|주간 분석]]\\n지난 주 HubBot 업무 요약입니다.";
const mirrored = await mod.mirrorHubBotOutbound(markerText);
const longText = Array.from({ length: 60 }, (_, i) => "line-" + String(i).padStart(3, "0") + " " + "x".repeat(70)).join("\\n");
const mirroredLong = await mod.mirrorHubBotOutbound(longText);
const preferred = await mod.mirrorHubBotOutbound("선호 채팅으로 보낸 짧은 메시지", "-100777");
const notAllowedPreferred = await mod.mirrorHubBotOutbound("허용되지 않은 선호 채팅은 전체 허용 목록으로", "555000");
const out = { noopBeforeConfig, put, pollingAfterPut, mirrored, mirroredLong, preferred, notAllowedPreferred, longText };
console.log(JSON.stringify(out));
process.exit(0);
"""
        )
        result = _run_bun_harness(script)

        # No config yet: mirror is a no-op.
        self.assertTrue(result["noopBeforeConfig"]["ok"])
        self.assertTrue(result["noopBeforeConfig"]["skipped"])
        self.assertEqual(result["noopBeforeConfig"]["sent"], 0)

        self.assertTrue(result["put"]["ok"])
        self.assertEqual(result["put"]["allowed_chat_ids"], ["-100888", "-100777"])
        self.assertTrue(result["pollingAfterPut"])

        # Report markers are rewritten; both allowlisted chats receive it.
        self.assertTrue(result["mirrored"]["ok"])
        self.assertFalse(result["mirrored"]["skipped"])
        self.assertEqual(result["mirrored"]["sent"], 2)
        marker_sends = self.server.sent_messages[0:2]
        expected_marker_text = "[보고서 #7] 주간 분석\n지난 주 HubBot 업무 요약입니다."
        self.assertEqual({str(m["chat_id"]) for m in marker_sends}, {"-100888", "-100777"})
        for send in marker_sends:
            self.assertEqual(send["text"], expected_marker_text)
            self.assertNotIn("[[report:", send["text"])

        # Long text is chunked per chat on newline boundaries (2 chunks here).
        self.assertTrue(result["mirroredLong"]["ok"])
        self.assertEqual(result["mirroredLong"]["sent"], 4)
        long_sends = self.server.sent_messages[2:6]
        for send in long_sends:
            self.assertLessEqual(len(send["text"]), 4000)
            self.assertGreater(len(send["text"]), 0)
        self.assertEqual(long_sends[0]["text"], long_sends[2]["text"])
        self.assertEqual(long_sends[1]["text"], long_sends[3]["text"])
        self.assertEqual(
            "\n".join([long_sends[0]["text"], long_sends[1]["text"]]),
            result["longText"],
        )

        # Preferred chat in the allowlist gets a single targeted send.
        self.assertTrue(result["preferred"]["ok"])
        self.assertEqual(result["preferred"]["sent"], 1)
        preferred_send = self.server.sent_messages[6]
        self.assertEqual(str(preferred_send["chat_id"]), "-100777")
        self.assertEqual(preferred_send["text"], "선호 채팅으로 보낸 짧은 메시지")

        # A preferred chat outside the allowlist falls back to all allowed.
        self.assertTrue(result["notAllowedPreferred"]["ok"])
        self.assertEqual(result["notAllowedPreferred"]["sent"], 2)
        fallback_sends = self.server.sent_messages[7:9]
        self.assertEqual(
            {str(m["chat_id"]) for m in fallback_sends},
            {"-100888", "-100777"},
        )

        self.assertEqual(len(self.server.sent_messages), 9)


class LiveBrokerTelegramRouteTests(unittest.TestCase):
    """Live-broker wiring tests for /api/hubbot/telegram/* (brief spec 2).

    Boots the real broker.remote-hub.ts subprocess against a temporary SQLite
    hub, with CLAUDE_PEERS_TELEGRAM_API_BASE_URL pointed at the loopback fake
    Telegram API, then verifies:

    - Unauthenticated GET /api/hubbot/telegram/config (and the client-direct
      /hubbot/telegram/config alias) answer 401.
    - Authenticated GET -> PUT -> POST test -> GET -> DELETE flow works
      end-to-end, the token is never echoed back, and POST test really hits
      /bot<token>/getMe on the fake API.
    """

    TOKEN = "live-wire-telegram-broker-token"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.fake = FakeTelegramApiServer(BOT_TOKEN, BOT_USERNAME)
        self.fake_thread = threading.Thread(target=self.fake.serve_forever, daemon=True)
        self.fake_thread.start()
        self.fake_base = f"http://127.0.0.1:{self.fake.server_address[1]}"
        self.env = os.environ.copy()
        self.env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": self.TOKEN,
                "CLAUDE_PEERS_TELEGRAM_API_BASE_URL": self.fake_base,
                "CLAUDE_PEERS_TELEGRAM_DISABLE_BOOT_POLL": "1",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "HUBBOT_CLI_PROBE_MOCK": json.dumps(
                    {
                        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
                        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
                        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
                    }
                ),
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
        self.broker = subprocess.Popen(
            ["bun", str(REPO_ROOT / "broker.remote-hub.ts")],
            cwd=REPO_ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            self._wait_for_health()
        except Exception:
            self._stop_broker()
            raise

    def tearDown(self) -> None:
        self._stop_broker()
        self.fake.shutdown()
        self.fake.server_close()
        self.fake_thread.join(timeout=2.0)
        self.tmp.cleanup()

    def _stop_broker(self) -> None:
        if getattr(self, "broker", None) is not None and self.broker.poll() is None:
            self.broker.terminate()
            try:
                self.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait(timeout=2)

    def _wait_for_health(self, timeout: float = 15.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                pass
            time.sleep(0.05)
        raise AssertionError("timed out waiting for broker health")

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = "default",
    ) -> tuple[int, dict[str, Any]]:
        effective_token = self.TOKEN if token == "default" else token
        headers: dict[str, str] = {}
        if effective_token is not None:
            headers["Authorization"] = f"Bearer {effective_token}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                status = resp.status
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return status, payload

    def test_unauthenticated_requests_answer_401(self) -> None:
        for path in ("/api/hubbot/telegram/config", "/hubbot/telegram/config"):
            with self.subTest(path=path):
                status, payload = self._request("GET", path, token=None)
                self.assertEqual(status, 401)
                self.assertEqual(payload.get("error"), "unauthorized")
        # No auth header at all, not just a wrong token.
        status, _ = self._request("PUT", "/api/hubbot/telegram/config", body={}, token=None)
        self.assertEqual(status, 401)
        status, _ = self._request("POST", "/api/hubbot/telegram/test", body={}, token=None)
        self.assertEqual(status, 401)

    def test_authenticated_config_lifecycle_end_to_end(self) -> None:
        # GET before any config: structured empty state, no token fields.
        status, initial = self._request("GET", "/api/hubbot/telegram/config")
        self.assertEqual(status, 200)
        self.assertTrue(initial["ok"])
        self.assertFalse(initial["has_bot_token"])
        self.assertEqual(initial["allowed_chat_ids"], [])
        self.assertNotIn("bot_token", initial)

        # PUT stores the token + allowlist; only the masked hint comes back.
        status, put = self._request(
            "PUT",
            "/api/hubbot/telegram/config",
            body={
                "enabled": True,
                "bot_token": BOT_TOKEN,
                "allowed_chat_ids": ["-100200"],
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(put["ok"])
        self.assertTrue(put["has_bot_token"])
        self.assertTrue(put["token_hint"])
        self.assertNotEqual(put["token_hint"], BOT_TOKEN)
        self.assertEqual(put["allowed_chat_ids"], ["-100200"])
        self.assertTrue(put["enabled"])
        self.assertNotIn("bot_token", put)
        self.assertNotIn(BOT_TOKEN, json.dumps(put))

        # POST test probes the saved token against the loopback fake getMe.
        status, test = self._request("POST", "/api/hubbot/telegram/test", body={})
        self.assertEqual(status, 200)
        self.assertTrue(test["ok"])
        self.assertEqual(test["bot_id"], BOT_ID)
        self.assertEqual(test["bot_username"], BOT_USERNAME)
        self.assertEqual(test["first_name"], BOT_FIRST_NAME)
        get_me_paths = [r["path"] for r in self.fake.api_requests("/getMe")]
        self.assertIn(f"/bot{BOT_TOKEN}/getMe", get_me_paths)

        # GET again: the getMe identity is cached into the public view.
        status, after = self._request("GET", "/api/hubbot/telegram/config")
        self.assertEqual(status, 200)
        self.assertTrue(after["ok"])
        self.assertTrue(after["has_bot_token"])
        self.assertEqual(after["bot_username"], BOT_USERNAME)
        self.assertNotIn(BOT_TOKEN, json.dumps(after))

        # The client-direct alias answers the same route (mobile/web surface).
        status, alias = self._request("GET", "/hubbot/telegram/config")
        self.assertEqual(status, 200)
        self.assertTrue(alias["ok"])
        self.assertTrue(alias["has_bot_token"])

        # DELETE clears the stored token and allowlist again.
        status, deleted = self._request("DELETE", "/api/hubbot/telegram/config")
        self.assertEqual(status, 200)
        self.assertTrue(deleted["ok"])
        self.assertFalse(deleted["has_bot_token"])
        self.assertEqual(deleted["allowed_chat_ids"], [])

        # Nothing but getMe ever hit the fake Telegram API in this scenario
        # (no updates were queued and no chat message was ever sent).
        self.assertEqual(self.fake.sent_messages, [])


if __name__ == "__main__":
    unittest.main()
