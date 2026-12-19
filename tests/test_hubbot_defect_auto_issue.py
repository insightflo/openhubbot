"""End-to-end + mocked tests for the HubBot runtime defect auto-issue pipeline.

Covers the broker-side ``hubbot_defect_reports`` ledger exposed under
``/api/hubbot/internal/report-defect`` and ``/api/hubbot/defects`` (secret
redaction, fingerprint dedup, background GitHub REST filing) plus the
``scripts/github_auto_issue.py sync-hub-defects`` CLI (dry-run and a mocked
end-to-end sync that PATCHes a real local broker with a faked ``gh``).

Everything runs offline: brokers are local Bun subprocesses with isolated
temporary databases and the GitHub REST API is a local mock HTTP server.
"""

from __future__ import annotations

import io
import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
SCRIPTS_DIR = REPO_ROOT / "scripts"
TOKEN = "test-hubbot-defect-token"

sys.path.insert(0, str(SCRIPTS_DIR))
import github_auto_issue as auto_issue  # noqa: E402

# Secrets that must never survive into the SQLite ledger or a GitHub issue.
OPENAI_STYLE_KEY = "sk-abcdefghijklmnop123456"
BEARER_SECRET = "AbCdEf1234567890"
ENV_SECRET = "hunter2secret"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate: Callable[[], Any], timeout: float = 15.0,
              interval: float = 0.05, description: str = "condition"):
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


class MockGitHubApi:
    """Local GitHub REST API double recording issue-creation requests."""

    def __init__(self, status: int = 201) -> None:
        self.status = status
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError:
                    body = {"raw": raw}
                with outer.lock:
                    outer.requests.append({
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    })
                status = outer.status
                payload = ({"number": 77,
                            "html_url": "https://github.com/insightflo/openhubbot/issues/77"}
                           if status == 201 else {"message": "mock failure"})
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class FakeGh:
    """In-process ``gh`` double: records argv calls, serves canned JSON."""

    def __init__(self, issues: list[dict[str, Any]] | None = None) -> None:
        self.issues = issues if issues is not None else []
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, args, stdin: str | None = None) -> str:
        args = [str(a) for a in args]
        self.calls.append((args, stdin))
        head = args[:2]
        if head == ["issue", "list"]:
            return json.dumps(self.issues)
        if head == ["issue", "create"]:
            return "https://github.com/insightflo/openhubbot/issues/99\n"
        if head == ["issue", "comment"]:
            return "https://github.com/insightflo/openhubbot/issues/99#issuecomment-1\n"
        return ""

    def creates(self) -> list[list[str]]:
        return [args for args, _ in self.calls if args[:2] == ["issue", "create"]]

    def create_bodies(self) -> list[str]:
        return [stdin for args, stdin in self.calls
                if args[:2] == ["issue", "create"] and stdin is not None]


def labels_of_call(args: list[str]) -> list[str]:
    return [value for flag, value in zip(args, args[1:])
            if flag in ("--label", "--add-label")]


