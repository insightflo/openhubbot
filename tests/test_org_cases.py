"""HubBot looks into a case by itself before it acts, and keeps notes until it is done.

A real broker talks to a mock engine: the review's first guess and the closer
look are both set by the test, so what is tested is what the broker makes of them.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

from tests.test_hubbot_ops import _wait_for
from tests.test_org_review import EngineMock, OrgReviewCase, ago, problem

Step = Callable[[str, list[dict[str, Any]]], dict[str, Any] | None]


def conclude(verdict: str = "fine", act: str = "none", **extra: Any) -> dict[str, Any]:
    return {"tool_calls": [{"id": "c1", "name": "conclude", "arguments": {
        "verdict": verdict, "act": act, "cause": "담당이 손을 놓음", "done_when": "결과가 올라옴", "summary": "일이 멈춰 있습니다.",
        "checked": "업무와 방을 읽음", "evidence": [], **extra}}]}


def read(name: str, **arguments: Any) -> dict[str, Any]:
    return {"tool_calls": [{"id": f"r-{name}", "name": name, "arguments": arguments}]}


class CaseEngine(EngineMock):
    """Also answers `/internal/org-case`."""

    def __init__(self) -> None:
        super().__init__()
        self.steps: list[tuple[str, list[dict[str, Any]]]] = []
        self.step: Step = lambda step, _talk: {"text": '{"open":[]}'} if step == "pick" else conclude()
        self.clear = True
        self.orders: list[dict[str, Any]] = []
        outer = self
        handler = self.httpd.RequestHandlerClass
        review = handler.do_POST

        def do_POST(request: Any) -> None:
            if request.path not in ("/internal/org-case", "/internal/order-check"):
                review(request)
                return
            body = json.loads(request.rfile.read(int(request.headers.get("Content-Length") or 0)))
            if request.path == "/internal/order-check":
                outer.orders.append(body)
                request.reply({"clear": outer.clear})
                return
            outer.steps.append((body["step"], body["messages"]))
            answer = outer.step(body["step"], body["messages"])
            request.reply({"ok": answer is not None, "text": "", "tool_calls": [], "input_tokens": 1000, "cached_tokens": 100, "output_tokens": 50, **(answer or {})})

        handler.do_POST = do_POST

    def studied(self) -> list[str]:
        """The first message of every case that was looked into."""
        return [talk[0]["content"] for step, talk in self.steps if step != "pick" and len(talk) == 1]


class OrgCasesCase(OrgReviewCase):
    mode = "act"
    extra: dict[str, str] = {}

    def setUp(self) -> None:
        self.engine = CaseEngine()
        self.addCleanup(self.engine.close)
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.engine.base_url, "PEERS_ORG_CASES": self.mode, "PEERS_PERSON_QUESTIONS_TICK_MS": self.questions_tick, "PEERS_ORG_REVIEW_TICK_MS": "40", "PEERS_ORG_REVIEW_GAP_MS": "0",
            "PEERS_ORG_CASES_PICK_GAP_MS": "3600000", "PEERS_SCHEDULE_FOLLOWUP_INTERVAL_MS": "0", "PEERS_TASK_STATUS_CHECK_INTERVAL_MS": "0", **self.extra,
        }
        super(OrgReviewCase, self).setUp()
        self.human = self.create_peer("Owner", role="human")
        self.worker = self.create_peer("Worker")
        self.other = self.create_peer("Helper")

    def alone(self) -> None:
        status, payload = self.put_config({"action_autonomy": "operator"})
        self.assertEqual(status, 200, payload)

    def notes(self, key: str) -> list[dict[str, Any]]:
        columns = ["source", "first_verdict", "first_act", "verdict", "act", "final_verdict", "final_act", "guard", "evidence_json", "error", "input_tokens"]
        return [dict(zip(columns, row)) for row in self.sqlite_all(f"SELECT {', '.join(columns)} FROM org_case_notes WHERE key = ? ORDER BY id", (key,))]

    def note(self, key: str, count: int = 1) -> dict[str, Any]:
        return _wait_for(lambda: self.notes(key)[count - 1] if len(self.notes(key)) >= count else None, description=f"note {count} on {key}")

    def silent_task(self, due_hours: float = 6) -> int:
        task_id = self.stalled_task("블로그 발행", hours=30)
        self.sqlite_exec("UPDATE tasks SET due_at = ? WHERE id = ?", (ago(hours=-due_hours), task_id))
        self.say("hubbot", self.worker, "진행 상황을 알려 주세요.", ago(hours=20), f"direct:{self.worker}")
        return task_id

    def daily_briefing(self, minutes: int) -> None:
        status, payload = self.request("POST", "/api/hubbot/routines", {
            "title": "아침 브리핑", "prompt": "종합", "schedule_kind": "daily", "time_of_day": "09:00", "notify_policy": "briefing", "is_daily_briefing": True})
        self.assertEqual(status, 201, payload)
        self.sqlite_exec("UPDATE hubbot_routines SET next_run_at = ?", (int((time.time() + minutes * 60) * 1000),))


class ActingTests(OrgCasesCase):
    def test_a_wrong_first_guess_is_dropped_after_reading(self) -> None:
        task_id = self.stalled_task()
        elsewhere = self.say(self.worker, self.other, "성능 평가는 지금 네 번째로 돌리는 중이고 내일 끝납니다.", ago(hours=6), f"direct:{self.worker}")
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)

        def step(kind: str, talk: list[dict[str, Any]]) -> dict[str, Any]:
            if kind == "pick":
                return {"text": '{"open":[]}'}
            if len(talk) == 1:
                return read("search", words="성능 평가")
            return conclude("waiting", check_after_hours=20, evidence=[{"ref": f"message:{elsewhere}", "quote": "네 번째로 돌리는 중"}])
        self.engine.step = step
        self.begin()
        note = self.note(f"task:{task_id}")
        self.assertEqual((note["first_verdict"], note["first_act"], note["final_verdict"], note["final_act"]), ("problem", "ask_bot", "waiting", ""))
        self.wait_state(f"task:{task_id}", "waiting")
        self.settle()
        self.assertEqual(self.sent(), [], "nobody was asked")
        found = [talk for _, talk in self.engine.steps if len(talk) == 3][0][2]["tool_results"][0]["content"]
        self.assertIn("네 번째로 돌리는 중", found)
        self.assertIn("한 번 훑어본 짐작", self.engine.studied()[0])

    def test_a_conclusion_without_a_quote_from_the_records_moves_nothing(self) -> None:
        task_id = self.stalled_task()
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "ask_bot", bot_id=self.worker, message="알려 주세요.", evidence=[{"ref": "message:1", "quote": "아무도 하지 않은 말입니다"}])
        self.begin()
        self.assertEqual(self.note(f"task:{task_id}")["evidence_json"], "[]")
        self.settle()
        self.assertEqual(self.sent(), [])

    def test_a_case_is_followed_from_its_notes_and_closed_only_on_newer_words(self) -> None:
        task_id = self.stalled_task()
        key = f"task:{task_id}"
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "ask_bot", bot_id=self.worker, message="지금 상태를 알려 주세요.", done_when="점수가 올라옴", missing="점수", evidence=[{"ref": key, "quote": "성능 평가"}])
        self.begin()
        _wait_for(lambda: self.sent() or None, description="the question")
        looks = len(self.engine.looks)
        old = self.say(self.worker, self.other, "평가를 준비하고 있었습니다.", ago(hours=7), f"direct:{self.worker}")
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude("fine", evidence=[{"ref": f"message:{old}", "quote": "성능 평가"}])
        self.make_due(key)
        note = self.note(key, 2)
        self.assertEqual((note["source"], note["verdict"], note["final_verdict"]), ("follow", "fine", "waiting"))
        self.assertIn("고친 뒤에 나온 증거", note["guard"])
        told = self.engine.studied()[-1]
        self.assertIn("[지난번에 본 결과]", told)
        self.assertIn("끝난 기준: 점수가 올라옴", told)
        self.assertIn("아직 모르는 것: 점수", told)
        self.assertEqual(self.row(key)["state"], "problem")
        time.sleep(1)
        new = self.say(self.worker, "hubbot", "성능 평가 점수는 91점입니다.", ago(), f"direct:{self.worker}")
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude("fine", evidence=[{"ref": f"message:{new}", "quote": "점수는 91점입니다"}])
        self.make_due(key)
        self.wait_state(key, "fixed", "closed", "fine")
        self.assertEqual(len([look for look in self.engine.looks[looks:] if any(case["key"] == key for case in look["cases"])]), 0, "the first glance is not asked again")

    def test_a_silent_owner_near_the_date_is_not_waited_for(self) -> None:
        self.alone()
        task_id = self.silent_task()
        self.engine.answer = lambda case: {"key": case["key"], "verdict": "waiting", "check_after_hours": 12}
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude("waiting", evidence=[{"ref": f"task:{task_id}", "quote": "블로그 발행"}])
        self.begin()
        note = self.note(f"task:{task_id}")
        self.assertEqual((note["verdict"], note["final_verdict"], note["final_act"]), ("waiting", "problem", "reconnect"))
        self.assertIn("기다린다는 결론은 낼 수 없음", self.engine.studied()[0])
        _wait_for(lambda: self.sqlite_all("SELECT act FROM org_corrections") or None, description="the reconnection")
        self.assertEqual(self.sqlite_all("SELECT act, bot_id FROM org_corrections"), [("reconnect", self.worker)])

    def test_a_bot_is_reconnected_before_the_person_is_asked(self) -> None:
        self.alone()
        task_id = self.silent_task(due_hours=100)
        self.engine.answer = lambda case: problem(case, act="decide", summary="다른 봇으로 옮길까요?")
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "decide", summary="컴퓨터를 봐 주실까요?", evidence=[{"ref": f"task:{task_id}", "quote": "블로그 발행"}])
        self.begin()
        self.assertEqual(self.note(f"task:{task_id}")["final_act"], "reconnect")
        self.settle()
        self.assertEqual(self.briefing(), [])

    def test_work_moves_only_to_a_bot_that_was_looked_at(self) -> None:
        self.alone()
        task_id = self.stalled_task("썸네일 제작")
        gone = self.create_peer("Gone")
        self.sqlite_exec("UPDATE tasks SET assignees_json = ? WHERE id = ?", (json.dumps([gone]), task_id))
        self.sqlite_exec("DELETE FROM peers WHERE id = ?", (gone,))
        self.engine.answer = lambda case: problem(case, act="reassign", bot_id=self.other, task_id=task_id)
        move = dict(bot_id=self.other, needs="없음", message="썸네일 세 장을 만들어 주세요.", evidence=[{"ref": f"task:{task_id}", "quote": "썸네일 제작"}])
        self.engine.step = lambda kind, talk: {"text": '{"open":[]}'} if kind == "pick" else conclude("problem", "reassign", **move)
        self.begin()
        note = self.note(f"task:{task_id}")
        self.assertEqual(note["final_act"], "decide")
        self.assertIn("로그인·권한", note["guard"])
        self.assertEqual(self.sqlite_all("SELECT act FROM org_corrections"), [])
        self.engine.step = lambda kind, talk: {"text": '{"open":[]}'} if kind == "pick" else read("read_bot", bot=self.other) if len(talk) == 1 else conclude("problem", "reassign", **move)
        self.make_due(f"task:{task_id}")
        _wait_for(lambda: self.sqlite_all("SELECT act FROM org_corrections") or None, description="the hand-over")
        self.assertEqual(json.loads(self.sqlite_all("SELECT assignees_json FROM tasks WHERE id = ?", (task_id,))[0][0]), [self.other])

    def test_work_that_needs_a_login_is_handed_over_only_by_the_person(self) -> None:
        self.alone()
        task_id = self.stalled_task("블로그 발행")
        gone = self.create_peer("Gone")
        self.sqlite_exec("UPDATE tasks SET assignees_json = ? WHERE id = ?", (json.dumps([gone]), task_id))
        self.sqlite_exec("DELETE FROM peers WHERE id = ?", (gone,))
        self.engine.answer = lambda case: problem(case, act="reassign", bot_id=self.other, task_id=task_id)
        self.engine.step = lambda kind, talk: {"text": '{"open":[]}'} if kind == "pick" else read("read_bot", bot=self.other) if len(talk) == 1 else conclude(
            "problem", "reassign", bot_id=self.other, needs="블로그 계정 로그인", message="발행해 주세요.", evidence=[{"ref": f"task:{task_id}", "quote": "블로그 발행"}])
        self.begin()
        self.assertEqual(self.note(f"task:{task_id}")["final_act"], "decide")
        row = self.wait_state(f"task:{task_id}", "person")
        self.assertIn("Helper에게 넘길까요?", row["summary"])
        self.assertIn("필요한 것: 블로그 계정 로그인", row["summary"])
        self.assertEqual(self.sqlite_all("SELECT act FROM org_corrections"), [])

    def test_a_quote_counts_only_where_it_really_stands(self) -> None:
        task_id = self.stalled_task()
        key = f"task:{task_id}"
        said = self.say(self.worker, "hubbot", "아직 확인하지 못했습니다. 다음 주에 다시 보고 완료하겠습니다.", ago(hours=6), f"direct:{self.worker}")
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude("fine", evidence=[
            {"ref": "message:999", "quote": "다시 보고 완료하겠습니다"},   # true words, wrong record
            {"ref": f"message:{said}", "quote": "아직 … 완료"},           # joined over what was left out
            {"ref": key, "quote": "일이 멈춰 있어 다음 단계를"},           # HubBot's own first guess
        ])
        self.begin()
        self.assertEqual([(row["ref"], row["quote"]) for row in json.loads(self.note(key)["evidence_json"])], [(f"message:{said}", "다시 보고 완료하겠습니다")])

    def test_what_a_bot_is_asked_goes_through_the_judgement_of_orders(self) -> None:
        self.engine.clear = False
        task_id = self.stalled_task()
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "ask_bot", bot_id=self.worker, message="서버의 옛 파일을 모두 지워 주세요.", evidence=[{"ref": f"task:{task_id}", "quote": "성능 평가"}])
        self.begin()
        note = self.note(f"task:{task_id}")
        self.assertEqual((note["act"], note["final_act"]), ("ask_bot", "decide"))
        self.wait_state(f"task:{task_id}", "person")
        self.assertEqual(self.sent(), [])

    def test_what_a_person_left_unpressed_is_not_passed_on_to_a_bot(self) -> None:
        title = "튜브 설정 유지"
        approval = self.approve(title, ago(hours=5))
        self.say("hubbot", self.human, f"🔎 실행 전 확인이 필요합니다.\n도우미에게 메시지를 보냅니다: {title}", ago(hours=4), "direct:hubbot")
        self.engine.answer = lambda case: {"key": case["key"], "verdict": "fine"}
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "ask_bot", bot_id=self.other, cause="전달 확인 카드가 눌리지 않아 결정이 전해지지 않음", message="현행을 유지해 주세요.",
            evidence=[{"ref": f"approval:{approval}", "quote": title}])
        self.begin()
        note = self.note(f"approval:{approval}")
        self.assertEqual((note["act"], note["final_act"]), ("ask_bot", "decide"), note)
        self.settle()
        self.assertEqual(self.sent(self.other), [])
        self.assertIn("전할까요?", self.row(f"approval:{approval}")["summary"])

    def test_telling_a_bot_to_throw_something_away_is_asked_first(self) -> None:
        task_id = self.stalled_task("원장 기록")
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        asked = iter(["보류한 기록은 폐기해 주시고 알려 주세요.", "보류한 기록은 삭제하지 말고 그대로 두고 상태만 알려 주세요."])
        text = [next(asked)]
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "ask_bot", bot_id=self.other, message=text[0], evidence=[{"ref": f"task:{task_id}", "quote": "원장 기록"}])
        self.begin()
        self.assertEqual(self.note(f"task:{task_id}")["final_act"], "decide")
        self.settle()
        self.assertEqual(self.sent(self.other), [])
        text[0] = next(asked)
        second = self.stalled_task("원장 정리")
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "ask_bot", bot_id=self.other, message=text[0], evidence=[{"ref": f"task:{second}", "quote": "원장 정리"}])
        self.assertEqual(self.note(f"task:{second}")["final_act"], "ask_bot")

    def test_a_row_the_review_never_sees_is_picked_and_taken_on(self) -> None:
        task_id = self.stalled_task("주간 뉴스레터", hours=3)
        self.sqlite_exec(
            "INSERT INTO bot_schedules (bot_id, theme, title, scheduled_at, status, task_id, created_at, updated_at) VALUES (?, '업무', '발행', ?, 'pending', ?, ?, ?)",
            (self.worker, ago(hours=-40), task_id, ago(hours=3), ago(hours=3)))
        key = f"task:{task_id}"

        def step(kind: str, talk: list[dict[str, Any]]) -> dict[str, Any]:
            if kind == "pick":
                # Cut off in the middle, as a long answer once was.
                return {"text": json.dumps({"open": [{"key": key, "what": "초안이 시작됐는지"}]}, ensure_ascii=False)[:-2] + ', {"key": "task:9'}
            return conclude("problem", "ask_bot", bot_id=self.other, message="초안을 시작했는지 알려 주세요.", evidence=[{"ref": key, "quote": "주간 뉴스레터"}])
        self.engine.step = step
        self.begin()
        note = self.note(key)
        self.assertEqual((note["source"], note["first_verdict"], note["final_act"]), ("board", "", "ask_bot"))
        self.assertIn("초안이 시작됐는지", self.engine.studied()[0])
        self.assertEqual(len(_wait_for(lambda: self.sent(self.other) or None, description="the question")), 1)
        self.assertNotIn(key, [case["key"] for case in self.engine.cases()])
        board = json.loads(next(talk for kind, talk in self.engine.steps if kind == "pick")[0]["content"])
        self.assertTrue(any(line.startswith(f"{key} |") and "발행" in line for line in board["board"]))

    def test_no_answer_leaves_the_first_guess_standing(self) -> None:
        task_id = self.stalled_task()
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else None
        self.begin()
        self.assertEqual(self.note(f"task:{task_id}")["error"], "no answer")
        self.assertEqual(len(_wait_for(lambda: self.sent() or None, description="the question")), 1)

    def test_a_decision_due_before_the_briefing_is_asked_at_once_by_day(self) -> None:
        # The hub's clock is moved so that it is noon there.
        hours = (12 - time.gmtime().tm_hour) % 24
        zone = f"Etc/GMT{-hours:+d}" if hours <= 12 else f"Etc/GMT{24 - hours:+d}"
        self.daily_briefing(20 * 60)
        task_id = self.stalled_task("행사 신청")
        self.sqlite_exec("UPDATE tasks SET due_at = ? WHERE id = ?", (ago(hours=-5), task_id))
        self.engine.answer = lambda case: problem(case, act="decide", summary="신청할까요?")
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "decide", summary="오늘 마감인 행사에 신청할까요?", evidence=[{"ref": f"task:{task_id}", "quote": "행사 신청"}])
        status, payload = self.put_config({"provider": "openai-compat", "base_url": f"{self.engine.base_url}/v1", "model": "mock", "api_key": "sk-test", "user_timezone": zone})
        self.assertEqual(status, 200, payload)
        rows = _wait_for(lambda: self.sqlite_all("SELECT text FROM messages WHERE text LIKE '[결정 필요]%'") or None, description="the question to the person")
        self.assertEqual(rows, [("[결정 필요] 행사 신청\n오늘 마감인 행사에 신청할까요?",)])
        self.settle()
        self.assertEqual(self.briefing(), [])
        self.assertEqual(len(self.sqlite_all("SELECT 1 FROM messages WHERE text LIKE '[결정 필요]%'")), 1)


class ActingWithQuestionsTests(OrgCasesCase):
    questions_tick = "40"

    def test_a_decision_due_before_the_briefing_rings_once_and_has_a_card(self) -> None:
        hours = (12 - time.gmtime().tm_hour) % 24
        zone = f"Etc/GMT{-hours:+d}" if hours <= 12 else f"Etc/GMT{24 - hours:+d}"
        self.daily_briefing(20 * 60)
        task_id = self.stalled_task("행사 신청")
        self.sqlite_exec("UPDATE tasks SET due_at = ? WHERE id = ?", (ago(hours=-5), task_id))
        self.engine.answer = lambda case: problem(case, act="decide", summary="신청할까요?")
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "decide", summary="오늘 마감인 행사에 신청할까요?", evidence=[{"ref": f"task:{task_id}", "quote": "행사 신청"}])
        status, payload = self.put_config({"provider": "openai-compat", "base_url": f"{self.engine.base_url}/v1", "model": "mock", "api_key": "sk-test", "user_timezone": zone})
        self.assertEqual(status, 200, payload)
        rows = _wait_for(lambda: self.sqlite_all("SELECT text FROM messages WHERE text LIKE '[결정 필요]%'") or None, description="the question to the person")
        self.assertTrue(rows[0][0].startswith("[결정 필요] 행사 신청 (승인 #1)\n오늘 마감인 행사에 신청할까요? 기한: "), rows)
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM messages WHERE text LIKE '[결정 필요]%'"), [(1,)])
        self.assertEqual(self.sqlite_all("SELECT status FROM human_approvals"), [("pending",)])


class RecordingTests(OrgCasesCase):
    mode = "record"

    def test_recording_changes_nothing_the_review_does(self) -> None:
        task_id = self.stalled_task()
        hidden = self.stalled_task("주간 뉴스레터", hours=3)
        self.sqlite_exec(
            "INSERT INTO bot_schedules (bot_id, theme, title, scheduled_at, status, task_id, created_at, updated_at) VALUES (?, '업무', '발행', ?, 'pending', ?, ?, ?)",
            (self.worker, ago(hours=-40), hidden, ago(hours=3), ago(hours=3)))
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.engine.step = lambda kind, _talk: {"text": json.dumps({"open": [{"key": f"task:{hidden}", "what": "초안"}]})} if kind == "pick" else conclude(
            "problem", "ask_bot", bot_id=self.other, message="다른 봇에게 묻는 말", evidence=[{"ref": "task:1", "quote": "담당"}])
        self.begin()
        note = self.note(f"task:{task_id}")
        self.assertEqual((note["first_act"], note["final_act"]), ("ask_bot", "ask_bot"))
        self.assertEqual(self.note(f"task:{hidden}")["source"], "board")
        self.settle()
        self.assertEqual(len(self.sent()), 1, "the review's own question")
        self.assertEqual(self.sent(self.other), [], "the conclusion is only written down")
        self.assertIsNone(self.row(f"task:{hidden}"))


class LimitTests(OrgCasesCase):
    extra = {"PEERS_ORG_CASES_PER_DAY": "1"}

    def test_above_the_daily_limit_a_guess_waits_until_it_can_be_read(self) -> None:
        tasks = [self.stalled_task(f"일 {n}") for n in range(2)]
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.engine.step = lambda kind, _talk: conclude("waiting", evidence=[])
        self.begin()
        for task_id in tasks:
            self.wait_state(f"task:{task_id}", "waiting")
        self.settle()
        self.assertEqual(len(self.engine.studied()), 1)
        self.assertEqual(self.sent(), [], "nobody is asked on a guess")
        self.assertNotIn("pick", [kind for kind, _ in self.engine.steps])

    def test_what_is_due_soon_does_not_wait_for_the_limit(self) -> None:
        self.alone()
        self.engine.answer = lambda case: problem(case, "decide", summary="다른 봇에게 넘길까요?")
        self.engine.step = lambda kind, _talk: conclude("waiting", evidence=[])
        tasks = [self.silent_task(), self.silent_task()]
        self.begin()
        for task_id in tasks:
            self.wait_state(f"task:{task_id}", "problem", "person")


class ReserveTests(OrgCasesCase):
    """Four of these five readings are for everything, the last one only for work that nobody is on."""

    extra = {"PEERS_ORG_CASES_PER_DAY": "5"}

    def test_a_busy_day_leaves_room_for_work_that_nobody_is_on(self) -> None:
        busy = [self.stalled_task(f"일 {n}", owner=self.other) for n in range(6)]
        self.engine.answer = lambda case: problem(case, bot_id=self.other)
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude("waiting", evidence=[])
        self.begin()
        for task_id in busy:
            self.wait_state(f"task:{task_id}", "waiting")
        self.settle()
        self.assertEqual(len(self.engine.studied()), 4)
        silent = self.silent_task(due_hours=100)
        self.assertEqual(self.note(f"task:{silent}")["source"], "review")
        self.assertEqual(len(self.engine.studied()), 5)


class CalledBackTests(OrgCasesCase):
    extra = {"PEERS_ORG_CASES_PER_DAY": "1"}

    def cut_off(self, title: str) -> int:
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (self.worker,))
        return self.stalled_task(title, hours=30)

    def looked_at(self, key: str) -> list[dict[str, Any]]:
        return [case for case in self.engine.cases() if case["key"] == key]

    def test_a_bot_that_is_cut_off_is_called_back_at_once_and_its_work_read_when_it_does_not_come(self) -> None:
        self.alone()
        first, second = (f"task:{self.cut_off(title)}" for title in ("영상 제작", "썸네일 제작"))
        self.engine.answer = lambda case: {"key": case["key"], "verdict": "waiting", "check_after_hours": 12}
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude("waiting", evidence=[])
        self.begin()
        self.wait_state(first, "problem")
        self.wait_state(second, "waiting")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT act, bot_id, state FROM org_corrections"), [("reconnect", self.worker, "watching")], "once, for both")
        self.assertEqual(self.looked_at(first) + self.looked_at(second), [], "no reading was needed for that")
        self.assertEqual(self.engine.steps, [])
        self.sqlite_exec("UPDATE org_corrections SET at = ?, check_at = ?", (ago(hours=3), ago(minutes=1)))
        _wait_for(lambda: self.looked_at(first) or None, description="the reading after it did not come")
        self.assertEqual(self.sqlite_all("SELECT act, state FROM org_corrections"), [("reconnect", "failed")])
        self.assertEqual([offer["act"] for offer in self.looked_at(first)[0]["can_fix"]], ["reassign"])

    def test_with_several_owners_the_one_that_may_be_called_is_called(self) -> None:
        self.alone()
        task_id = self.cut_off("영상 제작")
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (self.other,))
        self.sqlite_exec("UPDATE tasks SET assignees_json = ? WHERE id = ?", (json.dumps([self.worker, self.other]), task_id))
        self.sqlite_exec("UPDATE peers SET muted = 1 WHERE id = ?", (self.worker,))
        self.begin()
        self.wait_state(f"task:{task_id}", "problem")
        self.assertEqual(self.sqlite_all("SELECT act, bot_id FROM org_corrections"), [("reconnect", self.other)])

    def test_nobody_is_called_back_while_the_person_wants_to_be_asked(self) -> None:
        key = f"task:{self.cut_off('영상 제작')}"
        self.engine.answer = lambda case: {"key": case["key"], "verdict": "waiting", "check_after_hours": 12}
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude("waiting", evidence=[])
        status, payload = self.put_config({"action_autonomy": "confirm"})
        self.assertEqual(status, 200, payload)
        self.begin()
        _wait_for(lambda: self.looked_at(key) or None, description="the reading")
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM org_corrections"), [(0,)])


class BrokenReadingTests(OrgCasesCase):
    def test_what_was_read_is_not_lost_when_the_conclusion_is_forgotten_once(self) -> None:
        key = f"task:{self.stalled_task()}"
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        answers = [{"text": "담당이 멈춰 있는 것 같습니다."}, conclude("waiting", check_after_hours=20, evidence=[{"ref": key, "quote": "성능 평가"}])]

        def step(kind: str, _talk: list[dict[str, Any]]) -> dict[str, Any]:
            if kind == "pick":
                return {"text": '{"open":[]}'}
            return read("read_item", key=key) if kind == "read" else answers.pop(0)
        self.engine.step = step
        self.begin()
        note = self.note(key)
        self.assertEqual((note["error"], note["final_verdict"]), ("", "waiting"))
        kinds = [kind for kind, _ in self.engine.steps if kind != "pick"]
        self.assertEqual(kinds, ["read"] * 7 + ["conclude"] * 2)
        self.assertIn("더 읽을 수 없습니다", self.engine.steps[len(kinds) - 1][1][-1]["content"])

    def test_a_conclusion_that_never_comes_ends_the_reading(self) -> None:
        key = f"task:{self.stalled_task()}"
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else read("read_item", key=key)
        self.begin()
        self.assertEqual(self.note(key)["error"], "no conclusion")
        self.assertEqual(len([kind for kind, _ in self.engine.steps if kind != "pick"]), 9)

    def test_a_reading_that_breaks_off_again_waits_longer(self) -> None:
        key = f"task:{self.stalled_task()}"
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else conclude(
            "problem", "ask_bot", bot_id=self.worker, message="지금 상태를 알려 주세요.", evidence=[{"ref": key, "quote": "성능 평가"}])
        self.begin()
        self.note(key)
        _wait_for(lambda: self.sent() or None, description="the question")
        # The question goes out a moment before its case is written down.
        _wait_for(lambda: self.row(key)["next_at"] > ago() or None, description="the case to be written")
        self.engine.step = lambda kind, _talk: {"text": '{"open":[]}'} if kind == "pick" else None
        for count, hours in ((2, 1), (3, 4), (4, 16), (5, 16)):
            self.make_due(key)
            self.assertEqual(self.note(key, count)["error"], "no answer")
            row = _wait_for(lambda: (lambda found: found if found["next_at"] > ago() else None)(self.row(key)), description="the next time")
            self.assertTrue(ago(hours=-hours - 0.1) > row["next_at"] > ago(hours=-hours + 0.1), (hours, row["next_at"]))


class OffTests(OrgCasesCase):
    mode = ""

    def test_without_the_setting_nothing_is_looked_into(self) -> None:
        task_id = self.stalled_task()
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)
        self.begin()
        self.wait_state(f"task:{task_id}", "problem")
        self.settle()
        self.assertEqual(self.engine.steps, [])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM org_case_notes"), [(0,)])


class BusyHubTests(OrgCasesCase):
    """On a hub with many bots and a long history, reading must not hold up everybody else."""

    mode = "record"
    BOTS = 40
    MESSAGES = 12_000

    def test_the_hub_keeps_answering_while_a_case_is_read(self) -> None:
        self.sqlite_exec("UPDATE peers SET host_id = ? WHERE id IN (?, ?)", (self.other, self.worker, self.other))
        self.sqlite_exec(
            """WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ?)
               INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen, status, kind, host_id)
               SELECT 'bot' || i, 0, '/tmp', 'helper ' || i, ?, ?, 'online', 'openbot', ? FROM n""", (self.BOTS, ago(hours=90), ago(hours=0), self.other))
        self.sqlite_exec(
            """WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ?)
               INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id)
               SELECT 'bot' || (i % 40 + 1), 'bot' || (i % 39 + 1), '성능 평가 기록 ' || i || printf('%.*c', 1500, 'x'), ?, 1, 'direct:bot' || (i % 40 + 1) FROM n""",
            (self.MESSAGES, ago(hours=30)))
        task_id = self.stalled_task()
        self.engine.answer = lambda case: problem(case, bot_id=self.worker)

        def step(kind: str, talk: list[dict[str, Any]]) -> dict[str, Any]:
            if kind == "pick":
                return {"text": '{"open":[]}'}
            return read("search", words="성능 평가") if len(talk) == 1 else read("read_bot", bot=self.worker) if len(talk) == 3 else conclude("waiting")
        self.engine.step = step
        self.begin()
        waits: list[float] = []
        done = threading.Event()

        def knock() -> None:
            while not done.is_set():
                start = time.monotonic()
                try:
                    self.request("GET", "/health")
                except OSError:
                    pass
                waits.append(time.monotonic() - start)
                time.sleep(0.02)
        thread = threading.Thread(target=knock)
        thread.start()
        try:
            self.note(f"task:{task_id}")
        finally:
            done.set()
            thread.join()
        self.assertLess(max(waits), 2.0, f"slowest answers: {sorted(waits)[-5:]}")
