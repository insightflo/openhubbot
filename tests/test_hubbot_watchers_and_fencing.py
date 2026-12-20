"""Offline tests for HubBot URL watchers (T1) plus epoch/revision fencing.

Runs a real broker subprocess with no external network access. Watcher
fetches target a local stub HTTP server (private loopback allowed via
``CLAUDE_PEERS_WATCHERS_ALLOW_PRIVATE_HTTP=1``), the background watcher tick
and HubBot watchdog/routine timers are disabled, and no HubBot LLM provider
is configured, so unchanged checks stay zero-token. Fencing tests cover the
``shared_states`` revision counter (409 ``revision_conflict`` on stale
``expected_revision``) and the tasks ``expected_revision`` alias.
"""

from __future__ import annotations

import json
import os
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
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-watchers-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate: Any, timeout: float = 10.0, interval: float = 0.05, description: str = "condition") -> Any:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # noqa: BLE001 - retry loop
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}: {last_error}")


class StubWatchServer:
    """Local HTTP stub with a mutable body for watcher fetch targets."""

    def __init__(self, body: bytes, content_type: str = "application/json") -> None:
        self.body = body
        self.content_type = content_type
        self.request_count = 0
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                with outer.lock:
                    outer.request_count += 1
                    body = outer.body
                    content_type = outer.content_type
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"

    def set_body(self, body: bytes) -> None:
        with self.lock:
            self.body = body

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class BrokerTestCase(unittest.TestCase):
    """Boots a real broker subprocess with the HubBot sidecar absent."""

    env_overrides: dict[str, str] = {}
    env_removals: tuple[str, ...] = ()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                # Deterministic tests: every background loop is disabled.
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "CLAUDE_PEERS_WATCHERS_TICK_MS": "0",
            }
        )
        for key in (
            "HUBBOT_PROVIDER",
            "HUBBOT_AUTH_TYPE",
            "HUBBOT_MODEL",
            "HUBBOT_BASE_URL",
            "HUBBOT_API_KEY",
            "HUBBOT_RUNTIME",
            "HUBBOT_RUST_URL",
            # Never inherit a developer-shell private-HTTP escape into the
            # SSRF-guard test class.
            "CLAUDE_PEERS_ALLOW_PRIVATE_OG",
            "CLAUDE_PEERS_WATCHERS_ALLOW_PRIVATE_HTTP",
        ):
            env.pop(key, None)
        env.update(self.env_overrides)
        for key in self.env_removals:
            env.pop(key, None)
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._stub_servers: list[StubWatchServer] = []
        try:
            _wait_for(self._health_ok, timeout=15.0, description="broker health")
        except Exception:
            self.tearDown()
            raise

    def _health_ok(self) -> bool:
        if self.broker.poll() is not None:
            raise AssertionError("broker exited during startup")
        try:
            with urllib.request.urlopen(self.base + "/health", timeout=0.5) as resp:
                return resp.status == 200
        except OSError:
            return False

    def tearDown(self) -> None:
        for stub in self._stub_servers:
            stub.close()
        if self.broker.poll() is None:
            self.broker.terminate()
            try:
                self.broker.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                try:
                    self.broker.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
        self.tmp.cleanup()

    def stub_server(self, body: bytes, content_type: str = "application/json") -> StubWatchServer:
        stub = StubWatchServer(body, content_type)
        self._stub_servers.append(stub)
        return stub

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        status: int = 200,
        *,
        auth: bool = True,
        headers: dict[str, str] | None = None,
    ) -> Any:
        request_headers: dict[str, str] = {"Authorization": f"Bearer {TOKEN}"} if auth else {}
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        request_headers.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers=request_headers, method=method)
        try:
            response = urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            content = response.read()
            self.assertEqual(status, response.status, content)
        if (response.headers.get_content_type() or "").startswith("application/json") and content:
            return json.loads(content)
        return content

    def get(self, path: str, status: int = 200, **kwargs: Any) -> Any:
        return self.request("GET", path, status=status, **kwargs)

    def post(self, path: str, body: Any = None, status: int = 200, **kwargs: Any) -> Any:
        return self.request("POST", path, body=body, status=status, **kwargs)

    def patch(self, path: str, body: Any = None, status: int = 200, **kwargs: Any) -> Any:
        return self.request("PATCH", path, body=body, status=status, **kwargs)

    def delete(self, path: str, status: int = 200, **kwargs: Any) -> Any:
        return self.request("DELETE", path, status=status, **kwargs)


