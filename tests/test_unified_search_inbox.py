"""Wave 3 PR-7b: Unified Search & 4-Tab Inbox Switcher.

Pins the contract of ``web/dashboard/js/68-unified-search-inbox.js`` (wired via
``<!-- @include js/68-unified-search-inbox.js -->`` right after
``js/65-ux-r3-r10-b.js``, module count stays 41):

Static:
  * module + CSS + template hygiene: line cap, trailing newline, zero
    ``innerHTML`` / ``eval(`` / ``state.peers`` / em dash / ``setInterval``
  * the osi CSS block keeps the single ``--teal`` accent (no legacy blue),
    declares no motion of its own (tabs ride the global button transition
    like ``.sv-tab``), and all 3 permanent hide contracts stay
  * canonical glossary labels (KO/EN) for all seven surfaces
  * host hooks are only ever read through ``typeof`` guards, never redefined

Behavior (Node VM harness over the shared fake DOM):
  * cmd -> global switching closes the palette, opens global search, carries
    the live query, and fires a bubbling ``input`` event on the target input
  * global -> cmd reverses cleanly with the query preserved
  * the room tab stays hidden while ``#messengerDialog`` is closed, appears
    once it opens, and transfers the query to ``#ktmRoomSearchInput``
  * inbox <-> activity <-> today <-> shared 4-tab switching closes the source
    surface, opens the target, and mirrors the live count pills
    (``#ceoInboxBadge`` / ``#activityFeedCount`` / ``#sharedStatesBadge``)
  * the today tab carries no count pill (no badge source); the shared tab
    mirrors ``#sharedStatesBadge`` with the same guarded hide semantics
  * re-running init is idempotent across all 6 host containers (no duplicate
    switcher bars) and anchors the bar below the header in the today dialog
    and the shared states drawer
  * toggling ``document.documentElement.lang`` re-renders KO/EN labels
  * ArrowLeft/ArrowRight rove and activate; Escape/Enter/ArrowUp are never
    intercepted by the switcher
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_saved_views_and_palette import _FAKE_DOM_JS

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "68-unified-search-inbox.js"
TEMPLATE_PATH = ROOT / "web" / "dashboard" / "index.template.html"
DASHBOARD_PATH = ROOT / "dashboard.html"
HYBRID_CSS_PATH = ROOT / "web" / "dashboard" / "styles" / "36-hybrid-bot-ui.css"

MAX_MODULE_LINES = 2500
EM_DASH = "\u2014"
FORBIDDEN_TEXT = ("innerHTML", "eval(", "state.peers", "setInterval")
HOST_HOOKS = (
    "openCommandPalette", "closeCommandPalette",
    "openGlobalSearch", "closeGlobalSearch",
    "openKtmRoomSearch",
    "openCeoInboxDrawer", "closeCeoInboxDrawer",
    "openActivityFeedDialog", "closeActivityFeedDialog",
    "openTodayOverviewDialog", "closeTodayOverviewDialog",
    "openSharedStatesDrawer", "closeSharedStatesDrawer",
)
GLOSSARY_LABELS = (
    "명령", "Commands",
    "전체 검색", "Global search",
    "방 내 검색", "In this room",
    "승인·막힘 인박스", "Approvals inbox",
    "활동 피드", "Activity feed",
    "오늘 요약", "Today summary",
    "공유 진척·결정", "Shared progress",
)

# The VM harness: shared fake DOM + the pieces it lacks (insertBefore,
# firstElementChild, a MutationObserver recorder, an Event class) + the host
# dialog/drawer/input nodes + stubs that mirror the real open/close hooks and
# fire the fake observers exactly like the browser would.
_HARNESS_PRELUDE = r"""
// The shared fake DOM crashes on valued attribute selectors ([attr="value"]):
// its matches() reads the optional tag group instead of the attribute name.
// Patch it locally instead of editing the shared fixture.
FakeElement.prototype.matches = function matches(selector) {
 const sel = String(selector || '').trim();
 if (!sel) return false;
 if (sel === 'dialog[open]') return this.tagName === 'DIALOG' && this.open === true;
 const attrMatch = /^(?:(\w+))?\[([a-zA-Z0-9_-]+)(?:=['"]?([^'"\]]+)['"]?)?\]$/.exec(sel);
 if (attrMatch) {
  if (attrMatch[1] && this.tagName !== attrMatch[1].toUpperCase()) return false;
  const attr = attrMatch[2];
  if (attrMatch[3] !== undefined) {
   const camel = attr.replace(/^data-/, '').replace(/-([a-z])/g, (_, c) => c.toUpperCase());
   return this.getAttribute(attr) === attrMatch[3] || this.dataset[camel] === attrMatch[3];
  }
  return this.getAttribute(attr) != null;
 }
 if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
 if (sel.startsWith('#')) return this.id === sel.slice(1);
 return this.tagName === sel.toUpperCase();
};
Object.defineProperty(FakeElement.prototype, 'firstElementChild', {
 configurable: true,
 get() { for (const child of this.children) if (child && child.nodeType === 1) return child; return null; },
});
FakeElement.prototype.insertBefore = function insertBefore(node, ref) {
 if (ref == null) { this.append(node); return node; }
 const idx = this.children.indexOf(ref);
 if (idx < 0) { this.append(node); return node; }
 this.children.splice(idx, 0, node);
 node.parentNode = this;
 if (this.ownerDocument) this.ownerDocument._registerTree(node);
 return node;
};
const __osiObservers = [];
class MutationObserver {
 constructor(cb) { this.cb = cb; this.target = null; this.options = null; __osiObservers.push(this); }
 observe(target, options) { this.target = target; this.options = options || {}; }
 disconnect() { this.target = null; }
 takeRecords() { return []; }
}
function __fireObservers(target) {
 for (const ob of __osiObservers.slice()) {
  if (ob.target === target && typeof ob.cb === 'function') ob.cb([]);
 }
}
class Event {
 constructor(type, opts = {}) {
  this.type = String(type);
  this.bubbles = Boolean(opts.bubbles);
  this.target = null;
 }
}
const doc = new FakeDocument();
const cmdDlg = doc.addElement('cmdPaletteDialog', 'dialog');
const cmdInput = doc.addElement('cmdPaletteInput', 'input');
cmdDlg.append(cmdInput);
const gsDlg = doc.addElement('globalSearchDialog', 'dialog');
const gsInput = doc.addElement('globalSearchInput', 'input');
gsDlg.append(gsInput);
const msgDlg = doc.addElement('messengerDialog', 'dialog');
const roomBar = doc.addElement('ktmRoomSearchBar', 'div');
roomBar.hidden = true;
const roomInput = doc.addElement('ktmRoomSearchInput', 'input');
roomBar.append(roomInput);
const drawer = doc.addElement('ceoInboxDrawer', 'aside');
drawer.hidden = true;
const drawerTabs = doc.addElement('ceoInboxTabs', 'div');
drawer.append(drawerTabs);
const badge = doc.addElement('ceoInboxBadge', 'span');
badge.hidden = true;
badge.textContent = '0';
const afDlg = doc.addElement('activityFeedDialog', 'dialog');
const afTabs = doc.addElement('activityFeedTabs', 'div');
afDlg.append(afTabs);
const afCount = doc.addElement('activityFeedCount', 'span');
afCount.textContent = '0';
const todayDlg = doc.addElement('todayOverviewDialog', 'dialog');
const todayHead = doc.createElement('header');
todayDlg.append(todayHead);
const todayBody = doc.addElement('todayOverviewBody', 'div');
todayDlg.append(todayBody);
const ssDrawer = doc.addElement('sharedStatesDrawer', 'aside');
ssDrawer.hidden = true;
const ssHead = doc.createElement('header');
ssDrawer.append(ssHead);
const ssFilters = doc.addElement('sharedStatesFilters', 'nav');
ssDrawer.append(ssFilters);
const ssBadge = doc.addElement('sharedStatesBadge', 'span');
ssBadge.hidden = true;
ssBadge.textContent = '0';
const inputEvents = [];
cmdInput.addEventListener('input', () => inputEvents.push('cmd:' + cmdInput.value));
gsInput.addEventListener('input', () => inputEvents.push('global:' + gsInput.value));
roomInput.addEventListener('input', () => inputEvents.push('room:' + roomInput.value));
function openCommandPalette() {
 if (cmdDlg.open) return;
 cmdInput.value = '';
 cmdDlg.showModal();
 __fireObservers(cmdDlg);
}
function closeCommandPalette(restoreFocus) {
 if (!cmdDlg.open) return;
 cmdDlg.close();
 __fireObservers(cmdDlg);
}
function openGlobalSearch() {
 if (gsDlg.open) return;
 gsDlg.showModal();
 __fireObservers(gsDlg);
}
function closeGlobalSearch(restoreFocus) {
 if (!gsDlg.open) return;
 gsDlg.close();
 __fireObservers(gsDlg);
}
function openKtmRoomSearch() { roomBar.hidden = false; }
function openCeoInboxDrawer() { if (ssDrawer && !ssDrawer.hidden) closeSharedStatesDrawer(false); drawer.hidden = false; __fireObservers(drawer); }
function closeCeoInboxDrawer(restoreFocus) { drawer.hidden = true; __fireObservers(drawer); }
function openActivityFeedDialog(trigger) { if (!afDlg.open) { afDlg.showModal(); __fireObservers(afDlg); } }
function closeActivityFeedDialog(restoreFocus) { if (afDlg.open) { afDlg.close(); __fireObservers(afDlg); } }
function openTodayOverviewDialog(trigger) { if (!todayDlg.open) { todayDlg.showModal(); __fireObservers(todayDlg); } }
function closeTodayOverviewDialog(restoreFocus) { if (todayDlg.open) { todayDlg.close(); __fireObservers(todayDlg); } }
function openSharedStatesDrawer() { if (!ssDrawer.hidden) return; if (!drawer.hidden) closeCeoInboxDrawer(false); ssDrawer.hidden = false; __fireObservers(ssDrawer); }
function closeSharedStatesDrawer(restoreFocus) { if (ssDrawer.hidden) return; ssDrawer.hidden = true; __fireObservers(ssDrawer); }
function __tabOf(host, target) {
 const tabs = host.querySelectorAll('[data-osi-target="' + target + '"]');
 return tabs.length ? tabs[0] : null;
}
function __pillOf(host, target) {
 const tab = __tabOf(host, target);
 const pills = tab ? tab.querySelectorAll('.osi-cnt') : [];
 return pills.length ? pills[0] : null;
}
function __labelOf(host, target) {
 const tab = __tabOf(host, target);
 const labels = tab ? tab.querySelectorAll('.osi-lbl') : [];
 return labels.length ? labels[0] : null;
}
const $ = id => doc.getElementById(id);
const document = doc;
const navigator = { platform: 'MacIntel' };
"""


def _run_vm(scenario_js: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for unified switcher behavior tests")
    source = MODULE_PATH.read_text(encoding="utf-8")
    program = (
        "const vm = require('node:vm');\n"
        "const src = " + json.dumps(_FAKE_DOM_JS + _HARNESS_PRELUDE + "\n" + source) + ";\n"
        "const scenario = " + json.dumps("\n" + scenario_js) + ";\n"
        "vm.runInNewContext(src + scenario, { console });\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(program)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node VM execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class UnifiedSearchInboxStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = MODULE_PATH.read_text(encoding="utf-8")
        cls.template = TEMPLATE_PATH.read_text(encoding="utf-8")
        cls.dashboard = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.css = HYBRID_CSS_PATH.read_text(encoding="utf-8")

    def test_module_wired_in_template_and_built_page(self) -> None:
        directive = "<!-- @include js/68-unified-search-inbox.js -->"
        self.assertIn(directive, self.template)
        self.assertLess(
            self.template.index("<!-- @include js/65-ux-r3-r10-b.js -->"),
            self.template.index(directive),
            "68-unified-search-inbox.js must load right after 65-ux-r3-r10-b.js",
        )
        self.assertIn("initUnifiedSearchInboxSwitchers", self.dashboard)
        self.assertIn("osi-switcher", self.dashboard)
        self.assertIn(".osi-switcher{", self.dashboard)

    def test_module_hygiene_line_cap_and_newline(self) -> None:
        data = MODULE_PATH.read_bytes()
        self.assertTrue(data.endswith(b"\n"), "module must end with a trailing newline")
        self.assertLess(data.count(b"\n"), MAX_MODULE_LINES, "module exceeds the 2,500-line cap")
        self.assertTrue(data, "module is empty")

    def test_module_zero_forbidden_patterns(self) -> None:
        for forbidden in FORBIDDEN_TEXT:
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.module)
        self.assertNotIn(EM_DASH, self.module, "module must not introduce em dashes")
        self.assertIn("document.createElement", self.module)
        self.assertNotIn("<div", self.module)
        self.assertNotIn("<button", self.module)
        self.assertNotIn("<kbd", self.module)
        self.assertNotIn("<span", self.module)

    def test_css_teal_only_short_transitions_and_hide_contracts(self) -> None:
        block = self.css[self.css.index(".osi-switcher") :]
        self.assertIn("var(--teal)", block)
        for forbidden_hex in ("#245fc2", "#91b6ff"):
            with self.subTest(hex=forbidden_hex):
                self.assertNotIn(forbidden_hex, block)
        self.assertNotIn("will-change", block)
        self.assertNotIn("blur(", block)
        self.assertNotIn("transition", block, "osi block must not declare its own motion")
        # The motion contract still holds globally: the button transition the
        # tabs ride lives in 00-tokens-base.css and is disabled under
        # prefers-reduced-motion / :root.reduced-motion by the base sheets.
        tokens_css = (ROOT / "web" / "dashboard" / "styles" / "00-tokens-base.css").read_text(encoding="utf-8")
        self.assertRegex(tokens_css, r"button\{[^}]*transition:border-color \.15s,background \.15s")
        self.assertIn("@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}", tokens_css)
        self.assertTrue(self.css.endswith("\n"), "36-hybrid-bot-ui.css must end with a newline")
        for hide_contract in (
            ".kt-react-row{display:none!important}",
            "#boardSavedViewsBar{display:none!important}",
            "#schedViewAgendaBtn{display:none!important}",
        ):
            self.assertIn(hide_contract, self.css)

    def test_canonical_glossary_labels(self) -> None:
        for label in GLOSSARY_LABELS:
            with self.subTest(label=label):
                self.assertIn("'" + label + "'", self.module)

    def test_host_hooks_read_only_and_observer_based_sync(self) -> None:
        for hook in HOST_HOOKS:
            with self.subTest(hook=hook):
                self.assertIn("typeof " + hook + " === 'function'", self.module)
                self.assertNotIn("function " + hook + "(", self.module)
        self.assertIn("function syncUnifiedSwitcherLabels()", self.module)
        self.assertIn("function initUnifiedSearchInboxSwitchers()", self.module)
        self.assertIn("new MutationObserver", self.module)
        self.assertIn("'tablist'", self.module)
        self.assertIn("attributeFilter: ['lang']", self.module)
        # Guarded writes only: the observers must never loop on themselves.
        for guard in ("osiSetAttr(", "osiSetText("):
            self.assertIn(guard, self.module)
        self.assertIn("getAttribute(name) !== value", self.module)
        self.assertIn("textContent !== value", self.module)

    def test_module_passes_node_syntax_check(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required")
        proc = subprocess.run([node, "--check", str(MODULE_PATH)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class UnifiedSearchInboxBehaviorTests(unittest.TestCase):
    """Node VM scenarios over the shared fake DOM harness."""

    def test_switch_cmd_to_global_carries_query_and_fires_input(self) -> None:
        result = _run_vm(r"""
