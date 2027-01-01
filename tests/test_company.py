"""Departments with goals go round: measured, judged, planned, worked on, and again.

A real broker talks to a mock engine. The business in here is made up: nothing
about any hub's owner may be needed for a round to work.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
import subprocess
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from tests.test_hubbot_ops import TOKEN, _wait_for
from tests.test_org_cases import OrgCasesCase, read
from tests.test_org_review import ago

GOAL = "단골이 다시 찾는 가게"


def judge(verdict: str = "change", **extra: Any) -> dict[str, Any]:
    return {"tool_calls": [{"id": "j", "name": "judge", "arguments": {"verdict": verdict, "learned": "쿠폰은 새 손님만 불렀고 단골은 늘지 않았습니다.", "evidence": [], **extra}}]}


def plan(*bets: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"tool_calls": [{"id": "p", "name": "plan", "arguments": {
        "situation": "단골이 열 명입니다.", "because": "다시 온 까닭을 아직 모릅니다.", "changed": "쿠폰 대신 안부를 묻습니다.", "bets": list(bets),
        "evidence": [{"ref": "지표 1", "quote": GOAL}], **extra}}]}


class CompanyCase(OrgCasesCase):
    mode = "off"
    company = "act"

    def setUp(self) -> None:
        self.extra = {"PEERS_COMPANY": self.company, "PEERS_COMPANY_TICK_MS": "40", "PEERS_ORG_REVIEW_TICK_MS": "0"}
        super().setUp()
        self.bets: list[dict[str, Any]] = []
        self.verdict = judge()

        def step(kind: str, talk: list[dict[str, Any]]) -> dict[str, Any]:
            if kind.startswith("company_judge"):
                return self.verdict
            if kind.startswith("company_plan"):
                return read("read_bot", bot=self.worker) if len(talk) == 1 else plan(*self.bets)
            return {"text": '{"readings":[]}'}
        self.engine.step = step

    def as_person(self, path: str, body: dict[str, Any], origin: str | None = None) -> tuple[int, dict[str, Any]]:
        """From the signed-in web page."""
        def send(target: str, headers: dict[str, str], data: dict[str, Any]) -> tuple[int, dict[str, Any], str]:
            request = urllib.request.Request(self.base + target, data=json.dumps(data).encode(), headers={"Content-Type": "application/json", **headers}, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=10) as reply:
                    return reply.status, json.loads(reply.read() or b"{}"), reply.headers.get("Set-Cookie") or ""
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read() or b"{}"), ""
        if not getattr(self, "cookie", ""):
            self.cookie = send("/api/auth/session", {"Authorization": f"Bearer {TOKEN}"}, {})[2].split(";")[0]
        return send(f"/api/hubbot/company/{path}", {"Cookie": self.cookie, "Origin": origin or self.base}, body)[:2]

    def save(self, path: str, body: dict[str, Any], expect: int | None = None) -> dict[str, Any]:
        status, payload = self.as_person(path, body)
        if expect is None:
            self.assertIn(status, (200, 201), payload)
        else:
            self.assertEqual(status, expect, payload)
        return payload

    def unit(self, **extra: Any) -> dict[str, Any]:
        """One department whose number a bot reads."""
        unit = self.save("units", {"name": "단골 관리", "goal": GOAL, "measures": [
            {"name": "다시 온 손님", "unit": "명", "reader_bot_id": self.other, "how": "계산대 장부", "target": 30, **extra},
            {"name": "보낸 쿠폰", "unit": "장", "kind": "activity", "source": "hub", "how": "done_7d"}]})["unit"]
        self.measure = next(item["id"] for item in unit["measures"] if item["kind"] == "result")
        self.unit_id = unit["id"]
        return unit

    def bet(self, **extra: Any) -> dict[str, Any]:
        return {"kind": "execute", "title": "단골에게 안부 묻기", "bot_id": self.worker, "message": "지난달에 온 손님 명단에서 다섯 명을 골라 안부 글을 준비해 주세요.",
                "measure_id": self.measure, "expect": 4, "done_when": "다섯 명의 글이 준비됨", "days": 3, **extra}

    def company_now(self) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/hubbot/company")
        self.assertEqual(status, 200, payload)
        return payload["units"][0]

    def asked(self, count: int = 1) -> tuple[int, str]:
        rows = _wait_for(lambda: (lambda found: found if len(found) >= count else None)(self.sqlite_all(
            "SELECT id, text FROM messages WHERE to_id = ? AND text LIKE '[실적 재기]%' ORDER BY id", (self.other,))), description=f"question {count}")
        return rows[count - 1]

    def answer(self, value: str, count: int = 1) -> None:
        asked, text = self.asked(count)
        self.assertIn(f"지표 {self.measure}", text)
        self.say(self.other, "hubbot", f"지표 {self.measure} = {value}", ago(minutes=4), f"direct:{self.other}", asked)

    def a_week_of_work(self) -> None:
        """All of it at once: the hub looks every few milliseconds, and a round that is due beside a reading from minutes ago never happens."""
        with contextlib.closing(sqlite3.connect(self.db_path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE tasks SET status = 'done'")
            db.execute("UPDATE company_readings SET read_at = ?", (ago(days=7, minutes=5),))
            db.execute("UPDATE company_cycles SET started_at = ?, review_at = ?", (ago(days=7), ago(minutes=5)))

    def cycle(self, **wants: Any) -> dict[str, Any]:
        def found() -> dict[str, Any] | None:
            unit = self.company_now()
            rows = [item for item in [unit["cycle"], unit["draft"], *unit["past"]] if item]
            return next((row for row in rows if all(row[key] == value for key, value in wants.items())), None)
        return _wait_for(found, description=f"a round with {wants}")


class RoundTests(CompanyCase):
    def test_a_round_is_measured_planned_worked_judged_and_followed_by_a_changed_one(self) -> None:
        self.alone()
        self.unit()
        self.bets = [self.bet()]
        self.begin()
        self.answer("10 (오늘, 계산대 장부)")
        first = self.cycle(no=1, state="running")
        [bet] = first["bets"]
        self.assertEqual((bet["bot_id"], bet["kind"], bet["expect"]), (self.worker, "execute", 4))
        self.assertEqual([order["asks_first"] for order in self.engine.orders], [True], "the task tells its bot to ask before what needs a yes")
        [(title, assignees, description, creator)] = self.sqlite_all("SELECT title, assignees_json, description, created_by FROM tasks WHERE id = ?", (bet["task_id"],))
        self.assertEqual((title, json.loads(assignees), creator), ("단골에게 안부 묻기", [self.worker], "hubbot"))
        self.assertIn(GOAL, description)
        self.assertIn('"다시 온 손님"을(를) +4명', description)
        self.assertEqual(self.sqlite_all("SELECT theme FROM bot_schedules WHERE task_id = ?", (bet["task_id"],)), [("단골 관리",)])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM company_cycles"), [(1,)], "one round at a time")

        # The work was done and the number did not move. Doing it is not success.
        self.a_week_of_work()
        self.answer("10 (오늘, 계산대 장부)", 2)
        self.bets = [self.bet(kind="poc", title="다시 온 까닭 묻기", expect=2)]
        done = self.cycle(no=1, state="done")
        self.assertEqual([(item["outcome"], item["before"], item["after"]) for item in done["bets"]], [("flat", 10, 10)])
        self.assertEqual(done["verdict"], "change")
        self.assertIn("짐작", done["learned"], "nothing quoted, so it says that it is a guess")
        second = self.cycle(no=2, state="running")
        self.assertEqual(second["changed"], "쿠폰 대신 안부를 묻습니다.")
        told = next(talk[0]["content"] for step, talk in self.engine.steps if step == "company_judge_read")
        self.assertIn("기대, 결과 그대로 (10명 → 10명)", told)

    def test_words_of_a_bot_give_a_number_only_when_it_stands_there(self) -> None:
        self.unit()

        def step(kind: str, talk: list[dict[str, Any]]) -> dict[str, Any]:
            if kind != "company_measure":
                return plan()
            answer = json.loads(talk[0]["content"])["answers"][-1]
            value = 12 if "장부를 봤습니다" in answer["text"] else 11
            return {"text": json.dumps({"readings": [{"id": self.measure, "value": value, "message": answer["message"], "quote": "다시 온 손님은 11명"}]})}

        self.engine.step = step
        self.begin()
        asked, _ = self.asked()
        self.say(self.other, "hubbot", "장부를 봤습니다. 다시 온 손님은 11명입니다.", ago(minutes=10), f"direct:{self.other}", asked)
        _wait_for(lambda: any(kind == "company_measure" for kind, _ in self.engine.steps) or None, description="the look at the words")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT value FROM company_readings WHERE value IS NOT NULL AND measure_id = ?", (self.measure,)), [])
        self.say(self.other, "hubbot", "다시 봐도 다시 온 손님은 11명이 맞아요.", ago(minutes=9), f"direct:{self.other}")
        _wait_for(lambda: self.sqlite_all("SELECT 1 FROM company_readings WHERE value = 11") or None, description="the number")

    def test_a_silent_reader_leaves_a_gap_and_twice_is_a_question(self) -> None:
        self.unit()
        self.save("readings", {"measure_id": self.measure, "value": None, "note": "장부가 잠겨 있음", "read_at": ago(days=9), "source_ref": "장부"})
        task_id = self.stalled_task("안부 글 준비")
        self.save("rounds", {"unit_id": self.unit_id, "review_at": ago(days=-3), "bets": [{"task_id": task_id, "measure_id": self.measure, "expect": 4, "done_when": "글이 나감"}]})
        self.sqlite_exec("UPDATE company_cycles SET started_at = ?, review_at = ?", (ago(days=7), ago(minutes=5)))
        self.verdict = judge("keep")
        self.begin()
        self.asked()
        self.sqlite_exec("UPDATE company_asks SET asked_at = ?", (ago(hours=5),))
        self.asked(2)
        self.sqlite_exec("UPDATE company_asks SET asked_at = ?", (ago(hours=25),))
        done = self.cycle(no=1, state="done")
        self.assertEqual(self.sqlite_all("SELECT COUNT(value) FROM company_readings WHERE measure_id = ?", (self.measure,)), [(0,)], "a gap is no zero")
        self.assertEqual((done["bets"][0]["outcome"], done["verdict"]), ("not_done", "keep"))
        [(title, kind)] = _wait_for(lambda: self.sqlite_all("SELECT title, kind FROM hubbot_briefing_items WHERE dedup_key LIKE 'company:unread%'") or None, description="the question")
        self.assertEqual((title, kind), ("단골 관리의 \"다시 온 손님\"을(를) 재지 못함", "approval_mention"))

    def finished_round(self, quote: str, words: str = "다섯 명의 글을 모두 준비했습니다. 답이 오는지는 금요일에 봅니다.", by: str = "", more: Any = None) -> tuple[dict[str, Any], list[str]]:
        """A round that is due while its task is still open, because a check is booked for later."""
        self.alone()
        self.unit()
        self.bets = [self.bet(expect=0, shows_by=self.day(30))]
        self.begin()
        self.answer("10")
        task = self.cycle(no=1, state="running")["bets"][0]["task_id"]
        if words:
            self.say(by or self.worker, "hubbot", words, ago(days=1), f"task:{task}")
        if more:
            more(task)
        asked: list[str] = []
        before = self.engine.step

        def step(kind: str, talk: list[dict[str, Any]]) -> dict[str, Any]:
            if kind == "company_finished":
                works = json.loads(talk[0]["content"])["works"]
                asked.append(talk[0]["content"])
                at = next((row["n"] for row in works[0]["words"] if quote in row["text"]), 1)
                return {"text": json.dumps({"finished": [{"task": works[0]["task"], "n": at, "quote": quote}]}, ensure_ascii=False)}
            if kind.startswith("company_judge"):
                asked.append(talk[0]["content"])
                return judge("keep")
            return before(kind, talk)
        self.engine.step = step
        with contextlib.closing(sqlite3.connect(self.db_path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE company_readings SET read_at = ?", (ago(days=7, minutes=5),))
            db.execute("UPDATE company_cycles SET started_at = ?, review_at = ?", (ago(days=7), ago(minutes=5)))
        self.answer("10", 2)
        done = self.cycle(no=1, state="done")
        self.assertNotIn(self.sqlite_all("SELECT status FROM tasks WHERE id = ?", (task,))[0][0], ("done", "review"), "the task itself is left alone")
        return done["bets"][0], asked

    def test_work_its_bot_finished_counts_while_a_later_check_keeps_the_task_open(self) -> None:
        bet, asked = self.finished_round("글을 모두 준비했습니다")
        self.assertEqual((bet["outcome"], bet["finished"]["quote"]), ("answered", "글을 모두 준비했습니다"))
        self.assertEqual(bet["outcome_label"], f"끝났다고 보고받음, 결과는 {self.day(30)}에 보임", "a report, not something that was checked")
        self.assertIn("다섯 명의 글이 준비됨", asked[0], "it is held against what was to be done")
        self.assertIn('끝냈다고 함: "글을 모두 준비했습니다"', asked[1])

    def test_words_the_bot_never_wrote_finish_nothing(self) -> None:
        bet, _ = self.finished_round("모두 끝났습니다")
        self.assertEqual(bet["outcome"], "not_done")
        self.assertNotIn("finished", bet)

    def test_another_bots_words_are_not_asked_about(self) -> None:
        bet, asked = self.finished_round("글을 모두 준비했습니다", by=self.other)
        self.assertEqual(bet["outcome"], "not_done")
        self.assertEqual(len(asked), 1, "only the judging")

    def log(self, task: int, *entries: tuple[str, str, str, float]) -> None:
        self.sqlite_exec("UPDATE tasks SET updates_json = ? WHERE id = ?", (json.dumps([{"at": ago(hours=hours), "by": by, "kind": kind, "text": text} for by, kind, text, hours in entries]), task))

    def test_a_report_in_another_room_is_read_to_its_end(self) -> None:
        report = "안부 글 보고입니다. " + "손님마다 지난번에 산 것을 살펴 적었습니다. " * 30 + "이제 다섯 명의 글이 모두 준비됐습니다."

        def more(task: int) -> None:
            self.say(self.worker, "hubbot", report, ago(hours=20), f"direct:{self.worker}")
            self.log(task, (self.worker, "reply", report[:179] + "…", 20))
        bet, asked = self.finished_round("다섯 명의 글이 모두 준비됐습니다", words="시작합니다. 키는 sk-proj-Ab12Cd34Ef56Gh78Ij90Kl12Mn34 입니다.", more=more)
        self.assertEqual(bet["outcome"], "answered")
        self.assertIn("시작합니다. 키는", asked[0])
        self.assertNotIn("Ab12Cd34Ef56", asked[0])
        self.assertEqual(asked[0].count("안부 글 보고입니다"), 1, "the log's short cut of the same report is left out")

    def test_work_that_changed_hands_is_read_with_what_happened_to_it(self) -> None:
        def more(task: int) -> None:
            self.sqlite_exec("UPDATE tasks SET assignees_json = ? WHERE id = ?", (json.dumps([self.worker]), task))
            self.log(task, (self.other, "reply", "글 다섯 편을 끝냈습니다.", 30), ("hubbot", "note", "손님 이름이 틀려 다시 맡깁니다.", 29))
            self.sqlite_exec("INSERT INTO shared_states (bot_id, topic_key, topic, status, summary, next_action, task_id, updated_at, created_at) VALUES (?, '안부 글', '안부 글', 'blocked', '명단을 못 엽니다.', '권한 받기', ?, ?, ?)", (self.worker, task, ago(hours=28), ago(hours=28)))
        bet, asked = self.finished_round("다시 맡깁니다", words="", more=more)
        words = json.loads(asked[0])["works"][0]["words"]
        self.assertEqual([(row["worker"], row["text"]) for row in words], [
            (True, "글 다섯 편을 끝냈습니다."), (False, "손님 이름이 틀려 다시 맡깁니다."), (True, "[원장 blocked] 명단을 못 엽니다. / 다음: 권한 받기")])
        self.assertEqual(bet["outcome"], "not_done", "only a bot that had the work can say so")

    def test_what_the_person_must_decide_waits_on_one_card(self) -> None:
        self.alone()
        self.unit()
        self.engine.clear = False
        self.bets = [self.bet(), self.bet(title="할인 광고 내기")]
        self.begin()
        self.answer("10")
        cycle = self.cycle(no=1, state="running")
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks"), [(0,)])
        [(card, title, summary)] = self.cards()
        self.assertEqual(title, "단골 관리 1회차: 이대로 시작할까요?")
        for words in ("단골에게 안부 묻기", "할인 광고 내기", "함께 정할 목표값", "다시 온 손님: 지금 10명 → 30명"):
            self.assertIn(words, summary)
        # A target that was changed after the card went out was never agreed to.
        self.save("units", {"id": self.unit_id, "measures": [{"id": self.measure, "target": 45, "target_state": "proposed"}]})
        self.sqlite_exec("UPDATE human_approvals SET status = 'approved', decision_note = '세 명만 해 주세요' WHERE id = ?", (card,))
        _wait_for(lambda: len(self.sqlite_all("SELECT 1 FROM tasks")) == 2 or None, description="the work")
        self.assertIn("대표님 말씀: 세 명만 해 주세요", self.sqlite_all("SELECT description FROM tasks LIMIT 1")[0][0])
        self.assertEqual(self.company_now()["measures"][0]["target_state"], "proposed")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM human_approvals"), [(1,)], "asked once")
        self.assertEqual(cycle["no"], 1)

    def cards(self, count: int = 1) -> list[tuple[int, str, str]]:
        return _wait_for(lambda: (lambda rows: rows if len(rows) == count else None)(self.sqlite_all("SELECT id, title, summary FROM human_approvals ORDER BY id")), description=f"{count} cards")

    def test_a_yes_confirms_the_target_that_stood_on_the_card(self) -> None:
        self.alone()
        self.unit()
        self.bets = [self.bet()]
        self.begin()
        self.answer("10")
        [(card, title, _)] = self.cards()
        self.assertEqual(title, "단골 관리 1회차: 목표값을 이렇게 정할까요?")
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks"), [(1,)], "free work does not wait for it")
        self.sqlite_exec("UPDATE human_approvals SET status = 'approved' WHERE id = ?", (card,))
        _wait_for(lambda: self.company_now()["measures"][0]["target_state"] == "confirmed" or None, description="the target")

    def test_change_it_means_planned_again_in_the_owners_words_and_asked_again(self) -> None:
        self.alone()
        self.unit(target_state="confirmed")
        self.engine.clear = False
        self.bets = [self.bet(title="할인 광고 내기")]
        self.begin()
        self.answer("10")
        [(card, _, _)] = self.cards()
        self.bets = [self.bet(title="동네 게시판에 알리기")]
        self.sqlite_exec("UPDATE human_approvals SET status = 'revised', decision_note = '광고 말고 게시판으로 해 줘' WHERE id = ?", (card,))
        [_, (_, _, again)] = self.cards(2)
        self.assertIn("동네 게시판에 알리기", again)
        self.assertNotIn("할인 광고 내기", again)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks"), [(0,)])
        self.assertTrue(any("광고 말고 게시판으로 해 줘" in talk[0]["content"] for step, talk in self.engine.steps if step == "company_plan_read"))

    def test_work_is_handed_out_once_even_when_the_hub_stops_in_between(self) -> None:
        self.alone()
        self.unit(target_state="confirmed")
        self.bets = [self.bet()]
        self.begin()
        self.answer("10")
        task_id = self.cycle(no=1, state="running")["bets"][0]["task_id"]
        self.sqlite_exec("UPDATE company_cycles SET bets_json = json_remove(bets_json, '$[0].task_id')")
        self.assertEqual(_wait_for(lambda: self.cycle(no=1)["bets"][0].get("task_id"), description="the task again"), task_id)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks"), [(1,)])

    def test_a_department_at_its_target_is_only_read(self) -> None:
        self.alone()
        self.unit(target=10, target_state="confirmed")
        self.bets = [self.bet()]
        self.begin()
        self.answer("12")
        _wait_for(lambda: self.company_now()["measures"][0]["reached"] or None, description="the target")
        self.settle()
        self.assertEqual((self.engine.steps, self.sqlite_all("SELECT COUNT(*) FROM company_cycles")), ([], [(0,)]))
        self.save("units", {"id": self.unit_id, "measures": [{"id": self.measure, "target": 30, "target_state": "confirmed"}]})
        self.cycle(no=1, state="running")

    def test_the_answer_on_the_card_that_took_over_counts(self) -> None:
        self.alone()
        self.unit(target_state="confirmed")
        self.engine.clear = False
        self.bets = [self.bet()]
        self.begin()
        self.answer("10")
        [(card, _, _)] = self.cards()
        kept = self.request("POST", "/api/approvals", {"requester_id": "hubbot", "title": "다시 올라온 같은 요청", "summary": "같은 일", "repeat_reason": "시험"})[1]["approval"]["id"]
        self.sqlite_exec("UPDATE human_approvals SET status = 'cancelled', replaced_by = ? WHERE id = ?", (kept, card))
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks"), [(0,)])
        self.sqlite_exec("UPDATE human_approvals SET status = 'approved', decided_at = ? WHERE id = ?", (ago(), kept))
        _wait_for(lambda: self.sqlite_all("SELECT 1 FROM tasks") or None, description="the work")

    def test_a_card_is_taken_back_when_its_round_ends_unanswered(self) -> None:
        self.alone()
        self.unit(target_state="confirmed")
        self.engine.clear = False
        self.bets = [self.bet()]
        self.verdict = judge("keep")
        self.begin()
        self.answer("10")
        [(card, _, _)] = self.cards()
        other = self.request("POST", "/api/approvals", {"requester_id": self.worker, "title": "다른 부탁", "summary": "그대로 있어야 함"})[1]["approval"]["id"]
        self.sqlite_exec("UPDATE company_cycles SET started_at = ?, review_at = ?", (ago(days=7), ago(minutes=5)))
        done = self.cycle(no=1, state="done")
        self.assertEqual((done["bets"][0]["outcome"], done["verdict"]), ("not_done", "keep"))
        self.assertEqual(self.sqlite_all("SELECT status FROM human_approvals WHERE id IN (?, ?) ORDER BY id", (card, other)), [("cancelled",), ("pending",)])

    def test_a_plan_without_a_result_to_move_is_no_plan(self) -> None:
        self.alone()
        unit = self.unit()
        activity = next(item["id"] for item in unit["measures"] if item["kind"] == "activity")
        self.bets = [self.bet(measure_id=activity), self.bet(expect=0), self.bet(expect=-3), self.bet(bot_id=self.other), self.bet(done_when="")]
        self.begin()
        self.answer("10")
        _wait_for(lambda: self.sqlite_all("SELECT 1 FROM company_talks WHERE step = 'plan'") or None, description="the talk")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM company_cycles"), [(0,)])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks"), [(0,)])
        [(error,)] = self.sqlite_all("SELECT error FROM company_talks")
        self.assertTrue(error.startswith("refused: "), "it does not try again at once, and says why")

    def test_a_plan_that_cannot_be_used_is_corrected_in_the_same_talk(self) -> None:
        self.alone()
        self.unit(target_by=self.day(60))
        talks: list[list[dict[str, Any]]] = []

        def step(kind: str, talk: list[dict[str, Any]]) -> dict[str, Any]:
            if not kind.startswith("company_plan"):
                return {"text": '{"readings":[]}'}
            talks.append(talk)
            if len(talk) == 1:
                return plan(self.bet(expect=0))
            if len(talk) == 3:
                return read("read_bot", bot=self.worker)
            return plan(self.bet(expect=0, shows_by=self.day(30)))
        self.engine.step = step
        self.begin()
        self.answer("10")
        [bet] = self.cycle(no=1, state="running")["bets"]
        self.assertEqual((bet["kind"], bet["expect"], bet["shows_by"]), ("execute", 0, self.day(30)))
        self.assertIn("read_bot으로 먼저 읽습니다", talks[1][-1]["tool_results"][0]["content"])
        self.assertEqual(self.sqlite_all("SELECT error FROM company_talks"), [("",)], "one talk")
        [(description,)] = self.sqlite_all("SELECT description FROM tasks")
        self.assertIn(f"결과는 {self.day(30)}에 보임", description)

        # Finished, and too early to say whether it worked. The next plan still hears of it.
        self.a_week_of_work()
        self.engine.step = lambda kind, talk: judge("keep") if kind.startswith("company_judge") else step(kind, talk)
        self.answer("10", 2)
        [bet] = self.cycle(no=1, state="done")["bets"]
        self.assertEqual((bet["outcome"], bet["outcome_label"]), ("answered", f"끝냄, 결과는 {self.day(30)}에 보임"))
        self.cycle(no=2, state="running")
        self.assertIn("[결과를 기다리는 일]\n1회차 단골에게 안부 묻기", talks[-1][0]["content"])

    def test_a_late_result_needs_a_day_that_still_helps(self) -> None:
        self.alone()
        self.unit(target_by=self.day(60))
        self.bets = [self.bet(expect=0), self.bet(expect=0, shows_by=self.day(2)), self.bet(expect=0, shows_by=self.day(90))]
        self.begin()
        self.answer("10")
        _wait_for(lambda: self.sqlite_all("SELECT 1 FROM company_talks WHERE step = 'plan'") or None, description="the talk")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM company_cycles"), [(0,)])

    @staticmethod
    def day(days: int) -> str:
        return ago(days=-days)[:10]

    def write_draft(self, days: float) -> None:
        bet = {**self.bet(), "title": "적어 둔 일"}
        self.sqlite_exec("INSERT INTO company_cycles (unit_id, no, state, started_at, review_at, situation, bets_json) VALUES (?, 1, 'draft', ?, ?, '단골이 열 명입니다.', ?)",
                         (self.unit_id, ago(days=days), ago(days=days - 7), json.dumps([bet])))

    def test_a_plan_that_was_only_written_down_begins_when_rounds_are_carried_out(self) -> None:
        self.alone()
        self.unit(target_state="confirmed")
        self.write_draft(1)
        self.engine.clear = False
        self.begin()
        self.answer("10")
        cycle = self.cycle(no=1, state="running")
        self.assertEqual([(bet["title"], bet["held"]) for bet in cycle["bets"]], [("적어 둔 일", True)], "what needs a yes still waits")
        self.assertGreater(cycle["started_at"], ago(minutes=5))
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM company_talks"), [(0,)], "nothing is thought through twice")
        self.assertIsNone(self.company_now()["draft"])

    def test_an_old_plan_is_made_anew(self) -> None:
        self.alone()
        self.unit()
        self.write_draft(3)
        self.bets = [self.bet()]
        self.begin()
        self.answer("10")
        self.assertEqual(self.cycle(no=1, state="running")["bets"][0]["title"], "단골에게 안부 묻기")
        self.assertIsNone(self.company_now()["draft"])

    def test_a_round_is_judged_a_little_beyond_the_weekly_share_and_none_is_planned(self) -> None:
        self.alone()
        self.unit()
        task_id = self.stalled_task("안부 글 준비")
        self.save("rounds", {"unit_id": self.unit_id, "review_at": ago(days=-3), "bets": [{"task_id": task_id, "measure_id": self.measure, "expect": 4, "done_when": "글이 나감"}]})
        self.sqlite_exec("UPDATE company_cycles SET started_at = ?, review_at = ?", (ago(days=7), ago(minutes=5)))
        self.sqlite_exec("INSERT INTO company_talks (unit_id, step, at, tokens) VALUES (?, 'plan', ?, 2100000)", (self.unit_id, ago(days=1)))
        self.bets = [self.bet()]
        self.begin()
        self.answer("10")
        self.cycle(no=1, state="done")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT step FROM company_talks ORDER BY id"), [("plan",), ("judge",)])

    def test_a_reader_may_correct_itself(self) -> None:
        self.unit()

        def step(kind: str, talk: list[dict[str, Any]]) -> dict[str, Any]:
            if kind != "company_measure":
                return plan()
            words = json.loads(talk[0]["content"])["answers"][-1]
            value = int(words["text"].split()[-1])
            return {"text": json.dumps({"readings": [{"id": self.measure, "value": value, "message": words["message"], "quote": f"다시 온 손님 {value}"}]})}
        self.engine.step = step
        self.begin()
        asked, _ = self.asked()
        # Both are fresh, so a round that comes between the two does not take the first one as the whole answer.
        self.say(self.other, "hubbot", f"지표 {self.measure} = 못 읽음 (장부가 잠김)", ago(seconds=40), f"direct:{self.other}", asked)
        self.say(self.other, "hubbot", f"지표 {self.measure} 정정: 장부를 열었습니다. 다시 온 손님 26", ago(seconds=30), f"direct:{self.other}")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM company_readings WHERE measure_id = ?", (self.measure,)), [(0,)], "it may still be writing")
        self.sqlite_exec("UPDATE messages SET sent_at = CASE WHEN text LIKE '%정정%' THEN ? ELSE ? END WHERE text LIKE '%정정%' OR text LIKE '%= 못 읽음%'", (ago(minutes=9), ago(minutes=10)))
        value = "SELECT value FROM company_readings WHERE measure_id = ? ORDER BY id"
        _wait_for(lambda: self.sqlite_all(value, (self.measure,)) == [(26,)] or None, description="the corrected number")
        # Also after the question was closed, once, and only when it speaks of that number.
        self.say(self.other, "hubbot", "오늘 할 일을 정리했습니다. 7", ago(minutes=5), f"direct:{self.other}")
        self.say(self.other, "hubbot", f"지표 {self.measure} 다시 보니 다시 온 손님 27", ago(minutes=4), f"direct:{self.other}")
        _wait_for(lambda: self.sqlite_all(value, (self.measure,)) == [(26,), (27,)] or None, description="the later number")
        looks = len([1 for kind, _ in self.engine.steps if kind == "company_measure"])
        self.settle()
        self.assertEqual(len([1 for kind, _ in self.engine.steps if kind == "company_measure"]), looks)


    def test_a_number_found_in_plain_words_is_kept_while_another_is_missing(self) -> None:
        unit = self.save("units", {"name": "단골 관리", "goal": GOAL, "measures": [
            {"name": "다시 온 손님", "unit": "명", "reader_bot_id": self.other}, {"name": "단골 매출", "unit": "원", "reader_bot_id": self.other}]})["unit"]
        first, second = (item["id"] for item in unit["measures"])
        self.engine.step = lambda kind, talk: {"text": json.dumps({"readings": [
            {"id": first, "value": 11, "message": json.loads(talk[0]["content"])["answers"][0]["message"], "quote": "다시 온 손님은 11명"}]})} if kind == "company_measure" else plan()
        self.begin()
        asked, _ = self.asked()
        self.say(self.other, "hubbot", "다시 온 손님은 11명이고 매출은 아직 못 열었어요.", ago(minutes=10), f"direct:{self.other}", asked)
        _wait_for(lambda: self.sqlite_all("SELECT 1 FROM company_readings") or None, description="the first number")
        self.say(self.other, "hubbot", f"지표 {second} = 52,000", ago(minutes=9), f"direct:{self.other}")
        _wait_for(lambda: self.sqlite_all("SELECT 1 FROM company_asks WHERE state = 'done'") or None, description="the end of the question")
        self.assertEqual(self.sqlite_all("SELECT measure_id, value FROM company_readings ORDER BY id"), [(first, 11), (second, 52000)])


class RecordingTests(CompanyCase):
    company = "record"

    def test_recording_plans_but_starts_nothing(self) -> None:
        self.alone()
        self.unit()
        self.bets = [self.bet()]
        self.begin()
        self.answer("10")
        draft = self.cycle(state="draft")
        self.assertEqual(draft["bets"][0]["title"], "단골에게 안부 묻기")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks"), [(0,)])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM human_approvals"), [(0,)])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM company_cycles"), [(1,)])

    def test_what_a_bot_says_elsewhere_or_twice_costs_nothing(self) -> None:
        self.unit()
        self.engine.step = lambda kind, _talk: {"text": '{"readings":[]}'}
        self.begin()
        asked, _ = self.asked()
        self.say(self.other, self.worker, f"지표 {self.measure} = 99", ago(minutes=10), f"direct:{self.worker}")
        self.settle()
        self.assertEqual(self.engine.steps, [], "said to somebody else")
        self.say(self.other, "hubbot", "장부를 찾는 중입니다.", ago(minutes=10), f"direct:{self.other}")
        _wait_for(lambda: self.engine.steps or None, description="the look")
        self.settle()
        self.assertEqual(len(self.engine.steps), 1, "the same words are looked at once")
        self.assertEqual(self.sqlite_all("SELECT step, tokens FROM company_talks"), [("measure", 1050)])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM company_readings WHERE measure_id = ?", (self.measure,)), [(0,)])
        self.assertGreater(asked, 0)

    def test_how_work_is_judged(self) -> None:
        """Noise is no loss, finding out is no failure, work somebody took away says nothing, and an old number is no start."""
        self.unit()
        tasks = [self.stalled_task(title) for title in ("하나", "둘", "셋")]
        self.save("readings", {"measure_id": self.measure, "value": 100, "read_at": ago(days=7, minutes=5), "source_ref": "장부"})
        self.save("rounds", {"unit_id": self.unit_id, "started_at": ago(days=7), "review_at": ago(days=-3), "bets": [
            {"task_id": tasks[0], "measure_id": self.measure, "expect": 20, "done_when": "끝"},
            {"task_id": tasks[1], "measure_id": self.measure, "expect": 0, "kind": "research", "done_when": "끝"},
            {"task_id": tasks[2], "measure_id": self.measure, "expect": 5, "done_when": "끝"}]})
        self.sqlite_exec("UPDATE tasks SET status = 'done'")
        self.sqlite_exec("DELETE FROM tasks WHERE id = ?", (tasks[2],))
        self.sqlite_exec("UPDATE company_cycles SET review_at = ?", (ago(minutes=5),))
        self.verdict = judge("keep")
        self.begin()
        self.answer("99명")
        done = self.cycle(no=1, state="done")
        self.assertEqual([bet["outcome"] for bet in done["bets"]], ["flat", "answered", "dropped"])
        self.assertEqual(done["verdict"], "change", "what was tried did not move")

    def test_the_hub_counts_every_card_the_person_answered(self) -> None:
        card = self.request("POST", "/api/approvals", {"requester_id": self.worker, "title": "부탁", "summary": "하나"})[1]["approval"]["id"]
        self.sqlite_exec("UPDATE human_approvals SET status = 'approved', decided_at = ? WHERE id = ?", (ago(hours=1), card))
        now = int(time.time() * 1000)
        for name, at in (("a", now - 1000), ("b", now - 9 * 86_400_000), ("c", None)):
            self.sqlite_exec("INSERT INTO hubbot_card_states (card_id, state, answered_at_ms) VALUES (?, 'done', ?)", (name, at))
        self.save("units", {"name": "운영", "measures": [{"name": "누른 카드", "unit": "장", "better": "down", "window": "7d", "source": "hub", "how": "answered_7d"}]})
        self.begin()
        _wait_for(lambda: self.sqlite_all("SELECT value FROM company_readings") == [(2,)] or None, description="the count")

    def test_a_round_begun_by_hand_is_taken_over(self) -> None:
        self.unit()
        task_id = self.stalled_task("안부 글 준비")
        self.save("readings", {"measure_id": self.measure, "value": 10, "read_at": ago(days=2), "source_ref": "장부"})
        self.save("rounds", {"unit_id": self.unit_id, "review_at": ago(days=-3), "bets": [{"task_id": task_id, "measure_id": self.measure, "expect": 4, "done_when": "글이 나감"}]})
        self.save("rounds", {"unit_id": self.unit_id, "review_at": ago(days=-3), "bets": []}, 409)
        self.save("units", {"id": self.unit_id, "measures": [{"id": self.measure, "better": "down"}]}, 400)
        cycle = self.cycle(no=1, state="running")
        self.assertEqual((cycle["bets"][0]["task_id"], cycle["bets"][0]["before"]), (task_id, 10))


class DataTests(CompanyCase):
    company = "off"

    def test_goals_are_the_owners_and_reach_hubbot(self) -> None:
        self.unit()
        for body, status in (({"name": "몰래", "actor": self.worker}, 403), ({"name": ""}, 400), ({"id": 999, "name": "없음"}, 404), ({"id": self.unit_id, "parent_id": self.unit_id}, 400)):
            self.save("units", body, status)
        self.save("units", {"id": self.unit_id, "measures": [{"name": "x", "source": "hub", "how": "constructor"}]}, 400)
        self.save("readings", {"measure_id": self.measure, "value": None}, 400)
        self.save("readings", {"measure_id": self.measure, "value": 8, "source_ref": "장부"})
        self.save("units", {"id": self.unit_id, "measures": [{"id": self.measure, "window": "28d"}]}, 400)
        self.save("units", {"id": self.unit_id, "words": "한 번 온 손님이 또 오면 좋겠어"})
        unit = self.company_now()
        self.assertEqual((unit["goal"], unit["words"], len(unit["measures"])), (GOAL, "한 번 온 손님이 또 오면 좋겠어", 2))
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        self.assertEqual(context["company"], [f"단골 관리: {GOAL} | 다시 온 손님 8명 → 목표 30명"])
        self.settle()
        self.assertEqual(self.engine.steps, [])

    def test_a_token_is_no_person(self) -> None:
        self.unit()
        for actor in ({}, {"actor": "dashboard"}, {"actor": "nobody"}, {"actor": self.human}, {"actor": "hubbot"}, {"actor": "hubbot", "ceo_confirm_message_id": 1}):
            for path in ("units", "readings", "rounds"):
                status, payload = self.request("POST", f"/api/hubbot/company/{path}", {"name": "몰래", **actor})
                self.assertEqual((status, payload.get("error")), (403, "human_only"), (path, actor))
        self.assertEqual(self.as_person("units", {"name": "몰래"}, origin="https://evil.example")[0], 403)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM company_units"), [(1,)])
        press = self.say("dashboard", "hubbot", "응", ago(), "peer:dashboard:hubbot")
        for body in ({"actor": "hubbot"}, {}):
            status, payload = self.request("POST", "/api/hubbot/company/units", {"name": "새 부서", "ceo_confirm_message_id": press, **body})
            self.assertEqual((status, payload.get("error")), (403, "human_only"), "a message somebody wrote is no yes to this")

    def test_a_running_total_is_judged_by_its_pace(self) -> None:
        self.unit(window="total")
        for days, value in ((9, 100), (7, 120), (0, 190)):
            self.save("readings", {"measure_id": self.measure, "value": value, "read_at": ago(days=days, minutes=1), "source_ref": "장부"})
        self.assertAlmostEqual(self.company_now()["measures"][0]["now"]["value"], 70, delta=0.5)


class ReadingWordsTests(unittest.TestCase):
    def test_a_number_is_taken_only_when_it_is_plain(self) -> None:
        bun = shutil.which("bun")
        if bun is None:
            self.skipTest("bun is required")
        said = {("지표 12 = 1,052회 (오늘)", "회"): 1052, ("**지표 12** = 3.5%", "%"): 3.5, ("지표 12 (구독) = 30명", "명"): 30, ("지표 12 = 0", "명"): 0, ("지표 12 = -3", "명"): -3, ("지표 12 = \u22123", "명"): -3,
                ("지표 12 = 1,824 (12-30 07:57, 스튜디오)", "회"): 1824, ("지표 12 = 못 읽음 (로그인 2번 실패)", "명"): "gap", ("지표 12 = 5일", "일"): 5, ("지표 12 = 30 views", ""): 30, ("지표 12 = 최근 7일 노출수 226", "회"): 226, ("지표 12 = 최근 28일간 1,824회", "회"): 1824,
                **{(f"지표 12 = {words}", unit): None for words, unit in (("1.2만", "명"), ("1.2조", ""), ("1.5B", ""), ("3백명", "명"), ("1.2e3", ""), ("5k", ""), ("30~40", ""), ("30\uff5e40명", "명"), ("2026-12-30 30명", "명"), ("2026년 12월 5명", "명"),
                    ("10:20 기준 5명", "명"), ("10/20", ""), ("1,2345", ""), ("$5", ""), ("30회", "명"), ("5일", ""), ("30명, 실제 10명", "명"), ("30명 (목표)", "명"), ("30명 (대략)", "명"), ("30명 (실제 10)", "명"), ("30명 (못 읽음)", "명"), ("30명 이상", "명"), ("30 이하", ""), ("30명쯤", "명"), ("최근 7일", "일"), ("이전 7일 226", "회"), ("최근 7일 226, 258", "회"), ("약 30명", "명"), ("숫자 (잰 시각, 본 곳)", "명"))},
                ("지표 12: 목표=30명, 실제=10명", "명"): None, ("지표 12 목표 = 30명", "명"): None, ("지표 123 = 5", ""): None, ("지표 12 = 5\n지표 12 = 6", ""): None}
        script = f"import {{ readingIn }} from {json.dumps(str(Path(__file__).resolve().parents[1] / 'broker/company_numbers'))};" \
                 f"console.log(JSON.stringify({json.dumps(list(said))}.map(([words, unit]) => {{ const got = readingIn(words, {{ id: 12, unit }}); return got && (got.value ?? 'gap'); }})));"
        done = subprocess.run([bun, "-e", script], capture_output=True, text=True, timeout=30, check=True)
        self.assertEqual(dict(zip(said, json.loads(done.stdout))), said)
        # The words of a real correction, quoted by HubBot.
        quoted = "console.log(JSON.stringify([226, 7, 29].map((value) => standsIn('링크드인 최근 7일 노출수 226', value, '회'))));"
        done = subprocess.run([bun, "-e", script.split(";")[0].replace("readingIn", "standsIn") + ";" + quoted], capture_output=True, text=True, timeout=30, check=True)
        self.assertEqual(json.loads(done.stdout), [True, False, False])
