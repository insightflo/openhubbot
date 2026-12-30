"""Regression tests for Wave 4A (Refs #463, Item #21):

1. Priority-aware automated check-ins:
   - `urgent` > `high` > `normal` > `low` ordering when sweeping due checks and
     due schedule wakeups.
   - Shorter settle / cooldown / proactive check-in cadence for `high`/`urgent`
     tasks with a strict per-task anti-spam cap.
2. Closing the overdue schedule `done` / `max_wakeups_reached` unfinished task gap:
   - Open tasks (`queued` / `in_progress`) whose linked schedules are all past
     `done` or wake-limited (`max_wakeups_reached`) are automatically caught
     for bounded follow-up or single CEO escalation.
   - Additive `/api/tasks` derived fields (`overdue_open`,
     `effective_next_schedule_at`, `last_schedule_at`) accurately distinguish
     overdue open tasks from upcoming schedules.
3. Completed (`done`) tasks are NEVER re-nagged.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tests.test_hubbot_ops import _wait_for
from tests.test_task_status_check import TaskStatusCheckCase, soon, verdict

REPO_ROOT = Path(__file__).resolve().parents[1]


def iso_offset(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class PriorityHelpersUnitTests(unittest.TestCase):
    """Direct Bun unit checks for priority rank and floored cadence scaling."""

    def test_priority_rank_and_duration_scaling(self) -> None:
        script = """
          import assert from "node:assert/strict";
          import {
            taskPriorityRank,
            isHighPriorityTask,
            priorityDurationMs,
          } from "./broker/task_status_check.ts";

          assert.ok(taskPriorityRank("urgent") < taskPriorityRank("high"));
          assert.ok(taskPriorityRank("high") < taskPriorityRank("normal"));
          assert.ok(taskPriorityRank("normal") < taskPriorityRank("low"));
          assert.equal(taskPriorityRank(undefined), taskPriorityRank("normal"));

          assert.equal(isHighPriorityTask("urgent"), true);
          assert.equal(isHighPriorityTask("high"), true);
          assert.equal(isHighPriorityTask("normal"), false);
          assert.equal(isHighPriorityTask("low"), false);

          // Production defaults: exact half down to the floor.
          assert.equal(priorityDurationMs("high", 60_000, 10_000), 30_000);
          assert.equal(priorityDurationMs("urgent", 60_000, 10_000), 30_000);
          assert.equal(priorityDurationMs("high", 15_000, 10_000), 10_000);
          assert.equal(priorityDurationMs("normal", 60_000, 10_000), 60_000);
          assert.equal(priorityDurationMs("low", 60_000, 10_000), 60_000);

          // Small test intervals stay proportional; zero stays zero.
          assert.equal(priorityDurationMs("high", 400, 10_000), 200);
          assert.equal(priorityDurationMs("high", 0, 10_000), 0);
          console.log("ok");
        """
        out = subprocess.run(
            ["bun", "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        self.assertEqual(out.stdout.strip(), "ok")


class PriorityOrderingAndCadenceTests(TaskStatusCheckCase):
    extra_env = {
        "PEERS_TASK_STATUS_CHECK_INTERVAL_MS": "50",
        "PEERS_TASK_STATUS_CHECK_SETTLE_MS": "0",
        "PEERS_TASK_STATUS_CHECK_OPEN_COOLDOWN_MS": "80",
        "PEERS_TASK_STATUS_CHECK_OVERDUE_MS": "240",
        "PEERS_TASK_STATUS_CHECK_MAX_FOLLOWUPS": "2",
    }

    def test_priority_ordering_claims_urgent_and_high_before_normal_and_low(self) -> None:
        """When more than one batch (>5) is due at once, urgent > high > normal > low go first."""
        # Pause checks while we seed 7 due tasks so all 7 compete for the first batch of 5.
        self.put_config({"provider": "none"})
        low_id, low_sched = self.task_with_schedule("낮은 우선순위 업무", priority="low")
        normal_ids: list[int] = []
        normal_scheds: list[int] = []
        for idx in range(4):
            tid, sid = self.task_with_schedule(f"보통 업무 {idx}", priority="normal")
            normal_ids.append(tid)
            normal_scheds.append(sid)
        high_id, high_sched = self.task_with_schedule("높은 우선순위 업무", priority="high")
        urgent_id, urgent_sched = self.task_with_schedule("긴급 우선순위 업무", priority="high")
        # Simulate a legacy/direct DB row carrying `urgent` priority.
        self.sqlite_exec("UPDATE tasks SET priority = 'urgent' WHERE id = ?", (urgent_id,))

        # Close all schedules and seed identical `due` timestamps atomically AFTER
        # reconnecting HubBot. Inserting `due` rows while provider="none" races with
        # the 50ms interval calling `releaseWithoutHubBot()`, which drains `due` rows
        # to `review`+`idle` before `connect_brain()` completes; keeping all 7
        # schedules `pending` until after `connect_brain()` guarantees `collect()`
        # skips them until the single atomic commit exposes all 7 simultaneously.
        all_pairs = [
            (low_id, low_sched),
            *zip(normal_ids, normal_scheds),
            (high_id, high_sched),
            (urgent_id, urgent_sched),
        ]
        due_at = "2020-01-01T00:00:00.000Z"

        def judge(task: dict[str, Any]) -> dict[str, Any]:
            return verdict("finished", "완료 확인")

        # Record exact order received by the engine.
        self.engine.judge = judge
        self.connect_brain()

        conn = sqlite3.connect(self.db_path, timeout=5, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute("BEGIN IMMEDIATE")
            try:
                for tid, sid in all_pairs:
                    conn.execute("UPDATE bot_schedules SET status = 'done' WHERE id = ?", (sid,))
                    conn.execute(
                        """INSERT INTO task_status_checks (task_id, state, next_at, seen_at, checked_at)
                           VALUES (?, 'due', ?, '', '')
                           ON CONFLICT(task_id) DO UPDATE SET state='due', next_at=excluded.next_at""",
                        (tid, due_at),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

        batches: list[list[int]] = []

        _wait_for(lambda: len(self.engine.asked) >= 5, description="first batch of 5 swept")
        first_batch_ids = [item["task_id"] for item in self.engine.asked[:5]]
        self.assertEqual(first_batch_ids[0], urgent_id, f"urgent must be first: {first_batch_ids}")
        self.assertEqual(first_batch_ids[1], high_id, f"high must be second: {first_batch_ids}")
        self.assertNotIn(low_id, first_batch_ids, f"low must yield to higher priorities: {first_batch_ids}")
        self.assertTrue(set(first_batch_ids[2:]).issubset(set(normal_ids)), first_batch_ids)
        batches.append(first_batch_ids)

    def test_high_priority_active_task_gets_bounded_proactive_checkins_without_spam(self) -> None:
        """High-priority active tasks get faster automated follow-ups, strictly capped at maxFollowups."""
        self.engine.judge = lambda _t: verdict("working", "아직 작업 진행 중")
        task_id = int(self.create_task("긴급 장애 대응", [self.worker], status="in_progress", priority="high", open_room=False)["id"])
        # Make the task look stale so the first proactive check-in is eligible quickly.
        self.sqlite_exec("UPDATE tasks SET updated_at = '2020-01-01T00:00:00.000Z' WHERE id = ?", (task_id,))

        _wait_for(lambda: len(self.looks(task_id)) >= 2, timeout=5.0, description="bounded followups run")
        self.settle(0.6)
        self.assertEqual(len(self.looks(task_id)), 2, "must cap at PEERS_TASK_STATUS_CHECK_MAX_FOLLOWUPS=2 (no spam)")
        self.assertEqual(self.looks(task_id)[0]["why"], "priority_checkin")
        self.assertEqual(self.looks(task_id)[0]["priority"], "high")
        row = self.sqlite_one("SELECT state, followup_count FROM task_status_checks WHERE task_id = ?", (task_id,))
        self.assertEqual(row, ("waiting", 2))

        # Even if next_at is forced into the past, the cap prevents re-nagging without a new report.
        self.let_time_pass(task_id)
        self.settle(0.3)
        self.assertEqual(len(self.looks(task_id)), 2, "cap holds until a real new report arrives")

        # Once the worker submits a real completion report, the watch wakes up and moves to review.
        self.engine.judge = lambda _t: verdict("finished", "장애 조치 완료 보고")
        self.record(self.worker, "done", "장애 복구 완료", task_id=task_id)
        self.wait_status(task_id, "review")

    def test_high_priority_schedule_wins_wakeup_order(self) -> None:
        """Auto-wakeup sweep wakes a high-priority task's schedule before an earlier normal-priority one."""
        self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (self.worker,))
        normal_task_id = int(self.create_task("일반 점검", [self.worker], status="in_progress", priority="normal", open_room=False)["id"])
        high_task_id = int(self.create_task("긴급 배포 점검", [self.worker], status="in_progress", priority="high", open_room=False)["id"])

        normal_sched = self.add_schedule(normal_task_id, "일반 일정")
        high_sched = self.add_schedule(high_task_id, "긴급 일정")
        # Normal schedule is EARLIER than high schedule, yet high must win the single per-bot wake slot.
        self.sqlite_exec("UPDATE bot_schedules SET scheduled_at = ? WHERE id = ?", (iso_offset(-600), normal_sched))
        self.sqlite_exec("UPDATE bot_schedules SET scheduled_at = ? WHERE id = ?", (iso_offset(-300), high_sched))

        code, payload = self.request("POST", "/api/schedules/wakeup-sweep", {"bot_id": self.worker})
        self.assertEqual(code, 200, payload)
        woken_ids = [entry["schedule_id"] for entry in payload["woken"]]
        skipped_map = {entry["schedule_id"]: entry["reason"] for entry in payload["skipped"]}
        self.assertEqual(woken_ids, [high_sched], payload)
        self.assertEqual(skipped_map.get(normal_sched), "bot_cooldown", payload)