openCommandPalette();
cmdInput.value = 'deploy log';
__tabOf(cmdDlg, 'global').click();
console.log(JSON.stringify({
 cmdOpen: cmdDlg.open,
 gsOpen: gsDlg.open,
 gsQuery: gsInput.value,
 gsFocused: document.activeElement === gsInput,
 inputEvents: inputEvents.slice(),
 cmdBarGlobalSel: __tabOf(cmdDlg, 'global').getAttribute('aria-selected'),
 gsBarGlobalSel: __tabOf(gsDlg, 'global').getAttribute('aria-selected'),
 gsBarCmdSel: __tabOf(gsDlg, 'cmd').getAttribute('aria-selected'),
 gsBarCmdTabindex: __tabOf(gsDlg, 'cmd').getAttribute('tabindex'),
}));
""")
        self.assertFalse(result["cmdOpen"], "cmd palette must close")
        self.assertTrue(result["gsOpen"], "global search must open")
        self.assertEqual(result["gsQuery"], "deploy log")
        self.assertTrue(result["gsFocused"], "global search input must hold focus")
        self.assertIn("global:deploy log", result["inputEvents"])
        self.assertNotIn("cmd:deploy log", result["inputEvents"], "the source input must not receive a spurious input event")
        self.assertEqual(result["cmdBarGlobalSel"], "true")
        self.assertEqual(result["gsBarGlobalSel"], "true")
        self.assertEqual(result["gsBarCmdSel"], "false")
        self.assertEqual(result["gsBarCmdTabindex"], "-1")

    def test_switch_global_to_cmd_preserves_query(self) -> None:
        result = _run_vm(r"""