class WatchersAuthTests(BrokerTestCase):
    env_overrides = {"CLAUDE_PEERS_WATCHERS_ALLOW_PRIVATE_HTTP": "1"}

    def test_unauthenticated_watchers_endpoints_return_401(self) -> None:
        self.get("/api/hubbot/watchers", 401, auth=False)
        self.post("/api/hubbot/watchers", {"name": "x", "url": "https://example.com/"}, 401, auth=False)
        self.patch("/api/hubbot/watchers/1", {"enabled": False}, 401, auth=False)
        self.delete("/api/hubbot/watchers/1", 401, auth=False)
        self.post("/api/hubbot/watchers/1/check", None, 401, auth=False)


class WatchersLifecycleTests(BrokerTestCase):
    """CRUD shape, validation, clamping and the manual-check quiet loop."""

    env_overrides = {"CLAUDE_PEERS_WATCHERS_ALLOW_PRIVATE_HTTP": "1"}

    def test_create_validates_and_applies_defaults(self) -> None:
        stub = self.stub_server(b'{"tag_name": "v1.0.0"}')
        created = self.post(
            "/api/hubbot/watchers",
            {
                "name": "upstream",
                "url": f"{stub.base_url}/feed",
                "kind": "http_json",
                "json_path": "tag_name",
                "instruction": "새 릴리스를 대표님께 보고하세요.",
            },
            201,
        )
        self.assertTrue(created["ok"])
        watcher = created["watcher"]
        self.assertEqual(watcher["name"], "upstream")
        self.assertEqual(watcher["kind"], "http_json")
        self.assertEqual(watcher["json_path"], "tag_name")
        self.assertEqual(watcher["hub_id"], "default")
        self.assertEqual(watcher["room_id"], "direct:hubbot")
        self.assertEqual(watcher["target_bot_id"], "hubbot")
        self.assertEqual(watcher["interval_sec"], 600)
        self.assertTrue(watcher["enabled"])
        self.assertEqual(watcher["trigger_count"], 0)
        self.assertEqual(watcher["last_fingerprint"], "")
        self.assertEqual(watcher["instruction"], "새 릴리스를 대표님께 보고하세요.")

        # Empty list starts clean; the enabled filter keeps working.
        listed = self.get("/api/hubbot/watchers")
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["watchers"][0]["id"], watcher["id"])
        self.assertEqual(self.get("/api/hubbot/watchers?enabled=1")["count"], 1)
        self.assertEqual(self.get("/api/hubbot/watchers?enabled=0")["count"], 0)

        # Validation errors.
        self.post("/api/hubbot/watchers", {"url": "https://example.com/"}, 400)  # missing name
        self.post("/api/hubbot/watchers", {"name": "x"}, 400)  # missing url
        self.post(
            "/api/hubbot/watchers",
            {"name": "x", "url": f"{stub.base_url}/feed", "kind": "bogus"},
            400,
        )
        self.post(
            "/api/hubbot/watchers",
            {"name": "x", "url": f"{stub.base_url}/feed", "interval_sec": "abc"},
            400,
        )
        self.post("/api/hubbot/watchers", {"name": "x", "url": "ftp://example.com/feed"}, 400)
        self.post("/api/hubbot/watchers", {"name": "x", "url": "https://user:pw@example.com/feed"}, 400)
        self.get("/api/hubbot/watchers?enabled=maybe", 400)
        self.post("/api/hubbot/watchers/999/check", None, 404)
        self.patch("/api/hubbot/watchers/999", {"enabled": False}, 404)
        self.delete("/api/hubbot/watchers/999", 404)

    def test_interval_clamping_and_patch_delete(self) -> None:
        stub = self.stub_server(b"stable")
        # Test env (allow-private mode) clamps to [5, 86400].
        low = self.post(
            "/api/hubbot/watchers",
            {"name": "low", "url": f"{stub.base_url}/feed", "interval_sec": 1},
            201,
        )["watcher"]
        self.assertEqual(low["interval_sec"], 5)
        high = self.post(
            "/api/hubbot/watchers",
            {"name": "high", "url": f"{stub.base_url}/feed", "interval_sec": 99999999},
            201,
        )["watcher"]
        self.assertEqual(high["interval_sec"], 86400)

        patched = self.patch(
            f"/api/hubbot/watchers/{low['id']}",
            {"enabled": False, "interval_sec": 120, "instruction": "updated"},
        )
        self.assertTrue(patched["ok"])
        self.assertFalse(patched["watcher"]["enabled"])
        self.assertEqual(patched["watcher"]["interval_sec"], 120)
        self.assertEqual(patched["watcher"]["instruction"], "updated")

        deleted = self.delete(f"/api/hubbot/watchers/{low['id']}")
        self.assertTrue(deleted["ok"])
        self.assertEqual(deleted["deleted_id"], low["id"])
        self.assertEqual(self.get("/api/hubbot/watchers")["count"], 1)


