"""What HubBot puts right by itself, and whether it stays right.

A real broker talks to a mock HubBot engine whose answers the test sets.
Bot names here are arbitrary: corrections must work on any hub.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tests.test_hubbot_ops import _wait_for
from tests.test_org_review import OrgReviewCase, ago

DONE = "배치 작업 전체 완료했습니다. 남은 일 없습니다."


def ahead(**delta: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def fix(case: dict[str, Any], act: str, quote: str = "", **extra: Any) -> dict[str, Any]:
    """Takes up the offer named `act`, or says fine when it was not offered."""
    offer = next((item for item in case.get("can_fix", []) if item["act"] == act), None)
    if offer is None:
        return {"key": case["key"], "verdict": "fine"}
    return {"key": case["key"], "verdict": "problem", "stage": "멈춤", "cause": "기록이 실제와 다름", "quote": quote or case["seen"][0],
            "act": act, "done_when": "기록이 실제와 같음", "summary": "기록이 실제와 달라 맞춥니다.",
            **{key: offer[key] for key in ("task_id", "slot_id") if key in offer}, **extra}


class OrgCorrectionTests(OrgReviewCase):
    def setUp(self) -> None:
        super().setUp()
        self.clear: bool | None = True
        self.asked: list[dict[str, Any]] = []
        handler = self.engine.httpd.RequestHandlerClass
        review = handler.do_POST
        outer = self

        def do_post(request: Any) -> None:
            if request.path != "/internal/order-check":
                review(request)
                return
            outer.asked.append(json.loads(request.rfile.read(int(request.headers.get("Content-Length") or 0))))
            request.reply({"clear": outer.clear})

        handler.do_POST = do_post

    # -- helpers -----------------------------------------------------------

    def begin(self, alone: bool = True) -> None:
        if alone:
            self.allow_alone()
        super().begin()

    def allow_alone(self) -> None:
        status, payload = self.put_config({"action_autonomy": "operator"})
        self.assertEqual(status, 200, payload)

    def task(self, title: str = "야간 배치 정리", auto: bool = True, hours: float = 9, due: str | None = None) -> int:
        task_id = self.stalled_task(title, hours=hours)
        self.sqlite_exec("UPDATE tasks SET auto_created = ?, due_at = ? WHERE id = ?", (int(auto), due, task_id))
        return task_id

    def said(self, task_id: int, text: str, at: str, bot: str | None = None) -> None:
        rows = json.loads(self.sqlite_all("SELECT updates_json FROM tasks WHERE id = ?", (task_id,))[0][0])
        rows.append({"at": at, "by": bot or self.worker, "kind": "reply", "text": text})
        self.sqlite_exec("UPDATE tasks SET updates_json = ? WHERE id = ?", (json.dumps(rows, ensure_ascii=False), task_id))

    def slot(self, task_id: int, status: str, when: str, changed: str) -> int:
        code, payload = self.request("POST", "/api/schedules", {
            "bot_id": self.worker, "theme": "t", "title": "실행", "why": "확인", "task_id": task_id, "scheduled_at": when, "status": status, "created_by": "hubbot"})
        self.assertEqual(code, 201, payload)
        slot_id = int(self.sqlite_all("SELECT MAX(id) FROM bot_schedules")[0][0])
        self.sqlite_exec("UPDATE bot_schedules SET updated_at = ? WHERE id = ?", (changed, slot_id))
        self.sqlite_exec("UPDATE tasks SET status = 'in_progress' WHERE id = ?", (task_id,))
        return slot_id

    def correction(self, *states: str, act: str | None = None) -> dict[str, Any]:
        columns = ["id", "act", "task_id", "slot_id", "bot_id", "state", "outcome", "by_person", "quote"]

        def found() -> dict[str, Any] | None:
            rows = self.sqlite_all(f"SELECT {', '.join(columns)} FROM org_corrections ORDER BY id DESC")
            return next((row for row in (dict(zip(columns, item)) for item in rows) if row["state"] in states and act in (None, row["act"])), None)
        return _wait_for(found, description=f"a correction in {states}")

    def corrections(self) -> int:
        return int(self.sqlite_all("SELECT COUNT(*) FROM org_corrections")[0][0])

    def later(self, hours: float) -> None:
        """The correction was made that long ago."""
        self.sqlite_exec("UPDATE org_corrections SET at = ?, check_at = ? WHERE state = 'watching'", (ago(hours=hours), ago(minutes=1)))

    def status(self, task_id: int) -> str:
        return str(self.sqlite_all("SELECT status FROM tasks WHERE id = ?", (task_id,))[0][0])

    def owners(self, task_id: int) -> list[str]:
        return json.loads(self.sqlite_all("SELECT assignees_json FROM tasks WHERE id = ?", (task_id,))[0][0])

    # -- finished work -----------------------------------------------------

    def test_finished_work_behind_a_hold_is_closed_with_its_slot(self) -> None:
        task_id = self.task()
        slot_id = self.slot(task_id, "hold", ago(hours=8), ago(hours=8))
        self.said(task_id, DONE, ago(hours=1))
        self.engine.answer = lambda case: fix(case, "close_task", "전체 완료했습니다")
        self.begin()
        self.correction("watching", act="close_task")
        self.assertEqual(self.status(task_id), "done")
        self.assertEqual(self.sqlite_all("SELECT status FROM bot_schedules WHERE id = ?", (slot_id,)), [("done",)])
        [case] = [case for case in self.engine.cases() if case["key"] == f"task:{task_id}"]
        self.assertIn("보류된 뒤", case["seen"][0])
        self.assertEqual(self.sent(), [], "nobody had to be asked")
        self.later(25)
        self.assertIn("그대로", self.correction("held")["outcome"])

    def test_the_words_must_be_the_owners(self) -> None:
        task_id = self.task()
        self.said(task_id, "절반쯤 진행했습니다", ago(hours=4))
        self.engine.answer = lambda case: fix(case, "close_task")
        self.begin()
        self.case(f"task:{task_id}")
        self.settle()
        self.assertEqual((self.corrections(), self.status(task_id)), (0, "in_progress"))

    def test_a_plan_or_a_question_is_no_report(self) -> None:
        words = ["1차 완료되면 2차를 시작합니다", "이거 완료 처리할까요?", "아직 완료하지 못했습니다", "검토 완료 예정입니다"]
        tasks = [self.task(f"일 {index}") for index in range(len(words))]
        for task_id, text in zip(tasks, words):
            self.said(task_id, text, ago(hours=4))
        self.engine.answer = lambda case: fix(case, "close_task", case["owner_said"][-1]["text"])
        self.begin()
        for task_id in tasks:
            self.wait_state(f"task:{task_id}", "waiting")
        self.assertEqual((self.corrections(), self.briefing()), (0, []))

    def test_work_with_a_slot_still_to_come_is_not_closed(self) -> None:
        task_id = self.task(due=ahead(hours=10))
        self.slot(task_id, "hold", ahead(hours=20), ago(hours=8))
        self.said(task_id, DONE, ago(hours=1))
        self.engine.answer = lambda case: fix(case, "close_task", "전체 완료했습니다")
        self.begin()
        self.assertNotIn("close_task", [item["act"] for item in self.case(f"task:{task_id}").get("can_fix", [])])

    def test_what_a_person_held_stays_held(self) -> None:
        task_id = self.task()
        slot_id = self.slot(task_id, "hold", ago(hours=8), ago(hours=8))
        self.sqlite_exec("UPDATE bot_schedules SET updated_by = 'dashboard' WHERE id = ?", (slot_id,))
        self.said(task_id, "기다리던 자료를 받았습니다.", ago(hours=1))
        self.engine.answer = lambda case: fix(case, "resume_slot", "자료를 받았습니다", message="이어 갑니다.")
        self.begin()
        self.assertNotIn("resume_slot", [item["act"] for item in self.case(f"task:{task_id}").get("can_fix", [])])

    def test_nothing_is_handed_to_a_bot_at_an_outside_provider(self) -> None:
        task_id = self.silent_owner()
        self.sqlite_exec("UPDATE peers SET kind = 'service' WHERE id = ?", (self.other,))
        self.engine.answer = lambda case: fix(case, "reassign", bot_id=self.other, message="이어서 정리해 주세요.")
        self.begin()
        self.wait_state(f"task:{task_id}", "person")
        self.assertEqual((self.corrections(), self.sent(self.other)), (0, []))

    def test_what_a_person_made_goes_to_the_person(self) -> None:
        task_id = self.task(auto=False)
        slot_id = self.slot(task_id, "hold", ago(hours=8), ago(hours=8))
        self.said(task_id, DONE, ago(hours=4))
        self.engine.answer = lambda case: fix(case, "close_task", "전체 완료했습니다")
        self.begin()
        self.correction("watching")
        self.assertEqual(self.status(task_id), "review")
        self.assertEqual(self.sqlite_all("SELECT status FROM bot_schedules WHERE id = ?", (slot_id,)), [("hold",)])
        self.assertEqual([row[1] for row in self.briefing() if row[0] == "approval_mention"], ["완료 확인: 야간 배치 정리"])

    def test_with_the_switch_off_nothing_is_offered_or_changed(self) -> None:
        task_id = self.task()
        self.said(task_id, DONE, ago(hours=4))
        self.engine.answer = lambda case: {**fix({**case, "can_fix": [{"act": "close_task", "task_id": task_id}]}, "close_task", "전체 완료했습니다"), "bot_id": self.worker}
        self.begin(alone=False)
        self.assertNotIn("can_fix", self.case(f"task:{task_id}"))
        self.settle()
        self.assertEqual((self.corrections(), self.status(task_id)), (0, "in_progress"))

    def test_the_persons_own_word_closes_the_task_it_is_about(self) -> None:
        task_id = self.task("여름 공모전 신청서 접수")
        self.slot(task_id, "hold", ago(hours=8), ago(hours=8))
        ask = self.say(self.human, "hubbot", "여름 공모전 신청서 접수는 끝났어", ago(hours=2), "direct:hubbot")
        self.engine.answer = lambda case: fix(case, "close_task", "접수는 끝났어")
        self.begin()
        self.assertEqual(self.correction("watching")["task_id"], task_id)
        self.assertEqual(self.status(task_id), "done")
        self.assertIn(f"request:{ask}", [case["key"] for case in self.engine.cases()])

    # -- does it hold ------------------------------------------------------

    def test_a_person_who_takes_it_back_is_right_for_good(self) -> None:
        task_id = self.task()
        self.said(task_id, DONE, ago(hours=4))
        self.engine.answer = lambda case: fix(case, "close_task", "전체 완료했습니다")
        self.begin()
        self.correction("watching")
        code, payload = self.request("PATCH", f"/api/tasks/{task_id}", {"status": "in_progress"})
        self.assertEqual(code, 200, payload)
        self.sqlite_exec("UPDATE org_corrections SET check_at = ?", (ago(minutes=1),))
        self.assertEqual(self.correction("undone")["by_person"], 1)
        looks = len(self.engine.looks)
        self.sqlite_exec("DELETE FROM org_review_cases")
        _wait_for(lambda: len(self.engine.looks) > looks, description="another look")
        self.assertNotIn("close_task", [item["act"] for item in self.engine.looks[-1]["cases"][0].get("can_fix", [])])
        self.settle()
        self.assertEqual((self.corrections(), self.status(task_id)), (1, "in_progress"))

    # -- schedules ---------------------------------------------------------

    def test_a_hold_whose_reason_is_gone_runs_again(self) -> None:
        task_id = self.task()
        slot_id = self.slot(task_id, "hold", ago(hours=8), ago(hours=8))
        self.said(task_id, "기다리던 자료를 받았습니다. 이제 이어서 할 수 있습니다.", ago(hours=1))
        self.engine.answer = lambda case: fix(case, "resume_slot", "자료를 받았습니다", in_hours=2, message="받은 자료로 정리를 이어 갑니다.")
        self.begin()
        self.correction("watching", act="resume_slot")
        [(state, when)] = self.sqlite_all("SELECT status, scheduled_at FROM bot_schedules WHERE id = ?", (slot_id,))
        self.assertEqual(state, "pending")
        self.assertGreater(when, ahead(hours=1))
        self.assertIn("받은 자료로", self.asked[0]["text"], "the text that wakes the bot was judged")

    def test_a_hold_nobody_spoke_about_stays(self) -> None:
        task_id = self.task(hours=60)
        self.slot(task_id, "hold", ago(hours=40), ago(hours=50))
        self.engine.answer = lambda case: fix(case, "resume_slot")
        self.begin()
        case = self.case(f"task:{task_id}")
        self.assertIn("하루 넘게 지남", case["seen"][0])
        self.assertNotIn("resume_slot", [item["act"] for item in case.get("can_fix", [])])

    def test_a_missing_next_step_is_booked_and_followed(self) -> None:
        task_id = self.task()
        self.said(task_id, "1차 정리 끝. 2차는 오늘 밤에 이어서 합니다.", ago(hours=4))
        self.engine.answer = lambda case: fix(case, "book_check", in_hours=5, message="2차 정리를 이어서 합니다.")
        self.begin()
        row = self.correction("watching", act="book_check")
        self.assertEqual(self.sqlite_all("SELECT bot_id, status, task_id FROM bot_schedules WHERE id = ?", (row["slot_id"],)), [(self.worker, "pending", task_id)])
        self.sqlite_exec("UPDATE bot_schedules SET scheduled_at = ?, wakeup_count = 3, last_wakeup_at = ? WHERE id = ?", (ago(hours=4), ago(hours=1), row["slot_id"]))
        self.later(9)
        self.assertIn("답이 없음", self.correction("failed")["outcome"])

    def shared_task(self) -> int:
        task_id = self.task()
        self.sqlite_exec("UPDATE tasks SET assignees_json = ? WHERE id = ?", (json.dumps([self.worker, self.other]), task_id))
        self.said(task_id, "제 몫은 끝났고 나머지는 다른 담당이 이어서 합니다.", ago(hours=4))
        return task_id

    def test_a_step_of_a_shared_task_goes_to_the_owner_it_belongs_to(self) -> None:
        task_id = self.shared_task()
        self.engine.answer = lambda case: fix(case, "book_check", bot_id=self.other, in_hours=5, message="남은 수치를 냅니다.")
        self.begin()
        row = self.correction("watching", act="book_check")
        self.assertEqual(self.sqlite_all("SELECT bot_id, task_id FROM bot_schedules WHERE id = ?", (row["slot_id"],)), [(self.other, task_id)])
        [offer] = [item for item in self.case(f"task:{task_id}")["can_fix"] if item["act"] == "book_check"]
        self.assertIn(self.worker, offer["does"])
        self.assertIn(self.other, offer["does"])

    def test_nothing_is_booked_when_nobody_said_whose_step_it_is(self) -> None:
        task_id = self.shared_task()
        self.engine.answer = lambda case: fix(case, "book_check", in_hours=5, message="남은 수치를 냅니다.")
        self.begin()
        self.wait_state(f"task:{task_id}", "waiting")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules"), [(0,)])
        self.assertEqual(self.sent() + self.sent(self.other), [])

    # -- a silent owner ----------------------------------------------------

    def silent_owner(self, hours: float = 20) -> int:
        task_id = self.task(due=ahead(hours=10), hours=hours + 2)
        self.say(self.worker, "hubbot", "시작하겠습니다", ago(hours=hours + 1))
        for back in (hours, hours - 1):
            self.say("hubbot", self.worker, "진행 상황을 알려 주세요.", ago(hours=back))
        return task_id

    def test_work_of_a_silent_bot_goes_to_one_that_fits(self) -> None:
        task_id = self.silent_owner()
        slot_id = self.slot(task_id, "pending", ago(hours=30), ago(hours=30))
        self.engine.answer = lambda case: fix(case, "reassign", bot_id=self.other, message="채널 기준 수치를 오늘 안에 정리해 주세요.")
        self.begin()
        self.correction("watching", act="reassign")
        self.assertIn("아무 말이 없음", " ".join(self.case(f"task:{task_id}")["seen"]))
        self.assertIn(self.other, self.owners(task_id))
        self.assertNotIn(self.worker, self.owners(task_id))
        self.assertEqual(self.sqlite_all("SELECT bot_id FROM bot_schedules WHERE id = ?", (slot_id,)), [(self.other,)])
        [text] = self.sent(self.other)
        self.assertIn("채널 기준 수치", text)
        self.assertIn("승인된 범위 안에서만", text)
        self.assertEqual(len(self.sqlite_all("SELECT 1 FROM messages WHERE from_id = 'hubbot' AND to_id = ? AND text LIKE '[담당 변경]%'", (self.worker,))), 1)
        self.say(self.other, "hubbot", "받았습니다. 시작합니다.", ago(minutes=1))
        self.later(4)
        self.assertIn("새 담당", self.correction("held")["outcome"])

    def test_only_the_share_of_the_silent_one_moves(self) -> None:
        third = self.create_peer("Third")
        task_id = self.silent_owner()
        self.sqlite_exec("UPDATE tasks SET assignees_json = ? WHERE id = ?", (json.dumps([self.worker, third]), task_id))
        self.say(third, "hubbot", "제 몫은 진행 중입니다", ago(hours=1))
        self.engine.answer = lambda case: fix(case, "reassign", bot_id=self.other, message="채널 기준 수치를 오늘 안에 정리해 주세요.")
        self.begin()
        self.correction("watching", act="reassign")
        self.assertIn("담당 중 Worker", " ".join(self.case(f"task:{task_id}")["seen"]))
        owners = self.owners(task_id)
        self.assertEqual((third in owners, self.other in owners, self.worker in owners), (True, True, False))

    def test_a_new_owner_that_is_silent_too_comes_back(self) -> None:
        task_id = self.silent_owner()
        self.engine.answer = lambda case: fix(case, "reassign", bot_id=self.other, message="이어서 정리해 주세요.")
        self.begin()
        self.correction("watching", act="reassign")
        looks = len(self.engine.looks)
        self.later(4)
        self.correction("failed")
        _wait_for(lambda: len(self.engine.looks) > looks, description="another look")
        again = self.engine.looks[-1]["cases"][0]
        self.assertIn("안 풀림", again["corrected"][-1]["result"])
        self.assertNotIn("reassign", [item["act"] for item in again.get("can_fix", [])])
        self.assertIn(self.other, self.owners(task_id))

    def test_what_a_person_must_decide_is_asked_not_moved(self) -> None:
        task_id = self.silent_owner()
        self.clear = False
        self.engine.answer = lambda case: fix(case, "reassign", bot_id=self.other, message="운영에 배포해 주세요.")
        self.begin()
        self.wait_state(f"task:{task_id}", "person")
        self.assertEqual((self.corrections(), self.owners(task_id)[-1]), (0, self.worker))
        self.assertEqual(self.sent(self.other), [])
        told = _wait_for(self.briefing, description="the question")
        self.assertIn("Helper에게 넘길까요? 아직 바꾸지 않았습니다", told[0][2])

    def test_no_judgement_is_tried_again_before_a_person_is_asked(self) -> None:
        task_id = self.silent_owner()
        key = f"task:{task_id}"
        self.clear = None
        self.engine.answer = lambda case: fix(case, "reassign", bot_id=self.other, message="이어서 정리해 주세요.")
        self.begin()
        self.wait_state(key, "waiting")
        self.assertEqual((self.corrections(), self.briefing()), (0, []))
        self.clear = True
        self.make_due(key)
        self.correction("watching", act="reassign")

    def test_nothing_moves_to_a_bot_that_is_not_there(self) -> None:
        task_id = self.silent_owner()
        self.engine.answer = lambda case: fix(case, "reassign", bot_id="nobody", message="이어서 정리해 주세요.")
        self.begin()
        self.wait_state(f"task:{task_id}", "person")
        self.assertEqual(self.corrections(), 0)

    def test_a_short_silence_gets_a_new_connection_first(self) -> None:
        task_id = self.task(hours=9)
        self.say(self.worker, "hubbot", "시작하겠습니다", ago(hours=8))
        self.say("hubbot", self.worker, "진행 상황을 알려 주세요.", ago(hours=6))
        self.engine.answer = lambda case: fix(case, "reconnect")
        self.begin()
        self.correction("watching", act="reconnect")
        self.assertEqual([item["act"] for item in self.case(f"task:{task_id}")["can_fix"]], ["reconnect"])

    def slept_through(self, hours: float = 3, reply: int | None = None) -> tuple[int, int]:
        """A due step that was woken three times, with the deadline still to come."""
        task_id = self.task(hours=hours + 6)
        self.said(task_id, "신청을 마쳤고 다음 단계는 문제 확인입니다", ago(hours=hours + 5))
        self.slot(task_id, "pending", ahead(hours=150), ago(hours=hours + 5))
        due = self.slot(task_id, "pending", ago(hours=hours), ago(hours=hours + 5))
        self.say(self.worker, "hubbot", "공개되면 확인하겠습니다", ago(hours=hours + 2))
        for back in (0, 0.5, 1):
            self.say("hubbot", self.worker, "예정된 일정의 때가 되었습니다. 진행해 주세요.", ago(hours=hours - back))
        self.sqlite_exec("UPDATE bot_schedules SET wakeup_count = 3, last_wakeup_at = ?, last_wakeup_reply_message_id = ?, last_wakeup_skip_reason = 'max_wakeups_reached' WHERE id = ?",
                         (ago(hours=hours - 1), reply, due))
        return task_id, due

    def wakes(self, slot_id: int) -> tuple[Any, ...]:
        return self.sqlite_all("SELECT wakeup_count, last_wakeup_skip_reason, scheduled_at FROM bot_schedules WHERE id = ?", (slot_id,))[0]

    def test_a_step_slept_through_is_seen_behind_a_later_deadline(self) -> None:
        task_id, due = self.slept_through()
        self.engine.answer = lambda case: fix(case, "reconnect")
        self.begin()
        self.correction("watching", act="reconnect")
        case = self.case(f"task:{task_id}")
        self.assertIn("3번 깨웠지만 그대로임", " ".join(case["seen"]))
        self.assertEqual([item["act"] for item in case["can_fix"]], ["reconnect"])
        # Nothing said yet: the step is not called again.
        self.later(1)
        _wait_for(lambda: "아직 말이 없음" in self.correction("watching")["outcome"], description="the first check")
        self.assertEqual(self.wakes(due)[0], 3)
        # Other words show it is back. They do not settle the step it slept through.
        self.say(self.worker, "hubbot", "다시 연결되었습니다", ago(minutes=0))
        self.later(1)
        _wait_for(lambda: "다시 깨움" in self.correction("watching")["outcome"], description="another wake-up")
        self.assertLess(self.wakes(due)[0], 3)
        self.assertNotEqual(self.wakes(due)[1], "max_wakeups_reached")
        self.sqlite_exec("UPDATE bot_schedules SET status = 'done' WHERE id = ?", (due,))
        self.later(1)
        self.assertIn("다시 움직임", self.correction("held")["outcome"])

    def test_a_bot_that_is_back_and_still_leaves_the_step_is_no_success(self) -> None:
        task_id, due = self.slept_through(hours=30)
        self.engine.answer = lambda case: fix(case, "reconnect")
        self.begin()
        self.correction("watching", act="reconnect")
        self.say(self.worker, "hubbot", "다시 연결되었습니다", ago(minutes=0))
        self.later(1)
        _wait_for(lambda: "다시 깨움" in self.correction("watching")["outcome"], description="another wake-up")
        # The wake-up looks only a day back, so an old step moves to now.
        self.assertGreater(self.wakes(due)[2], ago(hours=1))
        self.sqlite_exec("UPDATE org_corrections SET before_json = json_set(before_json, '$.woken_again', ?), check_at = ?", (ago(hours=4), ago(minutes=1)))
        self.assertIn("그대로임", self.correction("failed")["outcome"])

    def test_wake_again_updates_slot_before_outcome_and_does_not_claim_wake_when_autonomy_off(self) -> None:
        task_id, due = self.slept_through(hours=30)
        self.engine.answer = lambda case: fix(case, "reconnect")
        self.begin()
        self.correction("watching", act="reconnect")
        # Turn autonomy off before the bot replies: wakeAgainSlot cannot act, so outcome must not falsely claim wake-up.
        status, payload = self.put_config({"action_autonomy": "ask_each"})
        self.assertEqual(status, 200, payload)
        original_slot = self.wakes(due)
        self.say(self.worker, "hubbot", "다시 연결되었습니다", ago(minutes=0))
        self.later(1)
        checked = _wait_for(
            lambda: next(
                (
                    row
                    for row in self.sqlite_all(
                        "SELECT state, outcome, before_json, checked_at FROM org_corrections WHERE act = 'reconnect' AND checked_at != '' ORDER BY id DESC LIMIT 1"
                    )
                ),
                None,
            ),
            description="check while autonomy is off",
        )
        self.assertEqual(checked[0], "watching")
        self.assertNotIn("다시 깨움", checked[1])
        self.assertIn("깨우지 못함", checked[1])
        self.assertNotIn("woken_again", json.loads(checked[2]))
        self.assertEqual(self.wakes(due), original_slot)

        # Re-enable autonomy and re-check: the moment "다시 깨움" is visible, slot and before_json.woken_again must already be updated.
        self.allow_alone()
        self.later(1)
        outcome, before_json, wakeup_count, skip_reason, scheduled_at = _wait_for(
            lambda: next(
                iter(
                    self.sqlite_all(
                        """SELECT c.outcome, c.before_json, s.wakeup_count, s.last_wakeup_skip_reason, s.scheduled_at
                           FROM org_corrections c
                           JOIN bot_schedules s ON s.id = c.slot_id
                           WHERE c.act = 'reconnect' AND c.outcome LIKE '%다시 깨움%'
                           ORDER BY c.id DESC LIMIT 1"""
                    )
                ),
                None,
            ),
            description="atomic wake-up snapshot",
        )
        self.assertIn("다시 깨움", outcome)
        self.assertTrue(json.loads(before_json).get("woken_again"))
        self.assertGreater(scheduled_at, ago(hours=1))
        self.assertLess(wakeup_count, 3)
        self.assertNotEqual(skip_reason, "max_wakeups_reached")

        # After the scheduler fires the first wakeup (wakeup_count=1), a subsequent check must not re-arm or reset wakeup_count.
        prev_checked_at = str(self.sqlite_all("SELECT checked_at FROM org_corrections WHERE act = 'reconnect' ORDER BY id DESC LIMIT 1")[0][0])
        self.sqlite_exec("UPDATE bot_schedules SET wakeup_count = 1, last_wakeup_at = ? WHERE id = ?", (ago(minutes=0), due))
        self.sqlite_exec("UPDATE org_corrections SET check_at = ? WHERE act = 'reconnect'", (ago(minutes=1),))
        _wait_for(
            lambda: next(
                (
                    row
                    for row in self.sqlite_all("SELECT checked_at FROM org_corrections WHERE act = 'reconnect' ORDER BY id DESC LIMIT 1")
                    if str(row[0]) > prev_checked_at
                ),
                None,
            ),
            description="re-check after first wakeup",
        )
        self.assertEqual(self.wakes(due)[0], 1)

    def test_a_step_that_was_answered_was_not_slept_through(self) -> None:
        said = self.say(self.worker, "hubbot", "확인했습니다", ago(hours=1))
        self.slept_through(reply=said)
        self.begin()
        self.settle()
        self.assertEqual(self.engine.looks, [])

    def test_a_step_slept_through_does_not_wait_for_the_next_planned_look(self) -> None:
        task_id, _ = self.slept_through()
        self.sqlite_exec("INSERT INTO org_review_cases (key, area, title, state, fingerprint, next_at, looked_at, opened_at) VALUES (?, 'progress', '야간 배치 정리', 'fine', 'old', ?, ?, ?)",
                         (f"task:{task_id}", ahead(hours=20), ago(hours=1), ago(hours=1)))
        # The case says which task it is, so an answer without its number counts too.
        self.engine.answer = lambda case: {key: value for key, value in fix(case, "reconnect").items() if key not in ("task_id", "slot_id")}
        self.begin()
        self.correction("watching", act="reconnect")

    def test_the_outage_of_a_step_slept_through_is_no_second_case(self) -> None:
        task_id, due = self.slept_through(hours=9)
        self.say("hubbot", self.worker, "대기", ago(hours=8))
        self.sqlite_exec("INSERT INTO hub_open_incidents (target_key, title, state, opened_at, updated_at, opened_by) VALUES (?, ?, 'open', ?, ?, 'hubbot')",
                         (f"일정 #{due} 멈춤", f"일정 #{due} 멈춤", ago(hours=7), ago(hours=7)))
        self.engine.answer = lambda case: fix(case, "reconnect")
        self.begin()
        self.correction("watching", act="reconnect")
        self.assertEqual([case["key"] for look in self.engine.looks for case in look["cases"]], [f"task:{task_id}"])

    def test_a_case_that_waits_is_read_again_when_its_owner_reports(self) -> None:
        task_id = self.task()
        key = f"task:{task_id}"
        self.engine.answer = lambda case: {"key": case["key"], "verdict": "waiting", "check_after_hours": 24}
        self.begin()
        self.wait_state(key, "waiting")
        self.settle()
        self.assertEqual(len(self.engine.looks), 1)
        self.sqlite_exec("UPDATE org_review_cases SET looked_at = ? WHERE key = ?", (ago(hours=4), key))
        self.engine.answer = lambda case: fix(case, "close_task", "전체 완료했습니다")
        self.said(task_id, DONE, ago(hours=3))
        self.correction("watching", act="close_task")
        self.assertEqual(self.status(task_id), "done")

    def test_corrections_are_told_once_in_the_briefing(self) -> None:
        status, payload = self.request("POST", "/api/hubbot/routines", {
            "title": "아침 브리핑", "prompt": "종합", "schedule_kind": "daily", "time_of_day": "09:00", "notify_policy": "briefing", "is_daily_briefing": True})
        self.assertEqual(status, 201, payload)
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ?", (int((time.time() + 360 * 60) * 1000),))
        task_id = self.task()
        self.said(task_id, DONE, ago(hours=4))
        self.engine.answer = lambda case: fix(case, "close_task", "전체 완료했습니다")
        self.begin()
        self.correction("watching")
        self.assertEqual(self.briefing(), [])
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ?", (int((time.time() + 30 * 60) * 1000),))
        told = _wait_for(lambda: [row for row in self.briefing() if "바로잡은 일" in row[1]], description="the briefing item")
        self.assertEqual(len(told), 1)
        self.assertIn("야간 배치 정리(끝난 업무 정리)", told[0][2])

    # -- telling -----------------------------------------------------------

    def test_the_audit_shows_what_was_corrected(self) -> None:
        task_id = self.task()
        self.said(task_id, DONE, ago(hours=4))
        self.engine.answer = lambda case: fix(case, "close_task", "전체 완료했습니다")
        self.begin()
        self.correction("watching")
        status, payload = self.request("GET", "/api/hubbot/internal/self-audit")
        self.assertEqual(status, 200, payload)
        found = json.dumps(payload, ensure_ascii=False)
        self.assertIn("끝난 업무 정리", found)


class OrgCorrectionWakeOrderUnitTests(unittest.TestCase):
    def test_check_runs_set_slot_before_writing_wake_outcome_and_handles_set_slot_failure(self) -> None:
        bun = shutil.which("bun")
        self.assertIsNotNone(bun, "bun is required to run broker unit assertions")
        module_path = (Path(__file__).resolve().parents[1] / "broker" / "org_corrections.ts").as_posix()
        script = f"""
