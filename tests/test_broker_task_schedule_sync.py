"""Live broker tests for the tasks <-> bot_schedules two-way state sync.

Covers the two structural defects fixed in ``broker.remote-hub.ts``:

1. Marking a task ``done`` (including idempotent re-PATCH, the wakeup sweep's
   terminal-parent guard, and broker-startup reconciliation) reliably closes
   linked ``bot_schedules`` rows instead of leaving them ``pending`` forever.
2. An offline bot's pending schedule records one transient ``bot_offline``
   skip, then transitions to ``bot_offline_auto_hold`` instead of looping
   infinitely, and re-arms when the bot comes back online — while manual holds
   and muted/paused bots are never touched.

Everything runs against a real local Bun broker subprocess with an isolated
temporary database; no external network access is used.
"""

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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-task-schedule-sync-token"

BASE_DT = datetime(2027, 6, 1, 6, 0, 0, tzinfo=timezone.utc)
DUE = "2027-06-01T06:00:00.000Z"
SWEEP_AT = "2027-06-01T06:05:00.000Z"
# Past relative to the real clock: the done cascade only closes due slots.
PAST_DUE = "2026-06-01T06:00:00.000Z"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate: Callable[[], Any], timeout: float = 10.0, interval: float = 0.05, description: str = "condition"):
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


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class TaskScheduleSyncTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.env = os.environ.copy()
        self.env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "PEERS_UNANSWERED_THRESHOLD_MS": "1",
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
            self.env.pop(key, None)
        self.broker = self._start_broker()

    def tearDown(self) -> None:
        self._stop_broker()
        self.tmp.cleanup()

    def _start_broker(self) -> subprocess.Popen:
        broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(self._health_ok, timeout=15.0, description="broker health")
        except Exception:
            broker.terminate()
            raise
        return broker

    def _restart_broker(self) -> None:
        """Restart the broker on the same DB so startup reconciliation runs."""
        self._stop_broker()
        self.broker = self._start_broker()

    def _stop_broker(self) -> None:
        broker = getattr(self, "broker", None)
        if broker is not None and broker.poll() is None:
            broker.terminate()
            try:
                broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                broker.kill()
                broker.wait(timeout=2)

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

    def sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def sqlite_one(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return conn.execute(sql, params).fetchone()
        finally:
            conn.close()

    def create_peer(self, alias: str, role: str = "bot") -> str:
        status, payload = self.request(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} test peer"},
        )
        self.assertEqual(status, 201, payload)
        peer_id = str(payload["id"])
        self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (peer_id,))
        return peer_id

    def create_schedule(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "bot_id": bot_id,
            "theme": "상태 동기화",
            "title": "기본 깨우기 일정",
            "why": "깨우기 스윕 상태 전이를 검증하기 위한 일정",
            "details": "테스트 검증용.",
            "scheduled_at": DUE,
            "duration_min": 60,
        }
        body.update(overrides)
        status, payload = self.request("POST", "/api/schedules", body)
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload["ok"])
        return payload["schedule"]

    def schedule_row(self, schedule_id: int) -> dict[str, Any]:
        row = self.sqlite_one("SELECT * FROM bot_schedules WHERE id = ?", (schedule_id,))
        self.assertIsNotNone(row)
        return {key: row[index] for index, key in enumerate(row.keys())}

    def task_status(self, task_id: int) -> str:
        row = self.sqlite_one("SELECT status FROM tasks WHERE id = ?", (task_id,))
        self.assertIsNotNone(row)
        return str(row[0])

    def sweep(self, now: str = SWEEP_AT, **extra: Any) -> dict[str, Any]:
        status, payload = self.request("POST", "/api/schedules/wakeup-sweep", {"now": now, **extra})
        self.assertEqual(status, 200, payload)
        return payload

    def patch_task(self, task_id: int, body: dict[str, Any]) -> dict[str, Any]:
        status, payload = self.request("PATCH", f"/api/tasks/{task_id}", body)
        self.assertEqual(status, 200, payload)
        return payload

    def poll_messages(self, peer_id: str) -> list[dict[str, Any]]:
        status, payload = self.request("POST", "/poll-messages", {"id": peer_id})
        self.assertEqual(status, 200, payload)
        return list(payload.get("messages") or [])

    def register_revive(self, peer_id: str, alias: str) -> None:
        status, payload = self.request(
            "POST",
            "/register",
            {
                "peer_id": peer_id,
                "logical_name": alias,
                "kind": "peer",
                "pid": 4242,
                "cwd": "/tmp",
                "git_root": None,
                "tty": None,
                "summary": f"{alias} revived",
            },
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["id"], peer_id)