class WatchersZeroTokenCheckTests(BrokerTestCase):
    """Baseline, quiet re-check and factual-delta trigger (0-token contract)."""

    env_overrides = {"CLAUDE_PEERS_WATCHERS_ALLOW_PRIVATE_HTTP": "1"}

    def test_baseline_quiet_check_then_trigger(self) -> None:
        stub = self.stub_server(b'{"tag_name": "v1.0.0", "id": 7}')
        created = self.post(
            "/api/hubbot/watchers",
            {
                "name": "releases",
                "url": f"{stub.base_url}/feed",
                "kind": "http_json",
                "json_path": "tag_name",
                "instruction": "새 버전이 나오면 요약해 주세요.",
            },
            201,
        )["watcher"]
        watcher_id = created["id"]
        check_path = f"/api/hubbot/watchers/{watcher_id}/check"

        # Check #1: first run records the baseline, no trigger.
        first = self.post(check_path)
        self.assertTrue(first["ok"])
        self.assertTrue(first["checked"])
        self.assertFalse(first["changed"])
        self.assertFalse(first["triggered"])
        self.assertTrue(first["fingerprint"])
        self.assertEqual(first["preview"], "v1.0.0")

        # Check #2: same body stays completely quiet (0-token contract).
        second = self.post(check_path)
        self.assertTrue(second["ok"])
        self.assertTrue(second["checked"])
        self.assertFalse(second["changed"])
        self.assertFalse(second["triggered"])
        self.assertEqual(second["fingerprint"], first["fingerprint"])
        self.assertEqual(second["preview"], "v1.0.0")
        listing = self.get("/api/hubbot/watchers")
        quiet = listing["watchers"][0]
        self.assertEqual(quiet["trigger_count"], 0)
        self.assertIsNone(quiet["last_triggered_at"])
        self.assertEqual(quiet["last_error"], "")
        # Only the watcher's own fetches hit the stub: no sidecar, no LLM.
        self.assertLessEqual(stub.request_count, 2)
        self.assertGreaterEqual(stub.request_count, 2)

        # Check #3: mutated JSON fires exactly one trigger.
        stub.set_body(b'{"tag_name": "v1.1.0", "id": 7}')
        third = self.post(check_path)
        self.assertTrue(third["ok"])
        self.assertTrue(third["checked"])
        self.assertTrue(third["changed"])
        self.assertTrue(third["triggered"])
        self.assertNotEqual(third["fingerprint"], first["fingerprint"])
        self.assertEqual(third["preview"], "v1.1.0")

        after = self.get("/api/hubbot/watchers")["watchers"][0]
        self.assertEqual(after["trigger_count"], 1)
        self.assertEqual(after["last_fingerprint"], third["fingerprint"])
        self.assertEqual(after["last_preview"], "v1.1.0")
        self.assertIsNotNone(after["last_triggered_at"])
        self.assertEqual(after["last_status"], 200)
        self.assertEqual(stub.request_count, 3)

        # A further unchanged check never re-triggers.
        fourth = self.post(check_path)
        self.assertFalse(fourth["changed"])
        self.assertFalse(fourth["triggered"])
        self.assertEqual(self.get("/api/hubbot/watchers")["watchers"][0]["trigger_count"], 1)

    def test_http_hash_kind_hashes_normalized_body(self) -> None:
        stub = self.stub_server(b"alpha\nbeta\n", content_type="text/plain")
        created = self.post(
            "/api/hubbot/watchers",
            {"name": "hash", "url": f"{stub.base_url}/feed", "kind": "http_hash"},
            201,
        )["watcher"]
        check_path = f"/api/hubbot/watchers/{created['id']}/check"
        baseline = self.post(check_path)
        self.assertFalse(baseline["changed"])

        # Cosmetic whitespace-only changes never trigger (normalized body).
        stub.set_body(b"alpha\r\nbeta\r\n\r\n\r\n")
        quiet = self.post(check_path)
        self.assertFalse(quiet["changed"])
        self.assertFalse(quiet["triggered"])

        stub.set_body(b"alpha\ngamma\n")
        changed = self.post(check_path)
        self.assertTrue(changed["changed"])
        self.assertTrue(changed["triggered"])

    def test_rss_atom_and_github_kinds(self) -> None:
        feed = (
            b'<?xml version="1.0"?><rss version="2.0"><channel><title>demo</title>'
            b"<item><guid>feed-42</guid><title>First &amp; item</title></item>"
            b"<item><guid>feed-41</guid><title>Older</title></item></channel></rss>"
        )
        stub = self.stub_server(feed, content_type="application/rss+xml")
        created = self.post(
            "/api/hubbot/watchers",
            {"name": "rss", "url": f"{stub.base_url}/feed", "kind": "rss_atom"},
            201,
        )["watcher"]
        result = self.post(f"/api/hubbot/watchers/{created['id']}/check")
        self.assertTrue(result["checked"])
        self.assertFalse(result["changed"])
        self.assertIn("feed-42", result["preview"])
        self.assertIn("First & item", result["preview"])

    def test_check_failure_records_error_without_trigger(self) -> None:
        stub = self.stub_server(b'{"tag_name": "v1.0.0"}')
        created = self.post(
            "/api/hubbot/watchers",
            {"name": "dead", "url": f"{stub.base_url}/feed", "kind": "http_json", "json_path": "tag_name"},
            201,
        )["watcher"]
        check_path = f"/api/hubbot/watchers/{created['id']}/check"
        baseline = self.post(check_path)
        self.assertTrue(baseline["ok"])

        # Stub goes away: the fetch failure is recorded, never a trigger.
        stub.close()
        self._stub_servers.remove(stub)
        failed = self.post(check_path)
        self.assertFalse(failed["ok"])
        self.assertFalse(failed["checked"])
        self.assertFalse(failed["changed"])
        self.assertFalse(failed["triggered"])
        self.assertTrue(failed["error"])
        row = self.get("/api/hubbot/watchers")["watchers"][0]
        self.assertEqual(row["trigger_count"], 0)
        self.assertTrue(row["last_error"])
        self.assertEqual(row["last_fingerprint"], baseline["fingerprint"])


