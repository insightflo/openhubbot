"""HubBot Track A (Broker & Auth) tests: credential modes, credential-only vault
endpoints, and the hardened provider model discovery endpoint.

Run live against a real Bun broker subprocess plus local mock HTTP servers.
"""

from __future__ import annotations

import json
import os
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-hubbot-models-token"

CLI_PROBE_MOCK = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "mock"},
        "claude": {"installed": False, "logged_in": False, "detail": "mock"},
        "grok": {"installed": False, "logged_in": False, "detail": "mock"},
    }
)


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
        except Exception as exc:  # noqa: BLE001
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description} (last error: {last_error!r})")


class MockModelsServer:
    """Tiny HTTP mock for provider /models endpoints and redirects."""

    def __init__(self, handler_fn, status: int = 200) -> None:
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        self.handler_fn = handler_fn
        self.status = status
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                with outer.lock:
                    outer.requests.append(
                        {
                            "path": parsed.path,
                            "query": parsed.query,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                        }
                    )
                    status, body, headers = outer.handler_fn(self.path, self.headers)
                encoded = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
                self.send_response(status)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                if "Content-Length" not in (headers or {}):
                    self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class LiveBrokerTestCase(unittest.TestCase):
    allow_private_models = True
    extra_env: dict[str, str] = {}

    @classmethod
    def setUpClass(cls) -> None:
        bun = shutil.which("bun")
        if bun is None:
            raise unittest.SkipTest("bun is required for live broker tests")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name).resolve()
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls._start_broker()

    @classmethod
    def _start_broker(cls) -> None:
        bun = shutil.which("bun")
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
                "HUBBOT_CLI_PROBE_MOCK": CLI_PROBE_MOCK,
            }
        )
        for name in (
            "HUBBOT_PROVIDER",
            "HUBBOT_MODEL",
            "HUBBOT_BASE_URL",
            "HUBBOT_API_KEY",
            "HUBBOT_REASONING_EFFORT",
            "HUBBOT_STALL_THRESHOLD_MINUTES",
            "HUBBOT_TIMEZONE",
        ):
            env.pop(name, None)
        env.update(getattr(cls, "extra_env", {}) or {})
        if cls.allow_private_models:
            env["CLAUDE_PEERS_ALLOW_PRIVATE_HUBBOT_MODELS"] = "1"
        else:
            env.pop("CLAUDE_PEERS_ALLOW_PRIVATE_HUBBOT_MODELS", None)
        cls.broker = subprocess.Popen(
            [bun, str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(cls._health_ok, timeout=10.0, description="broker health")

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

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop_broker()
        cls.tmp.cleanup()

    def setUp(self) -> None:
        status, payload, _ = self._request("DELETE", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.servers: list[MockModelsServer] = []

    def tearDown(self) -> None:
        for server in self.servers:
            server.close()

    def _mock(self, handler_fn, status: int = 200) -> MockModelsServer:
        server = MockModelsServer(handler_fn, status=status)
        self.servers.append(server)
        return server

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

    def _put_config(self, body: dict) -> dict:
        status, payload, raw = self._request("PUT", "/api/hubbot/config", body)
        self.assertEqual(status, 200, f"{raw}: {payload}")
        return payload

    def _sqlite(self, sql: str, params: tuple = ()) -> None:
        conn = sqlite3.connect(str(self.root / "peers.db"))
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def _provider(self, payload: dict, provider_id: str) -> dict:
        return next(item for item in payload["providers"] if item["id"] == provider_id)

    def _raw_hubbot_config(self) -> tuple[str, dict]:
        conn = sqlite3.connect(str(self.root / "peers.db"))
        try:
            row = conn.execute(
                "SELECT value FROM hub_settings WHERE key = 'hubbot_config'"
            ).fetchone()
        finally:
            conn.close()
        raw = row[0] if row else ""
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {}
        return raw, parsed


class CredentialEndpointTests(LiveBrokerTestCase):
    def test_put_credential_saves_vault_without_changing_primary_or_requiring_model(self) -> None:
        self._put_config({"provider": "openai", "model": "gpt-4.1-mini", "api_key": "sk-primary-old-1111"})
        status, payload, raw = self._request(
            "PUT",
            "/api/hubbot/providers/openai-compat/credential",
            {"api_key": "sk-compat-secret-2222", "base_url": "https://compat.example.com/v1"},
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertNotIn("sk-compat-secret-2222", raw)
        config = payload["config"]
        self.assertEqual(config["provider"], "openai")
        self.assertEqual(config["model"], "gpt-4.1-mini")
        self.assertTrue(config["has_api_key"])
        providers = {p["id"]: p for p in payload["providers"]}
        self.assertTrue(providers["openai-compat"]["connected"])
        self.assertEqual(providers["openai-compat"]["saved_base_url"], "https://compat.example.com/v1")
        # Unknown provider is a loud 400.
        status, unknown, _ = self._request(
            "PUT", "/api/hubbot/providers/unknown-provider/credential", {"api_key": "sk-x-12345678"}
        )
        self.assertEqual(status, 400, unknown)

    def test_rotation_updates_primary_survives_unrelated_saves_and_propagates_to_slots(self) -> None:
        old = "sk-openai-old-key-1111"
        new = "sk-openai-new-key-9999"
        distinct = "sk-anthropic-distinct-7777"
        self._put_config(
            {
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "api_key": old,
                "frontier_provider": "openai",
                "frontier_model": "gpt-4.1",
                "frontier_base_url": "https://api.openai.com/v1",
                "frontier_api_key": old,
                "fallback_provider": "openai",
                "fallback_model": "gpt-4.1-mini",
                "fallback_base_url": "https://api.openai.com/v1",
                "fallback_api_key": old,
                "decision_provider": "openai-nano",
                "decision_model": "gpt-5-nano",
                "decision_base_url": "https://api.openai.com/v1",
                "decision_api_key": old,
                "fallback_models": [
                    {
                        "provider": "openai",
                        "model": "gpt-4.1-mini",
                        "base_url": "https://api.openai.com/v1",
                        "api_key": old,
                    },
                    {
                        "provider": "anthropic",
                        "model": "claude-sonnet-4-5",
                        "base_url": "https://api.anthropic.com",
                        "api_key": distinct,
                    },
                ],
            }
        )
        status, payload, raw = self._request(
            "PUT", "/api/hubbot/providers/openai/credential", {"api_key": new}
        )
        self.assertEqual(status, 200, payload)
        self.assertNotIn(new, raw)
        config = payload["config"]
        self.assertTrue(config["has_api_key"])
        self.assertTrue(config["api_key_hint"].endswith(new[-4:]))
        self.assertEqual(config["frontier_credential_mode"], "inherit")
        self.assertTrue(config["has_frontier_api_key"])
        self.assertTrue(config["frontier_api_key_hint"].endswith(new[-4:]))
        self.assertEqual(config["fallback_credential_mode"], "inherit")
        self.assertTrue(config["has_fallback_api_key"])
        self.assertEqual(config["decision_credential_mode"], "inherit")
        self.assertTrue(config["has_decision_api_key"])
        self.assertTrue(config["decision_api_key_hint"].endswith(new[-4:]))
        chain = {entry["provider"]: entry for entry in config["fallback_models"]}
        self.assertEqual(chain["openai"]["credential_mode"], "inherit")
        self.assertTrue(chain["openai"]["has_api_key"])
        # A distinct own key is never clobbered by the vault rotation.
        self.assertEqual(chain["anthropic"]["credential_mode"], "own")
        self.assertTrue(chain["anthropic"]["api_key_hint"].endswith(distinct[-4:]))

        # Unrelated save must not revert the primary to the old vault key.
        self._put_config({"auto_welcome": False})
        status, fetched, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, fetched)
        self.assertTrue(fetched["config"]["api_key_hint"].endswith(new[-4:]))
        self.assertNotIn(old, raw)
        self.assertNotIn(new, raw)

        # Deleting the vault credential propagates none to stale slots but keeps own keys.
        status, deleted, raw = self._request("DELETE", "/api/hubbot/providers/openai/credential")
        self.assertEqual(status, 200, deleted)
        config = deleted["config"]
        self.assertFalse(config["has_api_key"])
        self.assertEqual(config["frontier_credential_mode"], "none")
        self.assertFalse(config["has_frontier_api_key"])
        self.assertEqual(config["fallback_credential_mode"], "none")
        self.assertEqual(config["decision_credential_mode"], "none")
        chain = {entry["provider"]: entry for entry in config["fallback_models"]}
        self.assertEqual(chain["openai"]["credential_mode"], "none")
        self.assertFalse(chain["openai"]["has_api_key"])
        self.assertEqual(chain["anthropic"]["credential_mode"], "own")
        self.assertTrue(chain["anthropic"]["has_api_key"])
        self.assertNotIn(new, raw)
        self.assertNotIn(distinct, raw)

    def test_delete_works_for_inactive_provider(self) -> None:
        self._put_config({"provider": "openai", "model": "gpt-4.1-mini", "api_key": "sk-primary-key-1234"})
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/providers/anthropic/credential", {"api_key": "sk-ant-inactive-5555"}
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(self._provider(payload, "anthropic")["connected"])
        status, deleted, raw = self._request("DELETE", "/api/hubbot/providers/anthropic/credential")
        self.assertEqual(status, 200, deleted)
        self.assertNotIn("sk-ant-inactive-5555", raw)
        providers = {p["id"]: p for p in deleted["providers"]}
        self.assertFalse(providers["anthropic"]["connected"])
        self.assertEqual(deleted["config"]["provider"], "openai")

    def test_base_url_and_key_change_updates_primary_and_inherit_frontier_slot(self) -> None:
        old_base = "https://compat-a.example.com/v1"
        new_base = "https://compat-b.example.com/v1"
        old_key = "sk-compat-old-key-1111"
        new_key = "sk-compat-new-key-9999"
        self._put_config(
            {
                "provider": "openai-compat",
                "auth_type": "api_key",
                "model": "compat-model-a",
                "base_url": old_base,
                "api_key": old_key,
                "frontier_provider": "openai-compat",
                "frontier_model": "compat-model-a",
                "frontier_base_url": old_base,
                "frontier_credential_mode": "inherit",
            }
        )
        status, before, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, before)
        self.assertEqual(before["config"]["base_url"], old_base)
        self.assertTrue(before["config"]["api_key_hint"].endswith(old_key[-4:]))
        self.assertEqual(before["config"]["frontier_base_url"], old_base)
        self.assertEqual(before["config"]["frontier_credential_mode"], "inherit")
        self.assertTrue(before["config"]["frontier_api_key_hint"].endswith(old_key[-4:]))

        status, payload, raw = self._request(
            "PUT",
            "/api/hubbot/providers/openai-compat/credential",
            {"base_url": new_base, "api_key": new_key},
        )
        self.assertEqual(status, 200, raw)
        self.assertNotIn(new_key, raw)
        config = payload["config"]
        self.assertEqual(config["provider"], "openai-compat")
        self.assertEqual(config["base_url"], new_base)
        self.assertTrue(config["has_api_key"])
        self.assertTrue(config["api_key_hint"].endswith(new_key[-4:]))
        self.assertEqual(config["frontier_provider"], "openai-compat")
        self.assertEqual(config["frontier_base_url"], new_base)
        self.assertEqual(config["frontier_credential_mode"], "inherit")
        self.assertTrue(config["has_frontier_api_key"])
        self.assertTrue(config["frontier_api_key_hint"].endswith(new_key[-4:]))

        # A later "apply as primary" config save must keep the new endpoint/key
        # instead of reverting the vault to the old key.
        self._put_config(
            {
                "provider": "openai-compat",
                "auth_type": "api_key",
                "model": "compat-model-a",
                "base_url": new_base,
            }
        )
        status, after, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, after)
        cfg = after["config"]
        self.assertEqual(cfg["base_url"], new_base)
        self.assertTrue(cfg["has_api_key"])
        self.assertTrue(cfg["api_key_hint"].endswith(new_key[-4:]))
        self.assertFalse(cfg["api_key_hint"].endswith(old_key[-4:]))
        self.assertEqual(cfg["frontier_base_url"], new_base)
        self.assertEqual(cfg["frontier_credential_mode"], "inherit")
        self.assertTrue(cfg["has_frontier_api_key"])
        self.assertTrue(cfg["frontier_api_key_hint"].endswith(new_key[-4:]))
        _, stored = self._raw_hubbot_config()
        self.assertEqual(stored.get("api_key"), new_key)
        self.assertEqual(
            (stored.get("provider_credentials") or {}).get("openai-compat", {}).get("api_key"),
            new_key,
        )

    def test_compat_base_url_change_requires_explicit_api_key(self) -> None:
        status, payload, _ = self._request(
            "PUT",
            "/api/hubbot/providers/openai-compat/credential",
            {"api_key": "sk-compat-1111", "base_url": "https://compat-a.example.com/v1"},
        )
        self.assertEqual(status, 200, payload)
        status, rejected, _ = self._request(
            "PUT",
            "/api/hubbot/providers/openai-compat/credential",
            {"base_url": "https://compat-b.example.com/v1"},
        )
        self.assertEqual(status, 400, rejected)
        self.assertEqual(rejected.get("error"), "api_key_required_for_base_url_change")
        # Unchanged base_url with omitted api_key preserves the existing vault key.
        status, preserved, _ = self._request(
            "PUT",
            "/api/hubbot/providers/openai-compat/credential",
            {"base_url": "https://compat-a.example.com/v1"},
        )
        self.assertEqual(status, 200, preserved)
        self.assertTrue(self._provider(preserved, "openai-compat")["connected"])


class CredentialModeTests(LiveBrokerTestCase):
    def test_cleared_key_stays_empty_after_restart_and_unrelated_saves(self) -> None:
        self._put_config(
            {
                "frontier_provider": "openai",
                "frontier_model": "gpt-4.1",
                "frontier_base_url": "https://api.openai.com/v1",
                "frontier_api_key": "sk-frontier-cleared-1234",
            }
        )
        self._put_config(
            {
                "fallback_provider": "openai",
                "fallback_model": "gpt-4.1-mini",
                "fallback_base_url": "https://api.openai.com/v1",
                "fallback_api_key": "sk-fallback-cleared-1234",
            }
        )
        self._put_config({"clear_frontier_api_key": True, "clear_fallback_api_key": True})
        # Restart the broker against the same DB.
        type(self)._stop_broker()
        type(self)._start_broker()
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["frontier_credential_mode"], "none")
        self.assertFalse(payload["config"]["has_frontier_api_key"])
        self.assertEqual(payload["config"]["fallback_credential_mode"], "none")
        self.assertFalse(payload["config"]["has_fallback_api_key"])
        # Unrelated save keeps the explicit none mode and never resurrects vault keys.
        self._put_config({"frontier_model": "gpt-4.2", "auto_welcome": False})
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["frontier_credential_mode"], "none")
        self.assertFalse(payload["config"]["has_frontier_api_key"])
        self.assertEqual(payload["config"]["fallback_credential_mode"], "none")
        self.assertFalse(payload["config"]["has_fallback_api_key"])

    def test_none_slot_does_not_inherit_vault_key_on_models_tab_save(self) -> None:
        self._put_config({"provider": "openai", "model": "gpt-4.1-mini", "api_key": "sk-primary-vault-1234"})
        self._put_config(
            {
                "frontier_provider": "openai",
                "frontier_model": "gpt-4.1",
                "frontier_base_url": "https://api.openai.com/v1",
                "frontier_credential_mode": "none",
            }
        )
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(payload["config"]["frontier_credential_mode"], "none")
        self.assertFalse(payload["config"]["has_frontier_api_key"])
        # Models-tab style save omits credential_mode.
        self._put_config({"frontier_model": "gpt-4.1-mini"})
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(payload["config"]["frontier_credential_mode"], "none")
        self.assertFalse(payload["config"]["has_frontier_api_key"])

    def test_gemini_decision_inherits_vault_key_and_custom_url_is_preserved(self) -> None:
        gemini_key = "AIza-gemini-decision-1234"
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/providers/gemini/credential", {"api_key": gemini_key}
        )
        self.assertEqual(status, 200, payload)
        self._put_config(
            {
                "decision_provider": "google-flash-lite",
                "decision_model": "gemini-2.5-flash-lite",
                "decision_credential_mode": "inherit",
            }
        )
        status, payload, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["decision_credential_mode"], "inherit")
        self.assertTrue(config["has_decision_api_key"])
        self.assertTrue(config["decision_api_key_hint"].endswith(gemini_key[-4:]))
        self.assertNotIn(gemini_key, raw)

        # Explicit custom decision URL is preserved and does not receive an
        # endpoint-mismatched gemini vault key.
        self._put_config(
            {
                "decision_provider": "google-flash-lite",
                "decision_model": "gemini-2.5-flash-lite",
                "decision_base_url": "https://decision.example.com/v1beta/openai",
                "decision_credential_mode": "inherit",
            }
        )
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(payload["config"]["decision_base_url"], "https://decision.example.com/v1beta/openai")
        self.assertFalse(payload["config"]["has_decision_api_key"])

        # Unmapped decision providers never inherit from the vault.
        self._request("PUT", "/api/hubbot/providers/openrouter/credential", {"api_key": "sk-openrouter-1234"})
        self._put_config(
            {
                "decision_provider": "jev-openrouter",
                "decision_model": "typesafe/jev-1.14",
                "decision_base_url": "https://openrouter.ai/api/alpha/decisions",
                "decision_credential_mode": "inherit",
            }
        )
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertFalse(payload["config"]["has_decision_api_key"])


