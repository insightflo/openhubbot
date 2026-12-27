"""Checks and deadlines that a bot reports end up on the schedule.

A real broker talks to a mock HubBot engine whose answers the test sets.
Bot names here are arbitrary: the look must work on any hub.
"""

from __future__ import annotations

import json
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from zoneinfo import ZoneInfo

from tests.test_hubbot_ops import HubBotOpsTestCase, _wait_for

ZONE = ZoneInfo("Asia/Tokyo")


def local(**delta: int) -> str:
    """A wall-clock time in the hub user's zone, as the model answers it."""
    return (datetime.now(ZONE) + timedelta(**delta)).strftime("%Y-%m-%d %H:%M")


def utc(local_time: str) -> str:
    stamp = datetime.strptime(local_time, "%Y-%m-%d %H:%M").replace(tzinfo=ZONE).astimezone(timezone.utc)
    return stamp.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class EngineMock:
    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []
        self.answer: Callable[[dict[str, Any]], list[dict[str, Any]] | None] = lambda _bot: []
        self.verdict = "working"
        self.status_asked: list[int] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def reply(self, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                self.reply({"ok": True, "cards": [], "pending": 0, "active": []})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/internal/schedule-followups":
                    items = outer.answer(body["bot"])
                    outer.asked.append(body["bot"])
                    self.reply({"ok": items is not None, "items": items or []})
                elif self.path == "/internal/task-status-check":
                    outer.status_asked.extend(task["task_id"] for task in body["tasks"])
                    self.reply({"ok": True, "results": [
                        {"task_id": task["task_id"], "verdict": outer.verdict, "reason": "보고에 근거가 있음", "ask": None}
                        for task in body["tasks"]]})
                else:
                    self.reply({"ok": True, "digested": True})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class ScheduleFollowupTests(HubBotOpsTestCase):
    def setUp(self) -> None:
        self.engine = EngineMock()
        self.addCleanup(self.engine.close)
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.engine.base_url,
            "PEERS_SCHEDULE_FOLLOWUP_INTERVAL_MS": "50",
            "PEERS_SCHEDULE_FOLLOWUP_SETTLE_MS": "0",
            "PEERS_TASK_STATUS_CHECK_INTERVAL_MS": "50",
            "PEERS_TASK_STATUS_CHECK_SETTLE_MS": "0",
        }
        super().setUp()
        self.human = self.create_peer("Owner", role="human")
        self.worker = self.create_peer("Worker")
        self.connect_brain()

    # -- helpers -----------------------------------------------------------

    def connect_brain(self) -> None:
        status, payload = self.put_config({
            "provider": "openai-compat", "base_url": f"{self.engine.base_url}/v1", "model": "mock", "api_key": "sk-test",
            "user_timezone": "Asia/Tokyo",
        })
        self.assertEqual(status, 200, payload)

    def new_task(self, title: str = "성능 평가") -> int:
        return int(self.create_task(title, [self.worker], status="in_progress", open_room=False)["id"])

    def record(self, next_action: str, summary: str = "평가 실행 중", topic: str = "평가 현황") -> None:
        code, payload = self.request("POST", "/api/shared-states", {
            "topic": topic, "bot_id": self.worker, "status": "in_progress", "summary": summary,
            "next_action": next_action})
        self.assertEqual(code, 201, payload)

    def look(self, items: Callable[[dict[str, Any]], list[dict[str, Any]] | None], next_action: str, **extra: Any) -> dict[str, Any]:
        """The bot writes to the ledger, HubBot answers, and the answer is applied."""
        seen = len(self.engine.asked)
        self.engine.answer = items
        self.record(next_action, **extra)
        _wait_for(lambda: len(self.engine.asked) > seen, description="a look")
        self.settle()
        return self.engine.asked[seen]

    def item(self, bot: dict[str, Any], quote: str, at: str, action: str = "add", **extra: Any) -> dict[str, Any]:
        return {"action": action, "kind": "check", "ref": bot["ledger"][-1]["ref"], "quote": quote, "at": at,
                "title": "진행 점검", "why": "결과를 확인하기 위함", "task_id": None, "slot_id": None, **extra}

    def slots(self, bot: str | None = None) -> list[dict[str, Any]]:
        status, payload = self.request("GET", "/api/schedules?status=all&limit=200")
        self.assertEqual(status, 200)
        rows = [row for row in payload["schedules"] if row["bot_id"] == (bot or self.worker)]
        return sorted(rows, key=lambda row: row["scheduled_at"])

    def briefing(self) -> list[tuple[Any, ...]]:
        return self.sqlite_all("SELECT title, summary FROM hubbot_briefing_items ORDER BY id")

    def settle(self, seconds: float = 0.3) -> None:
        time.sleep(seconds)

    # -- registering -------------------------------------------------------

    def test_a_check_and_a_deadline_left_in_the_ledger_get_slots(self) -> None:
        """The case that started this: both dates stood in `next_action`, and nobody put them on the schedule."""
        task_id = self.new_task()
        check, due = local(hours=15), local(days=11)
        bot = self.look(lambda b: [
            self.item(b, f"{check} 진행 점검", check, task_id=task_id),
            self.item(b, f"마감 {due}", due, kind="deadline", title="평가 제출 마감", task_id=task_id),
        ], f"{check} 진행 점검 후 결과 보고. 마감 {due}.")
        self.assertEqual(bot["tasks"][0]["task_id"], task_id)
        self.assertEqual(bot["open_slots"], [])

        first, ahead, deadline = self.slots()
        self.assertEqual([row["task_id"] for row in (first, ahead, deadline)], [task_id] * 3)
        self.assertEqual((first["scheduled_at"], first["status"]), (utc(check), "pending"), "local time became UTC")
        self.assertEqual(deadline["scheduled_at"], utc(due))
        self.assertEqual(deadline["title"], "평가 제출 마감")
        self.assertIn("결과를 보고", deadline["details"])
        self.assertIn("하루 전", ahead["title"])
        self.assertEqual(
            datetime.fromisoformat(deadline["scheduled_at"][:-1]) - datetime.fromisoformat(ahead["scheduled_at"][:-1]),
            timedelta(days=1))
        self.assertEqual(self.briefing(), [], "nobody is asked")
        self.assertEqual(self.sqlite_all("SELECT id FROM messages WHERE from_id = 'hubbot'"), [], "and nobody is told")

    def test_a_report_sent_to_hubbot_counts_too(self) -> None:
        when = local(hours=20)
        self.engine.answer = lambda b: [{
            "action": "add", "kind": "check", "ref": b["reports"][-1]["ref"], "quote": f"다음 점검 {when}", "at": when,
            "title": "다음 점검", "why": "", "task_id": None, "slot_id": None}]
        status, payload = self.request("POST", "/api/messages", {
            "from_id": self.worker, "to_id": "hubbot", "proactive": True, "text": f"1단계 완료. 다음 점검 {when}"})
        self.assertEqual(status, 201, payload)
        slot = _wait_for(lambda: self.slots(), description="a slot")[0]
        self.assertEqual(slot["scheduled_at"], utc(when))
        task = self.sqlite_one("SELECT title, auto_created FROM tasks WHERE id = ?", (slot["task_id"],))
        self.assertEqual(task, ("다음 점검", 1), "a slot never stands without a task")

    def test_a_day_without_an_hour_gets_a_plain_hour_and_says_so(self) -> None:
        day = local(days=5)[:10]
        self.look(lambda b: [self.item(b, f"{day} 재측정", day)], f"{day} 재측정")
        slot = self.slots()[0]
        self.assertEqual(slot["scheduled_at"], utc(f"{day} 10:00"))
        self.assertIn("보고에 시각이 없어 10:00", slot["details"])

    def test_an_answer_with_its_own_offset_is_converted(self) -> None:
        when = local(hours=30)
        stamp = utc(when)
        bot = self.look(lambda b: [self.item(b, f"{stamp} 점검", stamp)], f"{stamp} 점검")
        self.assertEqual(bot["time_zone"], "Asia/Tokyo (UTC+09:00)")
        self.assertEqual(self.slots()[0]["scheduled_at"], stamp)

    def test_a_backlog_is_read_in_full(self) -> None:
        """More ledger rows than one look holds, all written while HubBot had no brain."""
        self.assertEqual(self.put_config({"provider": "none"})[0], 200)
        for number in range(15):
            self.record(f"{number}번 기록", topic=f"주제 {number}")
        self.connect_brain()
        seen = lambda: [row["next_action"] for bot in self.engine.asked for row in bot["ledger"]]
        _wait_for(lambda: len(seen()) >= 15, description="the whole backlog")
        self.assertEqual(seen(), [f"{number}번 기록" for number in range(15)])
        self.assertLessEqual(max(len(bot["ledger"]) for bot in self.engine.asked), 3, "a small read each time")

    def test_a_look_without_an_answer_reads_less_next_time(self) -> None:
        self.assertEqual(self.put_config({"provider": "none"})[0], 200)
        for number in range(5):
            self.record(f"{number}번 기록", topic=f"주제 {number}")
        self.engine.answer = lambda _b: None
        self.connect_brain()
        _wait_for(lambda: len(self.engine.asked) == 1, description="a look")
        self.settle(0.2)
        self.engine.answer = lambda _b: []
        self.sqlite_exec("UPDATE schedule_followup_cursors SET next_at = ''")
        _wait_for(lambda: len(self.engine.asked) >= 4, description="the rest")
        self.assertEqual([len(bot["ledger"]) for bot in self.engine.asked], [3, 1, 3, 1])

    def test_answers_without_backing_change_nothing(self) -> None:
        when, past = local(hours=5), local(hours=-5)
        self.look(lambda b: [
            self.item(b, "보고에 없는 말", when),
            self.item(b, f"{when} 점검", when, ref="ledger-9999"),
            self.item(b, f"{past} 완료", past),
            self.item(b, f"{when} 점검", "언젠가"),
            self.item(b, f"{when} 점검", when, title=""),
            self.item(b, f"{when} 점검", when, action="delete"),
        ], f"{past} 완료, {when} 점검")
        self.assertEqual(self.slots(), [])

    # -- no duplicates -----------------------------------------------------

    def test_a_repeated_report_adds_nothing(self) -> None:
        task_id = self.new_task()
        when = local(hours=9)
        again = lambda b: [self.item(b, f"{when} 점검", when, task_id=task_id, title=f"점검 {len(self.engine.asked)}")]
        self.look(again, f"{when} 점검")
        bot = self.look(again, f"{when} 점검", summary="실행 40%")
        self.assertEqual(len(bot["open_slots"]), 1, "HubBot sees what stands")
        self.assertEqual(len(self.slots()), 1)

        # Deleted by a person: it stays away.
        self.request("DELETE", f"/api/schedules/{self.slots()[0]['id']}")
        self.look(again, f"{when} 점검", summary="실행 50%")
        self.assertEqual(self.slots(), [])

    def test_one_look_per_report(self) -> None:
        self.look(lambda _b: [], "결과가 나오면 보고")
        self.settle(0.5)
        self.assertEqual(len(self.engine.asked), 1)

    def test_a_slot_hubbot_registered_itself_is_enough(self) -> None:
        task_id = self.new_task()
        when = local(hours=9)
        body = {"bot_id": self.worker, "theme": "평가", "title": "평가 실행 점검", "why": "시험",
                "scheduled_at": utc(when), "task_id": task_id, "created_by": "hubbot"}
        self.assertEqual(self.request("POST", "/api/schedules", body)[0], 201)
        self.look(lambda b: [self.item(b, f"{when} 점검", when, task_id=task_id)], f"{when} 점검")
        self.assertEqual([row["title"] for row in self.slots()], ["평가 실행 점검"])

    def test_hubbot_registering_later_updates_the_same_slot(self) -> None:
        task_id = self.new_task()
        when = local(hours=9)
        self.look(lambda b: [self.item(b, f"{when} 점검", when, task_id=task_id)], f"{when} 점검")
        body = {"bot_id": self.worker, "theme": "평가", "title": "다르게 쓴 제목", "why": "시험",
                "scheduled_at": utc(when), "task_id": task_id, "created_by": "hubbot"}
        self.assertEqual(self.request("POST", "/api/schedules", body)[0], 200)
        self.assertEqual([row["title"] for row in self.slots()], ["다르게 쓴 제목"])
        # A person may still put a second thing there.
        self.assertEqual(self.request("POST", "/api/schedules", {**body, "title": "사람이 더한 일", "created_by": "human"})[0], 201)

    def test_the_same_title_in_another_task_is_another_step(self) -> None:
        first, second = self.new_task("가 측정"), self.new_task("나 측정")
        when = local(hours=9)
        self.look(lambda b: [self.item(b, f"{when} 점검", when, task_id=first, title="점검")], f"{when} 점검")
        body = {"bot_id": self.worker, "theme": "평가", "title": "점검", "why": "시험",
                "scheduled_at": utc(when), "task_id": second, "created_by": "hubbot"}
        self.assertEqual(self.request("POST", "/api/schedules", body)[0], 201)
        self.assertEqual(sorted(row["task_id"] for row in self.slots()), [first, second])
        third = self.new_task("다 측정")
        self.look(lambda b: [self.item(b, f"{when} 점검", when, task_id=third, title="점검")], f"{when} 점검", summary="셋째도 같은 시각")
        self.assertEqual(sorted(row["task_id"] for row in self.slots()), [first, second, third])

    def test_two_deadlines_at_one_moment_both_stand(self) -> None:
        when = local(days=9)
        first, second = self.new_task("가 대회"), self.new_task("나 대회")
        self.look(lambda b: [
            self.item(b, f"가·나 대회 마감 {when}", when, kind="deadline", title="가 대회 마감", task_id=first),
            self.item(b, f"가·나 대회 마감 {when}", when, kind="deadline", title="나 대회 마감", task_id=second),
        ], f"가·나 대회 마감 {when}")
        self.assertEqual([row["title"] for row in self.slots() if row["scheduled_at"] == utc(when)], ["가 대회 마감", "나 대회 마감"])

    # -- asking ------------------------------------------------------------

    def test_what_needs_a_decision_waits_for_the_briefing(self) -> None:
        when = local(days=3)
        ask = lambda b: [self.item(b, f"{when} 착수", when, action="ask", title="본 구현 착수", why="대표님 승인이 먼저 필요합니다.")]
        self.look(ask, f"승인되면 {when} 착수")
        self.look(ask, f"승인되면 {when} 착수", summary="승인 대기 중")
        self.assertEqual(self.slots(), [])
        items = self.briefing()
        self.assertEqual(len(items), 1, "asked once")
        self.assertIn("본 구현 착수", items[0][0])
        self.assertIn("한 번 여쭙니다", items[0][1])

    def test_a_waiting_question_goes_first_and_is_taken_back_once_settled(self) -> None:
        soon, late, task_id, earlier = local(days=3), local(days=9), self.new_task(), self.new_task("선발 통지 확인")
        self.assertEqual(self.request("PATCH", f"/api/tasks/{task_id}", {"due_at": utc(soon)})[0], 200)
        self.look(lambda b: [
            self.item(b, f"{late} 신청", late, action="ask", title="행사 신청", task_id=earlier),
            self.item(b, f"{soon} 착수", soon, action="ask", title="본 구현 착수", task_id=task_id),
        ], f"{late} 신청, {soon} 착수")
        rows = self.sqlite_all("SELECT title, priority FROM hubbot_briefing_items ORDER BY expires_at")
        self.assertEqual([(title.split(": ")[1], priority) for title, priority in rows], [("본 구현 착수", 10), ("행사 신청", 10)])
        # An earlier step is over: its question still stands. The asked work itself is closed: its question goes.
        self.assertEqual(self.request("PATCH", f"/api/tasks/{earlier}", {"status": "done"})[0], 200)
        self.assertEqual(self.request("PATCH", f"/api/tasks/{task_id}", {"status": "done"})[0], 200)
        _wait_for(lambda: len(self.briefing()) == 1, description="the settled question to go")
        self.assertIn("행사 신청", self.briefing()[0][0])
        # Somebody puts the other step on the schedule.
        status, _ = self.request("POST", "/api/schedules", {
            "bot_id": self.worker, "theme": "행사", "title": "행사 신청", "why": "신청하기로 함",
            "scheduled_at": utc(late), "created_by": "human"})
        self.assertEqual(status, 201)
        _wait_for(lambda: not self.briefing(), description="the other question to go")

    def test_a_flood_of_dates_is_not_registered_blindly(self) -> None:
        times = [local(days=2, hours=hour) for hour in range(16)]
        for start in (0, 8):
            batch = times[start:start + 8]
            self.look(lambda b: [self.item(b, when, when, title=f"점검 {when}") for when in batch], ", ".join(batch))
        self.assertEqual(len(self.slots()), 10)
        self.assertEqual(len(self.briefing()), 6)

    # -- moving and ending -------------------------------------------------

    def test_a_new_time_moves_the_slot_and_its_check_ahead(self) -> None:
        task_id = self.new_task()
        old, new = local(days=6), local(days=8)
        self.look(lambda b: [self.item(b, f"마감 {old}", old, kind="deadline", task_id=task_id)], f"마감 {old}")
        slot_id = self.slots()[1]["id"]
        self.sqlite_exec("UPDATE bot_schedules SET wakeup_count = 2 WHERE id = ?", (slot_id,))
        self.look(lambda b: [self.item(b, f"마감이 {new}로 연장", new, action="move", slot_id=slot_id)], f"마감이 {new}로 연장")
        ahead, slot = self.slots()
        self.assertEqual((slot["id"], slot["scheduled_at"], slot["wakeup_count"]), (slot_id, utc(new), 0))
        self.assertEqual(ahead["scheduled_at"], (datetime.fromisoformat(utc(new)[:-1]) - timedelta(days=1)).isoformat() + ".000Z")

        # An old note that still names the first date does not bring it back.
        self.look(lambda b: [self.item(b, f"마감 {old}", old, kind="deadline", task_id=task_id)], f"마감 {old}", summary="옛 메모")
        self.assertEqual(len(self.slots()), 2)

    def test_a_deadline_pulled_into_the_next_day_drops_the_check_ahead(self) -> None:
        task_id = self.new_task()
        old, new = local(days=6), local(hours=20)
        self.look(lambda b: [self.item(b, f"마감 {old}", old, kind="deadline", task_id=task_id)], f"마감 {old}")
        slot_id = self.slots()[1]["id"]
        self.look(lambda b: [self.item(b, f"마감 {new}로 당겨짐", new, action="move", slot_id=slot_id)], f"마감 {new}로 당겨짐")
        slot, ahead = self.slots()
        self.assertEqual((slot["id"], slot["scheduled_at"], slot["status"]), (slot_id, utc(new), "pending"))
        self.assertEqual(ahead["status"], "done")

    def test_going_back_to_an_earlier_time_is_asked(self) -> None:
        task_id = self.new_task()
        old, new = local(days=6), local(days=8)
        self.look(lambda b: [self.item(b, f"{old} 점검", old, task_id=task_id)], f"{old} 점검")
        slot_id = self.slots()[0]["id"]
        for when in (new, old, old):
            self.look(lambda b: [self.item(b, f"{when} 점검", when, action="move", slot_id=slot_id)], f"{when} 점검",
                      summary=f"보고 {len(self.engine.asked)}")
        self.assertEqual(self.slots()[0]["scheduled_at"], utc(new))
        self.assertEqual(len(self.briefing()), 1)

    def test_two_slots_may_move_to_one_moment(self) -> None:
        tasks = [self.new_task("가 측정"), self.new_task("나 측정")]
        times, new = [local(days=2), local(days=3)], local(days=5)
        self.look(lambda b: [self.item(b, when, when, task_id=task, title=f"{task} 점검") for when, task in zip(times, tasks)], " ".join(times))
        ids = [row["id"] for row in self.slots()]
        self.look(lambda b: [self.item(b, f"둘 다 {new}", new, action="move", slot_id=slot_id) for slot_id in ids], f"둘 다 {new}")
        self.assertEqual([row["scheduled_at"] for row in self.slots()], [utc(new)] * 2)

    def test_a_time_set_by_a_person_is_never_moved(self) -> None:
        task_id = self.new_task()
        first, theirs, reported = local(days=2), local(days=3), local(days=4)
        self.look(lambda b: [self.item(b, f"{first} 점검", first, task_id=task_id)], f"{first} 점검")
        slot_id = self.slots()[0]["id"]
        status, _ = self.request("PATCH", f"/api/schedules/{slot_id}", {"scheduled_at": utc(theirs), "updated_by": "human"})
        self.assertEqual(status, 200)
        move = lambda b: [self.item(b, f"{reported} 점검", reported, action="move", slot_id=slot_id)]
        self.look(move, f"{reported} 점검")
        self.look(move, f"{reported} 점검", summary="다시 보고")
        self.assertEqual(self.slots()[0]["scheduled_at"], utc(theirs))
        self.assertEqual(len(self.briefing()), 1)

    def test_work_that_ends_early_closes_its_slots_and_the_task_is_looked_at(self) -> None:
        task_id = self.new_task()
        due = local(days=6)
        self.look(lambda b: [self.item(b, f"마감 {due}", due, kind="deadline", task_id=task_id)], f"마감 {due}")
        slot_id = self.slots()[1]["id"]
        self.engine.verdict = "finished"
        self.look(lambda b: [self.item(b, "제출을 마침", "", action="over", slot_id=slot_id)], "제출을 마침")
        self.assertEqual([row["status"] for row in self.slots()], ["done", "done"])
        _wait_for(lambda: task_id in self.engine.status_asked, description="the task status check")
        _wait_for(lambda: self.sqlite_one("SELECT status FROM tasks WHERE id = ?", (task_id,)) == ("review",), description="review")

    def test_only_slots_made_here_are_closed(self) -> None:
        task_id = self.new_task()
        when = local(hours=9)
        status, payload = self.request("POST", "/api/schedules", {
            "bot_id": self.worker, "theme": "평가", "title": "사람이 정한 점검", "why": "시험",
            "scheduled_at": utc(when), "task_id": task_id, "created_by": "human"})
        self.assertEqual(status, 201)
        slot_id = payload["schedule"]["id"]
        self.look(lambda b: [self.item(b, "모두 마침", "", action="over", slot_id=slot_id)], "모두 마침")
        self.assertEqual(self.slots()[0]["status"], "pending")

    # -- when no answer comes ----------------------------------------------

    def test_a_far_decision_is_planned_and_not_asked_today(self) -> None:
        near, far = local(days=5), local(days=60)
        asks = lambda b: [
            self.item(b, f"{near} 갱신 결정", near, action="ask", kind="deadline", title="갱신 결정"),
            self.item(b, f"{far} 해지 결정", far, action="ask", kind="deadline", title="해지 결정"),
        ]
        self.look(asks, f"{near} 갱신 결정, {far} 해지 결정")
        bot = self.look(asks, f"{near} 갱신 결정, {far} 해지 결정", summary="다시 보고")
        self.assertEqual([title for title, _ in self.briefing()], ["일정에 올릴지 확인: 갱신 결정"])
        slot, = self.slots()
        self.assertEqual(slot["title"], "대표님께 여쭙기: 해지 결정")
        self.assertEqual(datetime.fromisoformat(utc(far)[:-1]) - datetime.fromisoformat(slot["scheduled_at"][:-1]), timedelta(days=7))
        self.assertEqual({row["title"]: row["at"] for row in bot["asked"]}, {"갱신 결정": near, "해지 결정": far})

    def test_a_step_that_was_asked_about_is_added_once_decided(self) -> None:
        due = local(days=5)
        item = lambda action: lambda b: [self.item(b, f"{due} 참가", due, action=action, title="대회 참가")]
        self.look(item("ask"), f"{due} 참가")
        self.look(item("add"), f"{due} 참가", summary="참가하기로 정함")
        self.look(item("ask"), f"{due} 참가", summary="다시 보고")
        self.assertEqual([row["title"] for row in self.slots()], ["대회 참가"])
        _wait_for(lambda: not self.briefing(), description="the decided question to go")

    def test_a_label_is_not_put_twice(self) -> None:
        far, due = local(days=60), local(days=9)
        self.look(lambda b: [
            self.item(b, f"{far} 해제", far, action="ask", title="대표님께 여쭙기: 일시정지 해제"),
            self.item(b, f"{due} 제출", due, kind="deadline", title="마감: 대회 제출"),
        ], f"{far} 해제, {due} 제출")
        self.assertEqual({row["title"] for row in self.slots()},
                         {"대표님께 여쭙기: 일시정지 해제", "마감: 대회 제출", "마감 하루 전 점검: 대회 제출"})

    def test_a_deadline_that_stood_before_gets_its_check(self) -> None:
        task_id = self.new_task()
        due = local(days=9)
        status, payload = self.request("POST", "/api/schedules", {
            "bot_id": self.worker, "theme": "평가", "title": "평가 마감", "why": "시험",
            "scheduled_at": utc(due), "task_id": task_id, "created_by": "human"})
        self.assertEqual(status, 201)
        slot_id = payload["schedule"]["id"]
        ahead = lambda _b: [{"action": "ahead", "slot_id": slot_id}]
        self.look(ahead, "준비 중")
        self.look(ahead, "준비 중", summary="다시 보고")
        check, deadline = self.slots()
        self.assertEqual((check["title"], check["task_id"]), ("마감 하루 전 점검: 평가 마감", task_id))
        self.assertEqual((deadline["id"], deadline["scheduled_at"], deadline["updated_by"]), (slot_id, utc(due), "human"))
        # Deleted by a person: it stays away.
        self.request("DELETE", f"/api/schedules/{check['id']}")
        self.look(ahead, "준비 중", summary="또 보고")
        self.assertEqual([row["id"] for row in self.slots()], [slot_id])

    def test_a_removed_check_is_not_brought_back(self) -> None:
        task_id = self.new_task()
        due = local(days=9)
        self.look(lambda b: [self.item(b, f"마감 {due}", due, kind="deadline", title="평가 마감", task_id=task_id)], f"마감 {due}")
        check, deadline = self.slots()
        self.request("DELETE", f"/api/schedules/{check['id']}")
        self.look(lambda _b: [{"action": "ahead", "slot_id": deadline["id"]}], "준비 중")
        self.assertEqual([row["id"] for row in self.slots()], [deadline["id"]])

    def test_a_deadline_moved_while_hubbot_reads_gets_no_check(self) -> None:
        due, moved = local(days=9), local(days=12)
        status, payload = self.request("POST", "/api/schedules", {
            "bot_id": self.worker, "theme": "평가", "title": "평가 마감", "why": "시험",
            "scheduled_at": utc(due), "task_id": self.new_task(), "created_by": "human"})
        self.assertEqual(status, 201)
        slot_id = payload["schedule"]["id"]

        def answer(_b: dict[str, Any]) -> list[dict[str, Any]]:
            self.request("PATCH", f"/api/schedules/{slot_id}", {"scheduled_at": utc(moved), "updated_by": "human"})
            return [{"action": "ahead", "slot_id": slot_id}]
        self.look(answer, "준비 중")
        self.assertEqual([(row["id"], row["scheduled_at"]) for row in self.slots()], [(slot_id, utc(moved))])

    def test_what_another_bot_asked_is_shown(self) -> None:
        due = local(days=5)
        self.look(lambda b: [self.item(b, f"{due} 만료", due, action="ask", title="혜택 만료")], f"{due} 만료")
        self.worker = self.create_peer("Second worker")
        bot = self.look(lambda _b: [], f"{due} 혜택 종료")
        self.assertEqual([(row["title"], row["at"], row["bot"]) for row in bot["asked"]], [("혜택 만료", due, "Worker")])

    def test_no_answer_is_tried_again_and_nothing_is_lost(self) -> None:
        when = local(hours=9)
        self.look(lambda _b: None, f"{when} 점검")
        for _ in range(4):  # the provider stays over its limit for a while
            seen = len(self.engine.asked)
            self.sqlite_exec("UPDATE schedule_followup_cursors SET next_at = ''")
            _wait_for(lambda: len(self.engine.asked) > seen, description="another try")
            self.settle(0.1)
        self.assertEqual(self.slots(), [])
        self.engine.answer = lambda b: [self.item(b, f"{when} 점검", when)]
        self.sqlite_exec("UPDATE schedule_followup_cursors SET next_at = ''")
        _wait_for(lambda: self.slots(), description="a slot")

    def test_a_hub_without_a_brain_stays_quiet(self) -> None:
        self.assertEqual(self.put_config({"provider": "none"})[0], 200)
        self.record(f"{local(hours=9)} 점검")
        self.settle(0.5)
        self.assertEqual((self.engine.asked, self.slots()), ([], []))


if __name__ == "__main__":
    unittest.main()
