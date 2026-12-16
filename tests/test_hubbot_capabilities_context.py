from __future__ import annotations

import json
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
from test_hubbot_rust_proxy import HubBotRustProxyTestCase


class HubBotCapabilitiesContextTests(HubBotRustProxyTestCase):
    def test_live_internal_capabilities_match_guide_and_context_stays_bounded(self) -> None:
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        self.assertIn("hub_version", context)
        self.assertEqual(context["hub_version"], context["hub_capabilities"]["hub_version"])
        caps = context["hub_capabilities"]
        self.assertLess(len(json.dumps(caps, ensure_ascii=False).encode()), 1_200)
        status, guide = self.request("GET", "/guide")
        self.assertEqual(status, 200, guide)
        self.assertEqual(caps["guide_url"], guide["guide_url"])
        self.assertEqual(caps["mcp_url"], guide["mcp_url"])
        self.assertEqual(caps["mcp_tools"], guide["key_tools"])
        self.assertLess(len(json.dumps(context, ensure_ascii=False).encode()), 50_000)

    def test_typescript_fallback_exposes_capabilities_and_ssot_tools(self) -> None:
        source = (ROOT / "hubbot_engine.ts").read_text()
        for expected in (
            "formatHubCapabilitiesContextBlock",
            "[허브 현재 버전 · 지원 기능 (자동 동기화)]",
            'name: "list_shared_states"',
            'name: "record_shared_state"',
            'case "list_shared_states"',
            'case "record_shared_state"',
            '"list_shared_states"',
            '"record_shared_state"',
            "getHubCapabilities?(): Record<string, unknown> | null",
        ):
            self.assertIn(expected, source)
        self.assertIn("action.type !== \"record_shared_state\"", source)
        self.assertIn("action.type !== \"create_decision_card\" && action.type !== \"record_shared_state\"", source)
        self.assertLessEqual(source.count("formatHubCapabilitiesContextBlock(capabilities)"), 1)
        self.assertIn("hubCapabilities,", source)
        self.assertIn("...(input.hubCapabilities ? [\"\", formatHubCapabilitiesContextBlock(input.hubCapabilities)] : [])", source)