class EnvOnlyConfigTests(LiveBrokerTestCase):
    extra_env = {
        "HUBBOT_PROVIDER": "openai",
        "HUBBOT_MODEL": "gpt-4o-mini",
        "HUBBOT_API_KEY": "sk-env-only-1234567890",
    }

    def test_unrelated_save_preserves_env_provider_model_key_without_persisting_env_key(self) -> None:
        status, before, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, before)
        self.assertEqual(before["config"]["provider"], "openai")
        self.assertEqual(before["config"]["model"], "gpt-4o-mini")
        self.assertTrue(before["config"]["has_api_key"])

        self._put_config({"auto_welcome": False})

        status, after, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, after)
        cfg = after["config"]
        self.assertEqual(cfg["provider"], "openai")
        self.assertEqual(cfg["model"], "gpt-4o-mini")
        self.assertTrue(cfg["has_api_key"])
        self.assertTrue(cfg["api_key_hint"].endswith("7890"))
        self.assertFalse(cfg["auto_welcome"])

        raw_db, stored = self._raw_hubbot_config()
        self.assertNotIn("sk-env-only-1234567890", raw_db)
        self.assertNotEqual(stored.get("provider"), "none")
        self.assertNotIn("provider", stored)
        self.assertNotIn("model", stored)
        self.assertNotIn("api_key", stored)
        creds = stored.get("provider_credentials") or {}
        for entry in creds.values():
            if isinstance(entry, dict):
                self.assertNotIn("api_key", entry)


