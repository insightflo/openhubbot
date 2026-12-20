"""OpenCode Zen free-fallback defaults (Track B broker) regression tests.

Covers the catalog, config-envelope and persistence contract for the
`opencode` provider (LLM + decision tiers) against a live Bun broker:

1. `GET /api/hubbot/config` exposes `opencode` in both `providers` and
   `decision_providers` (hub stays the SSOT for Web & Mobile) and returns the
   `opencode_defaults` free preset (`deepseek-v4.1-flash-free` +
   `jev-1.13-free` + `https://opencode.ai/auth`).
2. `PUT /api/hubbot/config` accepts `provider="opencode"` +
   `model="deepseek-v4.1-flash-free"` and `decision_provider="opencode"` +
   `decision_model="jev-1.13-free"` both with and without an API key, and
   provider aliases (`opencode-zen`, `opencode.ai`) normalize to `opencode`.
3. `POST /api/hubbot/test` and `POST /api/hubbot/decision/test` probe an
   OpenAI-compatible endpoint at `chat/completions` (Bearer only when a key is
   configured) and always answer structured HTTP 200 results, including on
   upstream failure. Probes run against a loopback stub server so no external
   network access happens.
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

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-hubbot-opencode-token"

MOCK_CLI_STATUS_JSON = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
    }
)

OPENCODE_BASE_URL = "https://opencode.ai/zen/v1"
OPENCODE_AUTH_URL = "https://opencode.ai/auth"
OPENCODE_LLM_MODEL = "deepseek-v4.1-flash-free"
OPENCODE_DECISION_MODEL = "jev-1.13-free"
OPENCODE_LLM_MODELS = [
    "deepseek-v4.1-flash-free",
    "big-pickle",
    "mimo-v2.6-flash-free",
    "nemotron-3.5-lightning-free",
]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _dead_port() -> int:
    """A loopback port that nothing listens on (instant connection refusal)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate, timeout: float = 10.0, interval: float = 0.05, description: str = "condition"):
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # noqa: BLE001 - poll loop keeps last error for the timeout message
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description} (last error: {last_error!r})")


