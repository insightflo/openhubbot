"""HubBot looks over the whole organization, fixes what it may, and checks again.

A real broker talks to a mock HubBot engine whose answers the test sets.
Bot names here are arbitrary: the review must work on any hub.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from tests.test_hubbot_ops import HubBotOpsTestCase, _wait_for

Answer = Callable[[dict[str, Any]], dict[str, Any] | None]


def ago(**delta: float) -> str:
    stamp = datetime.now(timezone.utc) - timedelta(**delta)
    return stamp.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def problem(case: dict[str, Any], act: str = "ask_bot", **extra: Any) -> dict[str, Any]:
    return {"key": case["key"], "verdict": "problem", "stage": "멈춤", "cause": "다음 단계를 정한 사람이 없음", "quote": case["seen"][0],
            "act": act, "message": "지금 상태와 다음 단계, 날짜를 알려 주세요.", "done_when": "다음 단계와 날짜가 있음",
            "check_after_hours": 6, "summary": "일이 멈춰 있어 다음 단계를 정하게 했습니다.", **extra}


class EngineMock:
    def __init__(self) -> None:
        self.looks: list[dict[str, Any]] = []
        self.answer: Answer = lambda case: {"key": case["key"], "verdict": "fine"}
        self.down = False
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
                if self.path != "/internal/org-review":
                    self.reply({"ok": True, "digested": True, "items": [], "results": []})
                    return
                look = body["look"]
                answers = [outer.answer(case) for case in look["cases"]]
                outer.looks.append(look)
                self.reply({"ok": not outer.down, "cases": [item for item in answers if item], "input_tokens": 1200, "output_tokens": 90})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def cases(self) -> list[dict[str, Any]]:
        return [case for look in self.looks for case in look["cases"]]


class OrgReviewCase(HubBotOpsTestCase):
    """A hub with a person, two bots and a HubBot whose answers the test sets."""

    # The review by itself. What waits for the person goes on from there (test_person_questions.py).
    questions_tick = "0"

    def setUp(self) -> None:
        self.engine = EngineMock()
        self.addCleanup(self.engine.close)
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.engine.base_url,
            "PEERS_ORG_REVIEW_TICK_MS": "40",
            "PEERS_PERSON_QUESTIONS_TICK_MS": self.questions_tick,
            "PEERS_ORG_REVIEW_GAP_MS": "0",
            "PEERS_SCHEDULE_FOLLOWUP_INTERVAL_MS": "0",
            "PEERS_TASK_STATUS_CHECK_INTERVAL_MS": "0",
        }
        super().setUp()
        self.human = self.create_peer("Owner", role="human")
        self.worker = self.create_peer("Worker")
        self.other = self.create_peer("Helper")

    # -- helpers -----------------------------------------------------------

    def begin(self) -> None:
        """The records are in place: HubBot gets its LLM and starts to look."""
        status, payload = self.put_config({
            "provider": "openai-compat", "base_url": f"{self.engine.base_url}/v1", "model": "mock", "api_key": "sk-test",
            "user_timezone": "Asia/Tokyo",
        })
        self.assertEqual(status, 200, payload)

    def stalled_task(self, title: str = "성능 평가", owner: str | None = None, hours: float = 5) -> int:
        task_id = int(self.create_task(title, [owner or self.worker], status="in_progress", open_room=False)["id"])
        self.sqlite_exec("UPDATE tasks SET created_at = ?, updated_at = ?, updates_json = '[]' WHERE id = ?", (ago(hours=hours), ago(hours=hours), task_id))
        return task_id

    def say(self, sender: str, to: str, text: str, at: str, room: str | None = None, reply_to: int | None = None) -> int:
        self.sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id, reply_to_id) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (sender, to, text, at, room, reply_to))
        return int(self.sqlite_all("SELECT MAX(id) FROM messages")[0][0])

    def approve(self, title: str, decided_at: str, requester: str = "hubbot") -> int:
        self.sqlite_exec(
            """INSERT INTO human_approvals (requester_id, requester_alias, target_human_id, title, summary, status, selected_option, created_at, decided_at)
               VALUES (?, ?, ?, ?, ?, 'approved', '추천대로', ?, ?)""",
            (requester, requester, self.human, title, title, decided_at, decided_at))
        return int(self.sqlite_all("SELECT MAX(id) FROM human_approvals")[0][0])

    def case(self, key: str) -> dict[str, Any]:
        return _wait_for(lambda: next((case for case in self.engine.cases() if case["key"] == key), None), description=f"a look at {key}")

    def row(self, key: str) -> dict[str, Any] | None:
        columns = ["state", "tries", "bot_id", "message_id", "next_at", "summary", "fixed_at", "slips"]
        rows = self.sqlite_all(f"SELECT {', '.join(columns)} FROM org_review_cases WHERE key = ?", (key,))
        return dict(zip(columns, rows[0])) if rows else None

    def wait_state(self, key: str, *states: str) -> dict[str, Any]:
        def found() -> dict[str, Any] | None:
            row = self.row(key)
            return row if row and row["state"] in states else None
        return _wait_for(found, description=f"{key} to be {states}")

    def sent(self, bot: str | None = None) -> list[str]:
        return [row[0] for row in self.sqlite_all(
            "SELECT text FROM messages WHERE from_id = 'hubbot' AND to_id = ? AND text LIKE '[조직 점검]%' ORDER BY id", (bot or self.worker,))]

    def briefing(self) -> list[tuple[Any, ...]]:
        return self.sqlite_all("SELECT kind, title, summary FROM hubbot_briefing_items ORDER BY id")

    def make_due(self, key: str) -> None:
        self.sqlite_exec("UPDATE org_review_cases SET next_at = ? WHERE key = ?", (ago(minutes=1), key))

    def settle(self, seconds: float = 0.4) -> None:
        time.sleep(seconds)


class OrgReviewTests(OrgReviewCase):
    # -- what it notices ---------------------------------------------------

    def test_a_stalled_task_is_diagnosed_and_its_owner_is_asked(self) -> None:
        task_id = self.stalled_task()
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.begin()
        row = self.wait_state(f"task:{task_id}", "problem")
        case = self.case(f"task:{task_id}")
        self.assertIn("다음 단계나 날짜가 없고", case["seen"][0])
        self.assertEqual(row["bot_id"], self.worker)
        [text] = self.sent()
        self.assertIn("지금 상태와 다음 단계", text)
        self.assertIn("끝난 기준: 다음 단계와 날짜가 있음", text)
        self.assertIn("승인된 범위 안에서만", text)
        self.settle()
        self.assertEqual(len(self.sent()), 1, "one question, not one per tick")

    def test_an_approval_that_nothing_followed_goes_back_to_the_person(self) -> None:
        approval = self.approve("안 쓰는 봇 세 개 정리", ago(hours=2))
        self.say("hubbot", self.human, "🔎 실행 전 확인이 필요합니다: 안 쓰는 봇 정리", ago(minutes=110), "direct:hubbot")
        self.engine.answer = lambda case: problem(case, act="decide", summary="승인하신 봇 정리가 실행되지 않았습니다. 다시 실행할까요?")
        self.begin()
        self.wait_state(f"approval:{approval}", "person")
        case = self.case(f"approval:{approval}")
        self.assertEqual(case["after"]["sent_to_bots"], [])
        self.assertEqual(self.briefing(), [("approval_mention", "결정 필요: 안 쓰는 봇 세 개 정리", "승인하신 봇 정리가 실행되지 않았습니다. 다시 실행할까요?")])
        self.assertEqual(self.sent(), [])

    def test_only_a_few_decisions_reach_one_briefing(self) -> None:
        status, payload = self.request("POST", "/api/hubbot/routines", {
            "title": "아침 브리핑", "prompt": "종합", "schedule_kind": "daily", "time_of_day": "09:00", "notify_policy": "briefing", "is_daily_briefing": True,
        })
        self.assertEqual(status, 201, payload)
        briefing_in = lambda minutes: self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ?", (int((time.time() + minutes * 60) * 1000),))
        briefing_in(360)
        self.sqlite_exec("INSERT INTO shared_states (bot_id, topic, topic_key, status, summary, created_at, updated_at) VALUES (?, '옛 기록', '옛 기록', 'in_progress', '확인 중', ?, ?)", (self.worker, ago(days=4), ago(days=4)))
        approvals = [self.approve(f"승인한 일 {n}", ago(hours=2)) for n in range(4)]
        self.engine.answer = lambda case: problem(case, act="decide", summary="아직 실행되지 않았습니다. 다시 실행할까요?")
        self.begin()
        for key in [f"approval:{n}" for n in approvals] + [f"ledger:{self.worker}"]:
            self.wait_state(key, "person")
        self.settle()
        self.assertEqual(self.briefing(), [])
        briefing_in(30)
        self.make_due(f"ledger:{self.worker}")
        look = _wait_for(lambda: next((look for look in self.engine.looks if len(look["already_raised"]) == 4), None), description="a look that knows what is open")
        self.assertEqual({row["key"] for row in look["already_raised"]}, {f"approval:{n}" for n in approvals})
        rows = _wait_for(lambda: self.briefing() if len(self.briefing()) >= 4 else None, description="the briefing items")
        self.settle()
        self.assertEqual(self.briefing(), rows)
        self.assertEqual([title.split(":")[0] for kind, title, _ in rows if kind == "approval_mention"], ["결정 필요"] * 3)
        self.assertNotIn("옛 기록", str(rows[:3]))
        self.assertIn("덜 급한 2건은 다음 브리핑", rows[3][2])
        self.assertEqual({row[0] for row in self.sqlite_all("SELECT priority FROM hubbot_briefing_items WHERE kind = 'approval_mention'")}, {11})

    def test_with_questions_looked_after_none_of_them_waits_unseen(self) -> None:
        self._stop_broker()
        self.env["PEERS_PERSON_QUESTIONS_TICK_MS"] = "40"
        self._start_broker()
        status, payload = self.request("POST", "/api/hubbot/routines", {
            "title": "아침 브리핑", "prompt": "종합", "schedule_kind": "daily", "time_of_day": "09:00", "notify_policy": "briefing", "is_daily_briefing": True,
        })
        self.assertEqual(status, 201, payload)
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ?", (int((time.time() + 30 * 60) * 1000),))
        for n in range(5):
            self.approve(f"승인한 일 {n}", ago(hours=2))
        self.engine.answer = lambda case: problem(case, act="decide", summary="아직 실행되지 않았습니다. 다시 실행할까요?")
        self.begin()
        questions = lambda: self.sqlite_all("SELECT title FROM person_questions WHERE state IN ('new', 'open')")
        _wait_for(lambda: len(questions()) == 5, description="every decision as a question")
        self.assertEqual([row for row in self.briefing() if row[0] == "approval_mention"], [], "they come out in turns, not from this queue")

    def test_what_settled_before_the_briefing_is_not_asked(self) -> None:
        status, payload = self.request("POST", "/api/hubbot/routines", {
            "title": "아침 브리핑", "prompt": "종합", "schedule_kind": "daily", "time_of_day": "09:00", "notify_policy": "briefing", "is_daily_briefing": True,
        })
        self.assertEqual(status, 201, payload)
        briefing_in = lambda minutes: self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ?", (int((time.time() + minutes * 60) * 1000),))
        briefing_in(600)
        solved, under_way, still_open = (self.approve(title, ago(hours=2)) for title in ("풀린 일", "하고 있는 일", "그대로인 일"))
        self.engine.answer = lambda case: problem(case, act="decide", summary="아직 실행되지 않았습니다. 다시 실행할까요?")
        self.begin()
        for approval in (solved, under_way, still_open):
            self.wait_state(f"approval:{approval}", "person")
        self.sqlite_exec("UPDATE org_review_cases SET looked_at = ?", (ago(hours=8),))
        self.settle()
        self.assertEqual(len(self.engine.cases()), 3, "nothing to read again yet")
        self.engine.answer = lambda case: (
            {"key": case["key"], "verdict": "fine"} if case["key"] == f"approval:{solved}"
            else {"key": case["key"], "verdict": "waiting", "check_after_hours": 6} if case["key"] == f"approval:{under_way}"
            else problem(case, act="decide", summary="여전히 실행되지 않았습니다. 다시 실행할까요?"))
        briefing_in(120)
        _wait_for(lambda: len(self.engine.cases()) >= 6, description="one more look at each")
        self.settle()
        self.assertEqual(len(self.engine.cases()), 6, "once is enough")
        briefing_in(30)
        rows = _wait_for(lambda: self.briefing() or None, description="the briefing items")
        self.assertEqual([row[1:] for row in rows if row[0] == "approval_mention"], [("결정 필요: 그대로인 일", "여전히 실행되지 않았습니다. 다시 실행할까요?")])

    def test_a_request_and_what_came_of_it_are_read_once(self) -> None:
        ask = self.say(self.human, "hubbot", "전체 잘 돌아가고 있는지 봐 줘", ago(hours=3), "direct:hubbot")
        self.say("hubbot", self.human, "수신함 점검 루틴은 정상입니다.", ago(hours=2, minutes=50), "direct:hubbot")
        self.say(self.human, "hubbot", "그래서 결론이?", ago(hours=2), "direct:hubbot")
        self.begin()
        case = self.case(f"request:{ask}")
        self.assertEqual([item["text"] for item in case["answers"]], ["수신함 점검 루틴은 정상입니다."])
        self.assertEqual([item["text"] for item in case["person_said_next"]], ["그래서 결론이?"])
        self.settle()
        self.assertEqual(sum(case["key"] == f"request:{ask}" for case in self.engine.cases()), 1)
        self.assertEqual([case["key"] for case in self.engine.cases() if case["key"].startswith("request:")], [f"request:{ask}"])

    def test_a_room_without_a_bot_or_a_task_is_noticed(self) -> None:
        self.say(self.human, "hubbot", "게임 쪽도 업무 그룹을 하나 만들고 싶어", ago(hours=2), "direct:hubbot")
        self.sqlite_exec(
            "INSERT INTO chat_rooms (id, name, members_json, created_at, updated_at) VALUES ('grp:game', '게임 업무', ?, ?, ?)",
            (json.dumps([self.human]), ago(hours=2), ago(hours=2)))
        self.begin()
        case = self.case("room:grp:game")
        self.assertEqual(case["seen"], ["방에 일할 봇이 없음", "방에 연결된 업무가 하나도 없음"])
        self.assertEqual(case["asked_for_it"], ["게임 쪽도 업무 그룹을 하나 만들고 싶어"])

    def test_old_records_of_one_bot_make_one_case(self) -> None:
        for topic in ("가 조사", "나 조사"):
            status, payload = self.request("POST", "/api/shared-states", {
                "topic": topic, "bot_id": self.worker, "status": "in_progress", "summary": "조사 중", "next_action": "정리"})
            self.assertEqual(status, 201, payload)
        self.sqlite_exec("UPDATE shared_states SET updated_at = ?", (ago(days=4),))
        self.begin()
        case = self.case(f"ledger:{self.worker}")
        self.assertEqual({row["topic"] for row in case["rows"]}, {"가 조사", "나 조사"})

    def test_what_happened_since_an_old_record_is_shown_with_it(self) -> None:
        task_id = int(self.create_task("대회 채점 코드 제출", [self.other], status="in_progress", open_room=False)["id"])
        for bot, topic, summary, days in (
            (self.worker, "대회 진행", f"업무 #{task_id} 대회 채점 제출은 내일 아침 마감. 이슈 #{task_id} 참고", 5),
            (self.other, "대회 채점", "대회 채점 코드 제출을 마침", 2),
        ):
            self.sqlite_exec(
                "INSERT INTO shared_states (bot_id, topic, topic_key, status, summary, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (bot, topic, topic, "in_progress" if days == 5 else "done", summary, ago(days=days), ago(days=days)))
        self.sqlite_exec("UPDATE tasks SET status = 'done' WHERE id = ?", (task_id,))
        self.say(self.worker, "hubbot", "제출은 끝났고 결과를 기다립니다.", ago(hours=5), f"direct:{self.worker}")
        self.begin()
        case = self.case(f"ledger:{self.worker}")
        since = case["rows"][0]["since_then"]
        self.assertEqual([(task["task_id"], task["status"]) for task in since["tasks_now"]], [(task_id, "done")])
        self.assertEqual([row["summary"] for row in since["later_records"]], ["대회 채점 코드 제출을 마침"])
        self.assertIn("결과를 기다립니다", case["last_words"][0]["text"])

    def test_a_routine_that_keeps_failing_is_noticed(self) -> None:
        now_ms = int(time.time() * 1000)
        self.sqlite_exec("INSERT INTO hubbot_routines (id, title, prompt, created_at, updated_at, next_run_at) VALUES (90, '매시간 점검', '점검한다', ?, ?, ?)",
                         (now_ms, now_ms, now_ms + 10**9))
        for index in range(6):
            self.sqlite_exec("INSERT INTO hubbot_routine_runs (routine_id, status, summary, started_at, finished_at) VALUES (90, ?, '시간 초과', ?, ?)",
                             ("error" if index % 2 else "ok", now_ms - index * 1000, now_ms - index * 1000))
        self.begin()
        self.assertEqual(self.case("routine:90")["seen"], ["최근 5일 6번 중 3번 실패함"])

    def test_one_bot_with_most_of_the_work_is_noticed(self) -> None:
        for index in range(5):
            task_id = self.stalled_task(f"일 {index}")
            self.sqlite_exec("UPDATE tasks SET created_at = ? WHERE id = ?", (ago(minutes=5), task_id))
        self.begin()
        case = self.case(f"load:{self.worker}")
        self.assertEqual((case["seen"], len(case["tasks"])), (["열린 업무 5건을 혼자 맡고 있음"], 5))

    def test_an_open_request_is_followed_after_the_first_day(self) -> None:
        ask = self.say(self.human, "hubbot", "경쟁 제품을 조사해서 정리해 줘", ago(hours=23), "direct:hubbot")
        old = self.say(self.human, "hubbot", "지난주 매출을 표로 만들어 줘", ago(hours=30), "direct:hubbot")
        self.engine.answer = lambda case: {"key": case["key"], "verdict": "waiting", "check_after_hours": 5}
        self.begin()
        self.wait_state(f"request:{ask}", "waiting")
        looks = len(self.engine.looks)
        self.sqlite_exec("UPDATE messages SET sent_at = ? WHERE id = ?", (ago(hours=40), ask))
        self.make_due(f"request:{ask}")
        _wait_for(lambda: len(self.engine.looks) > looks, description="another look")
        self.assertEqual({case["key"] for case in self.engine.cases()}, {f"request:{ask}"}, f"{old} is too old to start with")

    # -- what it leaves alone ----------------------------------------------

    def test_work_with_a_next_step_or_on_hold_costs_no_look(self) -> None:
        for status, when in (("pending", datetime.now(timezone.utc) + timedelta(days=1)), ("hold", datetime.now(timezone.utc) + timedelta(days=9))):
            task_id = self.stalled_task(f"업무 {status}")
            code, payload = self.request("POST", "/api/schedules", {
                "bot_id": self.worker, "theme": "t", "title": "다음 점검", "why": "확인", "task_id": task_id,
                "scheduled_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": status})
            self.assertEqual(code, 201, payload)
            self.sqlite_exec("UPDATE tasks SET created_at = ?, updates_json = '[]' WHERE id = ?", (ago(hours=5), task_id))
        self.begin()
        self.settle(0.8)
        self.assertEqual(self.engine.looks, [])

    def test_fine_is_not_asked_again_and_a_problem_needs_a_quote(self) -> None:
        good, vague = self.stalled_task("가"), self.stalled_task("나")
        self.engine.answer = lambda case: ({"key": case["key"], "verdict": "fine"} if case["title"] == "가"
                                           else problem(case, bot_id=self.worker, quote="기록에 없는 말"))
        self.begin()
        self.wait_state(f"task:{good}", "fine")
        self.wait_state(f"task:{vague}", "waiting")
        self.settle()
        self.assertEqual(len(self.engine.cases()), 2)
        self.assertEqual((self.sent(), self.briefing()), ([], []))

    def test_a_case_the_answer_left_out_is_asked_again_by_itself(self) -> None:
        first, second = (f"task:{self.stalled_task(title)}" for title in ("성능 평가", "가격표 조사"))
        # The second is passed over as long as another one is there.
        self.engine.answer = lambda case: None if case["key"] == second and not self.engine.looks else {"key": case["key"], "verdict": "fine"}
        self.begin()
        self.wait_state(second, "fine")
        looks = [[case["key"] for case in look["cases"]] for look in self.engine.looks]
        self.assertEqual(sorted(looks[0]), sorted([first, second]))
        self.assertEqual(looks[1], [second])

    def test_a_case_that_never_gets_a_verdict_does_not_run_on(self) -> None:
        key = f"task:{self.stalled_task()}"
        self.engine.answer = lambda case: None
        self.begin()
        _wait_for(lambda: len(self.engine.looks) == 3, description="three looks")
        self.settle()
        self.assertEqual(len(self.engine.looks), 3)
        self.assertEqual(self.row(key)["state"], "waiting")

    def test_only_a_few_messages_go_out_and_one_per_bot(self) -> None:
        for index in range(4):
            self.stalled_task(f"일 {index}")
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.begin()
        _wait_for(lambda: len(self.engine.cases()) >= 4, description="all cases")
        self.settle()
        self.assertEqual(len(self.sent()), 1)

    # -- carrying it through -----------------------------------------------

    def test_an_answer_is_read_and_the_fix_is_checked_a_week_later(self) -> None:
        task_id = self.stalled_task()
        key = f"task:{task_id}"
        self.engine.answer = lambda case: (problem(case, bot_id=self.worker) if "before" not in case
                                           else {"key": case["key"], "verdict": "fine", "quote": "내일 10시에 측정합니다"})
        self.begin()
        row = self.wait_state(key, "problem")
        self.say(self.worker, "hubbot", "내일 10시에 측정합니다", ago(minutes=-1), "direct:hubbot", row["message_id"])
        self.sqlite_exec("UPDATE org_review_cases SET looked_at = ? WHERE key = ?", (ago(hours=1), key))
        self.sqlite_exec("UPDATE messages SET sent_at = ? WHERE reply_to_id = ?", (ago(minutes=20), row["message_id"]))
        fixed = self.wait_state(key, "fixed")
        before = next(case for case in self.engine.cases() if "before" in case)["before"]
        self.assertEqual([item["text"] for item in before["answers"]], ["내일 10시에 측정합니다"])
        self.assertGreater(fixed["next_at"], ago(days=-6))
        _wait_for(lambda: ("digest", "고쳐짐: 성능 평가") in [item[:2] for item in self.briefing()], description="the good news")
        # It slipped back: opened again once, and the second time a person decides.
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.make_due(key)
        self.assertEqual(self.wait_state(key, "problem")["slips"], 1)
        self.sqlite_exec("UPDATE org_review_cases SET state = 'fixed', next_at = ? WHERE key = ?", (ago(minutes=1), key))
        self.wait_state(key, "person")
        self.assertEqual(len(self.sent()), 2)

    def test_two_tries_without_an_answer_ring_as_an_outage_and_clear(self) -> None:
        task_id = self.stalled_task()
        key = f"task:{task_id}"
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.begin()
        for tries in (1, 2):
            _wait_for(lambda: (self.row(key) or {}).get("tries") == tries, description=f"try {tries}")
            if tries == 2:
                self.make_due(key)
                self.settle()
                self.assertEqual(self.sqlite_all("SELECT 1 FROM messages WHERE text LIKE '[장애%'"), [], "a day to answer the second time as well")
            self.sqlite_exec("UPDATE org_review_cases SET asked_at = ? WHERE key = ?", (ago(days=2), key))
            self.make_due(key)
        alerts = lambda: [row[0].splitlines()[0] for row in self.sqlite_all("SELECT text FROM messages WHERE text LIKE '[장애%' ORDER BY id")]
        _wait_for(alerts, description="the outage")
        self.make_due(key)
        self.settle()
        self.assertEqual(alerts(), [f"[장애] Worker · 업무 #{task_id}"], "one alert, however often it is read again")
        self.say(self.worker, "hubbot", "다시 시작합니다", ago(minutes=-1), "direct:hubbot", self.row(key)["message_id"])
        _wait_for(lambda: len(alerts()) == 2, description="the all-clear")
        self.assertEqual(alerts()[1], f"[장애해소] Worker · 업무 #{task_id}")
        self.assertEqual(len(self.sent()), 2)

    def test_an_outage_clears_when_the_work_moved_without_an_answer(self) -> None:
        task_id = self.stalled_task()
        key = f"task:{task_id}"
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.begin()
        self.wait_state(key, "problem")
        self.sqlite_exec("UPDATE org_review_cases SET tries = 2, asked_at = ? WHERE key = ?", (ago(days=2), key))
        self.make_due(key)
        alerts = lambda: [row[0].splitlines()[0] for row in self.sqlite_all("SELECT text FROM messages WHERE text LIKE '[장애%' ORDER BY id")]
        _wait_for(lambda: self.sqlite_all("SELECT 1 FROM org_review_cases WHERE key = ? AND incident != ''", (key,)), description="the outage")
        self.engine.answer = lambda case: {"key": case["key"], "verdict": "fine"}
        self.make_due(key)
        self.wait_state(key, "fixed")
        _wait_for(lambda: len(alerts()) == 2, description="the all-clear")

    def test_an_answer_to_the_first_message_still_counts_after_the_second(self) -> None:
        task_id = self.stalled_task()
        key = f"task:{task_id}"
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.begin()
        first = self.wait_state(key, "problem")["message_id"]
        self.sqlite_exec("UPDATE org_review_cases SET asked_at = ? WHERE key = ?", (ago(days=2), key))
        self.make_due(key)
        _wait_for(lambda: (self.row(key) or {}).get("tries") == 2, description="try 2")
        looks = len(self.engine.cases())
        self.sqlite_exec("UPDATE org_review_cases SET looked_at = ? WHERE key = ?", (ago(hours=2), key))
        self.say(self.worker, "hubbot", "첫 질문에 답합니다. 내일 합니다.", ago(minutes=30), "direct:hubbot", first)
        _wait_for(lambda: len(self.engine.cases()) > looks, description="another look")
        self.assertIn("첫 질문에 답합니다", str(self.engine.cases()[-1]["before"]["answers"]))

    def test_a_key_cut_in_half_is_still_hidden(self) -> None:
        secret = "sk-ant-api03-" + "A1b2C3d4" * 6
        self.stalled_task("가" * 82 + " " + secret)
        self.begin()
        case = _wait_for(lambda: self.engine.cases()[:1], description="a look")[0]
        self.assertNotIn("sk-ant", json.dumps(case))

    def test_a_finished_task_closes_its_case_without_asking(self) -> None:
        task_id = self.stalled_task()
        key = f"task:{task_id}"
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.begin()
        self.wait_state(key, "problem")
        looks = len(self.engine.looks)
        self.sqlite_exec("UPDATE tasks SET status = 'done' WHERE id = ?", (task_id,))
        self.wait_state(key, "closed")
        self.assertEqual(len(self.engine.looks), looks)

    def test_an_answer_to_its_question_is_no_report_for_the_person(self) -> None:
        task_id = self.stalled_task()
        self.engine.answer = lambda case: problem(case, bot_id=self.worker) if "before" not in case else {"key": case["key"], "verdict": "waiting"}
        self.begin()
        row = self.wait_state(f"task:{task_id}", "problem")
        status, payload = self.request("POST", "/send-message", {
            "from_id": self.worker, "to_id": "hubbot", "text": "확인 중입니다", "reply_to_id": row["message_id"]})
        self.assertIn(status, (200, 201), payload)
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM messages WHERE to_id = ? AND from_id = 'hubbot'", (self.human,)), [(0,)])

    def test_other_news_from_the_bot_is_no_answer_but_no_outage_either(self) -> None:
        key = f"task:{self.stalled_task()}"
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.begin()
        for tries in (1, 2):
            _wait_for(lambda: (self.row(key) or {}).get("tries") == tries, description=f"try {tries}")
            self.say(self.worker, "hubbot", "다른 일 보고입니다", ago(minutes=30), "direct:hubbot")
            self.sqlite_exec("UPDATE org_review_cases SET asked_at = ? WHERE key = ?", (ago(days=2), key))
            self.make_due(key)
        self.wait_state(key, "person")
        before = self.engine.cases()[-1]["before"]
        self.assertEqual((before["answers"], [item["text"] for item in before["said_since_without_quote"]]), ([], ["다른 일 보고입니다"]))
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM messages WHERE text LIKE '[장애%'"), [(0,)])

    def test_no_answer_is_tried_again_and_the_audit_shows_the_state(self) -> None:
        task_id = self.stalled_task()
        self.engine.down = True
        self.begin()
        _wait_for(lambda: len(self.engine.looks) >= 2, description="another try")
        self.assertIsNone(self.row(f"task:{task_id}"))
        self.engine.down = False
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.wait_state(f"task:{task_id}", "problem")
        status, payload = self.request("GET", "/api/hubbot/internal/self-audit")
        self.assertEqual(status, 200)
        review = payload["org_review"]
        self.assertEqual([(case["key"], case["given_to"]) for case in review["cases"]], [(f"task:{task_id}", "Worker")])
        self.assertGreaterEqual(review["last_day"]["input_tokens"], 1200)