class HighPrioritySettleCadenceTests(TaskStatusCheckCase):
    """Verify high-priority tasks receive half the settle delay on schedule close."""

    extra_env = {
        "PEERS_TASK_STATUS_CHECK_INTERVAL_MS": "60000",
        "PEERS_TASK_STATUS_CHECK_SETTLE_MS": "60000",
        "PEERS_TASK_STATUS_CHECK_OPEN_COOLDOWN_MS": "1800000",
    }

    def test_high_priority_settle_delay_is_half_of_normal(self) -> None:
        normal_id, normal_sched = self.task_with_schedule("보통 작업", priority="normal")
        high_id, high_sched = self.task_with_schedule("높음 작업", priority="high")

        t_before = datetime.now(timezone.utc)
        self.close(normal_sched)
        self.close(high_sched)

        normal_next = self.sqlite_one("SELECT next_at FROM task_status_checks WHERE task_id = ?", (normal_id,))[0]
        high_next = self.sqlite_one("SELECT next_at FROM task_status_checks WHERE task_id = ?", (high_id,))[0]
        normal_delta = (datetime.fromisoformat(normal_next.replace("Z", "+00:00")) - t_before).total_seconds()
        high_delta = (datetime.fromisoformat(high_next.replace("Z", "+00:00")) - t_before).total_seconds()

        self.assertGreaterEqual(normal_delta, 55.0)
        self.assertLessEqual(high_delta, 35.0)
        self.assertGreaterEqual(high_delta, 25.0)
        self.assertLess(high_delta, normal_delta - 20.0)


