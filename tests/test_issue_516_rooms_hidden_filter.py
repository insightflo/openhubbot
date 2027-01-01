"""Issue #516 regression tests: server-side exclusion of hidden task rooms.

Covers:
1. 239+ hidden completed `task:*` rooms (including `task:13`, status `done`/`completed`)
   persisted in `hub_settings.ui_hidden_task_rooms` with `auto_hide_completed=true`,
   plus active `task:*` rooms and `grp:*` rooms (including archived groups):
   - `GET /rooms`, `GET /api/rooms`, `?kind=task`, `?kind=all`, `?q=...` exclude
     all 239 hidden rooms by default (`task:13` absent, active tasks & groups present).
   - `?include_hidden=1` and `?include_hidden=true` return all hidden rooms (`task:13`
     present); `?include_hidden=0` / `false` exclude them; invalid values return 400.
   - Bot RPC `POST /list-rooms` and MCP `list_rooms` match default exclusion and
     support `include_hidden: true`.
2. `snapshot()` compatibility for existing mobile v0.8.89 and web clients:
   - Hidden completed rooms whose task fell outside the bounded 120-task
     `snapshot().tasks` window (e.g., `task:13`) are excluded from `snapshot().rooms`
     so clients relying on `taskForRoom(id)` cannot resurrect them as active.
   - In-window hidden completed rooms (whose task IS in `snapshot().tasks`) remain
     in `snapshot().rooms` so existing restore sheets and auto-hide counters keep working.
3. `auto_hide_completed=true` hides completed `task:*` rooms even before
   `POST /rooms/hide-completed` adds them to `hidden_room_ids`, while
   `auto_hide_completed=false` hides only explicit `hidden_room_ids`.
4. `GET /rooms/hidden` and `PUT /rooms/hidden` restore immediately surfaces
   a restored room in `GET /rooms?kind=task`.
5. `is_ghost` metadata is preserved accurately on both visible and hidden
   (`include_hidden=1`) ghost task rooms.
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
TOKEN = "test-issue-516-rooms-hidden-filter-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Issue516RoomsHiddenFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "peers.db"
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
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2.0)
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw.strip() else {})
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"raw": raw}
            return err.code, parsed

    def _register_bot(self, name: str, pid: int) -> str:
        status, reg = self._req(
            "POST",
            "/register",
            {
                "pid": pid,
                "cwd": "/tmp",
                "git_root": None,
                "tty": None,
                "summary": name,
                "logical_name": name,
            },
        )
        self.assertEqual(status, 200, reg)
        return str(reg["id"])

    def _create_human(self, alias: str = "Operator516") -> str:
        status, human = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "role": "human", "summary": "Human Operator"},
        )
        self.assertEqual(status, 201, human)
        return str(human["id"])

    def _create_task(self, **body: object) -> dict:
        status, created = self._req("POST", "/api/tasks", body)
        self.assertEqual(status, 201, created)
        return created

    def _rooms_by_id(self, path: str) -> dict[str, dict]:
        status, data = self._req("GET", path)
        self.assertEqual(status, 200, data)
        return {room["id"]: room for room in data["rooms"]}

    def _mcp_tool(self, peer_id: str, request_id: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{self.base}/mcp?peer={urllib.parse.quote(peer_id)}",
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                }
            ).encode("utf-8"),
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        result = res["result"]
        payload = json.loads(result["content"][0]["text"])
        self.assertFalse(result["isError"], payload)
        return payload

    def _seed_239_hidden_rooms_and_active_rooms(self, bot_id: str) -> tuple[list[str], list[str], list[str]]:
        """Seed 239 completed task:* rooms (1..239, including task:13) + 3 active task rooms + 2 grp rooms."""
        hidden_ids: list[str] = []
        active_ids: list[str] = []
        group_ids = ["grp:live-516", "grp:archived-516"]

        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            members_json = json.dumps([bot_id])
            for idx in range(1, 240):
                room_id = f"task:{idx}"
                hidden_ids.append(room_id)
                day = 1 + (idx // 24)
                hour = idx % 24
                ts = f"2026-01-{day:02d}T{hour:02d}:00:00.000Z"
                title = f"완료 업무 #{idx}" + (" (레거시 13번)" if idx == 13 else "")
                conn.execute(
                    """
                    INSERT INTO tasks (id, title, description, status, priority, assignees_json, responded_json,
                                       updates_json, room_id, created_by, auto_created, created_at, updated_at, completed_at)
                    VALUES (?, ?, '', 'done', 'normal', ?, '[]', '[]', ?, 'dashboard', 0, ?, ?, ?)
                    """,
                    (idx, title, members_json, room_id, ts, ts, ts),
                )
                conn.execute(
                    """
                    INSERT INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at,
                                            created_by, auto_created, status, completed_at)
                    VALUES (?, ?, ?, 0, 0, ?, ?, 'dashboard', 0, 'completed', ?)
                    """,
                    (room_id, f"📋 #{idx} {title}", members_json, ts, ts, ts),
                )

            for offset, (status_val, title) in enumerate(
                [
                    ("in_progress", "활성 진행 업무 Alpha"),
                    ("review", "활성 검토 업무 Beta"),
                    ("queued", "활성 대기 업무 Gamma"),
                ],
                start=240,
            ):
                room_id = f"task:{offset}"
                active_ids.append(room_id)
                ts = f"2026-03-01T0{offset - 239}:00:00.000Z"
                conn.execute(
                    """
                    INSERT INTO tasks (id, title, description, status, priority, assignees_json, responded_json,
                                       updates_json, room_id, created_by, auto_created, created_at, updated_at, completed_at)
                    VALUES (?, ?, '', ?, 'normal', ?, '[]', '[]', ?, 'dashboard', 0, ?, ?, NULL)
                    """,
                    (offset, title, status_val, members_json, room_id, ts, ts),
                )
                conn.execute(
                    """
                    INSERT INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at,
                                            created_by, auto_created, status, completed_at)
                    VALUES (?, ?, ?, 0, 0, ?, ?, 'dashboard', 0, 'active', NULL)
                    """,
                    (room_id, f"📋 #{offset} {title}", members_json, ts, ts),
                )

            for grp_id, name in [("grp:live-516", "Live Group 516"), ("grp:archived-516", "Archived Group 516")]:
                ts = "2026-03-01T10:00:00.000Z"
                conn.execute(
                    """
                    INSERT INTO chat_rooms (id, name, members_json, bot_relay, deleted, created_at, updated_at,
                                            created_by, auto_created, status, completed_at)
                    VALUES (?, ?, ?, 0, 0, ?, ?, 'dashboard', 0, 'active', NULL)
                    """,
                    (grp_id, name, members_json, ts, ts),
                )

            conn.execute(
                "INSERT INTO hub_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (
                    "ui_hidden_task_rooms",
                    json.dumps({"hidden_room_ids": hidden_ids, "auto_hide_completed": True}),
                ),
            )
            conn.execute(
                "INSERT INTO hub_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (
                    "ui_archived_group_rooms",
                    json.dumps({"hidden_group_room_ids": ["grp:archived-516"]}),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        return hidden_ids, active_ids, group_ids

    def test_239_hidden_rooms_including_task_13_excluded_by_default_and_opt_in_with_include_hidden(self) -> None:
        bot_id = self._register_bot("HiddenFilterBot516", pid=51601)
        hidden_ids, active_ids, group_ids = self._seed_239_hidden_rooms_and_active_rooms(bot_id)
        self.assertEqual(len(hidden_ids), 239)
        self.assertIn("task:13", hidden_ids)

        # 1. GET /rooms?kind=task and GET /api/rooms?kind=task exclude all 239 hidden rooms (including task:13).
        for path in ("/rooms?kind=task", "/api/rooms?kind=task", "/rooms?kind=task&include_hidden=0", "/api/rooms?kind=task&include_hidden=false"):
            rooms = self._rooms_by_id(path)
            self.assertEqual(set(rooms.keys()), set(active_ids), path)
            self.assertNotIn("task:13", rooms, path)
            self.assertTrue(set(rooms.keys()).isdisjoint(hidden_ids), path)

        # 2. Bare GET /rooms, GET /api/rooms, and ?kind=all omit hidden task rooms while keeping active tasks and grp:* rooms.
        expected_visible = set(active_ids) | set(group_ids)
        for path in ("/rooms", "/api/rooms", "/rooms?kind=all", "/api/rooms?kind=all"):
            rooms = self._rooms_by_id(path)
            self.assertEqual(set(rooms.keys()), expected_visible, path)
            self.assertNotIn("task:13", rooms, path)
            # Group rooms (even archived) remain visible on /rooms to preserve existing archive contract.
            self.assertIn("grp:archived-516", rooms, path)
            self.assertIn("grp:live-516", rooms, path)

        # 3. Search queries (?q=...) never leak hidden rooms by default, while matching active rooms.
        self.assertEqual(self._rooms_by_id("/rooms?kind=task&q=task:13"), {})
        self.assertEqual(self._rooms_by_id(f"/api/rooms?kind=task&q={urllib.parse.quote('레거시 13번')}"), {})
        matched_active = self._rooms_by_id("/rooms?kind=task&q=Alpha")
        self.assertEqual(set(matched_active.keys()), {"task:240"})

        # 4. Opt-in ?include_hidden=1 and ?include_hidden=true return ALL 239 hidden rooms including task:13.
        expected_all_tasks = set(hidden_ids) | set(active_ids)
        for path in ("/rooms?kind=task&include_hidden=1", "/api/rooms?kind=task&include_hidden=true"):
            rooms = self._rooms_by_id(path)
            self.assertEqual(set(rooms.keys()), expected_all_tasks, path)
            self.assertIn("task:13", rooms, path)
            self.assertEqual(rooms["task:13"]["status"], "completed")
            self.assertEqual(rooms["task:13"]["task_status"], "done")

        found_13 = self._rooms_by_id("/rooms?kind=task&q=task:13&include_hidden=1")
        self.assertIn("task:13", found_13)

        # 5. Invalid include_hidden flag is rejected cleanly with 400.
        status, err = self._req("GET", "/rooms?kind=task&include_hidden=maybe")
        self.assertEqual(status, 400, err)
        self.assertIn("include_hidden", str(err.get("message", "")))

        # 6. Bot RPC POST /list-rooms and MCP list_rooms exclude hidden rooms by default and support include_hidden=True.
        status, rpc_default = self._req("POST", "/list-rooms", {"kind": "task"})
        self.assertEqual(status, 200, rpc_default)
        self.assertEqual({r["id"] for r in rpc_default["rooms"]}, set(active_ids))
        self.assertNotIn("task:13", {r["id"] for r in rpc_default["rooms"]})

        status, rpc_all = self._req("POST", "/list-rooms", {"kind": "task", "include_hidden": True})
        self.assertEqual(status, 200, rpc_all)
        self.assertEqual({r["id"] for r in rpc_all["rooms"]}, expected_all_tasks)
        self.assertIn("task:13", {r["id"] for r in rpc_all["rooms"]})

        mcp_default = self._mcp_tool(bot_id, 1, "list_rooms", {"kind": "task"})
        self.assertEqual({r["id"] for r in mcp_default["rooms"]}, set(active_ids))
        self.assertNotIn("task:13", {r["id"] for r in mcp_default["rooms"]})

        mcp_all = self._mcp_tool(bot_id, 2, "list_rooms", {"kind": "task", "include_hidden": True})
        self.assertEqual({r["id"] for r in mcp_all["rooms"]}, expected_all_tasks)
        self.assertIn("task:13", {r["id"] for r in mcp_all["rooms"]})

        # 7. snapshot() compatibility for existing mobile v0.8.89 & web:
        #    - task:13 fell outside the 120-task snapshot window -> MUST be excluded from snapshot().rooms
        #    - active tasks & grp:* rooms -> MUST be present in snapshot().rooms
        #    - recent hidden completed tasks INSIDE snapshot().tasks (e.g. task:239) -> preserved for restore UI
        status, snap = self._req("GET", "/api/snapshot")
        self.assertEqual(status, 200, snap)
        snap_task_ids = {int(t["id"]) for t in snap["tasks"]}
        snap_room_ids = {r["id"] for r in snap["rooms"]}
        self.assertNotIn(13, snap_task_ids, "task 13 should be outside the bounded 120-task snapshot window")
        self.assertNotIn("task:13", snap_room_ids, "out-of-window hidden task:13 must NOT leak in snapshot().rooms")
        for rid in active_ids + group_ids:
            self.assertIn(rid, snap_room_ids)
        # Every hidden task room that remains in snapshot().rooms MUST have its task in snapshot().tasks.
        for rid in snap_room_ids:
            if rid in hidden_ids:
                tid = int(rid.split(":", 1)[1])
                self.assertIn(tid, snap_task_ids, f"hidden room {rid} in snapshot().rooms lacks task in snapshot().tasks")
        self.assertIn(239, snap_task_ids)
        self.assertIn("task:239", snap_room_ids, "in-window completed room stays in snapshot().rooms for restore sheet")

    def test_auto_hide_completed_and_explicit_hidden_ids_and_restore_roundtrip(self) -> None:
        bot_id = self._register_bot("AutoHideBot516", pid=51602)

        done_unlisted = self._create_task(title="자동숨김 미등록 완료방", assignees=[bot_id], status="done", open_room=True)
        done_listed = self._create_task(title="명시숨김 완료방", assignees=[bot_id], status="done", open_room=True)
        active = self._create_task(title="진행중 활성방", assignees=[bot_id], status="in_progress", open_room=True)

        done_unlisted_room = f"task:{done_unlisted['task']['id']}"
        done_listed_room = f"task:{done_listed['task']['id']}"
        active_room = f"task:{active['task']['id']}"

        # Default prefs (auto_hide_completed=false, hidden_room_ids=[]): all 3 task rooms visible.
        self.assertEqual(
            set(self._rooms_by_id("/rooms?kind=task").keys()),
            {done_unlisted_room, done_listed_room, active_room},
        )

        # Case A: auto_hide_completed=true with empty hidden_room_ids excludes BOTH completed rooms,
        # never excludes the active room, and include_hidden=1 returns all 3.
        status, saved = self._req("PUT", "/rooms/hidden", {"hidden_room_ids": [], "auto_hide_completed": True})
        self.assertEqual(status, 200, saved)
        self.assertEqual(set(self._rooms_by_id("/rooms?kind=task").keys()), {active_room})
        self.assertEqual(set(self._rooms_by_id("/api/rooms?kind=task").keys()), {active_room})
        self.assertEqual(
            set(self._rooms_by_id("/rooms?kind=task&include_hidden=1").keys()),
            {done_unlisted_room, done_listed_room, active_room},
        )

        # Case B: auto_hide_completed=false with explicit hidden_room_ids=[done_listed_room]
        # hides ONLY done_listed_room; done_unlisted_room and active_room are visible.
        status, saved = self._req(
            "PUT",
            "/rooms/hidden",
            {"hidden_room_ids": [done_listed_room], "auto_hide_completed": False},
        )
        self.assertEqual(status, 200, saved)
        self.assertEqual(set(self._rooms_by_id("/rooms?kind=task").keys()), {done_unlisted_room, active_room})
        self.assertEqual(
            set(self._rooms_by_id("/rooms?kind=task&include_hidden=true").keys()),
            {done_unlisted_room, done_listed_room, active_room},
        )

        # GET /rooms/hidden still returns exact prefs.
        status, prefs = self._req("GET", "/rooms/hidden")
        self.assertEqual(status, 200, prefs)
        self.assertEqual(prefs["hidden_room_ids"], [done_listed_room])
        self.assertIs(prefs["auto_hide_completed"], False)

        # Restore done_listed_room via PUT /rooms/hidden -> immediately reappears in GET /rooms?kind=task.
        status, restored = self._req("PUT", "/rooms/hidden", {"hidden_room_ids": [], "auto_hide_completed": False})
        self.assertEqual(status, 200, restored)
        self.assertEqual(
            set(self._rooms_by_id("/rooms?kind=task").keys()),
            {done_unlisted_room, done_listed_room, active_room},
        )

    def test_a_reopened_room_is_listed_again_though_its_id_is_still_hidden(self) -> None:
        human_id = self._create_human("Reopener516")
        bot_id = self._register_bot("ReopenBot516", pid=51604)
        by_message = self._create_task(title="말로 다시 연 업무", assignees=[bot_id], status="done", open_room=True)
        by_status = self._create_task(title="상태로 다시 연 업무", assignees=[bot_id], status="done", open_room=True)
        rooms = [f"task:{item['task']['id']}" for item in (by_message, by_status)]
        status, hidden = self._req("POST", "/rooms/hide-completed", {})
        self.assertEqual(status, 200, hidden)
        self.assertEqual(self._rooms_by_id("/rooms?kind=task"), {})

        status, sent = self._req(
            "POST", "/api/messages", {"from_id": human_id, "to_id": bot_id, "text": "이거 다시 봐 줘", "room_id": rooms[0]}
        )
        self.assertEqual(status, 201, sent)
        status, patched = self._req("POST", "/update-task", {"id": by_status["task"]["id"], "status": "in_progress"})
        self.assertEqual(status, 200, patched)

        status, prefs = self._req("GET", "/rooms/hidden")
        self.assertEqual(sorted(prefs["hidden_room_ids"]), sorted(rooms))
        self.assertEqual(set(self._rooms_by_id("/rooms?kind=task")), set(rooms))
        status, listed = self._req("POST", "/list-rooms", {"kind": "task"})
        self.assertEqual({room["id"] for room in listed["rooms"]}, set(rooms))
        listed = self._mcp_tool(bot_id, 1, "list_rooms", {"kind": "task"})
        self.assertEqual({room["id"] for room in listed["rooms"]}, set(rooms))
        status, snap = self._req("GET", "/api/snapshot")
        self.assertLessEqual(set(rooms), {room["id"] for room in snap["rooms"]})

    def test_restoring_one_room_does_not_bring_old_finished_rooms_back_as_active(self) -> None:
        bot_id = self._register_bot("RestoreBot516", pid=51605)
        self._seed_239_hidden_rooms_and_active_rooms(bot_id)
        # 1..49 were hidden by the switch alone. Restoring one room in the app
        # turns the switch off and pins only the finished rooms the app knows.
        pinned = [f"task:{idx}" for idx in range(50, 239)]
        status, saved = self._req("PUT", "/rooms/hidden", {"hidden_room_ids": pinned, "auto_hide_completed": False})
        self.assertEqual(status, 200, saved)
        status, snap = self._req("GET", "/api/snapshot")
        self.assertEqual(status, 200, snap)
        known = {f"task:{task['id']}" for task in snap["tasks"]}
        task_rooms = {room["id"] for room in snap["rooms"] if room["id"].startswith("task:")}
        self.assertEqual(task_rooms - known, set())
        self.assertIn("task:239", task_rooms)
        self.assertLessEqual({"task:240", "task:241", "task:242"}, task_rooms)

    def test_is_ghost_metadata_preserved_for_visible_and_hidden_ghost_rooms(self) -> None:
        human_id = self._create_human()
        bot_id = self._register_bot("GhostFilterBot516", pid=51603)

        # 0-message active ghost room (not hidden)
        active_ghost = self._create_task(title="활성 유령방", assignees=[bot_id], status="in_progress", open_room=True)
        active_ghost_room = f"task:{active_ghost['task']['id']}"

        # 1-message unanswered done ghost room
        done_ghost = self._create_task(
            title="완료 미응답 유령방",
            assignees=[bot_id],
            status="done",
            open_room=True,
            dispatch=True,
            from_id=human_id,
        )
        done_ghost_room = f"task:{done_ghost['task']['id']}"

        # With default prefs, both ghost rooms are returned with accurate is_ghost metadata.
        rooms_default = self._rooms_by_id("/api/rooms?kind=task")
        self.assertIn(active_ghost_room, rooms_default)
        self.assertTrue(rooms_default[active_ghost_room]["is_ghost"])
        self.assertEqual(rooms_default[active_ghost_room]["message_count"], 0)
        self.assertIn(done_ghost_room, rooms_default)
        self.assertTrue(rooms_default[done_ghost_room]["is_ghost"])
        self.assertEqual(rooms_default[done_ghost_room]["message_count"], 1)

        # Hide completed rooms -> done ghost room is excluded from default /rooms,
        # active ghost room stays visible with is_ghost=True, and include_hidden=1
        # restores the hidden done ghost room with is_ghost=True preserved.
        status, hidden = self._req("POST", "/rooms/hide-completed", {})
        self.assertEqual(status, 200, hidden)
        self.assertIn(done_ghost_room, hidden["hidden_room_ids"])

        rooms_after_hide = self._rooms_by_id("/rooms?kind=task")
        self.assertNotIn(done_ghost_room, rooms_after_hide)
        self.assertIn(active_ghost_room, rooms_after_hide)
        self.assertTrue(rooms_after_hide[active_ghost_room]["is_ghost"])

        rooms_with_hidden = self._rooms_by_id("/rooms?kind=task&include_hidden=1")
        self.assertIn(done_ghost_room, rooms_with_hidden)
        self.assertTrue(rooms_with_hidden[done_ghost_room]["is_ghost"])
        self.assertEqual(rooms_with_hidden[done_ghost_room]["message_count"], 1)


if __name__ == "__main__":
    unittest.main()
