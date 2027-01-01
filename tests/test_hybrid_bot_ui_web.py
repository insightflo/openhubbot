"""Web Hybrid Bot-First UI tests (cute/clean polish, rail removed).

Covers the CEO-approved state of ``dashboard.html`` after removing the
face-only Live Bots rail (per CEO feedback: face-only avatars are not
recognizable; the named room list is the canonical navigation):
1. Static invariants: module wiring (36 modular sources), the rail module
   / include / CSS / runtime markers are fully absent, zero HTML-string
   sinks / ``eval`` / ``state.peers``, and the cute/clean menu polish
   keeping every existing DOM id intact.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_bot_schedules_web import _contrast, _parse_hex, _parse_root_vars
from tests.test_saved_views_and_palette import _FAKE_DOM_JS

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
TEMPLATE_PATH = ROOT / "web" / "dashboard" / "index.template.html"
RAIL_MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "34-messenger-live-bots-rail.js"
HYBRID_CSS_PATH = ROOT / "web" / "dashboard" / "styles" / "36-hybrid-bot-ui.css"
UX_R1_R10_CSS_PATH = ROOT / "web" / "dashboard" / "styles" / "20-ux-r1-r10.css"
SHELL_BOARD_SCHEDULE_MARKUP_PATH = ROOT / "web" / "dashboard" / "markup" / "00-shell-board-schedule.html"
CHAT_DRAWERS_MARKUP_PATH = ROOT / "web" / "dashboard" / "markup" / "20-dialogs-chat-drawers.html"
BOARD_ROUTING_JS_PATH = ROOT / "web" / "dashboard" / "js" / "40-board-routing.js"
SCHEDULE_AGENDA_INSPECTOR_JS_PATH = ROOT / "web" / "dashboard" / "js" / "85-schedule-agenda-inspector.js"
SCHEDULE_SERIES_VOICE_JS_PATH = ROOT / "web" / "dashboard" / "js" / "88-schedule-series-voice.js"
SCHEDULE_SERIES_JS_PATH = ROOT / "web" / "dashboard" / "js" / "88-schedule-series-voice.js"
UX_R3_R10_A_JS_PATH = ROOT / "web" / "dashboard" / "js" / "60-ux-r3-r10-a.js"
UX_R5_RUNTIME_JS_PATH = ROOT / "web" / "dashboard" / "js" / "60-ux-r5-runtime.js"
MESSENGER_COMPOSER_JS_PATH = ROOT / "web" / "dashboard" / "js" / "37-messenger-composer.js"
MESSENGER_CORE_JS_PATH = ROOT / "web" / "dashboard" / "js" / "30-messenger-core.js"
MESSENGER_ROOM_CONTROLS_JS_PATH = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
MESSENGER_ROOM_MAIN_JS_PATH = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-main.js"


def _read_room_controls_bundle() -> str:
    return MESSENGER_ROOM_CONTROLS_JS_PATH.read_text(encoding="utf-8") + MESSENGER_ROOM_MAIN_JS_PATH.read_text(encoding="utf-8")
INSPECTOR_SNIPPETS_JS_PATH = ROOT / "web" / "dashboard" / "js" / "17-inspector-snippets.js"
I18N_HELPERS_JS_PATH = ROOT / "web" / "dashboard" / "js" / "00-i18n-pure-helpers-a.js"

HYBRID_CSS_MARKER = "/* --- Hybrid Bot-First UI: Cute/Clean Menu Polish --- */"

FORBIDDEN_TOKENS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "state.peers",
)

MODULE_DIRS = ("styles", "markup", "js")

RAIL_MARKERS = (
    "ktmLiveBotsRail",
    "messengerLiveBotsRail",
    "live-bots-rail",
    "ktm-lb-btn",
    "ktm-lb-av",
    "ktm-lb-ring",
    "ktm-lb-name",
    "ktmLiveBotsStatusLabel",
    "buildKtmLiveBotsRailModel",
    "installKtmLiveBotsRailBridge",
    "renderKtmLiveBotsRail",
    "ktmLiveBotsRingPulse",
)


def _extract_style_css(html: str) -> str:
    m = re.search(r"<style>([\s\S]*?)</style>", html, re.IGNORECASE)
    assert m is not None, "dashboard.html lost its <style> block"
    return m.group(1)


def _extract_hybrid_css(html: str) -> str:
    start = html.index(HYBRID_CSS_MARKER)
    end = html.index("</style>", start)
    return html[start:end]


def _extract_function(source: str, name: str) -> str:
    match = re.search(r"(?:^|\n)((?:async\s+)?function\s+" + re.escape(name) + r"\s*\()", source)
    if not match:
        raise AssertionError(f"function {name} not found")
    start = match.start(1)
    cursor = match.end(1) - 1
    paren_depth = 0
    while cursor < len(source):
        char = source[cursor]
        if char == "(":
            paren_depth += 1
        elif char == ")":
            paren_depth -= 1
            if paren_depth == 0:
                break
        cursor += 1
    if paren_depth != 0:
        raise AssertionError(f"unbalanced parameters for {name}")
    brace = source.index("{", cursor + 1)
    depth = 0
    for index in range(brace, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError(f"unbalanced braces for {name}")


def _run_node_json(js_body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for toolbar customizer behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class HybridBotUiStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.hybrid_css = _extract_hybrid_css(cls.html)
        cls.template = TEMPLATE_PATH.read_text(encoding="utf-8")

    def test_no_forbidden_tokens(self) -> None:
        for bad in FORBIDDEN_TOKENS:
            with self.subTest(forbidden=bad):
                self.assertNotIn(bad, self.html)

    def test_live_bots_rail_fully_removed(self) -> None:
        # The rail module file is gone...
        self.assertFalse(RAIL_MODULE_PATH.exists(), "34-messenger-live-bots-rail.js must be deleted")
        # ...its include directive is gone...
        self.assertNotIn("34-messenger-live-bots-rail.js", self.template)
        self.assertEqual(self.template.count("<!-- @include"), 69, "template must wire exactly 69 include directives")
        # ...and no rail marker survives in the built page or the CSS module.
        for marker in RAIL_MARKERS:
            with self.subTest(marker=marker):
                self.assertNotIn(marker, self.html)
                self.assertNotIn(marker, self.hybrid_css)
        self.assertNotIn("ktm-live-bots-rail", _extract_style_css(self.html))
        # Module 33 now chains directly into 35.
        js_33 = self.template.index("<!-- @include js/33-messenger-bot-panel-trace.js -->")
        js_35 = self.template.index("<!-- @include js/35-messenger-visuals.js -->")
        self.assertLess(js_33, js_35)

    def test_module_wiring_34_modules(self) -> None:
        expected_counts = {"styles": 14, "markup": 3, "js": 52}
        modules: list[Path] = []
        for subdir in MODULE_DIRS:
            directory = ROOT / "web" / "dashboard" / subdir
            self.assertTrue(directory.is_dir(), f"missing module directory: {directory}")
            files = sorted(p for p in directory.iterdir() if p.is_file())
            self.assertEqual(len(files), expected_counts[subdir], f"unexpected {subdir} module count")
            modules.extend(files)
        self.assertEqual(len(modules), 69, f"expected 69 modular sources, found {len(modules)}")
        template_includes = re.findall(r"<!-- @include ([^\s]+?) -->", self.template)
        self.assertEqual(len(template_includes), 69, "template include count mismatch")
        self.assertEqual(
            sorted(template_includes),
            sorted(m.relative_to(ROOT / "web" / "dashboard").as_posix() for m in modules),
        )
        data = HYBRID_CSS_PATH.read_bytes()
        self.assertTrue(data, "36-hybrid-bot-ui.css is empty")
        self.assertTrue(data.endswith(b"\n"), "36-hybrid-bot-ui.css must end with a newline")

    def test_board_saved_views_bar_hidden_in_hybrid_css(self) -> None:
        css = HYBRID_CSS_PATH.read_text(encoding="utf-8")
        self.assertIn("#boardSavedViewsBar{display:none!important}", css)

    def test_css_motion_and_hover_contract(self) -> None:
        # Baseline: no layout transitions, no will-change, no blur. The TTS icon
        # polish adds short color/opacity fades (<= 180ms) and hover states only
        # inside @media (hover: hover).
        css = self.hybrid_css
        transitions = re.findall(r"transition\s*:\s*([^;}]+)", css)
        self.assertTrue(transitions)
        for declaration in transitions:
            declaration = declaration.strip()
            if declaration.startswith("none"):
                continue
            durations = re.findall(r"(\d+(?:\.\d+)?)ms", declaration)
            self.assertTrue(durations, f"transition without duration: {declaration}")
            for ms in durations:
                self.assertLessEqual(float(ms), 180, f"transition over 180ms: {declaration}")
        self.assertNotIn("transition:all", css.replace(" ", ""))
        self.assertNotIn("will-change", css)
        self.assertNotIn("blur(", css)
        css_without_hover_media = re.sub(r"@media \(hover: hover\)\{[\s\S]*?\n\}", "", css)
        self.assertNotRegex(css_without_hover_media, r":hover")
        hover_blocks = re.findall(r"@media \(hover: hover\)\{([\s\S]*?)\n\}", css)
        self.assertTrue(any(":hover" in block for block in hover_blocks), "expected hover rules inside @media (hover: hover)")

    def test_light_theme_hover_rows_use_popover_hover_token(self) -> None:
        css = self.hybrid_css
        self.assertIn(
            ".ktm-toolbar-edit-row:hover{background:var(--kub-pop-item-hover);border-color:var(--border-subtle)}",
            css,
        )
        self.assertIn(
            ".ktm-members-popover .ktm-member-row:hover{background:var(--kub-pop-item-hover);border-color:var(--border-subtle)}",
            css,
        )
        self.assertNotIn(".ktm-toolbar-edit-row:hover{background:var(--kt-head-btn-bg)", css)
        self.assertNotIn(".ktm-members-popover .ktm-member-row:hover{background:var(--kt-head-btn-bg)", css)

    def test_menu_polish_keeps_dom_ids_and_adds_soft_accents(self) -> None:
        css = self.hybrid_css
        # Gentle rounded menu popover + items, subtle teal focus/active accents.
        self.assertIn("#moreToolsMenu{border-radius:18px", css)
        self.assertIn("#moreToolsMenu button{border-radius:11px", css)
        self.assertIn("#moreToolsMenu button:focus-visible{outline:2px solid var(--teal)", css)
        self.assertIn('color-mix(in srgb,var(--teal) 45%,var(--border))', css)
        # Chat pills + sidebar cards softened.
        self.assertIn(".ktm-head .ktm-chip{", css)
        self.assertIn("background:var(--panel-2)", css)
        self.assertIn(".ktm-side-search{border-radius:10px", css)
        self.assertIn(".ktm-me-banner{border-radius:14px}", css)
        self.assertIn(".ktm-group-editor{border-radius:14px}", css)
        # Desktop-only room row rounding so the mobile pill radius survives.
        desktop = re.search(r"@media \(min-width:761px\)\{([\s\S]*?)\n\}", css)
        self.assertIsNotNone(desktop)
        assert desktop is not None
        self.assertIn(".ktm-room-item{border-radius:13px}", desktop.group(1))
        # Existing DOM ids are untouched by the polish layer.
        for dom_id in ("moreToolsMenu", "ktmRoomList", "ktmSidebarSearch", "ktmChips"):
            with self.subTest(dom_id=dom_id):
                self.assertIn(f'id="{dom_id}"', self.html)

    def test_room_header_close_in_title_row_and_goal_bar_hidden_by_default(self) -> None:
        # CEO feedback: #ktmClose always sits at the far right of the title row (row 1),
        # never inside the scrollable .ktm-head-acts strip.
        t_start = self.html.index('<div class="ktm-title-row">')
        t_end = self.html.index('<div class="ktm-head-acts">')
        title_block = self.html[t_start:t_end]
        a_start = self.html.index('<div class="ktm-head-acts">')
        a_end = self.html.index("</header>", a_start)
        acts_block = self.html[a_start:a_end]

        self.assertIn('id="ktmClose"', title_block)
        self.assertIn('aria-label="Close"', title_block)
        self.assertNotIn('id="ktmClose"', acts_block)
        self.assertIn(".ktm-title-row #ktmClose{display:inline-flex", self.hybrid_css)
        self.assertIn("margin-left:auto;flex-shrink:0", self.hybrid_css)

        # Room goal bar hidden by default + toolbar toggle in the action strip.
        goal_btn = re.search(r'<button[^>]*id="ktmGoalToolbarBtn"[^>]*>', acts_block)
        self.assertIsNotNone(goal_btn)
        assert goal_btn is not None
        self.assertIn('class="ktm-goal-btn ktm-icon-tab"', goal_btn.group(0))
        self.assertIn('aria-controls="ktmGoalBar"', goal_btn.group(0))
        self.assertIn('aria-expanded="false"', goal_btn.group(0))

        goal_bar = re.search(r'<div id="ktmGoalBar"[^>]*>', self.html)
        self.assertIsNotNone(goal_bar)
        assert goal_bar is not None
        self.assertIn(" hidden", goal_bar.group(0))

        # Runtime keeps the goal bar hidden until the toolbar toggle opens it.
        self.assertIn("let ktmGoalBarVisible = false;", self.html)
        self.assertIn("bar.hidden = !ktmGoalBarVisible;", self.html)

    def test_toolbar_edit_button_and_popover(self) -> None:
        # 도구 편집 button opens the customizer popover from .ktm-head-acts.
        btn = re.search(r'<button[^>]*id="ktmToolbarEditBtn"[^>]*>', self.html)
        self.assertIsNotNone(btn)
        assert btn is not None
        for attr in (
            'class="ktm-toolbar-edit-btn ktm-icon-tab"',
            'aria-label="대화창 도구 편집"',
            'aria-expanded="false"',
            'aria-controls="ktmToolbarEditPopover"',
            'title="도구 편집"',
        ):
            self.assertIn(attr, btn.group(0))
        a_start = self.html.index('<div class="ktm-head-acts">')
        a_end = self.html.index("</header>", a_start)
        self.assertLess(a_start, self.html.index('id="ktmToolbarEditBtn"'), a_end)
        pop = re.search(r'<div id="ktmToolbarEditPopover"[^>]*>', self.html)
        self.assertIsNotNone(pop)
        assert pop is not None
        self.assertIn('class="ktm-top-popover ktm-toolbar-edit-popover"', pop.group(0))
        self.assertIn('role="dialog"', pop.group(0))
        self.assertIn('aria-label="대화창 도구 편집"', pop.group(0))
        self.assertIn(" hidden", pop.group(0))
        pop_start = self.html.index('<div id="ktmToolbarEditPopover"')
        pop_end = self.html.index('</div>\n  <div id="ktmMembersPopover"', pop_start)
        pop_block = self.html[pop_start:pop_end]
        self.assertIn('id="ktmToolbarEditList"', pop_block)
        self.assertIn('class="ktm-toolbar-edit-list"', pop_block)
        self.assertIn('id="ktmToolbarEditReset"', pop_block)
        self.assertIn('id="ktmToolbarEditClose"', pop_block)
        self.assertIn('기본값', pop_block)

        # Catalog + localStorage persistence + data-tool-hidden application in JS.
        self.assertIn('const KTM_TOOLBAR_ITEMS = [', self.html)
        for tool_id in (
            'ktmAutoReadBtn', 'ktmNotifyBtn', 'ktmCallBtn', 'ktmBotPanelBtn',
            'ktmRoomSearchToggle', 'ktmGoalToolbarBtn', 'ktmMuteBtn', 'ktmSummarizeBtn',
            'ktmInviteBtn', 'ktmSplitTopicBtn', 'ktmDeleteRoomBtn', 'ktmReactionFilterBtn',
            'ktmBookmarksBtn', 'ktmGalleryBtn', 'ktmSplitBtn', 'ktmDensityBtn',
            'ktmSoundBtn', 'chatQuickToolsBellBtn', 'ktmVoiceReviewBtn',
        ):
            with self.subTest(tool=tool_id):
                self.assertIn(f"id: '{tool_id}'", self.html)
        # Contextual room actions are never hidden by the customizer.
        for ctx_id in (
            'ktmNextUnreadBtn', 'ktmTaskBoardBtn', 'ktmHideTaskRoomBtn',
            'ktmArchiveGroupRoomBtn', 'ktmConfirmTaskDoneBtn', 'ktmScopeWrap',
            'ktmHubBotSettingsBtn', 'ktmToolbarEditBtn',
        ):
            with self.subTest(contextual=ctx_id):
                self.assertNotIn(f"id: '{ctx_id}'", self.html[self.html.index('const KTM_TOOLBAR_ITEMS = ['):self.html.index('const KTM_VISIBLE_TOOLS_KEY')])
        self.assertIn("peers_bridge.ktmVisibleTools", self.html)
        self.assertIn("ktmApplyToolbarVisibility()", self.html)
        self.assertIn("data-tool-hidden", self.html)

    def test_toolbar_visibility_room_availability_contract(self) -> None:
        apply_fn = _extract_function(self.html, "ktmApplyToolbarVisibility")
        # User preference is orthogonal to room availability: the customizer may
        # only flip data-tool-hidden and must never write the native hidden flag.
        self.assertNotRegex(apply_fn, r"\.hidden\s*=")
        self.assertIn("setAttribute('data-tool-hidden', 'true')", apply_fn)
        self.assertIn("removeAttribute('data-tool-hidden')", apply_fn)

        render_fn = _extract_function(self.html, "renderKtmToolbarEditList")
        self.assertIn("const btn = $(it.id);", render_fn)
        self.assertIn("if (!btn || btn.hidden) continue;", render_fn)
        self.assertIn("btn.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' });", render_fn)

        sync_fn = _extract_function(self.html, "syncMessengerHeaderActions")
        apply_pos = sync_fn.index("ktmApplyToolbarVisibility();")
        pop_pos = sync_fn.index("$('ktmToolbarEditPopover')")
        render_pos = sync_fn.index("renderKtmToolbarEditList();")
        self.assertLess(apply_pos, pop_pos)
        self.assertLess(pop_pos, render_pos)

    def test_gear_icons_use_notched_lucide_cogwheel(self) -> None:
        start = self.html.index('id="ktmHubBotSettingsBtn"')
        end = self.html.index("</button>", start)
        button = self.html[start:end]
        self.assertIn('d="M12.22 2h-.44', button)
        self.assertIn('<circle cx="12" cy="12" r="3"/>', button)
        self.assertNotIn('M12 3v2.4M12 18.6V21', button)
        self.assertNotIn('M5.6 5.6l1.7 1.7', button)

        gear_line = next(line for line in self.html.splitlines() if line.strip().startswith('gear: {'))
        self.assertIn('M12.22 2h-.44', gear_line)
        self.assertIn("['circle', { cx: 12, cy: 12, r: 3 }]", gear_line)
        self.assertNotIn('M12 3v2.4', gear_line)

    def test_toolbar_edit_list_clones_toolbar_button_svg(self) -> None:
        render_fn = _extract_function(self.html, "renderKtmToolbarEditList")
        self.assertIn("const srcSvg = btn.querySelector('svg.ktm-ico:not([hidden])') || btn.querySelector('svg.ktm-ico');", render_fn)
        self.assertIn("const ico = srcSvg ? srcSvg.cloneNode(true) : createKubaiIcon(it.icon, { size: 'sm' });", render_fn)
        self.assertIn("row.append(cb, ico, name, nameEn);", render_fn)

    def test_toolbar_edit_popover_title_matches_button_icon(self) -> None:
        btn_start = self.html.index('id="ktmToolbarEditBtn"')
        svg_start = self.html.index('<svg class="ktm-ico"', btn_start)
        svg_end = self.html.index('</svg>', svg_start) + len('</svg>')
        btn_svg = self.html[svg_start:svg_end]

        title_start = self.html.index('id="ktmToolbarEditPopTitle"')
        title_end = self.html.index('<span class="ktm-toolbar-edit-head-acts">', title_start)
        title_block = self.html[title_start:title_end]
        self.assertIn(btn_svg, title_block)
        self.assertNotIn('data-kub-ico="gear"', title_block)
        self.assertIn('.ktm-toolbar-edit-row .ktm-ico, #ktmToolbarEditPopTitle .ktm-ico { width: 15px; height: 15px; flex-shrink: 0; }', self.hybrid_css)
        self.assertIn('#ktmToolbarEditPopTitle { display: inline-flex; align-items: center; gap: 6px; }', self.hybrid_css)

    def test_toolbar_editor_behavior_filters_room_hidden_and_reenables_user_hidden(self) -> None:
        start = self.html.index("const KTM_TOOLBAR_ITEMS = [")
        end = self.html.index("function closeKtmToolbarEditPopover", start)
        feature = self.html[start:end]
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
  this.scrolls = [];
  this.textContent = '';
  this.className = '';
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
  copy.children = deep ? this.children.map(child => typeof child.cloneNode === 'function' ? child.cloneNode(true) : child) : [];
  return copy;
 }
 querySelector(selector) {
  const isKtmIcon = node => node && node.tagName === 'SVG' && String(node.className || '').split(/\s+/).includes('ktm-ico');
  if (selector === 'svg.ktm-ico:not([hidden])') return this.children.find(node => isKtmIcon(node) && !node.hidden) || null;
  if (selector === 'svg.ktm-ico') return this.children.find(node => isKtmIcon(node)) || null;
  return null;
 }
 setAttribute(name, value) { this.attributes[name] = String(value); }
 removeAttribute(name) { delete this.attributes[name]; }
 getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
 addEventListener(name, fn) { this.listeners[name] = fn; }
 scrollIntoView(opts) { this.scrolls.push(opts || {}); }
}
const nodes = new Map();
nodes.set('ktmToolbarEditList', new FakeNode('div'));
const context = {
 console, FakeNode, nodes, JSON,
 localStorage: { getItem: () => null, setItem: () => {} },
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
for (const it of KTM_TOOLBAR_ITEMS) {
 if (it.id !== 'ktmCallBtn') {
  const btn = new FakeNode('button');
  if (it.id === 'ktmMuteBtn') {
   const hiddenStateIcon = new FakeNode('svg');
   hiddenStateIcon.className = 'ktm-ico ktm-ico-on';
   hiddenStateIcon.hidden = true;
   hiddenStateIcon.setAttribute('data-toolbar-icon', it.id + ':hidden');
   btn.append(hiddenStateIcon);
  }
  const icon = new FakeNode('svg');
  icon.className = 'ktm-ico';
  icon.setAttribute('data-toolbar-icon', it.id);
  btn.append(icon);
  nodes.set(it.id, btn);
 }
}
nodes.get('ktmNotifyBtn').hidden = true;
const availabilityBefore = {};
for (const [id, btn] of nodes) availabilityBefore[id] = btn.hidden;
ktmApplyToolbarVisibility();
const availabilityAfter = {};
for (const [id, btn] of nodes) availabilityAfter[id] = btn.hidden;
const availabilityUnchanged = Object.keys(availabilityBefore).every(id => availabilityBefore[id] === availabilityAfter[id]);
const muteDataHiddenBefore = nodes.get('ktmMuteBtn').getAttribute('data-tool-hidden');
renderKtmToolbarEditList();
const list = nodes.get('ktmToolbarEditList');
const idByEnglishLabel = Object.fromEntries(KTM_TOOLBAR_ITEMS.map(it => [it.labelEn, it.id]));
const rowIds = list.children.map(row => idByEnglishLabel[row.children[3].textContent]);
const muteRow = list.children[rowIds.indexOf('ktmMuteBtn')];
const muteCheckbox = muteRow.children[0];
const muteIcon = muteRow.children[1];
muteCheckbox.checked = true;
muteCheckbox.listeners.change();
console.log(JSON.stringify({
 availabilityUnchanged,
 muteDataHiddenBefore,
 muteDataHiddenAfter: nodes.get('ktmMuteBtn').getAttribute('data-tool-hidden'),
 muteHiddenAfter: nodes.get('ktmMuteBtn').hidden,
 muteIconIsClone: muteIcon !== nodes.get('ktmMuteBtn').children[1],
 muteIconSource: muteIcon.getAttribute('data-toolbar-icon'),
 muteIconTag: muteIcon.tagName,
 notifyHiddenAfter: nodes.get('ktmNotifyBtn').hidden,
 rowIds,
 scrolls: nodes.get('ktmMuteBtn').scrolls,
 visibleMute: ktmVisibleTools.ktmMuteBtn,
}));
`, context);
'''
        harness = harness.replace('__SOURCE__', json.dumps(feature))
        result = _run_node_json(harness)
        self.assertTrue(result["availabilityUnchanged"], "ktmApplyToolbarVisibility must not mutate btn.hidden")
        self.assertNotIn("ktmNotifyBtn", result["rowIds"], "room-hidden tools must be omitted")
        self.assertNotIn("ktmCallBtn", result["rowIds"], "missing toolbar buttons must be omitted")
        self.assertIn("ktmMuteBtn", result["rowIds"], "available but user-hidden tools stay listed")
        self.assertEqual(result["muteDataHiddenBefore"], "true")
        self.assertIsNone(result["muteDataHiddenAfter"])
        self.assertFalse(result["muteHiddenAfter"])
        self.assertTrue(result["muteIconIsClone"])
        self.assertEqual(result["muteIconSource"], "ktmMuteBtn")
        self.assertEqual(result["muteIconTag"], "SVG")
        self.assertTrue(result["notifyHiddenAfter"])
        self.assertTrue(result["visibleMute"])
        self.assertEqual(
            result["scrolls"],
            [{"behavior": "smooth", "inline": "nearest", "block": "nearest"}],
        )

    def test_toolbar_scrollbar_hidden_css(self) -> None:
        css = self.hybrid_css
        self.assertIn(".ktm-head-acts{scrollbar-width:none;-ms-overflow-style:none}", css)
        self.assertIn(".ktm-head-acts::-webkit-scrollbar{display:none}", css)
        self.assertIn('.ktm-head-acts [data-tool-hidden="true"]{display:none !important}', css)
        self.assertIn('.ktm-toolbar-edit-row input[type="checkbox"]', css)

    def test_inline_chips_inside_title_row_and_members_popover(self) -> None:
        # #ktmChips lives INSIDE .ktm-title-row, after #ktmRenameForm and before
        # #ktmClose — no separate second line below the title row.
        t_start = self.html.index('<div class="ktm-title-row">')
        t_end = self.html.index('</div>\n   </div>\n   <div class="ktm-head-acts">', t_start)
        title_block = self.html[t_start:t_end]
        self.assertIn('id="ktmChips"', title_block)
        self.assertLess(title_block.index('id="ktmRenameForm"'), title_block.index('id="ktmChips"'))
        self.assertLess(title_block.index('id="ktmChips"'), title_block.index('id="ktmClose"'))
        # The separate second line is gone: #ktmChips appears exactly once in the dialog.
        dlg = re.search(r'<dialog id="messengerDialog"[\s\S]*?</dialog>', self.html)
        self.assertIsNotNone(dlg)
        assert dlg is not None
        self.assertEqual(dlg.group(0).count('id="ktmChips"'), 1)

        # Compact inline flex + zero empty line.
        self.assertIn(
            '.ktm-title-row .ktm-chips{display:inline-flex;align-items:center;gap:5px;flex-wrap:nowrap;min-width:0;margin:0;padding:0}',
            self.hybrid_css,
        )
        self.assertIn('.ktm-chips:empty{display:none}', self.hybrid_css)

        # Members popover markup.
        pop = re.search(r'<div id="ktmMembersPopover"[^>]*>', self.html)
        self.assertIsNotNone(pop)
        assert pop is not None
        self.assertIn('class="ktm-top-popover ktm-members-popover"', pop.group(0))
        self.assertIn('aria-label="대화방 참여자 목록"', pop.group(0))
        self.assertIn(" hidden", pop.group(0))
        pop_start = self.html.index('<div id="ktmMembersPopover"')
        pop_end = self.html.index('</div>\n  <div id="ktmRoomSearchBar"', pop_start)
        pop_block = self.html[pop_start:pop_end]
        self.assertIn('id="ktmMembersPopList"', pop_block)
        self.assertIn('id="ktmMembersPopClose"', pop_block)
        self.assertIn('참여자', pop_block)

        # Representative-1 rendering: only one participant button chip, +N overflow,
        # click-to-list popover wiring, and empty-chips hiding.
        self.assertIn('ktm-member-rep-btn', self.html)
        self.assertIn('renderKtmMemberChips(chips, cfg)', self.html)
        self.assertIn('aria-controls', self.html)
        self.assertIn("' + (parts.length - 1)", self.html)
        self.assertIn('toggleKtmMembersPopover()', self.html)
        self.assertIn('renderKtmMembersPopover()', self.html)
        self.assertIn("chipsEl.hidden = chipsEl.childElementCount === 0", self.html)
        # Representative button CSS.
        self.assertIn('.ktm-title-row .ktm-chips .ktm-member-rep-btn{', self.hybrid_css)

    def test_mobile_more_rooms_button_in_side_head(self) -> None:
        # CEO feedback: mobile web top strip shows only HubBot + pinned rooms; the
        # "\ub354\ubcf4\uae30" button opens the full vertical room list.
        btn = re.search(r'<button[^>]*id="ktmMobileMoreRoomsBtn"[^>]*>\s*\ub354\ubcf4\uae30\s*</button>', self.html)
        self.assertIsNotNone(btn)
        assert btn is not None
        self.assertIn('class="ktm-mobile-more-rooms-btn"', btn.group(0))
        self.assertIn('aria-expanded="false"', btn.group(0))
        self.assertIn('aria-controls="ktmRoomList"', btn.group(0))
        self.assertIn('title="\ub300\ud654\ubc29 \ubaa9\ub85d \uc804\uccb4 \uc5f4\uae30"', btn.group(0))
        head_start = self.html.index('<header class="ktm-side-head">')
        head_end = self.html.index('</header>', head_start)
        head_block = self.html[head_start:head_end]
        self.assertIn('id="ktmNewGroup"', head_block)
        self.assertLess(head_block.index('id="ktmNewGroup"'), head_block.index('id="ktmMobileMoreRoomsBtn"'))

    def test_hidden_toggle_button_in_sidebar_filters(self) -> None:
        btn = re.search(r'<button[^>]*id="ktmHiddenToggleBtn"[^>]*>\s*\uc228\uae34 \ubc29 \ubcf4\uae30\s*</button>', self.html)
        self.assertIsNotNone(btn)
        assert btn is not None
        self.assertIn('class="ktm-filter-pill ktm-hidden-toggle-btn"', btn.group(0))
        self.assertIn('aria-pressed="false"', btn.group(0))
        self.assertIn('title="\uc228\uae34 \ub300\ud654\ubc29 \ud45c\uc2dc \ucf1c\uae30/\ub044\uae30"', btn.group(0))
        filters_start = self.html.index('<div id="ktmSidebarFilters"')
        filters_end = self.html.index('</div>', filters_start)
        filters_block = self.html[filters_start:filters_end]
        self.assertIn('id="ktmHiddenToggleBtn"', filters_block)

    def test_mobile_room_pinned_marker_and_drawer_runtime(self) -> None:
        # Every rendered room row is tagged so the mobile strip can filter it.
        self.assertIn("rowWrap.dataset.mobilePinned = String(cfg.id === HUBBOT_ROOM_ID || isUserPinned);", self.html)
        # Drawer state + wiring.
        self.assertIn('let ktmMobileRoomsOpen = false;', self.html)
        self.assertIn("sidebar.classList.toggle('is-mobile-rooms-open', open)", self.html)
        self.assertIn("btn.setAttribute('aria-expanded', String(ktmMobileRoomsOpen));", self.html)
        # Selecting a room while the drawer is open collapses it back to the strip.
        self.assertIn('if (ktmMobileRoomsOpen) setKtmMobileRoomsOpen(false);', self.html)
        # "\ub354\ubcf4\uae30 (N)" label tracks the non-pinned room count.
        self.assertIn("t('\ub354\ubcf4\uae30 (' + cnt + ')', 'More (' + cnt + ')')", self.html)

    def test_show_hidden_rooms_toggle_persisted(self) -> None:
        # localStorage-backed hidden-rooms toggle, default off.
        self.assertIn("localStorage.getItem('peers_bridge.showHiddenRooms') === '1'", self.html)
        self.assertIn("localStorage.setItem('peers_bridge.showHiddenRooms', showHiddenRooms ? '1' : '0')", self.html)
        self.assertIn('btn.setAttribute(\'aria-pressed\', String(showHiddenRooms));', self.html)
        self.assertIn("t('\uc228\uae34 \ubc29 \ubcf4\uae30', 'Show hidden rooms')", self.html)
        # ON reveals hidden rooms inline (muted, with restore actions); OFF filters them.
        self.assertIn('showHiddenRooms ? 1 : 0,', self.html)
        self.assertIn(
            'const taskItems = showHiddenRooms\n'
            "  ? taskItemsAll.map(e => isTaskRoomHiddenInSidebar(e.cfg.id, e.cfg.task) ? { ...e, sidebarMuted: true } : e)\n"
            "  : taskItemsAll.filter(e => !isTaskRoomHiddenInSidebar(e.cfg.id, e.cfg.task));",
            self.html,
        )

    def test_mobile_pinned_strip_and_vertical_list_css(self) -> None:
        css = self.hybrid_css
        # Desktop: the mobile-only button never renders.
        self.assertIn('#ktmMobileMoreRoomsBtn{display:none}', css)
        # Collapsed mobile: non-pinned rooms + section chrome hidden, tools hidden.
        self.assertIn('.ktm-sidebar:not(.is-mobile-rooms-open) .ktm-room-list > [data-mobile-pinned="false"]{display:none !important}', css)
        self.assertIn('.ktm-sidebar:not(.is-mobile-rooms-open) #ktmSideTools{display:none}', css)
        for hidden_chrome in ('.ktm-room-sec', '.ktm-sidechat-branch', '.ktm-hidden-completed-task-rooms', '.ktm-archived-group-rooms'):
            with self.subTest(chrome=hidden_chrome):
                self.assertIn(f'.ktm-sidebar:not(.is-mobile-rooms-open) .ktm-room-list {hidden_chrome}', css)
        # Expanded mobile: tools back + clean vertical scrollable list, all rooms visible.
        self.assertIn('.ktm-sidebar.is-mobile-rooms-open #ktmSideTools{display:grid}', css)
        self.assertIn(
            '.ktm-sidebar.is-mobile-rooms-open .ktm-room-list{display:flex;flex-direction:column;'
            'align-items:stretch;max-height:58vh;overflow-y:auto;overflow-x:hidden;gap:4px;',
            css,
        )
        self.assertIn('.ktm-sidebar.is-mobile-rooms-open .ktm-room-list > [data-mobile-pinned="false"]{display:flex}', css)

    def test_mobile_expanded_room_list_left_aligned(self) -> None:
        css = self.hybrid_css
        # "더보기" expanded vertical list: every room item is a full-width row,
        # left-aligned (not the collapsed horizontal centered pill look).
        for sel in (
            '.ktm-sidebar.is-mobile-rooms-open .ktm-room-list > .ktm-room-item',
            '.ktm-sidebar.is-mobile-rooms-open .ktm-room-list > button',
            '.ktm-sidebar.is-mobile-rooms-open .ktm-room-list .ktm-room',
        ):
            with self.subTest(selector=sel):
                self.assertIn(sel, css)
        self.assertIn(
            '{width:100%;flex:1 1 auto;justify-content:flex-start;text-align:left;align-items:center;'
            'border-radius:12px;padding:6px 9px}',
            css,
        )
        self.assertIn('.ktm-sidebar.is-mobile-rooms-open .ktm-room-info{align-items:flex-start;text-align:left}', css)


class BoardScheduleTabUnificationTests(unittest.TestCase):
    """Schedule entry unified into the board switcher with legacy routes intact."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.css = HYBRID_CSS_PATH.read_text(encoding="utf-8")
        cls.markup = SHELL_BOARD_SCHEDULE_MARKUP_PATH.read_text(encoding="utf-8")
        cls.board_js = BOARD_ROUTING_JS_PATH.read_text(encoding="utf-8")
        cls.route_js = (ROOT / "web" / "dashboard" / "js" / "40-board-route-owner.js").read_text(encoding="utf-8")
        cls.schedule_js = SCHEDULE_SERIES_JS_PATH.read_text(encoding="utf-8")
        cls.table_css = UX_R1_R10_CSS_PATH.read_text(encoding="utf-8")
        # syncR5StaticLang() moved into 60-ux-r5-runtime.js (Stage 5 split);
        # the boardViewTimeline lang-sync contract follows that module.
        cls.ux_js = UX_R5_RUNTIME_JS_PATH.read_text(encoding="utf-8")

    def test_top_bar_duplicate_controls_hidden_without_removing_dom_contracts(self) -> None:
        for rule in (
            ".top-actions #toggleSchedule{display:none!important}",
            ".top-actions #toggleViewSettingsBtn{display:none!important}",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)
                self.assertIn(rule, self.html)
        self.assertIn('id="toggleSchedule" class="schedule-launch mob-primary"', self.markup)
        self.assertIn('id="toggleViewSettingsBtn" class="mob-secondary"', self.markup)
        self.assertIn('id="toggleInstruments"', self.markup)
        self.assertIn(".kt-react-row{display:none!important}", self.css)

    def test_board_view_switcher_is_inside_left_header_group(self) -> None:
        left_start = self.markup.index('<div class="board-head-left">')
        right_start = self.markup.index('<div class="board-head-right">', left_start)
        left_block = self.markup[left_start:right_start]
        self.assertIn('id="boardViewSwitcher"', left_block)
        self.assertLess(left_block.index('id="boardSummary"'), left_block.index('id="boardViewSwitcher"'))
        right_end = self.markup.index('</header>', right_start)
        self.assertNotIn('id="boardViewSwitcher"', self.markup[right_start:right_end])

    def test_board_switcher_third_tab_is_schedule_label_with_timeline_identity(self) -> None:
        button_line = next((line for line in self.markup.splitlines() if 'id="boardViewTimeline"' in line), '')
        self.assertIn('id="boardViewTimeline"', button_line)
        self.assertIn('data-view="timeline"', button_line)
        self.assertIn('aria-label="일정 보기"', button_line)
        self.assertIn('<span class="kub-lbl">일정</span>', button_line)
        self.assertNotIn('타임라인 보기', button_line)
        self.assertIn('aria-label="일정 보기"', self.html)
        self.assertIn("setNodeTxt('boardViewTimeline', '일정', 'Schedule');", self.ux_js)
        self.assertIn("setNodeAria('boardViewTimeline', '일정 보기', 'Schedule view');", self.ux_js)

    def test_schedule_tab_click_opens_schedule_mode_and_legacy_timeline_route_survives(self) -> None:
        handler = "if (typeof setScheduleMode === 'function') setScheduleMode(true); else setBoardViewMode('timeline');"
        self.assertIn("addEventListener('click', () => { " + handler + " });", self.board_js)
        self.assertIn("renderBoardTimeline(visible, peerById, allTasks.length);", self.board_js)
        self.assertIn("if (!['board', 'list', 'timeline'].includes(value)) return workspaceRouteInvalid('viewMode');", self.route_js)
        self.assertIn("if (['list', 'timeline'].includes(src.viewMode)) parts.push('viewMode=' + src.viewMode);", self.route_js)
        self.assertIn(handler, self.html)

    def test_schedule_space_has_matching_board_list_schedule_switcher(self) -> None:
        match = re.search(r'<div id="schedBoardViewSwitcher"[\s\S]*?</div>\s*</div>\s*<div class="schedule-date-nav"', self.markup)
        self.assertIsNotNone(match, "missing #schedBoardViewSwitcher in the schedule header")
        assert match is not None
        block = match.group(0)
        self.assertIn('class="board-view-switch kub-tabset"', block)
        positions = []
        for button_id, target, label, pressed in (
            ("schedNavBoardBtn", "board", "보드", "false"),
            ("schedNavListBtn", "list", "리스트", "false"),
            ("schedNavScheduleBtn", "schedule", "일정", "true"),
        ):
            with self.subTest(button_id=button_id):
                self.assertIn(f'id="{button_id}"', block)
                self.assertIn(f'data-sched-nav="{target}"', block)
                self.assertIn(f'aria-pressed="{pressed}"', block)
                self.assertIn(f'<span class="kub-lbl">{label}</span>', block)
                positions.append(block.index(f'id="{button_id}"'))
        self.assertEqual(positions, sorted(positions))

    def test_schedule_accent_tokens_use_brand_teal(self) -> None:
        css_start = self.html.index(":root{\n --sched-accent:")
        sched_css = self.html[css_start : self.html.index("</style>", css_start)]
        dark = _parse_root_vars(re.search(r":root\{([^}]+)\}", sched_css).group(1))
        light = _parse_root_vars(re.search(r':root\[data-theme="light"\]\{([^}]+)\}', sched_css).group(1))
        for theme, vars_map, accent, strong, text in (
            ("dark", dark, "#2dd4bf", "#14b8a6", "#062320"),
            ("light", light, "#0f766e", "#0d5f59", "#ffffff"),
        ):
            with self.subTest(theme=theme):
                self.assertEqual(vars_map["--sched-accent"], accent)
                self.assertEqual(vars_map["--sched-accent-strong"], strong)
                self.assertEqual(vars_map["--sched-accent-text"], text)
                self.assertEqual(vars_map["--sched-focus"], accent)
        self.assertNotIn("--sched-accent:#91b6ff", sched_css)
        self.assertNotIn("--sched-accent:#245fc2", sched_css)

    def test_schedule_head_left_groups_back_title_and_switcher_in_order(self) -> None:
        left_start = self.markup.index('<div class="schedule-head-left">')
        right_start = self.markup.index('<div class="schedule-date-nav"', left_start)
        left_block = self.markup[left_start:right_start]
        positions = []
        for dom_id in ("schedBackBtn", "scheduleTitle", "schedBoardViewSwitcher"):
            with self.subTest(dom_id=dom_id):
                self.assertIn(f'id="{dom_id}"', left_block)
                positions.append(left_block.index(f'id="{dom_id}"'))
        self.assertEqual(positions, sorted(positions))
        self.assertIn('id="schedBackBtn" class="sched-back-btn"', left_block)
        self.assertIn('data-kub-ico="arrow-left"', left_block)
        self.assertIn('<span class="kub-lbl">토폴로지</span>', left_block)
        self.assertIn('id="scheduleTimezoneNote"', left_block)

    def test_schedule_head_left_css_and_back_button_wiring_match_board_strip(self) -> None:
        for rule in (
            ".schedule-head{gap:10px;padding:14px 24px 10px}",
            ".schedule-topline{gap:10px}",
            ".schedule-head-left{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-right:auto}",
            ".sched-back-btn{display:inline-flex;align-items:center;justify-content:center;gap:5px}",
            ".sched-back-btn:focus-visible{outline:2px solid var(--sched-focus);outline-offset:2px}",
            ".schedule-head-left{margin-right:0}",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)
        self.assertIn("border-color:var(--sched-accent)", self.css)
        wire_fn = _extract_function(self.schedule_js, "wireScheduleDashboard")
        self.assertIn("const backBtn = $('schedBackBtn');", wire_fn)
        click_idx = wire_fn.index("backBtn.addEventListener")
        close_idx = wire_fn.index("setScheduleMode(false);", click_idx)
        board_idx = wire_fn.index("setBoardMode(false);", close_idx)
        self.assertLess(click_idx, close_idx)
        self.assertLess(close_idx, board_idx)

    def test_schedule_switcher_click_sequence_reuses_board_mode_owner(self) -> None:
        wire_fn = _extract_function(self.schedule_js, "wireScheduleDashboard")
        self.assertIn("#schedBoardViewSwitcher [data-sched-nav]", wire_fn)
        self.assertIn("navTarget !== 'board' && navTarget !== 'list'", wire_fn)
        nav_idx = wire_fn.index("#schedBoardViewSwitcher [data-sched-nav]")
        close_idx = wire_fn.index("setScheduleMode(false);", nav_idx)
        open_idx = wire_fn.index("setBoardMode(true);", close_idx)
        view_idx = wire_fn.index("setBoardViewMode(navTarget);", open_idx)
        self.assertLess(close_idx, open_idx)
        self.assertLess(open_idx, view_idx)
        self.assertIn("if (!scheduleOpen) setScheduleMode(true);", wire_fn)

    def test_agenda_card_button_hidden_by_css_without_breaking_route_or_dom_contract(self) -> None:
        self.assertIn("#schedViewAgendaBtn{display:none!important}", self.css)
        self.assertIn(".schedule-view-toggle{grid-template-columns:repeat(2,minmax(0,1fr))}", self.css)
        self.assertIn('id="schedViewAgendaBtn" class="sched-view-btn" data-sched-view="agenda" aria-pressed="false"', self.markup)
        self.assertIn("st.viewMode = 'agenda';", self.schedule_js)
        self.assertIn("schedViewAgendaBtn", self.schedule_js)

    def test_board_list_renderer_uses_one_click_status_pills_not_select_dropdown(self) -> None:
        render_fn = _extract_function(self.board_js, "renderBoardListTable")
        self.assertNotIn("document.createElement('select')", render_fn)
        self.assertNotIn("document.createElement('option')", render_fn)
        self.assertNotIn("board-list-status-sel", render_fn)
        self.assertIn("board-list-status-pills", render_fn)
        self.assertIn("bl-st-pill", render_fn)
        self.assertIn("pill.type = 'button';", render_fn)
        self.assertIn("pill.setAttribute('aria-pressed', String(isCurrent));", render_fn)
        self.assertIn("void moveTaskStatus(tk.id, st.id);", render_fn)
        self.assertIn("typeof moveTaskStatus === 'function'", render_fn)
        for short_label in ("대기", "진행", "확인 필요", "완료"):
            with self.subTest(short_label=short_label):
                self.assertIn(short_label, render_fn)
        self.assertIn("board-list-title-text", render_fn)
        self.assertIn("board-list-meta", render_fn)
        self.assertIn("typeof getTaskScheduleIndexState === 'function'", render_fn)
        self.assertIn("typeof relative === 'function'", render_fn)

    def test_board_list_hairline_css_and_semantic_pill_contract(self) -> None:
        table_rule = re.search(r"\.board-list-table\{([^}]+)\}", self.table_css)
        self.assertIsNotNone(table_rule)
        assert table_rule is not None
        table_body = table_rule.group(1)
        self.assertIn("border-collapse:collapse", table_body)
        self.assertIn("border-top:1px solid var(--border-subtle)", table_body)
        self.assertIn("border-bottom:1px solid var(--border-subtle)", table_body)
        self.assertNotIn("border:1px solid var(--border)", table_body)
        self.assertIn(".board-list-table tbody tr:hover{background:var(--kub-pop-item-hover)}", self.table_css)
        self.assertIn(".board-list-title-text{", self.table_css)
        self.assertIn(".board-list-meta{", self.table_css)
        self.assertIn("font-variant-numeric:tabular-nums", self.table_css)
        self.assertIn(".board-list-status-pills{", self.table_css)
        self.assertIn(".bl-st-pill{", self.table_css)
        self.assertNotIn(".board-list-status-sel", self.table_css)

        sched_start = self.html.index(":root{\n --sched-accent:")
        sched_css = self.html[sched_start:self.html.index("</style>", sched_start)]
        dark_match = re.search(r":root\{([^}]+)\}", sched_css)
        light_match = re.search(r':root\[data-theme="light"\]\{([^}]+)\}', sched_css)
        self.assertIsNotNone(dark_match)
        self.assertIsNotNone(light_match)
        assert dark_match is not None and light_match is not None
        theme_vars = {
            "dark": _parse_root_vars(dark_match.group(1)),
            "light": _parse_root_vars(light_match.group(1)),
        }
        for status, token in (
            ("queued", "hold"),
            ("in_progress", "pending"),
            ("review", "deferred"),
            ("done", "done"),
        ):
            selector = f'.bl-st-pill.is-active[data-status="{status}"]'
            rule = re.search(re.escape(selector) + r"\{([^}]+)\}", self.table_css)
            self.assertIsNotNone(rule, f"missing semantic active rule for {status}")
            assert rule is not None
            body = rule.group(1)
            self.assertIn(f"background:var(--sched-status-{token}-bg)", body)
            self.assertIn(f"border-color:var(--sched-status-{token}-border)", body)
            self.assertIn(f"color:var(--sched-status-{token}-ink)", body)
            for theme, vars_map in theme_vars.items():
                ratio = _contrast(
                    _parse_hex(vars_map[f"--sched-status-{token}-ink"]),
                    _parse_hex(vars_map[f"--sched-status-{token}-bg"]),
                )
                self.assertGreaterEqual(ratio, 4.5, f"{theme} {status} pill contrast {ratio:.2f}:1 < 4.5:1")

    def test_board_list_status_pills_render_and_click_in_standalone_node_harness(self) -> None:
        render_fn = _extract_function(self.board_js, "renderBoardListTable")
        prelude = _FAKE_DOM_JS + r'''
const document = new FakeDocument();
function t(ko, en) { return String(ko); }
function text(v) { return String(v == null ? '' : v); }
function el(tag, className, content) { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = text(content); return node; }
const $ = id => document.getElementById(id);
function sortBoardTasks(tasks) { return Array.isArray(tasks) ? tasks.slice() : []; }
function persistBoardListSort() {}
function writeWorkspaceRouteHash() {}
function renderBoard() {}
function renderBoardBulkBar() {}
function resetBoardFilters() {}
function peerActivity() { return { state: 'idle' }; }
function colorForEndpoint() { return '#000000'; }
function displayName(id) { return String(id || ''); }
function createKubaiIcon() { return document.createElement('span'); }
function roomConfig(id) { return { id, name: '알파 봇' }; }
const selectedTaskIds = { has() { return false; }, selectAll() {}, setSelected() {} };
const boardListSort = { key: 'updated', dir: 'desc' };
const BOARD_STATUSES = [
 { id: 'queued', ko: '대기', en: 'Queued' },
 { id: 'in_progress', ko: '진행 중', en: 'In Progress' },
 { id: 'review', ko: '확인 필요', en: 'Review' },
 { id: 'done', ko: '완료', en: 'Done' },
];
const boardAssigneeFilter = '';
const boardSearchQuery = '';
const boardHighOnly = false;
const boardUnassignedOnly = false;
const boardHideDone = false;
const boardStatusFilter = '';
const moveCalls = [];
function moveTaskStatus(taskId, status) { moveCalls.push({ id: taskId, status }); }
const table = document.addElement('boardListTable', 'table');
'''
        scenario = r'''
const tasks = [{
 id: 7,
 title: '테스트 업무',
 status: 'queued',
 priority: 'normal',
 assignees: [],
 room_id: 'direct:alpha-bot',
 created_at: '2026-01-01T00:00:00Z',
 updated_at: '2026-01-02T00:00:00Z',
}];
renderBoardListTable(tasks, new Map(), 1);
const strips = $('boardListTable').querySelectorAll('.board-list-status-pills');
const pills = $('boardListTable').querySelectorAll('.bl-st-pill');
const out = {
 selectCount: $('boardListTable').querySelectorAll('select').length,
 optionCount: $('boardListTable').querySelectorAll('option').length,
 stripCount: strips.length,
 groupRole: strips[0] ? strips[0].getAttribute('role') : null,
 pillCount: pills.length,
 labels: pills.map(x => x.textContent),
 types: pills.map(x => x.type),
 statuses: pills.map(x => x.dataset.status),
 pressed: pills.map(x => x.getAttribute('aria-pressed')),
 activeStatuses: pills.filter(x => x.classList.contains('is-active')).map(x => x.dataset.status),
 titleText: ($('boardListTable').querySelector('.board-list-title-text') || {}).textContent || '',
 metaText: ($('boardListTable').querySelector('.board-list-meta') || {}).textContent || '',
 moveCalls: [],
};
pills[1].click();
out.moveCalls = moveCalls;
console.log(JSON.stringify(out));
'''
        result = _run_node_json(prelude + "\n" + render_fn + "\n" + scenario)
        self.assertEqual(result["selectCount"], 0)
        self.assertEqual(result["optionCount"], 0)
        self.assertEqual(result["stripCount"], 1)
        self.assertEqual(result["groupRole"], "group")
        self.assertEqual(result["pillCount"], 4)
        self.assertEqual(result["labels"], ["대기", "진행", "확인 필요", "완료"])
        self.assertEqual(result["types"], ["button", "button", "button", "button"])
        self.assertEqual(result["statuses"], ["queued", "in_progress", "review", "done"])
        self.assertEqual(result["pressed"], ["true", "false", "false", "false"])
        self.assertEqual(result["activeStatuses"], ["queued"])
        self.assertEqual(result["titleText"], "테스트 업무")
        self.assertEqual(result["metaText"], "알파 봇")
        self.assertEqual(result["moveCalls"], [{"id": 7, "status": "in_progress"}])