import {{ Database }} from "bun:sqlite";
import {{ createOrgCorrections, ensureOrgCorrectionsSchema }} from {json.dumps(module_path)};

function setup(nowMs) {{
  const db = new Database(":memory:");
  ensureOrgCorrectionsSchema(db);
  db.run("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, status TEXT, assignees_json TEXT, auto_created INTEGER, status_changed_by TEXT)");
  db.run("CREATE TABLE bot_schedules (id INTEGER PRIMARY KEY, bot_id TEXT, status TEXT, scheduled_at TEXT, updated_at TEXT, updated_by TEXT, last_wakeup_reply_message_id INTEGER)");
  db.run("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, from_id TEXT, sent_at TEXT, from_kind TEXT)");
  db.run("CREATE TABLE shared_states (bot_id TEXT, updated_at TEXT)");
  db.run("CREATE TABLE activity_events (object_key TEXT, actor_id TEXT, created_at TEXT)");
  const oldIso = new Date(nowMs - 30 * 3600_000).toISOString();
  const atIso = new Date(nowMs - 3600_000).toISOString();
  const spokeIso = new Date(nowMs - 10_000).toISOString();
  const dueIso = new Date(nowMs - 60_000).toISOString();
  db.run("INSERT INTO tasks VALUES (1, '배치', 'in_progress', '[\\"w1\\"]', 1, NULL)");
  db.run("INSERT INTO bot_schedules VALUES (10, 'w1', 'pending', ?, ?, 'hubbot', NULL)", [oldIso, oldIso]);
  db.run("INSERT INTO messages (from_id, sent_at, from_kind) VALUES ('w1', ?, 'bot')", [spokeIso]);
  db.run("INSERT INTO org_corrections (case_key, act, task_id, slot_id, bot_id, title, before_json, quote, reason, at, state, check_at) VALUES ('task:1', 'reconnect', 1, 10, 'w1', '배치', '{{}}', 'q', 'r', ?, 'watching', ?)", [atIso, dueIso]);
  return {{ db, oldIso }};
}}

