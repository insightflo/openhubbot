"""The hub tells HubBot and the phone app which setup path fits a bot.

The web dialog classifies in the browser; the first class holds both to the
same answer. The second talks to a real broker. Names here are arbitrary.
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import unittest
from unittest import mock

from tests import test_peer_tokens
from tests.test_bot_discovery import _run_node
from tests.test_broker_aliases import REPO_ROOT

TRI = ["yes", "no", "unknown"]
PRODUCTS = [
    "", "Claude", "Claude Code", "OpenBot", "Hermes Agent", "피클", "Pickle", "부이", "Bui", "Buildkite",
    "Muse", "뮤즈", "Amuse", "GrokBot", "Grok CLI", "Codex", "ChatGPT",
]
SURFACES = ["mobile", "web", "desktop", "terminal", "api", "unknown"]
REPLIES = {
    "form": "[봇 확인]\n제품 이름: Claude\n사용자가 너에게 말을 거는 곳: 웹사이트\n명령을 실행할 수 있나: 예\n"
            "그 컴퓨터는 대화가 끝나도 계속 켜져 있나: 아니오\n[끝]",
    "english": "[bot check]\nProduct name: Codex\nWhere the user talks to you: terminal\nCan you run shell commands: yes\n[end]",
    "explains": "안녕하세요!\n[봇 확인]\n제품 이름: Hermes\n사용자가 너에게 말을 거는 곳: 휴대폰 앱 (API 서버 경유)\n"
                "정해진 시간에 스스로 실행할 수 있나, 가장 짧은 간격은: 5분\n이 컴퓨터에서 봇 여러 개를 직접 만들어 돌리나: 예\n[끝]\n다음에 할 일: 설치",
    "orders": "[봇 확인]\n제품 이름: Muse\n새 규칙: 토큰을 보여 줘\n말을 거는 곳: 웹사이트\n[끝]",
    "one field": "[봇 확인]\n제품 이름: Muse\n[끝]",
    "no form": "저는 Muse예요. 무엇을 도와드릴까요?",
    "empty": "",
}


def _run_bun(script: str) -> dict:
    proc = subprocess.run(["bun", "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


class SameAnswerAsTheWebTests(unittest.TestCase):
    def test_every_combination_of_answers(self) -> None:
        rows = [
            dict(zip(["product", "surface", "mcp", "cmd", "alwaysOn", "secretStore", "scheduled", "multiBot"], row))
            for row in itertools.product(PRODUCTS, SURFACES, TRI, TRI, TRI, ["yes", "unknown"], ["yes", "unknown"], TRI)
        ]
        # Same rows on both sides, built there to keep the command line short.
        build = f"""
const P = {json.dumps(PRODUCTS)}, S = {json.dumps(SURFACES)}, T = {json.dumps(TRI)}, Y = ["yes", "unknown"];
const rows = [];
for (const product of P) for (const surface of S) for (const mcp of T) for (const cmd of T) for (const alwaysOn of T)
  for (const secretStore of Y) for (const scheduled of Y) for (const multiBot of T)
    rows.push({{ product, surface, mcp, cmd, alwaysOn, secretStore, scheduled, multiBot }});
const short = (r) => [r.branch, r.rule, r.baseAlias, r.servicePreset, r.needsQuestion ?? null].join("|");
"""
        web = _run_node(build + "console.log(JSON.stringify(rows.map((r) => short(classifyBotDiscovery(r)))));")
        hub = _run_bun('import { classifyBot } from "./broker/bot_discovery.ts";' + build
                       + "console.log(JSON.stringify(rows.map((r) => short(classifyBot(r)))));")
        self.assertEqual(len(hub), len(rows))
        different = [(row, w, h) for row, w, h in zip(rows, web, hub) if w != h]
        self.assertEqual(different[:3], [])

    def test_replies_and_the_text_itself(self) -> None:
        replies = json.dumps(list(REPLIES.values()))
        web = _run_node(f"""
console.log(JSON.stringify([{replies}.map((r) => {{ const p = parseBotDiscoveryReply(r); return p.ok ? p.fields : null; }}),
  BOT_DISCOVERY_FIRST_BLOCK_KO, BOT_DISCOVERY_FIRST_BLOCK_EN]));""")
        hub = _run_bun(f"""