openGlobalSearch();
gsInput.value = '회의록';
__tabOf(gsDlg, 'cmd').click();
console.log(JSON.stringify({
 gsOpen: gsDlg.open,
 cmdOpen: cmdDlg.open,
 cmdQuery: cmdInput.value,
 cmdFocused: document.activeElement === cmdInput,
 inputEvents: inputEvents.slice(),
 cmdBarCmdSel: __tabOf(cmdDlg, 'cmd').getAttribute('aria-selected'),
}));
""")
        self.assertFalse(result["gsOpen"])
        self.assertTrue(result["cmdOpen"])
        self.assertEqual(result["cmdQuery"], "회의록")
        self.assertTrue(result["cmdFocused"])
        self.assertIn("cmd:회의록", result["inputEvents"])
        self.assertEqual(result["cmdBarCmdSel"], "true")

    def test_room_tab_visibility_and_query_transfer(self) -> None:
        result = _run_vm(r"""
const roomHiddenWhileMessengerClosed = __tabOf(cmdDlg, 'room').hidden;
openCommandPalette();
cmdInput.value = '주간 보고';
__tabOf(cmdDlg, 'room').click();
const blockedWhileClosed = roomBar.hidden;
msgDlg.showModal();
__fireObservers(msgDlg);
const roomVisibleOnceOpen = !__tabOf(cmdDlg, 'room').hidden;
__tabOf(cmdDlg, 'room').click();
console.log(JSON.stringify({
 roomHiddenWhileMessengerClosed,
 blockedWhileClosed,
 roomVisibleOnceOpen,
 cmdOpen: cmdDlg.open,
 roomBarHidden: roomBar.hidden,
 roomQuery: roomInput.value,
 roomFocused: document.activeElement === roomInput,
 inputEvents: inputEvents.slice(),
 roomTabindex: __tabOf(cmdDlg, 'room').getAttribute('tabindex'),
 cmdTabindex: __tabOf(cmdDlg, 'cmd').getAttribute('tabindex'),
}));
""")
        self.assertTrue(result["roomHiddenWhileMessengerClosed"])
        self.assertTrue(result["blockedWhileClosed"], "room switch must be a no-op while the messenger is closed")
        self.assertTrue(result["roomVisibleOnceOpen"])
        self.assertFalse(result["cmdOpen"])
        self.assertFalse(result["roomBarHidden"])
        self.assertEqual(result["roomQuery"], "주간 보고")
        self.assertTrue(result["roomFocused"])
        self.assertIn("room:주간 보고", result["inputEvents"])
        self.assertEqual(result["roomTabindex"], "-1")
        self.assertEqual(result["cmdTabindex"], "0")

    def test_inbox_activity_switching_mirrors_live_counts(self) -> None:
        result = _run_vm(r"""