class BoardFilterChipStabilityTests(unittest.TestCase):
    """SSE ticks must not recreate stable filter chips or drop delegated clicks."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.board_js = BOARD_ROUTING_JS_PATH.read_text(encoding="utf-8")
        cls.route_js = (ROOT / "web" / "dashboard" / "js" / "40-board-route-owner.js").read_text(encoding="utf-8")

    def test_render_sig_skip_guard_and_delegated_click_behavior(self) -> None:
        render_fn = _extract_function(self.board_js, "renderBoard")
        self.assertIn("syncBoardFilterChips(filtersEl, allTasks);", render_fn)
        click_fn = _extract_function(self.board_js, "handleBoardFilterChipClick")
        sync_fn = _extract_function(self.board_js, "syncBoardFilterChips")

        harness = r'''
class FakeTextNode {
 constructor(text) {
  this.nodeType = 3;
  this.textContent = String(text == null ? '' : text);
  this.parentNode = null;
 }
}
class FakeElement {
 constructor(tag) {
  this.nodeType = 1;
  this.tagName = String(tag || 'div').toUpperCase();
  this.children = [];
  this.parentNode = null;
  this.dataset = {};
  this.attributes = {};
  this.listeners = {};
  this.style = {};
  this.className = '';
  this.type = '';
  this.textContent = '';
  this.replaceChildrenCalls = 0;
 }
 append(...nodes) {
  for (let node of nodes) {
   if (typeof node === 'string') node = new FakeTextNode(node);
   if (!node) continue;
   node.parentNode = this;
   this.children.push(node);
  }
 }
 replaceChildren(...nodes) {
  this.replaceChildrenCalls += 1;
  for (const child of this.children) child.parentNode = null;
  this.children = [];
  this.append(...nodes);
 }
 setAttribute(name, value) { this.attributes[name] = String(value); }
 getAttribute(name) {
  return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null;
 }
 addEventListener(type, fn) {
  if (!this.listeners[type]) this.listeners[type] = [];
  this.listeners[type].push(fn);
 }
 dispatchEvent(event) {
  if (!event.target) event.target = this;
  let node = this;
  while (node) {
   event.currentTarget = node;
   const listeners = (node.listeners && node.listeners[event.type]) || [];
   for (const fn of listeners.slice()) fn.call(node, event);
   node = node.parentNode;
  }
  return true;
 }
 click() { this.dispatchEvent({ type: 'click', target: this }); }
 closest(selector) {
  let node = this;
  while (node) {
   if (node.nodeType === 1 && selector === '.board-chip' && String(node.className || '').split(/\s+/).includes('board-chip')) return node;
   node = node.parentNode;
  }
  return null;
 }
 querySelectorAll(selector) {
  const out = [];
  const walk = node => {
   for (const child of node.children) {
    if (child.nodeType !== 1) continue;
    if (selector === '.board-chip' && String(child.className || '').split(/\s+/).includes('board-chip')) out.push(child);
    walk(child);
   }
  };
  walk(this);
  return out;
 }
}
const document = {
 createElement(tag) { return new FakeElement(tag); },
 createTextNode(value) { return new FakeTextNode(value); },
};
function el(tag, className, content) {
 const node = document.createElement(tag);
 if (className) node.className = className;
 if (content != null) node.textContent = String(content);
 return node;
}
function t(ko, en) { return lang === 'en' ? en : ko; }
function botPeers() { return bots; }
function peerLabel(bot) { return String((bot && (bot.alias || bot.id)) || ''); }
function colorForEndpoint() { return '#58a6ff'; }
function writeWorkspaceRouteHash(surface) { routeCalls.push(surface); }
let lang = 'ko';
let boardHighOnly = false;
let boardUnassignedOnly = false;
let boardHideDone = false;
let boardAssigneeFilter = '';
let boardStatusFilter = '';
const routeCalls = [];
const colFilterOpens = [];
let renderCalls = 0;
function openBoardColFilterPopover(kind, btn) { colFilterOpens.push({ kind, id: btn && btn.id }); }
const tasks = [
 { id: 1, status: 'in_progress', priority: 'high', assignees: ['bot-a'] },
 { id: 2, status: 'queued', priority: 'normal', assignees: [] },
 { id: 3, status: 'done', priority: 'high', assignees: [] },
];
const bots = [
 { id: 'bot-a', alias: 'Alpha' },
 { id: 'bot-b', alias: 'Beta' },
];
const filtersEl = document.createElement('div');
function renderBoard() {
 renderCalls += 1;
 syncBoardFilterChips(filtersEl, tasks);
}
'''
        harness += click_fn + "\n" + sync_fn + r'''
function chips() { return filtersEl.querySelectorAll('.board-chip'); }
function quickChip(key) { return chips().find(btn => btn.dataset.quickFilter === key) || null; }
function botTriggerChip() { return chips().find(btn => btn.dataset.colFilter === 'assignees') || null; }
function delegatedListenerCount() { return (filtersEl.listeners.click || []).length; }
syncBoardFilterChips(filtersEl, tasks);
const firstHigh = quickChip('high');
const firstSig = filtersEl.dataset.renderSig;
const firstChildCount = filtersEl.children.length;
syncBoardFilterChips(filtersEl, tasks);
const stable = {
 sameNode: quickChip('high') === firstHigh,
 replaceCalls: filtersEl.replaceChildrenCalls,
 sigUnchanged: filtersEl.dataset.renderSig === firstSig,
 delegatedListeners: delegatedListenerCount(),
 childCount: firstChildCount,
 quickButtonListeners: Object.keys(firstHigh.listeners).length,
 hasPerBotStrip: chips().some(btn => Object.prototype.hasOwnProperty.call(btn.dataset, 'assigneeId')),
};
firstHigh.click();
const afterHigh = {
 active: boardHighOnly,
 renderCalls,
 routeCalls: routeCalls.length,
 replaceCalls: filtersEl.replaceChildrenCalls,
 delegatedListeners: delegatedListenerCount(),
};
botTriggerChip().click();
const afterBotTrigger = {
 colFilterOpens: colFilterOpens.slice(),
 delegatedListeners: delegatedListenerCount(),
};
tasks.push({ id: 4, status: 'queued', priority: 'high', assignees: ['bot-b'] });
const beforeCountUpdate = filtersEl.replaceChildrenCalls;
syncBoardFilterChips(filtersEl, tasks);
const countUpdate = {
 rebuilt: filtersEl.replaceChildrenCalls === beforeCountUpdate + 1,
 delegatedListeners: delegatedListenerCount(),
 renderSigChanged: filtersEl.dataset.renderSig !== firstSig,
};
quickChip('hide_done').click();
const afterHideDone = {
 active: boardHideDone,
 renderCalls,
 delegatedListeners: delegatedListenerCount(),
};
console.log(JSON.stringify({ stable, afterHigh, afterBotTrigger, countUpdate, afterHideDone }));
'''
        result = _run_node_json(harness)

        self.assertEqual(result["stable"]["replaceCalls"], 1)
        self.assertTrue(result["stable"]["sameNode"])
        self.assertTrue(result["stable"]["sigUnchanged"])
        self.assertEqual(result["stable"]["delegatedListeners"], 1)
        # Wave 4B (#17): High, hidden-by-CSS Unassigned anchor, Hide Done, and compact Assignees trigger (no 40-bot chip strip)
        self.assertEqual(result["stable"]["childCount"], 4)
        self.assertFalse(result["stable"]["hasPerBotStrip"])
        self.assertEqual(result["stable"]["quickButtonListeners"], 0)

        self.assertEqual(
            result["afterHigh"],
            {"active": True, "renderCalls": 1, "routeCalls": 1, "replaceCalls": 2, "delegatedListeners": 1},
        )
        self.assertEqual(
            result["afterBotTrigger"],
            {"colFilterOpens": [{"kind": "assignees", "id": "boardToolbarAssigneeFilterBtn"}], "delegatedListeners": 1},
        )
        self.assertEqual(result["countUpdate"], {"rebuilt": True, "delegatedListeners": 1, "renderSigChanged": True})
        self.assertEqual(result["afterHideDone"], {"active": True, "renderCalls": 2, "delegatedListeners": 1})


class SseActiveControlRenderDeferTests(unittest.TestCase):
    """SSE rerenders must neither close open selects nor clobber active controls."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.board_js = BOARD_ROUTING_JS_PATH.read_text(encoding="utf-8")
        cls.route_js = (ROOT / "web" / "dashboard" / "js" / "40-board-route-owner.js").read_text(encoding="utf-8")
        cls.schedule_toolbar_js = SCHEDULE_AGENDA_INSPECTOR_JS_PATH.read_text(encoding="utf-8")
        cls.schedule_view_js = SCHEDULE_SERIES_VOICE_JS_PATH.read_text(encoding="utf-8")

    def test_board_render_defers_for_active_select_and_signatures_content(self) -> None:
        for token in (
            "let boardRenderDeferred = false;",
            "function boardActiveControl()",
            "if (!['SELECT', 'INPUT', 'TEXTAREA'].includes(tag)) return null;",
            "active.closest('.task-followup-form')",
            "boardRenderDeferred = true;",
            "bindBoardRenderDeferFlush();",
            "target.addEventListener('change', flush, { once: true });",
            "target.addEventListener('focusout', flush, { once: true });",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.board_js)
        self.assertIn("let boardRenderDeferred = false;", self.html)
        self.assertIn("function computeBoardContentSig(allTasks)", self.html)

        render_fn = _extract_function(self.board_js, "renderBoard")
        sig_pos = render_fn.index("const boardContentSig = computeBoardContentSig(allTasks);")
        guard_pos = render_fn.index("if (boardActiveControl() && !boardRenderFlushInProgress && !skipBoardContentRebuild) {")
        stamp_pos = render_fn.index("if (boardSpace) boardSpace.dataset.boardContentSig = boardContentSig;")
        self.assertLess(sig_pos, guard_pos)
        self.assertLess(guard_pos, stamp_pos)
        for token in (
            "if (!skipBoardContentRebuild) renderBoardListTable(visible, peerById, allTasks.length);",
            "if (!skipBoardContentRebuild) renderBoardTimeline(visible, peerById, allTasks.length);",
            "if (!skipBoardContentRebuild) renderBoardSwimlanes(visible, allTasks.length, createBoardCard);",
            "if (skipBoardContentRebuild) continue;",
        ):
            with self.subTest(token=token):
                self.assertIn(token, render_fn)

        list_table_fn = _extract_function(self.board_js, "renderBoardListTable")
        self.assertNotIn("boardActiveControl", list_table_fn)
        self.assertNotIn("computeBoardContentSig", list_table_fn)

        task_sig_fn = _extract_function(self.board_js, "boardTaskContentSig")
        for token in (
            "boardSigText(src.id)",
            "boardSigText(src.status)",
            "boardSigText(src.priority)",
            "boardSigText(src.updated_at)",
            "boardSigText(src.title)",
            "boardSigText(src.room_id)",
            "Array.isArray(src.assignees)",
        ):
            with self.subTest(token=token):
                self.assertIn(token, task_sig_fn)
        compute_sig_fn = _extract_function(self.board_js, "computeBoardContentSig")
        for token in (
            "boardViewMode",
            "boardGroupBy",
            "boardSortBy",
            "boardDensity",
            "boardSearchQuery",
            "boardHighOnly",
            "boardUnassignedOnly",
            "boardHideDone",
            "boardStatusFilter",
            "boardAssigneeFilter",
            "selectedTaskIds.size",
            "selectedTaskIds.ids()",
            "expandedTaskLogs",
            "openFollowupTaskId",
            "typeof lang !== 'undefined' ? lang : ''",
            "botPeers",
            "boardSigText(bot && bot.id)",
            "online(bot)",
            "peerLabel(bot)",
        ):
            with self.subTest(token=token):
                self.assertIn(token, compute_sig_fn)

        helpers = "\n".join(
            _extract_function(self.board_js, name)
            for name in (
                "boardTasks",
                "boardActiveControl",
                "clearBoardRenderDeferBinding",
                "bindBoardRenderDeferFlush",
                "boardSigText",
                "boardTaskContentSig",
                "computeBoardContentSig",
                "renderBoard",
            )
        )
        js_body = r'''
var displayed = {tasks:[{id:1,status:'queued',priority:'high',updated_at:'2026-12-18T00:00:00Z',title:'Task',assignees:['bot-a'],room_id:'room'}]};
var boardViewMode = 'list';
var boardGroupBy = 'status';
var boardListSort = {key:'updated',dir:'desc'};
var boardDensity = 'comfortable';
var boardSearchQuery = '';
var boardHighOnly = false;
var boardUnassignedOnly = false;
var boardHideDone = false;
var boardStatusFilter = '';
var boardAssigneeFilter = '';
var boardMobileStatus = 'review';
var boardMobilePicked = false;
var boardMultiFilterCriteria = {status:'all'};
var collapsedSwimlanes = new Set();
var selectedTaskIds = {_ids:[], size:0, prune() {}, ids() { return this._ids; }};
var expandedTaskLogs = new Set();
var openFollowupTaskId = null;
var lang = 'ko';
var boardRenderDeferred = false;
var boardRenderDeferTarget = null;
var boardRenderDeferHandler = null;
var boardRenderFlushInProgress = false;
function botPeers() { return [{id:'bot-a', alias:'Bot A', online:true}]; }
function online() { return true; }
function peerLabel(bot) { return bot.alias || bot.id; }
class FakeBoardSpace {
 constructor() { this.tagName = 'DIV'; this.dataset = {}; this.listeners = {}; }
 contains(node) { return node === activeSelect || node === followupInput; }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter(x => x !== fn); }
 dispatch(type) { for (const fn of [...(this.listeners[type] || [])]) fn({type}); }
}
const activeSelect = {tagName:'SELECT', closest() { return null; }, matches() { return false; }, value:''};
const followupInput = {tagName:'INPUT', closest(sel) { return sel === '.task-followup-form' ? {} : null; }, matches(sel) { return sel === '.task-followup-form input'; }, value:''};
const boardSpace = new FakeBoardSpace();
function $(id) { return id === 'boardSpace' ? boardSpace : null; }
var document = {activeElement: activeSelect};
''' + helpers + r'''
renderBoard();
const deferredAfterActiveSelect = boardRenderDeferred;
const changeListeners = (boardSpace.listeners.change || []).length;
const focusoutListeners = (boardSpace.listeners.focusout || []).length;
const originalSig = computeBoardContentSig(displayed.tasks);
const unchangedSig = computeBoardContentSig(displayed.tasks);
displayed.tasks[0].status = 'in_progress';
const changedTaskSig = computeBoardContentSig(displayed.tasks);
displayed.tasks[0].status = 'queued';
boardSearchQuery = 'alpha';
const changedFilterSig = computeBoardContentSig(displayed.tasks);
boardSearchQuery = '';
let flushCalls = 0;
renderBoard = function() { flushCalls += 1; };
boardSpace.dispatch('change');
const boardControlIsSelect = boardActiveControl() === activeSelect;
document.activeElement = followupInput;
const followupIgnored = boardActiveControl() === null;
document.activeElement = null;
const nullActiveSafe = boardActiveControl() === null;
console.log(JSON.stringify({
 deferredAfterActiveSelect,
 changeListeners,
 focusoutListeners,
 originalSig,
 unchangedSig,
 changedTaskSig,
 changedFilterSig,
 flushCalls,
 boardControlIsSelect,
 followupIgnored,
 nullActiveSafe,
 deferredAfterFlush: boardRenderDeferred,
 changeListenersAfterFlush: (boardSpace.listeners.change || []).length,
}));
'''
        result = _run_node_json(js_body)
        self.assertTrue(result["deferredAfterActiveSelect"])
        self.assertEqual(result["changeListeners"], 1)
        self.assertEqual(result["focusoutListeners"], 1)
        self.assertEqual(result["unchangedSig"], result["originalSig"])
        self.assertNotEqual(result["changedTaskSig"], result["originalSig"])
        self.assertNotEqual(result["changedFilterSig"], result["originalSig"])
        self.assertEqual(result["flushCalls"], 1)
        self.assertTrue(result["boardControlIsSelect"])
        self.assertTrue(result["followupIgnored"])
        self.assertTrue(result["nullActiveSafe"])
        self.assertFalse(result["deferredAfterFlush"])
        self.assertEqual(result["changeListenersAfterFlush"], 0)

    def test_board_search_and_quick_add_inputs_skip_deferral(self) -> None:
        active_control_fn = _extract_function(self.board_js, "boardActiveControl")
        js_body = r'''
const activeSelect = {tagName:'SELECT', id:'taskStatusSelect', closest() { return null; }};
const genericInput = {tagName:'INPUT', id:'taskTitleInput', closest() { return null; }};
const genericTextarea = {tagName:'TEXTAREA', id:'taskDescriptionInput', closest() { return null; }};
const followupInput = {tagName:'INPUT', id:'followupInput', closest(sel) { return sel === '.task-followup-form' ? {} : null; }};
const searchInput = {tagName:'INPUT', id:'boardSearch', closest() { return null; }};
const quickAddInput = {tagName:'INPUT', id:'boardQuickAddInput', closest() { return null; }};
const outsideInput = {tagName:'INPUT', id:'outsideInput', closest() { return null; }};
const contained = [activeSelect, genericInput, genericTextarea, followupInput, searchInput, quickAddInput];
const boardSpace = {contains(node) { return contained.includes(node); }};
function $(id) { return id === 'boardSpace' ? boardSpace : null; }
var document = {activeElement: null};
''' + active_control_fn + r'''
function controlFor(el) {
 document.activeElement = el;
 return boardActiveControl();
}
console.log(JSON.stringify({
 selectDeferred: controlFor(activeSelect) === activeSelect,
 inputDeferred: controlFor(genericInput) === genericInput,
 textareaDeferred: controlFor(genericTextarea) === genericTextarea,
 followupIgnored: controlFor(followupInput) === null,
 searchIgnored: controlFor(searchInput) === null,
 quickAddIgnored: controlFor(quickAddInput) === null,
 outsideIgnored: controlFor(outsideInput) === null,
}));
'''
        result = _run_node_json(js_body)
        self.assertTrue(result["selectDeferred"])
        self.assertTrue(result["inputDeferred"])
        self.assertTrue(result["textareaDeferred"])
        self.assertTrue(result["followupIgnored"])
        self.assertTrue(result["searchIgnored"])
        self.assertTrue(result["quickAddIgnored"])
        self.assertTrue(result["outsideIgnored"])

    def test_schedule_toolbar_selects_use_opt_sig_and_active_select_guard(self) -> None:
        for token in (
            "function scheduleToolbarOptionSig(rows)",
            "function bindScheduleToolbarOptionFlush(sel)",
            "function syncScheduleToolbarSelectOptions(sel, rows, selectedValue)",
            "document.activeElement === sel",
            "sel.dataset.optSig !== optSig",
            "sel.addEventListener('change', flush, { once: true });",
            "sel.addEventListener('blur', flush, { once: true });",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.schedule_toolbar_js)
        self.assertIn("function syncScheduleToolbarSelectOptions(sel, rows, selectedValue)", self.html)

        sync_fn = _extract_function(self.schedule_toolbar_js, "syncScheduleToolbarSelectOptions")
        sig_pos = sync_fn.index("const optSig = scheduleToolbarOptionSig(rows);")
        active_pos = sync_fn.index("if (document.activeElement === sel")
        replace_pos = sync_fn.index("sel.replaceChildren();")
        self.assertLess(sig_pos, active_pos)
        self.assertLess(active_pos, replace_pos)
        self.assertIn("if (sel.dataset.optSig !== optSig) {", sync_fn)
        self.assertIn("sel.value = selectedValue;", sync_fn)

        update_fn = _extract_function(self.schedule_toolbar_js, "updateScheduleToolbarUi")
        self.assertIn("syncScheduleToolbarSelectOptions(botSel, botRows, st.botFilter || '');", update_fn)
        self.assertIn("syncScheduleToolbarSelectOptions(themeSel, themeRows, st.themeFilter);", update_fn)
        self.assertNotIn("botSel.replaceChildren();", update_fn)
        self.assertNotIn("themeSel.replaceChildren();", update_fn)

        helpers = "\n".join(
            _extract_function(self.schedule_toolbar_js, name)
            for name in (
                "scheduleToolbarOptionSig",
                "bindScheduleToolbarOptionFlush",
                "syncScheduleToolbarSelectOptions",
            )
        )
        js_body = r'''
var scheduleToolbarOptFlushInProgress = false;
class FakeSelect {
 constructor() { this.tagName = 'SELECT'; this.dataset = {}; this.children = []; this.listeners = {}; this.replaceCount = 0; this.value = ''; }
 replaceChildren() { this.replaceCount += 1; this.children = []; }
 appendChild(node) { this.children.push(node); }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter(x => x !== fn); }
 dispatch(type) { for (const fn of [...(this.listeners[type] || [])]) fn({type}); }
}
const sel = new FakeSelect();
const rowsA = [['','All bots'],['bot-a','Bot A']];
const rowsB = [['','All bots'],['bot-b','Bot B']];
var document = {
 activeElement: null,
 createElement() { return {value:'', textContent:''}; },
};
function updateScheduleToolbarUi() {
 syncScheduleToolbarSelectOptions(sel, rowsB, '');
}
''' + helpers + r'''
syncScheduleToolbarSelectOptions(sel, rowsA, '');
const initialReplaceCount = sel.replaceCount;
const initialLabels = sel.children.map(x => x.textContent);
syncScheduleToolbarSelectOptions(sel, rowsA, '');
const unchangedReplaceCount = sel.replaceCount;
document.activeElement = sel;
syncScheduleToolbarSelectOptions(sel, rowsB, '');
const activeReplaceCount = sel.replaceCount;
const activeLabels = sel.children.map(x => x.textContent);
const changeListeners = (sel.listeners.change || []).length;
const blurListeners = (sel.listeners.blur || []).length;
sel.dataset.optFlushBound = '1';
sel.dispatch('change');
console.log(JSON.stringify({
 initialReplaceCount,
 initialLabels,
 unchangedReplaceCount,
 activeReplaceCount,
 activeLabels,
 changeListeners,
 blurListeners,
 flushedReplaceCount: sel.replaceCount,
 flushedLabels: sel.children.map(x => x.textContent),
 flushedValue: sel.value,
 changeListenersAfterFlush: (sel.listeners.change || []).length,
}));
'''
        result = _run_node_json(js_body)
        self.assertEqual(result["initialReplaceCount"], 1)
        self.assertEqual(result["initialLabels"], ["All bots", "Bot A"])
        self.assertEqual(result["unchangedReplaceCount"], 1)
        self.assertEqual(result["activeReplaceCount"], 1)
        self.assertEqual(result["activeLabels"], ["All bots", "Bot A"])
        self.assertEqual(result["changeListeners"], 1)
        self.assertEqual(result["blurListeners"], 1)
        self.assertEqual(result["flushedReplaceCount"], 2)
        self.assertEqual(result["flushedLabels"], ["All bots", "Bot B"])
        self.assertEqual(result["flushedValue"], "")
        self.assertEqual(result["changeListenersAfterFlush"], 0)

    def test_schedule_view_defers_while_select_inside_schedule_space_is_active(self) -> None:
        render_fn = _extract_function(self.schedule_view_js, "renderScheduleView")
        gesture_pos = render_fn.index("if (typeof schedulePointerGesture !== 'undefined' && schedulePointerGesture) {")
        select_pos = render_fn.index("if (scheduleActiveSelect && !scheduleSelectDeferState.flushing) {")
        update_pos = render_fn.index("updateScheduleToolbarUi();")
        self.assertLess(gesture_pos, select_pos)
        self.assertLess(select_pos, update_pos)
        for token in (
            "String(activeScheduleEl.tagName || '').toUpperCase() === 'SELECT'",
            "scheduleSpaceEl.contains(activeScheduleEl)",
            "globalThis.__scheduleSelectRenderDefer",
            "scheduleRenderDeferred = true;",
            "deferTarget.addEventListener('change', flushScheduleSelectDefer, { once: true });",
            "deferTarget.addEventListener('focusout', flushScheduleSelectDefer, { once: true });",
            "if (scheduleOpen) renderScheduleView();",
        ):
            with self.subTest(token=token):
                self.assertIn(token, render_fn)
        self.assertIn("globalThis.__scheduleSelectRenderDefer", self.html)

        js_body = r'''
var schedulePointerGesture = null;
var scheduleRenderDeferred = false;
var scheduleOpen = true;
class FakeScheduleSpace {
 constructor() { this.listeners = {}; }
 contains(node) { return node === activeSelect; }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter(x => x !== fn); }
 dispatch(type) { for (const fn of [...(this.listeners[type] || [])]) fn({type}); }
}
const activeSelect = {tagName:'SELECT'};
const scheduleSpace = new FakeScheduleSpace();
function $(id) { return id === 'scheduleSpace' ? scheduleSpace : null; }
var document = {activeElement: activeSelect};
''' + _extract_function(self.schedule_view_js, "renderScheduleView") + r'''
renderScheduleView();
const deferredAfterActiveSelect = scheduleRenderDeferred;
const changeListeners = (scheduleSpace.listeners.change || []).length;
const focusoutListeners = (scheduleSpace.listeners.focusout || []).length;
let flushCalls = 0;
renderScheduleView = function() { flushCalls += 1; };
scheduleSpace.dispatch('change');
console.log(JSON.stringify({
 deferredAfterActiveSelect,
 changeListeners,
 focusoutListeners,
 flushCalls,
 deferredAfterFlush: scheduleRenderDeferred,
 changeListenersAfterFlush: (scheduleSpace.listeners.change || []).length,
 focusoutListenersAfterFlush: (scheduleSpace.listeners.focusout || []).length,
 centralFlushCleared: !(globalThis.__scheduleSelectRenderDefer && globalThis.__scheduleSelectRenderDefer.flushing),
}));
'''
        result = _run_node_json(js_body)
        self.assertTrue(result["deferredAfterActiveSelect"])
        self.assertEqual(result["changeListeners"], 1)
        self.assertEqual(result["focusoutListeners"], 1)
        self.assertEqual(result["flushCalls"], 1)
        self.assertFalse(result["deferredAfterFlush"])
        self.assertEqual(result["changeListenersAfterFlush"], 0)
        self.assertEqual(result["focusoutListenersAfterFlush"], 0)
        self.assertTrue(result["centralFlushCleared"])