class BrokerProcessTestCase(unittest.TestCase):
    """Base: one isolated Bun broker subprocess per test."""

    extra_env: dict[str, str] = {}

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update({
            "CLAUDE_PEERS_PORT": str(self.port),
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_DB": str(self.db_path),
            "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
            "PEERS_UNANSWERED_THRESHOLD_MS": "1",
            "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
            "HUBBOT_ROUTINE_INTERVAL_MS": "0",
            "PEERS_SCHEDULE_WAKEUP_INTERVAL_MS": "0",
        })
        # Never leak a real provider key or GitHub token into a test run.
        for key in (
            "HUBBOT_PROVIDER", "HUBBOT_AUTH_TYPE", "HUBBOT_MODEL", "HUBBOT_BASE_URL",
            "HUBBOT_API_KEY", "HUBBOT_RUNTIME", "HUBBOT_RUST_URL", "HUBBOT_RUST_TIMEOUT_MS",
            "GITHUB_TOKEN", "GH_TOKEN", "GITHUB_API_URL", "GITHUB_ISSUE_REPO",
        ):
            env.pop(key, None)
        env.update(self.extra_env)
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(self._health_ok, timeout=15.0, description="broker health")
        except Exception:
            self._stop_broker()
            self.tmp.cleanup()
            raise

    def tearDown(self) -> None:
        self._stop_broker()
        self.tmp.cleanup()

    def _stop_broker(self) -> None:
        if getattr(self, "broker", None) is not None and self.broker.poll() is None:
            self.broker.terminate()
            try:
                self.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait(timeout=2)

    def _health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = TOKEN,
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            exc.close()
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return status, payload

    def sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def report_defect(self, **overrides: Any) -> tuple[int, dict[str, Any]]:
        body: dict[str, Any] = {
            "source": "hubbot-tool-error",
            "tool_name": "send_message",
            "summary": "target bot could not be resolved",
            "detail": "room general: peer id unknown",
        }
        body.update(overrides)
        return self.request("POST", "/api/hubbot/internal/report-defect", body)

    def defects(self, query: str = "") -> list[dict[str, Any]]:
        status, payload = self.request("GET", f"/api/hubbot/defects{query}")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"))
        return payload.get("defects") or []


# ---------------------------------------------------------------------------
# POST /api/hubbot/internal/report-defect: redaction + dedup
# ---------------------------------------------------------------------------

class ReportDefectRouteTest(BrokerProcessTestCase):
    def test_redacts_secrets_before_persisting(self) -> None:
        status, payload = self.report_defect(
            source="hubbot-system-block",
            tool_name="record_shared_state",
            summary=f"schema rejected token {OPENAI_STYLE_KEY}",
            detail=(f"api_key={ENV_SECRET}\nAuthorization: Bearer {BEARER_SECRET}\n"
                    "hub token follows\nplain context line"),
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"))
        self.assertFalse(payload.get("deduplicated"))
        defect = payload.get("defect") or {}
        self.assertEqual(defect.get("status"), "pending")
        self.assertEqual(defect.get("occurrences"), 1)
        self.assertIn("***", defect.get("summary", ""))
        self.assertNotIn(OPENAI_STYLE_KEY, defect.get("summary", ""))
        self.assertIn("***REDACTED***", defect.get("detail", ""))
        # The hub bearer token itself must be scrubbed too.
        self.assertNotIn(TOKEN, defect.get("detail", ""))

        rows = self.sqlite_all("SELECT summary, detail FROM hubbot_defect_reports")
        blob = json.dumps(rows)
        for secret in (OPENAI_STYLE_KEY, ENV_SECRET, BEARER_SECRET, TOKEN):
            self.assertNotIn(secret, blob)
        self.assertIn("plain context line", rows[0][1])

    def test_fingerprint_dedup_increments_occurrences(self) -> None:
        first = self.report_defect(summary="loop guard fired")
        self.assertFalse(first[1].get("deduplicated"))
        second = self.report_defect(summary="loop guard fired", detail="recurrence detail")
        self.assertEqual(second[0], 200)
        self.assertTrue(second[1].get("deduplicated"))
        defect = second[1].get("defect") or {}
        self.assertEqual(defect.get("occurrences"), 2)
        self.assertEqual(defect.get("detail"), "recurrence detail")
        self.assertEqual(first[1].get("defect", {}).get("fingerprint"), defect.get("fingerprint"))
        self.assertRegex(str(defect.get("fingerprint")),
                         r"^hubbot-defect:hubbot-tool-error:send_message:[0-9a-f]{12}$")

        rows = self.sqlite_all("SELECT id, occurrences FROM hubbot_defect_reports")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], 2)

        # Different (source, tool, summary) → distinct fingerprint row.
        self.report_defect(source="hubbot-target-unknown", summary="loop guard fired")
        rows = self.sqlite_all("SELECT fingerprint FROM hubbot_defect_reports")
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0][0], rows[1][0])

    def test_bounds_and_validates_input(self) -> None:
        status, _ = self.report_defect(source="", summary="x")
        self.assertEqual(status, 400)
        status, _ = self.report_defect(summary="")
        self.assertEqual(status, 400)
        status, payload = self.report_defect(summary="x" * 500)
        self.assertEqual(status, 200)
        self.assertLessEqual(len(payload["defect"]["summary"]), 240)
        status, payload = self.report_defect(detail="y" * 5000)
        self.assertEqual(status, 200)
        self.assertLessEqual(len(payload["defect"]["detail"]), 4000)
        status, _ = self.request("POST", "/api/hubbot/internal/report-defect",
                                 {"source": "bad source!", "summary": "x"})
        self.assertEqual(status, 400)

    def test_requires_auth(self) -> None:
        status, _ = self.request(
            "POST", "/api/hubbot/internal/report-defect",
            {"source": "hubbot-tool-error", "summary": "x"}, token=None)
        self.assertEqual(status, 401)