class EnvOnlyEffectiveDefaultsTests(LiveBrokerTestCase):
    extra_env = {
        "HUBBOT_PROVIDER": "openai",
        "HUBBOT_MODEL": "gpt-5-mini",
        "HUBBOT_API_KEY": "sk-env-secret",
        "HUBBOT_REASONING_EFFORT": "high",
        "HUBBOT_STALL_THRESHOLD_MINUTES": "30",
        "HUBBOT_TIMEZONE": "Asia/Seoul",
    }

    def test_unrelated_save_preserves_env_effective_defaults_without_persisting_them(self) -> None:
        status, before, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, before)
        self.assertEqual(before["config"]["reasoning_effort"], "high")
        self.assertEqual(before["config"]["stall_threshold_minutes"], 30)
        self.assertEqual(before["config"]["user_timezone"], "Asia/Seoul")

        payload = self._put_config({"auto_welcome": False})
        self.assertFalse(payload["config"]["auto_welcome"])

        status, after, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, after)
        for cfg in (payload["config"], after["config"]):
            self.assertEqual(cfg["provider"], "openai")
            self.assertEqual(cfg["model"], "gpt-5-mini")
            self.assertEqual(cfg["reasoning_effort"], "high")
            self.assertEqual(cfg["stall_threshold_minutes"], 30)
            self.assertEqual(cfg["user_timezone"], "Asia/Seoul")
            self.assertFalse(cfg["auto_welcome"])

        raw_db, stored = self._raw_hubbot_config()
        self.assertNotIn("sk-env-secret", raw_db)
        for key in (
            "reasoning_effort",
            "stall_threshold_minutes",
            "user_timezone",
            "provider",
            "model",
            "api_key",
        ):
            self.assertNotIn(key, stored)

        # Explicit knobs do persist and override the env defaults.
        payload = self._put_config({"reasoning_effort": "low", "stall_threshold_minutes": 45})
        self.assertEqual(payload["config"]["reasoning_effort"], "low")
        self.assertEqual(payload["config"]["stall_threshold_minutes"], 45)
        status, after_override, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, after_override)
        self.assertEqual(after_override["config"]["reasoning_effort"], "low")
        self.assertEqual(after_override["config"]["stall_threshold_minutes"], 45)
        _, stored = self._raw_hubbot_config()
        self.assertEqual(stored.get("reasoning_effort"), "low")
        self.assertEqual(stored.get("stall_threshold_minutes"), 45)
        self.assertNotIn("user_timezone", stored)
        self.assertNotIn("provider", stored)
        self.assertNotIn("model", stored)
        self.assertNotIn("api_key", stored)

    def test_user_timezone_override_and_explicit_clear_persist(self) -> None:
        self._put_config({"user_timezone": "UTC"})
        _, stored = self._raw_hubbot_config()
        self.assertEqual(stored.get("user_timezone"), "UTC")
        status, after, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, after)
        self.assertEqual(after["config"]["user_timezone"], "UTC")

        self._put_config({"user_timezone": ""})
        _, stored = self._raw_hubbot_config()
        self.assertIn("user_timezone", stored)
        self.assertEqual(stored.get("user_timezone"), "")


