"""Issue #288: future schedules, closed-fact retention and ownership hints."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
from test_hubbot_rust_proxy import HubBotRustProxyTestCase


def _iso(delta: timedelta = timedelta()) -> str:
    moment = datetime.now(timezone.utc) + delta
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Issue288ContextTests(HubBotRustProxyTestCase):
    use_rust_mock = False

    def _context(self) -> dict:
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        return context

    def _stalled_titles(self) -> list[str]:
        status, payload = self.request("GET", "/api/hubbot/briefing")
        self.assertEqual(status, 200, payload)
        return sorted(task["title"] for task in payload["briefing"]["stalled_tasks"])

    def _schedule(self, task_id: int | None, status: str, at: str, updated: str, title: str = "slot") -> None:
        self.sqlite_exec(
            """
            INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at,
                status, task_id, created_at, updated_at)
            VALUES ('bot-x', 't', ?, 'PRIVATE-DM-WHY', 'PRIVATE-DM-DETAILS', ?, ?, ?, ?, ?)
            """,
            (title, at, status, task_id, updated, updated),
        )

    def test_only_future_pending_schedules_suppress_stall(self) -> None:
        bot = self.create_peer("SlotBot")
        ids = {}
        for name in ("future-only", "overdue", "mixed", "unscheduled", "future-hold", "done-and-future"):
            status, payload = self.request(
                "POST",
                "/api/tasks",
                {"title": name, "assignees": [bot], "status": "in_progress", "dispatch": False},
            )
            self.assertEqual(status, 201, payload)
            ids[name] = int(payload["task"]["id"])
        self.sqlite_exec("DELETE FROM bot_schedules")
        self.sqlite_exec("UPDATE tasks SET status = 'in_progress', updated_at = '2020-01-01T00:00:00.000Z'")
        future, past, now = _iso(timedelta(days=2)), _iso(-timedelta(days=2)), _iso()
        self._schedule(ids["future-only"], "pending", future, now)
        self._schedule(ids["overdue"], "pending", past, now)
        self._schedule(ids["mixed"], "pending", future, now)
        self._schedule(ids["mixed"], "pending", past, now)
        self._schedule(ids["future-hold"], "hold", future, now)
        self._schedule(ids["done-and-future"], "done", past, now)
        self._schedule(ids["done-and-future"], "pending", future, now)
        self.assertEqual(
            self._stalled_titles(),
            ["future-hold", "mixed", "overdue", "unscheduled"],
        )

    def test_recent_done_schedules_are_bounded_recent_and_body_free(self) -> None:
        self._schedule(42, "done", _iso(), _iso(), "done-0")
        for index in range(1, 8):
            self._schedule(None, "done", _iso(), _iso(-timedelta(minutes=index)), f"done-{index}")
        self._schedule(None, "done", _iso(), _iso(-timedelta(hours=30)), "too-old")
        self._schedule(None, "pending", _iso(timedelta(days=1)), _iso(), "still-open")
        context = self._context()
        rows = context["recent_done_schedules"]
        self.assertEqual([row["title"] for row in rows], [f"done-{i}" for i in range(6)])
        self.assertEqual(set(rows[0]), {"id", "title", "bot_id", "task_id", "updated_at"})
        self.assertEqual(rows[0]["task_id"], 42)
        self.assertEqual(set(rows[1]), {"id", "title", "bot_id", "updated_at"})
        self.assertNotIn("PRIVATE-DM", json.dumps(rows))
        self.assertIn("still-open", [row["title"] for row in context["schedules"]])

    def _state(self, key: str, status: str, summary: str = "s") -> None:
        now = _iso()
        self.sqlite_exec(
            """
            INSERT INTO shared_states (topic_key, topic, bot_id, bot_alias, status,
                summary, next_action, created_at, updated_at)
            VALUES (?, ?, 'bot-x', 'bot-x', ?, ?, '', ?, ?)
            """,
            (key, key, status, summary, now, now),
        )

    def test_more_than_three_recently_closed_facts_survive(self) -> None:
        for index in range(12):
            self._state(f"open-{index}", "in_progress")
        for index in range(8):
            self._state(f"closed-{index}", "done")
        states = self._context()["shared_states"]
        self.assertEqual(sum(1 for item in states if item["status"] == "done"), 8, states)

    def test_long_closed_facts_do_not_starve_open_decisions(self) -> None:
        for index in range(3):
            self._state(f"decision-{index}", "decided", "결정" * 70)
        for index in range(8):
            self._state(f"closed-{index}", "done", "완료" * 70)
        states = self._context()["shared_states"]
        self.assertEqual(sum(1 for item in states if item["status"] == "decided"), 3, states)
        self.assertLessEqual(len(json.dumps(states, ensure_ascii=False, separators=(",", ":")).encode()), 4000)

    def test_compacted_hint_keeps_domain_and_topic_ownership(self) -> None:
        for index in range(45):
            peer_id = f"bot-{index:04d}"
            self.sqlite_exec(
                """
                INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen,
                    alias, alias_key, alias_custom, role, managed, status, kind, alias_history)
                VALUES (?, 0, '/w/repo', '부산 정산 담당', ?, ?, ?, ?, 0, 'bot', 1,
                    'online', 'openbot', '[]')
                """,
                (peer_id, _iso(), _iso(), f"OpenBot-Rep-{index:04d}", f"openbot-rep-{index:04d}"),
            )
        self._state("파댕 리포트", "in_progress")
        self.sqlite_exec("UPDATE shared_states SET bot_id = 'bot-0000'")
        peers = self._context()["peers"]
        hint = next(peer for peer in peers if peer.get("id") == "bot-0000")["capability_hint"]
        self.assertIn("부산 정산 담당", hint)
        self.assertIn("파댕 리포트", hint)
        self.assertLessEqual(len(hint), 96)
