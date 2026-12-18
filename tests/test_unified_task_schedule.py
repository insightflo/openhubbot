"""Live-broker tests for the unified task and schedule Phase 1 contract."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-unified-task-schedule-token"
T1 = "2027-02-01T06:00:00Z"
T1_NORMALIZED = "2027-02-01T06:00:00.000Z"
T2 = "2027-02-01T07:30:00Z"
T2_NORMALIZED = "2027-02-01T07:30:00.000Z"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class UnifiedTaskScheduleLiveTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.proc: subprocess.Popen[Any] | None = None
        self.port = 0
        self.base = ""
        self._start_broker()

    def tearDown(self) -> None:
        self._stop_broker()
        self.tmp.cleanup()

    def _start_broker(self) -> None:
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "PEERS_SCHEDULE_WAKEUP_INTERVAL_MS": "0",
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
            "HUBBOT_RUST_TIMEOUT_MS",
        ):
            env.pop(key, None)
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        self._stop_broker()
        raise RuntimeError("Broker failed to start in time")

    def _stop_broker(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=4.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2.0)
        self.proc = None

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            status = err.code
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return status, payload

    def sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def create_worker(self, alias: str = "UnifiedWorker") -> str:
        status, payload = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": "bot", "summary": f"{alias} test peer"},
        )
        self.assertEqual(status, 201, payload)
        peer_id = str(payload["id"])
        self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (peer_id,))
        return peer_id

    def list_tasks(self) -> list[dict[str, Any]]:
        status, payload = self._req("GET", "/api/tasks")
        self.assertEqual(status, 200, payload)
        return payload["tasks"]

    def test_startup_migration_backfills_legacy_empty_assignees_idempotently(self) -> None:
        status, created = self._req("POST", "/api/tasks", {"title": "legacy empty owner"})
        self.assertEqual(status, 201, created)
        task_id = int(created["task"]["id"])

        self._stop_broker()
        self.sqlite_exec("UPDATE tasks SET assignees_json = '[]' WHERE id = ?", (task_id,))
        self._start_broker()

        rows = self.sqlite_all("SELECT assignees_json FROM tasks WHERE id = ?", (task_id,))
        self.assertEqual(rows, [('["hubbot"]',)])
        tasks = self.list_tasks()
        self.assertEqual(next(task for task in tasks if task["id"] == task_id)["assignees"], ["hubbot"])

        self._stop_broker()
        self._start_broker()
        rows = self.sqlite_all("SELECT assignees_json FROM tasks WHERE id = ?", (task_id,))
        self.assertEqual(rows, [('["hubbot"]',)])

    def test_default_hubbot_owner_has_no_task_room_or_phantom_dispatch(self) -> None:
        status, created = self._req("POST", "/api/tasks", {"title": "owner defaults to hubbot"})
        self.assertEqual(status, 201, created)
        task = created["task"]
        self.assertEqual(task["assignees"], ["hubbot"])
        self.assertIsNone(task["room_id"])
        self.assertIsNone(next((room for room in self._rooms() if room["id"] == f"task:{task['id']}"), None))

        status, room_err = self._req("POST", f"/api/tasks/{task['id']}/room")
        self.assertEqual(status, 400, room_err)
        self.assertIn("Assign at least one bot before opening a topic room", room_err.get("message", ""))

        status, explicit = self._req(
            "POST",
            "/api/tasks",
            {"title": "hubbot explicit dispatch", "assignees": ["hubbot"], "dispatch": True},
        )
        self.assertEqual(status, 201, explicit)
        explicit_task = explicit["task"]
        self.assertEqual(explicit_task["assignees"], ["hubbot"])
        self.assertIsNone(explicit_task["room_id"])
        self.assertFalse(explicit.get("dispatched"))
        self.assertIsNone(
            next((room for room in self._rooms() if room["id"] == f"task:{explicit_task['id']}"), None),
        )

    def _rooms(self) -> list[dict[str, Any]]:
        status, payload = self._req("GET", "/api/rooms")
        self.assertEqual(status, 200, payload)
        return payload["rooms"]

    def test_patch_empty_assignees_normalizes_to_hubbot(self) -> None:
        worker = self.create_worker()
        status, created = self._req("POST", "/api/tasks", {"title": "worker then cleared", "assignees": [worker]})
        self.assertEqual(status, 201, created)
        task_id = int(created["task"]["id"])

        status, patched = self._req("PATCH", f"/api/tasks/{task_id}", {"assignees": []})
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched["assignees"], ["hubbot"])
        rows = self.sqlite_all("SELECT assignees_json FROM tasks WHERE id = ?", (task_id,))
        self.assertEqual(rows, [('["hubbot"]',)])

    def test_hubbot_is_valid_for_one_off_and_recurring_schedules(self) -> None:
        status, schedule = self._req(
            "POST",
            "/api/schedules",
            {
                "bot_id": "hubbot",
                "theme": "운영",
                "title": "허브봇 조정 일정",
                "why": "중앙 조정자가 직접 책임지는 일정",
                "scheduled_at": T1,
                "duration_min": 60,
            },
        )
        self.assertEqual(status, 201, schedule)
        self.assertEqual(schedule["schedule"]["bot_id"], "hubbot")

        status, series = self._req(
            "POST",
            "/api/schedule-series",
            {
                "bot_id": "hubbot",
                "theme": "운영",
                "title": "허브봇 매일 점검",
                "why": "중앙 조정자 루틴",
                "recurrence_kind": "daily",
                "time_of_day": "09:00",
                "timezone": "Asia/Seoul",
                "duration_min": 30,
                "start_date": "2027-02-01",
            },
        )
        self.assertEqual(status, 201, series)
        self.assertEqual(series["series"]["bot_id"], "hubbot")

    def test_unified_create_populates_linked_schedule_and_next_schedule_views(self) -> None:
        worker = self.create_worker()
        status, hub_created = self._req(
            "POST",
            "/api/tasks",
            {
                "title": "hubbot unified item",
                "description": "hubbot fallback reason",
                "scheduled_at": T1,
                "duration_min": 60,
            },
        )
        self.assertEqual(status, 201, hub_created)
        hub_task = hub_created["task"]
        self.assertEqual(hub_task["assignees"], ["hubbot"])
        self.assertEqual(hub_task["next_schedule"]["bot_id"], "hubbot")
        self.assertEqual(hub_task["next_schedule"]["scheduled_at"], T1_NORMALIZED)

        status, worker_created = self._req(
            "POST",
            "/api/tasks",
            {
                "title": "worker unified item",
                "description": "worker description",
                "assignees": [worker],
                "scheduled_at": T2,
                "duration_min": 45,
                "theme": "집중 업무",
                "why": "worker custom why",
            },
        )
        self.assertEqual(status, 201, worker_created)
        worker_task = worker_created["task"]
        self.assertEqual(worker_task["assignees"], [worker])
        self.assertEqual(worker_task["next_schedule"]["bot_id"], worker)
        self.assertEqual(worker_task["next_schedule"]["duration_min"], 45)

        rows = self.sqlite_all(
            "SELECT task_id, bot_id, title, theme, why, scheduled_at, duration_min, source FROM bot_schedules ORDER BY task_id",
        )
        self.assertEqual(len(rows), 2)
        by_task = {int(row[0]): row for row in rows}
        hub_row = by_task[int(hub_task["id"])]
        self.assertEqual(hub_row[1], "hubbot")
        self.assertEqual(hub_row[2], "hubbot unified item")
        self.assertEqual(hub_row[3], "업무")
        self.assertEqual(hub_row[4], "hubbot fallback reason")
        self.assertEqual(hub_row[5], T1_NORMALIZED)
        self.assertEqual(hub_row[6], 60)
        self.assertEqual(hub_row[7], "unified-task")
        worker_row = by_task[int(worker_task["id"])]
        self.assertEqual(worker_row[1], worker)
        self.assertEqual(worker_row[3], "집중 업무")
        self.assertEqual(worker_row[4], "worker custom why")
        self.assertEqual(worker_row[5], T2_NORMALIZED)
        self.assertEqual(worker_row[6], 45)
        self.assertEqual(worker_row[7], "unified-task")

        listed = {task["id"]: task for task in self.list_tasks()}
        self.assertEqual(listed[int(hub_task["id"])]["next_schedule"]["bot_id"], "hubbot")
        self.assertEqual(listed[int(worker_task["id"])]["next_schedule"]["bot_id"], worker)

        status, snapshot = self._req("GET", "/api/snapshot")
        self.assertEqual(status, 200, snapshot)
        snap_tasks = {task["id"]: task for task in snapshot["tasks"]}
        self.assertEqual(snap_tasks[int(hub_task["id"])]["next_schedule"]["scheduled_at"], T1_NORMALIZED)
        self.assertEqual(snap_tasks[int(worker_task["id"])]["next_schedule"]["scheduled_at"], T2_NORMALIZED)

        status, single = self._req("GET", f"/api/tasks/{worker_task['id']}")
        self.assertEqual(status, 200, single)
        self.assertEqual(single["task"]["next_schedule"]["bot_id"], worker)

    def test_invalid_scheduled_at_creates_neither_task_nor_schedule(self) -> None:
        before_tasks = self.sqlite_all("SELECT COUNT(*) FROM tasks")[0][0]
        before_schedules = self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0]
        status, payload = self._req(
            "POST",
            "/api/tasks",
            {"title": "invalid schedule rollback", "scheduled_at": "not-a-date"},
        )
        self.assertEqual(status, 400, payload)
        after_tasks = self.sqlite_all("SELECT COUNT(*) FROM tasks")[0][0]
        after_schedules = self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0]
        self.assertEqual(after_tasks, before_tasks)
        self.assertEqual(after_schedules, before_schedules)
        self.assertFalse(any(task["title"] == "invalid schedule rollback" for task in self.list_tasks()))

    def test_task_schedule_index_exists_and_tenant_context_defaults(self) -> None:
        index_names = {row[1] for row in self.sqlite_all("PRAGMA index_list('bot_schedules')")}
        self.assertIn("idx_bot_schedules_task_id", index_names)

        script = (
            "import { DEFAULT_HUB_ID, resolveHubTenantContext } from './tenant_context.ts';"
            "console.log(JSON.stringify({ defaultHubId: DEFAULT_HUB_ID, context: resolveHubTenantContext() }));"
        )
        proc = subprocess.run(
            ["bun", "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["defaultHubId"], "default")
        self.assertEqual(payload["context"]["hubId"], "default")
        self.assertIsNone(payload["context"]["ownerUserId"])
        self.assertEqual(payload["context"]["planTier"], "self_host")


if __name__ == "__main__":
    unittest.main()