class ComposerTargetBarPopoverTests(unittest.TestCase):
    """Inline quick-input tools in the composer target bar and the DOM-safe
    representative-1 recipient + overflow popover contract."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.markup = CHAT_DRAWERS_MARKUP_PATH.read_text(encoding="utf-8")
        cls.css = HYBRID_CSS_PATH.read_text(encoding="utf-8")
        cls.js37 = MESSENGER_COMPOSER_JS_PATH.read_text(encoding="utf-8")
        cls.helpers_js = I18N_HELPERS_JS_PATH.read_text(encoding="utf-8")

    def test_compose_util_strip_inside_target_bar_not_input_row(self) -> None:
        target_start = self.markup.index('<div class="ktm-target-bar">')
        target_end = self.markup.index('   </div>\n   <div id="ktmFileBar"', target_start)
        target_block = self.markup[target_start:target_end]
        self.assertIn('id="ktmTargetSummary"', target_block)
        self.assertIn('class="ktm-compose-util-strip"', target_block)
        self.assertLess(target_block.index('id="ktmTargetSummary"'), target_block.index('class="ktm-compose-util-strip"'))
        self.assertLess(target_block.index('class="ktm-compose-util-strip"'), target_block.index('id="ktmSenderTag"'))
        for button_id in ("ktmFmtToggleBtn", "ktmComposerToolsBtn", "ktmComposerSlashQuickBtn", "ktmVoiceBtn"):
            with self.subTest(button_id=button_id):
                self.assertIn(f'id="{button_id}"', target_block)

        input_start = self.markup.index('<div class="ktm-input-row">')
        input_end = self.markup.index('\n  </form>', input_start)
        input_block = self.markup[input_start:input_end]
        self.assertNotIn('class="ktm-compose-util-strip"', input_block)
        self.assertIn('class="ktm-compose-box"', input_block)

        # The built page carries the same single-row structure (no stale bundle).
        built_target_start = self.html.index('<div class="ktm-target-bar">')
        built_target_end = self.html.index('   </div>\n   <div id="ktmFileBar"', built_target_start)
        built_target_block = self.html[built_target_start:built_target_end]
        self.assertIn('class="ktm-compose-util-strip"', built_target_block)

    def test_target_popover_exists_once_and_markup_ids_unique(self) -> None:
        self.assertEqual(self.markup.count('id="ktmTargetPopover"'), 1)
        self.assertEqual(self.html.count('id="ktmTargetPopover"'), 1)
        pop = re.search(r'<div id="ktmTargetPopover"[^>]*>', self.markup)
        self.assertIsNotNone(pop)
        assert pop is not None
        for attr in (
            'class="ktm-target-popover"',
            'role="dialog"',
            'aria-label="받는 대상 전체 목록"',
        ):
            self.assertIn(attr, pop.group(0))
        self.assertRegex(pop.group(0), r"\shidden(?:\s|>)")

        ids = re.findall(r'\bid="([^"]+)"', self.markup)
        duplicates = sorted({dom_id for dom_id in ids if ids.count(dom_id) > 1})
        self.assertEqual([], duplicates, "20-dialogs-chat-drawers.html must not contain duplicate ids")

    def test_target_bar_inline_tools_and_popover_css_appended_after_concept_a(self) -> None:
        concept_a_end = self.css.index('.bot-av--concept-a .bot-av-inner{padding:0}')
        target_css = self.css.index('/* --- Composer target bar: inline quick-input tools + representative recipient popover --- */')
        self.assertLess(concept_a_end, target_css)
        self.assertIn(
            '.ktm-target-bar{position:relative;display:flex;align-items:center;gap:8px;flex-wrap:nowrap}',
            self.css,
        )
        self.assertIn(
            '.ktm-target-bar .ktm-compose-util-strip{display:inline-flex;align-items:center;gap:3px;min-height:0;margin:0;padding:0;flex:0 0 auto}',
            self.css,
        )
        self.assertIn('.ktm-target-bar #ktmSenderTag{margin-left:auto;', self.css)
        self.assertIn('.ktm-target-more-btn{', self.css)
        self.assertIn(
            '.ktm-target-popover{position:absolute;bottom:calc(100% + 6px);left:0;z-index:40;',
            self.css,
        )
        self.assertIn('max-height:min(260px,52vh);overflow-y:auto;', self.css)
        self.assertIn('.ktm-target-popover[hidden]{display:none!important}', self.css)
        self.assertIn(
            '@media (max-width:760px){\n'
            ' .ktm-target-bar{display:flex;gap:6px}\n'
            ' .ktm-target-bar #ktmSenderTag{display:none}\n'
            ' .ktm-target-bar #ktmTargetSummary{max-width:46%}\n'
            '}',
            self.css,
        )
        self.assertNotIn('@media (max-width:760px){\n .ktm-target-bar{display:none}\n}', self.css)
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        self.assertLess(
            template.index('<!-- @include styles/00-tokens-base.css -->'),
            template.index('<!-- @include styles/36-hybrid-bot-ui.css -->'),
        )

    def test_composer_renders_representative_recipient_and_more_button_dom_safe(self) -> None:
        self.assertIn("else if (targetNames.length === 1) targetBar.append(el('strong','',targetNames[0]));", self.js37)
        self.assertIn("const moreBtn = el('button','ktm-target-more-btn','+' + overflowCount);", self.js37)
        self.assertIn("moreBtn.setAttribute('aria-expanded','false');", self.js37)
        self.assertIn("moreBtn.setAttribute('aria-controls','ktmTargetPopover');", self.js37)
        self.assertIn("targetBar.append(moreBtn);", self.js37)
        self.assertNotIn("targetNames.length + '명 동시 지시'", self.js37)

        start = self.js37.index('let ktmTargetPopoverTargetIds')
        end = self.js37.index('// --- Group Opinion Summary', start)
        block = self.js37[start:end]
        for bad in FORBIDDEN_TOKENS:
            with self.subTest(forbidden=bad):
                self.assertNotIn(bad, block)
        self.assertIn('pop.replaceChildren();', block)
        self.assertIn("el('span','ktm-target-name',displayName(targetId))", block)
        self.assertIn("el('span','ktm-target-status',info.label)", block)
        # el() itself is the shared document.createElement + textContent writer.
        self.assertIn('function el(tag, className, content) { const node = document.createElement(tag);', self.helpers_js)
        self.assertIn('node.textContent = text(content);', self.helpers_js)

    def test_composer_target_popover_toggle_status_and_dismissal(self) -> None:
        self.assertIn('function renderKtmTargetPopover(targetIds)', self.js37)
        self.assertIn('function toggleKtmTargetPopover()', self.js37)
        self.assertIn('renderKtmTargetPopover(ktmTargetPopoverTargetIds);', self.js37)
        self.assertIn('pop.hidden = false;', self.js37)
        self.assertIn("btn.setAttribute('aria-expanded', 'true');", self.js37)
        self.assertIn('if (ktmTargetPopoverTargetIds.length <= 1)', self.js37)
        self.assertIn("row.setAttribute('role','listitem');", self.js37)
        self.assertIn("dot.setAttribute('aria-hidden','true');", self.js37)
        self.assertIn("document.addEventListener('click'", self.js37)
        self.assertIn('pop.contains(target)', self.js37)
        self.assertIn("document.addEventListener('keydown'", self.js37)
        self.assertIn("event.key !== 'Escape'", self.js37)
        self.assertIn('closeKtmTargetPopover(true);', self.js37)
        self.assertIn('closeKtmTargetPopover(false);', self.js37)


class RoomListScrollPreservationTests(unittest.TestCase):
    """Gate 1 (CEO feedback): #ktmRoomList scroll must survive periodic refreshes,
    and re-renders must defer while the user is actively scrolling/touching."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.js32 = _read_room_controls_bundle()
        cls.js30 = (ROOT / "web" / "dashboard" / "js" / "30-messenger-core.js").read_text(encoding="utf-8")
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def _sidebar_body(self) -> str:
        start = self.js32.index("function renderMessengerSidebar(")
        end = self.js32.index("\nfunction ", start + 10)
        return self.js32[start:end]

    def test_interaction_tracking_state_and_passive_listeners(self) -> None:
        # Grace-window state, deferred flag and single debounced flush timer.
        for token in (
            "let ktmRoomListInteractingUntil = 0;",
            "let ktmRoomListDeferredRender = false;",
            "let ktmRoomListDeferredTimer = null;",
            "function markKtmRoomListInteracting()",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.js32)
        # All five interaction signals attach once, passively, on #ktmRoomList.
        for ev in ("scroll", "touchstart", "touchmove", "pointerdown", "wheel"):
            with self.subTest(event=ev):
                self.assertIn(f"'{ev}'", self.js32)
        self.assertIn("addEventListener(type, markKtmRoomListInteracting, { passive: true });", self.js32)
        self.assertIn("roomListEl.dataset.scrollGuard", self.js32)
        # The debounced flush re-renders once interaction settles.
        self.assertIn("renderMessengerSidebar({ force: true });", self.js32)

    def test_active_scroll_defers_non_forced_room_list_render(self) -> None:
        body = self._sidebar_body()
        # Non-forced renders during the grace window return early, without
        # touching #ktmRoomList DOM (chat transcript refresh keeps running).
        self.assertIn("if (!(opts && opts.force) && Date.now() < ktmRoomListInteractingUntil)", body)
        self.assertIn("ktmRoomListDeferredRender = true;", body)
        # The early return happens before any replaceChildren on the list.
        guard = body.index("Date.now() < ktmRoomListInteractingUntil")
        replace = body.index("list.replaceChildren();")
        self.assertLess(guard, replace)

    def test_scroll_position_preserved_across_rebuild(self) -> None:
        body = self._sidebar_body()
        # scrollTop/scrollLeft captured BEFORE replaceChildren...
        capture = body.index("const prevScrollTop = list.scrollTop, prevScrollLeft = list.scrollLeft;")
        replace = body.index("list.replaceChildren();")
        self.assertLess(capture, replace)
        # ...and restored immediately after the rebuild, plus once more next frame
        # while the user is not scrolling.
        restore = body.index("list.scrollTop = prevScrollTop;", replace)
        self.assertLess(replace, restore)
        self.assertIn("list.scrollLeft = prevScrollLeft;", body)
        self.assertIn("requestAnimationFrame(() => {", body)
        self.assertIn("if (Date.now() >= ktmRoomListInteractingUntil) {", body)

    def test_explicit_user_actions_force_render(self) -> None:
        # Room selection drives a forced sidebar render (and main render stays intact).
        self.assertIn("renderMessengerRooms({ force: true });", self.js30)
        self.assertIn("renderMessengerMain(true);", self.js30)
        # Sidebar filter clicks / search input pass force through the wrapper.
        self.assertIn("function renderMessengerRooms(opts)", self.js32)
        # Built dashboard.html carries the guard too (no stale bundle).
        self.assertIn("markKtmRoomListInteracting", self.html)
        self.assertIn("let ktmRoomListInteractingUntil = 0;", self.html)