badge.textContent = '3';
badge.hidden = false;
__fireObservers(badge);
afCount.textContent = '7';
__fireObservers(afCount);
openCeoInboxDrawer();
const drawerInboxPill = __pillOf(drawer, 'inbox').textContent;
const drawerActivityPill = __pillOf(drawer, 'activity').textContent;
const afInboxPill = __pillOf(afDlg, 'inbox').textContent;
const afActivityPill = __pillOf(afDlg, 'activity').textContent;
const afInboxPillHidden = __pillOf(afDlg, 'inbox').hidden;
__tabOf(drawer, 'activity').click();
const drawerClosed = drawer.hidden;
const afOpened = afDlg.open;
__tabOf(afDlg, 'inbox').click();
const afClosed = !afDlg.open;
const drawerReopened = !drawer.hidden;
badge.hidden = true;
__fireObservers(badge);
const pillHiddenWhenBadgeHidden = __pillOf(afDlg, 'inbox').hidden;
console.log(JSON.stringify({
 drawerInboxPill, drawerActivityPill, afInboxPill, afActivityPill, afInboxPillHidden,
 drawerClosed, afOpened, afClosed, drawerReopened, pillHiddenWhenBadgeHidden,
 drawerInboxSel: __tabOf(drawer, 'inbox').getAttribute('aria-selected'),
 afInboxSelAfterReopen: __tabOf(afDlg, 'inbox').getAttribute('aria-selected'),
}));
""")
        self.assertEqual(result["drawerInboxPill"], "3")
        self.assertEqual(result["drawerActivityPill"], "7")
        self.assertEqual(result["afInboxPill"], "3")
        self.assertEqual(result["afActivityPill"], "7")
        self.assertFalse(result["afInboxPillHidden"])
        self.assertTrue(result["drawerClosed"])
        self.assertTrue(result["afOpened"])
        self.assertTrue(result["afClosed"])
        self.assertTrue(result["drawerReopened"])
        self.assertTrue(result["pillHiddenWhenBadgeHidden"], "pill must hide when the badge hides")
        self.assertEqual(result["drawerInboxSel"], "true")
        self.assertEqual(result["afInboxSelAfterReopen"], "true")

    def test_inbox_today_shared_switching_and_shared_badge_mirroring(self) -> None:
        result = _run_vm(r"""
