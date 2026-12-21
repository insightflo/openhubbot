"""HubBot Frontier (심화) model slot: broker config SSOT (live Bun broker).

Track R1 of the 2-slot Fast/Frontier routing. The hub stays the single source
of truth for the optional Frontier slot and reuses the `fallback_*` guarantees:

1. `GET /api/hubbot/config` exposes safe defaults (`frontier_provider="none"`,
   no key material).
2. `PUT /api/hubbot/config` persists provider/model/base_url/reasoning effort
   and the write-only key; only `has_frontier_api_key` + a masked
   `frontier_api_key_hint` are ever returned, and the slot survives a broker
   restart.
3. `GET /api/hubbot/internal/context` carries the masked Frontier fields and
   never the raw key.
4. Key scoping: changing `frontier_provider` or `frontier_base_url` drops the
   stored key unless a new one is supplied; `clear_frontier_api_key` wipes it;
   `frontier_provider="none"` resets the whole slot.
5. `frontier_base_url` is SSRF-validated with `allow_private_http` scoped to
   the effective Frontier provider.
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
TOKEN = "test-hubbot-frontier-token"

FRONTIER_SECRET = "sk-frontier-secret-key-aaaa1111"
FRONTIER_SECRET_B = "sk-frontier-secret-key-bbbb2222"
ALL_SECRETS = (FRONTIER_SECRET, FRONTIER_SECRET_B)

CLI_PROBE_MOCK = json.dumps(
    {
        "claude": {"installed": False, "logged_in": False, "detail": "mock"},
        "codex": {"installed": False, "logged_in": False, "detail": "mock"},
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
        except Exception as exc:  # noqa: BLE001 - retry loop keeps last error for the timeout message
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description} (last error: {last_error!r})")


class LiveBrokerHubBotFrontierConfigTests(unittest.TestCase):
    """Live Bun broker: Frontier slot GET/PUT round-trip, masking, scoping, SSRF."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.bun = shutil.which("bun")
        if cls.bun is None:
            raise unittest.SkipTest("bun is required for live broker tests")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name).resolve()
        cls.broker = None
        try:
            cls._start_broker()
        except Exception:
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop_broker()
        cls.tmp.cleanup()

    @classmethod
    def _start_broker(cls) -> None:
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
                "HUBBOT_CLI_PROBE_MOCK": CLI_PROBE_MOCK,
            }
        )
        for name in ("HUBBOT_PROVIDER", "HUBBOT_MODEL", "HUBBOT_BASE_URL", "HUBBOT_API_KEY"):
            env.pop(name, None)
        cls.broker = subprocess.Popen(
            [cls.bun, str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(cls._health_ok, timeout=10.0, description="broker health")
        except Exception:
            cls._stop_broker()
            raise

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
        # Every test starts from the disabled slot so tests stay independent.
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"frontier_provider": "none"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["frontier_provider"], "none")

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

    def _assert_no_raw_secret(self, raw: str, config: dict) -> None:
        for secret in ALL_SECRETS:
            self.assertNotIn(secret, raw)
        self.assertNotIn("frontier_api_key", config)

    def _save_openai_frontier(self, **extra) -> dict:
        body = {
            "frontier_provider": "openai",
            "frontier_model": "gpt-5.1",
            "frontier_base_url": "https://api.openai.com/v1",
            "frontier_api_key": FRONTIER_SECRET,
            "frontier_reasoning_effort": "high",
        }
        body.update(extra)
        status, payload, raw = self._request("PUT", "/api/hubbot/config", body)
        self.assertEqual(status, 200, payload)
        self._assert_no_raw_secret(raw, payload["config"])
        return payload["config"]

    # --- 1) defaults ----------------------------------------------------------

    def test_get_config_exposes_safe_default_frontier_fields(self) -> None:
        status, payload, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["frontier_provider"], "none")
        self.assertEqual(config["frontier_model"], "")
        self.assertEqual(config["frontier_base_url"], "")
        self.assertFalse(config["has_frontier_api_key"])
        self.assertEqual(config["frontier_api_key_hint"], "")
        self.assertEqual(config["frontier_reasoning_effort"], "")
        self._assert_no_raw_secret(raw, config)

    # --- 2) save + mask + persist ---------------------------------------------

    def test_put_saves_frontier_slot_masks_key_and_persists_across_reload(self) -> None:
        config = self._save_openai_frontier()
        self.assertEqual(config["frontier_provider"], "openai")
        self.assertEqual(config["frontier_model"], "gpt-5.1")
        self.assertEqual(config["frontier_base_url"], "https://api.openai.com/v1")
        self.assertEqual(config["frontier_reasoning_effort"], "high")
        self.assertTrue(config["has_frontier_api_key"])
        self.assertIn("••••", config["frontier_api_key_hint"])

        status, payload, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["frontier_model"], "gpt-5.1")
        self.assertTrue(payload["config"]["has_frontier_api_key"])
        self._assert_no_raw_secret(raw, payload["config"])

        # The configured Frontier provider shows as connected (masked hint only).
        openai = next(item for item in payload["providers"] if item["id"] == "openai")
        self.assertTrue(openai["connected"])
        self.assertIn("••••", openai["connection_hint"])

        # Survives a full broker restart against the same hub_settings store.
        type(self)._stop_broker()
        type(self)._start_broker()
        status, payload, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["frontier_provider"], "openai")
        self.assertEqual(config["frontier_model"], "gpt-5.1")
        self.assertEqual(config["frontier_base_url"], "https://api.openai.com/v1")
        self.assertEqual(config["frontier_reasoning_effort"], "high")
        self.assertTrue(config["has_frontier_api_key"])
        self._assert_no_raw_secret(raw, config)

    def test_invalid_frontier_reasoning_effort_is_rejected(self) -> None:
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"frontier_provider": "openai", "frontier_reasoning_effort": "ultra"}
        )
        self.assertEqual(status, 400, payload)
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(payload["config"]["frontier_provider"], "none")

    # --- 3) internal context ----------------------------------------------------

    def test_internal_context_carries_masked_frontier_fields(self) -> None:
        self._save_openai_frontier()
        status, payload, raw = self._request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["frontier_provider"], "openai")
        self.assertEqual(config["frontier_model"], "gpt-5.1")
        self.assertEqual(config["frontier_reasoning_effort"], "high")
        self.assertTrue(config["has_frontier_api_key"])
        self._assert_no_raw_secret(raw, config)

    # --- 4) key scoping ---------------------------------------------------------

    def test_switching_frontier_provider_drops_previous_key(self) -> None:
        self._save_openai_frontier()
        status, payload, raw = self._request(
            "PUT", "/api/hubbot/config", {"frontier_provider": "anthropic", "frontier_model": "claude-opus-4"}
        )
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["frontier_provider"], "anthropic")
        self.assertFalse(config["has_frontier_api_key"])
        self.assertEqual(config["frontier_api_key_hint"], "")
        self._assert_no_raw_secret(raw, config)

    def test_switching_frontier_provider_with_new_key_keeps_new_key(self) -> None:
        self._save_openai_frontier()
        status, payload, raw = self._request(
            "PUT",
            "/api/hubbot/config",
            {"frontier_provider": "anthropic", "frontier_api_key": FRONTIER_SECRET_B},
        )
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertTrue(config["has_frontier_api_key"])
        self.assertTrue(config["frontier_api_key_hint"].endswith(FRONTIER_SECRET_B[-4:]))
        self._assert_no_raw_secret(raw, config)

    def test_switching_frontier_base_url_drops_previous_key(self) -> None:
        self._save_openai_frontier()
        status, payload, raw = self._request(
            "PUT", "/api/hubbot/config", {"frontier_base_url": "https://gateway.example.com/v1"}
        )
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["frontier_provider"], "openai")
        self.assertEqual(config["frontier_base_url"], "https://gateway.example.com/v1")
        self.assertFalse(config["has_frontier_api_key"])
        self._assert_no_raw_secret(raw, config)

    def test_unrelated_patch_keeps_frontier_key(self) -> None:
        self._save_openai_frontier()
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"frontier_model": "gpt-5.1-pro", "frontier_reasoning_effort": "medium"}
        )
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertTrue(config["has_frontier_api_key"])
        self.assertEqual(config["frontier_model"], "gpt-5.1-pro")
        self.assertEqual(config["frontier_reasoning_effort"], "medium")

    def test_clear_frontier_api_key_wipes_only_the_key(self) -> None:
        self._save_openai_frontier()
        status, payload, raw = self._request("PUT", "/api/hubbot/config", {"clear_frontier_api_key": True})
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertFalse(config["has_frontier_api_key"])
        self.assertEqual(config["frontier_api_key_hint"], "")
        self.assertEqual(config["frontier_provider"], "openai")
        self.assertEqual(config["frontier_model"], "gpt-5.1")
        self._assert_no_raw_secret(raw, config)

    def test_frontier_provider_none_resets_whole_slot(self) -> None:
        for reset in ("none", ""):
            self._save_openai_frontier()
            status, payload, raw = self._request("PUT", "/api/hubbot/config", {"frontier_provider": reset})
            self.assertEqual(status, 200, payload)
            config = payload["config"]
            self.assertEqual(config["frontier_provider"], "none")
            self.assertEqual(config["frontier_model"], "")
            self.assertEqual(config["frontier_base_url"], "")
            self.assertEqual(config["frontier_reasoning_effort"], "")
            self.assertFalse(config["has_frontier_api_key"])
            self._assert_no_raw_secret(raw, config)

    # --- 5) SSRF validation -----------------------------------------------------

    def test_ssrf_rejects_private_and_metadata_hosts_for_cloud_provider(self) -> None:
        for url in ("http://192.168.1.50:8080/v1", "http://169.254.169.254/latest/meta-data"):
            status, payload, _ = self._request(
                "PUT",
                "/api/hubbot/config",
                {"frontier_provider": "openai", "frontier_model": "gpt-5.1", "frontier_base_url": url},
            )
            self.assertEqual(status, 400, (url, payload))
            self.assertIn("frontier_base_url", json.dumps(payload))
        # Nothing was persisted by the rejected saves.
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(payload["config"]["frontier_provider"], "none")
        self.assertEqual(payload["config"]["frontier_base_url"], "")

    def test_ssrf_allows_private_lan_for_local_provider(self) -> None:
        status, payload, _ = self._request(
            "PUT",
            "/api/hubbot/config",
            {"frontier_provider": "ollama", "frontier_model": "qwen3:32b", "frontier_base_url": "http://192.168.1.50:8080/v1"},
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["frontier_provider"], "ollama")
        self.assertEqual(payload["config"]["frontier_base_url"], "http://192.168.1.50:8080/v1")
        # Metadata endpoints stay blocked even for a local provider.
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"frontier_base_url": "http://169.254.169.254/latest/meta-data"}
        )
        self.assertEqual(status, 400, payload)

    def test_ssrf_uses_stored_frontier_provider_when_patch_omits_it(self) -> None:
        self._save_openai_frontier()
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"frontier_base_url": "http://192.168.1.50:8080/v1"}
        )
        self.assertEqual(status, 400, payload)
        status, payload, _ = self._request(
            "PUT",
            "/api/hubbot/config",
            {"frontier_provider": "ollama", "frontier_model": "qwen3:32b", "frontier_base_url": "http://192.168.1.60:11434/v1"},
        )
        self.assertEqual(status, 200, payload)
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"frontier_base_url": "http://192.168.1.50:8080/v1"}
        )
        self.assertEqual(status, 200, payload)

    def test_frontier_slot_does_not_disturb_fallback_tier(self) -> None:
        status, payload, _ = self._request(
            "PUT",
            "/api/hubbot/config",
            {"fallback_provider": "opencode", "fallback_model": "jev-1.13-free"},
        )
        self.assertEqual(status, 200, payload)
        self._save_openai_frontier()
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"frontier_provider": "none"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["fallback_provider"], "opencode")
        self.assertEqual(payload["config"]["fallback_model"], "jev-1.13-free")
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"fallback_provider": "none"})
        self.assertEqual(status, 200, payload)


if __name__ == "__main__":
    unittest.main()