const nowMs = Date.parse("2027-01-01T18:00:00.000Z");

// 1. Success path: inside setSlot, org_corrections MUST NOT yet say "다시 깨움" or have woken_again.
{{
  const {{ db, oldIso }} = setup(nowMs);
  let observedDuringSetSlot = null;
  let setSlotPatch = null;
  const oc = createOrgCorrections({{
    db,
    mayAct: () => true,
    listBots: () => [],
    isHuman: () => false,
    peerLabel: (id) => id,
    closeTask: () => false,
    setSlot: (slotId, patch) => {{
      setSlotPatch = {{ slotId, patch }};
      observedDuringSetSlot = db.query("SELECT outcome, before_json FROM org_corrections WHERE id = 1").get();
      db.run("UPDATE bot_schedules SET scheduled_at = ? WHERE id = ?", [patch.scheduled_at, slotId]);
      return true;
    }},
    bookSlot: () => null,
    moveTask: () => false,
    reconnect: () => true,
    sendToBot: () => null,
    hubBotId: "hubbot",
  }});
  oc.check(nowMs);
  const after = db.query("SELECT state, outcome, before_json FROM org_corrections WHERE id = 1").get();
  const slotAfter = db.query("SELECT scheduled_at FROM bot_schedules WHERE id = 10").get();
  if (!setSlotPatch || setSlotPatch.slotId !== 10) throw new Error("setSlot was not called");
  if (observedDuringSetSlot.outcome.includes("다시 깨움")) throw new Error("outcome was written before setSlot!");
  if (JSON.parse(observedDuringSetSlot.before_json).woken_again) throw new Error("woken_again was written before setSlot!");
  if (after.state !== "watching" || !after.outcome.includes("다시 깨움")) throw new Error("expected wake outcome after setSlot");
  if (JSON.parse(after.before_json).woken_again !== new Date(nowMs).toISOString()) throw new Error("expected woken_again after setSlot");
  if (!(slotAfter.scheduled_at > oldIso)) throw new Error("expected scheduled_at moved forward");
}}

