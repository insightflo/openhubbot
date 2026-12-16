"""Portable public default HubBot operating guidelines (backend).

Covers the distribution-safe default guideline catalog, GET /api/hubbot/config
visibility, the one-time idempotent startup auto-seed (fresh hub + upgrade),
the never-resurrect-a-deleted-rule invariant, the on-demand seed endpoint and
the legacy cold-hub snapshot invariants.
"""

from __future__ import annotations

import json
import subprocess
import unittest
from typing import Any

import tests.test_hubbot_ops as hub_broker_ops
from tests.test_hubbot_ops import HubBotOpsTestCase, SEEDED_DEFAULT_GUIDELINE_COUNT, _wait_for

PRIVATE_TERMS = (
    "a1",
    "instabox",
    "kwak",
    "오대표",
    "윈대표",
    "insightflo.si",
    "openbot-mac",
    "hermes-a1",
    "proxmox",
    "헌터",
    "섭스",
)
GUIDELINE_IDS = {
    "status-first",
    "balanced-delegation",
    "verify-before-alert",
    "single-chat-room",
    "dossier-provenance",
    "self-audit-first",
    "approval-gate",
    "stall-recovery",
    "concise-ops-memory",
    "host_vs_agent_separation",
    "display_name_only",
    "room_evidence_first",
    "scheduled_routine_ownership",
    "proactive_fleet_and_decision_loop",
    "executive_time_and_tone",
    "secretary_action_boundary",
    "cross-room-read-scope",
    "intake-and-delayed-checkpoints",
}
# v4 catalog: the 2 Executive Secretary guidelines ride the same `default:<id>` tag scheme.
EXECUTIVE_GUIDELINE_IDS = {
    "executive_time_and_tone",
    "secretary_action_boundary",
}
# The 3 COO guidelines from the v3 catalog keep riding the same tag scheme.
COO_GUIDELINE_IDS = {
    "room_evidence_first",
    "scheduled_routine_ownership",
    "proactive_fleet_and_decision_loop",
}
# Rules that did not exist in the legacy v4 catalog.
V5_ONLY_GUIDELINE_IDS = {
    "verify-before-alert",
    "single-chat-room",
    "dossier-provenance",
    "self-audit-first",
    "cross-room-read-scope",
    "intake-and-delayed-checkpoints",
}
SEED_MARKER_KEY = "hubbot_default_guidelines_seeded_v7"
LEGACY_V5_SEED_MARKER_KEY = "hubbot_default_guidelines_seeded_v5"
LEGACY_V6_SEED_MARKER_KEY = "hubbot_default_guidelines_seeded_v6"
LEGACY_V4_SEED_MARKER_KEY = "hubbot_default_guidelines_seeded_v4"
LEGACY_V3_SEED_MARKER_KEY = "hubbot_default_guidelines_seeded_v3"
LEGACY_SEED_MARKER_KEY = "hubbot_default_guidelines_seeded_v2"

SYSTEM_PROMPT_ENGINE_SCRIPT = """
import {
  HUBBOT_TOOLS,
  buildDefaultOperatingGuidelinesPrompt,
  buildHubBotSystemPrompt,
} from __ENGINE_PATH__;

console.log(JSON.stringify({
  prompt: buildHubBotSystemPrompt({ fleetSummary: "에이전트 봇 0대 · 서버·호스트 0대" }),
  defaults: buildDefaultOperatingGuidelinesPrompt(),
  tools: HUBBOT_TOOLS.map((tool: any) => tool.name),
  broadcastTool: HUBBOT_TOOLS.find((tool: any) => tool.name === "broadcast_message") ?? null,
}));
"""