ssBadge.textContent = '5';
ssBadge.hidden = false;
__fireObservers(ssBadge);
openCeoInboxDrawer();
const drawerSharedPill = __pillOf(drawer, 'shared').textContent;
const drawerSharedPillHidden = __pillOf(drawer, 'shared').hidden;
const afSharedPill = __pillOf(afDlg, 'shared').textContent;
const todayHasNoPill = __pillOf(todayDlg, 'today') === null;
const afTodayLbl = __labelOf(afDlg, 'today').textContent;
const ssInboxLbl = __labelOf(ssDrawer, 'inbox').textContent;
__tabOf(drawer, 'today').click();
const drawerClosedForToday = drawer.hidden;
const todayOpened = todayDlg.open;
const todaySelInTodayBar = __tabOf(todayDlg, 'today').getAttribute('aria-selected');
const todaySelInDrawerBar = __tabOf(drawer, 'today').getAttribute('aria-selected');
__tabOf(todayDlg, 'shared').click();
const todayClosedForShared = !todayDlg.open;
const sharedOpened = !ssDrawer.hidden;
const sharedSelInSharedBar = __tabOf(ssDrawer, 'shared').getAttribute('aria-selected');
const sharedPillInShared = __pillOf(ssDrawer, 'shared').textContent;
__tabOf(ssDrawer, 'inbox').click();
const sharedClosedForInbox = ssDrawer.hidden;
const inboxReopened = !drawer.hidden;
ssBadge.hidden = true;
__fireObservers(ssBadge);
const pillHiddenWhenBadgeHidden = __pillOf(drawer, 'shared').hidden;
console.log(JSON.stringify({
 drawerSharedPill, drawerSharedPillHidden, afSharedPill, todayHasNoPill,
 afTodayLbl, ssInboxLbl,
 drawerClosedForToday, todayOpened, todaySelInTodayBar, todaySelInDrawerBar,
 todayClosedForShared, sharedOpened, sharedSelInSharedBar, sharedPillInShared,
 sharedClosedForInbox, inboxReopened, pillHiddenWhenBadgeHidden,
 inboxSelAfterReopen: __tabOf(drawer, 'inbox').getAttribute('aria-selected'),
 todayTabindexAfterReopen: __tabOf(todayDlg, 'today').getAttribute('tabindex'),
}));
""")
        self.assertEqual(result["drawerSharedPill"], "5", "#sharedStatesBadge must mirror into every shared tab pill")
        self.assertFalse(result["drawerSharedPillHidden"])
        self.assertEqual(result["afSharedPill"], "5")
        self.assertTrue(result["todayHasNoPill"], "the today tab must stay a plain label (no count source)")
        self.assertEqual(result["afTodayLbl"], "오늘 요약")
        self.assertEqual(result["ssInboxLbl"], "승인·막힘 인박스")
        self.assertTrue(result["drawerClosedForToday"], "switching to today must close the inbox drawer without focus restore")
        self.assertTrue(result["todayOpened"])
        self.assertEqual(result["todaySelInTodayBar"], "true")
        self.assertEqual(result["todaySelInDrawerBar"], "true")
        self.assertTrue(result["todayClosedForShared"])
        self.assertTrue(result["sharedOpened"])
        self.assertEqual(result["sharedSelInSharedBar"], "true")
        self.assertEqual(result["sharedPillInShared"], "5")
        self.assertTrue(result["sharedClosedForInbox"])
        self.assertTrue(result["inboxReopened"])
        self.assertTrue(result["pillHiddenWhenBadgeHidden"], "shared pill must hide when #sharedStatesBadge hides")
        self.assertEqual(result["inboxSelAfterReopen"], "true")
        self.assertEqual(result["todayTabindexAfterReopen"], "-1")

    def test_reinit_is_idempotent_across_all_four_inbox_containers(self) -> None:
        result = _run_vm(r"""