// 2. Failure path: setSlot returns false -> MUST NOT falsely record "다시 깨움" or woken_again.
{{
  const {{ db, oldIso }} = setup(nowMs);
  const oc = createOrgCorrections({{
    db,
    mayAct: () => true,
    listBots: () => [],
    isHuman: () => false,
    peerLabel: (id) => id,
    closeTask: () => false,
    setSlot: () => false,
    bookSlot: () => null,
    moveTask: () => false,
    reconnect: () => true,
    sendToBot: () => null,
    hubBotId: "hubbot",
  }});
  oc.check(nowMs);
  const after = db.query("SELECT state, outcome, before_json, check_at FROM org_corrections WHERE id = 1").get();
  const slotAfter = db.query("SELECT scheduled_at FROM bot_schedules WHERE id = 10").get();
  if (after.state !== "watching") throw new Error("expected state=watching on setSlot failure");
  if (after.outcome.includes("다시 깨움")) throw new Error("falsely recorded wake outcome on setSlot failure!");
  if (JSON.parse(after.before_json).woken_again) throw new Error("falsely recorded woken_again on setSlot failure!");
  if (slotAfter.scheduled_at !== oldIso) throw new Error("slot should stay unchanged on failure");
  if (!(after.check_at > new Date(nowMs).toISOString())) throw new Error("expected check_at scheduled for retry");
}}

