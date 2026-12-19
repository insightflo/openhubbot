"""Regression tests for GitHub issue #207: canonical bot_id/assignee resolution
in broker ledger list queries.

HubBot called `list_bot_schedules(bot_id="헌터")` and got 0 schedules even
though the hub had slot #46 under the canonical peer id `mgjqq5rv` with
`host_agents.name = "헌터"` (while `peers.alias` was the OpenBot UUID slug
`OpenBot-Mac-agent-e7d1e4c4`). The read-only ledger filters
(`GET /api/schedules?bot_id=`, `GET /api/tasks?assignee=`,
`GET /api/shared-states?bot_id=`) must resolve display names
(`host_agents.name` / dashboard `display_name`), current aliases, and renamed
bots' `alias_history` entries to the canonical peer id before applying the
equality filter — on both the broker side and the Rust HubBot side.
"""

from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path
from typing import Any

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
from test_hubbot_rust_proxy import HubBotRustProxyTestCase

# Canonical peer ids mirroring the issue #207 reproduction: the ledger rows
# store these ids while humans/HubBot address the bots by display name.
HUNTER_PEER_ID = "mgjqq5rv"
HUNTER_ALIAS = "OpenBot-Mac-agent-e7d1e4c4"
HUNTER_AGENT_NAME = "헌터"
HUNTER_HOST_ID = "host-mac-e7d1"
HUNTER_AGENT_ID = "agent-e7d1e4c4"

# A renamed bot: current alias is a fresh UUID slug, its former display alias
# only survives in peers.alias_history.
RENAMED_PEER_ID = "bot-renamed-0001"
RENAMED_ALIAS = "OpenBot-Mac-agent-9f31aa77"
RENAMED_FORMER_ALIAS = "옛헌터"
RENAMED_AGENT_NAME = "리서처"
RENAMED_AGENT_ID = "agent-9f31aa77"

NOW = "2026-12-20T00:00:00.000Z"
SCHEDULE_AT = "2026-12-20T16:59:00.000Z"