initUnifiedSearchInboxSwitchers();
initUnifiedSearchInboxSwitchers();
const todayBar = todayDlg.querySelector('.osi-switcher');
const ssBar = ssDrawer.querySelector('.osi-switcher');
console.log(JSON.stringify({
 cmdBars: cmdDlg.querySelectorAll('.osi-switcher').length,
 gsBars: gsDlg.querySelectorAll('.osi-switcher').length,
 drawerBars: drawer.querySelectorAll('.osi-switcher').length,
 afBars: afDlg.querySelectorAll('.osi-switcher').length,
 todayBars: todayDlg.querySelectorAll('.osi-switcher').length,
 ssBars: ssDrawer.querySelectorAll('.osi-switcher').length,
 cmdTabs: cmdDlg.querySelectorAll('.osi-tab').length,
 drawerTabs: drawer.querySelectorAll('.osi-tab').length,
 todayTabs: todayDlg.querySelectorAll('.osi-tab').length,
 ssTabs: ssDrawer.querySelectorAll('.osi-tab').length,
 drawerBarBeforeTabs: drawer.children.indexOf(drawer.querySelector('.osi-switcher')) < drawer.children.indexOf(drawerTabs),
 afBarBeforeTabs: afDlg.children.indexOf(afDlg.querySelector('.osi-switcher')) < afDlg.children.indexOf(afTabs),
 cmdBarIsFirstChild: cmdDlg.firstElementChild === cmdDlg.querySelector('.osi-switcher'),
 todayBarBelowHeaderAboveBody: todayDlg.children.indexOf(todayBar) > todayDlg.children.indexOf(todayHead) && todayDlg.children.indexOf(todayBar) < todayDlg.children.indexOf(todayBody),
 ssBarBelowHeaderBeforeFilters: ssDrawer.children.indexOf(ssBar) > ssDrawer.children.indexOf(ssHead) && ssDrawer.children.indexOf(ssBar) < ssDrawer.children.indexOf(ssFilters),
 todayAriaControls: __tabOf(todayDlg, 'today').getAttribute('aria-controls'),
 ssAriaControls: __tabOf(ssDrawer, 'shared').getAttribute('aria-controls'),
}));
""")
        for key in ("cmdBars", "gsBars", "drawerBars", "afBars", "todayBars", "ssBars"):
            self.assertEqual(result[key], 1, f"duplicate switcher bars in {key}")
        self.assertEqual(result["cmdTabs"], 3)
        self.assertEqual(result["drawerTabs"], 4)
        self.assertEqual(result["todayTabs"], 4)
        self.assertEqual(result["ssTabs"], 4)
        self.assertTrue(result["drawerBarBeforeTabs"])
        self.assertTrue(result["afBarBeforeTabs"])
        self.assertTrue(result["cmdBarIsFirstChild"])
        self.assertTrue(result["todayBarBelowHeaderAboveBody"], "today switcher must sit between the header and #todayOverviewBody")
        self.assertTrue(result["ssBarBelowHeaderBeforeFilters"], "shared switcher must sit below the header, above #sharedStatesFilters")
        self.assertEqual(result["todayAriaControls"], "todayOverviewDialog")
        self.assertEqual(result["ssAriaControls"], "sharedStatesDrawer")

    def test_lang_attribute_toggle_updates_labels(self) -> None:
        result = _run_vm(r"""