console.log("OK");
"""
        done = subprocess.run([bun, "-e", script], capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(done.returncode, 0, f"stdout={done.stdout}\nstderr={done.stderr}")
        self.assertEqual(done.stdout.strip(), "OK")

    def test_simulated_crash_between_set_slot_and_update_is_idempotent_across_restart(self) -> None:
        bun = shutil.which("bun")
        self.assertIsNotNone(bun, "bun is required to run broker unit assertions")
        module_path = (Path(__file__).resolve().parents[1] / "broker" / "org_corrections.ts").as_posix()
        script = f"""
import {{ Database }} from "bun:sqlite";
import {{ createOrgCorrections, ensureOrgCorrectionsSchema }} from {json.dumps(module_path)};

const nowMs = Date.parse("2027-01-01T18:00:00.000Z");
const nowIso = new Date(nowMs).toISOString();
const oldIso = new Date(nowMs - 30 * 3600_000).toISOString();
const atIso = new Date(nowMs - 3600_000).toISOString();
const spokeIso = new Date(nowMs - 10_000).toISOString();
const dueIso = new Date(nowMs - 60_000).toISOString();

const db = new Database(":memory:");
ensureOrgCorrectionsSchema(db);
db.run("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, status TEXT, assignees_json TEXT, auto_created INTEGER, status_changed_by TEXT)");
db.run("CREATE TABLE bot_schedules (id INTEGER PRIMARY KEY, bot_id TEXT, status TEXT, scheduled_at TEXT, updated_at TEXT, updated_by TEXT, last_wakeup_reply_message_id INTEGER, wakeup_count INTEGER, last_wakeup_skip_reason TEXT)");
db.run("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, from_id TEXT, sent_at TEXT, from_kind TEXT)");
db.run("CREATE TABLE shared_states (bot_id TEXT, updated_at TEXT)");
db.run("CREATE TABLE activity_events (object_key TEXT, actor_id TEXT, created_at TEXT)");
db.run("INSERT INTO tasks VALUES (1, '배치', 'in_progress', '[\\"w1\\"]', 1, NULL)");
db.run("INSERT INTO bot_schedules VALUES (10, 'w1', 'pending', ?, ?, 'hubbot', NULL, 3, 'max_wakeups_reached')", [oldIso, oldIso]);
db.run("INSERT INTO messages (from_id, sent_at, from_kind) VALUES ('w1', ?, 'bot')", [spokeIso]);
db.run("INSERT INTO org_corrections (case_key, act, task_id, slot_id, bot_id, title, before_json, quote, reason, at, state, check_at) VALUES ('task:1', 'reconnect', 1, 10, 'w1', '배치', '{{\\"status\\":\\"in_progress\\"}}', 'q', 'r', ?, 'watching', ?)", [atIso, dueIso]);