class WatchersSsrfGuardTests(BrokerTestCase):
    """Loopback/private targets are rejected without the test-mode escape."""

    def test_create_rejects_private_loopback_url(self) -> None:
        for url in (
            "http://127.0.0.1/x",
            "http://localhost/x",
            "http://10.0.0.5/x",
            "http://192.168.1.10/x",
            "http://[::1]/x",
        ):
            with self.subTest(url=url):
                body = {"name": "ssrf", "url": url}
                result = self.post("/api/hubbot/watchers", body, 400)
                self.assertEqual(result["error"], "invalid_request")

    def test_patch_rejects_private_loopback_url(self) -> None:
        # A watcher already stored against a public URL cannot be re-pointed
        # at a private target either. The row is seeded straight into SQLite so
        # this test never needs outbound DNS for the original URL.
        import sqlite3

        now = "2026-01-01T00:00:00.000Z"
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            cur = conn.execute(
                "INSERT INTO hubbot_watchers"
                " (hub_id, name, url, kind, json_path, interval_sec, enabled, room_id,"
                "  target_bot_id, instruction, created_at, updated_at)"
                " VALUES ('default', 'public', 'https://example.com/feed', 'http_hash', '',"
                " 600, 1, 'direct:hubbot', 'hubbot', '', ?, ?)",
                (now, now),
            )
            watcher_id = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
        result = self.patch(
            f"/api/hubbot/watchers/{watcher_id}",
            {"url": "http://127.0.0.1/x"},
            400,
        )
        self.assertEqual(result["error"], "invalid_request")


