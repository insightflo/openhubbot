"""HubBot inside topic-split / group-member / task-assignee pickers (web).

Covers the CEO request "업무 주제 분리에 허브봇도 넣으라고 했던건?":

1. Behavior (node, extracted from the built dashboard.html): the shared
   `assignableBotsWithHubBot()` helper pins the virtual built-in HubBot
   (`허브봇`, id `hubbot`) FIRST, dedupes by id, degrades to `botPeers()`
   when no HubBot is available, and never mutates the underlying
   `peers()`/`botPeers()` pools. `resolveDefaultSplitAssignees` accepts the
   helper's ids so splitting the `direct:hubbot` room prechecks HubBot while
   the `all` room never auto-includes it.
2. Picker surfaces: the split-to-topic assignee pills
   (`renderSplitTopicAssignees`), the task inspector assignee pills
   (`renderTaskInspectorIfOpen`), the task create lead picker
   (`openTaskDialog`), the split dialog default assignees
   (`openSplitTopicDialog`), and the group room member picker
   (`showGroupEditor`) all draw from `assignableBotsWithHubBot()` instead of
   `botPeers()`, in BOTH the modular sources and the built dashboard.html.
3. Regression guards: `botPeers()` keeps its real-bot-only filter
   (`10-topology-canvas-a.js` untouched), no `botPeers().push`/`peers().push`
   injection anywhere, the modified web JS passes `node --check`, no DOM
   writer sinks in the touched functions, and the built dashboard.html is
   byte-for-byte fresh (`node scripts/build_dashboard.mjs --check`).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = REPO_ROOT / "dashboard.html"
HELPERS_JS_PATH = REPO_ROOT / "web" / "dashboard" / "js" / "00-i18n-pure-helpers-a.js"
BOARD_ROUTING_JS_PATH = REPO_ROOT / "web" / "dashboard" / "js" / "40-board-routing.js"
ROOM_CONTROLS_JS_PATH = REPO_ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
ROOM_MAIN_JS_PATH = REPO_ROOT / "web" / "dashboard" / "js" / "32-messenger-room-main.js"
MESSENGER_VISUALS_JS_PATH = REPO_ROOT / "web" / "dashboard" / "js" / "35-messenger-visuals.js"
BOT_PEERS_JS_PATH = REPO_ROOT / "web" / "dashboard" / "js" / "10-topology-canvas-a.js"
BUILD_SCRIPT_PATH = REPO_ROOT / "scripts" / "build_dashboard.mjs"

MODIFIED_WEB_JS = (
    HELPERS_JS_PATH,
    BOARD_ROUTING_JS_PATH,
    ROOM_CONTROLS_JS_PATH,
    ROOM_MAIN_JS_PATH,
    MESSENGER_VISUALS_JS_PATH,
)

FORBIDDEN_DOM_WRITERS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function")

# Picker renderers that must source from assignableBotsWithHubBot(), not botPeers().
PICKER_SOURCES = (
    ("40-board-routing.js", BOARD_ROUTING_JS_PATH, "renderSplitTopicAssignees"),
    ("40-board-routing.js", BOARD_ROUTING_JS_PATH, "renderTaskInspectorIfOpen"),
    ("40-board-routing.js", BOARD_ROUTING_JS_PATH, "openTaskDialog"),
    ("40-board-routing.js", BOARD_ROUTING_JS_PATH, "openSplitTopicDialog"),
    ("32-messenger-room-main.js", ROOM_MAIN_JS_PATH, "showGroupEditor"),
)


def _extract_js_function(source: str, func_name: str) -> str:
    marker = f"function {func_name}("
    start = source.index(marker)
    # Skip the parameter list first: defaults may contain object literals
    # (e.g. `function openSplitTopicDialog(opts = {})`) whose braces would
    # otherwise terminate the brace scan before the body even starts.
    idx = start + len(marker) - 1
    paren_depth = 0
    in_single = False
    in_double = False
    in_template = False
    escaped = False
    while idx < len(source):
        ch = source[idx]
        if escaped:
            escaped = False
        elif ch == "\\" and (in_single or in_double or in_template):
            escaped = True
        elif in_single:
            if ch == "'":
                in_single = False
        elif in_double:
            if ch == '"':
                in_double = False
        elif in_template:
            if ch == "`":
                in_template = False
        elif ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
            if paren_depth == 0:
                break
        idx += 1
    brace_start = source.index("{", idx)
    depth = 0
    in_single = False
    in_double = False
    in_template = False
    escaped = False
    idx = brace_start
    while idx < len(source):
        ch = source[idx]
        if escaped:
            escaped = False
        elif ch == "\\" and (in_single or in_double or in_template):
            escaped = True
        elif in_single:
            if ch == "'":
                in_single = False
        elif in_double:
            if ch == '"':
                in_double = False
        elif in_template:
            if ch == "`":
                in_template = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "`":
                in_template = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return source[start : idx + 1]
        idx += 1
    raise AssertionError(f"unterminated function {func_name}")


def _run_node_json(js_body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for dashboard behavioral checks")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class HubBotSplitTopicPickerBehaviorTests(unittest.TestCase):
    """Node-driven behavior checks for the built dashboard picker pool."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def _picker_js(self) -> str:
        fn_pool = _extract_js_function(self.html, "assignableBotsWithHubBot")
        fn_defaults = _extract_js_function(self.html, "resolveDefaultSplitAssignees")
        return f"{fn_pool}\n{fn_defaults}\n"

    def test_picker_pool_function_passes_node_check(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required")
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
            fh.write(self._picker_js())
            fh.flush()
            proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_pool_pins_hubbot_first_and_keeps_bot_peers_untouched(self) -> None:
        result = _run_node_json(
            """
let __peers = [];
let __hubBotSnapshot = null;
const text = v => (v == null ? '' : String(v));
const t = (ko, en) => ko;
const peers = () => __peers;
const botPeers = () => __peers.filter(p => p.kind !== 'openbot-host' && p.role !== 'human');
const hubBotSnapshot = () => __hubBotSnapshot;
function hubBotPeer(hb) {
  if (!hb) return null;
  return { id: 'hubbot', alias: hb.display_name, alias_custom: true, name: hb.display_name,
           display_name: hb.display_name, kind: 'hubbot', role: 'hubbot',
           status: hb.online === false ? 'offline' : 'online', muted: false };
}

"""
            + self._picker_js()
            + """

__peers = [
  { id: 'human-1', kind: 'peer', role: 'human', alias: 'Me', muted: false },
  { id: 'bot-a', kind: 'peer', role: 'bot', alias: 'Alpha', muted: false },
  { id: 'bot-b', kind: 'peer', role: 'bot', alias: 'Beta', muted: false },
];
__hubBotSnapshot = { display_name: '허브봇', online: true, activity: 'idle' };

const out = {};

// 1) HubBot is pinned first, real bots follow in botPeers() order.
const pool = assignableBotsWithHubBot();
out.poolIds = pool.map(p => p.id);
out.hubBotLabel = pool.length && pool[0].id === 'hubbot' ? pool[0].alias : null;
out.hubBotKind = pool.length && pool[0].id === 'hubbot' ? pool[0].kind : null;

// 2) The helper never mutates peers()/botPeers().
out.botPeersAfter = botPeers().map(p => p.id);
out.peersAfter = peers().map(p => p.id);

// 3) Without a HubBot snapshot the pool degrades to botPeers().
__hubBotSnapshot = null;
out.noSnapshotIds = assignableBotsWithHubBot().map(p => p.id);
__hubBotSnapshot = { display_name: '허브봇', online: true, activity: 'idle' };

// 4) Dedup: even if a stray real 'hubbot' peer appears, it stays single.
__peers = [...__peers, { id: 'hubbot', kind: 'peer', role: 'bot', alias: 'FakeBot', muted: false }];
out.dedupIds = assignableBotsWithHubBot().map(p => p.id);
out.dedupHubBotCount = assignableBotsWithHubBot().filter(p => p.id === 'hubbot').length;
__peers = __peers.filter(p => p.id !== 'hubbot');

// 5) Split dialog defaults: direct:hubbot prechecks HubBot; grp/all rooms never auto-add it.
const allowed = assignableBotsWithHubBot().map(p => p.id);
out.directHubBotDefaults = resolveDefaultSplitAssignees(
  { type: 'direct', members: ['hubbot'], sendTargets: ['hubbot'] }, allowed);
out.grpDefaults = resolveDefaultSplitAssignees(
  { type: 'group', members: ['bot-a'], sendTargets: ['bot-a'] }, allowed);
out.allDefaults = resolveDefaultSplitAssignees(
  { type: 'all', members: ['bot-a', 'bot-b'], sendTargets: ['bot-a', 'bot-b'] }, allowed);
out.allowedContainsHubBot = allowed.includes('hubbot');
out.botPeersFinal = botPeers().map(p => p.id);

console.log(JSON.stringify(out));
"""
        )

        self.assertEqual(result["poolIds"], ["hubbot", "bot-a", "bot-b"])
        self.assertEqual(result["hubBotLabel"], "허브봇")
        self.assertEqual(result["hubBotKind"], "hubbot")
        self.assertEqual(result["botPeersAfter"], ["bot-a", "bot-b"])
        self.assertEqual(result["peersAfter"], ["human-1", "bot-a", "bot-b"])
        self.assertEqual(result["noSnapshotIds"], ["bot-a", "bot-b"])
        self.assertEqual(result["dedupIds"], ["hubbot", "bot-a", "bot-b"])
        self.assertEqual(result["dedupHubBotCount"], 1)
        self.assertEqual(result["directHubBotDefaults"], ["hubbot"])
        self.assertEqual(result["grpDefaults"], ["bot-a"])
        self.assertEqual(result["allDefaults"], ["bot-a", "bot-b"])
        self.assertTrue(result["allowedContainsHubBot"])
        self.assertEqual(result["botPeersFinal"], ["bot-a", "bot-b"])


class HubBotSplitTopicPickerSourceTests(unittest.TestCase):
    """Source + built-artifact guards for every HubBot picker surface."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.sources = {path: path.read_text(encoding="utf-8") for path in MODIFIED_WEB_JS}

    def test_helper_is_defined_once_with_clean_guards(self) -> None:
        helper = _extract_js_function(self.html, "assignableBotsWithHubBot")
        self.assertIn("botPeers()", helper)
        self.assertIn("hubBotSnapshot", helper)
        self.assertIn("hubBotPeer", helper)
        for forbidden in FORBIDDEN_DOM_WRITERS:
            self.assertNotIn(forbidden, helper)
        source = self.sources[HELPERS_JS_PATH]
        self.assertEqual(source.count("function assignableBotsWithHubBot("), 1)
        self.assertNotIn("botPeers().push", source)
        self.assertNotIn("peers().push", source)

    def test_picker_renderers_use_assignable_pool_instead_of_bot_peers(self) -> None:
        for label, path, func_name in PICKER_SOURCES:
            with self.subTest(f"{label}:{func_name}"):
                snippet = _extract_js_function(self.sources[path], func_name)
                self.assertIn("assignableBotsWithHubBot()", snippet)
                self.assertNotIn("botPeers()", snippet)
                for forbidden in FORBIDDEN_DOM_WRITERS:
                    self.assertNotIn(forbidden, snippet)

    def test_group_member_select_online_button_includes_hubbot(self) -> None:
        visuals = self.sources[MESSENGER_VISUALS_JS_PATH]
        self.assertIn("assignableBotsWithHubBot().filter(online)", visuals)

    def test_built_dashboard_carries_every_picker_call_site(self) -> None:
        call_sites = self.html.count("assignableBotsWithHubBot()")
        # 1 helper definition + 4 board-routing pickers + group member picker
        # + select-online button.
        self.assertGreaterEqual(call_sites, 6)
        for label, _path, func_name in PICKER_SOURCES:
            with self.subTest(f"dashboard.html:{func_name}"):
                snippet = _extract_js_function(self.html, func_name)
                self.assertIn("assignableBotsWithHubBot()", snippet)
                self.assertNotIn("botPeers()", snippet)

    def test_bot_peers_definition_stays_real_bot_only(self) -> None:
        bot_peers_source = BOT_PEERS_JS_PATH.read_text(encoding="utf-8")
        bot_peers_fn = _extract_js_function(bot_peers_source, "botPeers")
        self.assertIn("orderedPeers().filter(p => !isHost(p) && !isHuman(p))", bot_peers_fn)
        # The built dashboard keeps the same untouched definition.
        built_fn = _extract_js_function(self.html, "botPeers")
        self.assertEqual(built_fn, bot_peers_fn)
        # No web module injects HubBot into the peer pools.
        for path in MODIFIED_WEB_JS:
            source = self.sources[path]
            self.assertNotIn("botPeers().push", source)
            self.assertNotIn("peers().push", source)
        for path in (REPO_ROOT / "web" / "dashboard" / "js").glob("*.js"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("botPeers().push", source, path.name)
            self.assertNotIn("peers().push", source, path.name)

    def test_modified_web_js_passes_node_check(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required")
        for path in MODIFIED_WEB_JS:
            proc = subprocess.run(
                [node, "--check", str(path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"{path}: {proc.stderr}")

    def test_built_dashboard_is_fresh(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required")
        proc = subprocess.run(
            [node, str(BUILD_SCRIPT_PATH), "--check"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_split_topic_inspector_and_group_picker_have_no_dom_writer_sinks(self) -> None:
        for label, path, func_name in PICKER_SOURCES:
            with self.subTest(f"{label}:{func_name}"):
                snippet = _extract_js_function(self.sources[path], func_name)
                for forbidden in FORBIDDEN_DOM_WRITERS:
                    self.assertNotIn(forbidden, snippet)


if __name__ == "__main__":
    unittest.main()