class StubOpenCodeServer:
    """Loopback OpenAI-compatible stand-in for OpenCode Zen.

    Answers `GET /v1/models` and `POST /v1/chat/completions` with 200 so both
    the LLM and decision connectivity probes succeed, and records every request
    (path, method, Authorization header) for wire-level assertions.
    """

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: object) -> None:
                return

            def _record(self) -> None:
                entry = {
                    "method": self.command,
                    "path": self.path,
                    "authorization": self.headers.get("Authorization") or "",
                }
                with outer.lock:
                    outer.requests.append(entry)

            def _json(self, payload: dict, status: int = 200) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                self._record()
                if self.path == "/v1/models":
                    self._json({"object": "list", "data": [{"id": "stub-model", "object": "model"}]})
                else:
                    self._json({"error": "not_found"}, status=404)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                self.rfile.read(length)
                self._record()
                if self.path == "/v1/chat/completions":
                    self._json({"choices": [{"message": {"role": "assistant", "content": "OK"}}]})
                else:
                    self._json({"error": "not_found"}, status=404)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        # The /v1 suffix mirrors an OpenAI-compatible API base (join semantics:
        # probe URLs append /models and /chat/completions to this base).
        self.base_url = f"http://127.0.0.1:{port}/v1"

    def recorded(self) -> list[dict]:
        with self.lock:
            return list(self.requests)

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class OpenCodeFallbackTests(unittest.TestCase):
    """Live Bun broker: opencode catalog, free defaults, keyless persistence."""

    @classmethod
    def setUpClass(cls) -> None:
        bun = shutil.which("bun")
        if bun is None:
            raise unittest.SkipTest("bun is required for live broker tests")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name).resolve()
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(cls.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(cls.root / "peers.db"),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_INPUT_COALESCE_MS": "0",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "HUBBOT_CLI_PROBE_MOCK": MOCK_CLI_STATUS_JSON,
            }
        )
        for key in (
            "HUBBOT_PROVIDER",
            "HUBBOT_AUTH_TYPE",
            "HUBBOT_MODEL",
            "HUBBOT_BASE_URL",
            "HUBBOT_API_KEY",
        ):
            env.pop(key, None)
        cls.broker = subprocess.Popen(
            [bun, str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(cls._health_ok, timeout=10.0, description="broker health")
        except Exception:
            cls._stop_broker()
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop_broker()
        cls.tmp.cleanup()

    @classmethod
    def _stop_broker(cls) -> None:
        if getattr(cls, "broker", None) is not None and cls.broker.poll() is None:
            cls.broker.terminate()
            try:
                cls.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                cls.broker.kill()
                cls.broker.wait(timeout=2)

    @classmethod
    def _health_ok(cls) -> bool:
        try:
            with urllib.request.urlopen(f"{cls.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict, str]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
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
        return status, payload, raw

    def _reset_config(self) -> None:
        """Full reset so tests never depend on each other or on saved keys."""
        status, payload, _ = self._request("DELETE", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)

    def _reset_and_save_free_defaults(self, extra: dict | None = None) -> dict:
        self._reset_config()
        body = {
            "provider": "opencode",
            "model": OPENCODE_LLM_MODEL,
            "decision_mode": "on",
            "decision_provider": "opencode",
            "decision_model": OPENCODE_DECISION_MODEL,
        }
        if extra:
            body.update(extra)
        status, payload, _ = self._request("PUT", "/api/hubbot/config", body)
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"), payload)
        return payload

    # --- 1) GET /config exposes the opencode catalogs + free defaults -----

    def test_get_config_exposes_opencode_in_both_catalogs_and_defaults(self) -> None:
        self._reset_config()
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"), payload)

        providers = payload.get("providers") or []
        provider_ids = {entry.get("id") for entry in providers}
        self.assertIn("opencode", provider_ids)
        # Additive catalog: pre-existing providers stay exposed.
        for expected in ("openai", "zai", "ocx-proxy"):
            self.assertIn(expected, provider_ids)

        entry = next(p for p in providers if p.get("id") == "opencode")
        self.assertEqual(entry["label"], "OpenCode Zen (Free)")
        self.assertEqual(entry["default_base_url"], OPENCODE_BASE_URL)
        self.assertEqual(entry["default_model"], OPENCODE_LLM_MODEL)
        self.assertEqual(entry["models"], OPENCODE_LLM_MODELS)
        self.assertEqual(entry["signup_url"], OPENCODE_AUTH_URL)
        self.assertEqual(entry["auth_url"], OPENCODE_AUTH_URL)
        self.assertIs(entry["free_tier"], True)
        self.assertIs(entry["api_key_optional_for_free"], True)
        self.assertIs(entry["requires_api_key"], False)

        decision_providers = payload.get("decision_providers") or []
        decision_ids = {entry.get("id") for entry in decision_providers}
        self.assertIn("opencode", decision_ids)
        # Additive decision catalog: pre-existing entries stay exposed.
        for expected in ("jev-typesafe", "openai-nano", "local-ollama"):
            self.assertIn(expected, decision_ids)

        decision = next(p for p in decision_providers if p.get("id") == "opencode")
        self.assertEqual(decision["label"], "OpenCode Zen (jev-1.13-free)")
        self.assertEqual(decision["default_base_url"], OPENCODE_BASE_URL)
        self.assertEqual(decision["default_model"], OPENCODE_DECISION_MODEL)
        self.assertEqual(decision["models"], [OPENCODE_DECISION_MODEL, "jev-1.13"])
        self.assertEqual(decision["signup_url"], OPENCODE_AUTH_URL)
        self.assertIs(decision["free_tier"], True)
        self.assertIs(decision["needs_key"], False)
        self.assertIs(decision["requires_api_key"], False)

        defaults = payload.get("opencode_defaults")
        self.assertIsInstance(defaults, dict, payload)
        self.assertEqual(defaults["llm_provider"], "opencode")
        self.assertEqual(defaults["llm_model"], OPENCODE_LLM_MODEL)
        self.assertEqual(defaults["decision_provider"], "opencode")
        self.assertEqual(defaults["decision_model"], OPENCODE_DECISION_MODEL)
        self.assertEqual(defaults["base_url"], OPENCODE_BASE_URL)
        self.assertEqual(defaults["auth_url"], OPENCODE_AUTH_URL)

    # --- 2) PUT /config accepts the free defaults without an API key ------

    def test_put_config_saves_opencode_free_without_api_key(self) -> None:
        payload = self._reset_and_save_free_defaults()
        config = payload["config"]
        self.assertEqual(config["provider"], "opencode")
        self.assertEqual(config["model"], OPENCODE_LLM_MODEL)
        self.assertEqual(config["base_url"], OPENCODE_BASE_URL)
        self.assertFalse(config["has_api_key"])
        # Free tier: the default endpoint answers without credentials, so the
        # saved keyless config is already usable (no stage-1 fallback forced).
        self.assertEqual(config["mode"], "autonomous")
        self.assertTrue(config["configured"])
        self.assertEqual(config["decision_provider"], "opencode")
        self.assertEqual(config["decision_model"], OPENCODE_DECISION_MODEL)
        self.assertFalse(config["has_decision_api_key"])

        # Persisted: a fresh GET sees the same free defaults.
        status, fetched, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, fetched)
        self.assertEqual(fetched["config"]["provider"], "opencode")
        self.assertEqual(fetched["config"]["model"], OPENCODE_LLM_MODEL)
        self.assertEqual(fetched["config"]["decision_provider"], "opencode")
        self.assertEqual(fetched["config"]["decision_model"], OPENCODE_DECISION_MODEL)

    def test_put_config_saves_opencode_free_with_optional_api_key(self) -> None:
        payload = self._reset_and_save_free_defaults(
            {
                "api_key": "opencode-llm-key-123456",
                "decision_api_key": "opencode-decision-key-123456",
            }
        )
        config = payload["config"]
        self.assertEqual(config["provider"], "opencode")
        self.assertEqual(config["model"], OPENCODE_LLM_MODEL)
        self.assertTrue(config["has_api_key"])
        self.assertEqual(config["mode"], "autonomous")
        self.assertTrue(config["decision_api_key_configured"])
        # Keys are accepted but never echoed raw.
        raw = json.dumps(payload)
        self.assertNotIn("opencode-llm-key-123456", raw)
        self.assertNotIn("opencode-decision-key-123456", raw)

    def test_put_config_accepts_opencode_free_model_aliases_and_big_pickle(self) -> None:
        for model in ("big-pickle", "mimo-v2.6-flash-free", "nemotron-3.5-lightning-free"):
            with self.subTest(model=model):
                payload = self._reset_and_save_free_defaults({"model": model})
                self.assertEqual(payload["config"]["model"], model)
                self.assertFalse(payload["config"]["has_api_key"])
                self.assertEqual(payload["config"]["mode"], "autonomous")

    def test_put_config_normalizes_opencode_aliases(self) -> None:
        for alias in ("opencode-zen", "opencode.ai"):
            with self.subTest(alias=alias):
                self._reset_config()
                status, payload, _ = self._request(
                    "PUT",
                    "/api/hubbot/config",
                    {"provider": alias, "model": OPENCODE_LLM_MODEL},
                )
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload["config"]["provider"], "opencode")
                self.assertEqual(payload["config"]["base_url"], OPENCODE_BASE_URL)

    # --- 3) Connectivity probes: chat/completions, Bearer only with key ---

    def test_llm_connection_test_probes_chat_completions_with_and_without_key(self) -> None:
        stub = StubOpenCodeServer()
        try:
            # Keyless (free tier): probes chat/completions without a Bearer.
            self._reset_config()
            status, payload, _ = self._request(
                "POST",
                "/api/hubbot/test",
                {
                    "provider": "opencode",
                    "base_url": stub.base_url,
                    "model": OPENCODE_LLM_MODEL,
                },
            )
            self.assertEqual(status, 200, payload)
            self.assertTrue(payload.get("ok"), payload)
            self.assertEqual(payload["provider"], "opencode")
            self.assertEqual(payload["model"], OPENCODE_LLM_MODEL)
            self.assertEqual(len(stub.recorded()), 1)
            request = stub.recorded()[0]
            self.assertEqual(request["path"], "/v1/chat/completions")
            self.assertEqual(request["authorization"], "")

            # With a linked-account key: the same probe passes it as Bearer.
            self._reset_config()
            status, payload, _ = self._request(
                "POST",
                "/api/hubbot/test",
                {
                    "provider": "opencode",
                    "base_url": stub.base_url,
                    "model": OPENCODE_LLM_MODEL,
                    "api_key": "opencode-bearer-key-123456",
                },
            )
            self.assertEqual(status, 200, payload)
            self.assertTrue(payload.get("ok"), payload)
            request = stub.recorded()[-1]
            self.assertEqual(request["path"], "/v1/chat/completions")
            self.assertEqual(request["authorization"], "Bearer opencode-bearer-key-123456")
        finally:
            stub.close()

    def test_llm_connection_test_reports_upstream_failure_as_structured_200(self) -> None:
        self._reset_config()
        status, payload, _ = self._request(
            "POST",
            "/api/hubbot/test",
            {
                "provider": "opencode",
                "base_url": f"http://127.0.0.1:{_dead_port()}",
                "model": OPENCODE_LLM_MODEL,
            },
        )
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload.get("ok"), payload)
        self.assertEqual(payload["provider"], "opencode")
        self.assertIn("연결 실패", payload["message"])

    def test_decision_test_probes_opencode_keyless_and_with_key(self) -> None:
        stub = StubOpenCodeServer()
        try:
            # Keyless free decision tier: the probe succeeds without a key.
            self._reset_config()
            status, payload, _ = self._request(
                "POST",
                "/api/hubbot/decision/test",
                {
                    "provider": "opencode",
                    "base_url": stub.base_url,
                    "model": OPENCODE_DECISION_MODEL,
                },
            )
            self.assertEqual(status, 200, payload)
            self.assertTrue(payload.get("ok"), payload)
            self.assertEqual(payload["provider"], "opencode")
            self.assertEqual(payload["model"], OPENCODE_DECISION_MODEL)
            self.assertFalse(payload["key_configured"])
            self.assertGreaterEqual(len(stub.recorded()), 1)

            # With a key: the stored decision key rides along as Bearer.
            self._reset_config()
            status, payload, _ = self._request(
                "POST",
                "/api/hubbot/decision/test",
                {
                    "provider": "opencode",
                    "base_url": stub.base_url,
                    "model": OPENCODE_DECISION_MODEL,
                    "api_key": "opencode-decision-key-123456",
                },
            )
            self.assertEqual(status, 200, payload)
            self.assertTrue(payload.get("ok"), payload)
            request = stub.recorded()[-1]
            self.assertEqual(request["authorization"], "Bearer opencode-decision-key-123456")
        finally:
            stub.close()

    def test_decision_test_reports_upstream_failure_as_structured_200(self) -> None:
        self._reset_config()
        status, payload, _ = self._request(
            "POST",
            "/api/hubbot/decision/test",
            {
                "provider": "opencode",
                "base_url": f"http://127.0.0.1:{_dead_port()}",
                "model": OPENCODE_DECISION_MODEL,
            },
        )
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload.get("ok"), payload)
        self.assertEqual(payload["provider"], "opencode")
        self.assertEqual(payload["model"], OPENCODE_DECISION_MODEL)


if __name__ == "__main__":
    unittest.main()
