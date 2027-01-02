"""Work that stands still is told to go on, twice an hour and without an LLM.

A real broker talks to a mock HubBot engine. Bot names here are arbitrary: this
must work on any hub.
"""

from __future__ import annotations

import json
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tests.test_hubbot_ops import _wait_for
from tests.test_org_review import OrgReviewCase, ago

REPO_ROOT = Path(__file__).resolve().parents[1]


def ahead(**delta: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class CarryOnCase(OrgReviewCase):
    def setUp(self) -> None:
        super().setUp()
        # Only this part runs, a round every moment.
        self.restart(PEERS_ORG_REVIEW_TICK_MS="0", PEERS_CARRY_ON_TICK_MS="40", PEERS_CARRY_ON_GAP_MS="1", PEERS_SCHEDULE_WAKEUP_INTERVAL_MS="0", PEERS_TASK_STATUS_CHECK_INTERVAL_MS="3600000")

    def restart(self, **env: str) -> None:
        self._stop_broker()
        self.env.update(env)
        self._start_broker()

    def task(self, title: str = "성능 평가", hours: float = 5, auto: bool = False, due: str | None = None, owner: str | None = None) -> int:
        task_id = self.stalled_task(title, owner=owner, hours=hours)
        self.sqlite_exec("UPDATE tasks SET auto_created = ?, due_at = ? WHERE id = ?", (int(auto), due, task_id))
        return task_id

    def slot(self, task_id: int, status: str, when: str, changed: str, by: str = "hubbot", skip: str | None = None, moved_from: str | None = None) -> int:
        code, payload = self.request("POST", "/api/schedules", {
            "bot_id": self.worker, "theme": "t", "title": "실행", "why": "확인", "task_id": task_id, "scheduled_at": when, "status": status, "created_by": "hubbot"})
        self.assertEqual(code, 201, payload)
        slot_id = int(self.sqlite_all("SELECT MAX(id) FROM bot_schedules")[0][0])
        self.sqlite_exec("UPDATE bot_schedules SET updated_at = ?, updated_by = ?, last_wakeup_skip_reason = ?, deferred_from = ? WHERE id = ?", (changed, by, skip, moved_from, slot_id))
        self.sqlite_exec("UPDATE tasks SET status = 'in_progress', created_at = ?, updates_json = '[]' WHERE id = ?", (ago(hours=40), task_id))
        return slot_id

    def told(self, bot: str | None = None) -> list[str]:
        return [row[0] for row in self.sqlite_all(
            "SELECT text FROM messages WHERE from_id = 'hubbot' AND to_id = ? AND text LIKE '[이어서 진행]%' ORDER BY id", (bot or self.worker,))]

    def rounds(self) -> int:
        return int(self.sqlite_all("SELECT COUNT(*) FROM carry_on_rounds")[0][0])

    def after_rounds(self, more: int = 3) -> None:
        start = self.rounds()
        _wait_for(lambda: self.rounds() >= start + more, description="more rounds")

    def left(self) -> dict[str, int]:
        return json.loads(self.sqlite_all("SELECT left_json FROM carry_on_rounds ORDER BY id DESC LIMIT 1")[0][0])

    def ask(self, task_id: int) -> dict[str, Any] | None:
        columns = ["bot_id", "tries", "message_id", "answered", "told_at", "passed_at", "incident"]
        rows = self.sqlite_all(f"SELECT {', '.join(columns)} FROM carry_on_asks WHERE task_id = ?", (task_id,))
        return dict(zip(columns, rows[0])) if rows else None

    def wait_ask(self, task_id: int, tries: int = 1) -> dict[str, Any]:
        def found() -> dict[str, Any] | None:
            row = self.ask(task_id)
            # Written down before it is sent: the number comes a moment later.
            return row if row and row["tries"] == tries and row["message_id"] else None
        return _wait_for(found, description=f"ask {tries} about #{task_id}")

    def case(self, task_id: int, state: str, summary: str = "") -> None:
        """What the organization review has on its list about a task."""
        self.sqlite_exec("INSERT OR REPLACE INTO org_review_cases (key, area, state, summary) VALUES (?, 'owner', ?, ?)", (f"task:{task_id}", state, summary))

    def cases(self) -> list[tuple[Any, ...]]:
        return self.sqlite_all("SELECT key, state, next_at != '' FROM org_review_cases ORDER BY key")

    def hours_pass(self, hours: float = 2) -> None:
        """Everything said so far was said that long ago."""
        back = f"-{int(hours * 60)} minutes"
        stamp = "strftime('%Y-%m-%dT%H:%M:%fZ', {0}, '" + back + "')"
        self.sqlite_exec(f"UPDATE messages SET sent_at = {stamp.format('sent_at')}")
        self.sqlite_exec(f"UPDATE carry_on_asks SET asked_at = {stamp.format('asked_at')}")
        for task_id, raw in self.sqlite_all("SELECT id, updates_json FROM tasks"):
            rows = json.loads(raw or "[]")
            for row in rows:
                row["at"] = ago(hours=hours, seconds=1)
            self.sqlite_exec("UPDATE tasks SET updates_json = ? WHERE id = ?", (json.dumps(rows, ensure_ascii=False), task_id))


class StoppedWorkTests(CarryOnCase):
    def test_a_task_without_a_next_step_is_told_to_go_on_once(self) -> None:
        task_id = self.task(due=ahead(days=2))
        self.begin()
        self.wait_ask(task_id)
        self.after_rounds()
        [text] = self.told()
        self.assertIn(f"업무 #{task_id} “성능 평가”", text)
        self.assertIn("다음 일정이 없음", text)
        self.assertIn("기한:", text)
        self.assertIn("승인된 범위 안에서만", text)
        self.assertEqual(self.engine.looks, [], "no LLM call was needed")

    def test_steps_that_nothing_would_wake_again_are_stopped_work(self) -> None:
        late = ago(hours=30)
        put_off = self.task("미룬 일")
        self.slot(put_off, "deferred", late, ago(hours=50))
        given_up = self.task("깨우다 만 일", owner=self.worker)
        self.slot(given_up, "pending", ago(hours=5), ago(hours=6), skip="max_wakeups_reached")
        parked = self.task("보류한 일")
        self.slot(parked, "hold", late, late)
        self.begin()
        for task_id in (put_off, given_up, parked):
            self.wait_ask(task_id)
        [text] = self.told()
        for words in ("미룬 일정 “실행”", "때가 지났는데 그대로임", "보류한 일정 “실행”"):
            self.assertIn(words, text)

    def test_what_moves_or_waits_for_a_reason_is_left_alone(self) -> None:
        self.slot(self.task("앞날 일정"), "pending", ahead(days=3), ago(hours=30))
        self.slot(self.task("앞날로 미룸"), "deferred", ahead(days=3), ago(hours=30))
        self.slot(self.task("막 깨운 일정"), "pending", ago(minutes=20), ago(hours=30))
        self.slot(self.task("방금 보류"), "hold", ago(hours=30), ago(hours=3))
        self.slot(self.task("사람이 보류"), "hold", ago(hours=90), ago(hours=90), by=self.human)
        self.slot(self.task("봇이 끊겨 보류"), "hold", ago(hours=90), ago(hours=90), skip="bot_offline_auto_hold")
        asked = self.task("승인 대기")
        self.sqlite_exec(
            "INSERT INTO human_approvals (requester_id, requester_alias, target_human_id, title, summary, status, source_room_id, created_at) VALUES (?, 'w', ?, 't', 's', 'pending', ?, ?)",
            (self.worker, self.human, f"task:{asked}", ago(hours=30)))
        self.task("방금 말한 일", hours=0.2)
        gone = self.create_peer("Away")
        self.task("끊긴 봇의 일", owner=gone)
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (gone,))
        self.begin()
        self.after_rounds()
        self.assertEqual((self.told(), self.told(gone)), ([], []))
        self.assertEqual(self.left(), {"scheduled": 3, "held": 3, "person": 1, "recent": 1, "away": 1})

    def test_work_whose_bot_is_gone_is_one_line_of_the_briefing(self) -> None:
        gone = self.create_peer("Away")
        first = self.task("끊긴 봇의 일", hours=30, owner=gone)
        second = self.task("쉬게 된 일", hours=30, owner=gone)
        self.slot(second, "hold", ago(hours=30), ago(hours=30), skip="bot_offline_auto_hold")
        self.sqlite_exec("UPDATE bot_schedules SET bot_id = ?", (gone,))
        nobody = self.task("맡은 봇 없는 일", hours=30)
        self.sqlite_exec("UPDATE tasks SET assignees_json = '[]' WHERE id = ?", (nobody,))
        muted = self.create_peer("Muted")
        self.task("쉬라고 한 봇의 일", hours=30, owner=muted)
        self.sqlite_exec("UPDATE peers SET muted = 1 WHERE id = ?", (muted,))
        self.task("사람의 일", hours=30, owner=self.human)
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (gone,))
        self.begin()
        self.after_rounds()
        self.assertEqual(self.briefing(), [], "the review takes it first")
        # Not on the review's list yet, or the hub stopped before it was: tried again, never forgotten.
        passed = lambda: self.sqlite_all("SELECT task_id FROM carry_on_absent WHERE passed_at != ''")
        self.assertEqual(passed(), [])
        self.case(first, "problem", "대신 맡을 봇을 못 찾음")
        _wait_for(lambda: passed() == [(first,)], description="the review to have it")
        self.assertNotEqual(self.sqlite_all("SELECT next_at FROM org_review_cases"), [("",)])
        self.sqlite_exec("UPDATE carry_on_absent SET seen_at = ?", (ago(hours=21),))
        _wait_for(self.briefing, description="the briefing line")
        self.after_rounds()
        [(kind, title, summary)] = self.briefing()
        self.assertEqual((kind, title), ("digest", "이어서 맡을 봇을 찾지 못한 업무 3건"))
        self.assertIn("대신 맡을 봇을 못 찾음", summary)
        for task_id in (first, second, nobody):
            self.assertIn(f"#{task_id} ", summary)
        self.assertIn("Away 끊김", summary)
        self.assertEqual((self.told(gone), self.told(muted)), ([], []))

    def test_a_stop_right_after_sending_asks_nobody_twice(self) -> None:
        first, second = self.task("첫 일"), self.task("둘째 일")
        self.begin()
        sent = self.wait_ask(second)["message_id"]
        self.after_rounds(1)
        # As the hub leaves it when it dies between the message and its number.
        self._stop_broker()
        self.sqlite_exec("UPDATE carry_on_asks SET message_id = 0, seen_id = 0")
        self._start_broker()
        self.begin()
        _wait_for(lambda: [self.ask(task_id)["message_id"] for task_id in (first, second)] == [sent, sent], description="the number")
        self.after_rounds()
        self.assertEqual(len(self.told()), 1)

    def test_a_stop_right_before_sending_is_no_try(self) -> None:
        task_id = self.task()
        self.begin()
        self.wait_ask(task_id)
        self.after_rounds(1)
        self._stop_broker()
        # Written down for the second time, but nothing went out under this key.
        self.sqlite_exec("UPDATE carry_on_asks SET message_id = 0, seen_id = 0, tries = 2, send_key = 'carry-on:never-sent'")
        self.sqlite_exec("UPDATE messages SET sent_at = ?", (ago(hours=2),))
        self._start_broker()
        self.begin()
        _wait_for(lambda: len(self.told()) == 2, description="the message that was due")
        self.assertEqual(self.wait_ask(task_id, 2)["tries"], 2)

    def test_one_message_holds_a_few_tasks_most_pressing_first(self) -> None:
        for index in range(4):
            self.task(f"일 {index}", hours=5 + index)
        urgent = self.task("급한 일", due=ahead(hours=5))
        self.begin()
        self.wait_ask(urgent)
        self.after_rounds()
        [text] = self.told()
        self.assertIn("업무 3건", text)
        self.assertLess(text.index("급한 일"), text.index("일 3"))
        self.assertNotIn("일 0", text)

    def test_a_bot_at_work_is_not_interrupted(self) -> None:
        self.task()
        self.sqlite_exec("UPDATE peers SET activity = 'working', activity_updated_at = ? WHERE id = ?", (ahead(minutes=1), self.worker))
        self.begin()
        self.after_rounds()
        self.assertEqual(self.told(), [])
        # A bot that died in the middle of a turn keeps saying "working".
        self.sqlite_exec("UPDATE peers SET activity_updated_at = ? WHERE id = ?", (ago(hours=9), self.worker))
        _wait_for(self.told, description="the message")

    def test_without_a_brain_nobody_is_asked(self) -> None:
        self.task()
        self.settle()
        self.assertEqual((self.rounds(), self.told()), (0, []))