class TaskDoneClosesLinkedSchedulesTests(TaskScheduleSyncTestCase):
    def test_done_cascade_idempotent_repatch_and_sweep_autoclose(self) -> None:
        bot_id = self.create_peer("CascadeBot")
        schedule = self.create_schedule(bot_id, title="완료 캐스케이드 일정", scheduled_at=PAST_DUE)
        task_id = int(schedule["task_id"])
        self.assertEqual(self.task_status(task_id), "queued")

        # 1) Marking the task done closes the linked schedule.
        self.patch_task(task_id, {"status": "done"})
        row = self.schedule_row(schedule["id"])
        self.assertEqual(row["status"], "done")
        self.assertEqual(self.task_status(task_id), "done")

        # 2) Idempotent re-PATCH of the done task keeps everything closed.
        self.patch_task(task_id, {"status": "done"})
        row = self.schedule_row(schedule["id"])
        self.assertEqual(row["status"], "done")
        self.assertEqual(self.task_status(task_id), "done")

        # 3) A stale pending row re-opened behind a done task is auto-closed by
        #    the wakeup sweep's terminal-parent guard instead of skipping forever.
        #    The sweep clock is fixed at SWEEP_AT, so move the slot into its window.
        self.sqlite_exec(
            "UPDATE bot_schedules SET status = 'pending', scheduled_at = ? WHERE id = ?", (DUE, schedule["id"])
        )
        sweep = self.sweep(bot_id=bot_id)
        self.assertEqual(sweep["woken"], [])
        self.assertEqual(
            sweep["skipped"],
            [{"schedule_id": schedule["id"], "bot_id": bot_id, "reason": "parent_done_auto_closed"}],
        )
        row = self.schedule_row(schedule["id"])
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["last_wakeup_skip_reason"], "parent_done_auto_closed")
        self.assertEqual(row["last_wakeup_skip_at"], SWEEP_AT)
        self.assertEqual(row["updated_at"], SWEEP_AT)

    def test_startup_reconciliation_heals_stale_pending_rows(self) -> None:
        bot_id = self.create_peer("StartupHealBot")
        schedule = self.create_schedule(bot_id, title="재시작 치유 일정", scheduled_at=PAST_DUE)
        task_id = int(schedule["task_id"])

        self.patch_task(task_id, {"status": "done"})
        self.assertEqual(self.schedule_row(schedule["id"])["status"], "done")

        # Simulate a pre-existing desync (task done, slot stuck pending) that
        # predates the done-cascade guards, then restart the broker on the DB.
        self.sqlite_exec("UPDATE bot_schedules SET status = 'pending' WHERE id = ?", (schedule["id"],))
        self.assertEqual(self.schedule_row(schedule["id"])["status"], "pending")

        self._restart_broker()

        row = self.schedule_row(schedule["id"])
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["last_wakeup_skip_reason"], "parent_done_auto_closed")
        self.assertEqual(self.task_status(task_id), "done")


