"""Wave 3 PR-6 (B7): chat room header toolbar default simplification.

Pins the contract that the default room header toolbar shows 4 high-frequency
tools (ktmNotifyBtn, ktmCallBtn, ktmBotPanelBtn, ktmRoomSearchToggle) while
ktmAutoReadBtn / ktmGoalToolbarBtn collapse behind `도구 편집`
(#ktmToolbarEditPopover) with ZERO feature or button-ID loss:

  * every header button id in 20-dialogs-chat-drawers.html stays present
  * KTM_TOOLBAR_ITEMS keeps all 19 catalog entries; only 2 defaults flipped
  * collapsed tools remain listed/toggleable in the customizer popover
  * saved `peers_bridge.ktmVisibleTools` localStorage overrides still win
    (restoring a tool is immediate via ktmApplyToolbarVisibility)
  * the `도구 편집` button title/aria-label carries a live hidden-tools count
    (KO/EN parity, no red badge)
  * 32-messenger-room-controls.js stays under the 2,500-line cap with a
    trailing newline
  * Escape stack + Ctrl+F in-room search + both HubBot DOM injectors are
    untouched by the default visibility change
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHAT_DRAWERS_MARKUP_PATH = ROOT / "web" / "dashboard" / "markup" / "20-dialogs-chat-drawers.html"
ROOM_CONTROLS_JS_PATH = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
SHORTCUTS_JS_PATH = ROOT / "web" / "dashboard" / "js" / "25-command-palette-shortcuts.js"
HUBBOT_REPORTS_JS_PATH = ROOT / "web" / "dashboard" / "js" / "71-hubbot-reports.js"
HUBBOT_JOBS_JS_PATH = ROOT / "web" / "dashboard" / "js" / "78-hubbot-jobs.js"
DASHBOARD_HTML_PATH = ROOT / "dashboard.html"

# Frozen contract: every id inside <header class="ktm-head"> at the time PR-6
# landed. Zero deletions allowed; the customizer may only flip
# data-tool-hidden, never remove markup.
EXPECTED_HEAD_IDS = frozenset({
    "ktmRoomAvatarBtn", "ktmRoomTitle", "ktmHubBotSettingsBtn", "ktmBotRelayBadge",
    "ktmObjectJumpBtn", "ktmHeadOnlineBadge", "ktmRenameBtn", "ktmRenameForm",
    "ktmRenameInput", "ktmRenameSave", "ktmRenameCancel", "ktmChips", "ktmClose",
    "ktmNextUnreadBtn", "ktmNextUnreadLabel", "ktmNextUnreadCount", "ktmTaskBoardBtn",
    "ktmHideTaskRoomBtn", "ktmArchiveGroupRoomBtn", "ktmConfirmTaskDoneBtn", "ktmScopeWrap",
    "ktmAutoReadBtn", "ktmNotifyBtn", "ktmCallBtn", "ktmMuteBtn", "ktmSummarizeBtn",
    "ktmInviteBtn", "ktmSplitTopicBtn", "ktmDeleteRoomBtn", "ktmReactionFilterBtn",
    "ktmBookmarksBtn", "ktmGalleryBtn", "ktmSplitBtn", "ktmBotPanelBtn", "ktmDensityBtn",
    "ktmSoundBtn", "ktmRoomSearchToggle", "chatQuickToolsBellBtn", "ktmVoiceReviewBtn",
    "ktmGoalToolbarBtn", "ktmToolbarEditBtn",
})

# All 19 catalog entries of the customizer (order matches the source file).
EXPECTED_CATALOG_IDS = (
    "ktmAutoReadBtn", "ktmNotifyBtn", "ktmCallBtn", "ktmBotPanelBtn",
    "ktmRoomSearchToggle", "ktmGoalToolbarBtn", "ktmMuteBtn", "ktmSummarizeBtn",
    "ktmInviteBtn", "ktmSplitTopicBtn", "ktmDeleteRoomBtn", "ktmReactionFilterBtn",
    "ktmBookmarksBtn", "ktmGalleryBtn", "ktmSplitBtn", "ktmDensityBtn",
    "ktmSoundBtn", "chatQuickToolsBellBtn", "ktmVoiceReviewBtn",
)

# The B7 simplified default: exactly these 4 stay visible out of the box.
EXPECTED_DEFAULT_VISIBLE = frozenset({
    "ktmNotifyBtn", "ktmCallBtn", "ktmBotPanelBtn", "ktmRoomSearchToggle",
})

CATALOG_ENTRY_RE = re.compile(
    r"\{ id: '([^']+)',\s*labelKo: '([^']+)',\s*labelEn: '([^']+)',\s*"
    r"icon: '([^']+)',\s*defaultVisible: (true|false) \},"
)

MAX_MODULE_LINES = 2500


def _catalog_entries(js: str) -> list[tuple[str, str]]:
    start = js.index("const KTM_TOOLBAR_ITEMS = [")
    end = js.index("];", start)
    return [
        (m.group(1), m.group(5))
        for m in CATALOG_ENTRY_RE.finditer(js[start:end])
    ]


def _run_node_json(js_body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for room header behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class RoomHeaderSimplifyStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.markup = CHAT_DRAWERS_MARKUP_PATH.read_text(encoding="utf-8")
        cls.room_js = ROOM_CONTROLS_JS_PATH.read_text(encoding="utf-8")
        cls.dashboard = DASHBOARD_HTML_PATH.read_text(encoding="utf-8")

    def _head_block(self) -> str:
        start = self.markup.index('<header class="ktm-head">')
        return self.markup[start : self.markup.index("</header>", start)]

    def test_zero_button_ids_deleted_from_chat_header(self) -> None:
        actual = set(re.findall(r'\sid="([^"]+)"', self._head_block()))
        missing = EXPECTED_HEAD_IDS - actual
        self.assertFalse(
            missing,
            f"chat room header lost button ids: {sorted(missing)}",
        )

    def test_catalog_keeps_all_entries_with_four_default_visible(self) -> None:
        entries = _catalog_entries(self.room_js)
        self.assertEqual(
            [e[0] for e in entries],
            list(EXPECTED_CATALOG_IDS),
            "KTM_TOOLBAR_ITEMS catalog order/entries changed",
        )
        default_visible = {tool_id for tool_id, flag in entries if flag == "true"}
        self.assertEqual(
            default_visible,
            EXPECTED_DEFAULT_VISIBLE,
            "default visible toolbar must be exactly the 4 core tools",
        )

    def test_collapsed_tools_stay_catalogued_and_toggleable(self) -> None:
        entries = dict(_catalog_entries(self.room_js))
        for tool_id in ("ktmAutoReadBtn", "ktmGoalToolbarBtn"):
            with self.subTest(tool=tool_id):
                self.assertEqual(entries[tool_id], "false")
                # Still a live button in the markup: the customizer list renders
                # from the catalog via $(it.id), so it stays toggleable.
                self.assertIn(f'id="{tool_id}"', self._head_block())
        self.assertIn("renderKtmToolbarEditList()", self.room_js)
        self.assertIn("for (const it of KTM_TOOLBAR_ITEMS)", self.room_js)
        # Popover shell (list + reset + close) keeps the 1-click restore path.
        pop = re.search(r'<div id="ktmToolbarEditPopover"[^>]*>', self.markup)
        self.assertIsNotNone(pop)
        assert pop is not None
        pop_start = self.markup.index(pop.group(0))
        pop_block = self.markup[pop_start:pop_start + 1200]
        for needle in ('id="ktmToolbarEditList"', 'id="ktmToolbarEditReset"', 'id="ktmToolbarEditClose"'):
            self.assertIn(needle, pop_block)

    def test_edit_button_title_carries_hidden_count_hint(self) -> None:
        # Subtle discoverability hint: dynamic title/aria-label with the count
        # of hidden-but-available tools (KO/EN parity, no red badge).
        apply_fn = self.room_js[self.room_js.index("function ktmApplyToolbarVisibility()") :]
        apply_fn = apply_fn[: apply_fn.index("\nfunction renderKtmToolbarEditList")]
        self.assertIn("hiddenCnt", apply_fn)
        self.assertIn(
            "t('도구 편집 (숨겨진 도구 ' + hiddenCnt + '개)', 'Edit tools (' + hiddenCnt + ' hidden)')",
            apply_fn,
        )
        self.assertIn("eBtn.setAttribute('aria-label', eBtn.title);", apply_fn)
        # The customizer must keep only flipping data-tool-hidden (never the
        # native hidden flag) while counting.
        self.assertNotRegex(apply_fn, r"\.hidden\s*=")
        self.assertIn("setAttribute('data-tool-hidden', 'true')", apply_fn)
        self.assertIn("removeAttribute('data-tool-hidden')", apply_fn)

    def test_room_controls_module_line_cap_and_trailing_newline(self) -> None:
        lines = self.room_js.splitlines()
        self.assertLess(
            len(lines),
            MAX_MODULE_LINES,
            "32-messenger-room-controls.js must stay under 2,500 lines",
        )
        self.assertTrue(self.room_js.endswith("\n"), "module must end with a newline")

    def test_built_dashboard_carries_simplified_defaults(self) -> None:
        self.assertIn(
            "{ id: 'ktmAutoReadBtn', labelKo: '자동읽기', labelEn: 'Auto-read', icon: 'eye', defaultVisible: false }",
            self.dashboard,
        )
        self.assertIn(
            "{ id: 'ktmGoalToolbarBtn', labelKo: '목표 설정', labelEn: 'Goal', icon: 'target', defaultVisible: false }",
            self.dashboard,
        )
        self.assertIn("hiddenCnt", self.dashboard)

    def test_escape_stack_and_shortcuts_untouched(self) -> None:
        shortcuts = SHORTCUTS_JS_PATH.read_text(encoding="utf-8")
        # Ctrl+F still opens in-room search regardless of toolbar visibility.
        ctrl_f = shortcuts.index("openKtmRoomSearch()")
        self.assertIn("keyLower === 'f'", shortcuts[:ctrl_f])
        # Alt+Shift+ArrowDown catch-up shortcut stays.
        self.assertIn("jumpToNextNeedsYouRoom()", shortcuts)
        # Escape stack still closes the in-room search bar over the header.
        esc = shortcuts.index("$('ktmRoomSearchBar')")
        self.assertIn("closeKtmRoomSearch(true)", shortcuts[esc:])

    def test_hubbot_dom_injectors_untouched(self) -> None:
        reports = HUBBOT_REPORTS_JS_PATH.read_text(encoding="utf-8")
        self.assertIn("document.querySelector('.ktm-head .ktm-head-acts')", reports)
        self.assertIn("function hbrEnsureToolbarButton()", reports)
        jobs = HUBBOT_JOBS_JS_PATH.read_text(encoding="utf-8")
        self.assertIn("chatQuickToolsPopover", jobs)
        self.assertIn("wireChatQuickToolsBell", jobs)


class RoomHeaderSimplifyBehaviorTests(unittest.TestCase):
    """localStorage overrides win over the new defaults (VM harness)."""

    @classmethod
    def setUpClass(cls) -> None:
        js = ROOM_CONTROLS_JS_PATH.read_text(encoding="utf-8")
        start = js.index("const KTM_TOOLBAR_ITEMS = [")
        end = js.index("function closeKtmToolbarEditPopover", start)
        cls.feature = js[start:end]

    def _run_scenario(self, saved_json: str | None) -> dict:
        harness = r'''
const vm = require('node:vm');
const source = __SOURCE__;
class FakeNode {
 constructor(tag) {
  this.tagName = String(tag || '').toUpperCase();
  this.children = [];
  this.attributes = {};
  this.listeners = {};
  this.hidden = false;
  this.checked = false;
  this.textContent = '';
  this.className = '';
  this.title = '';
  this.type = '';
 }
 append(...nodes) { this.children.push(...nodes); }
 replaceChildren(...nodes) { this.children = [...nodes]; }
 cloneNode(deep) {
  const copy = new FakeNode(this.tagName);
  copy.attributes = { ...this.attributes };
  copy.hidden = this.hidden;
  copy.checked = this.checked;
  copy.textContent = this.textContent;
  copy.className = this.className;
  copy.type = this.type;
  copy.children = deep ? this.children.map(c => typeof c.cloneNode === 'function' ? c.cloneNode(true) : c) : [];
  return copy;
 }
 querySelector() { return null; }
 setAttribute(name, value) { this.attributes[name] = String(value); }
 removeAttribute(name) { delete this.attributes[name]; }
 getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
 addEventListener(name, fn) { this.listeners[name] = fn; }
 scrollIntoView(opts) {}
}
const nodes = new Map();
for (const id of ['ktmAutoReadBtn', 'ktmGoalToolbarBtn', 'ktmNotifyBtn', 'ktmMuteBtn', 'ktmToolbarEditBtn']) {
 nodes.set(id, new FakeNode('button'));
}
const context = {
 console, FakeNode, nodes, JSON,
 localStorage: { getItem: k => (k === 'peers_bridge.ktmVisibleTools' ? __SAVED__ : null), setItem: () => {} },
 $: id => nodes.get(id) || null,
 t: (ko, en) => ko,
 el: (tag, cls, content) => {
  const node = new FakeNode(tag);
  node.className = cls || '';
  if (content != null) node.textContent = String(content);
  return node;
 },
 createKubaiIcon: () => new FakeNode('svg'),
};
vm.runInNewContext(source + `
ktmApplyToolbarVisibility();
console.log(JSON.stringify({
 defaultAutoRead: ktmDefaultVisibleTools().ktmAutoReadBtn,
 defaultGoal: ktmDefaultVisibleTools().ktmGoalToolbarBtn,
 savedAutoRead: ktmVisibleTools.ktmAutoReadBtn,
 savedGoal: ktmVisibleTools.ktmGoalToolbarBtn,
 savedNotify: ktmVisibleTools.ktmNotifyBtn,
 savedMute: ktmVisibleTools.ktmMuteBtn,
 autoReadHidden: nodes.get('ktmAutoReadBtn').getAttribute('data-tool-hidden'),
 goalHidden: nodes.get('ktmGoalToolbarBtn').getAttribute('data-tool-hidden'),
 notifyHidden: nodes.get('ktmNotifyBtn').getAttribute('data-tool-hidden'),
 muteHidden: nodes.get('ktmMuteBtn').getAttribute('data-tool-hidden'),
 editTitle: nodes.get('ktmToolbarEditBtn').title,
 editAria: nodes.get('ktmToolbarEditBtn').getAttribute('aria-label'),
}));
`, context);
'''
        harness = harness.replace("__SOURCE__", json.dumps(self.feature))
        harness = harness.replace("__SAVED__", json.dumps(saved_json))
        return _run_node_json(harness)

    def test_saved_preferences_override_defaults(self) -> None:
        # A user who previously enabled the collapsed tools keeps them: the
        # saved `true` restores the button immediately (no data-tool-hidden).
        result = self._run_scenario(
            json.dumps({"ktmAutoReadBtn": True, "ktmGoalToolbarBtn": True, "ktmMuteBtn": False})
        )
        self.assertFalse(result["defaultAutoRead"])
        self.assertFalse(result["defaultGoal"])
        self.assertTrue(result["savedAutoRead"])
        self.assertTrue(result["savedGoal"])
        self.assertTrue(result["savedNotify"])
        self.assertFalse(result["savedMute"])
        self.assertIsNone(result["autoReadHidden"], "saved true must restore the button")
        self.assertIsNone(result["goalHidden"], "saved true must restore the button")
        self.assertIsNone(result["notifyHidden"])
        self.assertEqual(result["muteHidden"], "true")
        self.assertIn("숨겨진 도구 1개", result["editTitle"])
        self.assertEqual(result["editAria"], result["editTitle"])

    def test_fresh_defaults_hide_collapsed_tools(self) -> None:
        result = self._run_scenario(None)
        self.assertFalse(result["savedAutoRead"])
        self.assertFalse(result["savedGoal"])
        self.assertTrue(result["savedNotify"])
        self.assertEqual(result["autoReadHidden"], "true")
        self.assertEqual(result["goalHidden"], "true")
        self.assertIsNone(result["notifyHidden"])
        self.assertIn("숨겨진 도구", result["editTitle"])


if __name__ == "__main__":
    unittest.main()