class MarkReadOnLeaveTests(unittest.TestCase):
    """Unread state survives room open/render and is acknowledged only when leaving."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.js30 = MESSENGER_CORE_JS_PATH.read_text(encoding="utf-8")
        cls.js32 = _read_room_controls_bundle()
        cls.js37 = MESSENGER_COMPOSER_JS_PATH.read_text(encoding="utf-8")
        cls.js17 = INSPECTOR_SNIPPETS_JS_PATH.read_text(encoding="utf-8")

    def test_render_open_does_not_mark_incoming_read(self) -> None:
        render_fn = _extract_function(self.js32, "renderMessengerMain")
        self.assertIn("computeFirstUnreadMessageId(", render_fn)
        self.assertNotIn("markIncomingRead(raw)", render_fn)
        self.assertNotIn("markActiveRoomReadOnLeave(", render_fn)

    def test_shared_core_helper_marks_room_read_and_supports_keepalive(self) -> None:
        helper = _extract_function(self.js30, "markActiveRoomReadOnLeave")
        self.assertIn("if (!roomId) return;", helper)
        self.assertIn("const cfg = roomConfig(roomId);", helper)
        self.assertIn("roomRawMessages(cfg, buildRoomIndex(messengerMessagePool()))", helper)
        self.assertIn("markIncomingRead(raw, opts)", helper)
        self.assertIn("clearRoomUnreadDivider(roomId);", helper)
        self.assertIn("updateUnreadBadge();", helper)
        self.assertIn("renderMessengerRooms({ force: true });", helper)
        self.assertIn("renderMessengerSidebar({ force: true });", helper)

        mark_fn = _extract_function(self.js30, "markIncomingRead")
        self.assertIn("async function markIncomingRead(messages, opts = {})", mark_fn)
        self.assertIn("const req = {method:'POST',body:JSON.stringify({ids})};", mark_fn)
        self.assertIn("if (opts && opts.keepalive === true) req.keepalive = true;", mark_fn)
        self.assertIn("api('/api/messages/read',req)", mark_fn)

    def test_room_switch_paths_mark_previous_room_before_switching(self) -> None:
        open_fn = _extract_function(self.js32, "openMessengerRoom")
        self.assertIn(
            "if (dlg.open && activeRoomId && nextRoom && activeRoomId !== nextRoom && activeRoomId !== 'all')",
            open_fn,
        )
        self.assertLess(
            open_fn.index("markActiveRoomReadOnLeave(activeRoomId)"),
            open_fn.index("if (nextRoom) activeRoomId = nextRoom;"),
        )

        select_fn = _extract_function(self.js30, "selectMessengerRoom")
        self.assertIn("const dlg = $('messengerDialog');", select_fn)
        self.assertIn(
            "if (dlg && dlg.open && activeRoomId && activeRoomId !== nextRoomId && activeRoomId !== 'all')",
            select_fn,
        )
        self.assertLess(
            select_fn.index("markActiveRoomReadOnLeave(activeRoomId)"),
            select_fn.index("activeRoomId = nextRoomId;"),
        )

    def test_modal_close_marks_active_room_read(self) -> None:
        close_start = self.js32.index("$('messengerDialog').addEventListener('close'")
        close_end = self.js32.index("\n// --- Mobile Web Room List", close_start)
        close_block = self.js32[close_start:close_end]
        self.assertIn("markActiveRoomReadOnLeave(activeRoomId);", close_block)

    def test_composer_send_marks_active_room_read(self) -> None:
        submit_start = self.js37.index("$('ktmForm').addEventListener('submit'")
        submit_end = self.js37.index("\nfunction refreshTopologyActivityInPlace", submit_start)
        submit_block = self.js37[submit_start:submit_end]
        self.assertIn("markActiveRoomReadOnLeave(cfg.id);", submit_block)
        self.assertLess(
            submit_block.index("markActiveRoomReadOnLeave(cfg.id);"),
            submit_block.index("void dispatchOptimisticMessage(entry);"),
        )

    def test_pagehide_marks_open_room_read_with_keepalive(self) -> None:
        pagehide_start = self.js17.index("window.addEventListener('pagehide'")
        pagehide_end = self.js17.index("window.addEventListener('pageshow'", pagehide_start)
        pagehide_block = self.js17[pagehide_start:pagehide_end]
        self.assertIn("const ktmDialog = $('messengerDialog');", pagehide_block)
        self.assertIn("if (ktmDialog && ktmDialog.open && activeRoomId)", pagehide_block)
        self.assertIn("markActiveRoomReadOnLeave(activeRoomId, { keepalive: true });", pagehide_block)

    def test_edited_web_modules_stay_below_line_cap_and_newline_terminated(self) -> None:
        for path in (
            MESSENGER_CORE_JS_PATH,
            MESSENGER_ROOM_CONTROLS_JS_PATH,
            MESSENGER_COMPOSER_JS_PATH,
            INSPECTOR_SNIPPETS_JS_PATH,
        ):
            with self.subTest(module=path.name):
                data = path.read_bytes()
                self.assertTrue(data.endswith(b"\n"))
                self.assertLess(len(data.decode("utf-8").splitlines()), 2500)


class TtsSpeakIconAndReactionRowTests(unittest.TestCase):
    """Gate 1 (CEO Samsung Browser feedback): sleek SVG voice-play button and
    hidden default quick-reaction emoji row."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.hybrid_css = _extract_hybrid_css(cls.html)
        cls.js32 = _read_room_controls_bundle()
        cls.js50 = (ROOT / "web" / "dashboard" / "js" / "50-pwa-voice-livekit.js").read_text(encoding="utf-8")

    def _helper_body(self) -> str:
        start = self.js32.index("function setSpeakBtnIcon(btn, mode)")
        end = self.js32.index("\nfunction ", start + 10)
        return self.js32[start:end]

    def test_set_speak_btn_icon_dom_safe_svg_helper(self) -> None:
        # One shared helper, defined in 32 and consumed by 50's applyTtsBtnState.
        self.assertIn("function setSpeakBtnIcon(btn, mode)", self.js32)
        self.assertIn("setSpeakBtnIcon(btn, isLoading ? 'loading' : (isPlaying ? 'playing' : 'idle'));", self.js50)
        # Built exclusively through the createElementNS-based svg() builder.
        body = self._helper_body()
        self.assertIn("svg('svg', { class: 'kt-tts-ico', viewBox: '0 0 16 16'", body)
        self.assertIn("btn.replaceChildren(root);", body)
        # The three line-art modes: idle speaker + wave, loading dots, stop square.
        self.assertIn("mode === 'loading'", body)
        self.assertIn("mode === 'playing'", body)
        self.assertIn("['path', { d: 'M2.2 6.1v3.8h2.1l3.4 2.9V3.2L4.3 6.1H2.2z' }]", body)
        # Zero HTML-string sinks inside the helper.
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            with self.subTest(forbidden=bad):
                self.assertNotIn(bad, body)
        # svg() itself is the createElementNS SVG namespace builder.
        self.assertIn("const NS = 'http://www.w3.org/2000/svg';", self.html)
        self.assertIn("const node = document.createElementNS(NS, tag);", self.html)

    def test_speak_buttons_drop_emoji_text_keep_aria(self) -> None:
        # The clunky 🔊/⏳/⏹ emoji text is gone from every TTS button surface.
        self.assertNotIn("'kt-tts-quick kt-speak-btn','🔊'", self.html)
        self.assertNotIn("'kt-act-btn kt-speak-btn','🔊'", self.html)
        self.assertNotIn("btn.textContent = isLoading ? '⏳' : (isPlaying ? '⏹' : '🔊')", self.html)
        # aria-label / title keep flowing from applyTtsBtnState.
        self.assertIn("btn.title = isPlaying", self.js50)
        self.assertIn("btn.setAttribute('aria-label', btn.title);", self.js50)

    def test_tts_button_sleek_translucent_circle_css(self) -> None:
        css = self.hybrid_css
        # 28×28 translucent circle, clean 1px border, crisp currentColor icon.
        self.assertIn(
            ".kt-tts-quick,.kt-act-btn.kt-speak-btn{display:inline-flex;align-items:center;"
            "justify-content:center;width:28px;height:28px",
            css,
        )
        self.assertIn("border-radius:999px;border:1px solid var(--border)", css)
        self.assertIn("color:var(--soft)", css)
        self.assertIn(".kt-tts-quick .kt-tts-ico,.kt-act-btn.kt-speak-btn .kt-tts-ico{width:15px;height:15px", css)
        # Teal-mint tint while playing/loading.
        self.assertIn(".kt-tts-quick.tts-playing,.kt-act-btn.kt-speak-btn.tts-playing", css)
        self.assertIn("color:var(--teal)", css)
        # Hover is wrapped in @media (hover: hover).
        hover_block = re.search(r"@media \(hover: hover\)\{([\s\S]*?)\n\}", css)
        self.assertIsNotNone(hover_block)
        assert hover_block is not None
        self.assertIn(".kt-tts-quick:hover,.kt-act-btn.kt-speak-btn:hover", hover_block.group(1))

    def test_reaction_row_hidden_permanently(self) -> None:
        css = self.hybrid_css
        # Bubbles stay clean: the ✅👀🔥❓ row is always hidden via CSS.
        self.assertIn(".kt-react-row{display:none!important}", css)
        self.assertNotIn(
            ".kt-react-row:not(.has-active-reactions):not(:has(.kt-react-chip.is-active)){display:none}",
            css,
        )
        # The renderer tags the row only when a reaction is already active...
        self.assertIn("'kt-react-row' + (activeReacts.length ? ' has-active-reactions' : '')", self.js32)
        # ...and the chips still render into the DOM so the reaction store,
        # aria-pressed state and CDP chip counts keep working.
        self.assertIn("const rBtn = el('button', 'kt-react-chip'", self.js32)
        self.assertIn("rBtn.setAttribute('aria-pressed', String(isOn));", self.js32)

    def test_reaction_row_hover_focus_reveal_absent_and_teal_primary_tokens(self) -> None:
        reveal_rule = (
            "@media (hover: hover){\n"
            " .kt-row:hover .kt-react-row:not(.has-active-reactions):not(:has(.kt-react-chip.is-active)), "
            ".kt-row:focus-within .kt-react-row:not(.has-active-reactions):not(:has(.kt-react-chip.is-active)){display:flex}\n"
            "}"
        )
        self.assertNotIn(reveal_rule, self.hybrid_css)
        self.assertNotIn(".kt-row:hover .kt-react-row", self.hybrid_css)
        self.assertNotIn(".kt-row:focus-within .kt-react-row", self.hybrid_css)

        style = _extract_style_css(self.html)
        self.assertIn(
            ".chat-launch{display:inline-flex;align-items:center;gap:6px;background:#fee500;"
            "border-color:#e5ce00;color:#191919;font-weight:700}",
            style,
        )
        self.assertIn(
            ".chat-launch:hover{background:#f5dc00;border-color:#d4be00}",
            style,
        )
        self.assertIn(
            ".ktm-send-btn{display:inline-flex;align-items:center;justify-content:center;width:36px;height:36px;padding:0;"
            "background-color:var(--send-btn-bg);border:1px solid var(--send-btn-border);color:var(--send-btn-text)",
            style,
        )
        self.assertIn(
            ".ktm-send-btn:hover:not(:disabled){background-color:var(--send-btn-hover);border-color:var(--send-btn-border);color:var(--send-btn-text)}",
            style,
        )
        for token_pair in (
            "--send-btn-bg:#14b8a6",
            "--send-btn-text:#042f2e",
            "--send-btn-hover:#2dd4bf",
            "--send-btn-bg:#0f766e",
            "--send-btn-text:#ffffff",
            "--send-btn-hover:#115e59",
        ):
            self.assertIn(token_pair, style)
        self.assertIn(".ktm-util-btn,.ktm-attach-btn,.ktm-send-btn{border-radius:var(--r-pill)}", style)