class OfflineBotAutoHoldTests(TaskScheduleSyncTestCase):
    def test_first_offline_skip_then_auto_hold_and_parent_task_stays_open(self) -> None:
        bot_id = self.create_peer("AutoHoldBot")
        schedule = self.create_schedule(bot_id, title="오프라인 자동 보류 일정")
        task_id = int(schedule["task_id"])

        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (bot_id,))

        # 1st offline skip: transient reconnect protection, stays pending.
        first = self.sweep(bot_id=bot_id)
        self.assertEqual(
            first["skipped"],
            [{"schedule_id": schedule["id"], "bot_id": bot_id, "reason": "bot_offline"}],
        )
        row = self.schedule_row(schedule["id"])
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["last_wakeup_skip_reason"], "bot_offline")
        self.assertEqual(row["last_wakeup_skip_at"], SWEEP_AT)
        self.assertEqual(row["wakeup_count"], 0)
        version_before = int(row["version"])

        # 2nd consecutive offline skip: auto-hold instead of looping forever.
        second = self.sweep(bot_id=bot_id)
        self.assertEqual(
            second["skipped"],
            [{"schedule_id": schedule["id"], "bot_id": bot_id, "reason": "bot_offline_auto_hold"}],
        )
        row = self.schedule_row(schedule["id"])
        self.assertEqual(row["status"], "hold")
        self.assertEqual(row["last_wakeup_skip_reason"], "bot_offline_auto_hold")
        self.assertEqual(row["last_wakeup_skip_at"], SWEEP_AT)
        self.assertEqual(row["updated_at"], SWEEP_AT)
        self.assertEqual(int(row["version"]), version_before + 1)

        # A held schedule keeps the parent task open (never auto-done).
        self.assertNotEqual(self.task_status(task_id), "done")

    def test_wakeup_count_at_least_three_holds_immediately(self) -> None:
        bot_id = self.create_peer("ExhaustedHoldBot")
        schedule = self.create_schedule(bot_id, title="깨우기 3회 소진 일정")
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (bot_id,))
        self.sqlite_exec(
            "UPDATE bot_schedules SET wakeup_count = 3 WHERE id = ?",
            (schedule["id"],),
        )

        sweep = self.sweep(bot_id=bot_id)
        self.assertEqual(
            sweep["skipped"],
            [{"schedule_id": schedule["id"], "bot_id": bot_id, "reason": "bot_offline_auto_hold"}],
        )
        row = self.schedule_row(schedule["id"])
        self.assertEqual(row["status"], "hold")
        self.assertEqual(row["last_wakeup_skip_reason"], "bot_offline_auto_hold")

    def test_revive_rearms_auto_hold_preserves_manual_hold_and_muted_bot_stays(self) -> None:
        bot_id = self.create_peer("ReviveRearmBot")
        auto_held = self.create_schedule(bot_id, title="자동 보류 후 재무장 일정")
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (bot_id,))

        self.sweep(bot_id=bot_id)
        self.sweep(bot_id=bot_id)
        self.assertEqual(self.schedule_row(auto_held["id"])["status"], "hold")
        self.assertEqual(self.schedule_row(auto_held["id"])["last_wakeup_skip_reason"], "bot_offline_auto_hold")

        # A manual hold (no auto-hold skip reason) must survive the revive untouched.
        manual_held = self.create_schedule(bot_id, title="수동 보류 일정")
        status, payload = self.request("PATCH", f"/api/schedules/{manual_held['id']}", {"status": "hold"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["schedule"]["status"], "hold")
        self.assertIsNone(self.schedule_row(manual_held["id"])["last_wakeup_skip_reason"])

        # Bot comes back online via re-register: only the auto-hold re-arms.
        self.register_revive(bot_id, "ReviveRearmBot")
        row = self.schedule_row(auto_held["id"])
        self.assertEqual(row["status"], "pending")
        self.assertIsNone(row["last_wakeup_skip_reason"])
        self.assertIsNone(row["last_wakeup_skip_at"])
        manual_row = self.schedule_row(manual_held["id"])
        self.assertEqual(manual_row["status"], "hold")
        self.assertIsNone(manual_row["last_wakeup_skip_reason"])

        # A muted/paused bot revives its peer status but never re-arms.
        muted_id = self.create_peer("MutedRearmBot")
        muted_sched = self.create_schedule(muted_id, title="뮤트 봇 자동 보류 일정")
        self.sqlite_exec("UPDATE peers SET status = 'offline', muted = 1 WHERE id = ?", (muted_id,))
        self.sweep(bot_id=muted_id)
        self.sweep(bot_id=muted_id)
        self.assertEqual(self.schedule_row(muted_sched["id"])["status"], "hold")
        self.assertEqual(self.schedule_row(muted_sched["id"])["last_wakeup_skip_reason"], "bot_offline_auto_hold")

        self.poll_messages(muted_id)
        peer_row = self.sqlite_one("SELECT status FROM peers WHERE id = ?", (muted_id,))
        self.assertEqual(peer_row[0], "online")
        row = self.schedule_row(muted_sched["id"])
        self.assertEqual(row["status"], "hold")
        self.assertEqual(row["last_wakeup_skip_reason"], "bot_offline_auto_hold")


if __name__ == "__main__":
    unittest.main()
