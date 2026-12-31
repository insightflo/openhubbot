"""Results reports: every figure is traced to a hub record, compared by code,
and laid out with the conclusion first."""

from __future__ import annotations

import json
import sqlite3
import urllib.request
from typing import Any

from tests.test_hubbot_reports import TOKEN, HubBotReportsBrokerBase


class ResultsReportTests(HubBotReportsBrokerBase):
    def _state(self, state_id: int, summary: str, at: str) -> None:
        with sqlite3.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO shared_states (id, topic_key, topic, bot_id, summary, created_at, updated_at) VALUES (?, ?, ?, 'b1', ?, ?, ?)",
                (state_id, f"t{state_id}", "측정", summary, at, at),
            )

    def setUp(self) -> None:
        super().setUp()
        self._state(1, "방문 1,000회, 주간 목표 치 2,000회", "2026-01-01T00:00:00Z")
        self._state(2, "방문 1,500회, 문의 30건, 글 3편", "2026-01-11T00:00:00Z")

    def _measure(self, **over: Any) -> dict[str, Any]:
        return {
            "name": "방문", "unit": "회", "window": "누적",
            "value": 1500, "source": "state:2", "previous": 1000, "previous_source": "state:1",
            "target": 2000, "target_source": "state:1", **over,
        }

    def _results(self, *measures: dict[str, Any], **over: Any) -> dict[str, Any]:
        return {
            "headline": "방문은 늘고 있지만 목표에는 못 미칩니다.",
            "period": "1월 1일~11일",
            "areas": [{
                "name": "안내 페이지", "goal": "더 많은 사람이 찾는다",
                "measures": list(measures) or [self._measure()],
                "meaning": "지금 방법이 통합니다.", "worked": "검색 제목이 통했습니다.", "failed": "광고는 통하지 않았습니다.",
                "activity": "글 3편을 올렸습니다.", "sources": ["state:2"],
                "next": [{"what": "제목을 더 고치기", "owner": "작성 봇", "due": "1/15"}],
            }],
            "decisions": [{"question": "광고를 멈출까요?", "recommend": "추천: 멈추기", "by": "1/13"}],
            **over,
        }

    def _create(self, results: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self._req("POST", "/api/hubbot/reports", {"title": "주간 성과", "results": results})

    def test_conclusion_first_and_counted_by_code(self) -> None:
        status, body = self._create(self._results(headline="방문은 1.5배로 늘고 있지만 목표까지 500회가 남았습니다."))
        self.assertEqual(status, 201, body)
        report = body["report"]
        self.assertEqual(report["summary"], "방문은 1.5배로 늘고 있지만 목표까지 500회가 남았습니다.")
        md = report["body_md"]
        self.assertTrue(md.startswith("**방문은 1.5배로"))
        self.assertIn("가까워지는 중: 방문(누적) 1,500회 (+500회), 목표 2,000회(제안)의 75%", md)
        self.assertIn("지금 속도면 약 10일 뒤 목표", md)
        for earlier, later in [("## 지금 어디인가", "## 정하실 일 1건"), ("## 정하실 일 1건", "## 안내 페이지"), ("## 안내 페이지", "## 그동안 한 일")]:
            self.assertLess(md.index(earlier), md.index(later))
        self.assertNotIn("추천: 추천", md)
        html = report["body_html"]
        self.assertIn("75% · ", html)
        self.assertNotIn("<script", html)
        self.assertIn("안내 페이지", body["chat_text"])
        self.assertNotIn("글 3편", body["chat_text"])
        self.assertIn("[[report:", body["open_marker"])

    def test_a_figure_that_is_not_in_its_record_is_refused(self) -> None:
        for wrong, told in [
            ({"value": 1600}, "1600"),
            ({"value": 500}, "500"),
            ({"source": ""}, "출처"),
            ({"source": "state:99"}, "state:99"),
            ({"target_source": None}, "목표치"),
        ]:
            status, body = self._create(self._results(self._measure(**wrong)))
            self.assertEqual(status, 400, (wrong, body))
            self.assertIn(told, body["message"])

    def _message(self, message_id: int, text: str, sender: str = "b1", kind: str = "peer") -> None:
        with sqlite3.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO messages (id, from_id, to_id, text, sent_at, from_kind) VALUES (?, ?, 'human', ?, '2026-01-11T00:00:00Z', ?)",
                (message_id, sender, text, kind),
            )

    def test_only_a_figure_counts_as_a_figure(self) -> None:
        self._message(900, "2026-12-30 09:20 v1.2.3 #130 12월 25일, 문의 40건 감소, 방문 -70회, 1.5만 원, glm-5.3, 1,000-2,000, 3억 7천만 원")
        for value, stands in [
            (40, True), (-70, True), (15000, True), (1000, True), (2000, True),
            (-40, False), (70, False), (2026, False), (12, False), (30, False), (20, False), (130, False), (25, False), (5.3, False), (1.5, False), (3, False), (70000000, False), (370000000, True),
        ]:
            measure = self._measure(value=value, source="message:900", previous=None)
            status, body = self._create(self._results(measure))
            self.assertEqual(status, 201 if stands else 400, (value, body))

    def test_a_figure_in_a_sentence_needs_a_record_too(self) -> None:
        for wrong in ("방문이 700회 늘었습니다.", "절반인 45%가 검색에서 왔습니다."):
            for results in (self._results(headline=wrong), self._results(decisions=[{"question": wrong}])):
                status, body = self._create(results)
                self.assertEqual(status, 400, (wrong, body))
                self.assertIn("근거", body["message"])
            results = self._results()
            results["areas"][0]["meaning"] = wrong
            self.assertEqual(self._create(results)[0], 400, wrong)
        self._state(5, "유입의 45%가 검색", "2026-01-11T00:00:00Z")
        results = self._results(headline="방문은 11일에 1,500회였고 45%가 검색에서 왔습니다.")
        results["areas"][0]["sources"] = ["state:2", "state:5"]
        status, body = self._create(results)
        self.assertEqual(status, 201, body)

    def test_what_a_sentence_may_say_freely(self) -> None:
        self._state(5, "광고비 1억 2천만 원, 유입 -41%", "2026-01-11T00:00:00Z")
        for text, stands in [
            ("1/15에 다시 재고, 2주 뒤 3회차에 정합니다. 28일에 바꿨습니다.", True),
            ("광고비 1억2천만원으로 유입이 41% 줄었습니다.", True),
            ("목표까지 -500회입니다.", True),
            ("광고비 1억 3천만 원", False), ("광고비 2천만 원", False), ("5-10% 늘었습니다.", False), ("9999일", False), ("9999회차", False), ("조회 13/31%", False),
        ]:
            results = self._results()
            results["areas"][0].update(meaning=text, sources=["state:2", "state:5"])
            status, body = self._create(results)
            self.assertEqual(status, 201 if stands else 400, (text, body))

    def test_a_name_with_a_digit_is_no_figure(self) -> None:
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT INTO peers (id, pid, cwd, registered_at, last_seen, alias) VALUES ('p7', 1, '', '', '', '도우미77')")
        for text, stands in [("도우미77이 다시 연결했습니다.", True), ("도우미 77명이 왔습니다.", False)]:
            results = self._results()
            results["areas"][0]["failed"] = text
            status, body = self._create(results)
            self.assertEqual(status, 201 if stands else 400, (text, body))

    def test_the_page_shows_how_far_past_a_limit(self) -> None:
        results = self._results()
        results["areas"][0]["measures"][0].update(better="down", target=1000)
        html = self._create(results)[1]["report"]["body_html"]
        self.assertIn('class="bar over"', html)
        self.assertIn("더 줄이기", html)

    def test_a_next_step_claims_nothing_uncounted(self) -> None:
        for what, stands in [("1/20까지 제목 3개를 바꿔 봅니다.", True), ("지난달 9,999회 나온 제목을 다시 씁니다.", False), ("전환율 7%를 지킵니다.", False)]:
            results = self._results()
            results["areas"][0]["next"][0]["what"] = what
            status, body = self._create(results)
            self.assertEqual(status, 201 if stands else 400, (what, body))

    def test_a_list_of_work_is_no_report(self) -> None:
        done = {"unit": "편", "window": "오늘", "value": 3, "source": "state:2", "previous": None, "target": None}
        status, body = self._create(self._results(self._measure(name="쓴 글", **done), self._measure(name="고친 글", **done)))
        self.assertEqual(status, 400, body)
        self.assertIn("activity", body["message"])

    def test_an_unfit_record_is_refused(self) -> None:
        self._state(3, "방문 1,500회", "2026-01-12T00:00:00Z")
        self._state(4, "방문 1,500회", "2026-01-12T00:00:00Z")
        self._message(901, "방문 1,500회", sender="hubbot")
        self._message(902, "방문 1,500회", kind="system")
        with sqlite3.connect(self.db_path) as db:
            db.execute("UPDATE shared_states SET poison_flagged = 1 WHERE id = 3")
            db.execute("UPDATE shared_states SET superseded_by = 2 WHERE id = 4")
        for source in ("state:3", "state:4", "message:901", "message:902"):
            status, body = self._create(self._results(self._measure(source=source)))
            self.assertEqual(status, 400, (source, body))
        # An old record is where the figure before is read from.
        status, body = self._create(self._results(self._measure(previous=1500, previous_source="state:4")))
        self.assertEqual(status, 201, body)

    def test_too_much_is_sent_back_not_cut(self) -> None:
        for over in ({"headline": "가" * 161}, {"decisions": [{"question": f"{at}?"} for at in range(7)]}):
            status, body = self._create(self._results(**over))
            self.assertEqual(status, 400, body)
        for wrong in ({"value": "1,500회"}, {"window": None}):
            status, body = self._create(self._results(self._measure(**wrong)))
            self.assertEqual(status, 400, (wrong, body))

    def test_a_rolling_window_has_no_forecast(self) -> None:
        status, body = self._create(self._results(self._measure(window="7일")))
        self.assertEqual(status, 201, body)
        self.assertNotIn("지금 속도면", body["report"]["body_md"])

    def test_the_viewer_copy_has_the_styles(self) -> None:
        _, body = self._create(self._results())
        self.assertIn("data-openhubbot-report-base", body["report"]["view_html"])
        self.assertNotIn("data-openhubbot-report-base", body["report"]["body_html"])

    def test_every_problem_is_told_at_once(self) -> None:
        status, body = self._create({"headline": "", "areas": [{"name": "안내", "measures": [], "next": []}]})
        self.assertEqual(status, 400)
        for part in ("결론", "결과 지표", "다음 수"):
            self.assertIn(part, body["message"])

    def test_an_unread_measure_says_why_and_how(self) -> None:
        empty = {"name": "전환율", "value": None}
        status, body = self._create(self._results(empty))
        self.assertEqual(status, 400)
        self.assertIn("missing", body["message"])
        status, body = self._create(self._results({**empty, "missing": "로그인이 없음", "how": "분석 봇이 1/14에 읽음"}))
        self.assertEqual(status, 201, body)
        self.assertIn("전환율 못 읽음", body["report"]["body_md"])
        self.assertIn("로그인이 없음", body["report"]["body_html"])

    def test_a_target_is_confirmed_only_by_a_person(self) -> None:
        self._message(910, "목표는 2,000회로 하자", sender="dashboard")
        self._message(911, "목표 2,000회를 제안합니다")
        with sqlite3.connect(self.db_path) as db:
            for row in [
                (7, "2,000회", "approved", None, None),
                (8, "1안 2,000회, 2안 3,000회", "approved", '["1안 2,000회","2안 3,000회"]', "2안 3,000회"),
                (9, "목표 고르기", "approved", '["1안 2,000회","2안 3,000회"]', "1안 2,000회"),
                (10, "2,000회", "pending", None, None),
            ]:
                db.execute(
                    "INSERT INTO human_approvals (id, requester_id, requester_alias, target_human_id, title, summary, status, options_json, selected_option, created_at) "
                    "VALUES (?, 'b1', 'b1', 'human', '방문 목표', ?, ?, ?, ?, '2026-01-01T00:00:00Z')", row)
        for source, confirmed in [
            ("approval:7", True), ("approval:8", False), ("approval:9", True), ("approval:10", False),
            ("message:910", True), ("message:911", False), ("state:1", False),
        ]:
            status, body = self._create(self._results(self._measure(target_source=source)))
            self.assertEqual(status, 201, (source, body))
            self.assertEqual("(제안)" not in body["report"]["body_md"], confirmed, source)

    def test_less_can_be_better_and_text_is_escaped(self) -> None:
        measure = self._measure(name="<b>문의</b>", unit="건", value=1000, source="state:1", previous=1500, previous_source="state:2", better="down", target=30, target_source="state:2")
        status, body = self._create(self._results(measure))
        self.assertEqual(status, 201, body)
        self.assertIn("가까워지는 중", body["report"]["body_md"])
        self.assertNotIn("<b>문의", body["report"]["body_html"])


