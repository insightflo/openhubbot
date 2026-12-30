"""Issue #470 Phase 2 regression tests: tasks <-> bot_schedules room_id linkage.

Verifies backend SSOT linkage in ``broker.remote-hub.ts``:
1. Creating or updating a ``bot_schedules`` entry with a ``task_id`` and empty/null
   ``room_id`` automatically inherits ``tasks.room_id`` (while preserving explicit
   non-empty ``room_id`` values).
2. Updating a task's ``room_id`` (via ``PATCH /api/tasks/:id`` or opening a topic
   room) atomically propagates that ``room_id`` to linked ``bot_schedules`` rows
   without touching unrelated tasks or committing on version conflict.
3. Startup backfill migration idempotently repairs pre-existing ``bot_schedules``
   rows that have ``task_id`` and NULL/blank ``room_id`` without overwriting rows
   that already carry a non-empty ``room_id``.
4. ``GET /api/schedules?room_id=<room_id>`` matches schedules BOTH directly
   carrying ``room_id`` AND linked via parent ``tasks.room_id`` (single LEFT JOIN),
   and ``GET /api/tasks?room_id=<room_id>`` filters tasks cleanly by topic room.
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
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-issue-470-p2-schedule-room-linkage-token"
T1 = "2027-07-01T06:00:00Z"
T2 = "2027-07-01T08:00:00Z"
T3 = "2027-07-01T10:00:00Z"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Issue470P2ScheduleRoomLinkageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name).resolve() / "peers.db"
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
        deadline = time.time() + 12.0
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

    def _restart_broker(self) -> None:
        self._stop_broker()
        self._start_broker()

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, json.loads(raw or "{}")
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"raw": raw}
            return err.code, parsed

    def _sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def _sqlite_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            row = conn.execute(sql, params).fetchone()
            self.assertIsNotNone(row)
            return {k: row[k] for k in row.keys()}
        finally:
            conn.close()

    def _create_bot(self, alias: str) -> str:
        status, payload = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": "bot", "summary": f"{alias} worker"},
        )
        self.assertEqual(status, 201, payload)
        peer_id = str(payload["id"])
        self._sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (peer_id,))
        return peer_id

    def _create_task(self, title: str, **extra: Any) -> dict[str, Any]:
        status, payload = self._req("POST", "/api/tasks", {"title": title, **extra})
        self.assertEqual(status, 201, payload)
        return payload["task"]

    def _create_schedule(self, bot_id: str, **extra: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "bot_id": bot_id,
            "theme": "RoomLinkage",
            "title": "Linked Schedule",
            "why": "Verify room_id linkage",
            "scheduled_at": T1,
            "duration_min": 30,
        }
        body.update(extra)
        status, payload = self._req("POST", "/api/schedules", body)
        self.assertEqual(status, 201, payload)
        return payload["schedule"]

    def test_schedule_create_and_update_inherit_parent_task_room_id(self) -> None:
        bot = self._create_bot("LinkBotCreate")
        task = self._create_task("Shipmas Milestone", assignees=[bot], room_id="grp:shipmas-2026")
        self.assertEqual(task["room_id"], "grp:shipmas-2026")

        # 1. Creating a schedule with task_id and omitted room_id inherits tasks.room_id.
        sched_inherited = self._create_schedule(
            bot,
            task_id=task["id"],
            title="Kickoff Review",
            scheduled_at=T1,
            create_only=True,
        )
        self.assertEqual(sched_inherited["task_id"], task["id"])
        self.assertEqual(sched_inherited["room_id"], "grp:shipmas-2026")

        # 2. Creating a schedule with task_id and blank room_id also inherits tasks.room_id.
        sched_blank = self._create_schedule(
            bot,
            task_id=task["id"],
            title="Blank Room Inherit",
            room_id="   ",
            scheduled_at=T2,
            create_only=True,
        )
        self.assertEqual(sched_blank["room_id"], "grp:shipmas-2026")

        # 3. Explicit non-empty room_id on POST /api/schedules is preserved.
        sched_explicit = self._create_schedule(
            bot,
            task_id=task["id"],
            title="Explicit Override Room",
            room_id="grp:custom-override",
            scheduled_at=T3,
            create_only=True,
        )
        self.assertEqual(sched_explicit["room_id"], "grp:custom-override")

        # 4. Creating a unified task with scheduled_at and room_id stamps room_id on its schedule.
        unified = self._create_task(
            "Unified Task With Schedule",
            assignees=[bot],
            room_id="grp:unified-create",
            scheduled_at=T1,
            duration_min=45,
        )
        self.assertEqual(unified["room_id"], "grp:unified-create")
        unified_sched_row = self._sqlite_one("SELECT * FROM bot_schedules WHERE task_id = ?", (unified["id"],))
        self.assertEqual(unified_sched_row["room_id"], "grp:unified-create")

        # 5. PATCH /api/schedules/:id linking to a task with room_id (when schedule room_id is null) inherits room_id.
        bare_task = self._create_task("Bare Task", assignees=[bot])
        self.assertIsNone(bare_task["room_id"])
        sched_patch = self._create_schedule(
            bot,
            task_id=bare_task["id"],
            title="Re-link via PATCH",
            scheduled_at=T2,
            create_only=True,
        )
        self.assertIsNone(sched_patch["room_id"])

        status, patched = self._req("PATCH", f"/api/schedules/{sched_patch['id']}", {"task_id": task["id"]})
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched["schedule"]["task_id"], task["id"])
        self.assertEqual(patched["schedule"]["room_id"], "grp:shipmas-2026")

    def test_updating_task_room_id_propagates_atomically_to_linked_schedules(self) -> None:
        bot = self._create_bot("LinkBotPropagate")
        task = self._create_task("Unlinked Task Initially", assignees=[bot])
        other_task = self._create_task("Other Task", assignees=[bot], room_id="grp:untouched")

        s1 = self._create_schedule(bot, task_id=task["id"], title="Step 1", scheduled_at=T1, create_only=True)
        s2 = self._create_schedule(
            bot, task_id=task["id"], title="Step 2", status="done", scheduled_at=T2, create_only=True
        )
        other_sched = self._create_schedule(
            bot, task_id=other_task["id"], title="Other Step", scheduled_at=T3, create_only=True
        )
        self.assertIsNone(s1["room_id"])
        self.assertIsNone(s2["room_id"])
        self.assertEqual(other_sched["room_id"], "grp:untouched")

        # Link task to grp:alpha -> both linked schedules receive grp:alpha atomically.
        status, patched = self._req("PATCH", f"/api/tasks/{task['id']}", {"room_id": "grp:alpha"})
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched["room_id"], "grp:alpha")
        self.assertEqual(self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s1["id"],))["room_id"], "grp:alpha")
        self.assertEqual(self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s2["id"],))["room_id"], "grp:alpha")
        self.assertEqual(
            self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (other_sched["id"],))["room_id"],
            "grp:untouched",
        )

        # Reassign task to grp:beta -> linked schedules follow to grp:beta.
        status, reassigned = self._req("PATCH", f"/api/tasks/{task['id']}", {"room_id": "grp:beta"})
        self.assertEqual(status, 200, reassigned)
        self.assertEqual(self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s1["id"],))["room_id"], "grp:beta")
        self.assertEqual(self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s2["id"],))["room_id"], "grp:beta")

        # Optimistic concurrency guard: stale expected_version must NOT modify schedules.
        status, conflict = self._req(
            "PATCH",
            f"/api/tasks/{task['id']}",
            {"room_id": "grp:should-not-apply", "expected_version": 1},
        )
        self.assertEqual(status, 409, conflict)
        self.assertEqual(self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s1["id"],))["room_id"], "grp:beta")
        self.assertEqual(self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s2["id"],))["room_id"], "grp:beta")

        # Opening a dedicated task topic room (POST /api/tasks/:id/room) also propagates room_id.
        task_open = self._create_task("Task Opened Later", assignees=[bot])
        s_open = self._create_schedule(bot, task_id=task_open["id"], title="Open Room Step", scheduled_at=T1, create_only=True)
        self.assertIsNone(s_open["room_id"])
        status, opened = self._req("POST", f"/api/tasks/{task_open['id']}/room")
        self.assertEqual(status, 200, opened)
        expected_task_room = f"task:{task_open['id']}"
        self.assertEqual(opened["task"]["room_id"], expected_task_room)
        self.assertEqual(
            self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s_open["id"],))["room_id"],
            expected_task_room,
        )

    def test_startup_backfill_repairs_blank_room_id_idempotently_without_overwriting_existing(self) -> None:
        bot = self._create_bot("LinkBotBackfill")
        task_with_room = self._create_task("Backfill Target Task", assignees=[bot], room_id="grp:backfill-room")
        task_no_room = self._create_task("Task Without Room", assignees=[bot])

        s_null = self._create_schedule(bot, task_id=task_with_room["id"], title="Legacy Null Room", scheduled_at=T1, create_only=True)
        s_blank = self._create_schedule(bot, task_id=task_with_room["id"], title="Legacy Blank Room", scheduled_at=T2, create_only=True)
        s_existing = self._create_schedule(
            bot,
            task_id=task_with_room["id"],
            title="Already Tagged Room",
            room_id="grp:keep-existing",
            scheduled_at=T3,
            create_only=True,
        )
        s_no_room = self._create_schedule(bot, task_id=task_no_room["id"], title="Parent Has No Room", scheduled_at=T1, create_only=True)

        # Simulate pre-migration legacy rows in SQLite while broker is stopped.
        self._stop_broker()
        self._sqlite_exec("UPDATE bot_schedules SET room_id = NULL WHERE id = ?", (s_null["id"],))
        self._sqlite_exec("UPDATE bot_schedules SET room_id = '   ' WHERE id = ?", (s_blank["id"],))
        before_count = int(self._sqlite_one("SELECT COUNT(*) AS cnt FROM bot_schedules")["cnt"])

        # First startup runs the idempotent backfill migration.
        self._start_broker()
        self.assertEqual(
            self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s_null["id"],))["room_id"],
            "grp:backfill-room",
        )
        self.assertEqual(
            self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s_blank["id"],))["room_id"],
            "grp:backfill-room",
        )
        self.assertEqual(
            self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s_existing["id"],))["room_id"],
            "grp:keep-existing",
        )
        self.assertIsNone(
            self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s_no_room["id"],))["room_id"],
        )
        after_first_count = int(self._sqlite_one("SELECT COUNT(*) AS cnt FROM bot_schedules")["cnt"])
        self.assertEqual(after_first_count, before_count)

        # Second restart must be a pure idempotent no-op.
        self._restart_broker()
        self.assertEqual(
            self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s_null["id"],))["room_id"],
            "grp:backfill-room",
        )
        self.assertEqual(
            self._sqlite_one("SELECT room_id FROM bot_schedules WHERE id = ?", (s_existing["id"],))["room_id"],
            "grp:keep-existing",
        )
        after_second_count = int(self._sqlite_one("SELECT COUNT(*) AS cnt FROM bot_schedules")["cnt"])
        self.assertEqual(after_second_count, before_count)

    def test_get_schedules_and_tasks_room_id_filter_matches_direct_and_parent_task_links(self) -> None:
        bot = self._create_bot("LinkBotQuery")
        task_room_a = self._create_task("Topic A Primary", assignees=[bot], room_id="grp:topic-a")
        task_child_a = self._create_task("Topic A Child", assignees=[bot], parent_room_id="grp:topic-a")
        task_no_room = self._create_task("Direct-Tagged Schedule Task", assignees=[bot])
        task_room_b = self._create_task("Topic B Primary", assignees=[bot], room_id="grp:topic-b")

        # 1. Schedule linked via tasks.room_id, then explicitly cleared to NULL in SQLite
        #    to prove GET /api/schedules?room_id=... still finds pre-backfill / parent-linked rows.
        s_via_task = self._create_schedule(
            bot, task_id=task_room_a["id"], title="Via Parent Task", scheduled_at=T1, create_only=True
        )
        self._sqlite_exec("UPDATE bot_schedules SET room_id = NULL WHERE id = ?", (s_via_task["id"],))

        # 2. Schedule directly carrying room_id='grp:topic-a' while parent task has room_id=NULL.
        s_direct = self._create_schedule(
            bot,
            task_id=task_no_room["id"],
            title="Direct Schedule Room",
            room_id="grp:topic-a",
            scheduled_at=T2,
            create_only=True,
        )
        self._sqlite_exec("UPDATE tasks SET room_id = NULL WHERE id = ?", (task_no_room["id"],))

        # 3. Unrelated schedule in grp:topic-b.
        s_other = self._create_schedule(
            bot, task_id=task_room_b["id"], title="Other Topic Schedule", scheduled_at=T3, create_only=True
        )

        # Query GET /api/schedules?room_id=grp:topic-a
        q_a = urllib.parse.quote("grp:topic-a", safe="")
        status, res_a = self._req("GET", f"/api/schedules?room_id={q_a}")
        self.assertEqual(status, 200, res_a)
        returned_ids = {int(item["id"]) for item in res_a["schedules"]}
        self.assertEqual(returned_ids, {int(s_via_task["id"]), int(s_direct["id"])})
        self.assertNotIn(int(s_other["id"]), returned_ids)
        self.assertEqual(res_a["counts"]["total"], 2)

        # Query GET /api/schedules?room_id=grp:topic-b
        q_b = urllib.parse.quote("grp:topic-b", safe="")
        status, res_b = self._req("GET", f"/api/schedules?room_id={q_b}")
        self.assertEqual(status, 200, res_b)
        self.assertEqual([int(item["id"]) for item in res_b["schedules"]], [int(s_other["id"])])
        self.assertEqual(res_b["counts"]["total"], 1)

        # Query GET /api/tasks?room_id=grp:topic-a matches both room_id and parent_room_id.
        status, tasks_a = self._req("GET", f"/api/tasks?room_id={q_a}")
        self.assertEqual(status, 200, tasks_a)
        task_ids_a = {int(item["id"]) for item in tasks_a["tasks"]}
        self.assertEqual(task_ids_a, {int(task_room_a["id"]), int(task_child_a["id"])})
        self.assertNotIn(int(task_room_b["id"]), task_ids_a)


if __name__ == "__main__":
    unittest.main()
