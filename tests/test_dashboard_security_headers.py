"""Regression tests for dashboard security headers.

Spawns broker.remote-hub.ts with bun on a free port and a temp SQLite DB
(same pattern as tests/test_mcp_oauth.py) and checks that `serveDashboard`
responses carry anti-clickjacking / anti-sniffing headers on GET, HEAD and
304 revalidation. `frame-ancestors 'self'` / `SAMEORIGIN` (not 'none'/DENY)
is required because the dashboard embeds same-origin report/preview iframes.
"""
from __future__ import annotations

import os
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
TOKEN = "test-dashboard-security-headers-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class DashboardSecurityHeadersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.port = _free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        for key in ("CLAUDE_PEERS_PUBLIC_URL", "PEERS_PUBLIC_URL", "CLAUDE_PEERS_STALE_TIMEOUT_MS"):
            env.pop(key, None)
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(cls.port),
                "CLAUDE_PEERS_DB": str(Path(cls.tempdir.name) / "peers.db"),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "CLAUDE_PEERS_STALE_TIMEOUT_MS": "60000",
            }
        )
        cls.process = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 10
        while time.time() < deadline:
            if cls.process.poll() is not None:
                stdout, stderr = cls.process.communicate()
                cls.tempdir.cleanup()
                raise RuntimeError(f"broker exited early ({cls.process.returncode}): {stdout}\n{stderr}")
            try:
                urllib.request.urlopen(f"{cls.base_url}/health", timeout=0.2).read()
                return
            except Exception:
                time.sleep(0.05)
        cls._stop()
        raise RuntimeError("broker did not become healthy")

    @classmethod
    def _stop(cls) -> None:
        if cls.process.poll() is None:
            cls.process.terminate()
        try:
            cls.process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            cls.process.kill()
            cls.process.communicate()
        cls.tempdir.cleanup()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop()

    def _req(self, method: str, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
        req = urllib.request.Request(f"{self.base_url}{path}", method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()

    def _assert_security_headers(self, headers: dict[str, str]) -> None:
        csp = headers.get("content-security-policy", "")
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertNotIn("frame-ancestors 'none'", csp)
        self.assertEqual(headers.get("x-frame-options"), "SAMEORIGIN")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("referrer-policy"), "no-referrer")

    def test_get_dashboard_returns_html_with_security_headers(self) -> None:
        status, headers, body = self._req("GET", "/dashboard")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn(b"<html", body.lower())
        self._assert_security_headers(headers)

    def test_head_dashboard_has_security_headers(self) -> None:
        status, headers, body = self._req("HEAD", "/dashboard")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self._assert_security_headers(headers)

    def test_board_alias_has_security_headers(self) -> None:
        status, headers, _ = self._req("GET", "/board")
        self.assertEqual(status, 200)
        self._assert_security_headers(headers)

    def test_if_none_match_304_preserves_security_headers(self) -> None:
        status, headers, _ = self._req("GET", "/dashboard")
        self.assertEqual(status, 200)
        etag = headers.get("etag")
        self.assertTrue(etag, "dashboard response must carry an ETag")
        self.assertEqual(headers.get("cache-control"), "no-cache")
        status, headers304, body = self._req("GET", "/dashboard", {"If-None-Match": etag})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")
        self.assertEqual(headers304.get("etag"), etag)
        self._assert_security_headers(headers304)


if __name__ == "__main__":
    unittest.main()