class DepartmentResultsTests(HubBotReportsBrokerBase):
    """Where the hub keeps goals and readings itself, the report takes them from there."""

    def _company(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        # Goals are the owner's to set, so from a signed-in page.
        if not getattr(self, "cookie", ""):
            session = urllib.request.Request(f"{self.base}/api/auth/session", data=b"{}", method="POST",
                                             headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json", "Origin": self.base})
            with urllib.request.urlopen(session, timeout=5.0) as response:
                self.cookie = response.headers["Set-Cookie"].split(";")[0]
        status, payload = self._req("POST", f"/api/hubbot/company/{path}", body, token=None, headers={"Cookie": self.cookie, "Origin": self.base})
        self.assertIn(status, (200, 201), payload)
        return payload

    def setUp(self) -> None:
        super().setUp()
        self._company("units", {"name": "작은 가게", "goal": "오래 가는 가게"})
        parent = self._req("GET", "/api/hubbot/company")[1]["units"][0]["id"]
        for name, extra in (("단골 관리", {"target": 30, "target_state": "confirmed", "target_by": "2030-03-31"}), ("새 메뉴", {})):
            self._company("units", {"name": name, "goal": f"{name}의 목표", "parent_id": parent, "measures": [
                {"name": "다시 온 손님", "unit": "명", "how": "장부", **extra}, {"name": "보낸 쿠폰", "unit": "장", "kind": "activity", "source": "hub", "how": "done_7d"}]})
        units = self._req("GET", "/api/hubbot/company")[1]["units"]
        self.measures = {unit["name"]: next((m["id"] for m in unit["measures"] if m["kind"] == "result"), 0) for unit in units}
        for value, at in ((10, "2026-01-01T00:00:00Z"), (15, "2026-01-11T00:00:00Z")):
            self._read("단골 관리", value, at)

    def _read(self, name: str, value: int | None, at: str) -> None:
        self._company("readings", {"measure_id": self.measures[name], "value": value, "note": "로그인이 풀림", "read_at": at, "source_ref": "장부"})

    def _report(self, *names: str, **over: Any) -> tuple[int, dict[str, Any]]:
        areas = [{"name": name, "measures": [], "meaning": "단골이 돌아오고 있습니다.", "next": [{"what": "안부 묻기", "owner": "점원", "due": "1/20"}]} for name in names]
        return self._req("POST", "/api/hubbot/reports", {"title": "성과", "results": {"headline": "단골이 늘었습니다.", "areas": areas, **over}})

    def test_goals_and_figures_come_from_the_hub(self) -> None:
        status, body = self._report("단골관리", "새 메뉴")
        self.assertEqual(status, 201, body)
        md = body["report"]["body_md"]
        self.assertIn("목표: 단골 관리의 목표", md)
        self.assertIn("가까워지는 중: 다시 온 손님 15명 (+5명), 목표 30명의 50%", md)
        self.assertIn("목표 30명, 2030/3/31까지, 1/1 10명에서 +5명, 지금 속도면 약 30일 뒤 목표", md)
        self.assertNotIn("(제안)", md)
        self.assertIn("아직 잰 적이 없습니다.", md)
        self.assertNotIn("보낸 쿠폰", md)

    def test_no_department_is_left_out_unseen(self) -> None:
        status, body = self._report("단골 관리")
        self.assertEqual(status, 400)
        self.assertIn("- 새 메뉴: 새 메뉴의 목표 | 다시 온 손님 못 읽음", body["message"])
        # Nothing at all brings back where everyone stands, to write from.
        status, body = self._req("POST", "/api/hubbot/reports", {"title": "성과", "results": {}})
        self.assertIn("다시 온 손님 15명 (+5명), 목표 30명의 50%", body["message"])
        self.assertNotIn("headline", body["message"])
        status, body = self._report("단골 관리", "새 메뉴", "오늘 한 일")
        self.assertEqual(status, 400)
        self.assertIn("오늘 한 일: 회사에 없는 부서", body["message"])
        status, body = self._report("단골 관리", only_some=True)
        self.assertEqual(status, 201, body)

    def test_the_first_call_tells_how_the_work_really_stands(self) -> None:
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT INTO peers (id, pid, cwd, registered_at, last_seen, alias) VALUES ('p1', 1, '', '', '2026-01-09T00:00:00Z', '점원')")
            db.execute("INSERT INTO tasks (id, title, status, latest_update, created_at, updated_at) VALUES (8, '안부', 'in_progress', '', '2026-01-10T00:00:00Z', '2026-01-10T00:00:00Z')")
            unit = db.execute("SELECT id FROM company_units WHERE name = '단골 관리'").fetchone()[0]
            bets = [{"kind": "execute", "title": "안부 묻기", "bot_id": "p1", "measure_id": self.measures["단골 관리"], "expect": 1, "days": 7, "message": "", "task_id": 8}]
            db.execute("INSERT INTO company_cycles (unit_id, no, state, started_at, review_at, situation, bets_json) VALUES (?, 1, 'draft', '2026-01-11T00:00:00Z', '2026-01-18T00:00:00Z', '손님의 62%가 한 번만 옵니다.', ?)", (unit, json.dumps(bets)))
        told = self._report("새 메뉴")[1]["message"]
        for part in ("조사한 상황(1/11에 쓴 글): 손님의 62%가 한 번만 옵니다.", "계획만 있고 아직 시작하지 않음", "task:8 진행 중으로 적힘, 1/10 갱신, 남긴 글 없음", "1/9부터 접속이 없음"):
            self.assertIn(part, told)
        # What the hub looked into itself needs no further source.
        self.assertEqual(self._report("단골 관리", only_some=True, headline="단골 관리가 늦습니다.")[0], 201)
        area = {"name": "단골 관리", "measures": [], "meaning": "62%가 한 번만 옵니다.", "next": [{"what": "안부 묻기", "owner": "점원", "due": "2027-01-04"}]}
        status, body = self._req("POST", "/api/hubbot/reports", {"title": "성과", "results": {"headline": "단골이 적습니다.", "areas": [area], "only_some": True}})
        self.assertEqual(status, 201, body)
        self.assertIn("(점원, 1/4)", body["report"]["body_md"])

    def test_a_note_is_no_sentence(self) -> None:
        for over, told in [({"headline": "방문 정체 — 발행 관문이 급함"}, "습니다"), ({"headline": "모든 부서가 0~36%입니다."}, "한 범위로"), ({"decisions": [{"question": "광고 처리"}]}, "질문으로")]:
            status, body = self._report("단골 관리", only_some=True, **over)
            self.assertEqual(status, 400, body)
            self.assertIn(told, body["message"])

    def test_a_target_turned_down_is_none(self) -> None:
        with sqlite3.connect(self.db_path) as db:
            db.execute("UPDATE company_measures SET target_state = 'declined'")
        status, body = self._report("단골 관리", only_some=True)
        self.assertEqual(status, 201, body)
        self.assertIn("목표치 없음: 다시 온 손님 15명", body["report"]["body_md"])

    def test_a_failed_reading_is_no_figure(self) -> None:
        self._read("단골 관리", None, "2026-01-18T00:00:00Z")
        status, body = self._report("단골 관리", only_some=True)
        self.assertEqual(status, 201, body)
        self.assertIn("못 읽음: 로그인이 풀림. 마지막으로 읽은 값은 1/11 15명입니다.", body["report"]["body_md"])

    def test_a_unit_that_only_groups_bots_is_left_alone(self) -> None:
        parent = self._req("GET", "/api/hubbot/company")[1]["units"][0]["id"]
        self._company("units", {"name": "야간 조", "goal": "", "parent_id": parent, "unit_kind": "org"})
        status, body = self._report("단골 관리", "새 메뉴")
        self.assertEqual(status, 201, body)

    def test_what_is_kept_under_a_limit_has_a_share_too(self) -> None:
        with sqlite3.connect(self.db_path) as db:
            db.execute("UPDATE company_measures SET better = 'down', target = 20 WHERE id = ?", (self.measures["단골 관리"],))
        status, body = self._report("단골 관리", only_some=True, headline="한도의 75%를 썼습니다.")
        self.assertEqual(status, 201, body)
        status, body = self._report("단골 관리", only_some=True, headline="한도의 74%를 썼습니다.")
        self.assertEqual(status, 400, body)