# ---------------------------------------------------------------------------
# GET /api/hubbot/defects + PATCH /api/hubbot/defects/:id
# ---------------------------------------------------------------------------

class DefectsListPatchRouteTest(BrokerProcessTestCase):
    def test_list_filters_by_status_and_validates(self) -> None:
        self.report_defect(summary="alpha")
        self.report_defect(source="hubbot-system-block", summary="beta")
        self.report_defect(source="hubbot-target-unknown", summary="gamma")
        defects = self.defects()
        self.assertEqual(len(defects), 3)
        for defect in defects:
            self.assertEqual(defect.get("status"), "pending")

        target = next(d for d in defects if d["summary"] == "alpha")
        status, payload = self.request("PATCH", f"/api/hubbot/defects/{target['id']}",
                                       {"status": "resolved"})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"))
        self.assertEqual(payload["defect"]["status"], "resolved")

        self.assertEqual(len(self.defects("?status=pending")), 2)
        resolved = self.defects("?status=resolved")
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0]["summary"], "alpha")

        status, payload = self.request("GET", "/api/hubbot/defects?status=bogus")
        self.assertEqual(status, 400, payload)

    def test_patch_marks_filed_with_issue_fields(self) -> None:
        self.report_defect(summary="needs filing")
        defect = self.defects()[0]
        patch = {
            "status": "filed",
            "github_issue_number": 42,
            "github_issue_url": "https://github.com/insightflo/openhubbot/issues/42",
        }
        status, payload = self.request("PATCH", f"/api/hubbot/defects/{defect['id']}", patch)
        self.assertEqual(status, 200, payload)
        filed = payload["defect"]
        self.assertEqual(filed["status"], "filed")
        self.assertEqual(filed["github_issue_number"], 42)
        self.assertEqual(filed["github_issue_url"], patch["github_issue_url"])
        self.assertGreaterEqual(filed["updated_at"], defect["updated_at"])

        # Filing surfaces the ledger row under ?status=filed for sync audits.
        filed_list = self.defects("?status=filed")
        self.assertEqual(len(filed_list), 1)
        self.assertEqual(filed_list[0]["github_issue_number"], 42)

    def test_patch_rejects_bad_input_and_404(self) -> None:
        self.report_defect(summary="validator target")
        defect = self.defects()[0]
        status, payload = self.request("PATCH", f"/api/hubbot/defects/{defect['id']}",
                                       {"status": "nope"})
        self.assertEqual(status, 400, payload)
        status, payload = self.request("PATCH", f"/api/hubbot/defects/{defect['id']}",
                                       {"github_issue_number": -3})
        self.assertEqual(status, 400, payload)
        status, payload = self.request("PATCH", f"/api/hubbot/defects/{defect['id']}",
                                       {"github_issue_url": "http://evil.example/1"})
        self.assertEqual(status, 400, payload)
        status, payload = self.request("PATCH", f"/api/hubbot/defects/{defect['id']}",
                                       {"github_issue_number": None})
        self.assertEqual(status, 200, payload)
        status, payload = self.request("PATCH", "/api/hubbot/defects/999999", {"status": "filed"})
        self.assertEqual(status, 404, payload)

    def test_client_direct_alias_routes(self) -> None:
        status, payload = self.request("POST", "/hubbot/internal/report-defect",
                                       {"source": "hubbot-tool-error", "summary": "alias probe"})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"))
        status, payload = self.request("GET", "/hubbot/defects")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload.get("defects") or []), 1)
        defect_id = payload["defects"][0]["id"]
        status, payload = self.request("PATCH", f"/hubbot/defects/{defect_id}",
                                       {"status": "filed", "github_issue_number": 7,
                                        "github_issue_url": "https://github.com/insightflo/openhubbot/issues/7"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["defect"]["status"], "filed")


# ---------------------------------------------------------------------------
# Background GitHub REST filing (mock api.github.com)
# ---------------------------------------------------------------------------

class BackgroundGitHubFilingTest(BrokerProcessTestCase):
    def setUp(self) -> None:
        self.github = MockGitHubApi()
        # extra_env is read by the shared broker bootstrap below.
        self.extra_env = {
            "GITHUB_TOKEN": "gh-test-token-1234567890",
            "GITHUB_API_URL": self.github.base_url,
            "GITHUB_ISSUE_REPO": "insightflo/openhubbot",
        }
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()
        self.github.close()

    def test_new_defect_is_filed_in_background(self) -> None:
        status, payload = self.request("POST", "/api/hubbot/internal/report-defect", {
            "source": "hubbot-system-block",
            "tool_name": "send_message",
            "summary": f"schema mismatch api_key={ENV_SECRET}",
            "detail": f"Bearer {BEARER_SECRET} in response",
        })
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["defect"]["status"], "pending")

        filed = _wait_for(
            lambda: (self.request("GET", "/api/hubbot/defects?status=filed")[1]
                     .get("defects") or [None])[0],
            timeout=8.0, description="defect filed via mock GitHub",
        )
        self.assertEqual(filed["github_issue_number"], 77)
        self.assertEqual(filed["github_issue_url"],
                         "https://github.com/insightflo/openhubbot/issues/77")

        with self.github.lock:
            requests = list(self.github.requests)
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request["path"], "/repos/insightflo/openhubbot/issues")
        self.assertEqual(request["headers"].get("authorization"), "Bearer gh-test-token-1234567890")
        self.assertEqual(request["body"].get("labels"),
                         ["bug", "hubbot-defect", "auto-reported"])
        self.assertIn("hubbot-defect:hubbot-system-block:send_message:",
                      request["body"].get("body", ""))
        blob = json.dumps(request["body"])
        for secret in (ENV_SECRET, BEARER_SECRET):
            self.assertNotIn(secret, blob)

    def test_dedup_never_files_a_second_issue(self) -> None:
        body = {"source": "hubbot-tool-error", "tool_name": "list_rooms",
                "summary": "auth loop detected", "detail": "retry storm"}
        first = self.request("POST", "/api/hubbot/internal/report-defect", body)
        self.assertEqual(first[0], 200)
        _wait_for(lambda: (self.request("GET", "/api/hubbot/defects?status=filed")[1]
                           .get("defects") or [None])[0],
                  timeout=8.0, description="first defect filed")
        # A repeat (dedup path) never files a second issue.
        second = self.request("POST", "/api/hubbot/internal/report-defect", body)
        self.assertEqual(second[0], 200)
        self.assertTrue(second[1]["deduplicated"])
        time.sleep(0.5)
        with self.github.lock:
            self.assertEqual(len(self.github.requests), 1)


