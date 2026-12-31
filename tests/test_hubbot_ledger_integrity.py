"""Issue #330: daily progress report and ledger drift regressions (live broker)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from tests.test_broker_task_schedule_sync import TaskScheduleSyncTestCase, _iso


def _now() -> datetime:
    return datetime.now(timezone.utc)


class LedgerIntegrityTests(TaskScheduleSyncTestCase):
    def context(self) -> dict:
        status, payload = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, payload)
        return payload.get("context", payload)

    def post(self, path: str, body: dict) -> dict:
        status, payload = self.request("POST", path, body)
        self.assertIn(status, (200, 201), payload)
        return payload

    def human(self) -> str:
        peer_id = self.create_peer("LedgerBoss")
        self.sqlite_exec("UPDATE peers SET role = 'human' WHERE id = ?", (peer_id,))
        return peer_id

    def reply(self, bot_id: str, human_id: str, text: str, **extra) -> None:
        self.post(
            "/api/messages",
            {"from_id": bot_id, "to_id": human_id, "room_id": f"direct:{bot_id}", "text": text, **extra},
        )

    def task_row(self, task_id: int) -> tuple:
        row = self.sqlite_one("SELECT responded_json, title FROM tasks WHERE id = ?", (task_id,))
        return (row[0], row[1])

    # (a)
    def test_today_summary_lists_done_and_open_rows_and_survives_budget(self) -> None:
        bot = self.create_peer("TodayBot")
        now = _now()
        done = self.create_schedule(bot, title="오늘 끝낸 일정", scheduled_at=_iso(now - timedelta(minutes=1)))
        self.patch_task(int(done["task_id"]), {"status": "done"})
        open_slot = self.create_schedule(bot, title="밀린 일정", scheduled_at=_iso(now - timedelta(days=3)))
        future = self.create_schedule(bot, title="먼 미래 일정", scheduled_at=_iso(now + timedelta(days=30)))
        old = self.create_schedule(bot, title="옛 완료 일정", scheduled_at=_iso(now - timedelta(days=10)))
        self.patch_task(int(old["task_id"]), {"status": "done"})
        stale = _iso(now - timedelta(days=10))
        self.sqlite_exec("UPDATE bot_schedules SET updated_at = ? WHERE id = ?", (stale, old["id"]))
        self.sqlite_exec(
            "UPDATE tasks SET completed_at = ?, updated_at = ? WHERE id = ?", (stale, stale, int(old["task_id"]))
        )
        # Due today, but closed days ago: not something finished today.
        early = self.create_schedule(bot, title="미리 닫은 오늘 마감", scheduled_at=_iso(now))
        self.patch_task(int(early["task_id"]), {"status": "done"})
        closed = _iso(now - timedelta(days=3))
        self.sqlite_exec("UPDATE bot_schedules SET updated_at = ? WHERE id = ?", (closed, early["id"]))
        self.sqlite_exec("UPDATE tasks SET completed_at = ?, updated_at = ? WHERE id = ?", (closed, closed, int(early["task_id"])))
        # Enough open work to push done rows out of the capped `tasks` snapshot.
        for index in range(160):
            self.post("/api/tasks", {"title": f"부하 업무 {index}", "description": "긴 설명 " * 80})

        context = self.context()
        summary = context["today_summary"]
        self.assertTrue(summary["timezone"])
        self.assertRegex(summary["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual([t["id"] for t in summary["done_tasks_today"]], [int(done["task_id"])])
        self.assertEqual(summary["done_tasks_today_total"], 1)
        self.assertEqual([s["id"] for s in summary["done_schedules_today"]], [done["id"]])
        self.assertEqual(summary["done_schedules_today_total"], 1)
        open_ids = [s["id"] for s in summary["open_schedules_today"]]
        self.assertIn(open_slot["id"], open_ids)
        self.assertNotIn(future["id"], open_ids)
        self.assertEqual(summary["open_schedules_today_total"], 1)
        # The capped `tasks` snapshot has already dropped the done row.
        self.assertNotIn(int(done["task_id"]), [t["id"] for t in context["tasks"]])

    # (b)
    def test_routine_broadcast_without_quote_does_not_attach(self) -> None:
        bot = self.create_peer("RoutineReporter")
        human = self.human()
        task = self.post("/api/tasks", {"title": "링크드인 글", "assignees": [bot], "room_id": f"direct:{bot}"})
        task_id = int(task["task"]["id"])
        for text in (
            "⏰ [루틴 완료 · 지원혜택 아침 점검]\n\n새 공고 2건",
            "⚠️ [루틴 실패 · AX 공모전 아침 브리핑]\n오류",
            "⏰ **[루틴 · 해커톤 진행 감시]**\n62%",
            "링크드인 루틴 보고 (2026-12-25 금)\n게시 완료",
        ):
            self.reply(bot, human, text)
            self.assertEqual(self.task_row(task_id)[0], "[]", text)
        # A normal unquoted DM reply about the only open task still attaches.
        self.reply(bot, human, "초안 작성했습니다. 루틴 보고 자동화도 검토하겠습니다.")
        self.assertIn(bot, self.task_row(task_id)[0])

    def test_routine_broadcast_inside_task_room_still_attaches(self) -> None:
        bot = self.create_peer("RoomReporter")
        human = self.human()
        task = self.post("/api/tasks", {"title": "방 업무", "assignees": [bot], "open_room": True})
        task_id = int(task["task"]["id"])
        self.reply(bot, human, "⏰ [루틴 완료 · 점검]\n정상", room_id=f"task:{task_id}")
        self.assertIn(bot, self.task_row(task_id)[0])

    # (b) / #210
    def test_unquoted_dm_skips_future_only_task_but_explicit_reply_attaches(self) -> None:
        bot = self.create_peer("FutureReporter")
        human = self.human()
        slot = self.create_schedule(bot, title="내일 일정", scheduled_at=_iso(_now() + timedelta(hours=24)))
        task_id = int(slot["task_id"])

        def ledger() -> tuple:
            row = self.sqlite_one("SELECT updates_json, latest_update, responded_json FROM tasks WHERE id = ?", (task_id,))
            return (row[0], row[1], row[2])

        kickoff = self.post(
            "/api/messages",
            {"from_id": human, "to_id": bot, "room_id": f"direct:{bot}", "text": "내일 일정 준비해 주세요"},
        )
        kickoff_id = int(kickoff["id"])
        self.sqlite_exec("UPDATE tasks SET source_message_id = ? WHERE id = ?", (kickoff_id, task_id))
        before = ledger()

        self.reply(bot, human, "오늘 작업 요약입니다 — 항목 A 완료")
        self.assertEqual(ledger(), before)

        self.reply(bot, human, "내일 일정 준비를 시작했습니다", reply_to_id=kickoff_id)
        updates_json, latest_update, responded_json = ledger()
        self.assertIn("내일 일정 준비를 시작했습니다", updates_json)
        self.assertEqual(latest_update, "내일 일정 준비를 시작했습니다")
        self.assertIn(bot, responded_json)

    # (c) is covered in tests/test_task_topic_split.py

    # (d)
    def test_done_cascade_keeps_future_slot_and_series_across_restart(self) -> None:
        bot = self.create_peer("FutureBot")
        due = self.create_schedule(bot, title="지난 일정", scheduled_at=_iso(_now() - timedelta(hours=1)))
        task_id = int(due["task_id"])
        future = self.create_schedule(
            bot, title="내년 일정", scheduled_at=_iso(_now() + timedelta(days=300)), task_id=task_id
        )
        self.post(
            "/api/schedule-series",
            {
                "bot_id": bot, "theme": "점검", "title": "매일 점검", "why": "반복", "recurrence_kind": "daily",
                "time_of_day": "09:00", "timezone": "UTC", "duration_min": 30,
                "start_date": "2027-02-01", "task_id": task_id,
            },
        )
        self.patch_task(task_id, {"status": "done"})

        def check() -> None:
            self.assertEqual(self.schedule_row(due["id"])["status"], "done")
            self.assertEqual(self.schedule_row(future["id"])["status"], "pending")
            series = self.sqlite_one("SELECT active FROM bot_schedule_series WHERE task_id = ?", (task_id,))
            self.assertEqual(series[0], 1)

        check()
        self._restart_broker()
        check()


if __name__ == "__main__":
    unittest.main()
