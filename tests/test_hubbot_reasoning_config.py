"""`reasoning_effort` config knob + `reasoning_capabilities` SSOT (live Bun broker).

Track R1: the hub stays the single source of truth for the reasoning effort
knob. Covers the broker contract end to end:

1. `GET /api/hubbot/config` exposes `reasoning_effort` (default `"auto"`) and
   the model-aware `reasoning_capabilities` surface (per-provider levels +
   wire mechanism), so Web and Mobile never hardcode model knowledge.
2. `PUT /api/hubbot/config` persists a valid `reasoning_effort` and the next
   `GET` round-trips the normalized lowercase value (case/whitespace in,
   canonical word out).
3. Invalid spellings fail loudly with HTTP 400 and a message naming the
   allowed levels, so clients never persist a silently-mangled `"auto"`.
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
TOKEN = "test-hubbot-reasoning-token"

EXPECTED_LEVELS = ["auto", "off", "minimal", "low", "medium", "high", "xhigh", "max"]

BY_PROVIDER_MECHANISMS = {
    "anthropic": ("anthropic_thinking_budget", True),
    "openai": ("openai_reasoning_effort", True),
    "codex": ("openai_reasoning_effort", True),
    "opencode": ("openai_reasoning_effort", True),
    "google": ("gemini_thinking_budget", True),
    "custom": ("none", False),
}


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


class LiveBrokerHubBotReasoningConfigTests(unittest.TestCase):
    """Live Bun broker: reasoning_effort GET/PUT round-trip + validation."""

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
        # The env-var fallback must never make the default-"auto" assertions
        # environment dependent.
        env.pop("HUBBOT_REASONING_EFFORT", None)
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
        # Every test starts from the neutral default so tests never depend on
        # each other through the persisted hub_settings store.
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"reasoning_effort": "auto"})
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

    # --- 1) GET exposes the knob + the capability SSOT ---------------------

    def test_get_config_exposes_default_reasoning_effort_and_capabilities(self) -> None:
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["reasoning_effort"], "auto")

        capabilities = config["reasoning_capabilities"]
        self.assertIn("supported", capabilities)
        self.assertIn("levels", capabilities)
        self.assertIn("mechanism", capabilities)
        # Default provider is "none": no reasoning family, knob-only surface.
        self.assertFalse(capabilities["supported"])
        self.assertEqual(capabilities["levels"], ["auto"])
        self.assertEqual(capabilities["mechanism"], "none")

        by_provider = capabilities["by_provider"]
        for family, (mechanism, supported) in BY_PROVIDER_MECHANISMS.items():
            entry = by_provider[family]
            self.assertEqual(entry["mechanism"], mechanism, family)
            self.assertEqual(entry["supported"], supported, family)
        self.assertEqual(by_provider["anthropic"]["levels"], ["auto", "off", "low", "medium", "high", "max"])
        self.assertEqual(by_provider["openai"]["levels"], ["auto", "off", "low", "medium", "high", "xhigh"])
        self.assertEqual(by_provider["google"]["levels"], ["auto", "off", "minimal", "low", "medium", "high"])

    # --- 2) PUT round-trips the normalized level ---------------------------

    def test_put_round_trips_reasoning_effort(self) -> None:
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"reasoning_effort": "high"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["reasoning_effort"], "high")

        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["reasoning_effort"], "high")

    def test_put_normalizes_case_and_whitespace(self) -> None:
        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"reasoning_effort": "  XHIGH "})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["reasoning_effort"], "xhigh")

    def test_put_accepts_every_advertised_level(self) -> None:
        for level in EXPECTED_LEVELS:
            status, payload, _ = self._request("PUT", "/api/hubbot/config", {"reasoning_effort": level})
            self.assertEqual(status, 200, f"{level}: {payload}")
            self.assertEqual(payload["config"]["reasoning_effort"], level)

    # --- 3) Invalid spellings fail loudly (HTTP 400) -----------------------

    def test_put_invalid_reasoning_effort_returns_400_with_levels(self) -> None:
        # All of these are untrimmable misses: unknown words, non-strings, and
        # the empty string. (Trimmed/case variants like "Auto" or " HIGH " are
        # VALID because normalization happens before validation.)
        for bad in ["turbo", "super high", "", 3, None, True]:
            status, payload, _ = self._request("PUT", "/api/hubbot/config", {"reasoning_effort": bad})
            self.assertEqual(status, 400, f"{bad!r}: {payload}")
            self.assertEqual(payload["error"], "invalid_request", f"{bad!r}: {payload}")
            self.assertIn(
                "reasoning_effort must be one of auto, off, minimal, low, medium, high, xhigh, max",
                payload.get("message", ""),
                f"{bad!r}: {payload}",
            )

        # The failed PUTs must not have persisted anything.
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["config"]["reasoning_effort"], "auto")


if __name__ == "__main__":
    unittest.main()