class FilingDisabledWithoutTokenTest(BrokerProcessTestCase):
    def test_no_token_no_filing_no_crash(self) -> None:
        status, payload = self.report_defect(summary="no token configured")
        self.assertEqual(status, 200, payload)
        # Nothing to file against; row stays pending (env popped GITHUB_TOKEN/GH_TOKEN).
        self.assertEqual(payload["defect"]["status"], "pending")
        self.assertEqual(len(self.defects("?status=pending")), 1)


# ---------------------------------------------------------------------------
# Actionable task_id error (HubBot must not loop guessing IDs)
# ---------------------------------------------------------------------------

class ScheduleTaskIdErrorTest(BrokerProcessTestCase):
    def test_missing_task_id_error_explains_auto_create(self) -> None:
        status, payload = self.request("POST", "/api/schedules", {
            "bot_id": "hubbot",
            "theme": "defect probe",
            "title": "defect probe",
            "why": "verify actionable task_id error",
            "scheduled_at": "2027-01-15T06:00:00Z",
            "task_id": 999999,
        })
        self.assertEqual(status, 400, payload)
        message = str(payload.get("message") or "")
        self.assertIn("task_id must reference an existing task", message)
        self.assertIn("omit task_id to auto-create a linked task", message)


# ---------------------------------------------------------------------------
# sync-hub-defects against a live local broker (only `gh` is faked)
# ---------------------------------------------------------------------------

