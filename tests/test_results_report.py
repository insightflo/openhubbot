"""Results reports: every figure is traced to a hub record, compared by code,
and laid out with the conclusion first."""

from __future__ import annotations

import sqlite3
from typing import Any

from tests.test_hubbot_reports import HubBotReportsBrokerBase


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
        self._state(2, "방문 1,500회, 문의 30건", "2026-01-11T00:00:00Z")

    def _measure(self, **over: Any) -> dict[str, Any]:
        return {
            "name": "방문", "unit": "회", "window": "누적",
            "value": 1500, "source": "state:2", "previous": 1000, "previous_source": "state:1",
            "target": 2000, "target_source": "state:1", **over,
        }

    def _results(self, *measures: dict[str, Any], **over: Any) -> dict[str, Any]:
        return {
            "headline": "방문은 늘고 있지만 목표까지 500회가 남았습니다.",
            "period": "1월 1일~11일",
            "areas": [{
                "name": "안내 페이지", "goal": "더 많은 사람이 찾는다",
                "measures": list(measures) or [self._measure()],
                "meaning": "지금 방법이 통합니다.", "worked": "검색 제목", "failed": "광고",
                "activity": "글 3편을 올림",
                "next": [{"what": "제목을 더 고치기", "owner": "작성 봇", "due": "1/15"}],
            }],
            "decisions": [{"question": "광고를 멈출까요?", "recommend": "멈추기", "by": "1/13"}],
            **over,
        }

    def _create(self, results: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self._req("POST", "/api/hubbot/reports", {"title": "주간 성과", "results": results})

    def test_conclusion_first_and_counted_by_code(self) -> None:
        status, body = self._create(self._results())
        self.assertEqual(status, 201, body)
        report = body["report"]
        self.assertEqual(report["summary"], "방문은 늘고 있지만 목표까지 500회가 남았습니다.")
        md = report["body_md"]
        self.assertTrue(md.startswith("**방문은 늘고 있지만"))
        self.assertIn("가까워지는 중: 방문(누적) 1,500회 (+500회), 목표 2,000회(제안)의 75%", md)
        self.assertIn("지금 속도면 약 10일 뒤 목표", md)
        for earlier, later in [("## 지금 어디인가", "## 정하실 일 1건"), ("## 정하실 일 1건", "## 안내 페이지"), ("## 안내 페이지", "## 그동안 한 일")]:
            self.assertLess(md.index(earlier), md.index(later))
        html = report["body_html"]
        self.assertIn("목표의 75%", html)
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

    def test_a_target_a_person_approved_is_no_proposal(self) -> None:
        with sqlite3.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO human_approvals (id, requester_id, requester_alias, target_human_id, title, summary, status, created_at) "
                "VALUES (7, 'b1', 'b1', 'human', '방문 목표', '2,000회', 'approved', '2026-01-01T00:00:00Z')"
            )
        status, body = self._create(self._results(self._measure(target_source="approval:7")))
        self.assertEqual(status, 201, body)
        self.assertNotIn("(제안)", body["report"]["body_md"])

    def test_less_can_be_better_and_text_is_escaped(self) -> None:
        measure = self._measure(name="<b>문의</b>", unit="건", value=1000, source="state:1", previous=1500, previous_source="state:2", better="down", target=30, target_source="state:2")
        status, body = self._create(self._results(measure))
        self.assertEqual(status, 201, body)
        self.assertIn("가까워지는 중", body["report"]["body_md"])
        self.assertNotIn("<b>문의", body["report"]["body_html"])
