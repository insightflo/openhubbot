"""HubBot tells a person what the bots answered to their request.

A real broker follows the questions; a mock engine stands in for the model.
The first case replays a real night: two bots asked at 23:50, one nudged, its
answers hours later in several messages at once, and nobody told the person.
Bot names here are arbitrary: this must work on any hub.
"""

from __future__ import annotations

import time
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any

import tests.test_task_status_check as harness
from tests.test_hubbot_ops import HubBotOpsTestCase, _wait_for

ROOM = "direct:hubbot"
TURN = "두 봇에게 물어보고, 회신이 오면 바로 알려 드릴게요."
KPI = "구독자 30명, 영상 53개, 누적 조회 8,699회입니다."


def ago(minutes: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Engine(harness.EngineMock):
    """Answers `/internal/owed-answers`; anything else as the shared mock does."""

    def __init__(self) -> None:
        super().__init__()
        self.looks: list[dict[str, Any]] = []
        self.answers: list[Any] = []
        self.digests = True
        outer, handler = self, self.httpd.RequestHandlerClass
        original = handler.do_POST

        def do_POST(request: Any) -> None:
            if request.path == "/internal/bot-report" and not outer.digests:
                request.rfile.read(int(request.headers["Content-Length"]))
                request.reply({"ok": True, "digested": False})
                return
            if request.path not in ("/internal/owed-answers", "/internal/turn"):
                original(request)
                return
            body = harness.json.loads(request.rfile.read(int(request.headers["Content-Length"])))
            if request.path == "/internal/turn":
                request.reply({"ok": True, "text": TURN})
                return
            look = body["look"]
            outer.looks.append(look)
            answer = outer.answers.pop(0) if len(outer.answers) > 1 else outer.answers[0]
            request.reply(answer(look) if callable(answer) else answer)

        handler.do_POST = do_POST


def verdict(states: dict[int, str], message: str = "") -> dict[str, Any]:
    return {"ok": True, "questions": [{"id": k, "state": v} for k, v in states.items()], "message": message}


def every(state: str, message: str = "") -> Any:
    """The same state for every bot that said something, `waiting` for the rest."""
    return lambda look: verdict(
        {q["id"]: state if bot["replies"] else "waiting" for bot in look["bots"] for q in bot["questions"]},
        message if any(bot["replies"] for bot in look["bots"]) else "",
    )


class OwedAnswersTest(HubBotOpsTestCase):
    def setUp(self) -> None:
        self.engine = Engine()
        self.addCleanup(self.engine.close)
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.engine.base_url,
            "PEERS_OWED_ANSWERS_TICK_MS": "60",
            "PEERS_OWED_ANSWERS_SETTLE_MS": "250",
            "PEERS_OWED_ANSWERS_RETRY_MS": "100",
        }
        super().setUp()
        self.human = self.create_peer("Owner", role="human")
        self.tube = self.create_peer("Tube")
        self.egg = self.create_peer("Egg")
        self.engine.answers = [every("answered", "구독자는 30명이고, Egg의 점검 결과는 아직입니다.")]
        status, payload = self.put_config({
            "provider": "openai-compat", "base_url": f"{self.engine.base_url}/v1", "model": "mock", "api_key": "sk-test",
            "user_timezone": "Asia/Seoul",
        })
        self.assertEqual(status, 200, payload)

    # -- helpers -----------------------------------------------------------

    def send(self, **body: Any) -> int:
        status, payload = self.request("POST", "/api/messages", body)
        self.assertEqual(status, 201, payload)
        return int(payload["id"])

    def ask(self, bot: str, text: str, minutes_ago: float = 0, **extra: Any) -> int:
        body = {"from_id": "hubbot", "to_id": bot, "text": text, "source_room_id": ROOM, "person_waits": True, **extra}
        question = self.send(**body)
        self.sqlite_exec("UPDATE messages SET sent_at = ? WHERE id = ?", (ago(minutes_ago), question))
        return question

    def reply(self, bot: str, text: str, to: int | None = None) -> int:
        return self.send(from_id=bot, to_id="hubbot", text=text, **({"reply_to_id": to} if to else {}))

    def told(self) -> list[str]:
        status, payload = self.request("GET", f"/api/rooms/{ROOM}/messages?limit=100")
        self.assertEqual(status, 200, payload)
        return [m["text"] for m in sorted(payload["messages"], key=lambda m: m["id"]) if m["from_id"] == "hubbot" and m["text"] != TURN]

    def wait_told(self, count: int = 1) -> list[str]:
        return _wait_for(lambda: len(told := self.told()) >= count and told, description=f"{count} message(s) to the person")

    def quiet(self, seconds: float = 0.5) -> None:
        before = self.told()
        time.sleep(seconds)
        self.assertEqual(self.told(), before)

    def group(self, name: str) -> str:
        status, room = self.request("POST", "/api/rooms", {"name": name, "members": [self.human, self.tube], "created_by": self.human})
        self.assertIn(status, (200, 201), room)
        return str(room["room"]["id"] if "room" in room else room["id"])

    def outcome(self, question: int) -> str:
        return str((self.sqlite_one("SELECT outcome FROM hubbot_owed_answers WHERE question_id = ?", (question,)) or ("",))[0])

    # -- cases -------------------------------------------------------------

    def test_a_late_bundled_answer_reaches_the_person_unasked(self) -> None:
        self.send(from_id=self.human, to_id="hubbot", room_id=ROOM, text="채널 수치 확인하고 Egg에게 점검시켜 줘")
        first = self.ask(self.tube, "구독자 수와 조회수를 알려 주세요.", 97)
        egg = self.ask(self.egg, "채널을 점검해 주세요.", 95)
        nudge = self.ask(self.tube, "아직 답이 없어 다시 여쭙니다.", 91)
        self.reply(self.tube, KPI, nudge)
        self.reply(self.tube, "수익화 조건은 아직 멉니다.", first)
        self.reply(self.tube, "이번 주에 쇼츠 두 편을 올립니다.")

        self.assertEqual(self.wait_told(), ["구독자는 30명이고, Egg의 점검 결과는 아직입니다."])
        look = self.engine.looks[-1]
        self.assertIn("Egg에게 점검시켜", look["conversation"][0]["text"])
        tube = next(bot for bot in look["bots"] if bot["bot_id"] == self.tube)
        self.assertEqual([q["id"] for q in tube["questions"]], [first, nudge])
        self.assertIn((nudge, KPI), [(r["to_question"], r["text"]) for r in tube["replies"]])
        self.assertIn(self.egg, [bot["bot_id"] for bot in look["bots"]], "the message can say who has not answered")
        self.assertEqual((self.outcome(first), self.outcome(nudge), self.outcome(egg)), ("answered", "answered", ""))
        self.quiet()

        # The second bot answers later still, and the person hears that too.
        self.engine.answers = [every("answered", "Egg의 점검도 끝났습니다.")]
        self.reply(self.egg, "점검을 마쳤습니다. 문제없습니다.", egg)
        self.assertEqual(self.wait_told(2)[-1], "Egg의 점검도 끝났습니다.")

        # A settled answer that the bot adds to is news again.
        self.engine.answers = [every("answered", "최근 28일 조회는 602회입니다.")]
        self.reply(self.tube, "빠졌던 28일 조회는 602회입니다.", nudge)
        self.assertEqual(self.wait_told(3)[-1], "최근 28일 조회는 602회입니다.")
        self.quiet()

    def test_an_answer_in_a_group_goes_back_to_that_group(self) -> None:
        group = self.group("채널 운영")
        self.ask(self.tube, "구독자 수를 알려 주세요.", 60, source_room_id=group)
        self.reply(self.tube, KPI)
        _wait_for(lambda: any(
            m["from_id"] == "hubbot" and "30명" in m["text"]
            for m in self.request("GET", f"/api/rooms/{group}/messages?limit=20")[1]["messages"]), description="answer in the group")
        self.assertEqual(self.told(), [])

    def test_bots_asked_together_get_a_short_wait_and_one_message(self) -> None:
        tube = self.ask(self.tube, "구독자 수를 알려 주세요.")
        egg = self.ask(self.egg, "채널을 점검해 주세요.")
        self.reply(self.tube, KPI, tube)
        time.sleep(0.4)
        self.assertEqual(self.engine.looks, [], "the other bot was asked only just now")
        self.reply(self.egg, "문제없습니다.", egg)
        self.wait_told()
        self.quiet()
        self.assertEqual(len(self.engine.looks), 1)

    def test_progress_and_an_answer_already_told_stay_quiet(self) -> None:
        question = self.ask(self.tube, "구독자 수를 알려 주세요.", 10)
        self.engine.answers = [every("waiting", "확인 중이라고 합니다.")]
        self.reply(self.tube, "확인하겠습니다.", question)
        _wait_for(lambda: self.engine.looks, description="a look at the acknowledgement")
        self.quiet()
        self.assertEqual(len(self.engine.looks), 1, "the same words are not read twice")

        self.engine.answers = [every("told", "")]
        self.reply(self.tube, KPI, question)
        _wait_for(lambda: self.outcome(question) == "told", description="the question is closed")
        self.quiet()

    def test_no_answer_for_hours_is_said_once(self) -> None:
        question = self.ask(self.tube, "구독자 수를 알려 주세요.", 119)
        self.engine.answers = [lambda look: verdict({question: "waiting"}, "Tube에게서 아직 답이 없습니다.")]
        self.quiet(0.4)
        self.assertEqual(self.engine.looks, [])
        self.sqlite_exec("UPDATE messages SET sent_at = ? WHERE id = ?", (ago(121), question))
        self.assertEqual(self.wait_told(), ["Tube에게서 아직 답이 없습니다."])
        look = self.engine.looks[0]
        self.assertTrue(look["bots"][0]["silent_too_long"])
        # The message names this time, so it must be the person's own clock, not UTC.
        sent = str(self.sqlite_one("SELECT sent_at FROM messages WHERE id = ?", (question,))[0])
        local = datetime.fromisoformat(sent.replace("Z", "+00:00")) + timedelta(hours=9)
        self.assertEqual(look["bots"][0]["questions"][0]["at"], local.strftime("%Y-%m-%d %H:%M"))
        self.assertEqual(look["time_zone"], "Asia/Seoul")
        self.quiet()

        self.engine.answers = [every("answered", "Tube의 답이 왔습니다. 구독자는 30명입니다.")]
        self.reply(self.tube, KPI, question)
        self.assertIn("30명", self.wait_told(2)[-1])

    def test_a_bot_that_only_promised_to_look_counts_as_silent(self) -> None:
        self.engine.answers = [every("waiting")]
        question = self.ask(self.tube, "구독자 수를 알려 주세요.", 10)
        nudge = self.ask(self.tube, "답이 없어 다시 여쭙니다.", 5)
        ack = self.reply(self.tube, "확인하겠습니다.", question)
        _wait_for(lambda: self.engine.looks, description="a look at the acknowledgement")
        self.quiet()
        self.engine.answers = [lambda look: verdict({question: "waiting", nudge: "waiting"}, "Tube는 확인하겠다고만 했습니다.")]
        # Only now is the wait over two hours: no look may come before the acknowledgement.
        for message, minutes in ((question, 150), (nudge, 145), (ack, 125)):
            self.sqlite_exec("UPDATE messages SET sent_at = ? WHERE id = ?", (ago(minutes), message))
        self.assertEqual(self.wait_told(), ["Tube는 확인하겠다고만 했습니다."])
        # A nudge after that belongs to the same wait.
        self.ask(self.tube, "한 번 더 여쭙니다.", 121)
        self.quiet()

    def test_an_answer_for_one_room_stays_out_of_another(self) -> None:
        secret = self.group("비공개 검토")
        self.ask(self.tube, "구독자 수를 알려 주세요.", 20)
        self.ask(self.tube, "계약 조건을 알려 주세요.", 10, source_room_id=secret)
        self.engine.answers = [every("answered", "계약 조건이 왔습니다.")]
        # Unquoted: the broker stamps it for the room of the latest question.
        self.reply(self.tube, "계약은 비공개 조건입니다.")
        _wait_for(lambda: self.engine.looks, description="the look for the other room")
        self.quiet()
        self.assertEqual({look["turn_in"] for look in self.engine.looks}, {secret})
        self.assertEqual(self.told(), [])
        message = self.send(from_id=self.human, to_id="hubbot", room_id=ROOM, text="??")
        thread = self.request("GET", f"/api/hubbot/internal/request-thread?room_id={ROOM}&before_id={message}")[1]["thread"]
        self.assertNotIn("비공개 조건", str(thread))

    def test_an_answer_after_the_request_left_the_window_is_not_told_twice(self) -> None:
        question = self.ask(self.tube, "구독자 수를 알려 주세요.", 14 * 60)
        path = f"/api/hubbot/internal/request-thread?room_id={ROOM}&before_id={question}"
        self.assertEqual(self.request("GET", path)[1]["thread"], {"answer_owed": True})
        # A digestion that failed must not put the raw report next to the answer.
        self.engine.digests = False
        self.reply(self.tube, KPI, question)
        self.wait_told()
        self.quiet()
        self.assertEqual(len(self.told()), 1)

    def test_work_nobody_waits_for_is_left_alone(self) -> None:
        routine = self.ask(self.tube, "정기 점검 결과를 알려 주세요.", 200, person_waits=False)
        self.ask(self.tube, "이어서 확인해 주세요.", 199, person_waits=False, on_behalf_of=routine)
        self.reply(self.tube, "이상 없습니다.", routine)
        self.quiet()
        self.assertEqual(self.engine.looks, [])

        person = self.ask(self.egg, "채널을 점검해 주세요.", 60)
        nudge = self.ask(self.egg, "점검 결과를 알려 주세요.", 58, person_waits=False, on_behalf_of=person)
        self.reply(self.egg, "문제없습니다.", nudge)
        self.wait_told()
        self.assertEqual(self.outcome(nudge), "answered", "a nudge serves the same person")

    def test_a_running_turn_goes_first(self) -> None:
        question = self.ask(self.tube, "구독자 수를 알려 주세요.", 10)
        self.engine.answers = [{"ok": False, "busy": True}, {"ok": False, "busy": True}, every("answered", "구독자는 30명입니다.")]
        self.reply(self.tube, KPI, question)
        self.assertEqual(self.wait_told(), ["구독자는 30명입니다."])
        self.assertEqual(self.engine.looks[0]["turn_in"], ROOM)

    def test_without_a_usable_reply_the_bots_own_words_are_passed_on(self) -> None:
        question = self.ask(self.tube, "구독자 수를 알려 주세요.", 10)
        self.engine.answers = [{"ok": False, "error": "llm down"}]
        self.reply(self.tube, KPI, question)
        told = self.wait_told()
        self.assertEqual(len(self.engine.looks), 3)
        self.assertIn(KPI, told[0])
        self.assertIn("Tube", told[0])
        self.assertEqual(self.outcome(question), "relayed")
        self.quiet()

    def test_the_request_thread_says_what_was_answered(self) -> None:
        self.send(from_id=self.human, to_id="hubbot", room_id=ROOM, text="채널 수치 확인해 줘")
        self.engine.answers = [every("waiting")]
        question = self.ask(self.tube, "구독자 수를 알려 주세요.", 90)
        self.reply(self.tube, KPI, question)
        self.reply(self.tube, "수익화 조건은 아직 멉니다.")
        path = f"/api/hubbot/internal/request-thread?room_id={ROOM}&before_id="
        for text, bare in (("??", True), ("왜 답이 없어", True), ("회신 왔어?", True), ("결론은?", True), ("응", False),
                           ("왜 Egg는 멈췄어?", False), ("보고서 써줘", False), ("보고", False), ("결론", False)):
            message = self.send(from_id=self.human, to_id="hubbot", room_id=ROOM, text=text)
            thread = self.request("GET", f"{path}{message}")[1]["thread"]
            self.assertEqual(thread["bare_follow_up"], bare, text)
            if bare:
                bot = thread["asked_bots"][0]
                self.assertEqual((bot["reply"], bot["unquoted"]), (KPI, "수익화 조건은 아직 멉니다."))
                self.assertTrue(bot["untold"])
        self.assertTrue(self.request("GET", f"{path}{question}")[1]["thread"]["answer_owed"])

    def test_an_answer_the_person_has_is_not_marked_untold(self) -> None:
        self.send(from_id=self.human, to_id="hubbot", room_id=ROOM, text="채널 수치 확인해 줘")
        question = self.ask(self.tube, "구독자 수를 알려 주세요.", 90)
        self.reply(self.tube, KPI, question)
        self.wait_told()
        message = self.send(from_id=self.human, to_id="hubbot", room_id=ROOM, text="??")
        thread = self.request("GET", f"/api/hubbot/internal/request-thread?room_id={ROOM}&before_id={message}")[1]["thread"]
        self.assertFalse(thread["asked_bots"][0]["untold"])


if __name__ == "__main__":
    unittest.main()