class SyncHubDefectsLiveHubTest(BrokerProcessTestCase):
    def _seed_pending(self) -> None:
        self.report_defect(source="hubbot-tool-error", tool_name="send_message",
                           summary="peer id unknown in room", detail=f"api_key={ENV_SECRET}")
        self.report_defect(source="hubbot-system-block", tool_name="record_shared_state",
                           summary="ledger schema drift")

    def test_mocked_end_to_end_sync(self) -> None:
        self._seed_pending()
        pending = self.defects("?status=pending")
        self.assertEqual(len(pending), 2)

        gh = FakeGh()
        result = auto_issue.sync_hub_defects(
            hub_url=self.base, hub_token=TOKEN, repo="insightflo/openhubbot", runner=gh)
        self.assertEqual(result["action"], "synced")
        self.assertEqual(result["pending"], 2)
        self.assertEqual(len(result["results"]), 2)
        for entry in result["results"]:
            self.assertTrue(entry["patched"], entry)
            self.assertEqual(entry["issue_url"],
                             "https://github.com/insightflo/openhubbot/issues/99")

        creates = gh.creates()
        self.assertEqual(len(creates), 2)
        for args in creates:
            labels = labels_of_call(args)
            self.assertIn("bug", labels)
            self.assertIn("hubbot-defect", labels)
            self.assertIn("auto-reported", labels)
            self.assertIn("runtime-error", labels)
        blob = "\n".join(gh.create_bodies())
        self.assertNotIn(ENV_SECRET, blob)
        self.assertIn("hubbot_defect_reports #", blob)
        self.assertIn("occurrences:", blob)

        filed = self.defects("?status=filed")
        self.assertEqual(len(filed), 2)
        for row in filed:
            self.assertEqual(row["github_issue_number"], 99)
            self.assertEqual(row["github_issue_url"],
                             "https://github.com/insightflo/openhubbot/issues/99")
        self.assertEqual(len(self.defects("?status=pending")), 0)

    def test_dry_run_leaves_ledger_untouched(self) -> None:
        self._seed_pending()
        gh = FakeGh()
        result = auto_issue.sync_hub_defects(
            hub_url=self.base, hub_token=TOKEN, dry_run=True, runner=gh)
        self.assertEqual(result["action"], "dry-run")
        self.assertEqual(result["pending"], 2)
        self.assertEqual(gh.calls, [])
        self.assertEqual(len(self.defects("?status=pending")), 2)
        self.assertEqual(len(self.defects("?status=filed")), 0)
        for entry in result["results"]:
            self.assertFalse(entry["patched"])
            self.assertIn("hubbot-defect", entry["labels"])
            self.assertIn("Runtime error: hubbot-defect", entry["title"])


