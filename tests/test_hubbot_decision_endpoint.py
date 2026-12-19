"""`POST /api/hubbot/decision/test` + `decision_*` config persistence (live Bun broker).

Covers the CEO bug report "허브봇 디시전 테스트하면 404 오류남":

1. `POST /api/hubbot/decision/test` is a real route: it never 404s and always
   answers structured JSON (`ok`, `provider`, `model`). A cloud provider
   without an API key returns HTTP 200 `{ok: false, error: "API 키가 설정되지 않았습니다.",
   key_configured: false}` — never a raw `404 not_found`.
2. `PUT /api/hubbot/config` persists `decision_*` fields
   (`decision_enabled` / `decision_provider: "google-decision"` /
   `decision_model: "gemini-decision-2"` / `decision_api_key: "test-key-123"`)
   and `GET /api/hubbot/config` exposes `decision_model` and
   `decision_api_key_configured` without ever leaking the raw key.
3. `POST /api/hubbot/decision/test` probes a local stub OpenAI-compatible
   server and returns `ok: True` with `latency_ms` — both through request
   overrides and through the stored-config fallback (client-direct
   `/hubbot/decision/test` alias included).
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
TOKEN = "test-hubbot-decision-token"

MOCK_CLI_STATUS_JSON = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
    }
)

MISSING_KEY_ERROR = "API 키가 설정되지 않았습니다."


def _free_port() -> int:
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


class StubDecisionModelServer:
    """Loopback OpenAI-compatible stand-in for the decision-model probe.

    Answers `GET /v1/models` and `POST /v1/chat/completions` with 200 so the
    broker's lightweight connectivity probe succeeds, and records every request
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
                    self._json({"choices": [{"message": {"content": "OK"}}]})
                else:
                    self._json({"error": "not_found"}, status=404)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"

    def recorded(self) -> list[dict]:
        with self.lock:
            return list(self.requests)

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class LiveBrokerHubBotDecisionEndpointTests(unittest.TestCase):
    """Live Bun broker: decision-model test route + decision_* persistence."""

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
        # The env-var key fallback must never make the missing-key assertions
        # environment dependent.
        env.pop("GEMINI_DECISION_API_KEY", None)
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

    def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        send_json: bool = True,
    ) -> tuple[int, dict, str]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None and send_json:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        elif body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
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

    def _reset_decision_config(self) -> None:
        """Clears the decision tier so tests never depend on each other."""
        status, payload, _ = self._request(
            "PUT",
            "/api/hubbot/config",
            {"decision_provider": "none", "decision_mode": "off"},
        )
        self.assertEqual(status, 200, payload)

    # --- 1) The route exists and never 404s -------------------------------

    def test_decision_test_never_returns_404(self) -> None:
        self._reset_decision_config()

        # Empty JSON body: falls back to the (unset) stored decision config.
        status, payload, _ = self._request(
            "POST", "/api/hubbot/decision/test", {}
        )
        self.assertEqual(status, 200, payload)
        self.assertIn("ok", payload)
        self.assertIn("provider", payload)
        self.assertIn("model", payload)
        self.assertFalse(payload["ok"])

        # Bodyless POST (no Content-Type) still answers structured JSON.
        status, payload, _ = self._request("POST", "/api/hubbot/decision/test", None)
        self.assertEqual(status, 200, payload)
        self.assertIn("ok", payload)
        self.assertIn("provider", payload)
        self.assertIn("model", payload)

        # Cloud provider without a key: HTTP 200 with the contract error, never 404.
        status, payload, _ = self._request(
            "POST",
            "/api/hubbot/decision/test",
            {"provider": "google-decision", "model": "gemini-decision-2"},
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["ok"], False)
        self.assertEqual(payload["error"], MISSING_KEY_ERROR)
        self.assertEqual(payload["message"], MISSING_KEY_ERROR)
        self.assertEqual(payload["provider"], "google-decision")
        self.assertEqual(payload["model"], "gemini-decision-2")
        self.assertEqual(payload["key_configured"], False)

        # The settings-sheet `decision_*` body spelling is accepted too.
        status, payload, _ = self._request(
            "POST",
            "/api/hubbot/decision/test",
            {"decision_provider": "openai-compat"},
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["provider"], "openai-compat")
        self.assertEqual(payload["ok"], False)
        self.assertEqual(payload["error"], MISSING_KEY_ERROR)

        # Client-direct alias (mobile first attempt): same route, same contract.
        status, payload, _ = self._request(
            "POST", "/hubbot/decision/test", {"provider": "google-decision", "model": "gemini-decision-2"}
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["ok"], False)
        self.assertEqual(payload["error"], MISSING_KEY_ERROR)

        # An invalid base_url degrades to a structured failure, not a 400/404.
        status, payload, _ = self._request(
            "POST",
            "/api/hubbot/decision/test",
            {"provider": "custom-openai", "base_url": "not-a-valid-url"},
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["ok"], False)
        self.assertIn("base_url", payload["error"])

    # --- 2) PUT/GET config persist the decision_* fields ------------------

    def test_put_config_persists_decision_fields(self) -> None:
        self._reset_decision_config()

        status, payload, raw = self._request(
            "PUT",
            "/api/hubbot/config",
            {
                "decision_enabled": True,
                "decision_provider": "google-decision",
                "decision_model": "gemini-decision-2",
                "decision_api_key": "test-key-123",
            },
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"), payload)
        # The save response itself must never echo the raw key.
        self.assertNotIn("test-key-123", raw)

        status, fetched, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, fetched)
        config = fetched["config"]
        self.assertEqual(config["decision_provider"], "google-decision")
        self.assertEqual(config["decision_model"], "gemini-decision-2")
        self.assertTrue(config["decision_enabled"])
        self.assertEqual(config["decision_mode"], "on")
        self.assertEqual(config["decision_api_key_configured"], True)
        self.assertEqual(config["has_decision_api_key"], True)
        self.assertIsInstance(config["decision_base_url"], str)
        # Key presence is signaled booleans + a masked hint only.
        self.assertNotIn("test-key-123", raw)
        self.assertTrue(str(config["decision_api_key_hint"]).strip())

        # Clearing the decision tier resets provider/model/key material.
        status, cleared, _ = self._request(
            "PUT", "/api/hubbot/config", {"decision_provider": "none", "decision_enabled": False}
        )
        self.assertEqual(status, 200, cleared)
        cleared_config = cleared["config"]
        self.assertEqual(cleared_config["decision_provider"], "none")
        self.assertEqual(cleared_config["decision_model"], "")
        self.assertEqual(cleared_config["decision_api_key_configured"], False)
        self.assertEqual(cleared_config["decision_enabled"], False)

    # --- 3) The probe hits a local stub server and reports latency --------

    def test_decision_test_probes_local_stub_and_returns_ok(self) -> None:
        self._reset_decision_config()
        stub = StubDecisionModelServer()
        try:
            # Explicit override body: {provider, model, base_url, api_key}.
            status, payload, _ = self._request(
                "POST",
                "/api/hubbot/decision/test",
                {
                    "provider": "openai-compat",
                    "model": "stub-model",
                    "base_url": f"{stub.base_url}/v1",
                    "api_key": "stub-key",
                },
            )
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload["ok"], True, payload)
            self.assertEqual(payload["provider"], "openai-compat")
            self.assertEqual(payload["model"], "stub-model")
            self.assertEqual(payload["status"], 200)
            self.assertIsInstance(payload["latency_ms"], int)
            self.assertGreaterEqual(payload["latency_ms"], 0)
            self.assertTrue(str(payload["message"]).strip())
            self.assertNotIn("error", payload)
            # The probe reached the stub's models list with the bearer key.
            models_calls = [r for r in stub.recorded() if r["path"] == "/v1/models"]
            self.assertTrue(models_calls, stub.recorded())
            self.assertEqual(models_calls[0]["authorization"], "Bearer stub-key")

            # Stored-config fallback: PUT the decision fields, then probe `{}`.
            status, saved, _ = self._request(
                "PUT",
                "/api/hubbot/config",
                {
                    "decision_mode": "on",
                    "decision_provider": "openai-compat",
                    "decision_model": "stub-model",
                    "decision_base_url": f"{stub.base_url}/v1",
                    "decision_api_key": "stub-key",
                },
            )
            self.assertEqual(status, 200, saved)
            status, payload, _ = self._request("POST", "/api/hubbot/decision/test", {})
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload["ok"], True, payload)
            self.assertEqual(payload["provider"], "openai-compat")
            self.assertEqual(payload["model"], "stub-model")
            self.assertIsInstance(payload["latency_ms"], int)
            self.assertGreaterEqual(payload["latency_ms"], 0)

            # Client-direct alias against the stub also succeeds.
            status, payload, _ = self._request(
                "POST",
                "/hubbot/decision/test",
                {"provider": "custom-openai", "base_url": f"{stub.base_url}/v1"},
            )
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload["ok"], True, payload)
        finally:
            stub.close()


if __name__ == "__main__":
    unittest.main()
