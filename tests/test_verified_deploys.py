"""Deploys the owner need not press for (broker/verified_deploys.ts).

A real broker with a mock engine: `/internal/verified-deploy` says what a
request lacks. What HubBot reads in one is tested in `verified_deploy.rs`.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing
from typing import Any

import tests.test_task_status_check as harness
from tests.test_hubbot_ops import _wait_for
from tests.test_one_card_per_request import Engine, OneCardTestCase

GO = {"ok": True, "go": True, "choice": "진행", "missing": []}
PERSON = {"ok": True, "go": False, "choice": "", "missing": []}
LACKS = {"ok": True, "go": False, "choice": "진행", "missing": ["review", "backup"]}
TITLE = "v1.2 배포 승인"
SUMMARY = "CI 6/6 통과, 다른 봇 검토 통과, 백업 후 배포, 문제가 있으면 v1.1로 되돌립니다."


class DeployEngine(Engine):
    def __init__(self) -> None:
        super().__init__()
        self.read: list[dict[str, Any]] = []
        self.verdict: Any = GO
        self.answer = threading.Event()
        self.answer.set()
        outer, handler = self, self.httpd.RequestHandlerClass
        original = handler.do_POST

        def do_POST(request: Any) -> None:
            if request.path != "/internal/verified-deploy":
                original(request)
                return
            outer.read.append(harness.json.loads(request.rfile.read(int(request.headers["Content-Length"])))["request"])
            outer.answer.wait(20)
            request.reply(outer.verdict)

        handler.do_POST = do_POST


class VerifiedDeploysTest(OneCardTestCase):
    engine: DeployEngine

    def setUp(self) -> None:
        super().setUp()
        self.turn("verified")

    def make_engine(self) -> DeployEngine:
        return DeployEngine()

    def turn(self, value: str) -> None:
        status, payload = self.put_config({"deploy_autonomy": value})
        self.assertEqual(status, 200, payload)

    def told(self, bot: str) -> list[str]:
        return [m["text"] for m in self.said(f"direct:{bot}") if m["to_id"] == bot]

    def deploy(self, bot: str | None = None, title: str = TITLE, summary: str = SUMMARY, **extra: Any) -> dict[str, Any]:
        return self.raise_card(bot or self.lead, title, summary, **extra)

    def settled(self, card: dict[str, Any], status: str) -> dict[str, Any]:
        return _wait_for(lambda: (row := self.approval(card))["status"] == status and row, description=f"the card to be {status}")

    def context(self) -> dict[str, Any]:
        return self.request("GET", "/api/hubbot/internal/context")[1]

    def test_a_checked_deploy_goes_and_the_bot_hears_the_terms(self) -> None:
        card = self.deploy()
        row = self.settled(card, "approved")
        self.assertEqual((row["selected_option"], row["decided_by"]), ("진행", "hubbot"))
        self.assertEqual(self.pending(), [])
        told = _wait_for(lambda: self.told(self.lead), description="the bot to hear it")
        self.assertEqual(len(told), 1)
        for part in (f"승인 완료 #{card['id']}", "선택: 진행", "묻지 않기로 한 설정", "허브봇에게 한 번 알리고"):
            self.assertIn(part, told[0])
        # It is on record as the setting's answer, not as a press.
        self.assertIn("묻지 않고 승인했어요", self.shown(card["relay_message_id"]))
        lately = self.context()["verified_deploys"]
        self.assertEqual([(entry["id"], entry["title"], entry["bot"]) for entry in lately], [(card["id"], TITLE, "Lead")])
        self.assertEqual(self.engine.read[0]["choices"], ["진행", "보류"])

    def test_hubbots_own_card_goes_as_an_answered_one(self) -> None:
        card = self.deploy("hubbot")
        self.settled(card, "approved")
        turn = _wait_for(lambda: self.engine.turns, description="HubBot's turn")[0]
        self.assertEqual(turn["approval_decision"], {
            "id": card["id"], "approved": True, "options": ["진행"], "note": False,
            "card": f"{TITLE}\n{SUMMARY}", "choices": ["진행", "보류"],
        })
        self.assertEqual(turn["sender_id"], "dashboard")

    def test_hubbot_hears_what_is_missing_before_its_card(self) -> None:
        self.engine.verdict = LACKS
        body = {"requester_id": "hubbot", "title": TITLE, "summary": "CI 6/6 통과. v1.2를 배포할까요?", "options": ["진행", "보류"]}
        status, payload = self.request("POST", "/api/approvals", body)
        self.assertEqual((status, payload["ok"]), (200, False), payload)
        for part in ("검토:", "백업:", "다시 올리면 바로 승인"):
            self.assertIn(part, payload["lacking"])
        # No card, and no line in the owner's room.
        self.assertEqual((self.pending(), self.engine.turns, self.said("direct:hubbot")), ([], [], []))
        # Still missing: now the person is asked, on the reading just made.
        read = len(self.engine.read)
        card = self.deploy("hubbot", summary="CI 6/6 통과, 검토는 아직. v1.2를 배포할까요?")
        time.sleep(0.5)
        self.assertEqual(self.pending(), [card["id"]])
        self.assertEqual(len(self.engine.read), read + 1)
        self.assertEqual(self.engine.turns, [])

    def test_what_is_missing_goes_back_once_and_then_to_the_person(self) -> None:
        self.engine.verdict = LACKS
        first = self.deploy(summary="CI 6/6 통과. v1.2를 배포할까요?")
        self.settled(first, "cancelled")
        self.assertIn("봇에게 돌려보냈어요", self.shown(first["relay_message_id"]))
        told = _wait_for(lambda: self.told(self.lead), description="the bot to hear it")
        for part in ("검토:", "백업:", "다시 올리면 바로 승인", "repeat_reason", "했다고 적지 마세요"):
            self.assertIn(part, told[0])
        self.assertNotIn("시험:", told[0])
        self.assertNotIn("되돌리기:", told[0])

        again = self.deploy(summary="CI 6/6 통과, 검토는 아직. v1.2를 배포할까요?")
        _wait_for(lambda: len(self.engine.read) == 2, description="the second look")
        time.sleep(0.5)
        self.assertEqual(self.pending(), [again["id"]])
        self.assertEqual(len(self.told(self.lead)), 1)
        # Another deploy of the same bot is a matter of its own.
        other = self.deploy(title="블로그 화면 병합", summary="첫 화면 글꼴 수정입니다")
        self.settled(other, "cancelled")

        self.engine.verdict = GO
        self.settled(self.deploy(title="블로그 화면 병합", summary="첫 화면 글꼴 수정입니다. 시험, 검토, 백업 끝"), "approved")

    def test_everything_else_waits_for_the_person(self) -> None:
        self.engine.verdict = PERSON
        asked = [self.deploy()["id"]]
        # No answer, a choice that is not on the card, and nothing at all.
        for verdict in ({"ok": False}, {**GO, "choice": "전부"}, {**GO, "choice": ""}, {}):
            self.engine.verdict = verdict
            asked.append(self.deploy(title=f"v1.{len(asked)} 배포")["id"])
        _wait_for(lambda: len(self.engine.read) == 5, description="the looks")
        self.engine.verdict = GO
        # These are not even read: no deploy, a reason to ask, a form.
        asked.append(self.deploy(title="이번 주 글감", summary="둘 가운데 무엇을 쓸까요?")["id"])
        asked.append(self.deploy(title="v3 배포", repeat_reason="첫 배포가 되돌려졌습니다")["id"])
        time.sleep(0.5)
        self.assertEqual(len(self.engine.read), 5)
        self.assertEqual(self.pending(), asked)
        self.assertEqual(self.told(self.lead), [])
        self.assertEqual(self.context()["verified_deploys"], [])

    def test_off_by_default_and_off_at_once(self) -> None:
        self.turn("ask")
        first = self.deploy()
        time.sleep(0.5)
        self.assertEqual((self.engine.read, self.pending()), ([], [first["id"]]))
        # Switched off while HubBot was reading.
        self.turn("verified")
        self.engine.answer.clear()
        second = self.deploy(title="v2 배포")
        _wait_for(lambda: self.engine.read, description="the look")
        self.turn("ask")
        self.engine.answer.set()
        time.sleep(0.5)
        self.assertEqual(self.pending(), [first["id"], second["id"]])

    def test_a_press_meanwhile_stands(self) -> None:
        self.engine.answer.clear()
        card = self.deploy()
        _wait_for(lambda: self.engine.read, description="the look")
        self.assertEqual(self.decide(card, "보류")[0], 200)
        self.engine.answer.set()
        time.sleep(0.5)
        self.assertEqual(self.approval(card)["selected_option"], "보류")
        self.assertEqual(len(self.told(self.lead)), 1)

    def test_a_bot_that_deploys_without_end_is_seen(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as db, db:
            card = self.deploy()
            self.settled(card, "approved")
            columns = [row[1] for row in db.execute("PRAGMA table_info(human_approvals)") if row[1] != "id"]
            names = ", ".join(columns)
            for _ in range(9):
                db.execute(f"INSERT INTO human_approvals ({names}) SELECT {names} FROM human_approvals WHERE id = ?", (card["id"],))
        read = len(self.engine.read)
        last = self.deploy(title="v9 배포", summary="하루 열한 번째")
        time.sleep(0.5)
        self.assertEqual((self.pending(), len(self.engine.read)), ([last["id"]], read))
        self.settled(self.deploy(self.chief, title="다른 봇의 배포", summary="처음"), "approved")
