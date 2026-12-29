"""Departments with goals go round: measured, judged, planned, worked on, and again.

A real broker talks to a mock engine. The business in here is made up: nothing
about any hub's owner may be needed for a round to work.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any

from tests.test_hubbot_ops import _wait_for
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

    def save(self, path: str, body: dict[str, Any], expect: int | None = None) -> dict[str, Any]:
        status, payload = self.request("POST", f"/api/hubbot/company/{path}", body)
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
        self.say(self.other, "hubbot", f"지표 {self.measure} = {value}", ago(minutes=1), f"direct:{self.other}", asked)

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
        [(title, assignees, description, creator)] = self.sqlite_all("SELECT title, assignees_json, description, created_by FROM tasks WHERE id = ?", (bet["task_id"],))
        self.assertEqual((title, json.loads(assignees), creator), ("단골에게 안부 묻기", [self.worker], "hubbot"))
        self.assertIn(GOAL, description)
        self.assertIn('"다시 온 손님"을(를) +4명', description)
        self.assertEqual(self.sqlite_all("SELECT theme FROM bot_schedules WHERE task_id = ?", (bet["task_id"],)), [("단골 관리",)])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM company_cycles"), [(1,)], "one round at a time")

        # The work was done and the number did not move. Doing it is not success.
        self.sqlite_exec("UPDATE tasks SET status = 'done' WHERE id = ?", (bet["task_id"],))
        self.sqlite_exec("UPDATE company_cycles SET started_at = ?, review_at = ?", (ago(days=7), ago(minutes=5)))
        self.sqlite_exec("UPDATE company_readings SET read_at = ?", (ago(days=7, minutes=5),))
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
        self.engine.step = lambda kind, _talk: {"text": json.dumps({"readings": [{"id": self.measure, "value": 12, "message": self.said, "quote": "다시 온 손님은 11명"}]})} if kind == "company_measure" else plan()
        self.begin()
        asked, _ = self.asked()
        self.said = self.say(self.other, "hubbot", "장부를 봤습니다. 다시 온 손님은 11명입니다.", ago(minutes=10), f"direct:{self.other}", asked)
        _wait_for(lambda: any(step == "company_measure" for step, _ in self.engine.steps) or None, description="the look at the words")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT value FROM company_readings WHERE value IS NOT NULL AND measure_id = ?", (self.measure,)), [])
        self.engine.step = lambda kind, _talk: {"text": json.dumps({"readings": [{"id": self.measure, "value": 11, "message": self.said, "quote": "다시 온 손님은 11명"}]})} if kind == "company_measure" else plan()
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

    def test_what_the_person_must_decide_waits_on_one_card(self) -> None:
        self.alone()
        self.unit()
        self.engine.clear = False
        self.bets = [self.bet(), self.bet(title="할인 광고 내기")]
        self.begin()
        self.answer("10")
        cycle = self.cycle(no=1, state="running")
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks"), [(0,)])
        cards = _wait_for(lambda: (lambda rows: rows if len(rows) == 2 else None)(self.sqlite_all("SELECT id, title FROM human_approvals ORDER BY id")), description="the cards")
        self.assertEqual([title for _, title in cards], ["단골 관리 1회차: 이 일을 시작할까요?", "단골 관리 목표값을 이렇게 정할까요?"])
        self.sqlite_exec("UPDATE human_approvals SET status = 'revised', decision_note = '세 명만 해 주세요' WHERE id = ?", (cards[0][0],))
        self.sqlite_exec("UPDATE human_approvals SET status = 'approved' WHERE id = ?", (cards[1][0],))
        _wait_for(lambda: len(self.sqlite_all("SELECT 1 FROM tasks")) == 2 or None, description="the work")
        self.assertIn("대표님 말씀: 세 명만 해 주세요", self.sqlite_all("SELECT description FROM tasks LIMIT 1")[0][0])
        self.assertEqual(self.company_now()["measures"][0]["target_state"], "confirmed")
        self.settle()
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM human_approvals"), [(2,)], "asked once")
        self.assertEqual(cycle["no"], 1)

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
        self.assertEqual(len(self.sqlite_all("SELECT 1 FROM company_talks")), 1, "it does not try again at once")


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

    def test_a_round_begun_by_hand_is_taken_over(self) -> None:
        self.unit()
        task_id = self.stalled_task("안부 글 준비")
        self.save("readings", {"measure_id": self.measure, "value": 10, "read_at": ago(days=2), "source_ref": "장부"})
        self.save("rounds", {"unit_id": self.unit_id, "review_at": ago(days=-3), "bets": [{"task_id": task_id, "measure_id": self.measure, "expect": 4, "done_when": "글이 나감"}]})
        self.save("rounds", {"unit_id": self.unit_id, "review_at": ago(days=-3), "bets": []}, 409)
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
        said = {"지표 12 = 1,052회 (오늘)": 1052, "**지표 12** = 3.5%": 3.5, "지표 12 (구독) = 30명": 30, "지표 12 = 0": 0, "지표 12 = -3": -3, "지표 12 = 못 읽음 (로그인)": "gap",
                "지표 12 = 1.2만": None, "지표 12 = 2026-12-30 30명": None, "지표 12 = 30~40": None, "지표 12 = 5k": None, "지표 123 = 5": None}
        script = f"import {{ readingIn }} from {json.dumps(str(Path(__file__).resolve().parents[1] / 'broker/company'))};" \
                 f"console.log(JSON.stringify({json.dumps(list(said))}.map(words => {{ const got = readingIn(words, 12); return got && (got.value ?? 'gap'); }})));"
        done = subprocess.run([bun, "-e", script], capture_output=True, text=True, timeout=30, check=True)
        self.assertEqual(json.loads(done.stdout), list(said.values()))