class PinTaskDedupFeedbackTests(unittest.TestCase):
    """Pin-to-task dedup: in-flight lock, persistent ✓ #N state, safe re-click."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.js30 = (ROOT / "web" / "dashboard" / "js" / "30-messenger-core.js").read_text(encoding="utf-8")
        cls.js32 = _read_room_controls_bundle()
        cls.css = HYBRID_CSS_PATH.read_text(encoding="utf-8")
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def _pin_helper_source(self) -> str:
        parts = [
            _extract_function(self.js30, "ktmPinnedMsgKey"),
            _extract_function(self.js30, "createKtmTaskFromPinnedMessage"),
            _extract_function(self.js30, "syncKtmPinnedTaskButton"),
            _extract_function(self.js30, "openKtmPinnedTask"),
            _extract_function(self.js30, "wireKtmPinTaskButton"),
        ]
        return "const ktmPinnedMsgTaskMap = new Map();\n" + "\n".join(parts)

    @staticmethod
    def _node_prelude() -> str:
        return r'''
var apiCalls = [];
var openedRooms = [];
var toasts = [];
var statuses = [];
var boardModes = [];
var apiImpl = function(path, opts) {
 apiCalls.push({ path: path, body: JSON.parse(opts.body) });
 return new Promise(resolve => { globalThis.__resolveApi = resolve; });
};
var api = function(path, opts) { return apiImpl(path, opts); };
var t = function(ko, en) { return ko; };
var extractTaskTitleFromMessage = function() { return 'Pinned title'; };
var status = function(target, message) { statuses.push([target, message]); };
var showToast = function(message, kind, action) { toasts.push({ message: message, kind: kind, action: action }); };
var closeMessengerIfOpenForNav = function() {};
var focusBoardTask = function() {};
var setBoardMode = function(value) { boardModes.push(value); };
var openMessengerRoom = function(roomId, opts) { openedRooms.push({ roomId: roomId, opts: opts || {} }); };
class FakeClassList {
 constructor() { this.values = new Set(); }
 add(name) { this.values.add(name); }
 remove(name) { this.values.delete(name); }
 contains(name) { return this.values.has(name); }
}
class FakeButton {
 constructor() {
  this.disabled = false;
  this.textContent = '';
  this.title = '';
  this.attributes = {};
  this.listeners = {};
  this.classList = new FakeClassList();
  this.stopCount = 0;
 }
 setAttribute(name, value) { this.attributes[name] = String(value); }
 getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
 addEventListener(name, fn) { this.listeners[name] = fn; }
 fireClick() {
  const event = { stopPropagation: () => { this.stopCount += 1; } };
  return this.listeners.click(event);
 }
 snapshot() {
  return {
   disabled: this.disabled,
   text: this.textContent,
   title: this.title,
   aria: this.getAttribute('aria-label'),
   done: this.classList.contains('kt-pin-done'),
  };
 }
}
const pinItem = {
 id: 77,
 ts: '1730000000',
 text: 'please pin this message',
 fromMe: false,
 fromId: 'bot-a',
 recipients: [],
 room: 'direct:bot-a',
};
const pinCfg = { id: 'direct:bot-a', type: 'direct' };
'''

    def test_line_budget_module_placement_and_static_contract(self) -> None:
        js32_path = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
        js32_data = js32_path.read_bytes()
        self.assertLess(js32_data.count(b"\n"), 2500)
        self.assertTrue(js32_data.endswith(b"\n"))
        self.assertIn("const ktmPinnedMsgTaskMap = new Map();", self.js30)
        self.assertIn("return item.id || (roomId + ':' + item.ts);", self.js30)
        self.assertIn("wireKtmPinTaskButton(pinBtn, item, cfg);", self.js32)
        self.assertNotIn("setTimeout(() => { pinBtn.textContent = '📌'", self.js32)
        self.assertIn("pinBtn.textContent = createdId ? '✓ #' + createdId : '✓';", self.js30)
        self.assertIn("pinBtn.classList.add('kt-pin-done');", self.js30)
        self.assertIn("t('업무 #' + createdId + ' 열기', 'Open task #' + createdId)", self.js30)
        self.assertIn("openMessengerRoom('task:' + tid, { explicitJump: true });", self.js30)
        self.assertIn("pinBtn.textContent = '…';", self.js30)
        self.assertIn("pinBtn.textContent = '📌';", self.js30)

    def test_pin_done_css_is_terminal_after_reaction_reveal_removed(self) -> None:
        rule = (
            ".kt-act-btn.kt-pin-done{color:var(--success-text);"
            "border-color:color-mix(in srgb, var(--teal) 45%, var(--border));"
            "background:var(--success-bg);font-weight:600}"
        )
        reveal = (
            "@media (hover: hover){\n"
            " .kt-row:hover .kt-react-row:not(.has-active-reactions):not(:has(.kt-react-chip.is-active)), "
            ".kt-row:focus-within .kt-react-row:not(.has-active-reactions):not(:has(.kt-react-chip.is-active)){display:flex}\n"
            "}"
        )
        self.assertIn(rule, self.css)
        self.assertNotIn(reveal, self.css)
        # The reaction-reveal block was permanently removed, so the kt-pin-done rule no
        # longer needs to sit at the file tail: later features (e.g. stalled-time pills in
        # 1b99760) may append rules after it. The contract is that the reveal never comes
        # back anywhere in the sheet while the pin-done rule itself stays verbatim.
        self.assertIn(".kt-react-row{display:none!important}", self.css)
        self.assertIn(rule, self.html)

    def test_pin_click_locks_in_flight_then_done_state_and_reclick_opens_task(self) -> None:
        scenario = r'''
const firstBtn = new FakeButton();
wireKtmPinTaskButton(firstBtn, pinItem, pinCfg);
const initial = firstBtn.snapshot();
const firstClick = firstBtn.fireClick();
const inFlight = firstBtn.snapshot();
const secondClick = firstBtn.fireClick();
globalThis.__resolveApi({ task: { id: 42 } });
Promise.all([firstClick, secondClick]).then(() => {
 const afterCreate = firstBtn.snapshot();
 const mapHasMessage = ktmPinnedMsgTaskMap.has(77);
 const mapTaskId = ktmPinnedMsgTaskMap.get(77);
 const reclickResult = firstBtn.fireClick();
 return Promise.resolve(reclickResult).then(() => {
  const rerenderedBtn = new FakeButton();
  wireKtmPinTaskButton(rerenderedBtn, pinItem, pinCfg);
  console.log(JSON.stringify({
   initial,
   inFlight,
   afterCreate,
   rerendered: rerenderedBtn.snapshot(),
   apiCalls,
   openedRooms,
   mapHasMessage,
   mapTaskId,
   stopCount: firstBtn.stopCount,
   fallbackKey: ktmPinnedMsgKey({ ts: 'abc' }, 'room-x'),
  }));
 });
});
'''
        result = _run_node_json(self._node_prelude() + self._pin_helper_source() + scenario)
        self.assertEqual(result["initial"]["text"], "📌")
        self.assertFalse(result["initial"]["disabled"])
        self.assertTrue(result["inFlight"]["disabled"])
        self.assertEqual(result["inFlight"]["text"], "…")
        self.assertEqual(result["afterCreate"]["text"], "✓ #42")
        self.assertTrue(result["afterCreate"]["done"])
        self.assertFalse(result["afterCreate"]["disabled"])
        self.assertEqual(result["afterCreate"]["title"], "업무 #42 열기")
        self.assertEqual(result["afterCreate"]["aria"], "업무 #42 열기")
        self.assertEqual(result["rerendered"], result["afterCreate"])
        self.assertEqual(len(result["apiCalls"]), 1, "in-flight re-click and done re-click must not create duplicates")
        self.assertEqual(result["apiCalls"][0]["path"], "/api/tasks")
        self.assertEqual(result["apiCalls"][0]["body"]["title"], "Pinned title")
        self.assertEqual(result["apiCalls"][0]["body"]["source_message_id"], 77)
        self.assertEqual(result["apiCalls"][0]["body"]["assignees"], ["bot-a"])
        self.assertEqual(result["openedRooms"], [{"roomId": "task:42", "opts": {"explicitJump": True}}])
        self.assertTrue(result["mapHasMessage"])
        self.assertEqual(result["mapTaskId"], 42)
        self.assertEqual(result["fallbackKey"], "room-x:abc")
        self.assertEqual(result["stopCount"], 3)

    def test_pin_api_error_restores_pin_button(self) -> None:
        scenario = r'''
apiImpl = function(path, opts) {
 apiCalls.push({ path: path, body: JSON.parse(opts.body) });
 return Promise.reject(new Error('boom'));
};
const errBtn = new FakeButton();
wireKtmPinTaskButton(errBtn, pinItem, pinCfg);
Promise.resolve(errBtn.fireClick()).then(() => {
 console.log(JSON.stringify({ snapshot: errBtn.snapshot(), apiCalls, statuses }));
});
'''
        result = _run_node_json(self._node_prelude() + self._pin_helper_source() + scenario)
        self.assertEqual(result["snapshot"]["text"], "📌")
        self.assertFalse(result["snapshot"]["disabled"])
        self.assertFalse(result["snapshot"]["done"])
        self.assertEqual(len(result["apiCalls"]), 1)
        self.assertIn(["ktmStatus", "boom"], result["statuses"])


ROUNDED_CARD_NO_SLOP_SELECTORS = (
    ".ktm-room-item.has-unread",
    ".ktm-reply-bar",
    ".task-card.high",
    ".hrc-callout",
    ".cqt-needs",
    ".sched-insp-why",
    ".voice-proposal-quote",
)

THICK_LEFT_SLOP_PATTERNS = (
    re.compile(r"inset\s+3px\s+0\s+0"),
    re.compile(r"inset\s+4px\s+0\s+0"),
    re.compile(r"border-left:\s*3px"),
    re.compile(r"border-left:\s*4px"),
)


class UnreadBadgeSidebarSyncTests(unittest.TestCase):
    """Regression: the top messenger badge must count only rooms the sidebar can show."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.js05 = (ROOT / "web" / "dashboard" / "js" / "05-pure-helpers-b.js").read_text(encoding="utf-8")
        cls.js10 = (ROOT / "web" / "dashboard" / "js" / "10-topology-canvas-a.js").read_text(encoding="utf-8")
        cls.js25 = (ROOT / "web" / "dashboard" / "js" / "25-command-palette-shortcuts.js").read_text(encoding="utf-8")
        cls.js30 = (ROOT / "web" / "dashboard" / "js" / "30-messenger-core.js").read_text(encoding="utf-8")
        cls.js32 = _read_room_controls_bundle()

    def test_hubbot_sidebar_entry_computes_real_unread_and_pending_counts(self) -> None:
        hub_start = self.js32.index("// 0) Pinned built-in HubBot room")
        hub_end = self.js32.index("// 1) Complete conversation log", hub_start)
        hub_block = self.js32[hub_start:hub_end]
        self.assertIn("unreadCnt: unreadForMe(roomRawMessages(hbCfg, roomIdx)).length", hub_block)
        self.assertIn(
            "pendingApprovals: (pendingApprovalsByRoom.get(hbCfg.id) || 0) + (pendingApprovalsByRoom.get('hubbot') || 0)",
            hub_block,
        )
        self.assertNotIn("unreadCnt: 0", hub_block)
        self.assertNotIn("pendingApprovals: 0", hub_block)

    def test_update_unread_badge_uses_visible_sidebar_helper(self) -> None:
        badge_fn = _extract_function(self.js30, "updateUnreadBadge")
        self.assertIn("computeVisibleSidebarUnreadCount", badge_fn)
        self.assertNotIn("unreadForMe(displayed ? displayed.recent_messages : [])", badge_fn)

    def test_visible_sidebar_unread_count_excludes_archived_deleted_and_orphan_rooms(self) -> None:
        helper = _extract_function(self.js30, "computeVisibleSidebarUnreadCount")
        canonical = _extract_function(self.js05, "resolveCanonicalApprovalRoomId")
        js_body = r'''
const me = { id: 'me-human', role: 'human' };
const bots = [{ id: 'bot-active', role: 'bot' }];
const archived = new Set(['grp:archived']);
let customRooms = [
 { id: 'task:1', name: 'Task 1', members: ['bot-active'] },
 { id: 'grp:visible', name: 'Visible', members: ['bot-active'] },
 { id: 'grp:archived', name: 'Archived', members: ['bot-active'] },
];
let displayed = {
 approvals: [
  { id: 1, status: 'pending', source_room_id: 'task:1' },
  { id: 2, status: 'pending', source_room_id: 'grp:archived' },
  { id: 3, status: 'pending', requester_id: 'bot-removed' },
  { id: 4, status: 'pending', requester_id: 'bot-active' },
  { id: 5, status: 'pending', source_room_id: 'hubbot' },
  { id: 6, status: 'pending' },
  { id: 7, status: 'approved', source_room_id: 'task:1' },
 ],
};
const pool = [
 { id: 1, from_id: 'hubbot', to_id: 'me-human', room_id: 'direct:hubbot', delivered: false },
 { id: 2, from_id: 'bot-active', to_id: 'me-human', room_id: 'task:1', delivered: false },
 { id: 3, from_id: 'bot-active', to_id: 'me-human', room_id: 'grp:visible', delivered: false },
 { id: 4, from_id: 'bot-active', to_id: 'me-human', room_id: 'grp:archived', delivered: false },
 { id: 5, from_id: 'bot-active', to_id: 'me-human', room_id: 'direct:bot-active', delivered: false },
 { id: 6, from_id: 'bot-removed', to_id: 'me-human', room_id: 'direct:bot-removed', delivered: false },
 { id: 7, from_id: 'bot-active', to_id: 'me-human', room_id: 'task:999', delivered: false },
 { id: 8, from_id: 'bot-active', to_id: 'me-human', room_id: 'grp:deleted', delivered: false },
 { id: 9, from_id: 'bot-active', to_id: 'me-human', room_id: 'peer:bot-active:bot-removed', delivered: false },
 { id: 10, from_id: 'bot-active', to_id: 'me-human', room_id: 'all', delivered: false },
];
function text(value) { return String(value == null ? '' : value); }
function messengerMessagePool() { return pool; }
function buildRoomIndex(raw) {
 const sorted = (Array.isArray(raw) ? raw : []).filter(Boolean).slice();
 const map = new Map();
 for (const m of sorted) map.set(m, text(m.room_id).trim() || ('direct:' + text(m.from_id)));
 return { sorted, map };
}
function unreadForMe(messages, filterFn) {
 return (Array.isArray(messages) ? messages : []).filter(m => m && !m.delivered && m.to_id === me.id && (!filterFn || filterFn(m)));
}
function isTaskRoomId(roomId) { return typeof roomId === 'string' && roomId.startsWith('task:'); }
function isGroupRoomArchived(roomId) { return archived.has(roomId); }
function botPeers() { return bots; }
function hubBotSnapshot() { return { id: 'hubbot' }; }
''' + canonical + "\n" + helper + r'''
console.log(JSON.stringify({ count: computeVisibleSidebarUnreadCount() }));
'''
        result = _run_node_json(js_body)
        self.assertEqual(result["count"], 9)

    def test_canonical_approval_room_prefers_relay_then_source_then_direct(self) -> None:
        helper = _extract_function(self.js05, "resolveCanonicalApprovalRoomId")
        js_body = r'''
const text = value => value == null ? '' : String(value);
''' + helper + r'''
const cases = {
 relayWins: resolveCanonicalApprovalRoomId({ relay_room_id: 'task:182', source_room_id: 'task:999', requester_id: 'bot' }),
 peerRelaySkipped: resolveCanonicalApprovalRoomId({ relay_room_id: 'peer:a:b', source_room_id: 'task:182', requester_id: 'bot' }),
 peerSourceSkipped: resolveCanonicalApprovalRoomId({ relay_room_id: '', source_room_id: 'peer:a:b', requester_id: 'bot' }),
 sourceWins: resolveCanonicalApprovalRoomId({ source_room_id: 'grp:7', requester_id: 'bot' }),
 directFallback: resolveCanonicalApprovalRoomId({ source_room_id: null, relay_room_id: null, requester_id: 'bot' }),
 camelFallback: resolveCanonicalApprovalRoomId({ requesterId: 'bot-camel' }),
 fromFallback: resolveCanonicalApprovalRoomId({ from_id: 'bot-from' }),
 hubbotFallback: resolveCanonicalApprovalRoomId({ requester_id: 'hubbot' }),
 empty: resolveCanonicalApprovalRoomId({}),
 nullish: resolveCanonicalApprovalRoomId(null),
};
console.log(JSON.stringify(cases));
'''
        result = _run_node_json(js_body)
        self.assertEqual(result, {
            "relayWins": "task:182",
            "peerRelaySkipped": "task:182",
            "peerSourceSkipped": "direct:bot",
            "sourceWins": "grp:7",
            "directFallback": "direct:bot",
            "camelFallback": "direct:bot-camel",
            "fromFallback": "direct:bot-from",
            "hubbotFallback": "direct:hubbot",
            "empty": "",
            "nullish": "",
        })

    def test_pending_approvals_count_once_in_canonical_room_not_duplicate_direct(self) -> None:
        helper = _extract_function(self.js30, "computeVisibleSidebarUnreadCount")
        canonical = _extract_function(self.js05, "resolveCanonicalApprovalRoomId")
        js_body = r'''
const me = { id: 'me-human', role: 'human' };
const bots = [{ id: 'bot-active', role: 'bot' }];
let customRooms = [{ id: 'task:182', name: 'Task 182', members: ['bot-active'] }];
function text(value) { return String(value == null ? '' : value); }
function messengerMessagePool() { return []; }
function buildRoomIndex(raw) {
 const sorted = (Array.isArray(raw) ? raw : []).filter(Boolean).slice();
 const map = new Map();
 for (const m of sorted) map.set(m, text(m.room_id).trim() || ('direct:' + text(m.from_id)));
 return { sorted, map };
}
function unreadForMe() { return []; }
function isTaskRoomId(roomId) { return typeof roomId === 'string' && roomId.startsWith('task:'); }
function isGroupRoomArchived() { return false; }
function botPeers() { return bots; }
function hubBotSnapshot() { return { id: 'hubbot' }; }
''' + canonical + "\n" + helper + r'''
let displayed = { approvals: [] };
const cases = {
 taskSource: [{ id: 1, status: 'pending', source_room_id: 'task:182', requester_id: 'bot-active' }],
 relayTaskWithPeerSource: [{ id: 2, status: 'pending', relay_room_id: 'task:182', source_room_id: 'peer:a:b', requester_id: 'bot-active' }],
 peerRelayThenTaskSource: [{ id: 3, status: 'pending', relay_room_id: 'peer:a:b', source_room_id: 'task:182', requester_id: 'bot-active' }],
 directFallback: [{ id: 4, status: 'pending', source_room_id: null, relay_room_id: null, requester_id: 'bot-active' }],
};
const counts = {};
for (const key of Object.keys(cases)) {
 displayed = { approvals: cases[key] };
 counts[key] = computeVisibleSidebarUnreadCount();
}
console.log(JSON.stringify(counts));
'''
        result = _run_node_json(js_body)
        self.assertEqual(result, {
            "taskSource": 1,
            "relayTaskWithPeerSource": 1,
            "peerRelayThenTaskSource": 1,
            "directFallback": 1,
        })
        self.assertNotIn("const directId = 'direct:' + reqId;", self.js30)
        self.assertNotIn("const directId = 'direct:' + reqId;", self.js32)
        self.assertIn("resolveCanonicalApprovalRoomId(ap)", self.js30)
        self.assertIn("resolveCanonicalApprovalRoomId(ap)", self.js32)

    def test_approval_jump_targets_use_canonical_room_helper(self) -> None:
        self.assertIn("resolveCanonicalApprovalRoomId(ap) || 'all'", self.js05)
        self.assertIn("const canonicalRoomId = resolveCanonicalApprovalRoomId(first);", self.js10)
        self.assertIn("openMessengerRoom(canonicalRoomId);", self.js10)
        self.assertNotIn("openMessengerRoom('direct:' + requesterId);", self.js10)
        self.assertIn("const targetRoom = resolveCanonicalApprovalRoomId(ap) || 'direct:hubbot';", self.js25)
        self.assertIn("openMessengerRoom(targetRoom);", self.js25)


