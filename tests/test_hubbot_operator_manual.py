"""Guardrail tests for the embedded HubBot self-operator manual.

Prevents CLI/flag drift between `operator_manual.rs` and the Go `peers` CLI
sources, and enforces the portable-shipped-product contract (no personal
paths, hosts, or tokens).
"""

from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
MANUAL_PATH = ROOT / "services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs"
GO_SOURCES = [ROOT / "cmd/peers/main.go"] + [
    path
    for directory in (ROOT / "internal/connect", ROOT / "internal/setup")
    for path in sorted(directory.rglob("*.go"))
]

EXPECTED_TOPICS = [
    "overview",
    "herdr",
    "cli",
    "openbot",
    "acp",
    "service",
    "env_and_state",
    "troubleshooting",
]
FORBIDDEN_TERMS = (
    "/Users/",
    "kwak",
    "insightflo.si",
    "zc5pq1ot",
    "herdr-sessions.json",
    "CLAUDE_PEERS_ALLOW_SELF_UPDATE",
)


class HubBotOperatorManualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manual = MANUAL_PATH.read_text(encoding="utf-8")
        cls.go_text = "\n".join(path.read_text(encoding="utf-8") for path in GO_SOURCES)

    def test_manual_declares_all_eight_topics(self) -> None:
        match = re.search(
            r"OPERATOR_MANUAL_TOPICS\s*:\s*&\[&str\]\s*=\s*&\[(.*?)\];",
            self.manual,
            re.DOTALL,
        )
        self.assertIsNotNone(match, "OPERATOR_MANUAL_TOPICS declaration missing")
        topics = re.findall(r'"([a-z_]+)"', match.group(1))
        self.assertEqual(topics, EXPECTED_TOPICS)

    def test_every_mentioned_cli_flag_exists_in_go_cli_sources(self) -> None:
        flags = sorted(set(re.findall(r"--([a-z][a-z0-9-]*)", self.manual)))
        self.assertTrue(flags, "manual should mention real CLI flags")
        missing = [flag for flag in flags if f'"{flag}"' not in self.go_text]
        self.assertEqual(
            missing,
            [],
            f"operator_manual.rs references flags absent from Go CLI sources: {missing}",
        )

    def test_manual_has_no_personal_paths_hosts_or_tokens(self) -> None:
        for term in FORBIDDEN_TERMS:
            self.assertNotIn(term, self.manual, f"personal/forbidden term leaked: {term}")

    def test_manual_uses_placeholder_hub_url_and_keeps_env_var_names(self) -> None:
        self.assertIn("<hub-url>", self.manual)
        for env_name in (
            "CLAUDE_PEERS_BROKER_URL",
            "CLAUDE_PEERS_BROKER_AUTH",
            "CLAUDE_PEERS_HUB_TOKEN",
            "CLAUDE_PEERS_NAME",
            "PEERS_STATE_DIR",
            "CLAUDE_PEERS_STATE_DIR",
        ):
            self.assertIn(env_name, self.manual)

    def test_env_discovery_order_matches_config_env_go(self) -> None:
        ordered = [
            "--env-file",
            "PEERS_ENV_FILE",
            "PEERS_BRIDGE_ENV_FILE",
            "~/.peers-bridge/hub.env",
            "~/.config/peers-bridge/hub.env",
            "~/.peers-bridge/client.env",
            "./.env",
        ]
        positions = [self.manual.find(item) for item in ordered]
        self.assertTrue(all(pos >= 0 for pos in positions), positions)
        self.assertEqual(positions, sorted(positions), "env discovery order drifted")


if __name__ == "__main__":
    unittest.main()