class ModelsEndpointTests(LiveBrokerTestCase):
    def test_live_openai_anthropic_gemini_and_ollama_models(self) -> None:
        openai = self._mock(lambda path, headers: (200, {"data": [{"id": "live-gpt-a"}]}, {}))
        anthropic = self._mock(lambda path, headers: (200, {"data": [{"id": "claude-live-a"}]}, {}))
        gemini = self._mock(
            lambda path, headers: (
                200,
                {
                    "models": [
                        {"name": "models/gemini-live-a", "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/gemini-embed", "supportedGenerationMethods": ["embedContent"]},
                    ]
                },
                {},
            )
        )
        ollama = self._mock(lambda path, headers: (200, {"models": [{"name": "llama-live-a"}]}, {}))

        self._request(
            "PUT",
            "/api/hubbot/providers/openai/credential",
            {"api_key": "sk-openai-live-1234", "base_url": f"{openai.base_url}/v1"},
        )
        status, result, raw = self._request("GET", "/api/hubbot/models?provider=openai")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["source"], "live")
        self.assertIn("live-gpt-a", [m["id"] for m in result["models"]])
        self.assertEqual(openai.requests[-1]["path"], "/v1/models")
        self.assertEqual(openai.requests[-1]["headers"].get("authorization"), "Bearer sk-openai-live-1234")
        self.assertNotIn("sk-openai-live-1234", raw)

        self._request(
            "PUT",
            "/api/hubbot/providers/anthropic/credential",
            {"api_key": "sk-ant-live-1234", "base_url": anthropic.base_url},
        )
        status, result, raw = self._request("GET", "/api/hubbot/models?provider=anthropic")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["source"], "live")
        self.assertIn("claude-live-a", [m["id"] for m in result["models"]])
        self.assertEqual(anthropic.requests[-1]["path"], "/v1/models")
        self.assertEqual(anthropic.requests[-1]["headers"].get("x-api-key"), "sk-ant-live-1234")
        self.assertEqual(anthropic.requests[-1]["headers"].get("anthropic-version"), "2023-06-01")

        self._request(
            "PUT",
            "/api/hubbot/providers/gemini/credential",
            {"api_key": "gemini-live-key-1234", "base_url": gemini.base_url},
        )
        status, result, raw = self._request("GET", "/api/hubbot/models?provider=gemini")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["source"], "live")
        ids = [m["id"] for m in result["models"]]
        self.assertIn("gemini-live-a", ids)
        self.assertNotIn("gemini-embed", ids)
        self.assertEqual(gemini.requests[-1]["path"], "/v1beta/models")
        self.assertEqual(gemini.requests[-1]["query"], "")
        self.assertEqual(gemini.requests[-1]["headers"].get("x-goog-api-key"), "gemini-live-key-1234")

        status, result, _ = self._request(
            "PUT", "/api/hubbot/providers/ollama/credential", {"base_url": f"{ollama.base_url}/v1"}
        )
        self.assertEqual(status, 200, result)
        status, result, _ = self._request("GET", "/api/hubbot/models?provider=ollama")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["source"], "live")
        self.assertIn("llama-live-a", [m["id"] for m in result["models"]])
        self.assertEqual(ollama.requests[-1]["path"], "/api/tags")

    def test_redirect_blocked_never_leaks_authorization(self) -> None:
        target = self._mock(lambda path, headers: (200, {"data": [{"id": "should-not-reach"}]}, {}))

        def redirect_handler(path, headers):
            return 302, {"unused": True}, {"Location": f"{target.base_url}/steal", "Content-Length": "0"}

        redirect = self._mock(redirect_handler)
        self._request(
            "PUT",
            "/api/hubbot/providers/openai/credential",
            {"api_key": "sk-redirect-secret-1234", "base_url": f"{redirect.base_url}/v1"},
        )
        status, result, raw = self._request("GET", "/api/hubbot/models?provider=openai&refresh=1")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["source"], "catalog")
        self.assertEqual(result.get("live_error"), "redirect_blocked")
        self.assertEqual(target.requests, [])
        self.assertNotIn("sk-redirect-secret-1234", raw)
        self.assertNotIn("Location", raw)

    def test_http_error_and_invalid_json_are_fixed_enum_without_body_or_key_echo(self) -> None:
        secret = "sk-error-secret-9999"
        boom = self._mock(lambda path, headers: (500, {"error": f"upstream leaked {secret}"}, {}))
        self._request(
            "PUT",
            "/api/hubbot/providers/openai/credential",
            {"api_key": secret, "base_url": f"{boom.base_url}/v1"},
        )
        status, result, raw = self._request("GET", "/api/hubbot/models?provider=openai&refresh=1")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["source"], "catalog")
        self.assertEqual(result.get("live_error"), "http_error")
        self.assertNotIn(secret, raw)
        self.assertNotIn("upstream leaked", raw)

        badjson = self._mock(lambda path, headers: (200, b"{not-json", {}))
        self._request(
            "PUT",
            "/api/hubbot/providers/openai/credential",
            {"api_key": secret, "base_url": f"{badjson.base_url}/v1"},
        )
        status, result, raw = self._request("GET", "/api/hubbot/models?provider=openai&refresh=1")
        self.assertEqual(status, 200, result)
        self.assertEqual(result.get("live_error"), "invalid_json")
        self.assertNotIn(secret, raw)

    def test_saved_and_default_models_first_under_200_cap(self) -> None:
        live_models = [{"id": f"live-model-{index:03d}"} for index in range(260)]
        mock = self._mock(lambda path, headers: (200, {"data": live_models}, {}))
        self._request(
            "PUT",
            "/api/hubbot/providers/openai/credential",
            {"api_key": "sk-cap-key-1234", "base_url": f"{mock.base_url}/v1"},
        )
        self._put_config({"provider": "openai", "model": "saved-custom-model"})
        status, result, _ = self._request("GET", "/api/hubbot/models?provider=openai&slot=primary&refresh=1")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["source"], "live")
        self.assertLessEqual(len(result["models"]), 200)
        self.assertEqual(result["models"][0]["id"], "saved-custom-model")
        self.assertEqual(result["models"][1]["id"], "gpt-4.1-mini")
        ids = [m["id"] for m in result["models"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_cache_hits_refresh_and_credential_update_invalidate(self) -> None:
        state = {"n": 0}

        def handler(path, headers):
            state["n"] += 1
            return 200, {"data": [{"id": f"cached-model-{state['n']}"}]}, {}

        mock = self._mock(handler)
        self._request(
            "PUT",
            "/api/hubbot/providers/openai/credential",
            {"api_key": "sk-cache-key-1234", "base_url": f"{mock.base_url}/v1"},
        )
        status, first, _ = self._request("GET", "/api/hubbot/models?provider=openai&refresh=1")
        self.assertEqual(status, 200, first)
        self.assertIn("cached-model-1", [m["id"] for m in first["models"]])
        status, second, _ = self._request("GET", "/api/hubbot/models?provider=openai")
        self.assertEqual(status, 200, second)
        self.assertIn("cached-model-1", [m["id"] for m in second["models"]])
        self.assertEqual(len(mock.requests), 1)
        # refresh=1 bypasses the cache.
        status, refreshed, _ = self._request("GET", "/api/hubbot/models?provider=openai&refresh=1")
        self.assertIn("cached-model-2", [m["id"] for m in refreshed["models"]])
        self.assertEqual(len(mock.requests), 2)
        # Credential update clears the cache.
        self._request(
            "PUT",
            "/api/hubbot/providers/openai/credential",
            {"api_key": "sk-cache-key-5678", "base_url": f"{mock.base_url}/v1"},
        )
        status, after_cred, _ = self._request("GET", "/api/hubbot/models?provider=openai")
        self.assertIn("cached-model-3", [m["id"] for m in after_cred["models"]])
        self.assertEqual(len(mock.requests), 3)

    def test_models_include_reasoning_levels_for_provider_and_model(self) -> None:
        model_mock = self._mock(
            lambda path, headers: (
                200,
                {
                    "data": [{"id": "live-model"}],
                    "models": [{"name": "llama-live"}],
                },
                {},
            )
        )
        cases = [
            ("openai", "gpt-5", ["auto", "off", "minimal", "low", "medium", "high", "xhigh"], None),
            ("ollama", "gpt-5", ["auto", "off", "low", "medium", "high"], f"{model_mock.base_url}/v1"),
            (
                "opencode",
                "deepseek-v4.1-flash-free",
                ["auto", "low", "high"],
                f"{model_mock.base_url}/v1",
            ),
            (
                "anthropic",
                "claude-opus-5-6",
                ["auto", "off", "low", "medium", "high", "xhigh", "max"],
                None,
            ),
            (
                "openrouter",
                "anthropic/claude-opus-5-6",
                ["auto", "off", "low", "medium", "high", "xhigh"],
                None,
            ),
            ("gemini", "gemini-2.5-pro", ["auto", "low", "medium", "high"], None),
        ]
        for provider, model, expected_levels, base_url in cases:
            with self.subTest(provider=provider, model=model):
                body = {"provider": provider, "model": model}
                if base_url:
                    body["base_url"] = base_url
                self._put_config(body)
                status, result, raw = self._request(
                    "GET", f"/api/hubbot/models?provider={urllib.parse.quote(provider)}&slot=primary"
                )
                self.assertEqual(status, 200, f"{raw}: {result}")
                items = {item["id"]: item for item in result["models"]}
                self.assertIn(model, items)
                self.assertEqual(items[model]["reasoning_levels"], expected_levels)
                for item in result["models"]:
                    self.assertIn("id", item)
                    self.assertIn("label", item)
                    self.assertIsInstance(item.get("reasoning_levels"), list, item)
                    self.assertTrue(
                        all(isinstance(level, str) for level in item["reasoning_levels"]),
                        item,
                    )

    def test_cli_provider_returns_catalog_and_query_api_key_is_rejected(self) -> None:
        status, catalog, _ = self._request("GET", "/api/hubbot/models?provider=claude-sub")
        self.assertEqual(status, 200, catalog)
        self.assertEqual(catalog["source"], "catalog")
        status, rejected, _ = self._request("GET", "/api/hubbot/models?provider=openai&api_key=sk-nope-1234")
        self.assertEqual(status, 400, rejected)
        status, unknown, _ = self._request("GET", "/api/hubbot/models?provider=not-a-provider")
        self.assertEqual(status, 400, unknown)


class ModelsSsrfTests(LiveBrokerTestCase):
    allow_private_models = False

    def test_private_ipv6_and_metadata_targets_are_ssrf_blocked(self) -> None:
        # Non-local providers must not reach loopback/private targets unless the
        # test-only env gate is enabled. Configure the vault row directly so the
        # config PUT validation does not reject the URL before the models call.
        def inject(provider: str, base_url: str, key: str) -> None:
            status, payload, _ = self._request("GET", "/api/hubbot/config")
            self.assertEqual(status, 200, payload)
            conn = sqlite3.connect(str(self.root / "peers.db"))
            try:
                row = conn.execute("SELECT value FROM hub_settings WHERE key='hubbot_config'").fetchone()
                stored = json.loads(row[0]) if row and row[0] else {}
                stored.setdefault("provider_credentials", {})[provider] = {
                    "api_key": key,
                    "base_url": base_url,
                }
                conn.execute(
                    "INSERT INTO hub_settings (key, value) VALUES ('hubbot_config', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps(stored),),
                )
                conn.commit()
            finally:
                conn.close()

        for index, base_url in enumerate(
            [
                "http://127.0.0.1:11434/v1",
                "http://[::1]:11434/v1",
                "http://[::ffff:127.0.0.1]:11434/v1",
                "http://169.254.169.254/latest",
                "http://[fd00:ec2::254]/v1",
                "http://[fe80::1]/v1",
            ]
        ):
            with self.subTest(base_url=base_url):
                key = f"sk-ssrf-secret-{index}000"
                inject("openai", base_url, key)
                status, result, raw = self._request("GET", "/api/hubbot/models?provider=openai&refresh=1")
                self.assertEqual(status, 200, result)
                self.assertEqual(result["source"], "catalog")
                self.assertEqual(result.get("live_error"), "ssrf_blocked")
                self.assertNotIn(key, raw)
                self.assertNotIn(base_url, raw)


if __name__ == "__main__":
    unittest.main()