class RoundedCardBorderSlopTests(unittest.TestCase):
    """Regression: rounded cards must not use thick left-edge crescent borders.

    Per user feedback ("테두리 끝을 살짝 두껍게 강조하는 건 AI slop"), rounded
    cards use a clean uniform 1px border + subtle surface tint instead of a
    3px/4px left stripe or inset left shadow.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.css = _extract_style_css(DASHBOARD_PATH.read_text(encoding="utf-8"))

    def _rules_for(self, selector: str) -> list[str]:
        rules: list[str] = []
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", self.css):
            if any(selector in part for part in sel.split(",")):
                rules.append(body)
        return rules

    def test_rounded_cards_have_no_thick_left_border_slop(self) -> None:
        for selector in ROUNDED_CARD_NO_SLOP_SELECTORS:
            rules = self._rules_for(selector)
            self.assertTrue(rules, f"no CSS rule found for {selector}")
            for body in rules:
                for pat in THICK_LEFT_SLOP_PATTERNS:
                    with self.subTest(selector=selector, pattern=pat.pattern):
                        self.assertIsNone(
                            pat.search(body),
                            f"{selector} uses thick left-edge border slop: {body}",
                        )

    def test_sched_grid_lines_still_present(self) -> None:
        # Calendar grid structure (vertical grid lines) stays untouched.
        for selector in (".sched-day-band", ".sched-time-axis-cell.is-day-boundary", ".sched-slot.is-day-boundary"):
            rules = self._rules_for(selector)
            self.assertTrue(rules, f"no CSS rule found for {selector}")
            joined = " ".join(rules)
            self.assertIn("border-left:2px", joined, f"{selector} lost its calendar grid line")


if __name__ == "__main__":
    unittest.main()


class HubBotConceptAAvatarTests(unittest.TestCase):
    """HubBot Concept A enlarged-crop avatar (web + mobile assets + renderer).

    The tight-fill crop (196, 132, 896, 832) on the 1024x1024 master artwork
    makes the character + crown fill ~94% of the inscribed circle, so the
    web renderer must ship a DOM-safe <img> (no innerHTML) pointing at the
    broker-served PNG, and chat timeline bubbles must resolve HubBot via
    peerOrHubBotById instead of falling back to a monogram initial.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.js65 = (ROOT / "web" / "dashboard" / "js" / "65-ux-r3-r10-b.js").read_text(encoding="utf-8")
        cls.js32 = _read_room_controls_bundle()
        cls.js15 = (ROOT / "web" / "dashboard" / "js" / "15-topology-sse.js").read_text(encoding="utf-8")
        cls.css = HYBRID_CSS_PATH.read_text(encoding="utf-8")

    @staticmethod
    def _character_fill_ratio(path: Path) -> tuple[float, float]:
        """Bounding-box coverage of non-background pixels in both axes."""
        from PIL import Image

        img = Image.open(path).convert("RGB")
        w, h = img.size
        bg = img.getpixel((2, 2))
        px = img.load()
        min_x, max_x, min_y, max_y = w, -1, h, -1
        for y in range(h):
            for x in range(w):
                r, g, b = px[x, y]
                if abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]) > 45:
                    if x < min_x:
                        min_x = x
                    if x > max_x:
                        max_x = x
                    if y < min_y:
                        min_y = y
                    if y > max_y:
                        max_y = y
        assert max_x >= min_x, f"{path}: no character pixels found"
        return ((max_x - min_x + 1) / w, (max_y - min_y + 1) / h)

    def test_hubbot_a_avatar_assets_exist_256_with_tight_fill(self) -> None:
        from PIL import Image

        for rel in ("assets/bot-avatars/hubbot-a.png", "apps/mobile/assets/images/hubbot_avatar_a.png"):
            path = ROOT / rel
            with self.subTest(asset=rel):
                self.assertTrue(path.is_file(), path)
                img = Image.open(path)
                self.assertEqual(img.size, (256, 256))
                self.assertEqual(img.mode, "RGB")
                fill_w, fill_h = self._character_fill_ratio(path)
                self.assertGreaterEqual(fill_w, 0.75, f"{rel}: width fill {fill_w:.3f}")
                self.assertGreaterEqual(fill_h, 0.75, f"{rel}: height fill {fill_h:.3f}")

    def test_web_renders_concept_a_img_dom_safe(self) -> None:
        # DOM-safe <img> built with createElement — never an HTML string sink.
        self.assertIn("createHubBotConceptAImg", self.js65)
        self.assertIn("document.createElement('img')", self.js65)
        self.assertIn("'/assets/bot-avatars/hubbot-a.png?v=2'", self.js65)
        self.assertIn("img.className = 'bot-avatar-img'", self.js65)
        self.assertIn("img.alt = 'HubBot'", self.js65)
        # HubBot default/spark character prefers the portrait image...
        self.assertIn("hubBotPrefersConceptAImage(peer, resolved)", self.js65)
        self.assertIn("raw === 'spark'", self.js65)
        # ...and falls back to the vector slime on image load error.
        self.assertIn("img.addEventListener('error'", self.js65)
        self.assertIn("img.replaceWith(createBotSlimeSvg(resolved", self.js65)
        # No forbidden HTML sinks inside the new renderer block.
        block = self.js65[self.js65.index("const HUBBOT_CONCEPT_A_AVATAR_SRC"):self.js65.index("function createBotAvatarEl")]
        for bad in FORBIDDEN_TOKENS:
            self.assertNotIn(bad, block)

    def test_topology_hubbot_node_uses_concept_a(self) -> None:
        self.assertIn("renderHubBotTopologyConceptA(staticDefs)", self.js15)

    def test_timeline_bubble_resolves_hubbot_peer(self) -> None:
        # Chat timelines must resolve HubBot senders so the Concept A avatar
        # replaces the monogram-initial fallback.
        self.assertIn("const senderPeer = !item.fromMe ? peerOrHubBotById(item.fromId) : null;", self.js32)
        self.assertIn("createBotAvatarEl(senderPeer, 'sm')", self.js32)

    def test_concept_a_img_css_fills_circle(self) -> None:
        self.assertIn(".bot-avatar-img{width:100%;height:100%;object-fit:cover;border-radius:50%;display:block}", self.css)
        self.assertIn(".bot-av--concept-a{padding:0}", self.css)

    def test_broker_serves_hubbot_a_avatar(self) -> None:
        broker = (ROOT / "broker.remote-hub.ts").read_text(encoding="utf-8")
        # The static avatar route allowlist must serve hubbot-a.png unauthenticated.
        self.assertIn('"hubbot-a"', broker)
        self.assertIn("/assets/bot-avatars/", broker)


