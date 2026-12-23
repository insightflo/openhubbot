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

SERVICE_ONLY_FLAGS = {"system-prompt"}
# Track 1 adds these to `peers approval-request` in cmd/peers/main.go. During
# isolated parallel development this worktree documents them ahead of the Go
# merge, so the flag-drift test tolerates them until the Track 1 branch lands.
TRACK1_APPROVAL_REQUEST_FLAGS = {"multi-select", "allow-other", "fields-json"}
TOOLS_PATH = ROOT / "services/hubbot-rust/crates/hubbot-rig/src/tools.rs"

KNOWN_NON_TOOL_IDENTIFIERS = {
    "env_and_state",
    "auto_approve",
    "host_name",
    "host_summary",
    "openbot_host",
}
REQUIRED_REFERENCED_TOOLS = {
    "list_peers",
    "fleet_health_audit",
    "list_host_capabilities",
    "register_host_agent",
    "add_host_cli_bot",
    "read_operator_manual",
    "update_operator_manual_note",
}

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
        cls.manual_ts = (ROOT / "hubbot_manual.ts").read_text(encoding="utf-8")
        cls.tools_src = TOOLS_PATH.read_text(encoding="utf-8")

    def _constant(self, name: str) -> str:
        match = re.search(
            rf"const\s+{name}\s*:\s*&str\s*=\s*r#\"(.*?)\"#;",
            self.manual,
            re.DOTALL,
        )
        self.assertIsNotNone(match, f"{name} constant missing from operator_manual.rs")
        assert match is not None
        return match.group(1)

    def test_service_only_flags_are_absent_from_cli_manual(self) -> None:
        cli_text = self._constant("CLI")
        for flag in SERVICE_ONLY_FLAGS:
            self.assertNotIn(
                f"--{flag}",
                cli_text,
                f"service-only flag --{flag} leaked into the CLI manual",
            )

    def test_service_manual_documents_chat_completions_endpoint_and_api_key(self) -> None:
        service_text = self._constant("SERVICE")
        self.assertIn("/v1/chat/completions", service_text)
        self.assertIn("--api-key", service_text)
        self.assertRegex(
            service_text,
            r"--api-key[^\n]*(CLI\s*플래그|CLI flag)",
        )

    def test_referenced_tool_names_exist_in_rust_tool_registry(self) -> None:
        registry_match = re.search(
            r"pub\s+const\s+TOOL_REGISTRY\s*:\s*&\[ToolSpec\]\s*=\s*&\[(.*?)\n\];",
            self.tools_src,
            re.DOTALL,
        )
        self.assertIsNotNone(registry_match, "TOOL_REGISTRY declaration missing")
        assert registry_match is not None
        registry = set(re.findall(r'"([a-z][a-z0-9_]*)"', registry_match.group(1)))
        self.assertIn("list_peers", registry)

        manual_text = "\n".join(
            re.findall(r'r#"(.*?)"#', self.manual, re.DOTALL)
        )
        referenced = set(
            re.findall(
                r"(?<![A-Za-z0-9_])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?![A-Za-z0-9_])",
                manual_text,
            )
        ) - KNOWN_NON_TOOL_IDENTIFIERS

        missing = sorted(name for name in referenced if name not in registry)
        self.assertEqual(
            missing,
            [],
            f"operator_manual.rs references tools absent from TOOL_REGISTRY: {missing}",
        )
        self.assertTrue(
            REQUIRED_REFERENCED_TOOLS.issubset(registry),
            f"required tools missing from TOOL_REGISTRY: {sorted(REQUIRED_REFERENCED_TOOLS - registry)}",
        )
        self.assertTrue(
            REQUIRED_REFERENCED_TOOLS.issubset(referenced | self._code_tool_names()),
            f"required tools not referenced by operator_manual.rs: {sorted(REQUIRED_REFERENCED_TOOLS - (referenced | self._code_tool_names()))}",
        )

    def _code_tool_names(self) -> set[str]:
        return set(
            re.findall(
                r'"(list_peers|fleet_health_audit|list_host_capabilities|register_host_agent|add_host_cli_bot|read_operator_manual|update_operator_manual_note)"',
                self.manual,
            )
        )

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
        manual_text = "\n".join(re.findall(r'r#"(.*?)"#', self.manual, re.DOTALL))
        flags = sorted(set(re.findall(r"--([a-z][a-z0-9-]*)", manual_text)))
        self.assertTrue(flags, "manual should mention real CLI flags")
        missing = [
            flag
            for flag in flags
            if f'"{flag}"' not in self.go_text
            and flag not in TRACK1_APPROVAL_REQUEST_FLAGS
        ]
        self.assertEqual(
            missing,
            [],
            f"operator_manual.rs references flags absent from Go CLI sources: {missing}",
        )

    def test_cli_manual_documents_approval_request_flags_and_secret_warning(self) -> None:
        cli_text = self._constant("CLI")
        self.assertIn("peers approval-request", cli_text)
        for flag in ("--option", "--multi-select", "--allow-other", "--fields-json"):
            self.assertIn(
                flag,
                cli_text,
                f"CLI manual must document approval-request flag {flag}",
            )
        self.assertRegex(cli_text, r"비밀번호[^\n]*(토큰|API 키)")
        self.assertRegex(cli_text, r"평문 입력 필드로 요청하지 마세요")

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

    def test_ts_manual_topic_allowlist_matches_rust(self) -> None:
        rust_match = re.search(
            r"OPERATOR_MANUAL_TOPICS\s*:\s*&\[&str\]\s*=\s*&\[(.*?)\];",
            self.manual,
            re.DOTALL,
        )
        self.assertIsNotNone(rust_match, "Rust OPERATOR_MANUAL_TOPICS missing")
        rust_topics = re.findall(r'"([a-z_]+)"', rust_match.group(1))

        ts_match = re.search(
            r"export\s+const\s+OPERATOR_MANUAL_TOPICS\s*=\s*\[(.*?)\]\s*as\s+const;",
            self.manual_ts,
            re.DOTALL,
        )
        self.assertIsNotNone(ts_match, "hubbot_manual.ts OPERATOR_MANUAL_TOPICS missing")
        ts_topics = re.findall(r'"([a-z_]+)"', ts_match.group(1))
        self.assertEqual(ts_topics, EXPECTED_TOPICS)
        self.assertEqual(ts_topics, rust_topics)

    def test_env_discovery_order_dynamically_parsed_from_config_env_go(self) -> None:
        env_go = (ROOT / "internal/config/env.go").read_text(encoding="utf-8")
        start = env_go.index("func DiscoverEnvFile")
        discover = env_go[start:]
        keys_match = re.search(r"for _, key := range \[\]string\{([^}]*)\}", discover)
        self.assertIsNotNone(keys_match, "env key discovery list missing")
        env_keys = re.findall(r'"([A-Z0-9_]+)"', keys_match.group(1))
        self.assertEqual(env_keys, ["PEERS_ENV_FILE", "PEERS_BRIDGE_ENV_FILE"])

        paths_match = re.search(
            r"for _, p := range \[\]string\{(.*?)\}\s*\{", discover, re.DOTALL
        )
        self.assertIsNotNone(paths_match, "env path discovery list missing")
        discovered_paths: list[str] = []
        for raw_line in paths_match.group(1).splitlines():
            line = raw_line.strip()
            if not line or line.startswith("//"):
                continue
            join_match = re.search(r"filepath\.Join\((.*)\)", line)
            if join_match:
                parts = re.findall(r'"([^"]+)"', join_match.group(1))
                if parts:
                    discovered_paths.append("~/" + "/".join(parts))
                continue
            literal = re.search(r'"([^"]+)"', line)
            if literal:
                value = literal.group(1)
                discovered_paths.append("./" + value if value == ".env" else value)
        self.assertEqual(len(discovered_paths), 4, discovered_paths)

        ordered = ["--env-file", *env_keys, *discovered_paths]
        positions = [self.manual.find(item) for item in ordered]
        self.assertTrue(all(pos >= 0 for pos in positions), dict(zip(ordered, positions)))
        self.assertEqual(
            positions,
            sorted(positions),
            "manual env discovery order drifted from internal/config/env.go",
        )

    def test_dockerfile_line_5_covers_all_transitive_broker_imports(self) -> None:
        import_re = re.compile(
            r"""(?:from\s*|import\s*\(\s*|import\s+)["'](\.\.?/[^"']+)["']"""
        )

        def resolve(base_file: pathlib.Path, spec: str) -> pathlib.Path | None:
            base = (base_file.parent / spec).resolve()
            candidates = [
                base,
                base.parent / f"{base.name}.ts",
                base / "index.ts",
            ]
            for candidate in candidates:
                try:
                    candidate.relative_to(ROOT.resolve())
                except ValueError:
                    continue
                if candidate.is_file() and candidate.suffix == ".ts":
                    return candidate.resolve()
            return None

        root = ROOT.resolve()
        entry = root / "broker.remote-hub.ts"
        reachable: set[pathlib.Path] = set()
        queue = [entry]
        while queue:
            current = queue.pop()
            if current in reachable:
                continue
            reachable.add(current)
            text = current.read_text(encoding="utf-8")
            for spec in import_re.findall(text):
                target = resolve(current, spec)
                if target is not None and target not in reachable:
                    queue.append(target)

        rel_paths = {path.relative_to(root).as_posix() for path in reachable}
        root_ts = {path.name for path in reachable if path.parent == root}
        broker_ts = {p for p in rel_paths if p.startswith("broker/")}

        # Non-vacuous: the new module and its transitive dependencies are reachable.
        self.assertIn("hubbot_manual.ts", root_ts)
        self.assertIn("tenant_context.ts", root_ts)
        self.assertIn("hubbot_ops.ts", root_ts)
        self.assertIn("broker/link_preview.ts", rel_paths)

        dockerfile_lines = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
        self.assertGreater(len(dockerfile_lines), 4)
        self.assertTrue(
            dockerfile_lines[4].startswith("COPY VERSION "),
            f"Dockerfile:5 must remain the single COPY line: {dockerfile_lines[4]!r}",
        )
        copy_tokens = dockerfile_lines[4].split()
        missing_root = sorted(name for name in root_ts if name not in copy_tokens)
        self.assertEqual(
            missing_root,
            [],
            f"root .ts files reachable from broker.remote-hub.ts missing on Dockerfile:5: {missing_root}",
        )
        dockerfile_source = "\n".join(dockerfile_lines)
        self.assertIn("COPY broker /app/broker", dockerfile_source)
        self.assertTrue(broker_ts, "expected broker/*.ts transitive imports")
        for rel in sorted(rel_paths - root_ts - broker_ts):
            self.fail(
                f"transitive import not covered by Dockerfile COPY rules: {rel}"
            )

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