# ---------------------------------------------------------------------------
# sync-hub-defects in-process (hub transport + gh both faked)
# ---------------------------------------------------------------------------

class FakeHub:
    """In-process hub double: serves canned defect lists and records PATCHes."""

    def __init__(self, defects: list[dict[str, Any]], *, list_status: int = 200) -> None:
        self.defects = defects
        self.list_status = list_status
        self.calls: list[tuple[str, str, str | None, dict[str, Any] | None]] = []

    def __call__(self, method: str, url: str, token: str | None, payload=None):
        self.calls.append((method, url, token, payload))
        if method == "GET":
            if self.list_status != 200:
                return self.list_status, {"ok": False, "error": "boom"}
            return 200, {"ok": True, "defects": self.defects}
        if method == "PATCH":
            return 200, {"ok": True, "defect": {"id": payload.get("github_issue_number")}}
        return 404, {"ok": False}


def _defect(defect_id: int, summary: str, **extra: Any) -> dict[str, Any]:
    row = {
        "id": defect_id,
        "fingerprint": f"hubbot-defect:hubbot-tool-error:send_message:{defect_id:012x}",
        "source": "hubbot-tool-error",
        "tool_name": "send_message",
        "summary": summary,
        "detail": "room target missing",
        "occurrences": 3,
        "status": "pending",
        "github_issue_number": None,
        "github_issue_url": None,
        "created_at": "2026-11-24T00:00:00.000Z",
        "updated_at": "2026-11-24T00:01:00.000Z",
    }
    row.update(extra)
    return row