class ChatSendSmoothRegressionTests(unittest.TestCase):
    """Optimistic SSE dedupe and chat bubble width regression contracts."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.js32 = _read_room_controls_bundle()
        cls.base_css = (ROOT / "web" / "dashboard" / "styles" / "00-tokens-base.css").read_text(encoding="utf-8")
        cls.hybrid_css_source = HYBRID_CSS_PATH.read_text(encoding="utf-8")

    def test_filter_visible_optimistic_entries_dedupes_sse_echo(self) -> None:
        helper = _extract_function(self.js32, "filterVisibleOptimisticEntries")
        js_body = r'''
function text(v) { return String(v == null ? '' : v); }
function isMeSender(id) { return id === 'me-human' || id === 'dashboard'; }
''' + helper + r'''
const now = Date.parse('2026-12-18T14:31:00.000Z');
const entries = [
 {clientId:'dup', status:'sending', text:'  상태 정리해줘  ', createdAt:'2026-12-18T14:30:59.000Z'},
 {clientId:'dup-no-date', status:'sending', text:'바로 점검해줘'},
 {clientId:'failed-same', status:'failed', text:'상태 정리해줘', createdAt:'2026-12-18T14:30:59.000Z'},
 {clientId:'other-text', status:'sending', text:'다른 요청', createdAt:'2026-12-18T14:30:59.000Z'},
 {clientId:'stale', status:'sending', text:'상태 정리해줘', createdAt:'2026-12-18T14:20:00.000Z'},
 {clientId:'empty-text', status:'sending', text:'   ', createdAt:'2026-12-18T14:30:59.000Z'}
];
const timeline = [
 {fromId:'me-human', fromMe:true, text:'상태 정리해줘', sent_at:'2026-12-18T14:31:00.000Z', stamp:Date.parse('2026-12-18T14:31:00.000Z')},
 {fromId:'me-human', fromMe:true, text:'바로 점검해줘', sent_at:'2026-12-18T14:31:00.000Z', stamp:now},
 {fromId:'bot-a', fromMe:false, text:'다른 요청', sent_at:'2026-12-18T14:31:00.000Z', stamp:now},
 {fromId:'bot-b', fromMe:false, text:'', sent_at:'2026-12-18T14:31:00.000Z', stamp:now}
];
const visible = filterVisibleOptimisticEntries(entries, timeline, now).map(x => x.clientId);
console.log(JSON.stringify({visible}));
'''
        result = _run_node_json(js_body)
        self.assertEqual(result["visible"], ["failed-same", "other-text", "stale", "empty-text"])

    def test_render_signature_and_rows_use_filtered_optimistic_entries(self) -> None:
        render = _extract_function(self.js32, "renderMessengerMain")
        self.assertIn("filterVisibleOptimisticEntries(optimisticListForRoom(optimisticMessages, cfg.id), timeline)", render)
        sig_start = render.index("const msgSig = [")
        sig_end = render.index("].join('|');", sig_start)
        sig_block = render[sig_start:sig_end]
        self.assertIn("optimisticSigForRoom({[cfg.id]: pendingOptimistic}, cfg.id)", sig_block)
        self.assertIn("!timeline.length && !typingPeers.length && !pendingOptimistic.length ? 'empty' : 'has'", sig_block)
        self.assertNotIn("optimisticListForRoom", sig_block)
        self.assertNotIn("optimisticSigForRoom(optimisticMessages", sig_block)
        self.assertIn("'kt-row right first kt-opt-row ' + (isFailed ? 'failed' : 'pending')", render)

    def test_optimistic_width_css_establishes_definite_width_chain(self) -> None:
        self.assertIn(".kt-row.kt-opt-row .kt-col{flex:1 1 auto}", self.hybrid_css_source)
        self.assertIn(".kt-row.kt-opt-row .kt-bubble-wrap{width:100%}", self.hybrid_css_source)

    def test_typing_label_css_wraps_instead_of_clipping(self) -> None:
        row_rules = ".kt-typing-row .kt-col{flex:1 1 auto}\n.kt-typing-row .kt-bubble-wrap{width:100%}"
        self.assertIn(row_rules, self.hybrid_css_source)
        bubble_match = re.search(r"\.kt-typing-bubble\{([^}]*)\}", self.base_css)
        self.assertIsNotNone(bubble_match)
        bubble_body = bubble_match.group(1)
        self.assertIn("max-width:min(420px,82vw)", bubble_body)
        label_match = re.search(r"\.kt-typing-label\{([^}]*)\}", self.base_css)
        self.assertIsNotNone(label_match)
        label_body = label_match.group(1)
        self.assertIn("white-space:normal", label_body)
        self.assertIn("overflow-wrap:anywhere", label_body)
        self.assertIn("max-width:340px", label_body)
        self.assertNotIn("white-space:nowrap", label_body)
        self.assertNotIn("text-overflow:ellipsis", label_body)


class ConnectedBotBannerRegressionTests(unittest.TestCase):
    """Connected web-service bots must not show contradictory offline/setup UI."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.js32 = _read_room_controls_bundle()
        cls.js17 = INSPECTOR_SNIPPETS_JS_PATH.read_text(encoding="utf-8")

    def test_room_offline_banner_excludes_cloud_connected_peers(self) -> None:
        render_fn = _extract_function(self.js32, "renderMessengerRoomBanners")
        js_body = _FAKE_DOM_JS + r'''
const document = new FakeDocument();
const $ = id => document.getElementById(id);
function t(ko, en) { return String(ko); }
function isMuted() { return false; }
function peerLabel(peer) { return String((peer && (peer.alias || peer.id)) || ''); }
function online(peer) { return peer.status === 'online'; }
function setKubBtnLabel() {}
for (const id of ['ktmMutedBanner', 'ktmOfflineSvcBanner', 'ktmMutedText', 'ktmOfflineSvcText']) document.addElement(id);
''' + render_fn + r'''
const cfg = { id: 'direct:cloud-bot', type: 'direct', members: ['cloud-bot'] };
renderMessengerRoomBanners(cfg, { id: 'cloud-bot', status: 'offline', service_config: { adapter: 'web', cloud_connected: true } }, true);
const cloudHidden = document.getElementById('ktmOfflineSvcBanner').hidden;
renderMessengerRoomBanners(cfg, { id: 'cloud-bot', status: 'offline', service_config: { adapter: 'web', cloud_connected: false } }, true);
const setupPendingHidden = document.getElementById('ktmOfflineSvcBanner').hidden;
renderMessengerRoomBanners(cfg, { id: 'cloud-bot', status: 'online', service_config: { adapter: 'web', cloud_connected: false } }, true);
const onlineHidden = document.getElementById('ktmOfflineSvcBanner').hidden;
console.log(JSON.stringify({ cloudHidden, setupPendingHidden, onlineHidden }));
'''
        result = _run_node_json(js_body)
        self.assertTrue(result["cloudHidden"], "cloud-connected peers must not get the offline setup banner")
        self.assertFalse(result["setupPendingHidden"], "web peers without cloud setup still need the setup banner")
        self.assertTrue(result["onlineHidden"], "online peers never get the offline setup banner")

    def test_service_guide_live_gate_and_chat_button_focus_handoff(self) -> None:
        guide_fn = _extract_function(self.js17, "renderServiceGuide")
        js_body = _FAKE_DOM_JS + r'''
const document = new FakeDocument();
const $ = id => document.getElementById(id);
function t(ko, en) { return String(ko); }
function text(value) { return String(value == null ? '' : value); }
function online(peer) { return peer.status === 'online'; }
function peerLabel(peer) { return String((peer && (peer.alias || peer.id)) || ''); }
function setTextIfChanged(node, next) { if (node) node.textContent = text(next); }
function stripBearerPrefix(value) { return text(value).replace(/^Bearer\s+/i, ''); }
function effectiveMcpToken() { return ''; }
function buildCloudAgentPrompt() { return 'prompt'; }
let svcGuidePeerId = 'bot-cloud';
for (const id of [
 'svcGuideDialog', 'svcGuideTitle', 'svcGuideStatus', 'svcGuideDot', 'svcGuideStatusText',
 'svcGuideOnlineBanner', 'svcGuideOnlineBannerText', 'svcGuideBannerChatBtn', 'svcGuideChatBtn'
]) document.addElement(id, id === 'svcGuideDialog' ? 'dialog' : 'div');
''' + guide_fn + r'''
let peerFixture = {
 id: 'bot-cloud', alias: 'Cloud Bot', status: 'offline',
 service_config: { adapter: 'web', cloud_connected: true, endpoint: 'https://example.com' }
};
function peers() { return [peerFixture]; }
const banner = document.getElementById('svcGuideOnlineBanner');
const bannerChatBtn = document.getElementById('svcGuideBannerChatBtn');
const chatBtn = document.getElementById('svcGuideChatBtn');
banner.hidden = true;
renderServiceGuide();
const offlineCloud = {
 bannerHidden: banner.hidden,
 chatHidden: chatBtn.hidden,
 title: document.getElementById('svcGuideTitle').textContent,
 activeId: document.activeElement ? document.activeElement.id : ''
};
peerFixture = {
 id: 'bot-cloud', alias: 'Cloud Bot', status: 'online',
 service_config: { adapter: 'web', cloud_connected: false, endpoint: 'https://example.com' }
};
banner.hidden = true;
chatBtn.hidden = false;
document.activeElement = null;
chatBtn.focus();
const focusStates = [];
bannerChatBtn.focus = function focus() {
 focusStates.push({ bannerHidden: banner.hidden, chatHidden: chatBtn.hidden });
 this.ownerDocument.activeElement = this;
 this.focusCount += 1;
};
renderServiceGuide();
const onlineLive = {
 bannerHidden: banner.hidden,
 chatHidden: chatBtn.hidden,
 activeId: document.activeElement ? document.activeElement.id : '',
 focusCount: bannerChatBtn.focusCount,
 focusStates
};
console.log(JSON.stringify({ offlineCloud, onlineLive }));
'''
        result = _run_node_json(js_body)
        offline_cloud = result["offlineCloud"]
        self.assertTrue(offline_cloud["bannerHidden"], "cloud_connected without live status must not celebrate")
        self.assertFalse(offline_cloud["chatHidden"], "footer chat stays visible while the bot is not live")
        self.assertEqual(offline_cloud["title"], "Cloud Bot 연결하기")
        self.assertEqual(offline_cloud["activeId"], "")

        online_live = result["onlineLive"]
        self.assertFalse(online_live["bannerHidden"], "live bots get the celebration banner")
        self.assertTrue(online_live["chatHidden"], "live bots use only the banner chat button")
        self.assertEqual(online_live["activeId"], "svcGuideBannerChatBtn")
        self.assertEqual(online_live["focusCount"], 1)
        self.assertEqual(
            online_live["focusStates"],
            [{"bannerHidden": False, "chatHidden": False}],
            "focus must move to the visible banner button before the footer button hides",
        )

    def test_service_guide_connected_state_source_contract(self) -> None:
        guide_fn = _extract_function(self.js17, "renderServiceGuide")
        self.assertIn("const connected = isLive;", guide_fn)
        self.assertNotIn("isLive || isCloudOk", guide_fn)
        self.assertIn("const bannerChatBtn = $('svcGuideBannerChatBtn');", guide_fn)
        self.assertIn("const chatBtn = $('svcGuideChatBtn');", guide_fn)
        focus_pos = guide_fn.index("bannerChatBtn.focus()")
        hide_pos = guide_fn.index("chatBtn.hidden = connected")
        self.assertLess(focus_pos, hide_pos)