const koCmd = __labelOf(cmdDlg, 'cmd').textContent;
const koGlobal = __labelOf(gsDlg, 'global').textContent;
const koRoom = __labelOf(cmdDlg, 'room').textContent;
const koInbox = __labelOf(drawer, 'inbox').textContent;
const koActivity = __labelOf(afDlg, 'activity').textContent;
const koToday = __labelOf(todayDlg, 'today').textContent;
const koShared = __labelOf(ssDrawer, 'shared').textContent;
document.documentElement.lang = 'en';
__fireObservers(document.documentElement);
const enCmd = __labelOf(cmdDlg, 'cmd').textContent;
const enGlobal = __labelOf(gsDlg, 'global').textContent;
const enRoom = __labelOf(cmdDlg, 'room').textContent;
const enInbox = __labelOf(drawer, 'inbox').textContent;
const enActivity = __labelOf(afDlg, 'activity').textContent;
const enToday = __labelOf(todayDlg, 'today').textContent;
const enShared = __labelOf(ssDrawer, 'shared').textContent;
const enAria = gsDlg.querySelector('.osi-switcher').getAttribute('aria-label');
document.documentElement.lang = 'ko';
__fireObservers(document.documentElement);
const backKoCmd = __labelOf(cmdDlg, 'cmd').textContent;
const backKoToday = __labelOf(todayDlg, 'today').textContent;
console.log(JSON.stringify({
 koCmd, koGlobal, koRoom, koInbox, koActivity, koToday, koShared,
 enCmd, enGlobal, enRoom, enInbox, enActivity, enToday, enShared, enAria, backKoCmd, backKoToday,
}));
""")
        self.assertEqual(result["koCmd"], "명령")
        self.assertEqual(result["koGlobal"], "전체 검색")
        self.assertEqual(result["koRoom"], "방 내 검색")
        self.assertEqual(result["koInbox"], "승인·막힘 인박스")
        self.assertEqual(result["koActivity"], "활동 피드")
        self.assertEqual(result["koToday"], "오늘 요약")
        self.assertEqual(result["koShared"], "공유 진척·결정")
        self.assertEqual(result["enCmd"], "Commands")
        self.assertEqual(result["enGlobal"], "Global search")
        self.assertEqual(result["enRoom"], "In this room")
        self.assertEqual(result["enInbox"], "Approvals inbox")
        self.assertEqual(result["enActivity"], "Activity feed")
        self.assertEqual(result["enToday"], "Today summary")
        self.assertEqual(result["enShared"], "Shared progress")
        self.assertEqual(result["enAria"], "Switch search")
        self.assertEqual(result["backKoCmd"], "명령")
        self.assertEqual(result["backKoToday"], "오늘 요약")

    def test_arrow_keys_rove_and_activate_without_stealing_other_keys(self) -> None:
        result = _run_vm(r"""
