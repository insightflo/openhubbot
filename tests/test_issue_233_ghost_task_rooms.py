"""Issue #233 gate-1 regression contracts for lazy task rooms, DM-first delivery,
and ghost-room filtering.

Covers:
1. Lazy task room creation on the first `task:<id>` message (none on rejected
   requests or unknown tasks).
2. Unthreaded DM replies with 2+ open tasks in `direct:<bot>` never mis-attach;
   threaded `reply_to` attaches strictly to the matching task; an intermediate
   reply followed by a final reply still anchors to the original kickoff id.
3. Bot replies to `hubbot` (`handleHubBotBotReport`) referencing the task
   kickoff populate `responded_json` and flip `is_ghost` to false.
4. `is_ghost` batch calculation (0-msg, done 1-msg unanswered, active 1-msg,
   answered).
5. Web sidebar ghost filter (`ktmShouldHideGhostTaskRoom`) and `sidebarSig`
   including `is_ghost`, plus the 32-messenger-room-controls.js line budget.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
ROOM_CONTROLS_JS = REPO_ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
VISUALS_JS = REPO_ROOT / "web" / "dashboard" / "js" / "35-messenger-visuals.js"
DASHBOARD_HTML = REPO_ROOT / "dashboard.html"
TOKEN = "test-issue-233-ghost-rooms-token"

KICKOFF_ISSUE = "점검 보고서 작성"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class GhostTaskRoomsTests(unittest.TestCase):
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
            }
        )
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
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
        self.tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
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

    def _create_human(self, alias: str = "Operator233") -> str:
        status, human = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "role": "human", "summary": "Human Operator"},
        )
        self.assertEqual(status, 201, human)
        return str(human["id"])

    def _rooms(self) -> dict[str, dict]:
        status, data = self._req("GET", "/api/rooms")
        self.assertEqual(status, 200, data)
        return {room["id"]: room for room in data["rooms"]}

    def _tasks(self) -> dict[int, dict]:
        status, data = self._req("GET", "/api/tasks")
        self.assertEqual(status, 200, data)
        return {int(task["id"]): task for task in data["tasks"]}

    def _create_task(self, **body: object) -> dict:
        status, created = self._req("POST", "/api/tasks", body)
        self.assertEqual(status, 201, created)
        return created

    # -- 1. lazy creation ------------------------------------------------

    def test_lazy_task_room_creation_and_rejected_requests_leave_no_rooms(self) -> None:
        human_id = self._create_human()
        bot_id = self._register_bot("LazyBot233", pid=42331)
        created = self._create_task(title="게으른 업무방", assignees=[bot_id], room_id=f"direct:{bot_id}")
        tid = int(created["task"]["id"])
        task_room_id = f"task:{tid}"
        self.assertNotIn(task_room_id, self._rooms())

        # Rejected requests must not materialize an empty room.
        status, _ = self._req("POST", "/api/messages", {"from_id": human_id, "room_id": task_room_id, "text": "no target"})
        self.assertEqual(status, 400)
        status, _ = self._req("POST", "/api/messages", {"from_id": human_id, "to_id": 123, "room_id": task_room_id, "text": "bad target"})
        self.assertEqual(status, 400)
        status, _ = self._req("POST", "/api/messages", {"from_id": human_id, "to_id": bot_id, "room_id": "task:abc", "text": "bad room"})
        self.assertEqual(status, 201)  # malformed task id is not a lazy-room trigger
        self.assertNotIn(task_room_id, self._rooms())
        self.assertNotIn("task:abc", self._rooms())

        # Unknown task id: hash would not map to a task, so no room is created.
        status, _ = self._req(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": bot_id, "room_id": "task:9999", "text": "no such task"},
        )
        self.assertIn(status, (201, 400))
        self.assertNotIn("task:9999", self._rooms())

        # First real message lazily creates the task room.
        status, sent = self._req(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": bot_id, "room_id": task_room_id, "text": "주제방 첫 메시지"},
        )
        self.assertEqual(status, 201, sent)
        rooms = self._rooms()
        self.assertIn(task_room_id, rooms)
        self.assertEqual(rooms[task_room_id]["members"], [bot_id])
        self.assertEqual(rooms[task_room_id]["message_count"], 1)
        self.assertFalse(rooms[task_room_id]["is_ghost"])

        # Idempotent: a second message reuses the same room.
        status, sent2 = self._req(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": bot_id, "room_id": task_room_id, "text": "두 번째 메시지"},
        )
        self.assertEqual(status, 201, sent2)
        self.assertEqual(self._rooms()[task_room_id]["message_count"], 2)

    # -- 2. DM reply attachment -----------------------------------------

    def test_unthreaded_dm_reply_with_multiple_open_tasks_does_not_misattach(self) -> None:
        human_id = self._create_human()
        bot_id = self._register_bot("DmBot233", pid=42332)
        dm_room = f"direct:{bot_id}"
        first = self._create_task(
            title="첫 번째 열린 업무",
            assignees=[bot_id],
            room_id=dm_room,
            dispatch=True,
            from_id=human_id,
        )
        second = self._create_task(
            title="두 번째 열린 업무",
            assignees=[bot_id],
            room_id=dm_room,
            dispatch=True,
            from_id=human_id,
        )
        first_id = int(first["task"]["id"])
        second_id = int(second["task"]["id"])
        self.assertEqual(first["task"]["room_id"], dm_room)
        self.assertEqual(second["task"]["room_id"], dm_room)

        status, reply = self._req(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": human_id, "room_id": dm_room, "text": "스레드 없는 일반 1:1 답신"},
        )
        self.assertEqual(status, 201, reply)

        tasks = self._tasks()
        for tid in (first_id, second_id):
            self.assertEqual(tasks[tid]["responded"], [], f"task {tid} must not be mis-attached")
            replies = [u for u in tasks[tid]["updates"] if u.get("kind") == "reply"]
            self.assertEqual(replies, [], f"task {tid} must not record the unthreaded DM reply")

    def test_threaded_dm_reply_attaches_strictly_to_matching_task(self) -> None:
        human_id = self._create_human()
        bot_id = self._register_bot("ThreadBot233", pid=42333)
        dm_room = f"direct:{bot_id}"
        first = self._create_task(
            title="스레드 첫 업무",
            assignees=[bot_id],
            room_id=dm_room,
            dispatch=True,
            from_id=human_id,
        )
        second = self._create_task(
            title="스레드 둘째 업무",
            assignees=[bot_id],
            room_id=dm_room,
            dispatch=True,
            from_id=human_id,
        )
        first_id = int(first["task"]["id"])
        second_id = int(second["task"]["id"])
        second_kickoff = int(second["task"]["source_message_id"])

        status, reply = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": human_id,
                "room_id": dm_room,
                "reply_to_id": second_kickoff,
                "text": "둘째 업무 진행 결과를 보고합니다",
            },
        )
        self.assertEqual(status, 201, reply)
        self.assertEqual(reply.get("reply_to_id"), second_kickoff)

        tasks = self._tasks()
        self.assertEqual(tasks[first_id]["responded"], [])
        self.assertEqual([u for u in tasks[first_id]["updates"] if u.get("kind") == "reply"], [])
        self.assertEqual(tasks[second_id]["responded"], [bot_id])
        replies = [u for u in tasks[second_id]["updates"] if u.get("kind") == "reply"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["by"], bot_id)

    def test_intermediate_then_final_reply_still_match_original_kickoff(self) -> None:
        human_id = self._create_human()
        bot_id = self._register_bot("KickoffBot233", pid=42334)
        dm_room = f"direct:{bot_id}"
        created = self._create_task(
            title=KICKOFF_ISSUE,
            assignees=[bot_id],
            room_id=dm_room,
            dispatch=True,
            from_id=human_id,
        )
        tid = int(created["task"]["id"])
        kickoff_id = int(created["task"]["source_message_id"])

        status, interim = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": human_id,
                "room_id": dm_room,
                "reply_to_id": kickoff_id,
                "text": "자료 수집을 진행 중입니다",
            },
        )
        self.assertEqual(status, 201, interim)
        tasks = self._tasks()
        self.assertEqual(tasks[tid]["source_message_id"], kickoff_id)
        self.assertEqual([u for u in tasks[tid]["updates"] if u.get("kind") == "reply"][-1]["text"], "자료 수집을 진행 중입니다")

        status, final = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": human_id,
                "room_id": dm_room,
                "reply_to_id": kickoff_id,
                "text": "최종 보고서를 완성했습니다",
            },
        )
        self.assertEqual(status, 201, final)
        tasks = self._tasks()
        replies = [u for u in tasks[tid]["updates"] if u.get("kind") == "reply"]
        self.assertEqual([u["text"] for u in replies], ["자료 수집을 진행 중입니다", "최종 보고서를 완성했습니다"])
        self.assertIn(bot_id, tasks[tid]["responded"])

    def test_reused_task_room_reply_to_new_kickoff_advances_new_task_not_in_progress_old(self) -> None:
        human_id = self._create_human()
        bot_id = self._register_bot("ReuseBot233A", pid=42337)
        old = self._create_task(
            title="기존 진행 중 업무",
            assignees=[bot_id],
            status="in_progress",
            open_room=True,
        )
        old_id = int(old["task"]["id"])
        reused_room = f"task:{old_id}"
        self.assertEqual(old["task"]["room_id"], reused_room)

        new = self._create_task(
            title="같은 방을 재사용하는 새 업무",
            assignees=[bot_id],
            room_id=reused_room,
            parent_room_id=reused_room,
            dispatch=True,
            from_id=human_id,
        )
        new_id = int(new["task"]["id"])
        new_kickoff = int(new["task"]["source_message_id"])
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(new["task"]["room_id"], reused_room)

        status, reply = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": human_id,
                "room_id": reused_room,
                "reply_to_id": new_kickoff,
                "text": "새 업무 진행 결과를 보고합니다",
            },
        )
        self.assertEqual(status, 201, reply)

        tasks = self._tasks()
        self.assertEqual(tasks[old_id]["responded"], [], "old in_progress task must not absorb the new task reply")
        self.assertEqual([u for u in tasks[old_id]["updates"] if u.get("kind") == "reply"], [])
        self.assertEqual(tasks[new_id]["responded"], [bot_id])
        replies = [u for u in tasks[new_id]["updates"] if u.get("kind") == "reply"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["by"], bot_id)

    def test_reused_task_room_reply_to_new_kickoff_advances_new_task_not_dropped_for_done_old(self) -> None:
        human_id = self._create_human()
        bot_id = self._register_bot("ReuseBot233B", pid=42338)
        old = self._create_task(
            title="기존 완료 업무",
            assignees=[bot_id],
            status="done",
            open_room=True,
        )
        old_id = int(old["task"]["id"])
        reused_room = f"task:{old_id}"
        self.assertEqual(old["task"]["room_id"], reused_room)

        new = self._create_task(
            title="완료된 방을 재사용하는 새 업무",
            assignees=[bot_id],
            room_id=reused_room,
            parent_room_id=reused_room,
            dispatch=True,
            from_id=human_id,
        )
        new_id = int(new["task"]["id"])
        new_kickoff = int(new["task"]["source_message_id"])
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(new["task"]["room_id"], reused_room)

        status, reply = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": human_id,
                "room_id": reused_room,
                "reply_to_id": new_kickoff,
                "text": "완료된 방에서 새 업무 진행 결과를 보고합니다",
            },
        )
        self.assertEqual(status, 201, reply)

        tasks = self._tasks()
        self.assertEqual(tasks[old_id]["responded"], [], "done old task must not absorb the new task reply")
        self.assertEqual([u for u in tasks[old_id]["updates"] if u.get("kind") == "reply"], [])
        self.assertEqual(tasks[new_id]["responded"], [bot_id], "reply must not be dropped when old task room is done")
        replies = [u for u in tasks[new_id]["updates"] if u.get("kind") == "reply"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["by"], bot_id)

    # -- 3. hubbot bot report -------------------------------------------

    def test_bot_report_to_hubbot_flips_ghost_room_to_non_ghost(self) -> None:
        human_id = self._create_human()
        bot_id = self._register_bot("ReportBot233", pid=42335)
        created = self._create_task(
            title="완료 보고 업무",
            assignees=[bot_id],
            status="done",
            open_room=True,
            dispatch=True,
            from_id=human_id,
        )
        tid = int(created["task"]["id"])
        task_room_id = f"task:{tid}"
        kickoff_id = int(created["task"]["source_message_id"])
        self.assertEqual(created["task"]["room_id"], task_room_id)

        room = self._rooms()[task_room_id]
        self.assertEqual(room["message_count"], 1)
        self.assertTrue(room["is_ghost"], "done 1-msg unanswered task room starts as ghost")

        status, report = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": "hubbot",
                "room_id": task_room_id,
                "reply_to_id": kickoff_id,
                "text": "완료 보고입니다",
            },
        )
        self.assertEqual(status, 201, report)

        tasks = self._tasks()
        self.assertIn(bot_id, tasks[tid]["responded"])
        room_after = self._rooms()[task_room_id]
        self.assertFalse(room_after["is_ghost"])

    # -- 4. is_ghost batch calculation ----------------------------------

    def test_is_ghost_batch_calculation(self) -> None:
        human_id = self._create_human()
        bot_id = self._register_bot("GhostBot233", pid=42336)

        empty = self._create_task(title="메시지 0개 방", assignees=[bot_id], open_room=True)
        empty_id = int(empty["task"]["id"])
        done_unanswered = self._create_task(
            title="완료 미응답 방",
            assignees=[bot_id],
            status="done",
            open_room=True,
            dispatch=True,
            from_id=human_id,
        )
        done_id = int(done_unanswered["task"]["id"])
        active = self._create_task(
            title="진행 중 1메시지 방",
            assignees=[bot_id],
            status="in_progress",
            open_room=True,
            dispatch=True,
            from_id=human_id,
        )
        active_id = int(active["task"]["id"])
        answered = self._create_task(
            title="완료 응답 방",
            assignees=[bot_id],
            status="done",
            open_room=True,
            dispatch=True,
            from_id=human_id,
        )
        answered_id = int(answered["task"]["id"])

        # Mark `answered` as answered via a threaded bot reply to the kickoff.
        answered_kickoff = int(answered["task"]["source_message_id"])
        status, reply = self._req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": human_id,
                "room_id": f"task:{answered_id}",
                "reply_to_id": answered_kickoff,
                "text": "완료 보고입니다",
            },
        )
        self.assertEqual(status, 201, reply)

        rooms = self._rooms()
        self.assertEqual(rooms[f"task:{empty_id}"]["message_count"], 0)
        self.assertTrue(rooms[f"task:{empty_id}"]["is_ghost"])
        self.assertEqual(rooms[f"task:{done_id}"]["message_count"], 1)
        self.assertTrue(rooms[f"task:{done_id}"]["is_ghost"])
        self.assertEqual(rooms[f"task:{active_id}"]["message_count"], 1)
        self.assertFalse(rooms[f"task:{active_id}"]["is_ghost"])
        self.assertFalse(rooms[f"task:{answered_id}"]["is_ghost"])

        # Non-task rooms never carry ghost metadata.
        for room_id, room in rooms.items():
            if not room_id.startswith("task:"):
                self.assertNotIn("is_ghost", room, room_id)

    # -- 5. web sidebar contract ----------------------------------------

    def test_ktm_should_hide_ghost_task_room_contract(self) -> None:
        source = VISUALS_JS.read_text(encoding="utf-8")
        match = re.search(r"function ktmShouldHideGhostTaskRoom\([^)]*\)\s*\{[\s\S]*?\n\}", source)
        self.assertIsNotNone(match, "ktmShouldHideGhostTaskRoom must exist in 35-messenger-visuals.js")
        fn_source = match.group(0)
        script = fn_source + "\n" + """