class AnswerTests(CarryOnCase):
    def answer(self, message_id: int, text: str) -> None:
        code, payload = self.request("POST", "/send-message", {"from_id": self.worker, "to_id": "hubbot", "text": text, "reply_to_id": message_id})
        self.assertEqual(code, 200, payload)

    def log(self, task_id: int) -> list[str]:
        return [row["text"] for row in json.loads(self.sqlite_all("SELECT updates_json FROM tasks WHERE id = ?", (task_id,))[0][0]) if row["by"] == self.worker]

    def test_each_task_gets_its_own_part_and_finished_work_is_judged(self) -> None:
        first, second = self.task("첫 일"), self.task("둘째 일")
        self.begin()
        row = self.wait_ask(second)
        self.answer(row["message_id"], f"#{first}: 남은 일 없음. 어제 배포까지 끝났습니다.\n#{second}: 지금 이어서 합니다. 다음 단계는 내일 10시입니다.")
        _wait_for(lambda: self.log(first) and self.log(second), description="both logs")
        self.assertIn("남은 일 없음", self.log(first)[0])
        self.assertNotIn("내일 10시", self.log(first)[0])
        self.assertIn("내일 10시", self.log(second)[0])
        checks = _wait_for(lambda: self.sqlite_all("SELECT task_id FROM task_status_checks"), description="the check")
        self.assertEqual(checks, [(first,)], "only the finished one is judged")
        self.after_rounds()
        self.assertEqual(len(self.told()), 1, "it just answered")

    def test_an_answer_counts_only_for_open_work_of_that_bot(self) -> None:
        given, closed, kept = self.task("넘긴 일"), self.task("닫은 일"), self.task("남은 일")
        self.begin()
        row = self.wait_ask(kept)
        self.sqlite_exec("UPDATE tasks SET assignees_json = ? WHERE id = ?", (json.dumps([self.create_peer("Other")]), given))
        self.sqlite_exec("UPDATE tasks SET status = 'done' WHERE id = ?", (closed,))
        self.answer(row["message_id"], "\n".join(f"#{task_id}: 남은 일 없음" for task_id in (given, closed, kept)))
        _wait_for(lambda: self.log(kept), description="the log")
        self.after_rounds()
        self.assertEqual((self.log(given), self.log(closed)), ([], []))
        self.assertEqual(self.sqlite_all("SELECT task_id FROM task_status_checks"), [(kept,)])

    def test_only_a_reply_to_the_last_message_is_news(self) -> None:
        task_id = self.task()
        self.begin()
        old = self.wait_ask(task_id)["message_id"]
        self.hours_pass()
        new = self.wait_ask(task_id, 2)["message_id"]
        self.assertNotEqual(old, new)
        # Late, and about something else with the same number: no answer.
        self.answer(old, f"PR #{task_id} 남은 일 없음")
        self.after_rounds()
        self.assertEqual((self.log(task_id), self.ask(task_id)["answered"]), ([], 0))
        self.answer(new, "지금 이어서 합니다")
        _wait_for(lambda: self.log(task_id) == ["지금 이어서 합니다"], description="the answer")

    def test_changes_between_two_rounds_void_what_was_asked(self) -> None:
        given, reopened, touched = self.task("갔다 온 일"), self.task("닫았다 연 일"), self.task("그대로인 일")
        self.begin()
        row = self.wait_ask(touched)
        # No round runs while work goes from A to B and back, or is closed and opened again.
        self.restart(PEERS_CARRY_ON_TICK_MS="0")
        other = self.create_peer("Other")
        for bot in (other, self.worker):
            self.sqlite_exec("UPDATE tasks SET assignees_json = ? WHERE id = ?", (json.dumps([bot]), given))
        for status in ("done", "in_progress"):
            self.sqlite_exec("UPDATE tasks SET status = ? WHERE id = ?", (status, reopened))
        self.sqlite_exec("UPDATE tasks SET status = 'queued', version = version + 1 WHERE id = ?", (touched,))
        self.answer(row["message_id"], "\n".join(f"#{task_id}: 남은 일 없음" for task_id in (given, reopened, touched)))
        self.restart(PEERS_CARRY_ON_TICK_MS="40")
        self.begin()
        _wait_for(lambda: self.log(touched), description="the answer that still counts")
        self.after_rounds()
        self.assertEqual((self.log(given), self.log(reopened)), ([], []))

    def test_naming_the_task_elsewhere_shows_that_the_bot_is_there(self) -> None:
        task_id = self.task()
        self.begin()
        old = self.wait_ask(task_id)["message_id"]
        self.hours_pass()
        self.wait_ask(task_id, 2)
        self.answer(old, f"업무 #{task_id}은 남은 일 없음")
        _wait_for(lambda: self.ask(task_id)["answered"], description="a sign of life")
        self.assertEqual((self.log(task_id), self.sqlite_all("SELECT task_id FROM task_status_checks")), ([], []))

    def test_work_that_went_away_and_came_back_is_asked_anew(self) -> None:
        task_id = self.task()
        self.begin()
        old = self.wait_ask(task_id)["message_id"]
        other = self.create_peer("Other")
        self.sqlite_exec("UPDATE peers SET muted = 1 WHERE id = ?", (other,))
        give = lambda bot: self.sqlite_exec("UPDATE tasks SET assignees_json = ? WHERE id = ?", (json.dumps([bot]), task_id))
        give(other)
        _wait_for(lambda: self.ask(task_id) is None, description="the old count to go")
        self.hours_pass()
        give(self.worker)
        row = self.wait_ask(task_id)
        self.answer(old, "남은 일 없음")
        self.after_rounds()
        self.assertEqual((self.log(task_id), self.ask(task_id)["answered"]), ([], 0))
        self.assertGreater(row["message_id"], old)

    def test_an_answer_about_one_task_is_none_about_the_others(self) -> None:
        first, second = self.task("첫 일"), self.task("둘째 일")
        self.begin()
        row = self.wait_ask(second)
        self.answer(row["message_id"], f"#{first}: 지금 이어서 합니다.")
        _wait_for(lambda: self.ask(first)["answered"], description="the answer")
        self.after_rounds()
        self.assertEqual(self.ask(second)["answered"], 0)
        # Naming none of them is a word about all of them, and no news for any log.
        self.answer(row["message_id"], "확인하겠습니다")
        _wait_for(lambda: self.ask(second)["answered"], description="the general answer")
        self.assertEqual(self.log(second), [])

    def test_while_alerts_are_off_no_incident_is_noted(self) -> None:
        task_id = self.task()
        self.sqlite_exec("INSERT OR REPLACE INTO hub_settings (key, value) VALUES ('hubbot_notify_mode', 'off')")
        self.begin()
        for tries in (1, 2, 3):
            self.wait_ask(task_id, tries)
            self.hours_pass()
        row = _wait_for(lambda: (lambda one: one if one and one["told_at"] else None)(self.ask(task_id)), description="passed on")
        self.assertEqual(row["incident"], "")
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM hub_open_incidents"), [(0,)])

    def test_work_that_still_has_no_next_step_is_asked_again_and_then_passed_on(self) -> None:
        task_id = self.task()
        self.begin()
        for tries in (1, 2, 3):
            row = self.wait_ask(task_id, tries)
            self.answer(row["message_id"], "확인하겠습니다")
            _wait_for(lambda: (self.ask(task_id) or {}).get("answered"), description="the answer")
            self.hours_pass()
        _wait_for(lambda: (self.ask(task_id) or {}).get("told_at"), description="passed on")
        self.after_rounds()
        self.assertEqual(len(self.told()), 3)
        [(kind, title, summary)] = self.briefing()
        self.assertEqual((kind, title), ("digest", f"이어서 진행되지 않는 업무 #{task_id}"))
        self.assertIn("확인하겠습니다", summary)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM hub_open_incidents"), [(0,)])

    def test_a_hand_over_counts_once_the_review_has_it(self) -> None:
        unknown, settled = self.task("점검이 모르는 일"), self.task("점검이 닫은 일")
        self.case(settled, "closed")
        self.begin()
        for tries in (1, 2, 3):
            row = self.wait_ask(unknown, tries)
            self.answer(row["message_id"], "확인하겠습니다")
            _wait_for(lambda: self.ask(unknown)["answered"] and self.ask(settled)["answered"], description="the answer")
            self.hours_pass()
        # What was settled is on the list again, with a date. What is not on it stays with us.
        _wait_for(lambda: self.ask(settled)["passed_at"] and self.ask(unknown)["told_at"], description="one hand-over")
        self.after_rounds()
        self.assertEqual(self.cases(), [(f"task:{settled}", "fixed", 1)])
        self.assertEqual(self.ask(unknown)["passed_at"], "")
        self.assertEqual((len(self.told()), len(self.briefing())), (3, 2), "tried again in silence")
        self.case(unknown, "fine")
        _wait_for(lambda: self.ask(unknown)["passed_at"], description="the other hand-over")
        self.assertIn((f"task:{unknown}", "fine", 1), self.cases())
        self.assertEqual(len(self.briefing()), 2)

    def test_what_a_person_is_asked_about_is_not_taken_back(self) -> None:
        first, second = self.task("첫 일"), self.task("여쭙는 일")
        self.begin()
        row = self.wait_ask(second)
        self.case(second, "person")
        self.answer(row["message_id"], f"#{first}: 남은 일 없음\n#{second}: 남은 일 없음")
        _wait_for(lambda: self.log(first), description="the answer")
        self.after_rounds()
        self.assertEqual(self.cases(), [(f"task:{second}", "person", 0)])

    def test_silence_is_one_incident_that_closes_when_the_work_moves(self) -> None:
        task_id = self.task()
        self.begin()
        for tries in (1, 2, 3):
            self.wait_ask(task_id, tries)
            self.hours_pass()
        opened = lambda: self.sqlite_all("SELECT title, state FROM hub_open_incidents")
        _wait_for(opened, description="the incident")
        self.after_rounds()
        self.assertEqual(opened(), [(f"업무 #{task_id} 멈춤", "open")])
        self.assertEqual(len(self.told()), 3)
        # A date that somebody else set does not make the bot speak.
        slot = self.slot(task_id, "pending", ahead(days=1), ago(minutes=1))
        self.after_rounds()
        self.assertEqual(self.left(), {"scheduled": 1})
        self.assertEqual(opened()[0][1], "open")
        # Nor does a word of the bot about something else.
        code, payload = self.request("POST", "/send-message", {"from_id": self.worker, "to_id": self.human, "text": "다른 이야기"})
        self.assertEqual(code, 200, payload)
        self.after_rounds()
        self.assertEqual(opened()[0][1], "open")
        self.sqlite_exec("UPDATE bot_schedules SET updated_by = ?, updated_at = ? WHERE id = ?", (self.worker, ahead(seconds=1), slot))
        _wait_for(lambda: opened()[0][1] == "resolved", description="the end of the incident")
        self.assertIsNone(self.ask(task_id))

    def test_a_bot_that_only_returns_errors_has_not_answered(self) -> None:
        task_id = self.task()
        self.begin()
        for tries in (1, 2, 3):
            row = self.wait_ask(task_id, tries)
            self.answer(row["message_id"], "⚠️ [Worker] 처리 중 오류: context deadline exceeded")
            self.hours_pass()
        _wait_for(lambda: self.sqlite_all("SELECT 1 FROM hub_open_incidents"), description="the incident")
        self.assertEqual(self.ask(task_id)["answered"], 0)
        [(text,)] = self.sqlite_all("SELECT text FROM messages WHERE from_id = 'hubbot' AND text LIKE '[장애] 업무%'")
        self.assertIn("오류만 돌아옵니다", text)
        self.assertIn("context deadline exceeded", text)

    def test_what_was_passed_on_is_taken_up_again_a_day_later(self) -> None:
        task_id = self.task()
        self.begin()
        self.wait_ask(task_id)
        self.sqlite_exec("UPDATE carry_on_asks SET tries = 3, answered = 1, told_at = ?1, passed_at = ?1", (ago(hours=25),))
        self.hours_pass()
        _wait_for(lambda: len(self.told()) == 2, description="a new start")
        self.assertEqual(self.wait_ask(task_id)["told_at"], "")


