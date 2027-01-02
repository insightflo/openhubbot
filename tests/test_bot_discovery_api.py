"""The hub tells HubBot and the phone app which setup path fits a bot.

The web dialog classifies in the browser; the first class holds both to the
same answer. The second talks to a real broker. Names here are arbitrary.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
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
            # Only a host that registers bots by itself is given the hub token.
            carries = {"cli": "one_time_code", "openbot": "hub_token", "hermes": "hub_token"}
            self.assertEqual(guide["credential"], carries.get(guide["command"], ""))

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


@unittest.skipIf(os.name == "nt", "the command is for a POSIX shell")
class OneTimeCommandTests(unittest.TestCase):
    """Runs the command a person pastes, with a stand-in for the downloaded `peers` program."""

    tearDownClass = classmethod(test_peer_tokens.PeerTokenTests.tearDownClass.__func__)
    req = classmethod(test_peer_tokens.PeerTokenTests.req.__func__)

    @classmethod
    def setUpClass(cls) -> None:
        cls.files = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.files.cleanup)
        programs = Path(cls.files.name, "programs")
        programs.mkdir()
        for name in ("peers-darwin-amd64", "peers-darwin-arm64", "peers-linux-amd64", "peers-linux-arm64"):
            program = programs / name
            program.write_text('#!/bin/sh\n[ "$1" = connect ] && echo "$@" >> "$HOME/ran"\nexit 0\n')
            program.chmod(0o755)
        with mock.patch.dict(os.environ, {"CLAUDE_PEERS_BIN_DIR": str(programs)}):
            test_peer_tokens.PeerTokenTests.setUpClass.__func__(cls)

    def run_in(self, home: Path, command: str) -> subprocess.CompletedProcess:
        home.mkdir(exist_ok=True)
        return subprocess.run(
            ["sh", "-c", command], env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True,
        )

    def add_bot(self, alias: str) -> dict:
        status, bot = self.req("POST", "/api/peers", {
            "alias": alias, "role": "cli", "kind": "service",
            "service_config": {"adapter": "mcp", "provider": "cli"},
        })
        self.assertIn(status, (200, 201), bot)
        return bot

    def command_for(self, bot: dict, *, again: bool = False) -> str:
        status, made = self.req("POST", f"/api/peers/{bot['id']}/pairing", {"adapter_kind": "cli_sse", "reconnect": again})
        self.assertEqual(status, 201, made)
        return made["connect_command"]

    def tokens_of(self, bot: dict) -> list[dict]:
        return self.req("GET", f"/api/peers/{bot['id']}/tokens")[1]["tokens"]

    def test_a_token_that_works_is_kept_and_a_revoked_one_needs_a_new_command(self) -> None:
        bot = self.add_bot("revoked")
        first = self.command_for(bot)
        home = Path(self.files.name, "revoked-home")
        env_file = home / ".peers-bridge" / f"{bot['id']}.env"
        self.assertEqual(self.run_in(home, first).returncode, 0)
        kept = env_file.read_text()

        # A token that works stays, also with a newer command: nothing new is issued.
        for command in (first, self.command_for(bot, again=True)):
            self.assertEqual(self.run_in(home, command).returncode, 0)
            self.assertEqual(env_file.read_text(), kept)
        self.assertEqual(len(self.tokens_of(bot)), 1)

        token_id = self.tokens_of(bot)[0]["id"]
        self.assertEqual(self.req("DELETE", f"/api/peers/{bot['id']}/tokens/{token_id}")[0], 200)
        starts = (home / "ran").read_text()
        # The spent command does not undo the owner's revocation, and says what to do.
        stopped = self.run_in(home, first)
        self.assertNotEqual(stopped.returncode, 0)
        self.assertIn("앱에서 새로 만들어 주세요", stopped.stderr)
        self.assertEqual((home / "ran").read_text(), starts)

        again = self.run_in(home, self.command_for(bot, again=True))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotEqual(env_file.read_text(), kept)
        self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)
        fresh = env_file.read_text().split("CLAUDE_PEERS_BROKER_AUTH=")[1].strip()
        self.assertEqual(self.req("GET", "/api/peers", token=fresh)[0], 200)

    def test_shutting_a_bot_out_ends_its_unused_command_too(self) -> None:
        bot = self.add_bot("shut-out")
        home = Path(self.files.name, "shut-out-home")
        self.assertEqual(self.run_in(home, self.command_for(bot)).returncode, 0)
        unused = self.command_for(bot, again=True)
        status, cloud = self.req("POST", f"/api/peers/{bot['id']}/cloud-bootstrap", {})
        self.assertIn(status, (200, 201), cloud)
        cloud_path = "/bootstrap/" + re.search(r"/bootstrap/([A-Za-z0-9_-]+)", json.dumps(cloud)).group(1)

        # The dashboard drops its own never used tokens; that must not touch the command.
        status, spare = self.req("POST", f"/api/peers/{bot['id']}/tokens", {"label": "dashboard-onboarding"})
        self.assertEqual(status, 201)
        states = lambda: [row["status"] for row in self.req("GET", f"/api/peers/{bot['id']}/pairing")[1]["pairings"]]
        self.req("DELETE", f"/api/peers/{bot['id']}/tokens/{spare['record']['id']}")
        self.assertEqual(states(), ["ready", "claimed"])

        token_id = next(row["id"] for row in self.tokens_of(bot) if not row["revoked_at"])
        self.assertEqual(self.req("DELETE", f"/api/peers/{bot['id']}/tokens/{token_id}")[0], 200)
        self.assertEqual(states(), ["revoked", "claimed"])
        self.assertNotEqual(self.run_in(home, unused).returncode, 0)
        self.assertNotEqual(self.req("GET", cloud_path)[0], 200)

        # Making a new command afterwards is how the owner lets it back in.
        self.assertEqual(self.run_in(home, self.command_for(bot, again=True)).returncode, 0)

    def test_it_connects_one_bot_once_and_leaves_the_rest_alone(self) -> None:
        bot = self.add_bot("맥 비서")
        command = self.command_for(bot)
        self.assertNotIn(self.hub_token, command)
        self.assertNotRegex(command, r"ohb_pt_[A-Za-z0-9]{20}")

        home = Path(self.files.name, "home")
        (home / ".peers-bridge").mkdir(parents=True)
        other = home / ".peers-bridge" / "hub.env"
        other.write_text("CLAUDE_PEERS_BROKER_URL=http://another.test\n")
        for starts in (1, 2):  # The second time it only starts the bot again.
            done = self.run_in(home, command)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(len((home / "ran").read_text().splitlines()), starts)
        own = home / ".peers-bridge" / f"{bot['id']}.env"
        self.assertIn(f"connect --env-file {own} --headless auto --name 맥 비서 --setup-mcp", (home / "ran").read_text())
        self.assertEqual(own.stat().st_mode & 0o777, 0o600)
        self.assertEqual(other.read_text(), "CLAUDE_PEERS_BROKER_URL=http://another.test\n")
        self.assertEqual(sorted(f.name for f in own.parent.glob("*")), sorted([own.name, "hub.env"]))

        token = own.read_text().split("CLAUDE_PEERS_BROKER_AUTH=")[1].strip()
        self.assertTrue(token.startswith("ohb_pt_"))
        self.assertEqual(self.req("GET", "/api/peers", token=token)[0], 200)
        self.assertEqual(self.req("POST", "/api/peers", {"alias": "x"}, token=token)[0], 403)

        elsewhere = self.run_in(Path(self.files.name, "elsewhere"), command)
        self.assertNotEqual(elsewhere.returncode, 0)
        self.assertIn("앱에서 새로 만들어 주세요", elsewhere.stderr)
        self.assertFalse(Path(self.files.name, "elsewhere", "ran").exists())

    def test_other_ways_to_pair_are_as_before(self) -> None:
        _, bot = self.req("POST", "/api/peers", {"alias": "cloud", "role": "muse"})
        status, made = self.req("POST", f"/api/peers/{bot['id']}/pairing", {})
        self.assertEqual(status, 201)
        self.assertNotIn("connect_command", made)


if __name__ == "__main__":
    unittest.main()
