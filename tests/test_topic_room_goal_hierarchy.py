"""Live-broker tests for topic-room goal hierarchy (tasks.parent_room_id)."""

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
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-topic-room-goal-hierarchy-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class TopicRoomGoalHierarchyLiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name).resolve() / "peers.db"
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
        raise RuntimeError("Broker failed to start in time")

    def tearDown(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=4.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2.0)
        self.tmp.cleanup()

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

    def _sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def _sqlite_executemany(self, sql: str, rows: list[tuple[Any, ...]]) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.executemany(sql, rows)
            conn.commit()
        finally:
            conn.close()

    def _create_worker(self, alias: str = "GoalWorker") -> str:
        status, payload = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": "bot", "summary": f"{alias} test peer"},
        )
        self.assertEqual(status, 201, payload)
        return str(payload["id"])

    def _create_goal_room(self, room_id: str, member: str = "hubbot") -> None:
        status, payload = self._req(
            "POST",
            "/api/rooms",
            {"id": room_id, "name": "Merry Shipmas 2026", "members": [member]},
        )
        self.assertEqual(status, 201, payload)

    def _list_tasks(self) -> list[dict[str, Any]]:
        status, payload = self._req("GET", "/api/tasks")
        self.assertEqual(status, 200, payload)
        return payload["tasks"]

    def _snapshot(self) -> dict[str, Any]:
        status, payload = self._req("GET", "/api/snapshot")
        self.assertEqual(status, 200, payload)
        return payload

    def test_post_persists_parent_room_id_and_get_and_snapshot_expose_it(self) -> None:
        worker = self._create_worker()
        goal_room = "grp:goal-shipmas"
        self._create_goal_room(goal_room, worker)

        status, created = self._req(
            "POST",
            "/api/tasks",
            {
                "title": "prepare shipmas demo",
                "assignees": [worker],
                "parent_room_id": f"  {goal_room}  ",
            },
        )
        self.assertEqual(status, 201, created)
        task = created["task"]
        task_id = int(task["id"])
        self.assertEqual(task["parent_room_id"], goal_room)
        # Task topic rooms are opt-in: default creation leaves room_id unset.
        self.assertIsNone(task.get("room_id"))

        # Explicit open_room: true provisions task:<id> while keeping parent_room_id.
        status, opened = self._req(
            "POST",
            "/api/tasks",
            {
                "title": "prepare shipmas demo (open room)",
                "assignees": [worker],
                "parent_room_id": f"  {goal_room}  ",
                "open_room": True,
            },
        )
        self.assertEqual(status, 201, opened)
        opened_task = opened["task"]
        opened_task_id = int(opened_task["id"])
        self.assertEqual(opened_task["parent_room_id"], goal_room)
        self.assertEqual(opened_task.get("room_id"), f"task:{opened_task_id}")

        listed = {item["id"]: item for item in self._list_tasks()}
        self.assertEqual(listed[task_id]["parent_room_id"], goal_room)

        status, single = self._req("GET", f"/api/tasks/{task_id}")
        self.assertEqual(status, 200, single)
        self.assertEqual(single["task"]["parent_room_id"], goal_room)

        snapshot = self._snapshot()
        snap_tasks = {item["id"]: item for item in snapshot["tasks"]}
        self.assertEqual(snap_tasks[task_id]["parent_room_id"], goal_room)

    def test_patch_updates_preserves_and_clears_parent_room_id(self) -> None:
        goal_room = "grp:goal-patch"
        self._create_goal_room(goal_room)
        status, created = self._req("POST", "/api/tasks", {"title": "patch parent container"})
        self.assertEqual(status, 201, created)
        task_id = int(created["task"]["id"])
        self.assertIsNone(created["task"]["parent_room_id"])

        status, patched = self._req(
            "PATCH",
            f"/api/tasks/{task_id}",
            {"parent_room_id": f"  {goal_room}  "},
        )
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched["parent_room_id"], goal_room)

        status, preserved = self._req("PATCH", f"/api/tasks/{task_id}", {"title": "renamed without parent patch"})
        self.assertEqual(status, 200, preserved)
        self.assertEqual(preserved["parent_room_id"], goal_room)

        status, cleared_by_empty = self._req("PATCH", f"/api/tasks/{task_id}", {"parent_room_id": "   "})
        self.assertEqual(status, 200, cleared_by_empty)
        self.assertIsNone(cleared_by_empty["parent_room_id"])

        status, repatched = self._req("PATCH", f"/api/tasks/{task_id}", {"parent_room_id": goal_room})
        self.assertEqual(status, 200, repatched)
        self.assertEqual(repatched["parent_room_id"], goal_room)

        status, cleared_by_null = self._req("PATCH", f"/api/tasks/{task_id}", {"parent_room_id": None})
        self.assertEqual(status, 200, cleared_by_null)
        self.assertIsNone(cleared_by_null["parent_room_id"])

    def test_rooms_and_snapshot_expose_batch_child_task_ids_in_id_order(self) -> None:
        alpha = "grp:goal-alpha"
        other = "grp:goal-other"
        self._create_goal_room(alpha)
        self._create_goal_room(other)

        child_ids: list[int] = []
        for title in ("alpha child one", "alpha child two"):
            status, created = self._req(
                "POST",
                "/api/tasks",
                {"title": title, "parent_room_id": alpha},
            )
            self.assertEqual(status, 201, created)
            child_ids.append(int(created["task"]["id"]))

        status, other_created = self._req(
            "POST",
            "/api/tasks",
            {"title": "other child", "parent_room_id": other},
        )
        self.assertEqual(status, 201, other_created)
        other_child_id = int(other_created["task"]["id"])

        status, unparented = self._req("POST", "/api/tasks", {"title": "unparented"})
        self.assertEqual(status, 201, unparented)
        unparented_id = int(unparented["task"]["id"])

        status, rooms_payload = self._req("GET", "/api/rooms")
        self.assertEqual(status, 200, rooms_payload)
        rooms = {room["id"]: room for room in rooms_payload["rooms"]}
        self.assertEqual(rooms[alpha].get("child_task_ids"), sorted(child_ids))
        self.assertEqual(rooms[other].get("child_task_ids"), [other_child_id])
        self.assertNotIn(unparented_id, rooms[alpha].get("child_task_ids", []))

        snapshot = self._snapshot()
        snap_rooms = {room["id"]: room for room in snapshot["rooms"]}
        self.assertEqual(snap_rooms[alpha].get("child_task_ids"), sorted(child_ids))
        self.assertEqual(snap_rooms[other].get("child_task_ids"), [other_child_id])

    def test_rooms_and_snapshot_expose_batch_goal_summary_beyond_task_slice(self) -> None:
        alpha = "grp:goal-summary-alpha"
        fallback_room = "grp:goal-summary-fallback"
        self._create_goal_room(alpha)
        self._create_goal_room(fallback_room)

        base = datetime(2027, 1, 1, tzinfo=timezone.utc)

        def iso_at(minutes: int) -> str:
            return (base + timedelta(minutes=minutes)).isoformat(timespec="milliseconds").replace("+00:00", "Z")

        rows: list[tuple[str, str, str, str, str]] = []
        for idx in range(70):
            rows.append((f"done child {idx + 1}", "done", alpha, iso_at(idx), iso_at(500 + idx)))
        for idx in range(52):
            status = "queued" if idx % 2 == 0 else "in_progress"
            rows.append((f"active child {idx + 1}", status, alpha, iso_at(100 + idx), iso_at(300 + idx)))
        for idx in range(3):
            rows.append((f"review child {idx + 1}", "review", alpha, iso_at(160 + idx), iso_at(400 + idx)))
        rows.extend(
            [
                ("done fallback older", "done", fallback_room, iso_at(10), iso_at(100)),
                ("done fallback newest", "done", fallback_room, iso_at(11), iso_at(101)),
            ]
        )
        self._sqlite_executemany(
            "INSERT INTO tasks (title, status, assignees_json, parent_room_id, created_at, updated_at) "
            "VALUES (?, ?, '[\"hubbot\"]', ?, ?, ?)",
            rows,
        )

        expected_alpha = {
            "total": 125,
            "done": 70,
            "active": 55,
            "review": 3,
            "latest_summary": "review child 3",
        }
        expected_fallback = {
            "total": 2,
            "done": 2,
            "active": 0,
            "review": 0,
            "latest_summary": "done fallback newest",
        }

        status, rooms_payload = self._req("GET", "/api/rooms")
        self.assertEqual(status, 200, rooms_payload)
        rooms = {room["id"]: room for room in rooms_payload["rooms"]}
        self.assertEqual(len(rooms[alpha].get("child_task_ids", [])), 125)
        self.assertEqual(rooms[alpha].get("goal_summary"), expected_alpha)
        self.assertEqual(rooms[fallback_room].get("goal_summary"), expected_fallback)

        snapshot = self._snapshot()
        self.assertEqual(len(snapshot["tasks"]), 120)
        snap_rooms = {room["id"]: room for room in snapshot["rooms"]}
        self.assertEqual(snap_rooms[alpha].get("goal_summary"), expected_alpha)
        self.assertEqual(snap_rooms[fallback_room].get("goal_summary"), expected_fallback)

    def test_parent_room_index_exists(self) -> None:
        index_names = {row[1] for row in self._sqlite_all("PRAGMA index_list('tasks')")}
        self.assertIn("idx_tasks_parent_room_id", index_names)


if __name__ == "__main__":
    unittest.main()