class ScheduleBotIdAliasFilterTests(HubBotRustProxyTestCase):
    use_rust_mock = False

    def setUp(self) -> None:
        super().setUp()
        self._seed_openbot_child(
            peer_id=HUNTER_PEER_ID,
            alias=HUNTER_ALIAS,
            agent_id=HUNTER_AGENT_ID,
            agent_name=HUNTER_AGENT_NAME,
            alias_history="[]",
        )
        self._seed_openbot_child(
            peer_id=RENAMED_PEER_ID,
            alias=RENAMED_ALIAS,
            agent_id=RENAMED_AGENT_ID,
            agent_name=RENAMED_AGENT_NAME,
            alias_history=json.dumps([RENAMED_FORMER_ALIAS], ensure_ascii=False),
        )
        self.hunter_schedule = self._create_schedule(HUNTER_PEER_ID, "Shipmas 마감 전 계정·크레딧 준비 완료 확인")
        self.renamed_schedule = self._create_schedule(RENAMED_PEER_ID, "리서치 자료 정리")
        self.hunter_task = self._create_task(HUNTER_PEER_ID, "헌터 업무")
        self.renamed_task = self._create_task(RENAMED_PEER_ID, "리서처 업무")
        self.hunter_state = self._create_shared_state(HUNTER_PEER_ID, "헌터 계정 준비")
        self.renamed_state = self._create_shared_state(RENAMED_PEER_ID, "리서치 진행")

    def _seed_openbot_child(
        self,
        *,
        peer_id: str,
        alias: str,
        agent_id: str,
        agent_name: str,
        alias_history: str,
    ) -> None:
        """Managed openbot child with a UUID-slug alias and a Korean
        host_agents.name, exactly the identity shape that used to make
        display-name queries return 0 rows."""
        self.sqlite_exec("DELETE FROM peers WHERE id = ?", (peer_id,))
        self.sqlite_exec(
            """
            INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen,
                alias, alias_key, alias_custom, role, managed, status, kind,
                host_id, agent_id, alias_history)
            VALUES (?, 0, '/tmp', ?, ?, ?, ?, ?, 0, 'bot', 1, 'online',
                'openbot', ?, ?, ?)
            """,
            (
                peer_id,
                f"{agent_name} test openbot child",
                NOW,
                NOW,
                alias,
                alias.lower(),
                HUNTER_HOST_ID,
                agent_id,
                alias_history,
            ),
        )
        self.sqlite_exec(
            "INSERT OR REPLACE INTO host_agents (host_id, agent_id, name) VALUES (?, ?, ?)",
            (HUNTER_HOST_ID, agent_id, agent_name),
        )

    def _create_schedule(self, bot_id: str, title: str) -> dict[str, Any]:
        status, payload = self.request(
            "POST",
            "/api/schedules",
            {
                "bot_id": bot_id,
                "theme": "Shipmas 해커톤",
                "title": title,
                "why": "마감 전 준비 상태 확인",
                "details": "계정·크레딧 준비 완료 여부 점검",
                "scheduled_at": SCHEDULE_AT,
                "duration_min": 30,
            },
        )
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload["ok"])
        return payload["schedule"]

    def _create_task(self, assignee_id: str, title: str) -> dict[str, Any]:
        self.sqlite_exec(
            """
            INSERT INTO tasks (title, description, status, assignees_json,
                responded_json, updates_json, created_by, created_at, updated_at)
            VALUES (?, '', 'in_progress', ?, '[]', '[]', 'dashboard', ?, ?)
            """,
            (title, json.dumps([assignee_id]), NOW, NOW),
        )
        row = self.sqlite_one("SELECT id FROM tasks WHERE title = ? ORDER BY id DESC", (title,))
        assert row is not None
        return {"id": row[0], "title": title, "assignees": [assignee_id]}

    def _create_shared_state(self, bot_id: str, topic: str) -> dict[str, Any]:
        self.sqlite_exec(
            """
            INSERT INTO shared_states (topic_key, topic, bot_id, bot_alias,
                status, summary, next_action, needs_ceo_decision, superseded_by,
                created_at, updated_at)
            VALUES (?, ?, ?, '', 'in_progress', ?, '', 0, NULL, ?, ?)
            """,
            (topic.lower(), topic, bot_id, f"{topic} 요약", NOW, NOW),
        )
        row = self.sqlite_one("SELECT * FROM shared_states WHERE topic = ? ORDER BY id DESC", (topic,))
        assert row is not None
        columns = ["id", "topic_key", "topic", "bot_id", "bot_alias", "status", "summary",
                   "next_action", "needs_ceo_decision", "schedule_id", "task_id",
                   "source_message_id", "superseded_by", "created_at", "updated_at"]
        return dict(zip(columns, row))

    def _get(self, path: str, **params: str) -> tuple[int, dict[str, Any]]:
        query = urllib.parse.urlencode({key: value for key, value in params.items() if value})
        status, payload = self.request("GET", f"{path}?{query}" if query else path)
        return status, payload

    def test_schedules_filter_resolves_display_name_and_uuid_alias(self) -> None:
        # The exact issue #207 reproduction: display name "헌터" must NOT
        # return 0 schedules; it must resolve to the canonical mgjqq5rv id.
        for bot_id in (HUNTER_AGENT_NAME, HUNTER_ALIAS, HUNTER_PEER_ID):
            status, payload = self._get("/api/schedules", bot_id=bot_id)
            self.assertEqual(status, 200, payload)
            self.assertTrue(payload["ok"])
            ids = {row["id"] for row in payload["schedules"]}
            self.assertIn(self.hunter_schedule["id"], ids, f"bot_id={bot_id!r} must resolve")
            self.assertEqual(
                {row["bot_id"] for row in payload["schedules"]},
                {HUNTER_PEER_ID},
            )

    def test_schedules_filter_resolves_renamed_bot_alias_history(self) -> None:
        status, payload = self._get("/api/schedules", bot_id=RENAMED_FORMER_ALIAS)
        self.assertEqual(status, 200, payload)
        ids = {row["id"] for row in payload["schedules"]}
        self.assertIn(self.renamed_schedule["id"], ids)
        self.assertEqual(
            {row["bot_id"] for row in payload["schedules"]},
            {RENAMED_PEER_ID},
        )
        # The current agent name resolves too.
        status, payload = self._get("/api/schedules", bot_id=RENAMED_AGENT_NAME)
        self.assertEqual(status, 200, payload)
        self.assertIn(
            self.renamed_schedule["id"],
            {row["id"] for row in payload["schedules"]},
        )

    def test_tasks_assignee_filter_resolves_display_name_and_alias_history(self) -> None:
        for assignee in (HUNTER_AGENT_NAME, HUNTER_ALIAS, HUNTER_PEER_ID, RENAMED_FORMER_ALIAS):
            status, payload = self._get("/api/tasks", assignee=assignee)
            self.assertEqual(status, 200, payload)
            tasks = payload["tasks"]
            self.assertTrue(tasks, f"assignee={assignee!r} must resolve to tasks")
            for task in tasks:
                self.assertIn(HUNTER_PEER_ID if assignee != RENAMED_FORMER_ALIAS else RENAMED_PEER_ID, task["assignees"])

    def test_shared_states_filter_resolves_display_name_and_alias_history(self) -> None:
        for bot_id in (HUNTER_AGENT_NAME, HUNTER_ALIAS, HUNTER_PEER_ID, RENAMED_FORMER_ALIAS):
            status, payload = self._get("/api/shared-states", bot_id=bot_id)
            self.assertEqual(status, 200, payload)
            states = payload["states"]
            self.assertTrue(states, f"bot_id={bot_id!r} must resolve to states")
            expected_bot = RENAMED_PEER_ID if bot_id == RENAMED_FORMER_ALIAS else HUNTER_PEER_ID
            self.assertEqual({row["bot_id"] for row in states}, {expected_bot})

    def test_unknown_filter_value_keeps_plain_equality_semantics(self) -> None:
        # An unknown name must not throw: it stays a plain filter with 0 rows.
        status, payload = self._get("/api/schedules", bot_id="존재하지않는봇")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["schedules"], [])
        status, payload = self._get("/api/tasks", assignee="존재하지않는봇")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["tasks"], [])
        status, payload = self._get("/api/shared-states", bot_id="존재하지않는봇")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["states"], [])

    def test_rpc_list_schedules_resolves_display_name(self) -> None:
        # The MCP `list_schedules` tool shares queryBotSchedules, so
        # HubBot's bot_id=헌터 call resolves the same way.
        status, payload = self.request(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_schedules", "arguments": {"bot_id": HUNTER_AGENT_NAME}},
            },
        )
        self.assertEqual(status, 200, payload)
        inner = json.loads(payload["result"]["content"][0]["text"])
        rows = inner.get("schedules") or []
        self.assertTrue(rows, "RPC list_schedules must resolve display names")
        self.assertEqual({row["bot_id"] for row in rows}, {HUNTER_PEER_ID})


if __name__ == "__main__":
    unittest.main()