function makeDeps(setSlot) {{
  return {{
    db,
    mayAct: () => true,
    listBots: () => [],
    isHuman: () => false,
    peerLabel: (id) => id,
    closeTask: () => false,
    setSlot,
    bookSlot: () => null,
    moveTask: () => false,
    reconnect: () => true,
    sendToBot: () => null,
    hubBotId: "hubbot",
  }};
}}

// 1. Pre-crash run: setSlot commits bot_schedules update, then crashes before org_corrections UPDATE runs.
const ocBeforeCrash = createOrgCorrections(makeDeps((slotId, patch) => {{
  db.run(
    "UPDATE bot_schedules SET status = ?, scheduled_at = ?, wakeup_count = 0, last_wakeup_skip_reason = NULL WHERE id = ?",
    [patch.status, patch.scheduled_at, slotId],
  );
  throw new Error("simulated crash before org_corrections UPDATE");
}}));

let crashed = false;
try {{
  ocBeforeCrash.check(nowMs);
}} catch (err) {{
  crashed = String(err).includes("simulated crash");
}}
if (!crashed) throw new Error("expected simulated crash");

// Confirm crash boundary: bot_schedules already woken, org_corrections not yet updated.
const slotAfterCrash = db.query("SELECT scheduled_at, wakeup_count, last_wakeup_skip_reason FROM bot_schedules WHERE id = 10").get();
const corrAfterCrash = db.query("SELECT state, outcome, before_json FROM org_corrections WHERE id = 1").get();
if (slotAfterCrash.scheduled_at !== nowIso || slotAfterCrash.wakeup_count !== 0 || slotAfterCrash.last_wakeup_skip_reason !== null) {{
  throw new Error("expected bot_schedules already updated before crash");
}}
if (corrAfterCrash.state !== "watching" || corrAfterCrash.outcome !== "" || JSON.parse(corrAfterCrash.before_json).woken_again) {{
  throw new Error("expected org_corrections untouched at crash boundary");
}}

