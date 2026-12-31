"""One open card per decision, and no buttons on a card that was answered.

A real broker with a mock engine: `/internal/same-requests` says which open
requests a new one repeats, `/internal/turn` answers what HubBot is sent.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

import tests.test_task_status_check as harness
from tests.test_broker_aliases import REPO_ROOT
from tests.test_hubbot_ops import TOKEN, HubBotOpsTestCase, _wait_for

ROOM = "direct:hubbot"
BUTTONS = "[선택지]\n✅ 확인 · 바로 실행\n❌ 취소"
CARD = "🔎 실행 전 확인이 필요합니다.\n1. {act}\n\n" + BUTTONS


def ago(hours: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


def iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Engine(harness.EngineMock):
    def __init__(self) -> None:
        super().__init__()
        self.compared: list[dict[str, Any]] = []
        self.turns: list[dict[str, Any]] = []
        self.same: Any = []
        self.go = threading.Event()
        self.go.set()
        outer, handler = self, self.httpd.RequestHandlerClass
        original = handler.do_POST

        def do_POST(request: Any) -> None:
            if request.path not in ("/internal/same-requests", "/internal/turn"):
                original(request)
                return
            body = harness.json.loads(request.rfile.read(int(request.headers["Content-Length"])))
            if request.path == "/internal/turn":
                outer.turns.append(body)
                request.reply({"ok": True, "text": "알겠습니다."})
                return
            outer.compared.append(body)
            outer.go.wait(20)
            same = outer.same(body) if callable(outer.same) else outer.same
            request.reply({"ok": same is not None, "same": same or []})

        handler.do_POST = do_POST


def every(body: dict[str, Any]) -> list[int]:
    return [other["id"] for other in body["others"]]


class OneCardTestCase(HubBotOpsTestCase):
    def make_engine(self) -> Engine:
        return Engine()

    def setUp(self) -> None:
        self.engine = self.make_engine()
        self.addCleanup(self.engine.close)
        self.addCleanup(self.engine.go.set)
        self.env_overrides = {"HUBBOT_RUST_URL": self.engine.base_url, "HUBBOT_INPUT_COALESCE_MS": "0", "PEERS_APPROVAL_MERGE_RETRY_MS": "300"}
        super().setUp()
        self.human = self.create_peer("Owner", role="human")
        self.lead = self.create_peer("Lead")
        self.chief = self.create_peer("Chief")
        status, payload = self.put_config({
            "provider": "openai-compat", "base_url": f"{self.engine.base_url}/v1", "model": "mock", "api_key": "sk-test",
            "user_timezone": "Asia/Seoul",
        })
        self.assertEqual(status, 200, payload)

    def raise_card(self, bot: str, title: str, summary: str = "배포할까요?", **extra: Any) -> dict[str, Any]:
        status, payload = self.request("POST", "/api/approvals", {
            "requester_id": bot, "title": title, "summary": summary, "options": ["진행", "보류"], **extra})
        self.assertEqual(status, 201, payload)
        return payload["approval"]

    def approval(self, card: dict[str, Any] | int) -> dict[str, Any]:
        wanted = card if isinstance(card, int) else card["id"]
        status, payload = self.request("GET", "/api/approvals?limit=100")
        self.assertEqual(status, 200)
        return next(row for row in payload["approvals"] if row["id"] == wanted)

    def pending(self) -> list[int]:
        payload = self.request("GET", "/api/approvals?limit=100")[1]
        open_ids = sorted(row["id"] for row in payload["approvals"] if row["status"] == "pending")
        self.assertEqual(payload["pending_count"], len(open_ids))
        inbox = self.request("GET", "/api/inbox")[1]
        self.assertEqual(sorted(row["id"] for row in inbox["decide"]), open_ids)
        return open_ids

    def decide(self, card: dict[str, Any], choice: str = "진행", **extra: Any) -> tuple[int, Any]:
        return self.request("POST", f"/api/approvals/{card['id']}/decide", {
            "decision": "approved", "selected_option": choice, "decided_by": self.human, **extra})

    def said(self, room: str) -> list[dict[str, Any]]:
        payload = self.request("GET", f"/api/rooms/{room}/messages?limit=100")[1]
        return sorted(payload["messages"], key=lambda m: m["id"])

    def live_messages(self) -> list[dict[str, Any]]:
        """What an open web page receives from now on."""
        seen: list[dict[str, Any]] = []
        ready = threading.Event()
        stream = harness.urllib.request.urlopen(harness.urllib.request.Request(
            f"{self.base}/api/stream", headers={"Authorization": f"Bearer {TOKEN}"}), timeout=15)
        self.addCleanup(stream.close)

        def listen() -> None:
            kind = ""
            try:
                for raw in stream:
                    line = raw.decode().rstrip("\r\n")
                    if line.startswith("event:"):
                        kind = line[6:].strip()
                        ready.set()
                    elif line.startswith("data:") and kind == "message":
                        seen.append(json.loads(line[5:]))
            except (OSError, ValueError, AttributeError):
                pass

        threading.Thread(target=listen, daemon=True).start()
        self.assertTrue(ready.wait(10))
        return seen

    def shown(self, message_id: int, room: str = ROOM) -> str:
        return next(m["text"] for m in self.said(room) if m["id"] == message_id)


class ComparableTest(unittest.TestCase):
    """What is told apart before any model reads it."""

    OTHER_MONEY = [
        ("S$20", "$20"), ("$20 SGD", "$20"), ("$20 S$", "$20"), ("-$50", "$50"), ("- $50", "$50"), ("환불 -50달러", "50달러"),
        ("1억 5천만원", "2억 5천만원"), ("1억 5000원", "5000원"), ("1억 2천 3백만원", "2천 3백만원"), ("2만 5천불", "5천불"),
        ("5만+5만원", "5만원"), ("$5k", "$5"), ("$1.5M", "$1.5k"), ("$100+$100", "$100"), ("100만원+50만원", "100만원"),
        ("USD 100+50 USD", "USD 100"), ("$20 x 3", "$20"), ("$20 x 3.5", "$20 x 3"), ("3 x $20", "$20"), ("월 20달러*12개월", "월 20달러"),
        ("$100, $200", "$100, $999"), ("$100,50", "$10050"), ("$100~200", "$100"), ("$100 - $50", "$100 and $50"),
        ("USD  100 결제", "결제"), ("EUR 20", "20"), ("20 GBP", "20 USD"), ("20엔", "20원"), ("＄20", "＄30"), ("$1,000", "$100"),
        ("오만원", "육만원"), ("$50→$100", "$100→$50"),
        ("MX$20", "$20"), ("$\u200b20", "$30"), ("오 만 원", "육 만 원"), ("삼십 파운드", "사십 파운드"),
    ]
    SAME_MONEY = [
        ("월 $20, 총 $20", "월 $20"), ("$1,000 결제", "$1000 결제할까요?"), ("＄20입니다.", "$20 결제"), ("1억 5,000만 원을", "1억 5000만원"),
        ("PR 446 배포, 2시간", "배포 3건"), ("직원 3명", "직원 5명"),
    ]
    OTHER_NAMES = [("#1692 보고", "466f4afda 배포"), ("8177ab5 배포", "5ef4b97b 배포"), ("v0.8.87 배포", "0.8.88 배포"), ("0.8.87", "0.8.870"), ("#12", "#123")]
    SAME_NAMES = [("0560dd6 배포", "0560dd6f1a 배포"), ("#1701·S1-25", "#1701 검토"), ("배포", "#12 배포"), ("#1701, 8177ab5fa", "#1704 #1701")]

    def check(self, name: str, different: list[tuple[str, str]], same: list[tuple[str, str]]) -> None:
        script = (
            f"import {{ {name} }} from './broker/approval_merge.ts';"
            f"console.log(JSON.stringify({json.dumps(different + same)}.map(([a, b]) => [{name}(a, b), {name}(b, a)])));"
        )
        done = subprocess.run(["bun", "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(done.returncode, 0, done.stderr)
        for pair, answer in zip(different + same, json.loads(done.stdout), strict=True):
            self.assertEqual(answer, [pair in same] * 2, pair)

    def test_other_money_is_another_request(self) -> None:
        self.check("sameAmounts", self.OTHER_MONEY, self.SAME_MONEY)

    def test_other_items_are_another_request(self) -> None:
        self.check("sameNames", self.OTHER_NAMES, self.SAME_NAMES)


class ApprovalMergeTest(OneCardTestCase):
    def test_word_for_word_the_same_leaves_the_newest(self) -> None:
        self.engine.same = None  # Not even an answer from the model is needed.
        first = self.raise_card(self.lead, "A1 배포")
        second = self.raise_card(self.lead, "A1 배포")
        third = self.raise_card(self.lead, "A1 배포")
        self.assertEqual(self.pending(), [third["id"]])
        for old in (first, second):
            now = self.approval(old)
            self.assertEqual((now["status"], now["replaced_by"]), ("cancelled", third["id"]))

        status, payload = self.decide(first)
        self.assertEqual((status, payload["error"]), (409, "already_decided"))
        self.assertIn(f"#{third['id']}", payload["message"])
        self.assertEqual(self.pending(), [third["id"]], "the old press decided nothing")

        self.assertEqual(self.decide(third)[0], 200)
        answers = [m["text"] for m in self.said(f"direct:{self.lead}") if m["to_id"] == self.lead]
        self.assertEqual(len(answers), 1, "one answer, so one run")
        self.assertIn(f"#{first['id']}, #{second['id']}", answers[0])
        status, payload = self.decide(third)
        self.assertEqual(status, 409)
        self.assertIn("이미 답하신", payload["message"])

    def test_a_different_amount_or_text_keeps_both(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "서버 결제", "월 $20 요금제로 바꿀까요?")
        second = self.raise_card(self.lead, "서버 결제", "월 $200 요금제로 바꿀까요?")
        third = self.raise_card(self.lead, "서버 결제", "요금제를 바꿀까요?", fields=[
            {"id": "email", "label": "이메일", "type": "text", "required": True}], options=None)
        time.sleep(0.4)
        self.assertEqual(self.engine.compared, [], "money and forms are never a matter of wording")
        self.engine.same = []
        fourth = self.raise_card(self.chief, "A1 배포", "검색 수정만 배포할까요?")
        fifth = self.raise_card(self.chief, "A1 배포", "검색과 결제 수정을 배포할까요?")
        _wait_for(lambda: len(self.engine.compared) >= 1, description="a comparison")
        time.sleep(0.3)
        self.assertEqual(self.pending(), [card["id"] for card in (first, second, third, fourth, fifth)])

    def test_two_bots_with_the_same_question_get_one_answer(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "A1 배포 승인", "검색 수정 배포할까요?")
        second = self.raise_card(self.chief, "[승인] A1에 검색 수정 배포", "리드의 검색 수정을 배포해도 될까요?")
        _wait_for(lambda: self.pending() == [second["id"]], description="the older card to close")
        self.assertEqual(self.engine.compared[0]["others"][0]["title"], "A1 배포 승인")
        old = self.shown(first["relay_message_id"])
        self.assertNotIn("[선택지]", old)
        self.assertIn(f"#{second['id']}(으)로 합쳤어요", old)
        self.assertEqual([m for m in self.said(f"direct:{self.lead}") if m["to_id"] == self.lead], [], "nothing to say yet")

        self.assertEqual(self.decide(second, note="밤 10시 이후에")[0], 200)
        told = _wait_for(lambda: [m["text"] for m in self.said(f"direct:{self.lead}") if m["to_id"] == self.lead], description="the other bot to hear it")
        self.assertEqual(len(told), 1)
        for part in (f"#{first['id']}", f"#{second['id']}", "승인 · 진행 — 밤 10시 이후에", "Chief", "또 하거나 다시 여쭙지"):
            self.assertIn(part, told[0])
        self.assertIn("거기서 답하셨어요: 승인 · 진행", self.shown(first["relay_message_id"]))

    def test_doubt_or_silence_of_the_model_keeps_both(self) -> None:
        for answer in ([], None):
            self.engine.same = answer
            self.raise_card(self.lead, "A1 배포 승인", f"검색 수정 배포할까요? {answer}")
            self.raise_card(self.chief, "검색 수정 배포", f"배포해도 될까요? {answer}")
        _wait_for(lambda: len(self.engine.compared) >= 3, description="comparisons")
        time.sleep(0.3)
        self.assertEqual(len(self.pending()), 4)

    def test_the_card_pressed_during_the_comparison_is_the_one_that_stays(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "A1 배포 승인", "검색 수정 배포할까요?")
        self.engine.go.clear()
        second = self.raise_card(self.chief, "검색 수정 배포", "배포해도 될까요?")
        _wait_for(lambda: self.engine.compared, description="the comparison to start")
        result: list[Any] = []
        press = threading.Thread(target=lambda: result.append(self.decide(first)))
        press.start()
        time.sleep(0.3)
        self.assertEqual(result, [], "the press waits a moment for the comparison")
        self.engine.go.set()
        press.join(10)
        self.assertEqual(result[0][0], 200, result)
        self.assertEqual(self.approval(first)["status"], "approved")
        closed = self.approval(second)
        self.assertEqual((closed["status"], closed["replaced_by"]), ("cancelled", first["id"]))
        self.assertEqual(self.decide(second)[0], 409, "and the other card runs nothing any more")

    def test_a_slow_comparison_never_holds_the_person_up(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "A1 배포 승인", "검색 수정 배포할까요?")
        self.engine.go.clear()
        second = self.raise_card(self.chief, "검색 수정 배포", "배포해도 될까요?")
        _wait_for(lambda: self.engine.compared, description="the comparison to start")
        started = time.time()
        self.assertEqual(self.decide(second)[0], 200)
        self.assertLess(time.time() - started, 7)
        self.assertEqual(self.pending(), [first["id"]])
        self.engine.go.set()
        _wait_for(lambda: not self.pending(), description="the late comparison to close the other card")
        self.assertEqual(self.approval(first)["replaced_by"], second["id"])
        told = _wait_for(lambda: [m["text"] for m in self.said(f"direct:{self.lead}") if m["to_id"] == self.lead], description="the answer")
        self.assertIn("승인 · 진행", told[0])

    def test_a_change_request_does_not_close_the_other_card(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "A1 배포 승인", "검색 수정 배포할까요?")
        self.engine.go.clear()
        second = self.raise_card(self.chief, "검색 수정 배포", "배포해도 될까요?")
        _wait_for(lambda: self.engine.compared, description="the comparison to start")
        self.assertEqual(self.decide(second, decision="revised", selected_option=None, note="범위를 줄여서")[0], 200)
        self.engine.go.set()
        time.sleep(0.5)
        self.assertEqual(self.pending(), [first["id"]])

    def test_a_chain_of_repeats_ends_in_one_open_card(self) -> None:
        self.engine.same = every
        self.engine.go.clear()
        cards = [self.raise_card(bot, title, summary) for bot, title, summary in (
            (self.lead, "A1 배포 승인", "검색 수정 배포할까요?"),
            (self.chief, "검색 수정 배포", "배포해도 될까요?"),
            (self.lead, "A1에 검색 수정", "올려도 될까요?"))]
        _wait_for(lambda: len(self.engine.compared) >= 2, description="both comparisons under way")
        self.engine.go.set()
        last = cards[-1]["id"]
        _wait_for(lambda: self.pending() == [last], description="the newest card to stay alone")
        time.sleep(0.3)
        self.assertEqual(self.pending(), [last])
        for old in cards[:2]:
            self.assertEqual(self.approval(old)["replaced_by"], last)
            self.assertIn(f"#{last}(으)로 합쳤어요", self.shown(old["relay_message_id"]))
        told = [m["text"] for bot in (self.lead, self.chief) for m in self.said(f"direct:{bot}") if m["to_id"] == bot]
        self.assertEqual(told, [], "nobody is told that an open request was dropped")

    def test_a_press_waits_only_for_a_comparison_that_can_touch_the_card(self) -> None:
        self.engine.same = []
        first = self.raise_card(self.lead, "A1 배포 승인", "검색 수정 배포할까요?")
        self.engine.go.clear()
        self.raise_card(self.chief, "검색 수정 배포", "배포해도 될까요?")
        _wait_for(lambda: self.engine.compared, description="the comparison to start")
        newest = self.raise_card(self.lead, "키 입력", "값을 적어 주세요.", options=None, fields=[
            {"id": "email", "label": "이메일", "type": "text", "required": True}])
        started = time.time()
        self.assertEqual(self.decide(newest, decision="rejected", selected_option=None)[0], 200)
        self.assertLess(time.time() - started, 2)
        self.engine.go.set()
        self.assertEqual(self.approval(first)["status"], "pending")

    def test_open_screens_redraw_the_closed_card_when_the_other_is_answered(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "A1 배포 승인", "검색 수정 배포할까요?")
        second = self.raise_card(self.chief, "검색 수정 배포", "배포해도 될까요?")
        _wait_for(lambda: self.pending() == [second["id"]], description="the older card to close")
        seen = self.live_messages()
        self.assertEqual(self.decide(second)[0], 200)
        redrawn = _wait_for(lambda: [m for m in seen if m["id"] == first["relay_message_id"]], description="the closed card to be sent again")
        self.assertTrue(redrawn[0]["updated"])
        self.assertIn("거기서 답하셨어요: 승인 · 진행", redrawn[0]["text"])

    def test_the_other_bot_hears_that_the_open_request_was_dropped(self) -> None:
        self.engine.same = every
        self.raise_card(self.lead, "A1 배포 승인", "검색 수정 배포할까요?")
        second = self.raise_card(self.chief, "검색 수정 배포", "배포해도 될까요?")
        _wait_for(lambda: self.pending() == [second["id"]], description="the older card to close")
        self.assertEqual(self.request("POST", "/unregister", {"id": self.chief})[0], 200)
        self.assertEqual(self.pending(), [])
        told = _wait_for(lambda: [m["text"] for m in self.said(f"direct:{self.lead}") if m["to_id"] == self.lead], description="the lead to hear it")
        self.assertIn("답 없이 취소됐습니다", told[0])
        self.assertNotIn("[선택지]", self.shown(second["relay_message_id"]))

    def test_hubbot_does_not_ask_what_was_just_answered(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "주간 지표 목표값 정하기", "세 안 가운데 고를까요?")
        self.assertEqual(self.decide(first)[0], 200)
        body = {"requester_id": "hubbot", "title": "주간 지표 목표값 지정", "summary": "세 안 가운데 하나를 골라 주세요.", "options": ["진행", "보류"]}
        status, payload = self.request("POST", "/api/approvals", body)
        self.assertEqual(status, 200, payload)
        self.assertEqual((payload["already_answered"]["id"], payload["already_answered"]["answer"]), (first["id"], "승인 · 진행"))
        self.assertEqual(self.pending(), [])
        status, payload = self.request("POST", "/api/approvals", {**body, "repeat_reason": "지표가 바뀌었습니다"})
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload["approval"]["summary"].endswith("\n\n다시 여쭙는 까닭: 지표가 바뀌었습니다"), payload)
        self.assertEqual(self.request("POST", "/api/approvals", {**body, "summary": body["summary"] + "\n다시 여쭙는 까닭: 새 지표입니다"})[0], 201)

    def test_no_card_stays_behind_when_hubbot_gave_up_waiting(self) -> None:
        first = self.raise_card(self.lead, "주간 지표 목표값 정하기", "세 안 가운데 고를까요?")
        self.assertEqual(self.decide(first)[0], 200)
        self.engine.go.clear()
        body = {"requester_id": "hubbot", "title": "주간 지표 목표값 지정", "summary": "세 안 가운데 하나를 골라 주세요.", "options": ["진행", "보류"]}
        asked = len(self.engine.compared)
        request = urllib.request.Request(
            f"{self.base}/api/approvals", data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"})
        with self.assertRaises(TimeoutError):
            urllib.request.urlopen(request, timeout=1)
        self.assertEqual(len(self.engine.compared), asked + 1)
        self.engine.go.set()
        time.sleep(1)
        self.assertEqual(self.pending(), [])
        # Asked again and waited for, the same question is one card.
        self.assertEqual(self.request("POST", "/api/approvals", body)[0], 201)
        self.assertEqual(len(self.pending()), 1)

    def answers_to(self, bot: str) -> list[str]:
        return [m["text"] for m in self.said(f"direct:{bot}") if m["to_id"] == bot]

    def test_what_was_answered_is_not_asked_again(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "v0.2.8 배포 승인", "운영 서버에 v0.2.8을 배포할까요?")
        self.assertEqual(self.decide(first, note="밤 10시 이후에")[0], 200)
        self.assertEqual(len(self.answers_to(self.lead)), 1)

        # The bot itself again, then another one: each hears the answer, nothing is approved anew.
        for bot, title, words in ((self.lead, "v0.2.8 운영 배포", "이미 했으면 또 하지 말고"), (self.chief, "v0.2.8을 올려도 될까요", "Lead이(가) 맡습니다")):
            before = len(self.answers_to(bot))
            again = self.raise_card(bot, title, "v0.2.8을 배포해도 될까요?")
            _wait_for(lambda: self.pending() == [], description="the repeat to close")
            seen = next(row for row in self.engine.compared[-1]["others"] if row["id"] == first["id"])
            self.assertEqual(seen["answer"], "승인 · 진행 — 밤 10시 이후에")
            self.assertTrue(seen["answered_at"])
            closed = self.approval(again)
            self.assertEqual((closed["status"], closed["replaced_by"]), ("cancelled", first["id"]))
            told = _wait_for(lambda: self.answers_to(bot)[before:], description="the earlier answer")
            self.assertEqual(len(told), 1)
            for part in ("이미 답하신 승인", f"#{first['id']}", "승인 · 진행 — 밤 10시 이후에", words, "repeat_reason"):
                self.assertIn(part, told[0])
            self.assertIn("거기서 답하셨어요: 승인 · 진행", self.shown(again["relay_message_id"]))
            self.assertEqual(self.decide(again)[0], 409, "a late press decides nothing")

    def test_a_no_stays_a_no(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "v0.2.8 배포 승인", "운영 서버에 v0.2.8을 배포할까요?")
        self.assertEqual(self.decide(first, decision="rejected", selected_option=None)[0], 200)
        self.raise_card(self.lead, "v0.2.8 운영 배포", "v0.2.8을 배포해도 될까요?")
        _wait_for(lambda: self.pending() == [], description="the repeat to close")
        told = _wait_for(lambda: self.answers_to(self.lead)[1:], description="the earlier answer")
        self.assertIn("실행하지 마세요", told[0])

    def test_a_reason_a_change_or_a_day_puts_the_question_again(self) -> None:
        self.engine.same = every
        first = self.raise_card(self.lead, "v0.2.8 배포 승인", "운영 서버에 v0.2.8을 배포할까요?")
        self.assertEqual(self.decide(first)[0], 200)
        why = self.raise_card(self.lead, "v0.2.8 배포", "v0.2.8을 배포할까요?", repeat_reason="첫 배포가 되돌려졌습니다")
        self.assertIn("다시 여쭙는 까닭: 첫 배포가 되돌려졌습니다", self.shown(why["relay_message_id"]))
        written = self.raise_card(self.chief, "v0.2.8 배포", "v0.2.8을 배포할까요?\n다시 여쭙는 까닭: 새 서버입니다", fields=None)
        other = self.raise_card(self.lead, "v0.2.9 배포 승인", "운영 서버에 v0.2.9를 배포할까요?")
        time.sleep(0.5)
        self.assertNotIn(first["id"], [row["id"] for body in self.engine.compared for row in body["others"]])
        self.assertIn(other["id"], self.pending())
        self.assertEqual(self.approval(why)["replaced_by"], written["id"], "two open ones are still one question")

        self.sqlite_exec("UPDATE human_approvals SET decided_at = ? WHERE id = ?", (iso(ago(25)), first["id"]))
        late = self.raise_card(self.lead, "v0.2.8 재배포 승인", "운영 서버에 v0.2.8을 배포할까요?")
        time.sleep(0.5)
        self.assertEqual(self.approval(late)["status"], "pending")

    def test_a_comparison_without_an_answer_is_tried_once_more(self) -> None:
        self.engine.same = lambda body: None if len(self.engine.compared) == 1 else every(body)
        first = self.raise_card(self.lead, "A1 배포 승인", "검색 수정 배포할까요?")
        second = self.raise_card(self.chief, "검색 수정 배포", "배포해도 될까요?")
        _wait_for(lambda: self.pending() == [second["id"]], timeout=15, description="the second try to close the older card")
        self.assertEqual(self.approval(first)["replaced_by"], second["id"])


class SettledCardTest(OneCardTestCase):
    def post(self, text: str, hours_ago: float = 0, **extra: Any) -> int:
        status, payload = self.request("POST", "/api/hubbot/internal/post", {"text": text, "room_id": ROOM, **extra})
        self.assertEqual(status, 200, payload)
        self.sqlite_exec("UPDATE messages SET sent_at = ? WHERE id = ?", (iso(ago(hours_ago)), payload["message_id"]))
        return int(payload["message_id"])

    def tell(self, card_id: str, text: str, state: str, outcome: str | None = None, hours_ago: float = 0, **extra: Any) -> int:
        made = int((ago(hours_ago).timestamp() - 1) * 1000)
        status, payload = self.request("POST", "/api/hubbot/internal/confirm-cards", {"cards": [{
            "id": card_id, "room_id": ROOM, "text": text, "state": state, "outcome": outcome,
            "created_at_ms": made, "answered_at_ms": None if state == "open" else made + 1500, **extra}]})
        self.assertEqual(status, 200, payload)
        return int(payload["shown"])

    def test_an_answered_card_keeps_one_line_and_no_buttons(self) -> None:
        text = CARD.format(act="알파에게 메시지를 보냅니다")
        card = self.post(text)
        self.assertEqual(self.shown(card), text, "an open card has its buttons")
        self.assertEqual(self.tell("a", text, "done", "running"), 1)
        self.assertIn("지금 실행하고 있어요", self.shown(card))
        for outcome, words in (("ok", "실행했어요"), ("started", "끝나면 결과를"), ("failed", "실행하지 못했어요"),
                               ("partial", "일부가 실패했어요"), ("unknown", "결과를 모릅니다"), (None, "확인하셨어요.")):
            self.tell("a", text, "done", outcome)
            shown = self.shown(card)
            self.assertNotIn("[선택지]", shown)
            self.assertNotIn("바로 실행", shown)
            self.assertTrue(shown.startswith("🔎 실행 전 확인이 필요합니다.\n1. 알파에게 메시지를 보냅니다\n\n"), shown)
            self.assertIn(words, shown.splitlines()[-1])
            self.assertRegex(shown.splitlines()[-1], r"\d+월 \d+일 \d\d:\d\d에")
        # HubBot itself still reads the card as it was, and a card that ran
        # nothing can be pressed again.
        self.assertEqual(self.sqlite_one("SELECT text FROM messages WHERE id = ?", (card,))[0], text)
        self.tell("a", text, "open")
        self.assertEqual(self.shown(card), text)

    def test_a_card_answered_before_its_message_is_stored_has_no_buttons(self) -> None:
        text = CARD.format(act="알파에게 메시지를 보냅니다")
        self.assertEqual(self.tell("early", text, "done", "ok"), 0, "no message to show yet")
        card = self.post(text)
        self.assertIn("확인하셔서 실행했어요", self.shown(card))
        # The state is this message's alone: the same words again are a new card.
        self.assertIn("[선택지]", self.shown(self.post(text)))
        self.assertIn("실행했어요", self.shown(card))

    def test_the_same_words_on_two_cards_are_told_apart(self) -> None:
        text = CARD.format(act="알파에게 메시지를 보냅니다")
        first = self.post(text, hours_ago=2)
        second = self.post(text, hours_ago=1)
        self.tell("a", text, "done", "ok", hours_ago=2)
        self.assertNotIn("[선택지]", self.shown(first))
        self.assertIn("[선택지]", self.shown(second))
        self.tell("b", text, "cancelled", hours_ago=1)
        self.assertIn("취소하셨어요", self.shown(second))
        self.assertIn("실행했어요", self.shown(first))

    def test_a_retry_has_its_own_buttons_and_loses_them_too(self) -> None:
        report = "❌ 확인된 1건 실행에 실패했습니다. (성공 0건 · 실패 1건)\n\n1. 보내기\n막힘"
        text = f"{report}\n\n실패한 일은 아래에서 다시 시도할 수 있습니다.\n\n[선택지]\n🔁 다시 시도\n❌ 취소"
        card = self.post(text)
        self.tell("r", text, "done", "ok")
        shown = self.shown(card)
        self.assertTrue(shown.startswith(report), shown)
        self.assertNotIn("다시 시도", shown)

    def test_old_cards_in_the_history_have_no_buttons(self) -> None:
        text = CARD.format(act="알파에게 메시지를 보냅니다")
        pressed, declined, left = (self.post(text, hours_ago=at) for at in (100, 90, 80))
        for card, words, at in ((pressed, "✅ 확인 · 바로 실행", 99), (declined, "❌ 취소", 89)):
            status, reply = self.request("POST", "/api/messages", {
                "from_id": self.human, "to_id": "hubbot", "room_id": ROOM, "text": words, "reply_to_id": card})
            self.assertEqual(status, 201, reply)
            self.sqlite_exec("UPDATE messages SET sent_at = ? WHERE id = ?", (iso(ago(at)), reply["id"]))
        self.assertIn("확인하셨어요", self.shown(pressed))
        self.assertIn("취소하셨어요", self.shown(declined))
        self.assertIn("하루가 지나 닫혔어요", self.shown(left))
        for card in (pressed, declined, left):
            self.assertNotIn("[선택지]", self.shown(card))

    def test_other_choices_stay(self) -> None:
        menu = "무엇을 볼까요?\n\n[선택지]\n봇 현황\n업무 현황"
        self.assertEqual(self.shown(self.post(menu, hours_ago=100)), menu)
        quoted = "카드에 '실행 전 확인이 필요합니다'라고 떴어요.\n\n[선택지]\n네\n아니오"
        self.assertEqual(self.shown(self.post(quoted, hours_ago=100)), quoted)

    def test_an_answered_approval_shows_the_answer(self) -> None:
        self.engine.same = []
        card = self.raise_card(self.lead, "A1 배포")
        relay = card["relay_message_id"]
        self.assertIn("[선택지]", self.shown(relay))
        self.assertEqual(self.decide(card)[0], 200)
        shown = self.shown(relay)
        self.assertNotIn("[선택지]", shown)
        self.assertRegex(shown, r"✅ \d+월 \d+일 \d\d:\d\d에 승인하셨어요: 진행$")
        declined = self.raise_card(self.lead, "B2 배포")
        self.assertEqual(self.decide(declined, decision="rejected", selected_option=None)[0], 200)
        self.assertRegex(self.shown(declined["relay_message_id"]), r"❌ .*거절하셨어요\.$")


if __name__ == "__main__":
    unittest.main()
