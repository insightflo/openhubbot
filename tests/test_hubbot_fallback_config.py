"""HubBot fallback LLM tier: broker config SSOT (live Bun broker).

Track F1: the hub stays the single source of truth for the optional
automatic-failover LLM tier. Covers the broker contract end to end:

1. `GET /api/hubbot/config` exposes the fallback fields with safe defaults
   (`fallback_provider="none"`, no key material, hint blank).
2. `PUT /api/hubbot/config` persists the fallback tier and the next `GET`
   round-trips it; the raw `fallback_api_key` is NEVER echoed back (only
   `has_fallback_api_key` + a masked `fallback_api_key_hint`).
3. `clear_fallback_api_key` wipes only the key while provider/model/base_url
   survive, and `fallback_provider="none"` disables the whole tier.
4. An SSRF-unsafe `fallback_base_url` fails loudly with HTTP 400 and nothing
   is persisted.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-hubbot-fallback-token"

FALLBACK_SECRET = "sk-fallback-secret-key-1234"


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
        except Exception as exc:  # noqa: BLE001 - retry loop keeps last error for the timeout message
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description} (last error: {last_error!r})")


class LiveBrokerHubBotFallbackConfigTests(unittest.TestCase):
    """Live Bun broker: fallback tier GET/PUT round-trip + secret masking."""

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
            }
        )
        # Environment fallbacks must never make the default-state assertions
        # environment dependent.
        for name in ("HUBBOT_PROVIDER", "HUBBOT_MODEL", "HUBBOT_BASE_URL", "HUBBOT_API_KEY"):
            env.pop(name, None)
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

    def setUp(self) -> None:
        # Every test starts from the disabled default so tests never depend on
        # each other through the persisted hub_settings store.
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"fallback_provider": "none", "clear_fallback_api_key": True}
        )
        self.assertEqual(status, 200, payload)

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict, str]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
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

    # --- 1) GET exposes the disabled defaults ------------------------------

    def test_get_config_exposes_safe_default_fallback_fields(self) -> None:
        status, payload, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["fallback_provider"], "none")
        self.assertEqual(config["fallback_model"], "")
        self.assertEqual(config["fallback_base_url"], "")
        self.assertFalse(config["has_fallback_api_key"])
        self.assertEqual(config["fallback_api_key_hint"], "")
        # The defaults must never carry any key-shaped material.
        self.assertNotIn("fallback_api_key", config)
        self.assertNotIn(FALLBACK_SECRET, raw)

    # --- 2) PUT round-trips the tier and masks the key ----------------------

    def test_put_saves_fallback_tier_and_never_echoes_raw_key(self) -> None:
        status, payload, raw = self._request(
            "PUT",
            "/api/hubbot/config",
            {
                "fallback_provider": "opencode",
                "fallback_model": "jev-1.13-free",
                "fallback_base_url": "https://opencode.ai/zen/v1",
                "fallback_api_key": FALLBACK_SECRET,
            },
        )
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["fallback_provider"], "opencode")
        self.assertEqual(config["fallback_model"], "jev-1.13-free")
        self.assertEqual(config["fallback_base_url"], "https://opencode.ai/zen/v1")
        self.assertTrue(config["has_fallback_api_key"])
        self.assertNotEqual(config["fallback_api_key_hint"], "")
        # Masked hint shape (maskSecret): prefix + bullets + suffix.
        self.assertIn("••••", config["fallback_api_key_hint"])
        # The raw secret must never appear anywhere in the response body.
        self.assertNotIn(FALLBACK_SECRET, raw)
        self.assertNotIn("fallback_api_key", config)

        status, payload, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["fallback_provider"], "opencode")
        self.assertEqual(config["fallback_model"], "jev-1.13-free")
        self.assertEqual(config["fallback_base_url"], "https://opencode.ai/zen/v1")
        self.assertTrue(config["has_fallback_api_key"])
        self.assertNotEqual(config["fallback_api_key_hint"], "")
        self.assertNotIn(FALLBACK_SECRET, raw)

    # --- 3) clear_fallback_api_key wipes only the key -----------------------

    def test_put_clear_fallback_api_key_keeps_provider_and_model(self) -> None:
        status, payload, _ = self._request(
            "PUT",
            "/api/hubbot/config",
            {
                "fallback_provider": "opencode",
                "fallback_model": "jev-1.13-free",
                "fallback_base_url": "https://opencode.ai/zen/v1",
                "fallback_api_key": FALLBACK_SECRET,
            },
        )
        self.assertEqual(status, 200, payload)
        status, payload, raw = self._request(
            "PUT", "/api/hubbot/config", {"clear_fallback_api_key": True}
        )
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertFalse(config["has_fallback_api_key"])
        self.assertEqual(config["fallback_api_key_hint"], "")
        self.assertNotIn(FALLBACK_SECRET, raw)
        # Only the key is cleared; the rest of the tier survives.
        self.assertEqual(config["fallback_provider"], "opencode")
        self.assertEqual(config["fallback_model"], "jev-1.13-free")
        self.assertEqual(config["fallback_base_url"], "https://opencode.ai/zen/v1")

    # --- 4) fallback_provider="none" disables the whole tier ----------------

    def test_put_fallback_provider_none_disables_whole_tier(self) -> None:
        status, payload, _ = self._request(
            "PUT",
            "/api/hubbot/config",
            {
                "fallback_provider": "opencode",
                "fallback_model": "jev-1.13-free",
                "fallback_base_url": "https://opencode.ai/zen/v1",
                "fallback_api_key": FALLBACK_SECRET,
            },
        )
        self.assertEqual(status, 200, payload)
        status, payload, raw = self._request(
            "PUT", "/api/hubbot/config", {"fallback_provider": "none"}
        )
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["fallback_provider"], "none")
        self.assertEqual(config["fallback_model"], "")
        self.assertEqual(config["fallback_base_url"], "")
        self.assertFalse(config["has_fallback_api_key"])
        self.assertNotIn(FALLBACK_SECRET, raw)

    # --- 5) SSRF-unsafe fallback_base_url fails loudly (HTTP 400) -----------

    def test_put_invalid_fallback_base_url_returns_400_and_persists_nothing(self) -> None:
        for bad in [
            "ftp://opencode.ai/zen/v1",
            "http://169.254.169.254/latest/meta-data",
            "https://user:pass@opencode.ai/zen/v1",
            "not a url",
        ]:
            status, payload, _ = self._request(
                "PUT",
                "/api/hubbot/config",
                {"fallback_provider": "opencode", "fallback_model": "jev-1.13-free", "fallback_base_url": bad},
            )
            self.assertEqual(status, 400, f"{bad!r}: {payload}")
            self.assertEqual(payload["error"], "invalid_request", f"{bad!r}: {payload}")
            self.assertIn("fallback_base_url rejected", payload.get("message", ""), f"{bad!r}: {payload}")

        # The failed PUTs must not have persisted a partial tier.
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["fallback_provider"], "none")
        self.assertEqual(config["fallback_model"], "")
        self.assertEqual(config["fallback_base_url"], "")


if __name__ == "__main__":
    unittest.main()