// 2. Restart: new OrgCorrections instance retries check(nowMs + 1000).
let setSlotCalls = 0;
const ocAfterRestart = createOrgCorrections(makeDeps((slotId, patch) => {{
  setSlotCalls += 1;
  db.run(
    "UPDATE bot_schedules SET status = ?, scheduled_at = ?, wakeup_count = 0, last_wakeup_skip_reason = NULL WHERE id = ?",
    [patch.status, patch.scheduled_at, slotId],
  );
  return true;
}}));

ocAfterRestart.check(nowMs + 1000);

const slotCount = db.query("SELECT COUNT(*) AS n FROM bot_schedules").get().n;
const corrCount = db.query("SELECT COUNT(*) AS n FROM org_corrections").get().n;
const slotAfterRetry = db.query("SELECT scheduled_at, wakeup_count, last_wakeup_skip_reason FROM bot_schedules WHERE id = 10").get();
const corrAfterRetry = db.query("SELECT state, outcome, before_json FROM org_corrections WHERE id = 1").get();
const beforeAfterRetry = JSON.parse(corrAfterRetry.before_json);
const expectedWokenIso = new Date(nowMs + 1000).toISOString();

if (setSlotCalls !== 1) throw new Error(`expected 1 setSlot call on restart retry, got ${{setSlotCalls}}`);
if (slotCount !== 1 || corrCount !== 1) throw new Error(`expected no duplicate rows, got slots=${{slotCount}}, corrs=${{corrCount}}`);
if (slotAfterRetry.scheduled_at !== nowIso || slotAfterRetry.wakeup_count !== 0 || slotAfterRetry.last_wakeup_skip_reason !== null) {{
  throw new Error("expected bot_schedules to stay cleanly woken with preserved scheduled_at");
}}
if (corrAfterRetry.state !== "watching" || !corrAfterRetry.outcome.includes("다시 깨움")) {{
  throw new Error(`expected converged wake outcome, got ${{JSON.stringify(corrAfterRetry)}}`);
}}
if (beforeAfterRetry.status !== "in_progress" || beforeAfterRetry.woken_again !== expectedWokenIso) {{
  throw new Error(`expected preserved before_json + woken_again, got ${{corrAfterRetry.before_json}}`);
}}

// 3. Subsequent checks (both normal and forced-due) must NOT re-call setSlot once woken_again is recorded.
ocAfterRestart.check(nowMs + 2000);
db.run("UPDATE org_corrections SET check_at = ? WHERE id = 1", [new Date(nowMs + 1500).toISOString()]);
ocAfterRestart.check(nowMs + 2000);

if (setSlotCalls !== 1) throw new Error(`expected setSlot NOT to be re-called after woken_again, got ${{setSlotCalls}}`);
const corrAfterSecond = db.query("SELECT state, outcome, before_json FROM org_corrections WHERE id = 1").get();
if (corrAfterSecond.state !== "watching" || !corrAfterSecond.outcome.includes("다시 깨움") || JSON.parse(corrAfterSecond.before_json).woken_again !== expectedWokenIso) {{
  throw new Error(`expected stable state on subsequent check, got ${{JSON.stringify(corrAfterSecond)}}`);
}}

console.log("OK");
"""
        done = subprocess.run([bun, "-e", script], capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(done.returncode, 0, f"stdout={done.stdout}\nstderr={done.stderr}")
        self.assertEqual(done.stdout.strip(), "OK")

    def test_atomic_rollback_emits_no_ghost_sse_and_post_commit_restart_preserves_wakeup_count(self) -> None:
        bun = shutil.which("bun")
        self.assertIsNotNone(bun, "bun is required to run broker unit assertions")
        module_path = (Path(__file__).resolve().parents[1] / "broker" / "org_corrections.ts").as_posix()
        script = f"""
import {{ Database }} from "bun:sqlite";
import {{ createOrgCorrections, ensureOrgCorrectionsSchema }} from {json.dumps(module_path)};

const nowMs = Date.parse("2027-01-01T18:00:00.000Z");
const nowIso = new Date(nowMs).toISOString();
const oldIso = new Date(nowMs - 30 * 3600_000).toISOString();
const atIso = new Date(nowMs - 3600_000).toISOString();
const spokeIso = new Date(nowMs - 10_000).toISOString();
const dueIso = new Date(nowMs - 60_000).toISOString();

function setupDb() {{
  const db = new Database(":memory:");
  ensureOrgCorrectionsSchema(db);
  db.run("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, status TEXT, assignees_json TEXT, auto_created INTEGER, status_changed_by TEXT)");
  db.run("CREATE TABLE bot_schedules (id INTEGER PRIMARY KEY, bot_id TEXT, status TEXT, scheduled_at TEXT, updated_at TEXT, updated_by TEXT, last_wakeup_reply_message_id INTEGER, wakeup_count INTEGER, last_wakeup_at TEXT, last_wakeup_skip_reason TEXT)");
  db.run("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, from_id TEXT, sent_at TEXT, from_kind TEXT)");
  db.run("CREATE TABLE shared_states (bot_id TEXT, updated_at TEXT)");
  db.run("CREATE TABLE activity_events (object_key TEXT, actor_id TEXT, created_at TEXT)");
  db.run("INSERT INTO tasks VALUES (1, '배치', 'in_progress', '[\\"w1\\"]', 1, NULL)");
  db.run("INSERT INTO bot_schedules VALUES (10, 'w1', 'pending', ?, ?, 'hubbot', NULL, 3, ?, 'max_wakeups_reached')", [oldIso, oldIso, oldIso]);
  db.run("INSERT INTO messages (from_id, sent_at, from_kind) VALUES ('w1', ?, 'bot')", [spokeIso]);
  db.run("INSERT INTO org_corrections (case_key, act, task_id, slot_id, bot_id, title, before_json, quote, reason, at, state, check_at) VALUES ('task:1', 'reconnect', 1, 10, 'w1', '배치', '{{\\"status\\":\\"in_progress\\"}}', 'q', 'r', ?, 'watching', ?)", [atIso, dueIso]);
  return db;
}}

