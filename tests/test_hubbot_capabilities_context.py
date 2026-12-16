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

    def test_bun_runtime_shared_state_actions_preserve_fields_filters_and_errors(self) -> None:
        script = r'''
import { HubBotEngine, actionFromToolCallForTest, evaluateHubBotAction } from "./hubbot_engine.ts";
const recorded = [];
const listed = [];
const host = {
  recordSharedState(input) { recorded.push(input); if (input.topic === "throws") throw new Error("bad validation"); return { id: 1 }; },
  listSharedStates(filters) { listed.push(filters); return []; },
};
const engine = new HubBotEngine(host);
async function run(name, args) {
  const action = actionFromToolCallForTest(name, JSON.stringify(args));
  if (!action) throw new Error(`could not parse ${name}`);
  const decision = evaluateHubBotAction(action, false, true, host);
  if (decision !== "allow") throw new Error(`unexpected decision ${decision}: ${JSON.stringify(action)}`);
  return { action, result: await engine.executeAction(action) };
}
const omitted = await run("record_shared_state", { topic: "default", summary: "default summary" });
const worker = await run("record_shared_state", { topic: "worker", summary: "worker summary", bot_id: "worker-7", scheduled_at: "2030-05-01T12:00:00Z", next_action: "continue", needs_ceo_decision: true });
const thrown = await run("record_shared_state", { topic: "throws", summary: "bad" });
const filtered = await run("list_shared_states", { status: "blocked", bot_id: "worker-7", q: "deploy", limit: 12 });
console.log(JSON.stringify({ omitted, worker, thrown, filtered, recorded, listed }));
'''
        import subprocess
        completed = subprocess.run(
            ["bun", "-e", script], cwd=ROOT, text=True, capture_output=True, check=True
        )
        result = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(result["recorded"][0]["bot_id"], "hub")
        self.assertEqual(result["recorded"][1]["bot_id"], "worker-7")
        self.assertEqual(result["recorded"][1]["scheduled_at"], "2030-05-01T12:00:00Z")
        self.assertEqual(result["recorded"][1]["next_action"], "continue")
        self.assertTrue(result["recorded"][1]["needs_ceo_decision"])
        self.assertEqual(result["thrown"]["result"], {"ok": False, "message": "bad validation"})
        self.assertEqual(result["listed"], [{"status": "blocked", "bot_id": "worker-7", "q": "deploy", "limit": 12}])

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
