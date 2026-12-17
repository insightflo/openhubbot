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