openCommandPalette();
const cmdTab = __tabOf(cmdDlg, 'cmd');
const arrowEv = makeFakeEvent('keydown', cmdTab, { key: 'ArrowRight' });
cmdTab.dispatchEvent(arrowEv);
const arrowMovedToGlobal = gsDlg.open && !cmdDlg.open && document.activeElement === gsInput;
const escapeEv = makeFakeEvent('keydown', cmdTab, { key: 'Escape' });
cmdTab.dispatchEvent(escapeEv);
const escapeNotIntercepted = !escapeEv.defaultPrevented;
const enterEv = makeFakeEvent('keydown', cmdTab, { key: 'Enter' });
cmdTab.dispatchEvent(enterEv);
const enterNotIntercepted = !enterEv.defaultPrevented;
const upEv = makeFakeEvent('keydown', cmdTab, { key: 'ArrowUp' });
cmdTab.dispatchEvent(upEv);
const upNotIntercepted = !upEv.defaultPrevented;
openCeoInboxDrawer();
const inboxTab = __tabOf(drawer, 'inbox');
const inboxArrow = makeFakeEvent('keydown', inboxTab, { key: 'ArrowRight' });
inboxTab.dispatchEvent(inboxArrow);
const inboxArrowSwitched = afDlg.open && drawer.hidden;
console.log(JSON.stringify({
 arrowEvPrevented: arrowEv.defaultPrevented,
 arrowMovedToGlobal, escapeNotIntercepted, enterNotIntercepted, upNotIntercepted,
 inboxArrowPrevented: inboxArrow.defaultPrevented, inboxArrowSwitched,
}));
""")
        self.assertTrue(result["arrowEvPrevented"])
        self.assertTrue(result["arrowMovedToGlobal"])
        self.assertTrue(result["escapeNotIntercepted"])
        self.assertTrue(result["enterNotIntercepted"])
        self.assertTrue(result["upNotIntercepted"])
        self.assertTrue(result["inboxArrowPrevented"])
        self.assertTrue(result["inboxArrowSwitched"])


if __name__ == "__main__":
    unittest.main()
