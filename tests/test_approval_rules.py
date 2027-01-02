"""HubBot's own approval cards under a rule of the owner (broker/approval_rules.ts).

A real broker with a mock engine: `/internal/rule-for-request` says which rule
covers a request, `/internal/approval-answered` is told what the owner answered.
What HubBot makes of them is tested in `approval_rules.rs` and
`engine_approval_rules_tests.rs`.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import closing, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tests.test_broker_aliases import REPO_ROOT
from tests.test_hubbot_ops import _wait_for
from tests.test_one_card_per_request import Engine, OneCardTestCase

WORDS = "담당 봇이 마쳤다고 보고한 조사 업무를 완료로 바꾸기"
TITLE = "조사 업무 완료 확인"
SUMMARY = "담당 봇이 보고서를 냈습니다. 완료로 바꿀까요?"
PATHS = ("/internal/rule-for-request", "/internal/approval-answered", "/internal/act-by-rule")


class RulesEngine(Engine):
    def __init__(self) -> None:
        super().__init__()
        self.read: list[dict[str, Any]] = []
        self.told: list[dict[str, Any]] = []
        self.acted: list[dict[str, Any]] = []
        # A HubBot from before the rules has no such path.
        self.old = False
        self.act = threading.Event()
        self.act.set()
        self.verdict: Any = None
        self.answer = threading.Event()
        self.answer.set()
        outer, handler = self, self.httpd.RequestHandlerClass
        original = handler.do_POST

        def do_POST(request: Any) -> None:
            if request.path not in PATHS:
                original(request)
                return
            body = json.loads(request.rfile.read(int(request.headers["Content-Length"])))
            if request.path == PATHS[1]:
                outer.told.append(body)
                request.reply({"ok": True})
                return
            if request.path == PATHS[2]:
                if outer.old:
                    request.send_error(404)
                    return
                outer.acted.append(body)
                outer.act.wait(20)
                with suppress(BrokenPipeError):  # The hub may be gone by now.
                    request.reply({"ok": True, "text": "완료로 바꿨습니다."})
                return
            outer.read.append(body)
            outer.answer.wait(20)
            request.reply(outer.verdict or {"ok": True, "rule": body["rules"][0]["id"], "choice": "진행"})

        handler.do_POST = do_POST


class ApprovalRulesTest(OneCardTestCase):
    engine: RulesEngine

    def make_engine(self) -> RulesEngine:
        return RulesEngine()

    def sql(self, statement: str, *values: Any) -> None:
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute(statement, values)

    def message(self, from_id: str, to_id: str, text: str, seconds: int) -> int:
        at = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            return int(db.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, room_id) VALUES (?, ?, ?, ?, 'direct:hubbot')",
                (from_id, to_id, text, at)).lastrowid or 0)

    def store(self, names: str, bots: list[str], words: str = WORDS) -> tuple[int, dict[str, Any]]:
        """HubBot's card, the owner's press on it, and HubBot storing the rule."""
        self.message("hubbot", self.human, f"🔎 실행 전 확인이 필요합니다.\n1. 앞으로 묻지 않기: {words}\n"
                     f"일의 종류: 승인 카드 승인하기\n대상 봇: {names}\n\n[선택지]\n✅ 확인", 60)
        press = self.message(self.human, "hubbot", "✅ 확인 · 바로 실행", 1)
        return self.request("POST", "/api/hubbot/rules", {
            "actor": "hubbot", "by": "hubbot", "tool": "approve_request", "words": words, "bot_ids": bots,
            "ceo_confirm_message_id": press})

    def accept(self) -> int:
        status, payload = self.store("허브봇", ["hubbot"])
        self.assertEqual(status, 201, payload)
        return payload["rule"]["id"]

    def ask(self, bot: str | None = None, title: str = TITLE, summary: str = SUMMARY, **extra: Any) -> dict[str, Any]:
        return self.raise_card(bot or "hubbot", title, summary, **extra)

    def settled(self, card: dict[str, Any], status: str = "approved") -> dict[str, Any]:
        return _wait_for(lambda: (row := self.approval(card))["status"] == status and row, description=f"the card to be {status}")

    def test_a_request_under_an_accepted_rule_goes_without_ringing(self) -> None:
        rule = self.accept()
        card = self.ask()
        row = self.settled(card)
        self.assertEqual((row["selected_option"], row["decided_by"]), ("진행", "hubbot"))
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.engine.read[0]["rules"], [{"id": rule, "words": WORDS}])
        self.assertEqual(self.engine.read[0]["request"]["title"], TITLE)
        # HubBot hears that a rule answered, so it stands for nothing beyond the card.
        turn = _wait_for(lambda: self.engine.acted, description="HubBot's act")[0]
        self.assertEqual((turn["approval_decision"]["id"], turn["approval_decision"]["by_rule"]), (card["id"], rule))
        for part in (f"승인 완료 #{card['id']}", "선택: 진행", f"규칙 {rule}번", WORDS):
            self.assertIn(part, turn["text"])
        self.assertIn(f"규칙 {rule}번", self.shown(card["relay_message_id"]))
        lately = self.request("GET", "/api/hubbot/internal/context")[1]["ruled_approvals"]
        self.assertEqual([(entry["id"], entry["title"], entry["bot"], entry["rule"]) for entry in lately], [(card["id"], TITLE, "허브봇", rule)])
        listed = self.request("GET", "/api/hubbot/rules")[1]["rules"][0]
        self.assertEqual((listed["kind"], listed["used_count"]), ("승인 카드 승인하기", 1))
        # An answer by a rule is no habit of the owner's, and no turn of theirs.
        time.sleep(0.3)
        self.assertEqual((self.engine.told, self.engine.turns), ([], []))

    def last_words(self) -> str:
        return self.rows("SELECT text FROM messages WHERE from_id = 'hubbot' ORDER BY id DESC LIMIT 1")[0][0]

    def rows(self, query: str, *values: Any) -> list[Any]:
        with closing(sqlite3.connect(self.db_path)) as db:
            return db.execute(query, values).fetchall()

    def unheard(self) -> list[Any]:
        return self.rows("SELECT to_id, delivered, room_id FROM messages WHERE from_id = 'hubbot' AND text LIKE '%승인했지만%'")

    def test_an_act_whose_end_nobody_heard_is_told_once(self) -> None:
        self.accept()
        heard = self.ask()
        _wait_for(lambda: "완료로 바꿨습니다" in self.last_words(), description="the first act")
        # The hub stops while HubBot is at it: approved, and nobody knows whether it is done.
        self.engine.act.clear()
        self.addCleanup(self.engine.act.set)
        card = self.ask(title=f"{TITLE} 둘")
        _wait_for(lambda: len(self.engine.acted) == 2, description="the second act to begin")
        self._stop_broker()
        self.engine.act.set()
        self.assertEqual(self.unheard(), [])
        self._start_broker()
        # Unread, to the owner, and only about that card.
        _wait_for(self.unheard, description="the word about it")
        self.assertEqual(self.unheard(), [(self.human, 0, "direct:hubbot")])
        for part in (f"#{card['id']}", "끝났는지 확인하지 못했습니다"):
            self.assertIn(part, self.last_words())
        self.assertNotIn(f"#{heard['id']}을", self.last_words())
        # Another start says nothing more, and nothing was run again.
        self._stop_broker()
        # Stopped between the answer and the hub's own line about it.
        self.sql("DELETE FROM messages WHERE text LIKE ?", f"✅ [승인 완료 #{heard['id']}]%")
        self.sql("DELETE FROM messages WHERE text LIKE '완료로 바꿨습니다%'")
        self.sql("UPDATE human_approvals SET rule_execution_status = 'pending' WHERE id = ?", heard["id"])
        for _ in range(2):
            self._start_broker()
            _wait_for(lambda: len(self.unheard()) == 2, description="the word about the first")
            time.sleep(0.3)
            self.assertEqual(len(self.unheard()), 2)
            self._stop_broker()
        self._start_broker()
        self.assertEqual(len(self.engine.acted), 2)

    def test_a_hubbot_rolled_back_after_the_reading_runs_nothing(self) -> None:
        rule = self.accept()
        self.engine.old = True
        card = self.ask()
        self.settled(card)
        _wait_for(lambda: "실행하지 못했습니다" in self.last_words(), description="the word that nothing ran")
        for part in (f"규칙 {rule}번", f"#{card['id']}", "아직 하지 않은 일"):
            self.assertIn(part, self.last_words())
        # The old one hears of it in no way that reads as the owner's yes.
        self.assertEqual((self.engine.acted, self.engine.turns), ([], []))
        self.request("POST", "/api/messages", {"from_id": self.human, "to_id": "hubbot", "text": "지금 상태 알려 주세요"})
        turn = _wait_for(lambda: self.engine.turns, description="the owner's own turn")[0]
        self.assertIsNone(turn["approval_decision"])
        self.assertNotIn("승인 완료", json.dumps([line for line in turn["history"] if line["role"] == "user"], ensure_ascii=False))

    def test_everything_else_waits_for_the_owner(self) -> None:
        first = self.ask(title="규칙이 없을 때")
        rule = self.accept()
        asked = [first["id"]]
        for number, verdict in enumerate((
            {"ok": True, "rule": None}, {"ok": False, "rule": rule, "choice": "진행"}, {"ok": True, "rule": rule + 1, "choice": "진행"},
            {"ok": True, "rule": rule, "choice": "전부"}, {"ok": True, "rule": rule, "choice": ""})):
            self.engine.verdict = verdict
            asked.append(self.ask(title=f"{TITLE} {number}")["id"])
        _wait_for(lambda: len(self.engine.read) == 5, description="the readings")
        self.engine.verdict = None
        # Not even read: another bot, a reason to ask again, a form, several choices.
        asked.append(self.ask(self.chief, title="다른 봇")["id"])
        asked.append(self.ask(title="까닭이 있는 것", repeat_reason="처음 것이 되돌려졌습니다")["id"])
        asked.append(self.ask(title="양식", options=None, fields=[{"id": "when", "label": "언제", "type": "text"}])["id"])
        asked.append(self.ask(title="여럿 고르기", multi_select=True)["id"])
        time.sleep(0.5)
        self.assertEqual(len(self.engine.read), 5)
        self.assertEqual(self.pending(), asked)

    def test_a_plan_of_the_company_is_the_owners(self) -> None:
        self.accept()
        self.engine.answer.clear()
        card = self.ask()
        with closing(sqlite3.connect(self.db_path)) as db:
            needed = [(name, kind) for _, name, kind, notnull, default, key in db.execute("PRAGMA table_info(company_cycles)")
                      if notnull and default is None and not key and name != "card_json"]
        names = [name for name, _ in needed]
        self.sql(f"INSERT INTO company_cycles ({', '.join([*names, 'card_json'])}) VALUES ({', '.join('?' * (len(names) + 1))})",
                 *[1 if "INT" in kind.upper() else "2027-01-02T00:00:00.000Z" for _, kind in needed], json.dumps({"id": card["id"]}))
        self.engine.answer.set()
        self.settled(self.ask(title="다른 것"))
        self.assertEqual(self.pending(), [card["id"]])
        self.assertEqual(self.decide(card)[0], 200)
        time.sleep(0.3)
        self.assertEqual(self.engine.told, [])

    def test_a_rule_switched_off_while_it_is_read_counts_for_nothing(self) -> None:
        rule = self.accept()
        self.engine.answer.clear()
        card = self.ask()
        _wait_for(lambda: self.engine.read, description="the reading")
        self.assertEqual(self.request("PATCH", f"/api/hubbot/rules/{rule}", {"enabled": False})[0], 200)
        self.engine.answer.set()
        time.sleep(0.5)
        self.assertEqual(self.pending(), [card["id"]])
        self.ask(title="꺼진 뒤")
        time.sleep(0.3)
        self.assertEqual(len(self.engine.read), 1)

    def test_a_press_meanwhile_stands(self) -> None:
        self.accept()
        self.engine.answer.clear()
        card = self.ask()
        _wait_for(lambda: self.engine.read, description="the reading")
        self.assertEqual(self.decide(card, "보류")[0], 200)
        self.engine.answer.set()
        time.sleep(0.5)
        self.assertEqual(self.approval(card)["selected_option"], "보류")

    def test_a_bot_that_asks_without_end_is_seen(self) -> None:
        self.accept()
        card = self.ask()
        self.settled(card)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            names = ", ".join(row[1] for row in db.execute("PRAGMA table_info(human_approvals)") if row[1] != "id")
            for _ in range(9):
                db.execute(f"INSERT INTO human_approvals ({names}) SELECT {names} FROM human_approvals WHERE id = ?", (card["id"],))
        read = len(self.engine.read)
        last = self.ask(title="열한 번째")
        time.sleep(0.5)
        self.assertEqual((self.pending(), len(self.engine.read)), ([last["id"]], read))

    def test_many_at_once_do_not_get_round_the_limit(self) -> None:
        self.accept()
        self.engine.answer.clear()
        cards = [self.ask(title=f"한꺼번에 {number}", summary=f"{number}번 일") for number in range(13)]
        _wait_for(lambda: len(self.engine.read) == 13, description="the readings")
        self.engine.answer.set()
        _wait_for(lambda: len(self.pending()) == 3, description="ten to go")
        time.sleep(0.5)
        self.assertEqual(len(self.pending()), 3, [card["id"] for card in cards])

    def test_an_answer_after_the_card_rang_counts_for_nothing(self) -> None:
        script = """
