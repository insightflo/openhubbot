"""A task's status follows the work, not only its schedules.

A real broker talks to a mock HubBot engine whose judgements the test sets.
Bot names here are arbitrary: the check must work on any hub.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from tests.test_hubbot_ops import HubBotOpsTestCase, _wait_for
from tests.test_hubbot_rust_proxy import MockLLMServer, _openai_text


def soon(minutes: int = 30) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class EngineMock:
    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []
        self.reports: list[str] = []
        self.judge: Callable[[dict[str, Any]], dict[str, Any] | None] = lambda _task: None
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
                if self.path == "/internal/bot-report":
                    outer.reports.append(body["text"])
                if self.path != "/internal/task-status-check":
                    self.reply({"ok": True, "digested": True})
                    return
                outer.asked.extend(body["tasks"])
                results = [{"task_id": t["task_id"], **answer} for t in body["tasks"] if (answer := outer.judge(t))]
                self.reply({"ok": bool(results), "results": results})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def verdict(name: str, reason: str = "보고에 근거가 있음", ask: dict[str, str] | None = None, **extra: Any) -> dict[str, Any]:
    return {"verdict": name, "reason": reason, "ask": ask, **extra}


class TaskStatusCheckCase(HubBotOpsTestCase):
    extra_env: dict[str, str] = {}

    def setUp(self) -> None:
        self.engine = EngineMock()
        self.addCleanup(self.engine.close)
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.engine.base_url,
            "PEERS_TASK_STATUS_CHECK_INTERVAL_MS": "50",
            "PEERS_TASK_STATUS_CHECK_SETTLE_MS": "0",
            **self.extra_env,
        }
        super().setUp()
        self.human = self.create_peer("Owner", role="human")
        self.worker = self.create_peer("Worker")
        self.connect_brain()

    def connect_brain(self) -> None:
        status, payload = self.put_config({
            "provider": "openai-compat", "base_url": f"{self.engine.base_url}/v1", "model": "mock", "api_key": "sk-test",
        })
        self.assertEqual(status, 200, payload)

    # -- helpers -----------------------------------------------------------

    def task_with_schedule(self, title: str = "성능 평가", **extra: Any) -> tuple[int, int]:
        task_id = int(self.create_task(title, [self.worker], status="in_progress", open_room=False, **extra)["id"])
        return task_id, self.add_schedule(task_id)

    def add_schedule(self, task_id: int, title: str = "준비 확인") -> int:
        status, payload = self.request("POST", "/api/schedules", {
            "bot_id": self.worker, "theme": "평가", "title": title, "why": "시험",
            "scheduled_at": soon(), "task_id": task_id, "created_by": "hubbot",
        })
        self.assertEqual(status, 201, payload)
        return int(payload["schedule"]["id"])

    def close(self, schedule_id: int, **extra: Any) -> dict[str, Any]:
        status, payload = self.request(
            "PATCH", f"/api/schedules/{schedule_id}", {"status": "done", "updated_by": "hubbot", **extra})
        self.assertEqual(status, 200, payload)
        return payload

    def record(self, bot: str, status: str, summary: str, **extra: Any) -> None:
        code, payload = self.request("POST", "/api/shared-states", {
            "topic": summary[:40], "bot_id": bot, "status": status, "summary": summary, **extra})
        self.assertEqual(code, 201, payload)

    def task(self, task_id: int) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/tasks?limit=200")
        self.assertEqual(status, 200)
        return next(t for t in payload["tasks"] if t["id"] == task_id)

    def wait_status(self, task_id: int, expected: str) -> dict[str, Any]:
        return _wait_for(lambda: (t := self.task(task_id))["status"] == expected and t, description=f"task is {expected}")

    def wait_state(self, task_id: int, expected: str) -> None:
        _wait_for(lambda: self.check_row(task_id)[0] == expected, description=f"check is {expected}")

    def check_row(self, task_id: int) -> tuple[Any, ...]:
        return self.sqlite_one("SELECT state, deadline_at, asked_json FROM task_status_checks WHERE task_id = ?", (task_id,)) or ("",)

    def let_time_pass(self, task_id: int) -> None:
        """The next look is due now: cooldowns and reply deadlines are over."""
        self.sqlite_exec(
            """UPDATE task_status_checks SET next_at = '2020-01-01T00:00:00.000Z',
                 deadline_at = CASE WHEN deadline_at IS NULL THEN NULL ELSE '2020-01-01T00:00:00.000Z' END
               WHERE task_id = ?""", (task_id,))

    def looks(self, task_id: int) -> list[dict[str, Any]]:
        return [t for t in self.engine.asked if t["task_id"] == task_id]

    def settle(self, seconds: float = 0.4) -> None:
        time.sleep(seconds)

    def messages_to(self, bot: str) -> list[dict[str, Any]]:
        rows = self.sqlite_all("SELECT id, text, room_id FROM messages WHERE from_id = 'hubbot' AND to_id = ? ORDER BY id", (bot,))
        return [{"id": r[0], "text": r[1], "room_id": r[2]} for r in rows]


class TaskStatusCheckTests(TaskStatusCheckCase):
    # -- the last schedule ends ---------------------------------------------

    def test_work_that_goes_on_stays_in_progress_until_it_is_finished(self) -> None:
        """The case that started this: a token check ended, the evaluation it unblocked did not."""
        task_id, schedule_id = self.task_with_schedule()
        self.engine.judge = lambda _t: verdict("working", "평가 실행이 아직 진행 중")
        before = self.task(task_id)["updated_at"]
        sync = self.close(schedule_id, details="수령 확인 완료. 평가 실행을 바로 시작하도록 지시함.")["task_sync"]
        self.assertEqual(
            (sync["task_id"], sync["status"], sync["open_schedules_left"], sync["checking_remaining_work"]),
            (task_id, "in_progress", 0, True))
        self.record(self.worker, "in_progress", "평가 실행 중. 결과는 끝나면 보고")

        self.wait_state(task_id, "waiting")
        task = self.task(task_id)
        self.assertEqual(task["status"], "in_progress")
        self.assertIn("평가 실행이 아직 진행 중", task["updates"][-1]["text"])
        self.assertEqual(task["updated_at"], before, "the stalled-bot clock must not restart")
        look = self.looks(task_id)[0]
        self.assertIn("바로 시작하도록 지시함", look["ended_schedules"][0]["note"])

        # A bot that only edits the ended schedule changes nothing.
        self.request("PATCH", f"/api/schedules/{schedule_id}", {"details": "메모 정리", "updated_by": "hubbot"})
        self.settle()
        self.assertEqual(self.task(task_id)["status"], "in_progress")

        # Nor does a person who only edits it.
        self.request("PATCH", f"/api/schedules/{schedule_id}", {"details": "메모 다시 정리"})
        self.settle()
        self.assertEqual(self.task(task_id)["status"], "in_progress")

        # The bot reports the result: now, and only now, a person is asked.
        self.engine.judge = lambda _t: verdict("finished", "29개 평가를 모두 마쳤다고 보고함")
        self.record(self.worker, "done", "평가 29개 완료")
        self.let_time_pass(task_id)
        task = self.wait_status(task_id, "review")
        self.assertEqual(task["updates"][-1]["by"], "hubbot")
        self.assertEqual(task["updates"][-1]["text"], "근거: 29개 평가를 모두 마쳤다고 보고함")
        self.assertIsNone(task["completed_at"], "HubBot never completes it")

    def test_a_repeating_schedule_counts_as_left(self) -> None:
        task_id, schedule_id = self.task_with_schedule()
        status, payload = self.request("POST", "/api/schedule-series", {
            "bot_id": self.worker, "theme": "평가", "title": "매일 점검", "why": "시험", "task_id": task_id,
            "start_date": soon(1440)[:10], "until_date": soon(14400)[:10], "time_of_day": "09:00", "timezone": "UTC",
            "duration_min": 30, "days_of_week": [], "recurrence_kind": "daily", "created_by": "hubbot"})
        self.assertEqual(status, 201, payload)
        sync = self.close(schedule_id)["task_sync"]
        self.assertEqual((sync["open_schedules_left"], sync["checking_remaining_work"]), (1, False))

    def test_one_look_per_report(self) -> None:
        task_id, schedule_id = self.task_with_schedule()
        self.engine.judge = lambda _t: verdict("working")
        self.close(schedule_id)
        self.wait_state(task_id, "waiting")
        for _ in range(3):
            self.let_time_pass(task_id)
            self.settle(0.2)
        self.assertEqual(len(self.looks(task_id)), 1)

    def test_a_new_schedule_carries_the_task_on(self) -> None:
        task_id, schedule_id = self.task_with_schedule()
        self.engine.judge = lambda _t: verdict("finished")
        self.close(schedule_id)
        self.wait_status(task_id, "review")
        self.add_schedule(task_id, "다음 회차")
        self.assertEqual(self.task(task_id)["status"], "queued")

    def test_no_answer_falls_back_to_review(self) -> None:
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)
        for _ in range(3):
            _wait_for(lambda: self.task(task_id)["status"] == "review" or self.let_time_pass(task_id) is not None
                      or len(self.looks(task_id)) >= 1, description="a look")
            self.let_time_pass(task_id)
            self.settle(0.2)
        task = self.wait_status(task_id, "review")
        self.assertEqual(len(self.looks(task_id)), 3)
        self.assertEqual(task["updates"][-1]["text"], "연결된 일정이 모두 끝나 완료 확인 대기")

    def test_a_hub_without_a_brain_asks_a_person_at_once(self) -> None:
        status, _ = self.put_config({"provider": "none"})
        self.assertEqual(status, 200)
        task_id, schedule_id = self.task_with_schedule()
        self.assertEqual(self.close(schedule_id)["task_sync"]["status"], "review")
        self.assertEqual(self.engine.asked, [])

    # -- partners -------------------------------------------------------------

    def partner(self, name: str, does: str, **extra: Any) -> str:
        status, payload = self.request("POST", "/api/peers", {"alias": name, "kind": "peer", "role": "bot", "summary": does, **extra})
        self.assertEqual(status, 201, payload)
        self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (payload["id"],))
        return str(payload["id"])

    def pick_by_work(self, word: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def judge(task: dict[str, Any]) -> dict[str, Any]:
            if any(p["answer"] for p in task["asked_partners"]):
                return verdict("working", "파트너가 측정이 남았다고 답함")
            fit = next((p for p in task["partners"] if word in p["does"]), None)
            return verdict("unclear", "보고가 없음", fit and {"bot_id": fit["bot_id"], "question": "측정이 끝났나요?"})
        return judge

    def test_asks_the_partner_that_fits_and_uses_its_answer(self) -> None:
        self.partner("Lead", "총괄")
        fit = self.partner("Bench", "성능 측정 실행 담당")
        muted = self.partner("Muted", "성능 측정 보조")
        offline = self.partner("Offline", "성능 측정 예비")
        self.sqlite_exec("UPDATE peers SET muted = 1 WHERE id = ?", (muted,))
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id IN (?, ?)", (offline, self.worker))
        self.engine.judge = self.pick_by_work("성능 측정")
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)

        _wait_for(lambda: self.messages_to(fit), description="the partner is asked")
        look = self.looks(task_id)[0]
        offered = {p["bot_id"] for p in look["partners"]}
        self.assertIn(fit, offered)
        self.assertFalse(offered & {muted, offline, self.worker, self.human, "hubbot"}, look["partners"])
        self.settle()
        question = self.messages_to(fit)
        self.assertEqual(len(question), 1, "asked once")
        self.assertIn(f"#{task_id}", question[0]["text"])
        self.assertIn("측정이 끝났나요?", question[0]["text"])
        self.assertEqual(self.task(task_id)["status"], "in_progress")

        status, payload = self.request("POST", "/api/messages", {
            "from_id": fit, "to_id": "hubbot", "text": "아직 절반 남았습니다.", "reply_to_id": question[0]["id"], "room_id": question[0]["room_id"]})
        self.assertEqual(status, 201, payload)
        _wait_for(lambda: "파트너가 측정이 남았다고 답함" in self.task(task_id)["updates"][-1]["text"], description="the answer counts")
        self.assertEqual(self.looks(task_id)[-1]["asked_partners"][0]["answer"], "아직 절반 남았습니다.")

    def test_the_assigned_bot_comes_first_and_silence_moves_on(self) -> None:
        other = self.partner("Second", "성능 평가 지원")
        self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (self.worker,))
        self.engine.judge = lambda t: verdict("unclear", "보고 없음", t["partners"] and {
            "bot_id": t["partners"][0]["bot_id"], "question": "끝났나요?"} or None)
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)
        _wait_for(lambda: self.messages_to(self.worker), description="the assignee is asked first")
        self.assertTrue(self.looks(task_id)[0]["partners"][0]["assigned"])
        self.let_time_pass(task_id)
        _wait_for(lambda: self.messages_to(other), description="then the next partner")
        self.assertNotIn(self.worker, [p["bot_id"] for p in self.looks(task_id)[-1]["partners"]])
        self.assertEqual(self.task(task_id)["status"], "in_progress")
        self.let_time_pass(task_id)
        self.wait_status(task_id, "review")
        self.assertEqual(self.looks(task_id)[-1]["partners"], [], "two partners at most")

    def answer(self, bot: str, text: str, quote: int | None = None) -> None:
        status, payload = self.request("POST", "/api/messages", {
            "from_id": bot, "to_id": "hubbot", "text": text, **({"reply_to_id": quote} if quote else {})})
        self.assertEqual(status, 201, payload)

    def ask_next(self, task: dict[str, Any]) -> dict[str, Any]:
        if any("남았습니다" in (p["answer"] or "") for p in task["asked_partners"]):
            return verdict("working", "파트너가 남았다고 답함")
        partners = [p for p in task["partners"] if "성능" in p["does"]]
        return verdict("unclear", "보고 없음", partners and {"bot_id": partners[0]["bot_id"], "question": "끝났나요?"} or None)

    def test_a_late_word_from_one_partner_does_not_cut_the_other_short(self) -> None:
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (self.worker,))
        bots = [self.partner("One", "성능 측정"), self.partner("Two", "성능 기록")]
        self.engine.judge = self.ask_next
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)
        first = _wait_for(lambda: next((b for b in bots if self.messages_to(b)), None), description="a partner is asked")
        second = next(b for b in bots if b != first)
        self.let_time_pass(task_id)
        question = _wait_for(lambda: self.messages_to(second), description="the other partner is asked")[0]["id"]

        count = len(self.looks(task_id))
        self.answer(first, "다른 일 보고입니다.")
        _wait_for(lambda: len(self.looks(task_id)) > count, description="the message is looked at")
        self.settle()
        self.assertEqual(self.task(task_id)["status"], "in_progress")
        self.assertEqual(self.check_row(task_id)[0], "waiting")

        # "Checking" first, the real answer later without a quote: both are read.
        self.answer(second, "확인 중입니다.", question)
        self.answer(second, "아직 절반 남았습니다.")
        _wait_for(lambda: "파트너가 남았다고 답함" in self.task(task_id)["updates"][-1]["text"], description="the real answer counts")
        self.assertEqual(self.looks(task_id)[-1]["asked_partners"][1]["answer"], "확인 중입니다. / 아직 절반 남았습니다.")

    def test_a_partner_that_does_not_know_passes_the_question_on(self) -> None:
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (self.worker,))
        bots = [self.partner("One", "성능 측정"), self.partner("Two", "성능 기록")]
        self.engine.judge = self.ask_next
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)
        first = _wait_for(lambda: next((b for b in bots if self.messages_to(b)), None), description="a partner is asked")
        self.answer(first, "저는 모릅니다.", self.messages_to(first)[0]["id"])
        _wait_for(lambda: all(self.messages_to(b) for b in bots), description="the other is asked without the full wait")

    def test_an_answer_that_comes_after_the_wait_still_counts(self) -> None:
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (self.worker,))
        partner = self.partner("One", "성능 측정")
        self.engine.judge = self.ask_next
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)
        question = _wait_for(lambda: self.messages_to(partner), description="the partner is asked")[0]
        self.assertEqual(question["room_id"], f"direct:{partner}")
        self.let_time_pass(task_id)
        reviewed = self.wait_status(task_id, "review")
        self.answer(partner, "아직 절반 남았습니다.", question["id"])
        self.let_time_pass(task_id)
        task = self.wait_status(task_id, "in_progress")
        self.assertGreater(task["updated_at"], reviewed["updated_at"], "a reopened task gets a fresh stall clock")

    def test_an_answer_to_the_question_is_no_report_for_the_ceo(self) -> None:
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (self.worker,))
        partner = self.partner("One", "성능 측정")
        self.engine.judge = self.ask_next
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)
        question = _wait_for(lambda: self.messages_to(partner), description="the partner is asked")[0]
        self.answer(partner, "아직 절반 남았습니다.", question["id"])
        self.answer(partner, "[장애] 디스크가 가득 찼습니다.")
        _wait_for(lambda: self.engine.reports, description="other news is still reported")
        self.settle()
        self.assertEqual(self.engine.reports, ["[장애] 디스크가 가득 찼습니다."])

    def test_an_open_question_goes_to_a_person_when_the_brain_is_gone(self) -> None:
        partner = self.partner("One", "성능 측정")
        self.engine.judge = self.ask_next
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)
        _wait_for(lambda: self.messages_to(partner), description="the partner is asked")
        self.put_config({"provider": "none"})
        self.wait_status(task_id, "review")

    def test_no_fitting_partner_leaves_it_to_a_person(self) -> None:
        self.partner("Writer", "블로그 글쓰기")
        self.engine.judge = self.pick_by_work("성능 측정")
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)
        self.wait_status(task_id, "review")
        self.assertEqual(self.sqlite_all("SELECT id FROM messages WHERE from_id = 'hubbot' AND text LIKE '[업무 확인%'"), [])

    def test_a_partner_that_was_not_offered_is_never_asked(self) -> None:
        self.engine.judge = lambda _t: verdict("unclear", "모름", {"bot_id": self.human, "question": "끝났나요?"})
        task_id, schedule_id = self.task_with_schedule()
        self.close(schedule_id)
        self.wait_status(task_id, "review")
        self.assertEqual(self.messages_to(self.human), [])

    # -- tasks that were already settled ----------------------------------------

    def test_a_review_goes_back_when_the_bot_is_still_working(self) -> None:
        task_id, schedule_id = self.task_with_schedule()
        self.engine.judge = lambda _t: verdict("finished", "완료 보고")
        self.close(schedule_id)
        self.wait_status(task_id, "review")
        self.engine.judge = lambda _t: verdict("working", "추가 측정을 시작함")
        self.record(self.worker, "in_progress", "추가 측정 시작", task_id=task_id)
        self.let_time_pass(task_id)
        task = self.wait_status(task_id, "in_progress")
        self.assertIn("추가 측정을 시작함", task["updates"][-1]["text"])

    def test_a_review_set_by_a_person_is_left_alone(self) -> None:
        task_id = int(self.create_task("직접 올린 검토", [self.worker], status="in_progress")["id"])
        self.request("PATCH", f"/api/tasks/{task_id}", {"status": "review"})
        self.record(self.worker, "in_progress", "진행 중", task_id=task_id)
        self.settle()
        self.assertEqual(self.looks(task_id), [])

    def test_a_task_a_person_closed_is_mentioned_once_and_not_reopened(self) -> None:
        task_id, _ = self.task_with_schedule()
        self.engine.judge = lambda _t: verdict("working", "평가가 아직 돌고 있음")
        status, payload = self.request("PATCH", f"/api/tasks/{task_id}", {"status": "done"})
        self.assertEqual(status, 200, payload)
        for index in range(2):
            self.record(self.worker, "in_progress", f"평가 진행 {index}", task_id=task_id)
            self.let_time_pass(task_id)
            self.settle()
        self.assertEqual(self.task(task_id)["status"], "done")
        items = self.sqlite_all("SELECT title, summary FROM hubbot_briefing_items")
        self.assertEqual(len(items), 1, items)
        self.assertIn(f"#{task_id}", items[0][0])
        self.assertIn("평가가 아직 돌고 있음", items[0][1])

    def test_a_task_a_bot_closed_is_reopened(self) -> None:
        task_id, schedule_id = self.task_with_schedule()
        self.sqlite_exec("UPDATE tasks SET auto_created = 1 WHERE id = ?", (task_id,))
        self.engine.judge = lambda _t: verdict("working", "후속 측정이 남음")
        self.close(schedule_id)
        self.assertEqual(self.task(task_id)["status"], "done")
        self.record(self.worker, "in_progress", "후속 측정 중", task_id=task_id)
        task = self.wait_status(task_id, "in_progress")
        self.assertIsNone(task["completed_at"])

    def test_an_open_task_from_before_is_watched(self) -> None:
        """Reopened by hand after its schedules ended: the finish still reaches review."""
        task_id, schedule_id = self.task_with_schedule()
        self.request("PATCH", f"/api/tasks/{task_id}", {"status": "done"})
        self.request("PATCH", f"/api/schedules/{schedule_id}", {"status": "done", "updated_by": "hubbot"})
        self.request("PATCH", f"/api/tasks/{task_id}", {"status": "in_progress"})
        self.wait_state(task_id, "waiting")
        self.assertEqual(self.looks(task_id), [])
        self.engine.judge = lambda _t: verdict("finished", "결과 보고")
        self.settle(0.05)
        self.record(self.worker, "done", "결과 보고 완료", task_id=task_id)
        self.wait_status(task_id, "review")

    def test_a_change_during_the_look_wins(self) -> None:
        task_id, schedule_id = self.task_with_schedule()

        def judge(_task: dict[str, Any]) -> dict[str, Any]:
            self.request("PATCH", f"/api/tasks/{task_id}", {"status": "done"})
            return verdict("finished")

        self.engine.judge = judge
        self.close(schedule_id)
        self.wait_status(task_id, "done")
        self.settle()
        self.assertEqual(self.task(task_id)["status"], "done")


class RealEngineTests(HubBotOpsTestCase):
    """The broker, the real Rust sidecar, and a mock model: the wire between them holds."""

    def test_the_judgement_travels_through_the_real_engine(self) -> None:
        self._stop_broker()
        self.env.update({"PEERS_TASK_STATUS_CHECK_INTERVAL_MS": "50", "PEERS_TASK_STATUS_CHECK_SETTLE_MS": "0"})
        self._start_broker()
        worker = self.create_peer("Worker")
        status, payload = self.request("POST", "/api/schedules", {
            "bot_id": worker, "theme": "평가", "title": "준비 확인", "why": "시험", "scheduled_at": soon()})
        self.assertEqual(status, 201, payload)
        task_id, schedule_id = payload["schedule"]["task_id"], payload["schedule"]["id"]
        model = MockLLMServer([_openai_text(json.dumps({"results": [
            {"task_id": task_id, "verdict": "finished", "reason": "결과를 보고함", "ask": None}]}, ensure_ascii=False))])
        self.addCleanup(model.close)
        status, payload = self.put_config({
            "provider": "openai-compat", "base_url": f"{model.base_url}/v1", "model": "mock-model", "api_key": "sk-test"})
        self.assertEqual(status, 200, payload)
        self.request("PATCH", f"/api/schedules/{schedule_id}", {"status": "done", "updated_by": "hubbot"})
        _wait_for(lambda: self.sqlite_one("SELECT status FROM tasks WHERE id = ?", (task_id,))[0] == "review",
                  description="the task reaches review")
        updates = self.sqlite_one("SELECT updates_json FROM tasks WHERE id = ?", (task_id,))[0]
        self.assertIn("근거: 결과를 보고함", updates)


class TriggerWritesCountedTests(TaskStatusCheckCase):
    """Bun before 1.4 adds the rows a trigger wrote to `changes`.

    A hub on such a Bun answered every status change of a task with a 409, so
    "Yes, mark done" never went through. The preload counts that way on any Bun.
    """

    extra_env = {"BUN_OPTIONS": f"--preload={Path(__file__).parent / 'fixtures' / 'count_trigger_writes.ts'}"}

    def patch(self, task_id: int, **body: Any) -> tuple[int, dict[str, Any]]:
        return self.request("PATCH", f"/api/tasks/{task_id}", body)

    def finished_routine(self) -> int:
        """A daily routine's round that HubBot found finished: it waits for a person."""
        self.engine.judge = lambda _t: verdict("finished", "이번 회차를 마쳤다고 보고함")
        task_id, schedule_id = self.task_with_schedule("매일 루틴", created_by="hubbot")
        self.close(schedule_id)
        self.wait_status(task_id, "review")
        return task_id

    def test_the_preload_counts_trigger_writes(self) -> None:
        script = """
          import { Database } from "bun:sqlite";
          const db = new Database(":memory:");
          db.run("CREATE TABLE t (id INTEGER, a TEXT, b TEXT)");
          db.run("INSERT INTO t VALUES (1, '', '')");
          db.run("CREATE TRIGGER x AFTER UPDATE OF a ON t BEGIN UPDATE t SET b = 'z' WHERE id = NEW.id; END");
          console.log(db.run("UPDATE t SET a = 'y' WHERE id = ?", [1]).changes);
        """
        out = subprocess.run(["bun", "-e", script], env=self.env, capture_output=True, text=True, timeout=20, check=True)
        self.assertEqual(out.stdout.strip(), "2")

    def test_a_person_marks_a_waiting_task_done(self) -> None:
        """What the app's "Yes, mark done" and the web's confirm button send."""
        task_id = self.finished_routine()
        code, payload = self.patch(task_id, status="done")
        self.assertEqual(code, 200, payload)
        task = self.task(task_id)
        self.assertEqual(task["status"], "done")
        self.assertIsNotNone(task["completed_at"])

    def test_every_status_change_goes_through_once(self) -> None:
        task_id = int(self.create_task("업무", [self.worker], status="in_progress", open_room=False)["id"])
        for status in ("review", "done", "in_progress", "queued"):
            before = self.task(task_id)["version"]
            code, payload = self.patch(task_id, status=status)
            self.assertEqual((code, payload.get("status")), (200, status), payload)
            self.assertEqual(self.task(task_id)["version"], before + 1)

    def test_a_stale_version_is_still_refused(self) -> None:
        task_id = self.finished_routine()
        version = self.task(task_id)["version"]
        code, payload = self.patch(task_id, status="done", expected_version=version - 1)
        self.assertEqual((code, payload.get("error")), (409, "version_conflict"))
        self.assertEqual(self.task(task_id)["status"], "review")
        self.assertEqual(self.patch(task_id, status="done", expected_version=version)[0], 200)

    def test_a_bot_still_cannot_mark_it_done(self) -> None:
        task_id = self.finished_routine()
        code, payload = self.patch(task_id, status="done", by=self.worker)
        self.assertEqual((code, payload.get("error")), (403, "ceo_confirmation_required"))

    def test_hubbots_own_move_is_recorded_as_its_own(self) -> None:
        task_id = self.finished_routine()
        self.wait_state(task_id, "idle")
        self.assertEqual(
            self.sqlite_one("SELECT status_changed_by FROM tasks WHERE id = ?", (task_id,))[0], "hubbot")
        self.settle()
        self.assertEqual(len(self.looks(task_id)), 1)