function makeTransactionalDeps(db, counters) {{
  return {{
    db,
    mayAct: () => true,
    listBots: () => [],
    isHuman: () => false,
    peerLabel: (id) => id,
    closeTask: () => false,
    setSlot: (slotId, patch, onBeforeCommit) => {{
      counters.setSlotCalls += 1;
      try {{
        db.transaction(() => {{
          db.run(
            "UPDATE bot_schedules SET status = ?, scheduled_at = ?, wakeup_count = 0, last_wakeup_at = NULL, last_wakeup_skip_reason = NULL WHERE id = ?",
            [patch.status, patch.scheduled_at, slotId],
          );
          if (onBeforeCommit) onBeforeCommit();
        }})();
        counters.sseEmits += 1;
        return true;
      }} catch {{
        return false;
      }}
    }},
    bookSlot: () => null,
    moveTask: () => false,
    reconnect: () => true,
    sendToBot: () => null,
    hubBotId: "hubbot",
  }};
}}

// Case A: failure during org_corrections update inside the combined transaction rolls back bot_schedules AND emits 0 SSE.
{{
  const db = setupDb();
  db.run(`
    CREATE TEMP TRIGGER abort_wake_outcome
    BEFORE UPDATE OF outcome ON org_corrections
    WHEN NEW.outcome LIKE '%다시 깨움%'
    BEGIN
      SELECT RAISE(ABORT, 'simulated org_corrections failure');
    END
  `);
  const counters = {{ setSlotCalls: 0, sseEmits: 0 }};
  const oc = createOrgCorrections(makeTransactionalDeps(db, counters));
  oc.check(nowMs);

  const slot = db.query("SELECT scheduled_at, wakeup_count, last_wakeup_skip_reason FROM bot_schedules WHERE id = 10").get();
  const corr = db.query("SELECT state, outcome, before_json FROM org_corrections WHERE id = 1").get();

  if (counters.setSlotCalls !== 1) throw new Error(`expected 1 setSlot attempt, got ${{counters.setSlotCalls}}`);
  if (counters.sseEmits !== 0) throw new Error(`expected 0 ghost SSE emits on rollback, got ${{counters.sseEmits}}`);
  if (slot.scheduled_at !== oldIso || slot.wakeup_count !== 3 || slot.last_wakeup_skip_reason !== "max_wakeups_reached") {{
    throw new Error(`expected bot_schedules rolled back completely, got ${{JSON.stringify(slot)}}`);
  }}
  if (corr.state !== "watching" || corr.outcome.includes("다시 깨움") || !corr.outcome.includes("깨우지 못함")) {{
    throw new Error(`expected retry outcome without false wake claim, got ${{JSON.stringify(corr)}}`);
  }}
  if (JSON.parse(corr.before_json).woken_again) {{
    throw new Error(`expected no woken_again on rollback, got ${{corr.before_json}}`);
  }}
}}

// Case B: atomic commit + first wakeup increments wakeup_count (0 -> 1) + restart before bot reply -> 0 re-arms, 0 SSE, wakeup_count stays 1.
{{
  const db = setupDb();
  const beforeRestart = {{ setSlotCalls: 0, sseEmits: 0 }};
  const oc1 = createOrgCorrections(makeTransactionalDeps(db, beforeRestart));
  oc1.check(nowMs);

  if (beforeRestart.setSlotCalls !== 1 || beforeRestart.sseEmits !== 1) {{
    throw new Error(`expected 1 atomic commit + 1 post-commit SSE, got ${{JSON.stringify(beforeRestart)}}`);
  }}
  const slotCommitted = db.query("SELECT scheduled_at, wakeup_count, last_wakeup_skip_reason FROM bot_schedules WHERE id = 10").get();
  const corrCommitted = db.query("SELECT state, outcome, before_json FROM org_corrections WHERE id = 1").get();
  if (slotCommitted.scheduled_at !== nowIso || slotCommitted.wakeup_count !== 0 || slotCommitted.last_wakeup_skip_reason !== null) {{
    throw new Error(`expected re-armed slot after commit, got ${{JSON.stringify(slotCommitted)}}`);
  }}
  if (corrCommitted.state !== "watching" || !corrCommitted.outcome.includes("다시 깨움") || JSON.parse(corrCommitted.before_json).woken_again !== nowIso) {{
    throw new Error(`expected woken_again committed atomically, got ${{JSON.stringify(corrCommitted)}}`);
  }}

  // Scheduler fires first wakeup before bot replies: wakeup_count increments 0 -> 1.
  const firstWakeupIso = new Date(nowMs + 500).toISOString();
  db.run("UPDATE bot_schedules SET wakeup_count = 1, last_wakeup_at = ? WHERE id = 10", [firstWakeupIso]);

  // Restart with a fresh OrgCorrections instance and run check() (including forced-due check_at).
  const afterRestart = {{ setSlotCalls: 0, sseEmits: 0 }};
  const oc2 = createOrgCorrections(makeTransactionalDeps(db, afterRestart));
  oc2.check(nowMs + 1000);
  db.run("UPDATE org_corrections SET check_at = ? WHERE id = 1", [new Date(nowMs + 1500).toISOString()]);
  oc2.check(nowMs + 2000);

  const slotAfterRestart = db.query("SELECT scheduled_at, wakeup_count, last_wakeup_at FROM bot_schedules WHERE id = 10").get();
  const corrAfterRestart = db.query("SELECT state, outcome, before_json FROM org_corrections WHERE id = 1").get();

  if (afterRestart.setSlotCalls !== 0) throw new Error(`expected 0 re-arms after restart, got ${{afterRestart.setSlotCalls}}`);
  if (afterRestart.sseEmits !== 0) throw new Error(`expected 0 SSE re-emits after restart, got ${{afterRestart.sseEmits}}`);
  if (slotAfterRestart.wakeup_count !== 1 || slotAfterRestart.scheduled_at !== nowIso || slotAfterRestart.last_wakeup_at !== firstWakeupIso) {{
    throw new Error(`expected wakeup_count=1 preserved across restart, got ${{JSON.stringify(slotAfterRestart)}}`);
  }}
  if (corrAfterRestart.state !== "watching" || !corrAfterRestart.outcome.includes("다시 깨움") || JSON.parse(corrAfterRestart.before_json).woken_again !== nowIso) {{
    throw new Error(`expected org_corrections preserved across restart, got ${{JSON.stringify(corrAfterRestart)}}`);
  }}
}}

console.log("OK");
"""
        done = subprocess.run([bun, "-e", script], capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(done.returncode, 0, f"stdout={done.stdout}\nstderr={done.stderr}")
        self.assertEqual(done.stdout.strip(), "OK")