import { Database } from "bun:sqlite";
import { createApprovalRules } from "./broker/approval_rules.ts";
const db = new Database(":memory:");
db.run("CREATE TABLE company_cycles (card_json TEXT)");
db.run(`CREATE TABLE human_approvals (id INTEGER, requester_id TEXT, title TEXT, summary TEXT, status TEXT, options_json TEXT,
  fields_json TEXT, multi_select INTEGER, vault_lease_meta_json TEXT, by_setting TEXT, decided_at TEXT, created_at TEXT, source_room_id TEXT)`);
for (const id of [1, 2]) db.run("INSERT INTO human_approvals (id, requester_id, title, summary, status, options_json) VALUES (?, 'bot', 't', 's', 'pending', '[]')", [id]);
const approved = [];
let ready = true;
const rules = createApprovalRules({
  db, isReady: () => ready, rules: () => [{ id: 3, words: "w" }], used: () => {},
  askHubBot: async () => { await Bun.sleep(60); return { rule: 3, choice: "" }; },
  tellHubBot: async () => {}, compared: async () => {}, approve: (id) => { approved.push(id); return true; },
  isHubBot: () => true, redact: (text) => text, localTime: (at) => at,
});
await rules.reading(1, 10);
await Bun.sleep(120);
const second = rules.reading(2, 1000);
ready = false;
await second;
ready = true;
await rules.reading(2, 1000);
console.log(JSON.stringify(approved));
"""
        path = self.tmp_script(script)
        done = subprocess.run(["bun", "run", str(path)], cwd=REPO_ROOT, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "[2]"), done.stderr)

    def tmp_script(self, source: str) -> Path:
        handle = tempfile.NamedTemporaryFile("w", suffix=".ts", delete=False, encoding="utf-8")
        self.addCleanup(os.unlink, handle.name)
        with handle:
            handle.write(source.replace("./broker/", f"{REPO_ROOT}/broker/"))
        return Path(handle.name)

    def test_only_hubbots_own_cards_can_have_a_rule(self) -> None:
        for names, bots in (("Lead", [self.lead]), ("Lead", ["hubbot"]), ("정하지 않음", []), ("허브봇, Lead", ["hubbot", self.lead])):
            self.assertEqual(self.store(names, bots)[0] // 100, 4, names)
        self.accept()
        listed = self.request("GET", "/api/hubbot/rules")[1]["rules"][0]
        self.assertEqual(listed["bots"], [{"id": "hubbot", "name": "허브봇"}])
        # And no other kind of rule may name HubBot.
        press = self.message(self.human, "hubbot", "✅ 확인 · 바로 실행", 0)
        status, payload = self.request("POST", "/api/hubbot/rules", {
            "actor": "hubbot", "by": "hubbot", "tool": "send_message_to_bot", "words": WORDS, "bot_ids": ["hubbot"], "ceo_confirm_message_id": press})
        self.assertEqual(status // 100, 4, payload)

    def test_hubbot_hears_what_the_owner_answers_again_and_again(self) -> None:
        first = self.ask(title="조사 업무 1번 완료 확인")
        self.decide(first)
        no = self.ask(title="조사 업무 2번 완료 확인")
        self.request("POST", f"/api/approvals/{no['id']}/decide", {"decision": "rejected", "decided_by": self.human})
        self.decide(self.ask(self.chief, title="다른 봇의 일"))
        time.sleep(0.3)
        self.assertEqual(self.engine.told, [])
        old = self.ask(title="조사 업무 3번 완료 확인")
        self.decide(old)
        _wait_for(lambda: self.engine.told, description="HubBot to hear of the third")
        self.sql("UPDATE human_approvals SET decided_at = '2026-01-01T00:00:00.000Z' WHERE id = ?", old["id"])
        self.engine.told.clear()
        last = self.ask(title="조사 업무 4번 완료 확인")
        self.decide(last)
        told = _wait_for(lambda: self.engine.told, description="HubBot to hear of the last")[0]
        self.assertEqual((told["person"], told["bot"], told["request"]["id"], told["request"]["yes"], told["request"]["picked"]),
                         (self.human, "hubbot", last["id"], True, "진행"))
        self.assertEqual([(row["id"], row["yes"]) for row in told["earlier"]], [(no["id"], False), (first["id"], True)])
        # The web board presses without a name; the owner's own cards carry one.
        self.engine.told.clear()
        self.request("POST", f"/api/approvals/{self.ask(title='웹에서 누른 것')['id']}/decide",
                     {"decision": "approved", "selected_option": "진행", "decided_by": "dashboard"})
        told = _wait_for(lambda: self.engine.told, description="HubBot to hear of the press on the web")[0]
        self.assertEqual(told["person"], self.human)
        # Words of their own are no plain yes.
        self.engine.told.clear()
        self.decide(self.ask(title="조사 업무 5번 완료 확인"), note="이번만 그렇게 하세요")
        told = _wait_for(lambda: self.engine.told, description="HubBot to hear it")[0]
        self.assertFalse(told["request"]["yes"])

    def test_unheard_older_than_three_days_is_still_reported_once(self) -> None:
        rule = self.accept()
        self.engine.act.clear()
        self.addCleanup(self.engine.act.set)
        card = self.ask(title="닷새 전 규칙 승인")
        _wait_for(lambda: len(self.engine.acted) == 1, description="the act to begin")
        before = self.approval(card)
        self.assertEqual(
            (before["status"], before["by_setting"], before["rule_execution_status"]),
            ("approved", f"ask_rule:{rule}", "pending"),
        )
        self._stop_broker()
        self.engine.act.set()
        five_days_ago = (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.sql("UPDATE human_approvals SET decided_at = ? WHERE id = ?", five_days_ago, card["id"])
        self.assertEqual(self.unheard(), [])

        self._start_broker()
        _wait_for(lambda: len(self.unheard()) == 1, description="5-day-old unheard card to be reported")
        for part in (f"#{card['id']}", "끝났는지 확인하지 못했습니다"):
            self.assertIn(part, self.last_words())
        after = self.approval(card)
        self.assertEqual(after["rule_execution_status"], "unheard")
        self.assertEqual(
            self.rows("SELECT rule_execution_status FROM human_approvals WHERE id = ?", card["id"]),
            [("unheard",)],
        )
        self.assertEqual(len(self.engine.acted), 1)

        # Second restart produces zero duplicate notifications and zero re-execution.
        self._stop_broker()
        self._start_broker()
        time.sleep(0.3)
        self.assertEqual(len(self.unheard()), 1)
        self.assertEqual(len(self.engine.acted), 1)

    def test_twenty_one_unheard_cards_all_drain_in_single_startup(self) -> None:
        rule = self.accept()
        self._stop_broker()
        card_ids: list[int] = []
        now_utc = datetime.now(timezone.utc)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            for idx in range(21):
                at = (now_utc - timedelta(days=5 if idx < 5 else 0, minutes=30 - idx)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                relay_id = int(db.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, room_id, delivered) VALUES (?, ?, ?, ?, 'direct:hubbot', 1)",
                    ("hubbot", self.human, f"승인 요청 카드 {idx + 1}", at),
                ).lastrowid or 0)
                # Mix pre-migration NULL and explicit 'pending' rows to cover both.
                initial_exec_status = None if idx < 3 else "pending"
                approval_id = int(db.execute(
                    """INSERT INTO human_approvals (
                        requester_id, requester_alias, target_human_id, source_room_id,
                        relay_message_id, title, summary, status, decided_by, created_at,
                        decided_at, by_setting, rule_execution_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'approved', 'hubbot', ?, ?, ?, ?)""",
                    (
                        "hubbot", "허브봇", self.human, "direct:hubbot",
                        relay_id, f"밀린 규칙 승인 #{idx + 1}", SUMMARY, at, at,
                        f"ask_rule:{rule}", initial_exec_status,
                    ),
                ).lastrowid or 0)
                card_ids.append(approval_id)

        self._start_broker()
        _wait_for(lambda: len(self.unheard()) == 21, description="all 21 unheard cards drained in a single startup")
        texts = [row[0] for row in self.rows("SELECT text FROM messages WHERE from_id = 'hubbot' AND text LIKE '%승인했지만%'")]
        self.assertEqual(len(texts), 21)
        for cid in card_ids:
            matching = [text for text in texts if f"승인 카드 #{cid}을 승인했지만" in text]
            self.assertEqual(len(matching), 1, f"expected exactly 1 warning for card #{cid}")

        status, listing = self.request("GET", "/api/approvals?limit=50")
        self.assertEqual(status, 200)
        by_id = {entry["id"]: entry for entry in listing["approvals"]}
        for cid in card_ids:
            self.assertEqual(by_id[cid]["rule_execution_status"], "unheard")
            self.assertEqual(by_id[cid]["by_setting"], f"ask_rule:{rule}")
        self.assertEqual(self.engine.acted, [])

        # Second restart produces zero duplicate notifications and zero re-execution.
        self._stop_broker()
        self._start_broker()
        time.sleep(0.3)
        self.assertEqual(len(self.unheard()), 21)
        self.assertEqual(self.engine.acted, [])

    def test_persistent_ledger_and_api_distinguish_rule_execution_outcomes(self) -> None:
        rule = self.accept()

        # 1. Confirmed rule execution.
        confirmed_card = self.ask(title="확정 실행 카드")
        _wait_for(
            lambda: self.approval(confirmed_card)["rule_execution_status"] == "confirmed",
            description="confirmed execution status",
        )

        # 2. Explicit refusal / 4xx -> not_run.
        self.engine.old = True
        not_run_card = self.ask(title="미실행 카드")
        _wait_for(
            lambda: self.approval(not_run_card)["rule_execution_status"] == "not_run",
            description="not_run execution status",
        )
        self.engine.old = False

        # 3. Crash while running -> pending before crash, unheard after startup recovery.
        self.engine.act.clear()
        self.addCleanup(self.engine.act.set)
        unheard_card = self.ask(title="미확인 카드")
        _wait_for(lambda: len(self.engine.acted) == 2, description="unheard act to enter in-flight")
        self.assertEqual(self.approval(unheard_card)["rule_execution_status"], "pending")
        self._stop_broker()
        self.engine.act.set()
        self._start_broker()
        _wait_for(
            lambda: self.approval(unheard_card)["rule_execution_status"] == "unheard",
            description="unheard execution status after restart",
        )

        # 4. Normal human-approved card -> rule_execution_status remains None.
        self.engine.verdict = {"ok": True, "rule": None}
        human_card = self.ask(title="사람 직접 승인 카드")
        _wait_for(lambda: human_card["id"] in self.pending(), description="human card pending")
        self.assertEqual(self.decide(human_card)[0], 200)

        # Verify via GET /api/approvals, GET /api/approvals/:id, and SQLite DB.
        status, listing = self.request("GET", "/api/approvals?limit=50")
        self.assertEqual(status, 200)
        by_id = {entry["id"]: entry for entry in listing["approvals"]}

        expected = (
            (confirmed_card["id"], f"ask_rule:{rule}", "confirmed"),
            (not_run_card["id"], f"ask_rule:{rule}", "not_run"),
            (unheard_card["id"], f"ask_rule:{rule}", "unheard"),
            (human_card["id"], None, None),
        )
        for cid, exp_setting, exp_exec in expected:
            listed = by_id[cid]
            self.assertEqual(
                (listed["status"], listed["by_setting"], listed["rule_execution_status"]),
                ("approved", exp_setting, exp_exec),
            )
            detail_status, detail_payload = self.request("GET", f"/api/approvals/{cid}")
            self.assertEqual(detail_status, 200)
            detail = detail_payload["approval"]
            self.assertEqual(
                (detail["status"], detail["by_setting"], detail["rule_execution_status"]),
                ("approved", exp_setting, exp_exec),
            )
            db_row = self.rows(
                "SELECT status, by_setting, rule_execution_status FROM human_approvals WHERE id = ?",
                cid,
            )[0]
            self.assertEqual(db_row, ("approved", exp_setting, exp_exec))

        # Daily briefing `ruled_approvals` also surfaces rule_execution_status without breaking fields.
        lately = self.request("GET", "/api/hubbot/internal/context")[1]["ruled_approvals"]
        lately_by_id = {entry["id"]: entry for entry in lately}
        self.assertEqual(lately_by_id[confirmed_card["id"]]["rule_execution_status"], "confirmed")
        self.assertEqual(lately_by_id[not_run_card["id"]]["rule_execution_status"], "not_run")
        self.assertEqual(lately_by_id[unheard_card["id"]]["rule_execution_status"], "unheard")
        self.assertNotIn(human_card["id"], lately_by_id)
