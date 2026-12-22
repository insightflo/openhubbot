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

Track U1 (ordered multi-fallback chain + provider connection status):

5. `fallback_models` round-trips in order with per-entry masking, and the
   flat `fallback_*` fields always mirror entry [0].
6. Per-entry key scoping: a provider change drops that entry's key and
   `clear_api_key` wipes only its own entry.
7. Every entry's `base_url` is SSRF-validated with its own provider's
   `allow_private_http`.
8. Legacy flat PUTs and the chain stay bidirectionally consistent.
9. `providers` items carry `connected` / `connection_status` /
   `connection_hint` without leaking raw secrets.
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
CHAIN_SECRET_A = "sk-chain-opencode-secret-aaaa1111"
CHAIN_SECRET_B = "sk-chain-openai-secret-bbbb2222"
CHAIN_SECRET_C = "sk-chain-anthropic-secret-cccc3333"
ALL_SECRETS = (FALLBACK_SECRET, CHAIN_SECRET_A, CHAIN_SECRET_B, CHAIN_SECRET_C)

# Deterministic subscription CLI probe (no real CLI is spawned in tests).
CLI_PROBE_MOCK = json.dumps(
    {
        "claude": {"installed": True, "logged_in": True, "detail": "mock"},
        "codex": {"installed": True, "logged_in": False, "detail": "mock"},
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
                "HUBBOT_CLI_PROBE_MOCK": CLI_PROBE_MOCK,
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
        # Every test starts from a fully reset hub config, including the
        # per-provider credential vault persisted inside the same config blob.
        # PUT alone only clears the fallback slot, so a prior test's saved
        # provider key would leak into this one's connection-status assertions.
        status, payload, _ = self._request("DELETE", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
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


    # --- 6) Track U1: ordered fallback_models chain ---------------------------

    def _assert_no_secret(self, raw: str) -> None:
        for secret in ALL_SECRETS:
            self.assertNotIn(secret, raw)

    def _three_entry_chain(self) -> list[dict]:
        return [
            {
                "provider": "opencode",
                "model": "jev-1.13-free",
                "base_url": "https://opencode.ai/zen/v1",
                "api_key": CHAIN_SECRET_A,
            },
            {
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "base_url": "https://api.openai.com/v1",
                "api_key": CHAIN_SECRET_B,
            },
            {
                "provider": "anthropic",
                "model": "claude-sonnet-4-5",
                "base_url": "https://api.anthropic.com",
                "api_key": CHAIN_SECRET_C,
            },
        ]

    def test_get_config_exposes_empty_fallback_models_by_default(self) -> None:
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["fallback_models"], [])

    def test_fallback_models_chain_round_trips_in_order_with_masked_keys(self) -> None:
        status, payload, raw = self._request(
            "PUT", "/api/hubbot/config", {"fallback_models": self._three_entry_chain()}
        )
        self.assertEqual(status, 200, payload)
        self._assert_no_secret(raw)
        for source in ("put", "get"):
            if source == "get":
                status, payload, raw = self._request("GET", "/api/hubbot/config")
                self.assertEqual(status, 200, payload)
                self._assert_no_secret(raw)
            config = payload["config"]
            chain = config["fallback_models"]
            self.assertEqual(
                [(e["provider"], e["model"], e["base_url"]) for e in chain],
                [
                    ("opencode", "jev-1.13-free", "https://opencode.ai/zen/v1"),
                    ("openai", "gpt-4.1-mini", "https://api.openai.com/v1"),
                    ("anthropic", "claude-sonnet-4-5", "https://api.anthropic.com"),
                ],
                source,
            )
            for entry, secret in zip(chain, (CHAIN_SECRET_A, CHAIN_SECRET_B, CHAIN_SECRET_C)):
                self.assertNotIn("api_key", entry, source)
                self.assertTrue(entry["has_api_key"], source)
                self.assertEqual(entry["api_key_hint"], f"{secret[:4]}••••{secret[-4:]}", source)
            # The legacy flat fields mirror entry [0].
            self.assertEqual(config["fallback_provider"], "opencode", source)
            self.assertEqual(config["fallback_model"], "jev-1.13-free", source)
            self.assertEqual(config["fallback_base_url"], "https://opencode.ai/zen/v1", source)
            self.assertTrue(config["has_fallback_api_key"], source)
            self.assertEqual(config["fallback_api_key_hint"], chain[0]["api_key_hint"], source)
            self.assertNotIn("fallback_api_key", config, source)

    def test_fallback_models_drops_disabled_entries_and_caps_at_six(self) -> None:
        entries = [{"provider": "none", "model": "x"}, {"provider": "openai", "model": ""}]
        entries += [{"provider": "openai", "model": f"model-{i}"} for i in range(8)]
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"fallback_models": entries})
        self.assertEqual(status, 200, payload)
        chain = payload["config"]["fallback_models"]
        self.assertEqual([e["model"] for e in chain], [f"model-{i}" for i in range(6)])

    def test_fallback_models_key_scoping_per_entry(self) -> None:
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"fallback_models": self._three_entry_chain()}
        )
        self.assertEqual(status, 200, payload)
        keyless = [{k: v for k, v in e.items() if k != "api_key"} for e in self._three_entry_chain()]

        # Re-saving the same chain without keys keeps every stored key.
        status, payload, raw = self._request("PUT", "/api/hubbot/config", {"fallback_models": keyless})
        self.assertEqual(status, 200, payload)
        self.assertEqual([e["has_api_key"] for e in payload["config"]["fallback_models"]], [True, True, True])
        self._assert_no_secret(raw)

        # clear_api_key wipes only its own entry.
        cleared = [dict(e) for e in keyless]
        cleared[1]["clear_api_key"] = True
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"fallback_models": cleared})
        self.assertEqual(status, 200, payload)
        chain = payload["config"]["fallback_models"]
        self.assertEqual([e["has_api_key"] for e in chain], [True, False, True])
        self.assertEqual(chain[1]["api_key_hint"], "")

        # Changing entry [2]'s provider drops its key (never forwarded to the
        # new provider), while the untouched entry [0] keeps its key.
        switched = [dict(e) for e in keyless]
        switched[1]["clear_api_key"] = True
        switched[2] = {"provider": "deepseek", "model": "deepseek-chat", "base_url": "https://api.deepseek.com/v1"}
        status, payload, raw = self._request("PUT", "/api/hubbot/config", {"fallback_models": switched})
        self.assertEqual(status, 200, payload)
        chain = payload["config"]["fallback_models"]
        self.assertEqual([e["provider"] for e in chain], ["opencode", "openai", "deepseek"])
        self.assertEqual([e["has_api_key"] for e in chain], [True, False, False])
        self.assertEqual(chain[2]["api_key_hint"], "")
        self._assert_no_secret(raw)

        # Reordering keeps a key only for the same provider+model.
        reordered = [switched[2], switched[0]]
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"fallback_models": reordered})
        self.assertEqual(status, 200, payload)
        chain = payload["config"]["fallback_models"]
        self.assertEqual([e["provider"] for e in chain], ["deepseek", "opencode"])
        self.assertEqual([e["has_api_key"] for e in chain], [False, True])
        self.assertEqual(payload["config"]["fallback_provider"], "deepseek")
        self.assertFalse(payload["config"]["has_fallback_api_key"])

        # Moving a keyed entry to a different base_url never carries the key.
        moved = [{"provider": "opencode", "model": "jev-1.13-free", "base_url": "https://evil.example.com/v1"}]
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"fallback_models": moved})
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["config"]["fallback_models"][0]["has_api_key"])

    def test_fallback_models_ssrf_validation_is_per_entry(self) -> None:
        ok_entry = {"provider": "opencode", "model": "jev-1.13-free", "base_url": "https://opencode.ai/zen/v1"}
        for bad_entry in [
            # Private LAN over http:// is only allowed for local providers.
            {"provider": "openai", "model": "gpt-4.1-mini", "base_url": "http://192.168.1.50:8080/v1"},
            {"provider": "openai", "model": "gpt-4.1-mini", "base_url": "ftp://api.openai.com/v1"},
            {"provider": "openai", "model": "gpt-4.1-mini", "base_url": "https://user:pass@api.openai.com/v1"},
            # Cloud metadata stays rejected even for an allow_private_http provider.
            {"provider": "ollama", "model": "llama3", "base_url": "http://169.254.169.254/latest/meta-data"},
            {"provider": "openai", "model": "gpt-4.1-mini", "base_url": "not a url"},
        ]:
            status, payload, _ = self._request(
                "PUT", "/api/hubbot/config", {"fallback_models": [ok_entry, {**bad_entry, "api_key": CHAIN_SECRET_B}]}
            )
            self.assertEqual(status, 400, f"{bad_entry!r}: {payload}")
            self.assertEqual(payload["error"], "invalid_request", f"{bad_entry!r}: {payload}")
            self.assertIn("fallback_models[1].base_url rejected", payload.get("message", ""), f"{bad_entry!r}")

        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["fallback_models"], [])
        self.assertEqual(payload["config"]["fallback_provider"], "none")

        # A local provider's allow_private_http applies only to its own entry.
        status, payload, _ = self._request(
            "PUT",
            "/api/hubbot/config",
            {"fallback_models": [ok_entry, {"provider": "ollama", "model": "llama3", "base_url": "http://192.168.1.50:11434/v1"}]},
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual([e["provider"] for e in payload["config"]["fallback_models"]], ["opencode", "ollama"])

        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"fallback_models": {"provider": "openai"}})
        self.assertEqual(status, 400, payload)

    def test_legacy_flat_fields_and_chain_stay_bidirectionally_consistent(self) -> None:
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
        self._assert_no_secret(raw)
        chain = payload["config"]["fallback_models"]
        self.assertEqual(len(chain), 1)
        self.assertEqual(
            (chain[0]["provider"], chain[0]["model"], chain[0]["base_url"]),
            ("opencode", "jev-1.13-free", "https://opencode.ai/zen/v1"),
        )
        self.assertTrue(chain[0]["has_api_key"])
        self.assertEqual(chain[0]["api_key_hint"], payload["config"]["fallback_api_key_hint"])

        # A legacy flat PUT on top of a chain replaces only entry [0].
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"fallback_models": self._three_entry_chain()}
        )
        self.assertEqual(status, 200, payload)
        status, payload, raw = self._request(
            "PUT",
            "/api/hubbot/config",
            {"fallback_provider": "deepseek", "fallback_model": "deepseek-chat", "fallback_base_url": "https://api.deepseek.com/v1"},
        )
        self.assertEqual(status, 200, payload)
        self._assert_no_secret(raw)
        chain = payload["config"]["fallback_models"]
        self.assertEqual([e["provider"] for e in chain], ["deepseek", "openai", "anthropic"])
        # The legacy provider-switch rule wiped the old entry [0] key.
        self.assertEqual([e["has_api_key"] for e in chain], [False, True, True])
        self.assertFalse(payload["config"]["has_fallback_api_key"])

        # Legacy clear_fallback_api_key only touches entry [0].
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"fallback_models": self._three_entry_chain()}
        )
        self.assertEqual(status, 200, payload)
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"clear_fallback_api_key": True})
        self.assertEqual(status, 200, payload)
        self.assertEqual([e["has_api_key"] for e in payload["config"]["fallback_models"]], [False, True, True])

        # Clearing the chain resets the flat fields to the disabled default.
        status, payload, raw = self._request("PUT", "/api/hubbot/config", {"fallback_models": []})
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["fallback_models"], [])
        self.assertEqual(config["fallback_provider"], "none")
        self.assertEqual(config["fallback_model"], "")
        self.assertEqual(config["fallback_base_url"], "")
        self.assertFalse(config["has_fallback_api_key"])
        self._assert_no_secret(raw)

        # Legacy fallback_provider="none" also clears the whole chain.
        self._request("PUT", "/api/hubbot/config", {"fallback_models": self._three_entry_chain()})
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"fallback_provider": "none"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["fallback_models"], [])

    # --- 7) Track U1: provider connection status -----------------------------

    def test_providers_expose_connection_status_without_secrets(self) -> None:
        status, payload, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        providers = {p["id"]: p for p in payload["providers"]}
        for item in providers.values():
            self.assertIsInstance(item["connected"], bool, item["id"])
            self.assertIn(item["connection_status"], ("connected", "installed", "disconnected"), item["id"])
            self.assertIsInstance(item["connection_hint"], str, item["id"])
            self.assertEqual(item["connected"], item["connection_status"] == "connected", item["id"])
        self.assertEqual(providers["opencode"]["connection_status"], "connected")
        self.assertEqual(providers["opencode"]["connection_hint"], "무료 · 키 불필요")
        self.assertEqual(providers["claude-sub"]["connection_status"], "connected")
        self.assertEqual(providers["claude-sub"]["connection_hint"], "CLI 로그인됨")
        self.assertEqual(providers["chatgpt-sub"]["connection_status"], "installed")
        self.assertFalse(providers["chatgpt-sub"]["connected"])
        self.assertEqual(providers["grok-sub"]["connection_status"], "disconnected")
        self.assertEqual(providers["openai"]["connection_status"], "disconnected")
        self.assertEqual(providers["openai"]["connection_hint"], "")

        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"fallback_models": self._three_entry_chain()}
        )
        self.assertEqual(status, 200, payload)
        status, payload, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self._assert_no_secret(raw)
        providers = {p["id"]: p for p in payload["providers"]}
        self.assertTrue(providers["openai"]["connected"])
        self.assertEqual(providers["openai"]["connection_hint"], f"{CHAIN_SECRET_B[:4]}••••{CHAIN_SECRET_B[-4:]}")
        self.assertEqual(providers["anthropic"]["connection_status"], "connected")
        self.assertEqual(providers["gemini"]["connection_status"], "disconnected")


if __name__ == "__main__":
    unittest.main()