class RoutineRoundTests(TaskStatusCheckCase):
    """A round of a routine closes itself on the bot's own report; anything else still asks."""

    title = "아침 점검"
    summary = "점검 완료: 12건 처리, 이상 없음"

    def setUp(self) -> None:
        super().setUp()
        self.let_hubbot_act("operator")
        self.engine.judge = lambda _t: verdict("finished", "담당 봇이 점검을 마쳤다고 보고함", clean=True)

    def let_hubbot_act(self, value: str) -> None:
        status, payload = self.put_config({"action_autonomy": value})
        self.assertEqual(status, 200, payload)

    def round(self, title: str | None = None, **extra: Any) -> tuple[int, int]:
        """A task and its slot, the way HubBot books each round. The slot's time has come."""
        task_id, schedule_id = self.task_with_schedule(title or self.title, **{"created_by": "hubbot", **extra})
        self.sqlite_exec("UPDATE bot_schedules SET scheduled_at = ? WHERE id = ?", (soon(-10), schedule_id))
        return task_id, schedule_id

    def rounds(self, count: int = 2, **extra: Any) -> None:
        for _ in range(count):
            self.round(**extra)

    def report(self, schedule_id: int, status: str = "done", **extra: Any) -> None:
        self.record(self.worker, status, extra.pop("summary", self.summary), schedule_id=schedule_id, **extra)

    def assert_asks(self, task_id: int) -> dict[str, Any]:
        task = self.wait_status(task_id, "review")
        self.settle()
        self.assertEqual(self.task(task_id)["status"], "review")
        return task

    def test_a_clean_round_closes_itself_and_keeps_the_report(self) -> None:
        self.rounds()
        task_id, schedule_id = self.round()
        self.report(schedule_id, next_action="내일 같은 시각")
        task = self.wait_status(task_id, "done")
        self.assertIsNotNone(task["completed_at"])
        report, note, reason = task["updates"][-3:]
        self.assertEqual((report["by"], report["kind"]), (self.worker, "reply"))
        self.assertEqual(report["text"], f"{self.summary} / 다음: 내일 같은 시각")
        self.assertEqual(note["text"], "허브봇 확인: 문제 없이 끝난 반복 루틴이라 완료함")
        self.assertEqual((reason["by"], reason["text"]), ("hubbot", "근거: 담당 봇이 점검을 마쳤다고 보고함"))
        self.assertEqual(
            self.sqlite_one("SELECT status_changed_by FROM tasks WHERE id = ?", (task_id,))[0], "hubbot")

    def test_trouble_reported_later_opens_it_again(self) -> None:
        self.rounds()
        task_id, schedule_id = self.round()
        self.report(schedule_id)
        self.wait_status(task_id, "done")
        self.engine.judge = lambda _t: verdict("working", "2건이 실패해 다시 하는 중")
        self.record(self.worker, "in_progress", "2건 실패, 다시 하는 중", task_id=task_id)
        self.let_time_pass(task_id)
        self.wait_status(task_id, "in_progress")

    def test_a_reply_on_the_task_is_a_report_too(self) -> None:
        self.rounds()
        task_id, schedule_id = self.round()
        now = soon(0)
        self.sqlite_exec(
            "UPDATE tasks SET updates_json = ? WHERE id = ?",
            (json.dumps([{"at": now, "by": self.worker, "kind": "reply", "text": self.summary}]), task_id))
        self.close(schedule_id)
        task = self.wait_status(task_id, "done")
        self.assertEqual([u["text"] for u in task["updates"] if u["kind"] == "reply"], [self.summary])

    def own_task(self, **row: Any) -> int:
        """A task HubBot made from a report. Its bot says nothing is left, and the check is asked to look."""
        task_id, schedule_id = self.task_with_schedule("호스트 점검")
        updates = [{"at": soon(0), "by": self.worker, "kind": "reply", "text": "남은 일 없음. 점검을 마쳤습니다."}]
        self.sqlite_exec("UPDATE tasks SET auto_created = ?, updates_json = ? WHERE id = ?", (row.get("auto", 1), json.dumps(updates, ensure_ascii=False), task_id))
        self.sqlite_exec("UPDATE bot_schedules SET status = ?, scheduled_at = ?, updated_at = ? WHERE id = ?", (row.get("slot", "done"), soon(-60 * 30), soon(-60 * 40), schedule_id))
        self.sqlite_exec("INSERT OR REPLACE INTO task_status_checks (task_id, state, next_at) VALUES (?, 'due', ?)", (task_id, soon(-5)))
        return task_id

    def test_hubbot_closes_what_it_made_itself_and_asks_about_the_rest(self) -> None:
        self.engine.judge = lambda _task: verdict("finished", clean=True)
        own, asked = self.own_task(), self.own_task(auto=0)
        done = self.wait_status(own, "done")
        self.assertIn("허브봇이 만든 업무", done["updates"][-2]["text"])
        self.wait_status(asked, "review")

    def test_a_task_it_made_with_a_decision_open_is_asked_about(self) -> None:
        self.engine.judge = lambda _task: verdict("finished", clean=True) if held else None
        held: list[int] = []
        own = self.own_task()
        self.record(self.worker, "blocked", "대표님 결정을 기다림", task_id=own)
        held.append(own)
        self.let_time_pass(own)
        self.wait_status(own, "review")

    def test_a_slot_put_off_to_a_time_long_past_does_not_carry_its_task(self) -> None:
        self.engine.judge = lambda _task: verdict("finished", clean=True)
        self.wait_status(self.own_task(slot="deferred"), "done")

    def test_a_date_in_the_title_does_not_make_it_another_routine(self) -> None:
        self.round("12-26 아침 점검")
        self.round("아침 점검 (12월 27일)")
        task_id, schedule_id = self.round("12-28 아침 점검")
        self.report(schedule_id)
        self.wait_status(task_id, "done")

    def test_these_still_ask(self) -> None:
        def not_clean() -> tuple[int, int]:
            self.engine.judge = lambda _t: verdict("finished", "3건 중 1건 실패", clean=False)
            return self.round()

        def old_engine() -> tuple[int, int]:
            self.engine.judge = lambda _t: verdict("finished", "마쳤다고 보고함")
            return self.round()

        def switched_off() -> tuple[int, int]:
            self.let_hubbot_act("ask_each")
            return self.round()

        cases: dict[str, Callable[[], tuple[int, int]]] = {
            "a report with trouble": not_clean,
            "an engine that does not say": old_engine,
            "a task a person made": lambda: self.round(created_by="dashboard"),
            "a one-off": lambda: self.round("도메인 이전"),
            "a numbered deliverable": lambda: self.round("아침 점검 30호"),
            "HubBot must ask first": switched_off,
        }
        self.rounds()
        for name, make in cases.items():
            with self.subTest(name):
                self.let_hubbot_act("operator")
                self.engine.judge = lambda _t: verdict("finished", "마쳤다고 보고함", clean=True)
                task_id, schedule_id = make()
                self.report(schedule_id)
                task = self.assert_asks(task_id)
                shown = [u["text"] for u in task["updates"] if u["kind"] == "reply"]
                self.assertEqual(shown, [self.summary], "the person sees the report they judge")

    def test_a_third_round_is_the_first_that_closes_itself(self) -> None:
        self.rounds(1)
        second, slot = self.round()
        self.report(slot)
        self.assert_asks(second)
        third, slot = self.round()
        self.report(slot)
        self.wait_status(third, "done")

    def test_no_report_or_an_open_decision_asks(self) -> None:
        self.rounds()
        silent, slot = self.round()
        self.close(slot)
        self.assert_asks(silent)

        waiting, slot = self.round()
        self.record(self.worker, "decided", "어느 글감으로 할지 골라 주세요", task_id=waiting, needs_ceo_decision=True)
        self.report(slot)
        self.assert_asks(waiting)

        blocked, slot = self.round()
        self.record(self.worker, "blocked", "로그인이 풀려 있음", task_id=blocked)
        self.report(slot)
        self.assert_asks(blocked)

    def test_a_report_from_before_the_round_does_not_count(self) -> None:
        self.rounds()
        task_id, schedule_id = self.round()
        self.sqlite_exec(
            "UPDATE tasks SET updates_json = ? WHERE id = ?",
            (json.dumps([{"at": soon(-600), "by": self.worker, "kind": "reply", "text": "어제 회차 완료"}]), task_id))
        self.close(schedule_id)
        self.assert_asks(task_id)


class RoutineRoundOldBunTests(TaskStatusCheckCase):
    """The same close on a Bun that counts trigger writes."""

    extra_env = TriggerWritesCountedTests.extra_env
    let_hubbot_act = RoutineRoundTests.let_hubbot_act
    round = RoutineRoundTests.round
    report = RoutineRoundTests.report
    title, summary = RoutineRoundTests.title, RoutineRoundTests.summary

    def test_a_clean_round_closes_itself(self) -> None:
        self.let_hubbot_act("operator")
        self.engine.judge = lambda _t: verdict("finished", "마쳤다고 보고함", clean=True)
        for _ in range(2):
            self.round()
        task_id, schedule_id = self.round()
        self.report(schedule_id)
        self.wait_status(task_id, "done")


if __name__ == "__main__":
    unittest.main()
