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

    def create_task(self, title: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {"title": title}
        body.update(overrides)
        status, payload = self._req("POST", "/api/tasks", body)
        self.assertEqual(status, 201, payload)
        return payload["task"]

    def schedule_body(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "bot_id": bot_id,
            "theme": "통합 일정",
            "title": "통합 일정 항목",
            "why": "일정이 필요한 이유",
            "scheduled_at": T1,
            "duration_min": 60,
        }
        body.update(overrides)
        return body

    def create_schedule(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        status, payload = self._req("POST", "/api/schedules", self.schedule_body(bot_id, **overrides))
        self.assertEqual(status, 201, payload)
        return payload["schedule"]

    def series_body(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "bot_id": bot_id,
            "theme": "반복 운영",
            "title": "반복 운영 점검",
            "why": "반복 운영이 필요한 이유",
            "details": "",
            "recurrence_kind": "daily",
            "time_of_day": "09:00",
            "days_of_week": [],
            "timezone": "UTC",
            "duration_min": 30,
            "start_date": "2027-02-01",
            "until_date": "2027-02-10",
        }
        body.update(overrides)
        return body

    def create_series(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        status, payload = self._req("POST", "/api/schedule-series", self.series_body(bot_id, **overrides))
        self.assertEqual(status, 201, payload)
        return payload["series"]

    def task_db_row(self, task_id: int) -> tuple[Any, ...]:
        rows = self.sqlite_all(
            "SELECT id, status, completed_at, assignees_json, title, description, created_at, updated_at FROM tasks WHERE id = ?",
            (task_id,),
        )
        self.assertEqual(len(rows), 1)
        return rows[0]

    def insert_direct_schedule(
        self,
        bot_id: str,
        *,
        title: str,
        status: str = "pending",
        task_id: int | None = None,
        created_at: str = "2027-01-01T00:00:00.000Z",
        updated_at: str = "2027-01-01T00:00:00.000Z",
    ) -> int:
        self.sqlite_exec(
            "INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, "
            "deferred_from, defer_reason, task_id, room_id, source, created_by, updated_by, created_at, updated_at) "
            "VALUES (?, 'legacy', ?, 'legacy why', '', ?, 60, ?, NULL, '', ?, NULL, 'hubbot', 'hubbot', 'hubbot', ?, ?)",
            (bot_id, title, T1_NORMALIZED, status, task_id, created_at, updated_at),
        )
        return int(self.sqlite_all("SELECT MAX(id) FROM bot_schedules")[0][0])

    def insert_direct_series(
        self,
        bot_id: str,
        *,
        title: str,
        active: int,
        task_id: int | None = None,
        created_at: str = "2027-01-01T00:00:00.000Z",
        updated_at: str = "2027-01-01T00:00:00.000Z",
    ) -> int:
        self.sqlite_exec(
            "INSERT INTO bot_schedule_series (bot_id, theme, title, why, details, recurrence_kind, time_of_day, "
            "days_of_week_json, timezone, duration_min, start_date, until_date, task_id, room_id, active, "
            "created_by, updated_by, created_at, updated_at) "
            "VALUES (?, 'legacy', ?, 'legacy series why', '', 'daily', '09:00', '[]', 'UTC', 30, '2027-02-01', "
            "'2027-02-10', ?, NULL, ?, 'hubbot', 'hubbot', ?, ?)",
            (bot_id, title, task_id, active, created_at, updated_at),
        )
        return int(self.sqlite_all("SELECT MAX(id) FROM bot_schedule_series")[0][0])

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

    def test_startup_backfill_links_schedules_and_series_idempotently(self) -> None:
        self._stop_broker()
        schedule_specs = [
            ("backfill pending", "pending", None, "legacybot", "2027-01-01T01:00:00.000Z", "2027-01-01T01:00:01.000Z"),
            ("backfill hold", "hold", None, "legacybot", "2027-01-01T02:00:00.000Z", "2027-01-01T02:00:01.000Z"),
            ("backfill deferred", "deferred", None, "legacybot", "2027-01-01T03:00:00.000Z", "2027-01-01T03:00:01.000Z"),
            ("backfill done", "done", None, "legacybot", "2027-01-01T04:00:00.000Z", "2027-01-01T04:00:01.000Z"),
            ("backfill dangling", "hold", 999999, "legacybot", "2027-01-01T05:00:00.000Z", "2027-01-01T05:00:01.000Z"),
            ("backfill empty owner", "pending", None, "", "2027-01-01T06:00:00.000Z", "2027-01-01T06:00:01.000Z"),
        ]
        for title, status_value, task_id, bot_id, created_at, updated_at in schedule_specs:
            self.insert_direct_schedule(
                bot_id,
                title=title,
                status=status_value,
                task_id=task_id,
                created_at=created_at,
                updated_at=updated_at,
            )
        series_specs = [
            ("backfill active series", 1, None, "legacybot", "2027-01-02T01:00:00.000Z", "2027-01-02T01:00:01.000Z"),
            ("backfill inactive series", 0, None, "legacybot", "2027-01-02T02:00:00.000Z", "2027-01-02T02:00:01.000Z"),
            ("backfill dangling series", 1, 999999, "", "2027-01-02T03:00:00.000Z", "2027-01-02T03:00:01.000Z"),
        ]
        for title, active, task_id, bot_id, created_at, updated_at in series_specs:
            self.insert_direct_series(
                bot_id,
                title=title,
                active=active,
                task_id=task_id,
                created_at=created_at,
                updated_at=updated_at,
            )

        self._start_broker()

        schedule_rows = self.sqlite_all(
            "SELECT s.title, s.status, s.created_at, s.updated_at, t.title, t.description, t.status, "
            "t.completed_at, t.assignees_json, t.created_at, t.updated_at "
            "FROM bot_schedules s JOIN tasks t ON t.id = s.task_id ORDER BY s.id",
        )
        self.assertEqual(len(schedule_rows), len(schedule_specs))
        for row, spec in zip(schedule_rows, schedule_specs):
            title, schedule_status, created_at, updated_at = row[0], row[1], row[2], row[3]
            self.assertEqual(title, spec[0])
            self.assertEqual(schedule_status, spec[1])
            self.assertEqual(row[4], title)
            self.assertEqual(row[5], "legacy why")
            expected_owner = spec[3] or "hubbot"
            self.assertEqual(json.loads(row[8]), [expected_owner])
            self.assertEqual(row[9], created_at)
            self.assertEqual(row[10], updated_at)
            if spec[1] == "done":
                self.assertEqual(row[6], "done")
                self.assertEqual(row[7], updated_at)
            else:
                self.assertEqual(row[6], "queued")
                self.assertIsNone(row[7])

        series_rows = self.sqlite_all(
            "SELECT s.title, s.active, s.created_at, s.updated_at, t.title, t.description, t.status, "
            "t.completed_at, t.assignees_json, t.created_at, t.updated_at "
            "FROM bot_schedule_series s JOIN tasks t ON t.id = s.task_id ORDER BY s.id",
        )
        self.assertEqual(len(series_rows), len(series_specs))
        for row, spec in zip(series_rows, series_specs):
            title, active, created_at, updated_at = row[0], int(row[1]), row[2], row[3]
            self.assertEqual(title, spec[0])
            self.assertEqual(active, spec[1])
            self.assertEqual(row[4], title)
            self.assertEqual(row[5], "legacy series why")
            expected_owner = spec[3] or "hubbot"
            self.assertEqual(json.loads(row[8]), [expected_owner])
            self.assertEqual(row[9], created_at)
            self.assertEqual(row[10], updated_at)
            if active:
                self.assertEqual(row[6], "queued")
                self.assertIsNone(row[7])
            else:
                self.assertEqual(row[6], "done")
                self.assertEqual(row[7], updated_at)

        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE task_id IS NULL")[0][0], 0)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_series WHERE task_id IS NULL")[0][0], 0)
        task_count = int(self.sqlite_all("SELECT COUNT(*) FROM tasks")[0][0])
        task_ids = self.sqlite_all("SELECT id FROM tasks ORDER BY id")

        self._stop_broker()
        self._start_broker()
        self.assertEqual(int(self.sqlite_all("SELECT COUNT(*) FROM tasks")[0][0]), task_count)
        self.assertEqual(self.sqlite_all("SELECT id FROM tasks ORDER BY id"), task_ids)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE task_id IS NULL")[0][0], 0)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_series WHERE task_id IS NULL")[0][0], 0)

    def test_post_schedule_auto_creates_task_and_reopens_done_task(self) -> None:
        worker = self.create_worker("ScheduleAutoCreateWorker")
        schedule = self.create_schedule(worker, title="auto backed schedule", why="auto backing reason")
        task_id = schedule["task_id"]
        self.assertIsInstance(task_id, int)
        row = self.task_db_row(int(task_id))
        self.assertEqual(row[1], "queued")
        self.assertIsNone(row[2])
        self.assertEqual(json.loads(row[3]), [worker])
        self.assertEqual(row[4], "auto backed schedule")
        self.assertEqual(row[5], "auto backing reason")

        status, invalid = self._req(
            "POST",
            "/api/schedules",
            self.schedule_body(worker, title="invalid explicit task", task_id=999999),
        )
        self.assertEqual(status, 400, invalid)

        done_task = self.create_task("done parent for schedule attach", status="done")
        active = self.create_schedule(
            worker,
            title="active schedule attached to done task",
            task_id=int(done_task["id"]),
        )
        self.assertEqual(int(active["task_id"]), int(done_task["id"]))
        row = self.task_db_row(int(done_task["id"]))
        self.assertEqual(row[1], "queued")
        self.assertIsNone(row[2])

    def test_done_task_with_scheduled_at_creates_done_schedule(self) -> None:
        task = self.create_task("already done scheduled task", status="done", scheduled_at=T1, duration_min=45)
        rows = self.sqlite_all(
            "SELECT status, task_id, duration_min FROM bot_schedules WHERE task_id = ?",
            (int(task["id"]),),
        )
        self.assertEqual(rows, [("done", int(task["id"]), 45)])
        row = self.task_db_row(int(task["id"]))
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])

    def test_schedule_patch_rejects_null_or_invalid_task_and_defensively_attaches_legacy_row(self) -> None:
        worker = self.create_worker("SchedulePatchValidationWorker")
        schedule = self.create_schedule(worker, title="patch validation schedule")
        original_task_id = int(schedule["task_id"])
        for bad_task_id in (None, 999999):
            status, payload = self._req("PATCH", f"/api/schedules/{schedule['id']}", {"task_id": bad_task_id})
            self.assertEqual(status, 400, payload)
        rows = self.sqlite_all("SELECT task_id FROM bot_schedules WHERE id = ?", (int(schedule["id"]),))
        self.assertEqual(rows, [(original_task_id,)])

        legacy_id = self.insert_direct_schedule(worker, title="legacy null patch schedule")
        status, patched = self._req("PATCH", f"/api/schedules/{legacy_id}", {"details": "patched legacy row"})
        self.assertEqual(status, 200, patched)
        self.assertIsInstance(patched["schedule"]["task_id"], int)
        rows = self.sqlite_all(
            "SELECT t.title, t.description, t.status FROM bot_schedules s JOIN tasks t ON t.id = s.task_id WHERE s.id = ?",
            (legacy_id,),
        )
        self.assertEqual(rows, [("legacy null patch schedule", "legacy why", "queued")])

    def test_series_write_paths_reject_null_or_invalid_task_id(self) -> None:
        worker = self.create_worker("SeriesValidationWorker")
        status, invalid_create = self._req(
            "POST",
            "/api/schedule-series",
            self.series_body(worker, title="invalid series task", task_id=999999),
        )
        self.assertEqual(status, 400, invalid_create)

        series = self.create_series(worker, title="validated series")
        for bad_task_id in (None, 999999):
            status, payload = self._req("PATCH", f"/api/schedule-series/{series['id']}", {"task_id": bad_task_id})
            self.assertEqual(status, 400, payload)
            status, payload = self._req(
                "POST",
                f"/api/schedule-series/{series['id']}/split",
                {"split_date": "2027-02-03", "new_series": {"task_id": bad_task_id}},
            )
            self.assertEqual(status, 400, payload)
        rows = self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_series WHERE id = ?", (int(series["id"]),))
        self.assertEqual(rows, [(1,)])
        count = int(self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_series")[0][0])
        self.assertEqual(count, 1)

    def test_series_create_update_and_split_reopen_then_close_tasks(self) -> None:
        worker = self.create_worker("SeriesSyncWorker")
        done_a = self.create_task("series predecessor done parent", status="done")
        series = self.create_series(worker, title="synced split series", task_id=int(done_a["id"]))
        row = self.task_db_row(int(done_a["id"]))
        self.assertEqual(row[1], "queued")
        self.assertIsNone(row[2])

        done_b = self.create_task("series successor done parent", status="done")
        status, split = self._req(
            "POST",
            f"/api/schedule-series/{series['id']}/split",
            {"split_date": "2027-02-05", "new_series": {"task_id": int(done_b["id"])}},
        )
        self.assertEqual(status, 201, split)
        successor = split["successor"]
        self.assertEqual(int(successor["task_id"]), int(done_b["id"]))
        row = self.task_db_row(int(done_b["id"]))
        self.assertEqual(row[1], "queued")
        self.assertIsNone(row[2])

        status, patched = self._req("PATCH", f"/api/schedule-series/{series['id']}", {"active": False})
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(done_a["id"]))
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])

        status, patched = self._req("PATCH", f"/api/schedule-series/{series['id']}", {"active": True})
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(done_a["id"]))
        self.assertEqual(row[1], "queued")
        self.assertIsNone(row[2])

        status, patched = self._req("PATCH", f"/api/schedule-series/{series['id']}", {"active": False})
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(done_a["id"]))
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])

        status, patched = self._req("PATCH", f"/api/schedule-series/{successor['id']}", {"active": False})
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(done_b["id"]))
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])

    def test_shared_state_insert_and_update_sync_linked_task_lifecycle(self) -> None:
        worker = self.create_worker("SharedStateSyncWorker")
        body = {
            "bot_id": worker,
            "topic": "공용 상태 동기화",
            "summary": "처음에는 진행 중",
            "next_action": "계속 진행",
            "status": "in_progress",
            "scheduled_at": T1,
            "duration_min": 60,
        }
        status, first = self._req("POST", "/api/shared-states", body)
        self.assertEqual(status, 201, first)
        self.assertIsInstance(first["state"].get("task_id"), int)
        self.assertIsInstance(first["synced_schedule"].get("task_id"), int)
        task_id = int(first["synced_schedule"]["task_id"])
        self.assertEqual(int(first["state"]["task_id"]), task_id)
        row = self.task_db_row(task_id)
        self.assertEqual(row[1], "queued")
        self.assertIsNone(row[2])

        status, second = self._req(
            "POST",
            "/api/shared-states",
            {**body, "summary": "작업 완료", "next_action": "", "status": "done"},
        )
        self.assertEqual(status, 201, second)
        self.assertEqual(int(second["state"]["task_id"]), task_id)
        self.assertEqual(int(second["synced_schedule"]["task_id"]), task_id)
        self.assertEqual(second["synced_schedule"]["status"], "done")
        row = self.task_db_row(task_id)
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])
        self.assertEqual(self.auto_created(task_id), 1)

    def auto_created(self, task_id: int) -> int:
        return int(self.sqlite_all("SELECT auto_created FROM tasks WHERE id = ?", (task_id,))[0][0])

    def request_as(self, peer_id: str, method: str, path: str, body: dict[str, Any], token: str = TOKEN) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        if peer_id:
            headers["X-Peer-Id"] = peer_id
        req = urllib.request.Request(f"{self.base}{path}", data=json.dumps(body).encode(), method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())

    def test_linked_task_origin_follows_request_actor(self) -> None:
        worker = self.create_worker("LinkedOriginWorker")
        status, issued = self._req("POST", f"/api/peers/{worker}/tokens", {"label": "origin"})
        self.assertEqual(status, 201, issued)
        token = str(issued["token"])
        # (label, create body claims, X-Peer-Id, bearer, expected auto_created)
        cases: tuple[tuple[str, dict[str, Any], str, str, int], ...] = (
            ("no claim", {}, "", TOKEN, 0),
            ("human", {"created_by": "human"}, "", TOKEN, 0),
            ("dashboard", {"created_by": "dashboard"}, "", TOKEN, 0),
            ("created_by hubbot", {"created_by": "hubbot"}, "", TOKEN, 1),
            ("header hubbot", {"created_by": "dashboard"}, "hubbot", TOKEN, 1),
            ("peer token", {"created_by": "dashboard"}, "", token, 1),
        )
        routes = (
            ("/api/schedules", "schedule", self.schedule_body, {"status": "done"}),
            ("/api/schedule-series", "series", self.series_body, {"active": False}),
        )
        for path, key, make_body, close in routes:
            for label, claims, header, bearer, expected in cases:
                if bearer != TOKEN and key == "series":
                    continue  # peer tokens are not allowlisted for /api/schedule-series
                with self.subTest(path=path, case=label):
                    body = make_body(worker, title=f"origin {key} {label}", **claims)
                    created = self.request_as(header, "POST", path, body, bearer)[key]
                    task_id = int(created["task_id"])
                    self.assertEqual(self.auto_created(task_id), expected)
                    self.request_as("", "PATCH", f"{path}/{created['id']}", {**close, "updated_by": "hubbot"})
                    row = self.task_db_row(task_id)
                    self.assertEqual(row[1], "done" if expected else "review")
                    self.assertEqual(row[2] is not None, bool(expected))

    def test_legacy_null_task_attach_origin_follows_patch_actor(self) -> None:
        worker = self.create_worker("LegacyOriginWorker")
        for index, (claims, expected) in enumerate((({}, 0), ({"updated_by": "dashboard"}, 0), ({"updated_by": worker}, 1))):
            # Stored created_by/updated_by are 'hubbot' and must not count.
            rows = (
                ("/api/schedules", "schedule", self.insert_direct_schedule(worker, title=f"legacy origin {index}")),
                ("/api/schedule-series", "series", self.insert_direct_series(worker, title=f"legacy origin {index}", active=1)),
            )
            for path, key, row_id in rows:
                with self.subTest(path=path, claims=claims):
                    status, patched = self._req("PATCH", f"{path}/{row_id}", {"details": "attach", **claims})
                    self.assertEqual(status, 200, patched)
                    self.assertEqual(self.auto_created(int(patched[key]["task_id"])), expected)

    def test_shared_state_linked_task_origin(self) -> None:
        worker = self.create_worker("SharedOriginWorker")
        body = {"bot_id": worker, "summary": "진행", "status": "in_progress", "duration_min": 60}

        def record(**overrides: Any) -> int:
            status, payload = self._req("POST", "/api/shared-states", {**body, **overrides})
            self.assertEqual(status, 201, payload)
            return int(payload["synced_schedule"]["task_id"])

        # New schedule + new task: bot ledger work, so the bot may finish it.
        task_id = record(topic="원장 신규", scheduled_at=T1)
        self.assertEqual(self.auto_created(task_id), 1)
        record(topic="원장 신규", scheduled_at=T1, status="done")
        self.assertEqual(self.task_db_row(task_id)[1], "done")

        # Existing schedule without a task gets one attached.
        legacy_id = self.insert_direct_schedule(worker, title="원장 레거시")
        self.assertEqual(self.auto_created(record(topic="원장 레거시", schedule_id=legacy_id)), 1)

        # An explicit user-owned task keeps its origin and only asks for review.
        owned = int(self.create_task("사용자 업무")["id"])
        self.assertEqual(record(topic="원장 사용자", scheduled_at=T2, task_id=owned), owned)
        record(topic="원장 사용자", scheduled_at=T2, task_id=owned, status="done")
        self.assertEqual(self.auto_created(owned), 0)
        self.assertEqual(self.task_db_row(owned)[1], "review")

    def test_done_schedule_waits_for_remaining_hold_schedule_or_active_series(self) -> None:
        worker = self.create_worker("SchedulePrecedenceWorker")
        parent = self.create_task("schedule precedence parent")
        hold = self.create_schedule(worker, title="hold precedence schedule", status="hold", task_id=int(parent["id"]))
        pending = self.create_schedule(worker, title="pending precedence schedule", task_id=int(parent["id"]))

        status, patched = self._req("PATCH", f"/api/schedules/{pending['id']}", {"status": "done"})
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(parent["id"]))
        self.assertEqual(row[1], "queued")
        self.assertIsNone(row[2])

        status, patched = self._req("PATCH", f"/api/schedules/{hold['id']}", {"status": "done"})
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(parent["id"]))
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])

        series_parent = self.create_task("series precedence parent")
        series = self.create_series(worker, title="precedence series", task_id=int(series_parent["id"]))
        schedule = self.create_schedule(worker, title="series precedence schedule", task_id=int(series_parent["id"]))
        status, patched = self._req("PATCH", f"/api/schedules/{schedule['id']}", {"status": "done"})
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(series_parent["id"]))
        self.assertEqual(row[1], "queued")
        self.assertIsNone(row[2])

        status, patched = self._req("PATCH", f"/api/schedule-series/{series['id']}", {"active": False})
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(series_parent["id"]))
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])

    def test_rearm_done_schedule_reopens_parent_task(self) -> None:
        worker = self.create_worker("ScheduleRearmWorker")
        parent = self.create_task("rearm parent")
        schedule = self.create_schedule(worker, title="rearm schedule", task_id=int(parent["id"]))
        status, patched = self._req("PATCH", f"/api/schedules/{schedule['id']}", {"status": "done"})
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(parent["id"]))
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])

        status, patched = self._req(
            "PATCH",
            f"/api/schedules/{schedule['id']}",
            {"status": "pending", "re_arm": True},
        )
        self.assertEqual(status, 200, patched)
        row = self.task_db_row(int(parent["id"]))
        self.assertEqual(row[1], "queued")
        self.assertIsNone(row[2])

    def _closed_task_row(self, worker: str, label: str, *, auto_created: int, **claim: Any) -> tuple[Any, ...]:
        task_id = int(self.create_task(f"{label} parent")["id"])
        self.sqlite_exec("UPDATE tasks SET auto_created = ? WHERE id = ?", (auto_created, task_id))
        schedule = self.create_schedule(worker, title=f"{label} schedule", task_id=task_id)
        status, patched = self._req("PATCH", f"/api/schedules/{schedule['id']}", {"status": "done", **claim})
        self.assertEqual(status, 200, patched)
        return self.task_db_row(task_id)

    def test_schedule_completion_respects_task_ownership(self) -> None:
        worker = self.create_worker("OwnershipCascadeWorker")

        # Human / dashboard close is the CEO confirmation, even on user-owned work.
        for index, claim in enumerate(({}, {"updated_by": "human"}, {"updated_by": "dashboard"})):
            with self.subTest(human=claim):
                row = self._closed_task_row(worker, f"human {index}", auto_created=0, **claim)
                self.assertEqual(row[1], "done")
                self.assertIsNotNone(row[2])

        # A bot close of user-owned work only asks for review.
        claims = ({"updated_by": "hubbot"}, {"actor": "HubBot"}, {"by": worker}, {"from_id": worker}, {"actor_role": "bot"})
        for index, claim in enumerate(claims):
            with self.subTest(bot=claim):
                row = self._closed_task_row(worker, f"bot {index}", auto_created=0, **claim)
                self.assertEqual(row[1], "review")
                self.assertIsNone(row[2])

        # Bot-owned (auto_created = 1) work is the bot's to finish.
        row = self._closed_task_row(worker, "bot owned", auto_created=1, updated_by="hubbot")
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])

        # User-owned: a review somebody set by hand survives new schedule work.
        task_id = int(self.create_task("manual review parent")["id"])
        status, patched = self._req("PATCH", f"/api/tasks/{task_id}", {"status": "review"})
        self.assertEqual(status, 200, patched)
        self.create_schedule(worker, title="manual review schedule", task_id=task_id)
        self.assertEqual(self.task_db_row(task_id)[1], "review")

        # Repeated bot close -> reopen cycles keep untouched schedule reviews reopenable.
        repeat_id = int(self.create_task("repeated cycle parent")["id"])
        sched = self.create_schedule(worker, title="repeat schedule", task_id=repeat_id)
        for _ in range(2):
            status, _ = self._req("PATCH", f"/api/schedules/{sched['id']}", {"status": "done", "updated_by": "hubbot"})
            self.assertEqual(status, 200)
            self.assertEqual(self.task_db_row(repeat_id)[1], "review")
            status, _ = self._req("PATCH", f"/api/schedules/{sched['id']}", {"status": "pending", "updated_by": "hubbot"})
            self.assertEqual(status, 200)
            self.assertEqual(self.task_db_row(repeat_id)[1], "queued")

    def test_schedule_close_identity_from_header_and_series_routes(self) -> None:
        worker = self.create_worker("HeaderCascadeWorker")

        def request(method: str, path: str, body: dict[str, Any]) -> None:
            req = urllib.request.Request(
                f"{self.base}{path}",
                data=json.dumps(body).encode(),
                method=method,
                headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json", "X-Peer-Id": "hubbot"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                self.assertLess(resp.status, 300)

        # HubBot identifies itself by header only; a stored updated_by must not matter.
        task_id = int(self.create_task("header close parent")["id"])
        sched = self.create_schedule(worker, title="header close schedule", task_id=task_id)
        request("PATCH", f"/api/schedules/{sched['id']}", {"status": "done"})
        self.assertEqual(self.task_db_row(task_id)[1], "review")
        # ...and a later claim-less (human) write on the same row completes it.
        status, patched = self._req("PATCH", f"/api/schedules/{sched['id']}", {"details": "confirmed"})
        self.assertEqual(status, 200, patched)
        self.assertEqual(self.task_db_row(task_id)[1], "done")

        # Create paths: a schedule created already finished.
        for label, path, body in (
            ("post header", "/api/schedules", self.schedule_body(worker, status="done")),
            ("series header", "/api/schedule-series", self.series_body(worker, active=False)),
        ):
            with self.subTest(label):
                task_id = int(self.create_task(f"{label} parent")["id"])
                request("POST", path, {**body, "title": label, "task_id": task_id})
                self.assertEqual(self.task_db_row(task_id)[1], "review")

        task_id = int(self.create_task("series patch parent")["id"])
        series = self.create_series(worker, title="bot series", task_id=task_id)
        status, patched = self._req("PATCH", f"/api/schedule-series/{series['id']}", {"active": False, "updated_by": "hubbot"})
        self.assertEqual(status, 200, patched)
        self.assertEqual(self.task_db_row(task_id)[1], "review")

    def test_task_done_cascades_to_schedule_and_series_but_review_does_not(self) -> None:
        worker = self.create_worker("TaskCascadeWorker")
        parent = self.create_task("cascade parent")
        # Past slot: the done cascade leaves future slots (and their series) open.
        schedule = self.create_schedule(
            worker, title="cascade schedule", task_id=int(parent["id"]), scheduled_at="2026-02-01T06:00:00Z"
        )
        series = self.create_series(worker, title="cascade series", task_id=int(parent["id"]))

        status, patched_task = self._req("PATCH", f"/api/tasks/{parent['id']}", {"status": "review"})
        self.assertEqual(status, 200, patched_task)
        rows = self.sqlite_all("SELECT status FROM bot_schedules WHERE id = ?", (int(schedule["id"]),))
        self.assertEqual(rows, [("pending",)])
        rows = self.sqlite_all("SELECT active FROM bot_schedule_series WHERE id = ?", (int(series["id"]),))
        self.assertEqual(rows, [(1,)])

        status, patched_task = self._req("PATCH", f"/api/tasks/{parent['id']}", {"status": "done"})
        self.assertEqual(status, 200, patched_task)
        rows = self.sqlite_all("SELECT status FROM bot_schedules WHERE id = ?", (int(schedule["id"]),))
        self.assertEqual(rows, [("done",)])
        rows = self.sqlite_all("SELECT active FROM bot_schedule_series WHERE id = ?", (int(series["id"]),))
        self.assertEqual(rows, [(0,)])
        row = self.task_db_row(int(parent["id"]))
        self.assertEqual(row[1], "done")
        self.assertIsNotNone(row[2])

    def test_delete_task_cascades_schedule_series_and_exceptions(self) -> None:
        worker = self.create_worker("TaskDeleteCascadeWorker")
        parent = self.create_task("delete cascade parent")
        schedule = self.create_schedule(worker, title="delete cascade schedule", task_id=int(parent["id"]))
        series = self.create_series(worker, title="delete cascade series", task_id=int(parent["id"]))
        status, exception = self._req(
            "POST",
            f"/api/schedule-series/{series['id']}/exceptions",
            {"original_occurrence_utc": "2027-02-02T09:00:00.000Z", "action": "cancelled"},
        )
        self.assertEqual(status, 201, exception)

        status, deleted = self._req("DELETE", f"/api/tasks/{parent['id']}")
        self.assertEqual(status, 200, deleted)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks WHERE id = ?", (int(parent["id"]),))[0][0], 0)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE id = ?", (int(schedule["id"]),))[0][0], 0)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_series WHERE id = ?", (int(series["id"]),))[0][0], 0)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_exceptions WHERE series_id = ?", (int(series["id"]),))[0][0], 0)


if __name__ == "__main__":
    unittest.main()
