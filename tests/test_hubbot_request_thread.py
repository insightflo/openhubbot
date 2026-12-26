"""HubBot reads a person's request back from the room.

Replays the shape of a real conversation: a status question, its answer, an
ack, confirmed work, a stream of bot results and cards, then "so?". By then the
question has left the 24-line history window, so the broker must supply it.
"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_hubbot_room_routing_239 as routing  # noqa: E402

_iso = routing._iso

ROOM = "direct:hubbot"
QUESTION = "전체 잘 돌아 가고 있어?"
ANSWER = "네, 정상 가동 중입니다. 구버전 봇과 미등록 에이전트 정리가 남았습니다."
CARD = "🔎 실행 전 확인이 필요합니다.{total}\n{action}\n\n[선택지]\n✅ 확인 · 바로 실행\n❌ 취소"


class HubBotRequestThreadTests(unittest.TestCase):
    # The live-broker harness, without that file's own tests.
    _harness = routing.HubBotRoomRouting239Tests
    _req = _harness._req
    _sql = _harness._sql
    _stop = _harness._stop
    _create_human = _harness._create_human
    _create_bot = _harness._create_bot
    _seed_message = _harness._seed_message
    _poll_until = _harness._poll_until
    tearDown = _harness.tearDown

    def setUp(self) -> None:
        self._harness.setUp(self)
        self.start = datetime.now(timezone.utc) - timedelta(minutes=130)
        self.human = self._create_human("Asker")
        self.alpha = self._create_bot("Alpha", pid=7101)
        self.beta = self._create_bot("Beta", pid=7102)

    def _at(self, minute: float) -> str:
        return _iso(self.start + timedelta(minutes=minute))

    def _say(self, minute: float, text: str) -> int:
        return self._seed_message(
            from_id=self.human, to_id="hubbot", room_id=ROOM, text=text, sent_at=self._at(minute),
        )

    def _hub(self, minute: float, text: str) -> int:
        return self._seed_message(
            from_id="hubbot", to_id=self.human, room_id=ROOM, text=text, sent_at=self._at(minute),
        )

    def _ask_bot(self, minute: float, bot: str, source: str | None = ROOM) -> int:
        return self._seed_message(
            from_id="hubbot", to_id=bot, room_id=f"direct:{bot}", text="사용 여부 확인",
            sent_at=self._at(minute), source_room_id=source,
        )

    def _bot_says(self, minute: float, bot: str, text: str) -> int:
        return self._seed_message(
            from_id=bot, to_id="hubbot", room_id=f"direct:{bot}", text=text, sent_at=self._at(minute),
        )

    def _thread(self, before_id: int = 0, room: str = ROOM) -> dict | None:
        status, payload = self._req(
            "GET", f"/api/hubbot/internal/request-thread?room_id={room}&before_id={before_id}",
        )
        self.assertEqual(status, 200, payload)
        return payload["thread"]

    def _replay(self) -> dict[str, int]:
        ids: dict[str, int] = {}
        self._say(-20, "어제 보고서 링크 다시 보내 줘")
        ids["question"] = self._say(0, QUESTION)
        self._hub(1, "가동 현황을 한 번에 확인하겠습니다.")
        self._hub(2, ANSWER)
        self._say(21, "응")
        self._hub(25, CARD.format(total="", action="Alpha에게 상태를 확인합니다"))
        self._say(26, "✅ 확인 · 바로 실행")
        self._hub(26.1, "✅ 확인된 1건을 모두 실행했습니다. (성공 1건)")
        ids["ask_alpha"] = self._ask_bot(26.2, self.alpha)
        ids["ask_beta"] = self._ask_bot(26.3, self.beta)
        self._bot_says(32, self.alpha, "5개 모두 사용하지 않습니다.")
        self._sql("UPDATE messages SET reply_to_id = ? WHERE text = ?", (ids["ask_alpha"], "5개 모두 사용하지 않습니다."))
        # Beta's own signal is not an answer to what it was asked.
        self._bot_says(40, self.beta, "정기 확인 종료 예정")
        for step in range(22):
            self._hub(33 + step, f"정리 결과 {step + 1}번째 소식입니다.")
        self._say(58, "✅ [승인 완료 #7] 선택: 4개 등록 (추천)\n[응답 JSON] {\"selected_option\":\"4개 등록\"}")
        self._hub(59, CARD.format(total=" (총 4건 일괄 실행)", action="1. 'Mac'의 하위 에이전트 'agent-1'을 새 봇으로 등록합니다\n   역할: ops"))
        ids["card"] = self._hub(66, CARD.format(total=" (총 4건 일괄 실행)", action="1. 'Mac'의 하위 에이전트 'agent-1'을 새 봇으로 등록합니다\n   역할: assistant"))
        ids["so"] = self._say(129, "응? 그래서 결론이?")
        return ids

    def test_so_refers_to_the_question_that_left_the_history_window(self) -> None:
        ids = self._replay()
        newest = [row[0] for row in self._sql(
            "SELECT text FROM messages WHERE room_id = ? AND id < ? ORDER BY id DESC LIMIT 24",
            (ROOM, ids["so"]),
        )]
        self.assertNotIn(QUESTION, newest, "the replay must reproduce the lost question")

        thread = self._thread(ids["so"])
        self.assertIsNotNone(thread)
        current = [ask for ask in thread["asks"] if ask["current"]]
        self.assertEqual([ask["text"] for ask in current], [QUESTION])
        self.assertNotIn("그래서 결론이", str(thread["asks"]), "the turn's own row is not part of its past")
        self.assertIn("✅ [승인 완료 #7] 선택: 4개 등록 (추천)", [ask["text"] for ask in thread["asks"]])
        self.assertNotIn("응답 JSON", str(thread["asks"]))
        self.assertEqual(thread["first_answer"]["text"], ANSWER)

    def test_only_cards_nobody_pressed_are_open_and_a_restaged_one_counts_once(self) -> None:
        ids = self._replay()
        cards = self._thread(ids["so"])["unconfirmed"]
        self.assertEqual([card["id"] for card in cards], [ids["card"]], cards)
        self.assertTrue(cards[0]["expired"])
        self.assertIn("등록합니다", cards[0]["text"])
        self.assertNotIn("실행 전 확인", cards[0]["text"])
        self.assertNotIn("역할", cards[0]["text"])

    def test_only_the_person_a_card_was_shown_to_can_answer_it(self) -> None:
        guest = self._create_human("Guest")
        self._say(0, QUESTION)
        self._hub(1, CARD.format(total="", action="⚠️ 정책상 제외된 작업 1건은 건너뜁니다\nBeta에게 메시지를 보냅니다"))
        self._seed_message(from_id=guest, to_id="hubbot", room_id=ROOM, text="네", sent_at=self._at(2))
        self.assertEqual([card["text"] for card in self._thread()["unconfirmed"]], ["Beta에게 메시지를 보냅니다"])
        self._say(3, "확인")
        self.assertEqual(self._thread()["unconfirmed"], [])

    def test_a_late_reply_still_finds_its_request_behind_many_messages(self) -> None:
        self._say(0, QUESTION)
        self._hub(1, ANSWER)
        outreach = self._ask_bot(2, self.alpha)
        rows = [("hubbot", self.human, f"소식 {i}", self._at(3 + i / 10), ROOM) for i in range(450)]
        for start in range(0, len(rows), 90):
            chunk = rows[start:start + 90]
            self._sql(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_kind, attachments, room_id) VALUES "
                + ", ".join(["(?, ?, ?, ?, 1, 'peer', '[]', ?)"] * len(chunk)),
                tuple(value for row in chunk for value in row),
            )
        thread = self._thread(outreach)
        self.assertEqual([ask["text"] for ask in thread["asks"]], [QUESTION])
        self.assertEqual(thread["last_answer"]["text"], "소식 449")

    def test_bots_asked_for_the_request_show_who_still_owes_an_answer(self) -> None:
        ids = self._replay()
        # HubBot's answer to a bot's own signal carries no origin room.
        self._ask_bot(120, self._create_bot("Gamma", pid=7103), source=None)
        bots = {bot["bot_id"]: bot["replied_at"] for bot in self._thread(ids["so"])["asked_bots"]}
        self.assertEqual(set(bots), {self.alpha, self.beta})
        self.assertIsNotNone(bots[self.alpha])
        self.assertIsNone(bots[self.beta])

    def test_a_bots_own_signal_is_not_taken_for_the_answer_it_owes(self) -> None:
        self._say(125, QUESTION)
        outreach = self._ask_bot(126, self.alpha)
        # Long unanswered, so the signal below cannot pass for a reply.
        self._sql("UPDATE messages SET sent_at = ? WHERE id = ?", (self._at(65), outreach))
        send = lambda body: self._req("POST", "/api/messages", {"from_id": self.alpha, "to_id": "hubbot", **body})  # noqa: E731
        status, sent = send({"text": "정기 확인 종료 예정"})
        self.assertEqual(status, 201, sent)
        self.assertIsNone(self._thread()["asked_bots"][0]["replied_at"])
        status, sent = send({"text": "5개 모두 사용하지 않습니다.", "reply_to_id": outreach})
        self.assertEqual(status, 201, sent)
        self.assertIsNotNone(self._thread()["asked_bots"][0]["replied_at"])

    def test_a_reply_leads_back_to_the_request_it_answers_not_to_a_newer_one(self) -> None:
        ids = self._replay()
        self._say(129.5, "내일 회의 자료 목록 정리해 줘")
        thread = self._thread(ids["ask_alpha"])
        self.assertEqual([ask["text"] for ask in thread["asks"] if ask["current"]], [QUESTION])
        self.assertEqual(
            [ask["text"] for ask in self._thread()["asks"] if ask["current"]],
            ["내일 회의 자료 목록 정리해 줘"],
        )

    def test_no_recent_request_or_foreign_room_yields_nothing(self) -> None:
        self._hub(1, "자동 점검 소식입니다.")
        self.assertIsNone(self._thread())
        status, _ = self._req("GET", f"/api/hubbot/internal/request-thread?room_id=direct:{self.alpha}")
        self.assertEqual(status, 400)

    def test_bot_report_forwards_the_outreach_it_answers(self) -> None:
        outreach = self._seed_message(
            from_id="hubbot", to_id=self.alpha, room_id=f"direct:{self.alpha}", text="사용 여부 확인",
            source_room_id=ROOM,
        )
        status, sent = self._req(
            "POST", "/api/messages",
            {"from_id": self.alpha, "to_id": "hubbot", "text": "5개 모두 사용하지 않습니다.", "reply_to_id": outreach},
        )
        self.assertEqual(status, 201, sent)
        report = self._poll_until(lambda: self.stub.bot_reports())[-1]
        self.assertEqual(report["origin_room_id"], ROOM)
        self.assertEqual(report["origin_outreach_id"], outreach)

        # A later status question asks for a quoted reply, so an unquoted one
        # still answers the person's request.
        gamma = self._create_bot("Gamma", pid=7104)
        asked = self._seed_message(
            from_id="hubbot", to_id=gamma, room_id=f"direct:{gamma}", text="사용 여부 확인", source_room_id=ROOM,
        )
        self._seed_message(
            from_id="hubbot", to_id=gamma, room_id=f"direct:{gamma}", text="[업무 확인 요청 · #3 다른 업무]\n끝났나요?",
        )
        status, sent = self._req(
            "POST", "/api/messages", {"from_id": gamma, "to_id": "hubbot", "text": "4개는 매일 씁니다."},
        )
        self.assertEqual(status, 201, sent)
        report = self._poll_until(
            lambda: [item for item in self.stub.bot_reports() if item["bot_id"] == gamma]
        )[-1]
        self.assertEqual((report["origin_room_id"], report["origin_outreach_id"]), (ROOM, asked))

        # A signal the bot sends on its own leads back to nobody.
        self._ask_bot(129, self.beta, source=None)
        status, sent = self._req(
            "POST", "/api/messages", {"from_id": self.beta, "to_id": "hubbot", "text": "정기 확인 종료 예정"},
        )
        self.assertEqual(status, 201, sent)
        report = self._poll_until(
            lambda: [item for item in self.stub.bot_reports() if item["bot_id"] == self.beta]
        )[-1]
        self.assertIsNone(report["origin_room_id"])
        self.assertIsNone(report["origin_outreach_id"])


if __name__ == "__main__":
    unittest.main()