class SyncHubDefectsUnitTest(unittest.TestCase):
    def test_sync_files_each_defect_and_patches_filed(self) -> None:
        hub = FakeHub([
            _defect(1, f"peer id unknown api_key={ENV_SECRET}"),
            _defect(2, "ledger schema drift", source="hubbot-system-block"),
        ])
        gh = FakeGh()
        result = auto_issue.sync_hub_defects(
            hub_url="http://hub.test", hub_token="tok", repo="insightflo/openhubbot",
            runner=gh, hub_request=hub)
        self.assertEqual(result["action"], "synced")
        self.assertEqual(result["pending"], 2)
        self.assertEqual(len(result["results"]), 2)

        get_method, get_url, get_token, _ = hub.calls[0]
        self.assertEqual((get_method, get_token), ("GET", "tok"))
        self.assertEqual(get_url, "http://hub.test/api/hubbot/defects?status=pending&limit=20")

        patches = [call for call in hub.calls if call[0] == "PATCH"]
        self.assertEqual(len(patches), 2)
        for (_, url, token, payload) in patches:
            self.assertEqual(token, "tok")
            self.assertIn("/api/hubbot/defects/", url)
            self.assertEqual(payload["status"], "filed")
            self.assertEqual(payload["github_issue_number"], 99)
            self.assertEqual(payload["github_issue_url"],
                             "https://github.com/insightflo/openhubbot/issues/99")

        for args in gh.creates():
            labels = labels_of_call(args)
            self.assertIn("bug", labels)
            self.assertIn("hubbot-defect", labels)
            self.assertIn("runtime-error", labels)
        blob = "\n".join(gh.create_bodies())
        self.assertNotIn(ENV_SECRET, blob)
        self.assertIn("hubbot_defect_reports #", blob)
        self.assertIn("occurrences: 3", blob)

    def test_sync_dedup_comment_reuses_existing_issue(self) -> None:
        marker = auto_issue.fingerprint("runtime-error", "hubbot-defect",
                                        "peer id unknown in room")
        existing = [{"number": 31, "title": "old", "body": marker, "labels": []}]
        hub = FakeHub([_defect(5, "peer id unknown in room")])
        gh = FakeGh(issues=existing)
        result = auto_issue.sync_hub_defects(
            hub_url="http://hub.test", hub_token="tok", runner=gh, hub_request=hub)
        self.assertEqual(result["action"], "synced")
        self.assertEqual(gh.creates(), [])
        self.assertEqual(len([c for c in gh.calls if c[0][:2] == ["issue", "comment"]]), 1)
        entry = result["results"][0]
        self.assertEqual(entry["action"], "commented")
        self.assertEqual(entry["issue"], 31)
        self.assertTrue(entry["patched"])
        patch = [call for call in hub.calls if call[0] == "PATCH"][0]
        self.assertEqual(patch[3]["github_issue_number"], 31)
        self.assertEqual(patch[3]["github_issue_url"],
                         "https://github.com/insightflo/openhubbot/issues/31")

    def test_sync_dry_run_never_calls_gh_or_patches(self) -> None:
        hub = FakeHub([_defect(1, "peer id unknown"), _defect(2, "schema drift")])
        gh = FakeGh()
        result = auto_issue.sync_hub_defects(
            hub_url="http://hub.test", hub_token="tok", dry_run=True,
            runner=gh, hub_request=hub)
        self.assertEqual(result["action"], "dry-run")
        self.assertEqual(result["pending"], 2)
        self.assertEqual(gh.calls, [])
        self.assertEqual([call[0] for call in hub.calls], ["GET"])
        for entry in result["results"]:
            self.assertFalse(entry["patched"])
            self.assertIn("hubbot-defect", entry["labels"])
            self.assertIn("hubbot-defect:hubbot-tool-error:send_message:", entry["fingerprint"])

    def test_sync_hub_failure_and_validation(self) -> None:
        hub = FakeHub([], list_status=503)
        with self.assertRaises(auto_issue.GhError):
            auto_issue.sync_hub_defects(hub_url="http://hub.test", hub_token="tok",
                                        runner=FakeGh(), hub_request=hub)
        with self.assertRaises(ValueError):
            auto_issue.sync_hub_defects(hub_url="", hub_token="tok")
        with self.assertRaises(ValueError):
            auto_issue.sync_hub_defects(hub_url="not a url", hub_token="tok")
        with self.assertRaises(ValueError):
            auto_issue.sync_hub_defects(hub_url="http://hub.test", repo="bad repo")
        with self.assertRaises(ValueError):
            auto_issue.sync_hub_defects(hub_url="http://hub.test", limit=0)

    def test_hub_token_resolution_env_fallback(self) -> None:
        base_env = {k: v for k, v in os.environ.items()
                    if k not in ("CLAUDE_PEERS_HUB_TOKEN", "CLAUDE_PEERS_BROKER_AUTH")}
        with unittest.mock.patch.dict(os.environ, base_env, clear=False):
            os.environ.pop("CLAUDE_PEERS_HUB_TOKEN", None)
            os.environ.pop("CLAUDE_PEERS_BROKER_AUTH", None)
            self.assertEqual(auto_issue.resolve_hub_token(""), "")
            self.assertEqual(auto_issue.resolve_hub_token(None), "")
            os.environ["CLAUDE_PEERS_BROKER_AUTH"] = "env-fallback-token"
            self.assertEqual(auto_issue.resolve_hub_token(""), "env-fallback-token")
            self.assertEqual(auto_issue.resolve_hub_token("cli-wins"), "cli-wins")
            os.environ["CLAUDE_PEERS_HUB_TOKEN"] = "env-hub-token"
            self.assertEqual(auto_issue.resolve_hub_token(""), "env-hub-token")

    def test_issue_number_from_url(self) -> None:
        self.assertEqual(auto_issue.issue_number_from_url(
            "https://github.com/acme/peers/issues/42"), 42)
        self.assertEqual(auto_issue.issue_number_from_url(
            "https://github.com/acme/peers/issues/42/"), 42)
        self.assertIsNone(auto_issue.issue_number_from_url("https://example.com/nope"))
        self.assertIsNone(auto_issue.issue_number_from_url(None))

    def test_cli_parser_defaults_and_dry_run(self) -> None:
        parser = auto_issue.build_parser()
        args = parser.parse_args(["sync-hub-defects", "--hub-url", "http://hub.test"])
        self.assertEqual(args.hub_url, "http://hub.test")
        self.assertEqual(args.hub_token, "")
        self.assertEqual(args.repo, "insightflo/openhubbot")
        self.assertEqual(args.limit, 20)
        self.assertFalse(args.dry_run)
        self.assertIn("sync-hub-defects", parser.format_help())

        # main() dry-run path prints a plan without touching gh or the hub.
        hub = FakeHub([_defect(1, "peer id unknown")])
        with unittest.mock.patch.object(auto_issue, "hub_json_request", hub), \
                unittest.mock.patch.object(auto_issue, "run_gh", FakeGh()), \
                unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            exit_code = auto_issue.main(["sync-hub-defects", "--hub-url", "http://hub.test",
                                         "--dry-run"])
        self.assertEqual(exit_code, 0)
        text = out.getvalue()
        self.assertIn("dry-run: would sync 1 pending hub defect(s)", text)
        self.assertIn("hubbot-defect", text)