class OverdueOpenGapAndDoneSafetyTests(TaskStatusCheckCase):
    extra_env = {
        "PEERS_TASK_STATUS_CHECK_INTERVAL_MS": "50",
        "PEERS_TASK_STATUS_CHECK_SETTLE_MS": "0",
        "PEERS_TASK_STATUS_CHECK_OPEN_COOLDOWN_MS": "80",
        "PEERS_TASK_STATUS_CHECK_OVERDUE_MS": "160",
        "PEERS_TASK_STATUS_CHECK_MAX_FOLLOWUPS": "2",
    }

    def test_open_task_with_only_past_done_schedule_is_caught_and_marked_overdue_open(self) -> None:
        """Real A1 bug: schedule is past `done`, parent task is still `in_progress`."""
        self.put_config({"provider": "none"})
        task_id, schedule_id = self.task_with_schedule("과거 완료 일정 미종결 업무")
        past_at = iso_offset(-7200)
        # Simulate schedule having passed & turned done without closing the parent task.
        self.sqlite_exec("UPDATE bot_schedules SET status = 'done', scheduled_at = ? WHERE id = ?", (past_at, schedule_id))

        # Check `/api/tasks` and `/api/tasks/:id` derived fields.
        t_list = self.task(task_id)
        code, single = self.request("GET", f"/api/tasks/{task_id}")
        self.assertEqual(code, 200, single)
        for view in (t_list, single["task"]):
            self.assertTrue(view["overdue_open"], view)
            self.assertIsNone(view["effective_next_schedule_at"], view)
            self.assertEqual(view["last_schedule_at"], past_at, view)

        # Turn HubBot back on: it must catch the overdue open task with bounded follow-ups,
        # queue ONE CEO briefing once capped, and NEVER spam.
        self.engine.judge = lambda _t: verdict("working", "담당 봇이 아직 후속 결과를 안 올림")
        self.connect_brain()

        _wait_for(lambda: len(self.looks(task_id)) >= 2, timeout=5.0, description="bounded overdue follow-ups")
        self.settle(0.5)
        self.assertEqual(len(self.looks(task_id)), 2, "strictly capped at maxFollowups=2")
        self.assertEqual(self.looks(task_id)[0]["why"], "overdue_open")
        self.assertTrue(self.looks(task_id)[0]["overdue_open"])
        self.assertEqual(self.looks(task_id)[0]["overdue_anchor_at"], past_at)

        briefings = self.sqlite_all(
            "SELECT title, summary, dedup_key FROM hubbot_briefing_items WHERE dedup_key LIKE ?",
            (f"overdue-open:{task_id}:%",),
        )
        self.assertEqual(len(briefings), 1, briefings)
        self.assertIn(f"#{task_id}", briefings[0][0])

    def test_wake_limited_open_task_is_caught_and_escalates_once_to_review(self) -> None:
        """Schedule hit `max_wakeups_reached` while parent task stayed open -> caught & escalated once."""
        self.put_config({"provider": "none"})
        task_id, schedule_id = self.task_with_schedule("깨우기 한도 도달 미완료 업무")
        past_at = iso_offset(-7200)
        self.sqlite_exec(
            """UPDATE bot_schedules
               SET status = 'pending', scheduled_at = ?, wakeup_count = 3,
                   last_wakeup_at = ?, last_wakeup_skip_reason = 'max_wakeups_reached'
               WHERE id = ?""",
            (past_at, iso_offset(-3600), schedule_id),
        )

        # Derived fields distinguish wake-limited past schedule from an upcoming schedule.
        view = self.task(task_id)
        self.assertTrue(view["overdue_open"], view)
        self.assertIsNone(view["effective_next_schedule_at"], view)
        self.assertEqual(view["last_schedule_at"], past_at, view)

        # HubBot sees `wake_limited=True` and when unclear with no partner, escalates once to review + briefing.
        self.engine.judge = lambda _t: verdict("unclear", "봇 응답 없음")
        self.connect_brain()

        reviewed = self.wait_status(task_id, "review")
        self.assertFalse(reviewed["overdue_open"], "review task is no longer overdue_open")
        look = self.looks(task_id)[0]
        self.assertEqual(look["why"], "overdue_open")
        self.assertTrue(look["wake_limited"])

        self.settle(0.4)
        self.assertEqual(len(self.looks(task_id)), 1, "escalated once without looping")
        briefings = self.sqlite_all(
            "SELECT title, dedup_key FROM hubbot_briefing_items WHERE dedup_key LIKE ?",
            (f"overdue-open:{task_id}:%",),
        )
        self.assertEqual(len(briefings), 1, briefings)

    def test_upcoming_schedule_and_active_series_clear_overdue_open(self) -> None:
        """An open task with a future pending schedule or active series is NOT overdue_open."""
        self.put_config({"provider": "none"})
        task_id, past_sched = self.task_with_schedule("후속 일정 있는 업무")
        past_at = iso_offset(-7200)
        self.sqlite_exec("UPDATE bot_schedules SET status = 'done', scheduled_at = ? WHERE id = ?", (past_at, past_sched))
        future_sched = self.add_schedule(task_id, "다음 예정 점검")
        future_at = self.sqlite_one("SELECT scheduled_at FROM bot_schedules WHERE id = ?", (future_sched,))[0]

        view = self.task(task_id)
        self.assertFalse(view["overdue_open"], view)
        self.assertEqual(view["effective_next_schedule_at"], future_at, view)
        self.assertEqual(view["last_schedule_at"], past_at, view)

        # Active recurring series also keeps overdue_open false even when the past instance is done.
        series_task_id, series_past = self.task_with_schedule("반복 시리즈 업무")
        self.sqlite_exec("UPDATE bot_schedules SET status = 'done', scheduled_at = ? WHERE id = ?", (past_at, series_past))
        code, payload = self.request("POST", "/api/schedule-series", {
            "bot_id": self.worker, "theme": "반복", "title": "매일 점검", "why": "정기", "task_id": series_task_id,
            "start_date": soon(1440)[:10], "until_date": soon(14400)[:10], "time_of_day": "09:00", "timezone": "UTC",
            "duration_min": 30, "days_of_week": [], "recurrence_kind": "daily", "created_by": "hubbot",
        })
        self.assertEqual(code, 201, payload)
        series_view = self.task(series_task_id)
        self.assertFalse(series_view["overdue_open"], series_view)

        # Past `due_at` with no schedules at all also flags overdue_open=True.
        due_task_id = int(self.create_task("기한 지난 무일정 업무", [self.worker], status="in_progress", open_room=False)["id"])
        self.request("PATCH", f"/api/tasks/{due_task_id}", {"due_at": past_at})
        due_view = self.task(due_task_id)
        self.assertTrue(due_view["overdue_open"], due_view)
        self.assertIsNone(due_view["effective_next_schedule_at"], due_view)

    def test_completed_done_tasks_are_never_renagged(self) -> None:
        """Completed (`done`) tasks with past schedules, past due_at, and high priority are never swept."""
        self.put_config({"provider": "none"})
        task_id, schedule_id = self.task_with_schedule("이미 완료된 긴급 업무", priority="high")
        past_at = iso_offset(-7200)
        self.request("PATCH", f"/api/tasks/{task_id}", {"status": "done", "due_at": past_at})
        self.sqlite_exec("UPDATE bot_schedules SET status = 'done', scheduled_at = ? WHERE id = ?", (past_at, schedule_id))
        self.sqlite_exec("DELETE FROM task_status_checks WHERE task_id = ?", (task_id,))

        view = self.task(task_id)
        self.assertEqual(view["status"], "done")
        self.assertFalse(view["overdue_open"], view)
        self.assertIsNone(view["effective_next_schedule_at"], view)

        self.engine.judge = lambda _t: verdict("working", "절대 호출되면 안 됨")
        self.connect_brain()
        self.settle(0.5)
        self.assertEqual(self.looks(task_id), [], "done task must NEVER be re-nagged")
        self.assertEqual(self.sqlite_all("SELECT id FROM hubbot_briefing_items"), [])


if __name__ == "__main__":
    unittest.main()
