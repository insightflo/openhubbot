"""Peer identity survival tests for HubBot internal-context peer compaction.

Regression tests for the systemic peer identity resolution failure where HubBot
returned `⛔ 대상(헌터)을(를) 찾을 수 없습니다.`: when the internal-context peer
list exceeds its byte budget, `compactInternalContextPeerForBudget` and
`coreInternalContextPeer` must never drop the identity fields
(`display_name`, `agent_name`, `alias_history`) that target resolution needs,
and `slimInternalContextPeers` must ship renamed bots' `alias_history`.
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

# Mirrors HUBBOT_INTERNAL_CONTEXT_PEERS_MAX_BYTES in broker.remote-hub.ts.
PEERS_CAP_BYTES = 12_000
# Mirrors HUBBOT_INTERNAL_CONTEXT_PEER_ALIAS_HISTORY_MAX in broker.remote-hub.ts.
ALIAS_HISTORY_CAP = 5
SUMMARY_TEXT = ("부산 지역 리서치 및 시장 조사 담당 " * 8)[:80]


class HubBotInternalContextPeerIdentityTests(HubBotRustProxyTestCase):
    use_rust_mock = False

    def _seed_child_bots(self, count: int, history_entries: int) -> dict[str, dict[str, Any]]:
        """Inserts managed openbot child rows with Korean agent names, long
        summaries, and alias histories directly into the peers table.

        Each peer's alias is an internal slug while `display_name` /
        `agent_name` are Korean host-reported agent names, mirroring the
        `OpenBot-Instabox-Rep` / `인대표` shape that used to become unresolvable.
        """
        now = "2026-11-24T00:00:00.000Z"
        seeded: dict[str, dict[str, Any]] = {}
        for index in range(count):
            peer_id = f"bot-{index:04d}"
            alias = f"OpenBot-Instabox-Rep-{index:04d}"
            agent_name = f"인대표{index:02d}"
            agent_id = f"agent-{index:04d}"
            history = [
                f"OpenBot-Instabox-Rep-legacy-{entry:03d}-{index:04d}"
                for entry in range(history_entries)
            ]
            self.sqlite_exec(
                """
                INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen,
                    alias, alias_key, alias_custom, role, managed, status, kind,
                    host_id, agent_id, alias_history)
                VALUES (?, 0, '/tmp', ?, ?, ?, ?, ?, 0, 'bot', 1, 'online',
                    'openbot', 'host-seed', ?, ?)
                """,
                (
                    peer_id,
                    SUMMARY_TEXT,
                    now,
                    now,
                    alias,
                    alias.lower(),
                    agent_id,
                    json.dumps(history, ensure_ascii=False),
                ),
            )
            self.sqlite_exec(
                "INSERT OR REPLACE INTO host_agents (host_id, agent_id, name) VALUES (?, ?, ?)",
                ("host-seed", agent_id, agent_name),
            )
            seeded[peer_id] = {
                "alias": alias,
                "display_name": agent_name,
                "agent_name": agent_name,
                "alias_history": [entry.lower() for entry in history[-ALIAS_HISTORY_CAP:]],
            }
        return seeded

    def _seed_custom_alias_peer(self, alias: str, agent_name: str) -> str:
        """A peer whose `display_name` (custom alias) differs from `agent_name`."""
        # Earlier registered_at so this peer sorts first and always survives
        # the core-path tail truncation.
        now = "2026-11-23T00:00:00.000Z"
        peer_id = f"bot-{alias}"
        self.sqlite_exec(
            """
            INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen,
                alias, alias_key, alias_custom, role, managed, status, kind,
                host_id, agent_id, alias_history)
            VALUES (?, 0, '/tmp', ?, ?, ?, ?, ?, 1, 'bot', 1, 'online',
                'openbot', 'host-seed', 'agent-custom', '[]')
            """,
            (peer_id, SUMMARY_TEXT, now, now, alias, alias.lower()),
        )
        self.sqlite_exec(
            "INSERT OR REPLACE INTO host_agents (host_id, agent_id, name) VALUES (?, ?, ?)",
            ("host-seed", "agent-custom", agent_name),
        )
        return peer_id

    def _context_peers(self) -> list[dict[str, Any]]:
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        peers = context.get("peers")
        self.assertIsInstance(peers, list)
        return list(peers)

    def _seeded_bots(self, peers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return {
            str(peer.get("id")): peer
            for peer in peers
            if str(peer.get("id", "")).startswith("bot-")
        }

    def test_alias_history_ships_with_identity_when_under_budget(self) -> None:
        seeded = self._seed_child_bots(count=4, history_entries=6)
        bots = self._seeded_bots(self._context_peers())
        for peer_id, expected in seeded.items():
            peer = bots.get(peer_id)
            self.assertIsNotNone(peer, f"{peer_id} missing from context peers")
            self.assertEqual(peer.get("alias"), expected["alias"])
            self.assertEqual(peer.get("display_name"), expected["display_name"])
            self.assertEqual(peer.get("agent_name"), expected["agent_name"])
            # History ships as a JSON array capped to the last 5 entries so
            # renamed bots stay resolvable by previous aliases.
            self.assertEqual(peer.get("alias_history"), expected["alias_history"])

    def test_a_name_that_another_agent_has_now_is_not_a_former_alias(self) -> None:
        self._seed_child_bots(count=2, history_entries=0)
        self.sqlite_exec(
            "UPDATE peers SET alias_history = ? WHERE id = 'bot-0000'",
            (json.dumps(["기획", "옛이름", "인대표01", "조사"], ensure_ascii=False),),
        )
        for agent_id, name in (("agent-new", "기획"), ("agent-other", "조사(베타)")):
            self.sqlite_exec(
                "INSERT INTO host_agents (host_id, agent_id, name) VALUES ('host-seed', ?, ?)", (agent_id, name)
            )
        self.sqlite_exec(
            """INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen, alias, alias_key, role, managed, status, kind)
               VALUES ('host-seed', 0, '', '', '2026-11-24T00:00:00.000Z', '2026-11-24T00:00:00.000Z', '랩', '랩', 'openbot', 1, 'online', 'openbot-host')"""
        )
        peers = {peer["id"]: peer for peer in self._context_peers()}
        self.assertEqual(peers["bot-0000"].get("alias_history"), ["옛이름"])
        self.assertEqual(peers["host-seed"].get("unregistered_agents"), ["기획", "조사(베타)"])

    def test_budget_compaction_preserves_identity_fields(self) -> None:
        # 35 peers with 80-char Korean summaries push the raw slim list past
        # the 12 KB peer budget, while the compacted rows still fit: exactly
        # the compactInternalContextPeerForBudget path.
        seeded = self._seed_child_bots(count=35, history_entries=1)
        peers = self._context_peers()
        bots = self._seeded_bots(peers)
        self.assertEqual(set(bots), set(seeded), "compaction must not drop peers")
        for peer_id, expected in seeded.items():
            peer = bots[peer_id]
            # Identity fields survive compaction.
            self.assertEqual(peer.get("alias"), expected["alias"], peer_id)
            self.assertEqual(peer.get("display_name"), expected["display_name"], peer_id)
            self.assertEqual(peer.get("agent_name"), expected["agent_name"], peer_id)
            self.assertEqual(peer.get("alias_history"), expected["alias_history"], peer_id)
            # Verbose non-identity metadata is what gets stripped instead.
            self.assertNotIn("summary", peer, peer_id)
        self.assertLessEqual(
            len(json.dumps(peers, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            PEERS_CAP_BYTES,
        )

    def test_core_projection_preserves_identity_when_compacted_list_still_over_budget(self) -> None:
        # 60 peers with 6-entry alias histories stay over the 12 KB budget even
        # after compaction, forcing the last-resort coreInternalContextPeer
        # path. The list may truncate, but identity fields never disappear.
        seeded = self._seed_child_bots(count=60, history_entries=6)
        custom_id = self._seed_custom_alias_peer("커스텀대표", "별명대표")
        peers = self._context_peers()
        bots = self._seeded_bots(peers)
        self.assertLess(len(bots), len(seeded) + 1, "expected the core path to truncate the list")
        self.assertIn(custom_id, bots, "first-registered custom peer must survive truncation")
        for peer_id, peer in bots.items():
            if peer_id == custom_id:
                # display_name == alias here, so the core projection keeps the
                # value once (under `alias`, deduplicated); agent_name differs
                # and is always kept.
                self.assertEqual(peer.get("alias"), "커스텀대표")
                self.assertIn(peer.get("display_name"), (None, "커스텀대표"))
                self.assertEqual(peer.get("agent_name"), "별명대표")
                continue
            expected = seeded[peer_id]
            self.assertEqual(peer.get("alias"), expected["alias"], peer_id)
            self.assertEqual(peer.get("display_name"), expected["display_name"], peer_id)
            self.assertEqual(peer.get("alias_history"), expected["alias_history"], peer_id)
            self.assertIn("status", peer, peer_id)
            self.assertNotIn("summary", peer, peer_id)
        self.assertLessEqual(
            len(json.dumps(peers, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            PEERS_CAP_BYTES,
        )

    def test_a_person_stays_a_person_however_long_the_list_is(self) -> None:
        # HubBot goes ahead without a card only on a person's own message, and
        # tells people, hosts and outside bots from the owner's own bots by
        # these fields. All of them registered last on purpose.
        others = (("person-1", "HUMAN", "peer"), ("host-1", "openbot", "openbot-host"), ("outside-1", "external", "openbot"))
        for count, history_entries, is_cut in ((35, 1, False), (60, 6, True)):
            with self.subTest(bots=count):
                self.sqlite_exec("DELETE FROM peers WHERE id LIKE 'bot-%' OR id LIKE '%-1'")
                self._seed_child_bots(count=count, history_entries=history_entries)
                for peer_id, role, kind in others:
                    self.sqlite_exec(
                        """INSERT INTO peers (id, pid, cwd, summary, registered_at, last_seen, alias, alias_key, role, managed, status, kind)
                           VALUES (?, 0, '', '', '2026-11-25T00:00:00.000Z', '2026-11-25T00:00:00.000Z', ?, ?, ?, 0, 'online', ?)""",
                        (peer_id, peer_id, peer_id, role, kind),
                    )
                peers = {str(peer["id"]): peer for peer in self._context_peers()}
                self.assertNotIn("summary", peers["bot-0000"], "the list must be over its budget")
                self.assertEqual(len(self._seeded_bots(list(peers.values()))) < count, is_cut)
                self.assertEqual(peers["person-1"].get("role"), "human")
                for peer in peers.values():
                    if peer["id"].startswith("bot-"):
                        self.assertEqual(peer.get("kind"), "openbot")
                        self.assertNotIn("role", peer)
                if not is_cut:
                    self.assertEqual(peers["host-1"].get("kind"), "openbot-host")
                    self.assertEqual(peers["outside-1"].get("role"), "external")