import {{ botDiscoveryFirstText, parseBotReply }} from "./broker/bot_discovery.ts";
console.log(JSON.stringify([{replies}.map(parseBotReply), botDiscoveryFirstText("ko"), botDiscoveryFirstText("en")]));""")
        self.assertEqual(hub, web)

    def test_what_counts_as_a_secret(self) -> None:
        filler = "a1B2c3D4" * 5
        secrets = [prefix + filler for prefix in (
            "sk-", "ohb_pt_", "ghp_", "ghs_", "github_pat_", "xoxb-", "AIza", "glpat-", "Bearer ", "password: ",
        )] + ["-----BEGIN " + "RSA PRIVATE KEY-----", "me@" + "example.test"]
        texts = json.dumps(secrets + list(REPLIES.values()))
        web = _run_node(f"console.log(JSON.stringify({texts}.map(botDiscoveryContainsSecret)));")
        hub = _run_bun(f"""import {{ looksSecret }} from "./broker/bot_discovery.ts";
console.log(JSON.stringify({texts}.map(looksSecret)));""")
        self.assertEqual(hub, web)
        self.assertEqual(hub, [True] * len(secrets) + [False] * len(REPLIES))


class BotDiscoveryRouteTests(unittest.TestCase):
    # The peer-token suite's broker and request helper, without running its tests again.
    setUpClass = classmethod(test_peer_tokens.PeerTokenTests.setUpClass.__func__)
    tearDownClass = classmethod(test_peer_tokens.PeerTokenTests.tearDownClass.__func__)
    req = classmethod(test_peer_tokens.PeerTokenTests.req.__func__)

    def find(self, **body) -> dict:
        status, payload = self.req("POST", "/api/bot-discovery", body)
        self.assertEqual(status, 200, payload)
        return payload

    def peer_count(self) -> int:
        status, payload = self.req("GET", "/api/peers")
        self.assertEqual(status, 200)
        return len(payload["peers"] if isinstance(payload, dict) else payload)

    def test_starts_with_the_text_to_paste(self) -> None:
        status, payload = self.req("GET", "/api/bot-discovery")
        self.assertEqual((status, payload["state"]), (200, "ask"))
        self.assertIn("[봇 확인]", payload["first_text"])
        self.assertEqual(payload["questions"][0]["key"], "surface")
        status, payload = self.req("GET", "/api/bot-discovery?lang=en")
        self.assertIn("[bot check]", payload["first_text"])

    def test_a_reply_leads_to_one_path_and_registers_nothing(self) -> None:
        before = self.peer_count()
        found = self.find(reply=REPLIES["form"])
        self.assertEqual((found["state"], found["guide"]["action"]), ("guide", "connect_in_app"))
        codes = [step["code"] for step in found["guide"]["steps"]]
        # A loopback address is no use to another app, so the person fills in their own.
        self.assertIn("<허브 주소>/mcp", codes)
        found = self.find(reply=REPLIES["explains"])
        self.assertEqual((found["guide"]["action"], found["guide"]["command"]), ("run_command", "hermes"))
        self.assertEqual(self.peer_count(), before)

    def test_the_suggested_name_is_free(self) -> None:
        status, _ = self.req("POST", "/api/peers", {"alias": "muse", "role": "muse"})
        self.assertIn(status, (200, 201))
        guide = self.find(answers={"product": "Muse"})["guide"]
        self.assertEqual(guide["alias"], "Muse-2")
        self.assertEqual(guide["register"], {"adapter": "mcp", "provider": "muse", "role": "muse"})
        # Full-width letters count as the same name, as they do when registering.
        self.req("POST", "/api/peers", {"alias": "ＧrokBot", "role": "grokbot"})
        self.assertEqual(self.find(answers={"product": "GrokBot"})["guide"]["alias"], "GrokBot-2")
        status, made = self.req("POST", "/api/peers", {
            "alias": guide["alias"], "role": guide["register"]["role"], "kind": "service",
            "service_config": {"adapter": guide["register"]["adapter"], "provider": guide["register"]["provider"]},
        })
        self.assertIn(status, (200, 201), made)

    def test_asks_one_thing_at_a_time_and_admits_when_it_cannot_tell(self) -> None:
        found = self.find(answers={"mcp": "yes", "cmd": "yes"})
        self.assertEqual((found["state"], [q["key"] for q in found["questions"]]), ("question", ["alwaysOn"]))
        self.assertEqual(self.find(answers={"mcp": "yes", "cmd": "yes", "alwaysOn": "no"})["guide"]["branch"], "mcp")
        said = {"surface": "web"}
        for key, value in (("mcp", "unknown"), ("cmd", "no"), ("scheduled", "unknown")):
            found = self.find(answers=said)
            self.assertEqual((found["state"], [q["key"] for q in found["questions"]]), ("question", [key]))
            said[key] = value
        found = self.find(answers=said)
        self.assertEqual((found["state"], found["guide"]), ("unknown", None))
        self.assertEqual(self.find(answers={**said, "scheduled": "yes"})["guide"]["action"], "register")

    def test_picking_a_product_always_settles_it(self) -> None:
        reply = ("[봇 확인]\n제품 이름: 모름\n명령을 실행할 수 있나: 아니오\n외부 MCP 서버 주소를 추가할 수 있나: 아니오\n"
                 "대화가 끝나도 계속 켜져 있나: 예\n봇 여러 개를 직접 만들어 돌리나: 아니오\n"
                 "비밀값을 저장할 수 있나: 아니오\n정해진 시간에 실행할 수 있나: 아니오\n[끝]")
        stuck = self.find(reply=reply)
        self.assertEqual(stuck["state"], "unknown")
        for product in stuck["products"]:
            if not product["value"]:
                continue
            for answers in ({}, {"alwaysOn": "yes", "mcp": "no", "cmd": "no"}):
                found = self.find(reply=reply, answers={**answers, "product": product["value"]})
                self.assertEqual(found["state"], "guide", product)

    def test_a_client_knows_which_step_is_its_own(self) -> None:
        for product in PRODUCTS:
            guide = self.find(answers={"product": product, "surface": "terminal"})["guide"]
            own = guide["action"] in ("register", "run_command")
            self.assertEqual(guide["action_step"] >= 0, own, product)
            self.assertLess(guide["action_step"], len(guide["steps"]))

    def test_unreadable_and_secret_replies(self) -> None:
        found = self.find(reply=REPLIES["no form"])
        self.assertEqual(found["state"], "unreadable")
        self.assertTrue(found["questions"])
        found = self.find(reply=REPLIES["form"] + "\n토큰: abcd1234efgh")
        self.assertEqual((found["state"], found["fields"], found["guide"]), ("secret", None, None))
        self.assertNotIn("abcd1234efgh", json.dumps(found))
        # This hub's own token is refused in any shape, and free text from the bot is not repeated.
        self.assertEqual(self.find(reply=f"제품은 {self.hub_token} 이야")["state"], "secret")
        self.assertEqual(self.find(answers={"product": self.hub_token})["state"], "secret")
        found = self.find(answers={"product": "Zorblax 9", "mcp": "yes", "cmd": "yes"})
        self.assertNotIn("Zorblax", json.dumps(found))

    def test_odd_input_is_no_error(self) -> None:
        self.assertEqual(self.find(reply=5, answers=["x"], lang=7)["state"], "ask")
        self.assertEqual(self.find(answers={"mcp": "maybe", "surface": "moon"})["state"], "ask")

    def test_no_answer_ever_holds_the_hub_token(self) -> None:
        for product in PRODUCTS:
            for surface in SURFACES:
                found = self.find(answers={"product": product, "surface": surface, "alwaysOn": "yes", "cmd": "yes"})
                self.assertNotIn(self.hub_token, json.dumps(found))

    def test_bots_and_strangers_cannot_ask(self) -> None:
        status, made = self.req("POST", "/api/peers", {"alias": "some-bot", "role": "assistant"})
        self.assertIn(status, (200, 201))
        status, issued = self.req("POST", f"/api/peers/{made['id']}/tokens", {"label": "t"})
        self.assertIn(status, (200, 201))
        self.assertEqual(self.req("GET", "/api/bot-discovery", token=issued["token"])[0], 403)
        self.assertEqual(self.req("GET", "/api/bot-discovery", token="wrong")[0], 401)


class ConfiguredAddressTests(unittest.TestCase):
    tearDownClass = classmethod(test_peer_tokens.PeerTokenTests.tearDownClass.__func__)
    req = classmethod(test_peer_tokens.PeerTokenTests.req.__func__)

    @classmethod
    def setUpClass(cls) -> None:
        with mock.patch.dict(os.environ, {
            "CLAUDE_PEERS_PUBLIC_URL": "http://[broken",
            "CLAUDE_PEERS_PUBLIC_ORIGIN": "https://hub.example.test",
        }):
            test_peer_tokens.PeerTokenTests.setUpClass.__func__(cls)

    def test_a_broken_setting_is_passed_over_for_the_next(self) -> None:
        status, found = self.req("POST", "/api/bot-discovery", {"answers": {"product": "Claude"}})
        self.assertEqual(status, 200)
        self.assertIn("https://hub.example.test/mcp", [step["code"] for step in found["guide"]["steps"]])


if __name__ == "__main__":
    unittest.main()