class WordTests(unittest.TestCase):
    def test_parts_and_nothing_left(self) -> None:
        script = """
          import assert from "node:assert/strict";
          import { partAbout, saysNothingLeft } from "./broker/carry_on.ts";
          const text = "정리했습니다\\n- #12: 끝\\n  근거 있음\\n- #123: 진행 중";
          assert.equal(partAbout(text, 12, [123]), "- #12: 끝\\n  근거 있음");
          assert.equal(partAbout(text, 123, [12]), "- #123: 진행 중");
          assert.equal(partAbout(text, 7, [12]), "");
          assert.equal(partAbout("그냥 답", 7, []), "그냥 답");
          for (const yes of ["남은 일 없음", "**남은 일 없음**", "남은 작업이 없습니다", "남은 할 일은 없어요", "남은 일 0건"]) assert.ok(saysNothingLeft(yes), yes);
          for (const no of ["남은 일이 있습니다", "남은 일: 배포", "확인하겠습니다", "문제 없음"]) assert.ok(!saysNothingLeft(no), no);
          console.log("ok");
        """
        out = subprocess.run(["bun", "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, timeout=20, check=True)
        self.assertEqual(out.stdout.strip(), "ok")


class PutOffSlotTests(CarryOnCase):
    def setUp(self) -> None:
        super().setUp()
        self.restart(PEERS_CARRY_ON_TICK_MS="0", PEERS_SCHEDULE_WAKEUP_INTERVAL_MS="50")

    def state(self, slot_id: int) -> tuple[str, int]:
        return self.sqlite_all("SELECT status, wakeup_count FROM bot_schedules WHERE id = ?", (slot_id,))[0]

    def test_a_slot_put_off_to_a_later_time_comes_up_then(self) -> None:
        was = ago(hours=30)
        later = self.slot(self.task("아직"), "deferred", ahead(hours=5), ago(hours=20), moved_from=was)
        # Put aside before its time came, with the time left as it was.
        no_time = self.slot(self.task("새 시각 없이 미룸"), "deferred", ago(minutes=9), ago(hours=20))
        finished = self.task("끝난 업무")
        kept = self.slot(finished, "deferred", ago(minutes=9), ago(hours=20))
        self.sqlite_exec("UPDATE tasks SET status = 'done' WHERE id = ?", (finished,))
        self.sqlite_exec("UPDATE bot_schedules SET deferred_from = ? WHERE id = ?", (was, kept))
        due = self.slot(self.task("때가 됨"), "deferred", ago(minutes=5), ago(hours=20), moved_from=was)
        _wait_for(lambda: self.state(due) == ("pending", 1), description="the wake-up")
        self.assertEqual([self.state(slot)[0] for slot in (later, no_time, kept)], ["deferred"] * 3)
        self.assertEqual(self.sqlite_all("SELECT status FROM tasks WHERE id = ?", (finished,)), [("done",)])

    def test_a_bot_that_sets_a_new_time_is_woken_then(self) -> None:
        slot = self.slot(self.task("옮긴 일"), "deferred", ago(hours=30), ago(hours=40))
        code, payload = self.request("PATCH", f"/api/schedules/{slot}", {"status": "deferred", "scheduled_at": ahead(seconds=3), "updated_by": self.worker})
        self.assertEqual(code, 200, payload)
        _wait_for(lambda: self.state(slot) == ("pending", 1), description="the wake-up at the new time")


if __name__ == "__main__":
    unittest.main()
