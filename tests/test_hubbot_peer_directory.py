"""Peer capability_hint directory tests for HubBot internal-context peers.

Track O1: every peer entry surfaced to HubBot carries a bounded (<= 160
chars), secret-free `capability_hint` combining role/summary, host/client
clues, the workspace basename from `cwd`, and up to 3 recent shared_states
topics owned by that peer. The hint must survive both budget compaction
paths (`compactInternalContextPeerForBudget` and `coreInternalContextPeer`)
alongside the identity fields (`display_name`, `agent_name`, `alias_history`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
from test_hubbot_rust_proxy import HubBotRustProxyTestCase

# Mirrors HUBBOT_INTERNAL_CONTEXT_PEER_CAPABILITY_HINT_MAX_CHARS in broker.remote-hub.ts.
CAPABILITY_HINT_MAX_CHARS = 160
# Mirrors HUBBOT_INTERNAL_CONTEXT_PEERS_MAX_BYTES in broker.remote-hub.ts.
PEERS_CAP_BYTES = 12_000
SUMMARY_TEXT = ("부산 지역 리서치 및 시장 조사 담당 " * 8)[:80]


class HubBotPeerCapabilityDirectoryTests(HubBotRustProxyTestCase):
    use_rust_mock = False

    def _seed_host(self, host_id: str = "host-mac", alias: str = "OpenBot-Mac") -> None:
        """Inserts an openbot-host runtime row so child peers resolve `host_name`."""
        now = "2026-11-24T00:00:00.000Z"
        self.sqlite_exec(
            """
            INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen,
                alias, alias_key, alias_custom, role, managed, status, kind)
            VALUES (?, 0, ?, ?, ?, ?, ?, ?, 0, 'host', 1, 'online', 'openbot-host')
            """,
            (host_id, "/opt/hosts", "host runtime", now, now, alias, alias.lower()),
        )

    def _seed_peer(
        self,
        peer_id: str,
        *,
        cwd: str = "/Users/dev/Projects/peers_bridge",
        summary: str = "리서치 봇",
        role: str = "bot",
        alias: str = "research-bot",
        registered_at: str = "2026-11-24T00:00:00.000Z",
    ) -> None:
        self.sqlite_exec(
            """
            INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen,
                alias, alias_key, alias_custom, role, managed, status, kind,
                host_id, agent_id, alias_history)
            VALUES (?, 0, ?, ?, ?, ?, ?, ?, 0, ?, 1, 'online', 'openbot',
                'host-mac', ?, '[]')
            """,
            (peer_id, cwd, summary, registered_at, registered_at, alias, alias.lower(), role, peer_id),
        )
        self.sqlite_exec(
            "INSERT OR REPLACE INTO host_agents (host_id, agent_id, name) VALUES (?, ?, ?)",
            ("host-mac", peer_id, alias),
        )

    def _seed_shared_state(self, topic_key: str, topic: str, bot_id: str, updated_at: str) -> None:
        self.sqlite_exec(
            """
            INSERT INTO shared_states (topic_key, topic, bot_id, bot_alias, status,
                summary, next_action, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'in_progress', '진행 중', '다음 단계', ?, ?)
            """,
            (topic_key, topic, bot_id, bot_id, updated_at, updated_at),
        )

    def _context_peers(self) -> list[dict[str, Any]]:
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        peers = context.get("peers")
        self.assertIsInstance(peers, list)
        return list(peers)

    def test_capability_hint_includes_role_host_workspace_and_topic_clues(self) -> None:
        self._seed_host()
        self._seed_peer("bot-research", alias="research-bot")
        self._seed_shared_state("t1", "파댕 정산 리포트", "research-bot", "2026-11-24T01:00:00.000Z")
        self._seed_shared_state("t2", "스프린트 계획", "research-bot", "2026-11-24T02:00:00.000Z")
        peers = self._context_peers()
        peer = next(entry for entry in peers if entry.get("id") == "bot-research")
        hint = peer.get("capability_hint")
        self.assertIsInstance(hint, str, peer)
        self.assertIn("bot", hint, hint)
        self.assertIn("OpenBot-Mac", hint, hint)
        self.assertIn("peers_bridge", hint, hint)
        self.assertIn("스프린트 계획", hint, hint)
        self.assertIn("파댕 정산 리포트", hint, hint)

    def test_capability_hint_is_bounded_and_never_leaks_secrets(self) -> None:
        self._seed_host()
        long_secret_cwd = "/Users/dev/secret-home/very-long-workspace-name-12345"
        self._seed_peer(
            "bot-secret",
            alias="secret-bot",
            cwd=long_secret_cwd,
            summary=SUMMARY_TEXT,
        )
        self._seed_shared_state("s1", SUMMARY_TEXT, "secret-bot", "2026-11-24T01:00:00.000Z")
        peers = self._context_peers()
        peer = next(entry for entry in peers if entry.get("id") == "bot-secret")
        hint = peer.get("capability_hint")
        self.assertIsInstance(hint, str, peer)
        self.assertLessEqual(len(hint), CAPABILITY_HINT_MAX_CHARS, hint)
        # Secret-free: no absolute path, home prefix, or slash-separated leak.
        self.assertNotIn("/", hint, hint)
        self.assertNotIn(long_secret_cwd, hint, hint)
        self.assertNotIn("Users", hint, hint)
        self.assertNotIn("secret-home", hint, hint)
        # Workspace clue is the basename only.
        self.assertIn("very-long-workspace-name-12345"[:30], hint, hint)

    def test_capability_hint_topic_count_is_capped_at_three(self) -> None:
        self._seed_host()
        self._seed_peer("bot-owner", alias="owner-bot")
        for index in range(6):
            self._seed_shared_state(
                f"tk-{index}",
                f"topic-{index}",
                "owner-bot",
                f"2026-11-24T0{index}:00:00.000Z",
            )
        peers = self._context_peers()
        peer = next(entry for entry in peers if entry.get("id") == "bot-owner")
        hint = peer.get("capability_hint")
        self.assertIsInstance(hint, str, peer)
        self.assertIn("topics:", hint, hint)
        topics_segment = hint.split("topics:", 1)[1].split("|", 1)[0].strip()
        topics = [item for item in topics_segment.split(",") if item.strip()]
        # Most recent 3 only, newest first.
        self.assertEqual(topics, ["topic-5", "topic-4", "topic-3"], hint)
        self.assertNotIn("topic-2", hint, hint)

    def test_existing_peer_identity_fields_remain_intact(self) -> None:
        self._seed_host()
        self._seed_peer("bot-identity", alias="identity-bot")
        peers = self._context_peers()
        peer = next(entry for entry in peers if entry.get("id") == "bot-identity")
        # Existing identity fields stay exactly as before; capability_hint is
        # purely additive.
        self.assertEqual(peer.get("alias"), "identity-bot", peer)
        self.assertEqual(peer.get("display_name"), "identity-bot", peer)
        self.assertEqual(peer.get("agent_name"), "identity-bot", peer)
        self.assertIn(peer.get("alias_history"), (None, []), peer)
        self.assertIn("status", peer, peer)
        self.assertIn("capability_hint", peer, peer)

    def test_budget_compaction_preserves_capability_hint_and_identity(self) -> None:
        # Short ASCII fields keep the compacted list under the 12 KB peer
        # budget while the raw slim list exceeds it, exercising exactly the
        # compactInternalContextPeerForBudget path.
        now = "2026-11-24T00:00:00.000Z"
        seeded: dict[str, dict[str, str]] = {}
        for index in range(45):
            peer_id = f"bot-{index:04d}"
            alias = f"OpenBot-Instabox-Rep-{index:04d}"
            agent_name = f"인대표{index:02d}"
            self.sqlite_exec(
                """
                INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen,
                    alias, alias_key, alias_custom, role, managed, status, kind,
                    host_id, agent_id, alias_history)
                VALUES (?, 0, '/workspace/peers_bridge', 'ops bot for repo work', ?, ?,
                    ?, ?, 0, 'bot', 1, 'online', 'openbot', 'host-mac', ?, '[]')
                """,
                (peer_id, now, now, alias, alias.lower(), peer_id),
            )
            self.sqlite_exec(
                "INSERT OR REPLACE INTO host_agents (host_id, agent_id, name) VALUES (?, ?, ?)",
                ("host-mac", peer_id, agent_name),
            )
            seeded[peer_id] = {"alias": alias, "agent_name": agent_name}
        peers = self._context_peers()
        bots = {str(peer.get("id")): peer for peer in peers if str(peer.get("id", "")).startswith("bot-")}
        self.assertEqual(set(bots), set(seeded), "compaction must not drop peers")
        for peer_id, peer in bots.items():
            alias = seeded[peer_id]["alias"]
            agent_name = seeded[peer_id]["agent_name"]
            self.assertEqual(peer.get("alias"), alias, peer_id)
            self.assertEqual(peer.get("display_name"), agent_name, peer_id)
            self.assertIn(peer.get("agent_name"), (None, agent_name), peer_id)
            self.assertIn(peer.get("alias_history"), (None, []), peer_id)
            # Verbose non-identity metadata is what gets stripped instead.
            self.assertNotIn("summary", peer, peer_id)
            # Under byte pressure the hint is clipped to its compact role
            # clue (still present, still bounded), never dropped.
            hint = peer.get("capability_hint")
            self.assertIsInstance(hint, str, peer_id)
            self.assertTrue(hint.startswith("bot"), peer_id)
            self.assertLessEqual(len(hint), 24, f"{peer_id}: {hint}")
        self.assertLessEqual(
            len(json.dumps(peers, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            PEERS_CAP_BYTES,
        )

    def test_core_projection_preserves_capability_hint_when_compacted_list_still_over_budget(self) -> None:
        # 60 peers with long Korean summaries stay over the 12 KB budget even
        # after compaction, forcing the last-resort coreInternalContextPeer
        # path. The list may truncate, but capability_hint must survive
        # alongside identity fields on every surviving peer.
        now = "2026-11-24T00:00:00.000Z"
        seeded: dict[str, dict[str, str]] = {}
        for index in range(60):
            peer_id = f"bot-{index:04d}"
            alias = f"OpenBot-Instabox-Rep-{index:04d}"
            agent_name = f"인대표{index:02d}"
            self.sqlite_exec(
                """
                INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen,
                    alias, alias_key, alias_custom, role, managed, status, kind,
                    host_id, agent_id, alias_history)
                VALUES (?, 0, '/tmp', ?, ?, ?, ?, ?, 0, 'bot', 1, 'online',
                    'openbot', 'host-mac', ?, '[]')
                """,
                (peer_id, SUMMARY_TEXT, now, now, alias, alias.lower(), peer_id),
            )
            self.sqlite_exec(
                "INSERT OR REPLACE INTO host_agents (host_id, agent_id, name) VALUES (?, ?, ?)",
                ("host-mac", peer_id, agent_name),
            )
            seeded[peer_id] = {"alias": alias, "agent_name": agent_name}
        peers = self._context_peers()
        bots = {str(peer.get("id")): peer for peer in peers if str(peer.get("id", "")).startswith("bot-")}
        self.assertLess(len(bots), len(seeded), "expected the core path to truncate the list")
        for peer_id, peer in bots.items():
            alias = seeded[peer_id]["alias"]
            agent_name = seeded[peer_id]["agent_name"]
            self.assertEqual(peer.get("alias"), alias, peer_id)
            self.assertIn(peer.get("agent_name"), (None, agent_name), peer_id)
            self.assertIn("status", peer, peer_id)
            self.assertNotIn("summary", peer, peer_id)
            hint = peer.get("capability_hint")
            self.assertIsInstance(hint, str, peer_id)
            self.assertLessEqual(len(hint), CAPABILITY_HINT_MAX_CHARS, f"{peer_id}: {hint}")
        self.assertLessEqual(
            len(json.dumps(peers, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            PEERS_CAP_BYTES,
        )