class SharedStateRevisionFencingTests(BrokerTestCase):
    def test_patch_increments_revision_and_fences_stale_expected_revision(self) -> None:
        created = self.post(
            "/api/shared-states",
            {"topic": "watcher rollout", "summary": "phase 1 started", "bot_id": "hub"},
            201,
        )
        state = created["state"]
        self.assertEqual(state["revision"], 1)
        state_id = state["id"]

        # Plain PATCH (no expected_revision): backward compatible, increments.
        bumped = self.patch(f"/api/shared-states/{state_id}", {"summary": "phase 1 done"})
        self.assertEqual(bumped["state"]["revision"], 2)

        # Stale expected_revision is rejected with 409 revision_conflict.
        stale = self.patch(
            f"/api/shared-states/{state_id}",
            {"summary": "stale write", "expected_revision": 1},
            409,
        )
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["error"], "revision_conflict")
        self.assertEqual(stale["current_revision"], 2)
        self.assertEqual(stale["expected_revision"], 1)
        # The rejected write must not land.
        unchanged = self.get("/api/shared-states?active_only=0")
        self.assertEqual(unchanged["states"][0]["summary"], "phase 1 done")
        self.assertEqual(unchanged["states"][0]["revision"], 2)

        # Matching expected_revision succeeds and increments again.
        matching = self.patch(
            f"/api/shared-states/{state_id}",
            {"summary": "phase 2", "expected_revision": 2},
        )
        self.assertEqual(matching["state"]["revision"], 3)

        # Non-integer expected_revision is a validation error.
        self.patch(
            f"/api/shared-states/{state_id}",
            {"summary": "x", "expected_revision": "two"},
            400,
        )

    def test_patch_unknown_shared_state_returns_404(self) -> None:
        self.patch("/api/shared-states/9999", {"summary": "x"}, 404)


class TaskExpectedRevisionAliasTests(BrokerTestCase):
    def test_patch_task_accepts_expected_revision_alias_and_fences(self) -> None:
        created = self.post("/api/tasks", {"title": "fencing alias test"}, 201)
        task = created["task"]
        task_id = task["id"]
        self.assertEqual(task["version"], 1)
        self.assertEqual(task["revision"], 1)

        # GET exposes revision alongside version.
        fetched = self.get(f"/api/tasks/{task_id}")
        self.assertEqual(fetched["task"]["revision"], fetched["task"]["version"])

        # Alias accepted: expected_revision echoes the fenced revision.
        patched = self.patch(
            f"/api/tasks/{task_id}",
            {"status": "in_progress", "expected_revision": 1},
        )
        self.assertEqual(patched["revision"], 2)
        self.assertEqual(patched["version"], 2)

        # Stale expected_revision (both alias and canonical field) -> 409.
        stale_alias = self.patch(
            f"/api/tasks/{task_id}",
            {"status": "review", "expected_revision": 1},
            409,
        )
        self.assertFalse(stale_alias["ok"])
        self.assertEqual(stale_alias["error"], "version_conflict")
        self.assertEqual(stale_alias["current_revision"], 2)
        stale_canonical = self.patch(
            f"/api/tasks/{task_id}",
            {"status": "review", "expected_version": 1},
            409,
        )
        self.assertEqual(stale_canonical["error"], "version_conflict")

        # Matching revision succeeds; omitted field stays backward compatible.
        matching = self.patch(
            f"/api/tasks/{task_id}",
            {"status": "review", "expected_revision": 2},
        )
        self.assertEqual(matching["revision"], 3)
        legacy = self.patch(f"/api/tasks/{task_id}", {"status": "in_progress"})
        self.assertEqual(legacy["revision"], 4)
        self.assertEqual(legacy["status"], "in_progress")

        # Invalid alias value is a validation error.
        self.patch(f"/api/tasks/{task_id}", {"expected_revision": 0}, 400)


if __name__ == "__main__":
    unittest.main()