class UnassignedUiHiddenPhase2Tests(unittest.TestCase):
    """Unified task+schedule SSOT (Phase 2): obsolete unassigned UI hidden.

    Every task now has an owner (default ``hubbot``), so the legacy 미배정
    quick-filter chip, the "미배정 업무 타임블록" tray, and the 미배정 filter
    option are hidden via CSS while their DOM anchors stay in place for the
    existing contract tests. Tasks owned by ``hubbot`` must render the
    ``허브봇`` label in assignee badges, never the raw ``hubbot`` id.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.css = HYBRID_CSS_PATH.read_text(encoding="utf-8")
        cls.markup = SHELL_BOARD_SCHEDULE_MARKUP_PATH.read_text(encoding="utf-8")
        cls.board_js = BOARD_ROUTING_JS_PATH.read_text(encoding="utf-8")
        cls.route_js = (ROOT / "web" / "dashboard" / "js" / "40-board-route-owner.js").read_text(encoding="utf-8")

    def test_unassigned_hide_rules_in_hybrid_css_and_dashboard(self) -> None:
        for rule in (
            '#boardFilters button[data-quick="unassigned"]{display:none!important}',
            '#boardFilters button[data-quick-filter="unassigned"]{display:none!important}',
            '#schedUnscheduledTray{display:none!important}',
            '#bmfAssigneeSelect option[value="__unassigned__"]{display:none}',
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)
                self.assertIn(rule, self.html)

    def test_legacy_dom_anchors_and_chip_renderer_preserved(self) -> None:
        tray_line = next((line for line in self.markup.splitlines() if 'id="schedUnscheduledTray"' in line), '')
        self.assertIn('id="schedUnscheduledTray"', tray_line)
        select_line = next((line for line in self.markup.splitlines() if 'id="bmfAssigneeSelect"' in line), '')
        self.assertIn('<option value="__unassigned__">미배정</option>', select_line)
        self.assertIn('id="boardFilters"', self.markup)
        self.assertIn("addQuickChip('unassigned'", self.board_js)
        self.assertIn("b.dataset.quickFilter = key;", self.board_js)
        self.assertIn("if (!assignees.length) unassignedCnt += 1;", self.board_js)

    def test_existing_hide_rules_and_first_hover_media_block_preserved(self) -> None:
        for rule in (
            ".kt-react-row{display:none!important}",
            "#boardSavedViewsBar{display:none!important}",
            "#schedViewAgendaBtn{display:none!important}",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)
                self.assertIn(rule, self.html)
        first_hover = self.css.index("@media (hover: hover){")
        tts_rule = self.css.index(".kt-tts-quick:hover")
        self.assertLess(first_hover, tts_rule)
        self.assertLess(tts_rule, self.css.index("@media (hover: hover){", first_hover + 1))

    def test_assignee_pills_render_through_board_assignee_label(self) -> None:
        list_fn = _extract_function(self.board_js, "renderBoardListTable")
        self.assertIn("boardAssigneeLabel(aid)", list_fn)
        self.assertNotIn("displayName(aid)", list_fn)
        card_pill_line = "pill.append(dot, document.createTextNode(boardAssigneeLabel(aid) + (isResp && assignees.length > 1 ? ' ✓' : '')));"
        self.assertIn(card_pill_line, self.board_js)
        self.assertNotIn("displayName(aid) + (isResp", self.board_js)
        helper_fn = _extract_function(self.board_js, "boardAssigneeLabel")
        self.assertIn("=== 'hubbot'", helper_fn)
        self.assertIn("hubBotSnapshot", helper_fn)
        self.assertIn("t('허브봇', 'HubBot')", helper_fn)
        self.assertIn("return displayName(aid);", helper_fn)

    def test_hubbot_assignee_label_resolution_in_node_harness(self) -> None:
        helper_fn = _extract_function(self.board_js, "boardAssigneeLabel")
        js_body = r'''
function boardSigText(value) { return value == null ? '' : String(value); }
function t(ko, en) { return String(ko); }
function displayName(id) { return 'peer:' + String(id || ''); }
let hbSnap = null;
function hubBotSnapshot() { return hbSnap; }
''' + helper_fn + r'''
const out = {};
hbSnap = null;
out.noSnapshot = boardAssigneeLabel('hubbot');
hbSnap = { display_name: '허브봇' };
out.defaultSnapshot = boardAssigneeLabel('hubbot');
hbSnap = { display_name: '든든이' };
out.customSnapshot = boardAssigneeLabel('hubbot');
hbSnap = { display_name: '   ' };
out.blankSnapshot = boardAssigneeLabel('hubbot');
hbSnap = null;
out.otherBot = boardAssigneeLabel('bot-a');
out.emptyId = boardAssigneeLabel('');
out.rawLeak = [out.noSnapshot, out.defaultSnapshot, out.customSnapshot, out.blankSnapshot]
 .some(label => label === 'hubbot' || label === '미배정');
console.log(JSON.stringify(out));
'''
        result = _run_node_json(js_body)
        self.assertEqual(result["noSnapshot"], "허브봇")
        self.assertEqual(result["defaultSnapshot"], "허브봇")
        self.assertEqual(result["customSnapshot"], "든든이")
        self.assertEqual(result["blankSnapshot"], "허브봇")
        self.assertEqual(result["otherBot"], "peer:bot-a")
        self.assertEqual(result["emptyId"], "peer:")
        self.assertFalse(result["rawLeak"], "hubbot assignee must never render the raw id or 미배정")

    def test_hubbot_label_in_list_view_node_harness(self) -> None:
        render_fn = _extract_function(self.board_js, "renderBoardListTable")
        helper_fn = _extract_function(self.board_js, "boardAssigneeLabel")
        prelude = _FAKE_DOM_JS + r'''
const document = new FakeDocument();
function t(ko, en) { return String(ko); }
function text(v) { return String(v == null ? '' : v); }
function el(tag, className, content) { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = text(content); return node; }
const $ = id => document.getElementById(id);
function sortBoardTasks(tasks) { return Array.isArray(tasks) ? tasks.slice() : []; }
function persistBoardListSort() {}
function writeWorkspaceRouteHash() {}
function renderBoard() {}
function renderBoardBulkBar() {}
function resetBoardFilters() {}
function peerActivity() { return { state: 'idle' }; }
function colorForEndpoint() { return '#000000'; }
function displayName(id) { return String(id || ''); }
function boardSigText(value) { return value == null ? '' : String(value); }
function hubBotSnapshot() { return null; }
function createKubaiIcon() { return document.createElement('span'); }
function roomConfig(id) { return { id, name: '알파 봇' }; }
const selectedTaskIds = { has() { return false; }, selectAll() {}, setSelected() {} };
const boardListSort = { key: 'updated', dir: 'desc' };
const BOARD_STATUSES = [
 { id: 'queued', ko: '대기', en: 'Queued' },
 { id: 'in_progress', ko: '진행 중', en: 'In Progress' },
 { id: 'review', ko: '확인 필요', en: 'Review' },
 { id: 'done', ko: '완료', en: 'Done' },
];
const boardAssigneeFilter = '';
const boardSearchQuery = '';
const boardHighOnly = false;
const boardUnassignedOnly = false;
const boardHideDone = false;
const boardStatusFilter = '';
function moveTaskStatus() {}
const table = document.addElement('boardListTable', 'table');
'''
        scenario = r'''
const tasks = [{
 id: 9,
 title: '허브봇 업무',
 status: 'queued',
 priority: 'normal',
 assignees: ['hubbot'],
 room_id: '',
 created_at: '2026-01-01T00:00:00Z',
 updated_at: '2026-01-02T00:00:00Z',
}];
renderBoardListTable(tasks, new Map(), 1);
const pills = $('boardListTable').querySelectorAll('.task-bot-pill');
console.log(JSON.stringify({
 pillCount: pills.length,
 labels: pills.map(x => x.children.filter(c => c.nodeType === 3).map(c => c.textContent).join('')),
}));
'''
        result = _run_node_json(prelude + "\n" + helper_fn + "\n" + render_fn + "\n" + scenario)
        self.assertEqual(result["pillCount"], 1)
        self.assertEqual(result["labels"], ["허브봇"])

    def test_board_routing_line_cap_and_newline_terminated(self) -> None:
        data = BOARD_ROUTING_JS_PATH.read_bytes()
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data.decode("utf-8").splitlines()), 2495)
