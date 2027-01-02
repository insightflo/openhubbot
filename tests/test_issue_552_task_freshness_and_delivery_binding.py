"""Regression tests for Issue #552:
Decouple peer-global `/activity` heartbeats from `tasks` freshness/state and
require server-verified exact bindings + assignee/room non-conflict in
`advanceTasksOnMessageDelivered`.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from typing import Any

from tests.test_hubbot_ops import HubBotOpsTestCase


class Issue552TaskFreshnessAndDeliveryBindingTests(HubBotOpsTestCase):
    env_overrides = {"HUBBOT_RUST_URL": "http://127.0.0.1:9"}

    def setUp(self) -> None:
        super().setUp()
        self.human = self.create_peer("대표", role="human")
        self.bot_a = self.create_peer("리드봇")
        self.bot_b = self.create_peer("협업봇")

    def _task_row(self, task_id: int) -> dict[str, Any]:
        con = sqlite3.connect(self.db_path, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            row = con.execute(
                "SELECT id, status, updated_at, version, revision, latest_update, room_id, source_message_id, latest_message_id, dispatch_message_ids_json "
                "FROM tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
            self.assertIsNotNone(row, f"task #{task_id} missing")
            return dict(row)
        finally:
            con.close()

    def _create_task(self, title: str, assignees: list[str], *, status: str = "queued", dispatch: bool = False, room_id: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "title": title,
            "description": f"{title} 상세",
            "assignees": assignees,
            "status": status,
            "dispatch": dispatch,
        }
        if room_id is not None:
            payload["room_id"] = room_id
        st, body = self.request("POST", "/api/tasks", payload)
        self.assertIn(st, (200, 201), body)
        return body["task"]

    def _seed_undelivered_message(self, from_id: str, to_id: str, room_id: str, text: str) -> int:
        """Insert a raw undelivered message without invoking human-followup sync so delivery transition is tested in isolation."""
        con = sqlite3.connect(self.db_path, timeout=5)
        try:
            cur = con.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, ?, ?, datetime('now'), 0, ?, 'peer', ?)",
                (from_id, to_id, text, from_id, room_id),
            )
            con.commit()
            return int(cur.lastrowid)
        finally:
            con.close()

    def _deliver(self, msg_id: int) -> None:
        st, body = self.request("POST", "/mark-message-delivered", {"id": msg_id})
        self.assertEqual(st, 200, body)

    def test_01_global_working_and_waiting_activity_never_mutates_tasks_or_cas(self) -> None:
        """Peer-global /activity heartbeats (including spoofed task/room fields) MUST ONLY update peer state, never tasks."""
        t_inprog = self._create_task("유휴 감시 대상 업무 #308", [self.bot_a], status="in_progress")
        t_queued = self._create_task("대기 중 업무 #309", [self.bot_a], status="queued")
        tid_inprog = int(t_inprog["id"])
        tid_queued = int(t_queued["id"])

        before_inprog = self._task_row(tid_inprog)
        before_queued = self._task_row(tid_queued)

        # Repeated global working & waiting heartbeats (including spoofed client claims)
        for i in range(6):
            st, body = self.request(
                "POST",
                "/activity",
                {
                    "id": self.bot_a,
                    "activity": "working",
                    "activity_detail": f"PR #542 CI 확인 #{i}",
                    "task_id": tid_queued,
                    "room_id": f"task:{tid_queued}",
                },
            )
            self.assertEqual(st, 200, body)
        for i in range(3):
            st, body = self.request(
                "POST",
                "/activity",
                {
                    "id": self.bot_a,
                    "activity": "waiting",
                    "activity_detail": f"무관한 대기 메시지 #{i}",
                    "task_id": tid_inprog,
                    "room_id": f"task:{tid_inprog}",
                },
            )
            self.assertEqual(st, 200, body)

        # Peer state itself WAS updated
        peer_row = next(p for p in self.snapshot()["peers"] if p["id"] == self.bot_a)
        self.assertEqual(peer_row["activity"], "waiting")
        self.assertEqual(peer_row["activity_detail"], "무관한 대기 메시지 #2")

        # Neither assigned task was mutated (zero false freshness / version bump / latest_update overwrite)
        after_inprog = self._task_row(tid_inprog)
        after_queued = self._task_row(tid_queued)
        for field in ("status", "updated_at", "version", "revision", "latest_update"):
            self.assertEqual(after_inprog[field], before_inprog[field], f"in_progress task {field} mutated by /activity")
            self.assertEqual(after_queued[field], before_queued[field], f"queued task {field} mutated by /activity")

        # Optimistic CAS PATCH using pre-heartbeat version still succeeds with zero spurious 409 conflict
        st_patch, body_patch = self.request(
            "PATCH",
            f"/api/tasks/{tid_inprog}",
            {"expected_version": before_inprog["version"], "latest_update": "정상 CAS 갱신"},
        )
        self.assertEqual(st_patch, 200, body_patch)
        self.assertEqual(self._task_row(tid_inprog)["latest_update"], "정상 CAS 갱신")

    def test_02_unrelated_dm_delivery_never_starts_queued_task(self) -> None:
        """Delivering an unrelated DM or group message MUST NOT trigger fallback queued -> in_progress."""
        t_queued = self._create_task("별도 대기 업무", [self.bot_a], status="queued")
        tid = int(t_queued["id"])
        before = self._task_row(tid)

        dm_id = self._seed_undelivered_message(self.human, self.bot_a, f"direct:{self.bot_a}", "안녕, 오늘 날씨 어때?")
        self._deliver(dm_id)

        grp_id = self._seed_undelivered_message(self.human, self.bot_a, "grp:random-chat", "잡담 메시지")
        self._deliver(grp_id)

        after = self._task_row(tid)
        for field in ("status", "updated_at", "version", "revision"):
            self.assertEqual(after[field], before[field], f"Unbound delivery mutated queued task {field}")

    def test_03_exact_task_room_source_latest_dispatch_bindings_preserved_with_assignee_check(self) -> None:
        """Exact task:<id> room, source/latest, and per-bot dispatch_message_ids_json start queued task ONLY for assignee."""
        # 1) Exact task:<id> room: non-assignee delivery MUST NOT start; assignee delivery MUST start
        t_room = self._create_task("전용 방 업무", [self.bot_a], status="queued")
        tid_room = int(t_room["id"])
        before_room = self._task_row(tid_room)

        non_assignee_msg = self._seed_undelivered_message(self.human, self.bot_b, f"task:{tid_room}", "참관자 참고 메시지")
        self.assertEqual(self._task_row(tid_room)["status"], "queued")
        self._deliver(non_assignee_msg)
        self.assertEqual(self._task_row(tid_room)["status"], "queued")
        self.assertEqual(self._task_row(tid_room)["version"], before_room["version"])

        assignee_msg = self._seed_undelivered_message(self.human, self.bot_a, f"task:{tid_room}", "담당자 착수 지시")
        self._deliver(assignee_msg)
        self.assertEqual(self._task_row(tid_room)["status"], "in_progress")

        # 2) Exact dispatch_message_ids_json for multi-bot task: second assignee's dispatch message starts task
        t_disp = self._create_task("멀티봇 배정 업무", [self.bot_a, self.bot_b], status="queued", dispatch=True)
        tid_disp = int(t_disp["id"])
        disp_row = self._task_row(tid_disp)
        dispatch_map = json.loads(disp_row["dispatch_message_ids_json"] or "{}")
        bot_b_mid = int(dispatch_map[self.bot_b][0])
        self._deliver(bot_b_mid)
        self.assertEqual(self._task_row(tid_disp)["status"], "in_progress")

        # 3) Exact source_message_id in matching group room: assignee delivery starts task
        t_grp = self._create_task("그룹방 원본 바인딩 업무", [self.bot_a], status="queued", room_id="grp:ops")
        tid_grp = int(t_grp["id"])
        grp_src_mid = self._seed_undelivered_message(self.human, self.bot_a, "grp:ops", "정본 시작 지시")
        con = sqlite3.connect(self.db_path, timeout=5)
        try:
            con.execute("UPDATE tasks SET source_message_id = ?, latest_message_id = ? WHERE id = ?", (grp_src_mid, grp_src_mid, tid_grp))
            con.commit()
        finally:
            con.close()
        self.assertEqual(self._task_row(tid_grp)["status"], "queued")
        self._deliver(grp_src_mid)
        self.assertEqual(self._task_row(tid_grp)["status"], "in_progress")

    def test_04_conflicting_refs_wrong_room_or_wrong_dispatch_slot_fail_closed(self) -> None:
        """Conflicting room vs anchor, multi-task shared anchor, mismatched room, or wrong dispatch recipient MUST NOT mutate."""
        # Case A: message lives in task:<t1> room, but source_message_id points to t2 -> CONFLICT, neither mutates
        t1 = self._create_task("충돌 업무 1", [self.bot_a], status="queued")
        t2 = self._create_task("충돌 업무 2", [self.bot_a], status="queued")
        tid1, tid2 = int(t1["id"]), int(t2["id"])
        conflict_mid = self._seed_undelivered_message(self.human, self.bot_a, f"task:{tid1}", "충돌 테스트")
        con = sqlite3.connect(self.db_path, timeout=5)
        try:
            con.execute("UPDATE tasks SET source_message_id = ? WHERE id = ?", (conflict_mid, tid2))
            con.commit()
        finally:
            con.close()
        self.assertEqual(self._task_row(tid1)["status"], "queued")
        self.assertEqual(self._task_row(tid2)["status"], "queued")
        self._deliver(conflict_mid)
        self.assertEqual(self._task_row(tid1)["status"], "queued")
        self.assertEqual(self._task_row(tid2)["status"], "queued")

        # Case B: two tasks share the same source_message_id -> CONFLICT, neither mutates
        t3 = self._create_task("공유 앵커 3", [self.bot_a], status="queued", room_id="grp:shared")
        t4 = self._create_task("공유 앵커 4", [self.bot_a], status="queued", room_id="grp:shared")
        tid3, tid4 = int(t3["id"]), int(t4["id"])
        shared_mid = self._seed_undelivered_message(self.human, self.bot_a, "grp:shared", "공유 메시지")
        con = sqlite3.connect(self.db_path, timeout=5)
        try:
            con.execute("UPDATE tasks SET source_message_id = ? WHERE id IN (?, ?)", (shared_mid, tid3, tid4))
            con.commit()
        finally:
            con.close()
        self._deliver(shared_mid)
        self.assertEqual(self._task_row(tid3)["status"], "queued")
        self.assertEqual(self._task_row(tid4)["status"], "queued")

        # Case C: source_message_id matches t5 (room_id=grp:alpha) but message is in grp:beta -> room contradiction, no mutation
        t5 = self._create_task("방 불일치 업무", [self.bot_a], status="queued", room_id="grp:alpha")
        tid5 = int(t5["id"])
        wrong_room_mid = self._seed_undelivered_message(self.human, self.bot_a, "grp:beta", "다른 방 메시지")
        con = sqlite3.connect(self.db_path, timeout=5)
        try:
            con.execute("UPDATE tasks SET source_message_id = ? WHERE id = ?", (wrong_room_mid, tid5))
            con.commit()
        finally:
            con.close()
        self._deliver(wrong_room_mid)
        self.assertEqual(self._task_row(tid5)["status"], "queued")

        # Case D: dispatch_message_ids_json maps mid exclusively to bot_a, but message recipient is bot_b -> no mutation
        t6 = self._create_task("디스패치 슬롯 불일치", [self.bot_a, self.bot_b], status="queued", room_id="grp:slot")
        tid6 = int(t6["id"])
        wrong_slot_mid = self._seed_undelivered_message(self.human, self.bot_b, "grp:slot", "다른 봇 수신 메시지")
        con = sqlite3.connect(self.db_path, timeout=5)
        try:
            con.execute(
                "UPDATE tasks SET dispatch_message_ids_json = ? WHERE id = ?",
                (json.dumps({self.bot_a: [wrong_slot_mid]}), tid6),
            )
            con.commit()
        finally:
            con.close()
        self._deliver(wrong_slot_mid)
        self.assertEqual(self._task_row(tid6)["status"], "queued")


if __name__ == "__main__":
    unittest.main()
