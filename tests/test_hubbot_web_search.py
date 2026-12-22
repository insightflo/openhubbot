"""HubBot built-in web search config + proxy (live Bun broker, Track F1).

Covers the broker contract end to end:

1. `PUT/GET /api/hubbot/config` persists `web_search_provider` (default
   `firecrawl`), stores `firecrawl_api_key` / `tavily_api_key` write-only
   (only `has_*` + masked `*_hint` are ever returned) and honors the
   `clear_firecrawl_api_key` / `clear_tavily_api_key` flags.
2. `POST /api/hubbot/search` proxies to a local Python stub standing in for
   Firecrawl (`HUBBOT_FIRECRAWL_API_URL`) and Tavily (`HUBBOT_TAVILY_API_URL`):
   default Firecrawl, automatic Tavily failover on 429/500, explicit provider
   selection, 503 when no key exists, 400 on invalid queries, and 502 with
   secret-redacted errors when every provider fails.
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
TOKEN = "test-hubbot-web-search-token"

FIRECRAWL_KEY = "fc-raw-secret-key-1234567890abcdef"
TAVILY_KEY = "tvly-raw-secret-key-0987654321fedcba"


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


class _SearchStub:
    """Shared state for the fake Firecrawl/Tavily server."""

    lock = threading.Lock()
    calls: list[dict] = []
    # provider -> (status, payload dict) or ("echo_auth", status) for error bodies
    responses: dict[str, tuple[int, dict]] = {}

    @classmethod
    def reset(cls) -> None:
        with cls.lock:
            cls.calls = []
            cls.responses = {}


class _StubHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:  # silence test output
        return

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        provider = "firecrawl" if self.path.startswith("/firecrawl") else "tavily"
        try:
            body = json.loads(raw or "{}")
        except json.JSONDecodeError:
            body = {"raw": raw}
        auth = self.headers.get("Authorization", "")
        with _SearchStub.lock:
            _SearchStub.calls.append({"provider": provider, "path": self.path, "auth": auth, "body": body})
            status, payload = _SearchStub.responses.get(provider, (500, {"error": "unconfigured stub"}))
        if status >= 400:
            # Echo the bearer token back so the test can prove the broker
            # redacts provider error bodies before returning them.
            payload = {**payload, "echo": auth}
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


FIRECRAWL_OBJECT_PAYLOAD = {
    "success": True,
    "data": {
        "web": [
            {"title": "Firecrawl Web One", "url": "https://example.com/one", "description": "first web hit"},
            {"title": "Firecrawl Web Two", "url": "https://example.com/two", "description": "x" * 1000},
            {"title": "No URL entry is skipped"},
        ],
    },
}

TAVILY_PAYLOAD = {
    "query": "q",
    "answer": "Tavily short answer",
    "results": [
        {"title": "Tavily One", "url": "https://tavily.example/one", "content": "tavily content one"},
        {"title": "Tavily Two", "url": "https://tavily.example/two", "content": "tavily content two"},
    ],
}


class LiveBrokerHubBotWebSearchTests(unittest.TestCase):
    """Live Bun broker against a local Firecrawl/Tavily stub."""

    @classmethod
    def setUpClass(cls) -> None:
        bun = shutil.which("bun")
        if bun is None:
            raise unittest.SkipTest("bun is required for live broker tests")
        cls.stub = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
        cls.stub_port = int(cls.stub.server_address[1])
        cls.stub_thread = threading.Thread(target=cls.stub.serve_forever, daemon=True)
        cls.stub_thread.start()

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
                "HUBBOT_FIRECRAWL_API_URL": f"http://127.0.0.1:{cls.stub_port}/firecrawl/v2/search",
                "HUBBOT_TAVILY_API_URL": f"http://127.0.0.1:{cls.stub_port}/tavily/search",
            }
        )
        # Env fallbacks must never make the "not configured" assertions
        # environment dependent.
        env.pop("FIRECRAWL_API_KEY", None)
        env.pop("TAVILY_API_KEY", None)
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
            cls.stub.shutdown()
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop_broker()
        cls.stub.shutdown()
        cls.stub.server_close()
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
        # Every test starts with no web search keys and the default provider.
        _SearchStub.reset()
        status, payload, _ = self._request(
            "PUT",
            "/api/hubbot/config",
            {"web_search_provider": "firecrawl", "clear_firecrawl_api_key": True, "clear_tavily_api_key": True},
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
            with urllib.request.urlopen(req, timeout=30) as resp:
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

    def _save_keys(self, firecrawl: bool = True, tavily: bool = True, provider: str | None = None) -> None:
        patch: dict = {}
        if firecrawl:
            patch["firecrawl_api_key"] = FIRECRAWL_KEY
        if tavily:
            patch["tavily_api_key"] = TAVILY_KEY
        if provider is not None:
            patch["web_search_provider"] = provider
        status, payload, _ = self._request("PUT", "/api/hubbot/config", patch)
        self.assertEqual(status, 200, payload)

    def _calls(self) -> list[dict]:
        with _SearchStub.lock:
            return list(_SearchStub.calls)

    # --- 1) Config persistence + secret masking ----------------------------

    def test_get_config_defaults_to_firecrawl_without_keys(self) -> None:
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        config = payload["config"]
        self.assertEqual(config["web_search_provider"], "firecrawl")
        self.assertFalse(config["has_firecrawl_api_key"])
        self.assertEqual(config["firecrawl_api_key_hint"], "")
        self.assertFalse(config["has_tavily_api_key"])
        self.assertEqual(config["tavily_api_key_hint"], "")
        self.assertNotIn("firecrawl_api_key", config)
        self.assertNotIn("tavily_api_key", config)

    def test_put_persists_provider_and_masks_keys(self) -> None:
        status, payload, raw = self._request(
            "PUT",
            "/api/hubbot/config",
            {"web_search_provider": "  Tavily ", "firecrawl_api_key": FIRECRAWL_KEY, "tavily_api_key": TAVILY_KEY},
        )
        self.assertEqual(status, 200, payload)
        self.assertNotIn(FIRECRAWL_KEY, raw)
        self.assertNotIn(TAVILY_KEY, raw)
        config = payload["config"]
        self.assertEqual(config["web_search_provider"], "tavily")
        self.assertTrue(config["has_firecrawl_api_key"])
        self.assertEqual(config["firecrawl_api_key_hint"], f"{FIRECRAWL_KEY[:4]}••••{FIRECRAWL_KEY[-4:]}")
        self.assertTrue(config["has_tavily_api_key"])
        self.assertEqual(config["tavily_api_key_hint"], f"{TAVILY_KEY[:4]}••••{TAVILY_KEY[-4:]}")
        self.assertNotIn("firecrawl_api_key", config)
        self.assertNotIn("tavily_api_key", config)

        status, payload, raw = self._request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        self.assertNotIn(FIRECRAWL_KEY, raw)
        self.assertNotIn(TAVILY_KEY, raw)
        self.assertEqual(payload["config"]["web_search_provider"], "tavily")
        self.assertTrue(payload["config"]["has_firecrawl_api_key"])
        self.assertTrue(payload["config"]["has_tavily_api_key"])

    def test_blank_key_keeps_and_clear_flags_wipe_each_key(self) -> None:
        self._save_keys()
        status, payload, _ = self._request(
            "PUT", "/api/hubbot/config", {"firecrawl_api_key": "", "tavily_api_key": "   "}
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["config"]["has_firecrawl_api_key"])
        self.assertTrue(payload["config"]["has_tavily_api_key"])

        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"clear_firecrawl_api_key": True})
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["config"]["has_firecrawl_api_key"])
        self.assertEqual(payload["config"]["firecrawl_api_key_hint"], "")
        self.assertTrue(payload["config"]["has_tavily_api_key"])

        status, payload, _ = self._request("PUT", "/api/hubbot/config", {"clear_tavily_api_key": True})
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["config"]["has_tavily_api_key"])
        self.assertEqual(payload["config"]["tavily_api_key_hint"], "")

    def test_put_invalid_web_search_provider_returns_400(self) -> None:
        for bad in ["bing", "", 3, None, True]:
            status, payload, _ = self._request("PUT", "/api/hubbot/config", {"web_search_provider": bad})
            self.assertEqual(status, 400, f"{bad!r}: {payload}")
            self.assertIn("web_search_provider must be one of firecrawl, tavily", payload.get("message", ""))
        status, payload, _ = self._request("GET", "/api/hubbot/config")
        self.assertEqual(payload["config"]["web_search_provider"], "firecrawl")

    # --- 2) Search proxy + failover -----------------------------------------

    def test_default_provider_is_firecrawl_with_normalized_results(self) -> None:
        self._save_keys()
        _SearchStub.responses = {"firecrawl": (200, FIRECRAWL_OBJECT_PAYLOAD), "tavily": (200, TAVILY_PAYLOAD)}
        status, payload, raw = self._request("POST", "/api/hubbot/search", {"query": "  peers bridge  "})
        self.assertEqual(status, 200, payload)
        self.assertNotIn(FIRECRAWL_KEY, raw)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["provider"], "firecrawl")
        self.assertFalse(payload["fallback_used"])
        self.assertEqual(payload["query"], "peers bridge")
        results = payload["results"]
        self.assertEqual(len(results), 2)
        self.assertEqual(
            results[0], {"title": "Firecrawl Web One", "url": "https://example.com/one", "snippet": "first web hit"}
        )
        self.assertEqual(len(results[1]["snippet"]), 400)

        calls = self._calls()
        self.assertEqual([call["provider"] for call in calls], ["firecrawl"])
        self.assertEqual(calls[0]["path"], "/firecrawl/v2/search")
        self.assertEqual(calls[0]["auth"], f"Bearer {FIRECRAWL_KEY}")
        self.assertEqual(calls[0]["body"], {"query": "peers bridge", "limit": 5, "sources": ["web"]})

    def test_firecrawl_array_payload_news_topic_and_limit_clamp(self) -> None:
        self._save_keys(tavily=False)
        array_payload = {
            "success": True,
            "data": [{"title": f"Item {i}", "url": f"https://example.com/{i}", "snippet": f"s{i}"} for i in range(15)],
        }
        _SearchStub.responses = {"firecrawl": (200, array_payload)}
        status, payload, _ = self._request(
            "POST", "/api/hubbot/search", {"query": "news query", "limit": 99, "topic": "NEWS"}
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["provider"], "firecrawl")
        self.assertEqual(len(payload["results"]), 10)
        self.assertEqual(payload["results"][0]["snippet"], "s0")
        self.assertEqual(self._calls()[0]["body"], {"query": "news query", "limit": 10, "sources": ["news"]})

    def test_firecrawl_failure_falls_back_to_tavily(self) -> None:
        self._save_keys()
        for failing_status in (429, 500):
            _SearchStub.reset()
            _SearchStub.responses = {
                "firecrawl": (failing_status, {"error": "rate limited"}),
                "tavily": (200, TAVILY_PAYLOAD),
            }
            status, payload, raw = self._request(
                "POST", "/api/hubbot/search", {"query": "fallback please", "limit": 0}
            )
            self.assertEqual(status, 200, f"{failing_status}: {payload}")
            self.assertNotIn(FIRECRAWL_KEY, raw)
            self.assertNotIn(TAVILY_KEY, raw)
            self.assertEqual(payload["provider"], "tavily")
            self.assertTrue(payload["fallback_used"])
            self.assertEqual(payload["answer"], "Tavily short answer")
            self.assertEqual(
                payload["results"][0],
                {"title": "Tavily One", "url": "https://tavily.example/one", "snippet": "tavily content one"},
            )
            calls = self._calls()
            self.assertEqual([call["provider"] for call in calls], ["firecrawl", "tavily"])
            self.assertEqual(calls[1]["auth"], f"Bearer {TAVILY_KEY}")
            self.assertEqual(
                calls[1]["body"],
                {
                    "query": "fallback please",
                    "max_results": 1,
                    "topic": "general",
                    "search_depth": "basic",
                    "include_answer": True,
                },
            )

    def test_explicit_tavily_provider_is_called_first(self) -> None:
        self._save_keys()
        _SearchStub.responses = {"firecrawl": (200, FIRECRAWL_OBJECT_PAYLOAD), "tavily": (200, TAVILY_PAYLOAD)}
        status, payload, _ = self._request("POST", "/api/hubbot/search", {"query": "explicit", "provider": "tavily"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["provider"], "tavily")
        self.assertFalse(payload["fallback_used"])
        self.assertEqual([call["provider"] for call in self._calls()], ["tavily"])

    def test_configured_tavily_provider_is_tried_first(self) -> None:
        self._save_keys(provider="tavily")
        _SearchStub.responses = {"firecrawl": (200, FIRECRAWL_OBJECT_PAYLOAD), "tavily": (200, TAVILY_PAYLOAD)}
        status, payload, _ = self._request("POST", "/hubbot/search", {"query": "configured"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["provider"], "tavily")
        self.assertEqual([call["provider"] for call in self._calls()], ["tavily"])

    def test_no_fallback_without_second_key(self) -> None:
        self._save_keys(tavily=False)
        _SearchStub.responses = {"firecrawl": (500, {"error": "boom"}), "tavily": (200, TAVILY_PAYLOAD)}
        status, payload, raw = self._request("POST", "/api/hubbot/search", {"query": "single provider"})
        self.assertEqual(status, 502, payload)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "web_search_failed")
        self.assertNotIn(FIRECRAWL_KEY, raw)
        self.assertEqual([call["provider"] for call in self._calls()], ["firecrawl"])

    def test_all_providers_failing_returns_redacted_502(self) -> None:
        self._save_keys()
        _SearchStub.responses = {"firecrawl": (500, {"error": "down"}), "tavily": (503, {"error": "down"})}
        status, payload, raw = self._request("POST", "/api/hubbot/search", {"query": "everything down"})
        self.assertEqual(status, 502, payload)
        self.assertEqual(payload["error"], "web_search_failed")
        self.assertNotIn(FIRECRAWL_KEY, raw)
        self.assertNotIn(TAVILY_KEY, raw)
        self.assertEqual([attempt["provider"] for attempt in payload["attempts"]], ["firecrawl", "tavily"])

    def test_not_configured_returns_503(self) -> None:
        status, payload, _ = self._request("POST", "/api/hubbot/search", {"query": "no keys"})
        self.assertEqual(status, 503, payload)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "web_search_not_configured")
        self.assertTrue(payload.get("message"))
        self.assertEqual(self._calls(), [])

    def test_invalid_query_returns_400(self) -> None:
        self._save_keys()
        for body in ({"query": ""}, {"query": "   "}, {}, {"query": 42}, {"query": "x" * 501}):
            status, payload, _ = self._request("POST", "/api/hubbot/search", body)
            self.assertEqual(status, 400, f"{body!r}: {payload}")
        status, payload, _ = self._request("POST", "/api/hubbot/search", {"query": "ok", "provider": "bing"})
        self.assertEqual(status, 400, payload)
        self.assertEqual(self._calls(), [])


if __name__ == "__main__":
    unittest.main()