class DefaultGuidelinesTestCase(HubBotOpsTestCase):
    def config(self) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/hubbot/config")
        self.assertEqual(status, 200, payload)
        return payload

    def assert_public(self, value: Any) -> None:
        text = str(value).lower()
        for term in PRIVATE_TERMS:
            self.assertNotIn(term.lower(), text, f"private term leaked: {term}")

    def restart_broker(self) -> None:
        """Restart the broker against the same DB (upgrade/restart scenarios)."""
        self._stop_broker()
        self.broker = subprocess.Popen(
            ["bun", str(hub_broker_ops.BROKER_PATH)],
            cwd=hub_broker_ops.REPO_ROOT,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(self._health_ok, timeout=10.0, description="broker restart health")

    def seed_marker(self) -> str | None:
        row = self.sqlite_one("SELECT value FROM hub_settings WHERE key = ?", (SEED_MARKER_KEY,))
        return None if row is None else str(row[0])

    def test_config_exposes_public_defaults(self) -> None:
        payload = self.config()
        guidelines = payload.get("default_guidelines")
        prompt = payload.get("default_system_prompt")
        self.assertIsInstance(guidelines, list)
        self.assertEqual(len(guidelines), SEEDED_DEFAULT_GUIDELINE_COUNT)
        self.assertEqual({g["id"] for g in guidelines}, GUIDELINE_IDS)
        for guideline in guidelines:
            self.assertEqual(set(guideline.keys()), {"id", "category", "title", "rule", "tags"})
            self.assertTrue(guideline["title"].strip())
            self.assertTrue(guideline["rule"].strip())
            self.assertIsInstance(guideline["tags"], list)
            self.assertTrue(guideline["tags"])
            # Every guideline carries its own idempotence marker tag.
            self.assertIn(f"default:{guideline['id']}", guideline["tags"])
        self.assertIsInstance(prompt, str)
        self.assertTrue(prompt.strip())
        # The compact block stays bounded (18 portable v7 rules).
        self.assertLessEqual(len(prompt), 2600)
        # Both envelope readers see the defaults.
        config = payload.get("config") or {}
        self.assertEqual(config.get("default_guidelines"), guidelines)
        self.assertEqual(config.get("default_system_prompt"), prompt)
        # Distribution safety: zero private hosts, names or environments.
        self.assert_public(guidelines)
        self.assert_public(prompt)
        # The two public ops principles required for host/bot separation.
        by_id = {g["id"]: g for g in guidelines}
        self.assertIn("호스트", by_id["host_vs_agent_separation"]["title"])
        self.assertIn("표시 이름", by_id["display_name_only"]["title"])

    def test_fresh_hub_auto_seeds_all_public_guidelines(self) -> None:
        # No manual seed call: a brand-new hub must already ship the guidelines.
        self.assertEqual(self.seed_marker(), "1")
        memories = self.memories()
        self.assertEqual(len(memories), SEEDED_DEFAULT_GUIDELINE_COUNT)
        tags = {tag for memory in memories for tag in memory["tags"]}
        self.assertIn("default:host_vs_agent_separation", tags)
        self.assertIn("default:display_name_only", tags)
        for memory in memories:
            self.assertEqual(memory["kind"], "canon")
            self.assertTrue(memory["verified"])
            self.assertTrue(memory["active"])
            self.assertEqual(memory["source_bot"], "hubbot-default")
        self.assertEqual(self.snapshot()["hubbot"]["active_memories_count"], SEEDED_DEFAULT_GUIDELINE_COUNT)
        self.assert_public(memories)
        # Zero duplicates even though startup seeding ran exactly once.
        titles = [memory["title"] for memory in memories]
        self.assertEqual(len(titles), len(set(titles)))


    def test_task_rooms_expose_additive_task_status(self) -> None:
        bot = self.create_peer("RoomStatusBot")
        queued = self.create_task("대기 중인 첫 업무", [bot], status="queued", dispatch=False)
        done = self.create_task("완료된 두번째 업무", [bot], status="done", dispatch=False)
        self.assertEqual(queued["id"], 1)
        self.assertEqual(done["id"], 2)
        status, created = self.request(
            "POST",
            "/api/rooms",
            {"id": "grp:status-parity", "name": "Status Parity", "members": [bot]},
        )
        self.assertEqual(status, 201, created)

        status, api_payload = self.request("GET", "/api/rooms")
        self.assertEqual(status, 200, api_payload)
        status, alias_payload = self.request("GET", "/rooms")
        self.assertEqual(status, 200, alias_payload)
        self.assertEqual(api_payload, alias_payload)

        api_rooms = {room["id"]: room for room in api_payload["rooms"]}
        self.assertEqual(api_rooms["task:1"]["task_status"], "queued")
        self.assertEqual(api_rooms["task:2"]["task_status"], "done")
        self.assertNotIn("task_status", api_rooms["grp:status-parity"])
        self.assertEqual(
            set(api_rooms["grp:status-parity"].keys()),
            {"id", "name", "members", "bot_relay", "created_at", "updated_at"},
        )

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        context_rooms = {room["id"]: room for room in context["rooms"]}
        self.assertEqual(context_rooms["task:2"]["task_status"], "done")
        self.assertNotIn("task_status", context_rooms["grp:status-parity"])

    def test_restart_does_not_resurrect_a_deleted_guideline(self) -> None:
        victim = next(m for m in self.memories() if "default:host_vs_agent_separation" in m["tags"])
        status, payload = self.request("DELETE", f"/api/hubbot/memories/{victim['id']}")
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT - 1)

        self.restart_broker()

        # The marker is respected: an operator deletion is never undone by a restart.
        self.assertEqual(self.seed_marker(), "1")
        after = self.memories()
        self.assertEqual(len(after), SEEDED_DEFAULT_GUIDELINE_COUNT - 1)
        self.assertNotIn(victim["title"], {memory["title"] for memory in after})

        # The explicit "기본 지침 불러오기" action still restores it, once only.
        status, restored = self.request("POST", "/api/hubbot/memories/seed-defaults", {})
        self.assertEqual(status, 200, restored)
        self.assertEqual(restored["created_count"], 1)
        self.assertEqual(restored["skipped"], SEEDED_DEFAULT_GUIDELINE_COUNT - 1)
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT)

        status, again = self.request("POST", "/api/hubbot/memories/seed-defaults", {})
        self.assertEqual(status, 200, again)
        self.assertEqual(again["created_count"], 0)
        self.assertEqual(again["skipped"], SEEDED_DEFAULT_GUIDELINE_COUNT)
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT)

    def test_upgrade_preserves_existing_user_memories(self) -> None:
        # Simulate an upgraded hub: operator memory exists, marker is gone.
        memory = self.create_memory("배포 규칙", "금요일 18시 이후에는 배포하지 않는다")
        self.sqlite_exec("DELETE FROM hub_settings WHERE key = ?", (SEED_MARKER_KEY,))
        for row in self.memories():
            if row["source_bot"] == "hubbot-default":
                self.sqlite_exec("DELETE FROM hubbot_memories WHERE id = ?", (row["id"],))
        self.assertEqual(self.user_memories(), [memory])

        self.restart_broker()

        self.assertEqual(self.seed_marker(), "1")
        kept = self.user_memories()
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["id"], memory["id"])
        self.assertEqual(kept[0]["title"], "배포 규칙")
        self.assertEqual(kept[0]["rule"], "금요일 18시 이후에는 배포하지 않는다")
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT + 1)

    def test_upgrade_with_pre_seeded_titles_never_duplicates(self) -> None:
        """A hub seeded by an older release has the titles but no marker/tags."""
        payload = self.config()["default_guidelines"]
        self.sqlite_exec("DELETE FROM hub_settings WHERE key = ?", (SEED_MARKER_KEY,))
        for row in self.memories():
            self.sqlite_exec("DELETE FROM hubbot_memories WHERE id = ?", (row["id"],))
        for guideline in payload:
            self.create_memory(guideline["title"], guideline["rule"], source_bot="hubbot-default")
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT)

        self.restart_broker()

        # Title-fallback matching: no duplicate rows, no second seeding round.
        self.assertEqual(self.seed_marker(), "1")
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT)
        status, seeded = self.request("POST", "/api/hubbot/memories/seed-defaults", {})
        self.assertEqual(status, 200, seeded)
        self.assertEqual(seeded["created_count"], 0)
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT)

    def test_cold_start_snapshot_contract_unchanged(self) -> None:
        snap = self.snapshot()
        self.assertEqual(snap["peers"], [])
        self.assertEqual(snap["stats"]["messages_total"], 0)
        # 27-field snapshot contract stays byte-shaped: no new hubbot keys.
        self.assertEqual(len(snap["hubbot"].keys()), 27)
        self.assertEqual(snap["hubbot"]["active_memories_count"], SEEDED_DEFAULT_GUIDELINE_COUNT)

    def test_system_prompt_teaches_broadcast_and_structured_cards(self) -> None:
        script = SYSTEM_PROMPT_ENGINE_SCRIPT.replace(
            "__ENGINE_PATH__",
            json.dumps(str(hub_broker_ops.REPO_ROOT / "hubbot_engine.ts")),
        )
        out = hub_broker_ops._run_bun_script(script)
        prompt = out["prompt"]

        # Multi-bot sends must go through ONE broadcast_message call.
        self.assertIn("broadcast_message", prompt)
        self.assertIn("send_message_to_bot을 반복하지 말고", prompt)
        # Structured operational summaries use the shared `hubbot-card` block.
        self.assertIn("hubbot-card", prompt)
        self.assertIn("```hubbot-card", prompt)
        self.assertIn("title·subtitle·items·callout·actions", prompt)

        # Tool registry exposes the new bulk-send tool with its target modes.
        self.assertIn("broadcast_message", out["tools"])
        tool = out["broadcastTool"]
        self.assertIsNotNone(tool)
        self.assertEqual(
            tool["parameters"]["properties"]["target"]["enum"],
            ["online_bots", "all_bots", "room_all"],
        )
        self.assertIn("호스트", tool["description"])

        # The compact default-guidelines block keeps its bounded public contract.
        defaults = out["defaults"]
        self.assertTrue(defaults.strip())
        self.assertLessEqual(len(defaults), 2600)
        self.assert_public(prompt)
        self.assert_public(defaults)

    def test_pre_v5_upgrade_adds_missing_rules_and_preserves_legacy_rows(self) -> None:
        """A legacy pre-v5 hub gains missing rules while the manual long-task row survives."""
        v5_tags = {f"default:{gid}" for gid in V5_ONLY_GUIDELINE_IDS}
        self.sqlite_exec("DELETE FROM hub_settings WHERE key IN (?, ?)", (SEED_MARKER_KEY, LEGACY_V4_SEED_MARKER_KEY))
        # Remove only the rules introduced by v5, then add the legacy long-task
        # row that a real v4 hub may still carry. The seeder must preserve it.
        for memory in list(self.memories()):
            if set(memory["tags"]) & v5_tags:
                self.sqlite_exec("DELETE FROM hubbot_memories WHERE id = ?", (memory["id"],))
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT - len(V5_ONLY_GUIDELINE_IDS))
        legacy = self.create_memory(
            "긴 작업·병렬 작업 업무방 분리",
            "단답·간단 조회는 현재 대화방에서 바로 답하고, 다단계·장시간 작업은 별도 업무방이나 미션으로 분리해 진행 상황과 결과를 추적한다.",
            scope="global",
            tags=["rooms", "missions", "long-running", "default:long-task-isolation"],
            source_bot="hubbot-default",
        )
        self.sqlite_exec(
            "INSERT OR REPLACE INTO hub_settings (key, value) VALUES (?, ?)",
            (LEGACY_V4_SEED_MARKER_KEY, "1"),
        )

        self.restart_broker()

        self.assertEqual(self.seed_marker(), "1")
        after = self.memories()
        expected_count = SEEDED_DEFAULT_GUIDELINE_COUNT + 1  # + preserved legacy long-task row
        self.assertEqual(len(after), expected_count, after)
        titles = [m["title"] for m in after]
        self.assertEqual(len(titles), len(set(titles)))
        seeded_v5_tags = {
            tag for m in after for tag in m["tags"]
            if tag in v5_tags
        }
        self.assertEqual(seeded_v5_tags, v5_tags)
        preserved = next(m for m in after if "default:long-task-isolation" in m["tags"])
        self.assertEqual(preserved["id"], legacy["id"])
        self.assertEqual(preserved["rule"], legacy["rule"])
        self.assertTrue(preserved["active"])

    def test_v5_to_v7_migration_updates_untouched_rows_without_resurrection(self) -> None:
        """v5 → v7 upgrade updates untouched defaults in place but never restores deletions."""
        current = {g["id"]: g for g in self.config()["default_guidelines"]}
        untouched_id = "host_vs_agent_separation"
        edited_id = "display_name_only"
        deleted_id = "cross-room-read-scope"
        v5_untouched_rule = (
            "openbot-host 등 서버·실행 환경 호스트는 상태 모니터링·복구 대상일 뿐 "
            "업무 배정·유휴 추천 대상에서 제외하고, 실제 에이전트 봇에만 업무를 배정한다."
        )
        rows = {f"default:{m_id}": m for m_id in (untouched_id, edited_id, deleted_id) for m in self.memories() if f"default:{m_id}" in m["tags"]}
        self.assertEqual(set(rows), {f"default:{untouched_id}", f"default:{edited_id}", f"default:{deleted_id}"})
        untouched = rows[f"default:{untouched_id}"]
        edited = rows[f"default:{edited_id}"]
        deleted = rows[f"default:{deleted_id}"]

        # Rebuild a representative v5 hub: one untouched inactive row, one
        # operator-edited row, one deliberately deleted row, and only the v5 marker.
        self.sqlite_exec(
            "UPDATE hubbot_memories SET rule = ?, active = 0, updated_at = created_at WHERE id = ?",
            (v5_untouched_rule, untouched["id"]),
        )
        self.sqlite_exec(
            "UPDATE hubbot_memories SET rule = ?, active = 1, updated_at = created_at + 1 WHERE id = ?",
            ("사용자가 직접 다듬은 표시 이름 규칙", edited["id"]),
        )
        self.sqlite_exec("DELETE FROM hubbot_memories WHERE id = ?", (deleted["id"],))
        self.sqlite_exec("DELETE FROM hub_settings WHERE key = ?", (SEED_MARKER_KEY,))
        self.sqlite_exec(
            "INSERT OR REPLACE INTO hub_settings (key, value) VALUES (?, ?)",
            (LEGACY_V5_SEED_MARKER_KEY, "1"),
        )

        self.restart_broker()

        self.assertEqual(self.seed_marker(), "1")
        after = self.memories()
        self.assertEqual(len(after), SEEDED_DEFAULT_GUIDELINE_COUNT - 1)
        migrated = next(m for m in after if m["id"] == untouched["id"])
        self.assertEqual(migrated["title"], current[untouched_id]["title"])
        self.assertEqual(migrated["rule"], current[untouched_id]["rule"])
        self.assertEqual(migrated["tags"], current[untouched_id]["tags"])
        self.assertFalse(migrated["active"], "in-place migration must preserve the row's active flag")
        kept_edit = next(m for m in after if m["id"] == edited["id"])
        self.assertEqual(kept_edit["rule"], "사용자가 직접 다듬은 표시 이름 규칙")
        self.assertTrue(kept_edit["active"])
        self.assertNotIn(deleted["title"], {m["title"] for m in after})
        self.assertNotIn(f"default:{deleted_id}", {tag for m in after for tag in m["tags"]})

        # Restarting again is a no-op: the v7 marker now owns idempotence.
        self.restart_broker()
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT - 1)
        self.assertNotIn(deleted["title"], {m["title"] for m in self.memories()})


    def test_v6_to_v7_migration_updates_untouched_rows_without_resurrection(self) -> None:
        """v6 → v7 upgrade recognizes migrated v6 rows even when timestamps differ."""
        current = {g["id"]: g for g in self.config()["default_guidelines"]}
        untouched_id = "host_vs_agent_separation"
        edited_id = "display_name_only"
        deleted_id = "cross-room-read-scope"
        v6_untouched_rule = (
            "openbot-host 등 호스트는 모니터링·복구 대상일 뿐 "
            "업무 배정·유휴 추천에서 제외하고 실제 에이전트 봇에만 배정한다."
        )
        rows = {f"default:{m_id}": m for m_id in (untouched_id, edited_id, deleted_id) for m in self.memories() if f"default:{m_id}" in m["tags"]}
        self.assertEqual(set(rows), {f"default:{untouched_id}", f"default:{edited_id}", f"default:{deleted_id}"})
        untouched = rows[f"default:{untouched_id}"]
        edited = rows[f"default:{edited_id}"]
        deleted = rows[f"default:{deleted_id}"]

        # Rebuild a representative v6 hub: the untouched row carries the exact
        # v6 rule and `updated_at > created_at` from the earlier v5 → v6
        # migration, one row is operator-edited, one default is deleted, and only
        # the legacy v6 marker survives.
        self.sqlite_exec(
            "UPDATE hubbot_memories SET rule = ?, active = 0, updated_at = created_at + 1 WHERE id = ?",
            (v6_untouched_rule, untouched["id"]),
        )
        self.sqlite_exec(
            "UPDATE hubbot_memories SET rule = ?, active = 1, updated_at = created_at + 1 WHERE id = ?",
            ("사용자가 직접 다듬은 v6 표시 이름 규칙", edited["id"]),
        )
        self.sqlite_exec("DELETE FROM hubbot_memories WHERE id = ?", (deleted["id"],))
        self.sqlite_exec("DELETE FROM hub_settings WHERE key = ?", (SEED_MARKER_KEY,))
        self.sqlite_exec(
            "INSERT OR REPLACE INTO hub_settings (key, value) VALUES (?, ?)",
            (LEGACY_V6_SEED_MARKER_KEY, "1"),
        )

        self.restart_broker()

        self.assertEqual(self.seed_marker(), "1")
        after = self.memories()
        self.assertEqual(len(after), SEEDED_DEFAULT_GUIDELINE_COUNT - 1)
        migrated = next(m for m in after if m["id"] == untouched["id"])
        self.assertEqual(migrated["title"], current[untouched_id]["title"])
        self.assertEqual(migrated["rule"], current[untouched_id]["rule"])
        self.assertEqual(migrated["tags"], current[untouched_id]["tags"])
        self.assertFalse(migrated["active"], "in-place migration must preserve the row's active flag")
        kept_edit = next(m for m in after if m["id"] == edited["id"])
        self.assertEqual(kept_edit["rule"], "사용자가 직접 다듬은 v6 표시 이름 규칙")
        self.assertTrue(kept_edit["active"])
        self.assertNotIn(deleted["title"], {m["title"] for m in after})
        self.assertNotIn(f"default:{deleted_id}", {tag for m in after for tag in m["tags"]})

        # Restarting again is a no-op: the v7 marker now owns idempotence.
        self.restart_broker()
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT - 1)
        self.assertNotIn(deleted["title"], {m["title"] for m in self.memories()})

    def test_seed_defaults_is_idempotent(self) -> None:
        # Startup already seeded everything: a manual call is a pure no-op.
        status, first = self.request("POST", "/api/hubbot/memories/seed-defaults", {})
        self.assertEqual(status, 200, first)
        self.assertTrue(first["ok"])
        self.assertEqual(first["created_count"], 0)
        self.assertEqual(first["skipped"], SEEDED_DEFAULT_GUIDELINE_COUNT)
        self.assertEqual(first["created"], [])
        self.assertEqual(len(first["memories"]), SEEDED_DEFAULT_GUIDELINE_COUNT)
        self.assertEqual(self.snapshot()["hubbot"]["active_memories_count"], SEEDED_DEFAULT_GUIDELINE_COUNT)

        status, second = self.request("POST", "/api/hubbot/memories/seed-defaults", {})
        self.assertEqual(status, 200, second)
        self.assertEqual(second["created_count"], 0)
        self.assertEqual(second["skipped"], SEEDED_DEFAULT_GUIDELINE_COUNT)
        self.assertEqual(len(self.memories()), SEEDED_DEFAULT_GUIDELINE_COUNT)

    def test_non_api_seed_alias_auth_and_empty_body(self) -> None:
        status, payload = self.request("POST", "/hubbot/memories/seed-defaults", None, token=None)
        self.assertEqual(status, 401, payload)
        status, payload = self.request("POST", "/api/hubbot/memories/seed-defaults", None, token=None)
        self.assertEqual(status, 401, payload)
        # Empty body (no Content-Type) must succeed on both aliases with auth.
        status, payload = self.request("POST", "/hubbot/memories/seed-defaults", None)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["created_count"], 0)
        self.assertEqual(payload["skipped"], SEEDED_DEFAULT_GUIDELINE_COUNT)
        # Deleting one rule makes the endpoint create exactly that one.
        victim = self.memories()[0]
        status, payload = self.request("DELETE", f"/api/hubbot/memories/{victim['id']}")
        self.assertEqual(status, 200, payload)
        status, payload = self.request("POST", "/api/hubbot/memories/seed-defaults", None)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["created_count"], 1)
        self.assertEqual(payload["skipped"], SEEDED_DEFAULT_GUIDELINE_COUNT - 1)


if __name__ == "__main__":
    unittest.main()