class GuideIssueManagerEndpointTest(BrokerProcessTestCase):
    playbook_markdown = "# OpenHubBot Issue Manager Playbook\n\nPrivate ops playbook served via the authenticated API route only.\n"

    def setUp(self) -> None:
        self.playbook_tmp = tempfile.TemporaryDirectory()
        self.playbook_path = Path(self.playbook_tmp.name) / "issue-manager-playbook.md"
        self.playbook_path.write_text(self.playbook_markdown, encoding="utf-8")
        self.extra_env = {"CLAUDE_PEERS_ISSUE_MANAGER_PLAYBOOK_PATH": str(self.playbook_path)}
        super().setUp()

    def tearDown(self) -> None:
        super().tearDown()
        self.playbook_tmp.cleanup()

    def test_guide_issue_manager_endpoint_serves_playbook_with_etag_and_json(self) -> None:
        # The old public alias /guide/issue-manager is gone: unauthenticated
        # requests must be rejected and never serve the playbook.
        unauth = urllib.request.Request(f"{self.base}/guide/issue-manager")
        with self.assertRaises(urllib.error.HTTPError) as rejected:
            urllib.request.urlopen(unauth, timeout=5.0)
        self.assertIn(rejected.exception.code, (401, 403, 404))

        req = urllib.request.Request(
            f"{self.base}/api/guide/issue-manager",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            self.assertEqual(resp.status, 200)
            etag = resp.headers.get("ETag", "")
            sha = resp.headers.get("X-Playbook-Sha256", "")
            version = resp.headers.get("X-Hub-Version", "")
            body = resp.read().decode("utf-8")
        self.assertTrue(etag.startswith('"sha256-'), etag)
        self.assertEqual(len(sha), 64, sha)
        self.assertTrue(version, "X-Hub-Version header required")
        self.assertIn("OpenHubBot Issue Manager Playbook", body)

        # Conditional GET returns 304 Not Modified when ETag matches.
        req_304 = urllib.request.Request(
            f"{self.base}/api/guide/issue-manager",
            headers={"Authorization": f"Bearer {TOKEN}", "If-None-Match": etag},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req_304, timeout=5.0)
        self.assertEqual(ctx.exception.code, 304)

        # ?format=json returns structured metadata + markdown.
        req_json = urllib.request.Request(
            f"{self.base}/api/guide/issue-manager?format=json",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        with urllib.request.urlopen(req_json, timeout=5.0) as resp:
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["sha256"], sha)
        self.assertEqual(payload["version"], version)
        self.assertIn("OpenHubBot Issue Manager Playbook", payload["markdown"])


if __name__ == "__main__":
    unittest.main()
