"""Web Hybrid Bot-First UI tests (cute/clean polish, rail removed).

Covers the CEO-approved state of ``dashboard.html`` after removing the
face-only Live Bots rail (per CEO feedback: face-only avatars are not
recognizable; the named room list is the canonical navigation):
1. Static invariants: module wiring (32 modular sources), the rail module
   / include / CSS / runtime markers are fully absent, zero HTML-string
   sinks / ``eval`` / ``state.peers``, and the cute/clean menu polish
   keeping every existing DOM id intact.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
TEMPLATE_PATH = ROOT / "web" / "dashboard" / "index.template.html"
RAIL_MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "34-messenger-live-bots-rail.js"
HYBRID_CSS_PATH = ROOT / "web" / "dashboard" / "styles" / "36-hybrid-bot-ui.css"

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
        self.assertEqual(self.template.count("<!-- @include"), 32, "template must wire exactly 32 include directives")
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

    def test_module_wiring_32_modules(self) -> None:
        modules: list[Path] = []
        for subdir in MODULE_DIRS:
            directory = ROOT / "web" / "dashboard" / subdir
            self.assertTrue(directory.is_dir(), f"missing module directory: {directory}")
            modules.extend(sorted(p for p in directory.iterdir() if p.is_file()))
        self.assertEqual(len(modules), 32, f"expected 32 modular sources, found {len(modules)}")
        data = HYBRID_CSS_PATH.read_bytes()
        self.assertTrue(data, "36-hybrid-bot-ui.css is empty")
        self.assertTrue(data.endswith(b"\n"), "36-hybrid-bot-ui.css must end with a newline")

    def test_css_zero_layout_transitions_no_hover_no_blur(self) -> None:
        css = self.hybrid_css
        transitions = re.findall(r"transition\s*:\s*([^;}]+)", css)
        for declaration in transitions:
            self.assertTrue(declaration.strip().startswith("none"))
        self.assertNotIn("transition:all", css.replace(" ", ""))
        self.assertNotIn("will-change", css)
        self.assertNotIn("blur(", css)
        self.assertNotRegex(css, r":hover")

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
        t_end = self.html.index('<div id="ktmChips"', t_start)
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

    def test_mobile_more_rooms_button_in_side_head(self) -> None:
        # CEO feedback: mobile web top strip shows only HubBot + pinned rooms; the
        # "\ub354\ubcf4\uae30" button opens the full vertical room list.
        btn = re.search(r'<button[^>]*id="ktmMobileMoreRoomsBtn"[^>]*>\s*\ub354\ubcf4\uae30\s*</button>', self.html)
        self.assertIsNotNone(btn)
        assert btn is not None
        self.assertIn('class="ktm-mobile-more-rooms-btn"', btn.group(0))
        self.assertIn('aria-expanded="false"', btn.group(0))
        self.assertIn('aria-controls="ktmRoomList"', btn.group(0))
        self.assertIn('title="\uc804\uccb4 \ub300\ud654\ubc29 \ubaa9\ub85d \uc5f4\uae30"', btn.group(0))
        head_start = self.html.index('<header class="ktm-side-head">')
        head_end = self.html.index('</header>', head_start)
        head_block = self.html[head_start:head_end]
        self.assertIn('id="ktmNewGroup"', head_block)
        self.assertLess(head_block.index('id="ktmNewGroup"'), head_block.index('id="ktmMobileMoreRoomsBtn"'))

    def test_hidden_toggle_button_in_sidebar_filters(self) -> None:
        btn = re.search(r'<button[^>]*id="ktmHiddenToggleBtn"[^>]*>\s*\uc228\uae40 OFF\s*</button>', self.html)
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
        # localStorage-backed \uc228\uae40 ON/OFF toggle, default off.
        self.assertIn("localStorage.getItem('peers_bridge.showHiddenRooms') === '1'", self.html)
        self.assertIn("localStorage.setItem('peers_bridge.showHiddenRooms', showHiddenRooms ? '1' : '0')", self.html)
        self.assertIn('btn.setAttribute(\'aria-pressed\', String(showHiddenRooms));', self.html)
        self.assertIn("t('\uc228\uae40 ON', 'Hidden ON')", self.html)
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


if __name__ == "__main__":
    unittest.main()