const assert = (cond, msg) => { if (!cond) { console.error(msg); process.exit(1); } };
const ghost = { id: "task:1", is_ghost: true };
const real = { id: "task:2", is_ghost: false };
assert(ktmShouldHideGhostTaskRoom(ghost, {}) === true, "ghost room hidden by default");
assert(ktmShouldHideGhostTaskRoom(real, {}) === false, "non-ghost room stays visible");
assert(ktmShouldHideGhostTaskRoom(null, {}) === false, "null room stays visible");
assert(ktmShouldHideGhostTaskRoom(ghost, { activeRoomId: "task:1" }) === false, "active room preserved");
assert(ktmShouldHideGhostTaskRoom(ghost, { isActive: true }) === false, "isActive preserved");
assert(ktmShouldHideGhostTaskRoom(ghost, { unreadCnt: 2 }) === false, "unread preserved");
assert(ktmShouldHideGhostTaskRoom(ghost, { pendingApprovals: 1 }) === false, "approval preserved");
assert(ktmShouldHideGhostTaskRoom(ghost, { hasDraft: true }) === false, "draft preserved");
assert(ktmShouldHideGhostTaskRoom(ghost, { pinned: true }) === false, "pinned preserved");
assert(ktmShouldHideGhostTaskRoom(ghost, { activeRoomId: "task:9", unreadCnt: 0, pendingApprovals: 0, hasDraft: false, pinned: false }) === true, "other-inactive ghost hidden");
console.log("OK");
"""
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn("OK", result.stdout)

    def test_sidebar_sig_and_render_wire_ghost_flag_and_line_budget(self) -> None:
        room_controls = ROOM_CONTROLS_JS.read_text(encoding="utf-8")
        self.assertIn("r.is_ghost ? 1 : 0", room_controls, "sidebarSig must include is_ghost")
        self.assertIn("ktmShouldHideGhostTaskRoom(tr,", room_controls, "sidebar must call ghost filter")
        self.assertLess(len(room_controls.splitlines()), 2500, "32-messenger-room-controls.js must stay < 2500 lines")
        dashboard = DASHBOARD_HTML.read_text(encoding="utf-8")
        self.assertIn("function ktmShouldHideGhostTaskRoom", dashboard)
        self.assertIn("r.is_ghost ? 1 : 0", dashboard)


if __name__ == "__main__":
    unittest.main()
