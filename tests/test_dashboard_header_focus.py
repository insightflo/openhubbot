"""Web Header Focus regression tests: decluttered core top bar + grouped #moreToolsMenu popover."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"

CORE_TOP_ACTION_IDS = [
    "openMessenger",
    "toggleBoard",
    "newPeer",
    "cmdPaletteBtn",
    "globalSearchBtn",
    "moreToolsBtn",
    "mobileMenuBtn",
]

HIDDEN_DUPLICATE_TOP_ACTION_IDS = {
    "toggleSchedule",
    "toggleViewSettingsBtn",
}

MOVED_SECTION_BUTTON_IDS = {
    "mtmTitleWorkspace": [
        "todayOverviewBtn",
        "activityFeedBtn",
        "exportBriefingBtn",
        "getStartedBtn",
        "openOnboardingBtn",
        "replayTourMenuBtn",
        "openCeoInboxBtn",
        "openSharedStatesBtn",
    ],
    "mtmTitleView": [
        "toggleInstruments",
        "zenModeBtn",
        "pause",
        "quietHoursBtn",
    ],
    "mtmTitleConnect": [
        "pushToggle",
        "toggleInspector",
        "telephonyAppBtn",
        "installAppBtn",
        "updateAppBtn",
        "tokenButton",
    ],
    "mtmTitlePrefs": [
        "themeToggle",
        "langToggle",
        "reducedMotionBtn",
        "prefsExportBtn",
        "prefsImportBtn",
        "uiModeToggleBtn",
    ],
}

SIMPLE_MORE_TOOLS_IDS = [
    "getStartedBtn",
    "replayTourMenuBtn",
    "openCeoInboxBtn",
    "pushToggle",
    "toggleInspector",
    "installAppBtn",
    "themeToggle",
    "langToggle",
    "uiModeToggleBtn",
]

ADV_ONLY_MORE_TOOLS_IDS = [
    "todayOverviewBtn",
    "activityFeedBtn",
    "exportBriefingBtn",
    "openOnboardingBtn",
    "openSharedStatesBtn",
    "toggleInstruments",
    "zenModeBtn",
    "pause",
    "quietHoursBtn",
    "telephonyAppBtn",
    "updateAppBtn",
    "tokenButton",
    "reducedMotionBtn",
    "prefsExportBtn",
    "prefsImportBtn",
]

ADV_ONLY_TOP_ACTION_IDS = [
    "newPeer",
    "cmdPaletteBtn",
]

ALL_MOVED_IDS = [bid for ids in MOVED_SECTION_BUTTON_IDS.values() for bid in ids]


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _parse_hex(color_str: str) -> tuple[int, int, int]:
    c = color_str.strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{6})", c)
    if not m:
        raise AssertionError(f"Expected 6-digit hex color, got {color_str!r}")
    h = m.group(1)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _rel_lum(rgb: tuple[int, int, int]) -> float:
    def _chan(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _chan(rgb[0]) + 0.7152 * _chan(rgb[1]) + 0.0722 * _chan(rgb[2])


def _contrast(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    l1, l2 = _rel_lum(fg), _rel_lum(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _extract_css_vars(html: str, theme: str = "dark") -> dict[str, str]:
    """Extract CSS custom properties from :root (dark) and :root[data-theme="light"] (light, falling back to :root)."""

    def _collect(selector: str) -> dict[str, str]:
        pattern = re.compile(r"(?:^|[}\n;])\s*" + re.escape(selector) + r"\s*\{([^}]+)\}")
        matches = list(pattern.finditer(html))
        if not matches:
            raise AssertionError(f"CSS rule not found for theme root selector {selector!r}")
        found: dict[str, str] = {}
        for m in matches:
            for decl in re.finditer(r"(--[a-zA-Z0-9_-]+)\s*:\s*([^;}]+)", m.group(1)):
                found[decl.group(1).strip()] = decl.group(2).strip()
        return found

    vars_map = _collect(":root")
    if theme == "light":
        vars_map.update(_collect(':root[data-theme="light"]'))
    elif theme != "dark":
        raise AssertionError(f"Unsupported theme {theme!r}")
    return vars_map


def _find_matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    for idx in range(open_idx, len(text)):
        ch = text[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return idx
    raise AssertionError(f"Unclosed '(' in CSS expression: {text!r}")


def _split_var_args(inner: str) -> tuple[str, str | None]:
    depth = 0
    for idx, ch in enumerate(inner):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            return inner[:idx].strip(), inner[idx + 1 :].strip()
    return inner.strip(), None


def _resolve_css_var(value: str, css_vars: dict[str, str], _seen: frozenset[str] = frozenset()) -> str:
    """Recursively resolve CSS var(--token[, fallback]) expressions; fail loudly on unresolved or cyclic vars."""
    out = value.strip()
    while True:
        start = out.find("var(")
        if start == -1:
            return out
        open_idx = start + 3
        close_idx = _find_matching_paren(out, open_idx)
        inner = out[open_idx + 1 : close_idx]
        token, fallback = _split_var_args(inner)
        if not re.fullmatch(r"--[a-zA-Z0-9_-]+", token):
            raise AssertionError(f"Invalid CSS custom property {token!r} in {value!r}")
        if token in _seen:
            raise AssertionError(f"Circular CSS custom property reference: {token!r}")
        if token in css_vars:
            replacement = _resolve_css_var(css_vars[token], css_vars, _seen | {token})
        elif fallback is not None:
            if not fallback:
                raise AssertionError(f"Empty fallback for unresolved CSS variable {token!r} in {value!r}")
            replacement = _resolve_css_var(fallback, css_vars, _seen | {token})
        else:
            raise AssertionError(f"Unresolved CSS variable {token!r} in {value!r}")
        out = out[:start] + replacement + out[close_idx + 1 :]


def _extract_css_decl(html: str, selector: str, prop: str, *, theme: str | None = None) -> str:
    # Anchor selector start after start-of-string, '}', newline, or ';' so dark selectors
    # never match ':root[data-theme="light"] <selector>' or unrelated descendant rules.
    pattern = re.compile(r"(?:^|[}\n;])\s*" + re.escape(selector) + r"\s*\{([^}]+)\}")
    matches = list(pattern.finditer(html))
    if not matches:
        raise AssertionError(f"CSS rule not found for selector {selector!r}")
    raw: str | None = None
    for m in reversed(matches):
        decl = re.search(rf"(?:^|;)\s*{re.escape(prop)}\s*:\s*([^;}}]+)", m.group(1))
        if decl:
            raw = decl.group(1).strip()
            break
    if raw is None:
        raise AssertionError(f"Property {prop!r} not found in selector {selector!r}")
    if "var(" in raw:
        resolved_theme = theme or ("light" if ':root[data-theme="light"]' in selector else "dark")
        return _resolve_css_var(raw, _extract_css_vars(html, resolved_theme))
    return raw


class _TopActionsParser(HTMLParser):
    """Parses .top-actions structure distinguishing top-level controls vs #moreToolsMenu children."""

    VOID_TAGS = {"input", "img", "br", "hr", "meta", "link", "path", "circle", "rect", "line", "svg"}

    def __init__(self) -> None:
        super().__init__()
        self.in_top_actions = False
        self.top_actions_depth = 0
        self.in_more_menu = False
        self.more_menu_depth = 0
        self.current_section_title_id: str | None = None

        self.top_bar_buttons: list[dict[str, str]] = []
        self.menu_buttons: list[dict[str, str]] = []
        self.menu_sections: dict[str, list[str]] = {}
        self.menu_div_attrs: dict[str, str] = {}
        self.menu_inputs: list[dict[str, str]] = []
        self.all_header_ids: list[str] = []
        self.more_tools_dot_attrs: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): ("" if v is None else v) for k, v in attrs}
        classes = attr_map.get("class", "").split()
        el_id = attr_map.get("id", "")

        if not self.in_top_actions and t == "div" and "top-actions" in classes:
            self.in_top_actions = True
            self.top_actions_depth = 1
            return

        if not self.in_top_actions:
            return

        if t not in self.VOID_TAGS:
            self.top_actions_depth += 1

        if el_id:
            self.all_header_ids.append(el_id)

        if el_id == "moreToolsDot":
            self.more_tools_dot_attrs = attr_map

        if not self.in_more_menu and el_id == "moreToolsMenu":
            self.in_more_menu = True
            self.more_menu_depth = 1
            self.menu_div_attrs = attr_map
            return

        if self.in_more_menu:
            if t not in self.VOID_TAGS:
                self.more_menu_depth += 1
            if t == "div" and "mtm-title" in classes and el_id:
                self.current_section_title_id = el_id
                self.menu_sections.setdefault(el_id, [])
            elif t == "button":
                self.menu_buttons.append(attr_map)
                if self.current_section_title_id and el_id:
                    self.menu_sections[self.current_section_title_id].append(el_id)
            elif t == "input":
                self.menu_inputs.append(attr_map)
        else:
            if t == "button":
                self.top_bar_buttons.append(attr_map)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if not self.in_top_actions or t in self.VOID_TAGS:
            return

        if self.in_more_menu:
            self.more_menu_depth -= 1
            if self.more_menu_depth == 0:
                self.in_more_menu = False
                self.current_section_title_id = None

        self.top_actions_depth -= 1
        if self.top_actions_depth == 0:
            self.in_top_actions = False


class DashboardHeaderFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        parser = _TopActionsParser()
        parser.feed(cls.html)
        cls.parsed = parser

    def test_top_actions_decluttered_to_core_controls_and_single_primary_cta(self) -> None:
        top_ids = [b.get("id", "") for b in self.parsed.top_bar_buttons]
        visible_top_ids = [bid for bid in top_ids if bid not in HIDDEN_DUPLICATE_TOP_ACTION_IDS]
        self.assertLessEqual(len(visible_top_ids), 7, f"Expected <= 7 visible direct top-bar controls, got {len(visible_top_ids)}: {visible_top_ids}")
        self.assertEqual(visible_top_ids, CORE_TOP_ACTION_IDS)
        for hidden_id in HIDDEN_DUPLICATE_TOP_ACTION_IDS:
            with self.subTest(hidden_duplicate_id=hidden_id):
                self.assertIn(hidden_id, top_ids)

        # Single visual focal hierarchy: ONLY #newPeer has .primary in top bar
        primary_top = [b.get("id", "") for b in self.parsed.top_bar_buttons if "primary" in b.get("class", "").split()]
        self.assertEqual(primary_top, ["newPeer"])

        # Every top bar button has a meaningful non-empty aria-label
        for btn in self.parsed.top_bar_buttons:
            with self.subTest(top_button_id=btn.get("id")):
                self.assertTrue(btn.get("aria-label", "").strip(), f"Missing aria-label on #{btn.get('id')}")

    def test_more_tools_menu_contains_all_24_grouped_buttons_with_aria_and_no_duplicates(self) -> None:
        menu_ids = [b.get("id", "") for b in self.parsed.menu_buttons]
        self.assertEqual(len(menu_ids), 24, f"Expected 24 moved buttons in #moreToolsMenu, got {len(menu_ids)}")
        self.assertEqual(menu_ids, ALL_MOVED_IDS)

        # Zero duplicate IDs inside .top-actions
        self.assertEqual(len(self.parsed.all_header_ids), len(set(self.parsed.all_header_ids)))

        # 4 grouped sections match spec exactly
        self.assertEqual(list(self.parsed.menu_sections.keys()), list(MOVED_SECTION_BUTTON_IDS.keys()))
        for sec_id, expected_ids in MOVED_SECTION_BUTTON_IDS.items():
            with self.subTest(section=sec_id):
                self.assertEqual(self.parsed.menu_sections[sec_id], expected_ids)

        # Every moved button has a non-empty aria-label
        for btn in self.parsed.menu_buttons:
            with self.subTest(moved_button_id=btn.get("id")):
                self.assertTrue(btn.get("aria-label", "").strip(), f"Missing aria-label on #{btn.get('id')}")

        # Hidden prefsImportInput preserved inside #moreToolsMenu
        input_ids = [i.get("id", "") for i in self.parsed.menu_inputs]
        self.assertIn("prefsImportInput", input_ids)

        # Hard invariant: telephonyAppBtn strictly before installAppBtn in file order
        self.assertLess(
            self.html.index('id="telephonyAppBtn"'),
            self.html.index('id="installAppBtn"'),
        )

    def test_more_tools_aria_contract_dialog_role_dot_and_i18n_sync(self) -> None:
        trigger = next(b for b in self.parsed.top_bar_buttons if b.get("id") == "moreToolsBtn")
        self.assertEqual(trigger.get("aria-haspopup"), "dialog")
        self.assertEqual(trigger.get("aria-expanded"), "false")
        self.assertEqual(trigger.get("aria-controls"), "moreToolsMenu")
        self.assertTrue(trigger.get("aria-label", "").strip())

        self.assertIsNotNone(self.parsed.more_tools_dot_attrs)
        assert self.parsed.more_tools_dot_attrs is not None
        self.assertIn("hidden", self.parsed.more_tools_dot_attrs)

        self.assertEqual(self.parsed.menu_div_attrs.get("role"), "dialog")
        self.assertIn("hidden", self.parsed.menu_div_attrs)
        self.assertTrue(self.parsed.menu_div_attrs.get("aria-label", "").strip())

        # JS behavior & focus restore wiring
        for symbol in (
            "function resolveHeaderFocusAnchor(",
            "function syncMoreToolsDot(",
            "function openMoreToolsMenu(",
            "function closeMoreToolsMenu(",
            "function toggleMoreToolsMenu(",
            "MORE_TOOLS_AUTOCLOSE_IDS",
        ):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, self.html)

        # KO/EN sync inside applyStaticLang
        lang_start = self.html.index("function applyStaticLang()")
        lang_end = self.html.index("function applyTheme(", lang_start)
        lang_block = self.html[lang_start:lang_end]
        for expected in (
            "setTxt('#moreToolsBtnLabel', '더보기', 'More')",
            "setAria('moreToolsBtn', '도구 더보기', 'More tools')",
            "setAria('moreToolsMenu', '도구 더보기', 'More tools')",
            "setTxt('#mtmTitleWorkspace', '브리핑 · 시작', 'Workspace & Guide')",
            "setTxt('#mtmTitleView', '화면 · 집중', 'View & Focus')",
            "setTxt('#mtmTitleConnect', '연동 · 알림', 'Connect & Alerts')",
            "setTxt('#mtmTitlePrefs', '환경설정', 'Preferences')",
        ):
            with self.subTest(i18n=expected):
                self.assertIn(expected, lang_block)

    def test_security_scripts_transitions_z_index_and_wcag_aa_contrast(self) -> None:
        # Zero banned security patterns
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "state.peers", "eval(", "new Function"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.html)

        # Exactly 2 inline scripts passing node --check
        scripts = _extract_scripts(self.html)
        self.assertEqual(len(scripts), 2, f"Expected exactly 2 inline scripts, found {len(scripts)}")
        node = shutil.which("node")
        if node is not None:
            for idx, script in enumerate(scripts):
                with self.subTest(script=idx):
                    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                        fh.write(script)
                        fh.flush()
                        proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True)
                        self.assertEqual(proc.returncode, 0, f"script[{idx}] failed node --check: {proc.stderr}")

        # Header focus CSS checks: fixed --z-popover scale, compositor-only transitions <= 180ms, reduced-motion
        hf_start = self.html.index("/* --- Web Header Focus:")
        hf_end = self.html.index("</style>", hf_start)
        hf_css = self.html[hf_start:hf_end]
        self.assertIn("z-index:var(--z-popover)", hf_css)
        self.assertIn("prefers-reduced-motion: reduce", hf_css)
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", hf_css):
            val = m.group(1)
            self.assertNotRegex(val, r"\b(width|height|left|right|top|bottom|margin|padding|all|background|color|border)\b")
            for ms in re.finditer(r"(\d+)ms", val):
                self.assertLessEqual(int(ms.group(1)), 180)

        # WCAG AA >= 4.5:1 in BOTH dark and light themes
        contrast_pairs = [
            (".more-tools-btn", "color", "background"),
            (':root[data-theme="light"] .more-tools-btn', "color", "background"),
            ('.more-tools-btn[aria-expanded="true"]', "color", "background"),
            (':root[data-theme="light"] .more-tools-btn[aria-expanded="true"]', "color", "background"),
            (".more-tools-menu", "color", "background"),
            (':root[data-theme="light"] .more-tools-menu', "color", "background"),
            (".mtm-title", "color", "background"),
            (':root[data-theme="light"] .mtm-title', "color", "background"),
            (".more-tools-menu button", "color", "background"),
            (':root[data-theme="light"] .more-tools-menu button', "color", "background"),
            ('.more-tools-menu button[aria-pressed="true"]', "color", "background"),
            (':root[data-theme="light"] .more-tools-menu button[aria-pressed="true"]', "color", "background"),
            (".get-started-btn", "color", "background"),
            (':root[data-theme="light"] .get-started-btn', "color", "background"),
            (".simple-pending-pill", "color", "background"),
            (':root[data-theme="light"] .simple-pending-pill', "color", "background"),
        ]
        for sel, fg_p, bg_p in contrast_pairs:
            with self.subTest(selector=sel):
                fg = _parse_hex(_extract_css_decl(self.html, sel, fg_p))
                bg = _parse_hex(_extract_css_decl(self.html, sel, bg_p))
                ratio = _contrast(fg, bg)
                self.assertGreaterEqual(ratio, 4.5, f"{sel} contrast {ratio:.2f}:1 < 4.5:1")

        # Kubai popover card overrides (var(--ktm-tools-muted) / var(--text) over var(--kub-pop-bg)) in dark & light
        self.assertEqual(
            _extract_css_decl(self.html, ".more-tools-menu.kub-pop-card .mtm-title", "background"),
            "transparent",
        )
        for theme in ("dark", "light"):
            with self.subTest(kubai_theme=theme, element=".more-tools-menu.kub-pop-card .mtm-title"):
                fg = _parse_hex(
                    _extract_css_decl(self.html, ".more-tools-menu.kub-pop-card .mtm-title", "color", theme=theme)
                )
                bg = _parse_hex(
                    _extract_css_decl(self.html, ".more-tools-menu.kub-pop-card", "background", theme=theme)
                )
                ratio = _contrast(fg, bg)
                self.assertGreaterEqual(
                    ratio, 4.5, f"{theme} .more-tools-menu.kub-pop-card .mtm-title contrast {ratio:.2f}:1 < 4.5:1"
                )
            with self.subTest(kubai_theme=theme, element=".kub-pop-card"):
                fg = _parse_hex(_extract_css_decl(self.html, ".kub-pop-card", "color", theme=theme))
                bg = _parse_hex(
                    _extract_css_decl(self.html, ".more-tools-menu.kub-pop-card", "background", theme=theme)
                )
                ratio = _contrast(fg, bg)
                self.assertGreaterEqual(ratio, 4.5, f"{theme} .kub-pop-card contrast {ratio:.2f}:1 < 4.5:1")

    def test_progressive_disclosure_ui_mode_pill_and_collapsed_ledger(self) -> None:
        # 1. Early boot script initializes peers_bridge.uiMode defaulting to 'simple' inside try/catch
        scripts = _extract_scripts(self.html)
        self.assertIn("peers_bridge.uiMode", scripts[0])
        self.assertIn("dataset.uiMode", scripts[0])
        self.assertIn("html[data-ui-mode=\"simple\"] .ui-adv-only{display:none!important}", self.html)

        # 2. Top bar .ui-adv-only tagging: exact 2 operator buttons hidden in simple mode
        top_adv = [b.get("id", "") for b in self.parsed.top_bar_buttons if "ui-adv-only" in b.get("class", "").split()]
        self.assertEqual(top_adv, ADV_ONLY_TOP_ACTION_IDS)

        # 3. #moreToolsMenu .ui-adv-only tagging: exact 15 operator + 9 simple = 24 total
        # (#toggleInspector moved to the always-visible 연동 · 알림 section;
        #  #todayOverviewBtn collapsed behind the unified Inbox switcher tabs in PR-7b)
        menu_adv = [b.get("id", "") for b in self.parsed.menu_buttons if "ui-adv-only" in b.get("class", "").split()]
        menu_simple = [b.get("id", "") for b in self.parsed.menu_buttons if "ui-adv-only" not in b.get("class", "").split()]
        self.assertEqual(len(menu_adv), 15)
        self.assertEqual(menu_adv, ADV_ONLY_MORE_TOOLS_IDS)
        self.assertEqual(len(menu_simple), 9)
        self.assertEqual(menu_simple, SIMPLE_MORE_TOOLS_IDS)
        self.assertRegex(
            self.html,
            r'<div class="mtm-section ui-adv-only">\s*<div id="mtmTitleView"',
            "mtmTitleView section wrapper must carry .ui-adv-only so empty section hides in simple mode",
        )

        # 4. #uiModeToggleBtn contracts: outside MORE_TOOLS_AUTOCLOSE_IDS, aria-pressed="false", valid KUB_ICONS key
        autoclose_m = re.search(r"const MORE_TOOLS_AUTOCLOSE_IDS = new Set\(\[([\s\S]*?)\]\);", self.html)
        self.assertIsNotNone(autoclose_m)
        assert autoclose_m is not None
        self.assertNotIn("uiModeToggleBtn", autoclose_m.group(1))
        ui_btn = next(b for b in self.parsed.menu_buttons if b.get("id") == "uiModeToggleBtn")
        self.assertEqual(ui_btn.get("aria-pressed"), "false")
        self.assertNotIn('data-kub-ico="sliders"', self.html)
        self.assertIn('id="uiModeToggleBtn"', self.html)
        self.assertRegex(
            self.html,
            r'id="uiModeToggleBtn"[^>]*><span class="kub-ico-slot" data-kub-ico="swap"[^>]*></span><span id="uiModeToggleLabel" class="btn-lbl kub-lbl">',
        )

        # 5. Command Palette toggle action wired
        self.assertIn("id: 'act:toggle-ui-mode'", self.html)
        self.assertIn("t('기본/고급 모드 전환', 'Switch Simple / Advanced mode')", self.html)

        # 6. #simplePendingPill strictly OUTSIDE .top-actions, inside .topline, hidden by default
        self.assertNotIn("simplePendingPill", self.parsed.all_header_ids)
        topline_start = self.html.index('<div class="topline">')
        top_actions_start = self.html.index('<div class="group top-actions">', topline_start)
        before_actions = self.html[topline_start:top_actions_start]
        self.assertIn('id="simplePendingPill"', before_actions)
        self.assertRegex(before_actions, r'<button[^>]*id="simplePendingPill"[^>]*\bhidden\b')
        self.assertIn('data-kub-ico="inbox"', before_actions)

        # 7. Node behavioral check: localStorage throwing fallback, uiMode toggle, pending pill, collapsed ledger default
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for uiMode behavioral tests")

        block_start = self.html.index("// --- Web Progressive Disclosure:")
        block_end = self.html.index("// --- HubBot UI helpers (start) ---", block_start)
        ui_mode_src = self.html[block_start:block_end]

        ledger_start = self.html.index("function getSchedLedgerState()")
        ledger_end = self.html.index("function renderSchedLedgerStrip()", ledger_start)
        ledger_src = self.html[ledger_start:ledger_end]

        inbox_badge_start = self.html.index("function updateCeoInboxBadge(counts)")
        inbox_badge_end = self.html.index("function syncCeoInboxText()", inbox_badge_start)
        inbox_badge_src = self.html[inbox_badge_start:inbox_badge_end]

        js = (
            r"""
let lang = 'ko';
const t = (ko, en) => (lang === 'ko' ? ko : en);
const num = value => Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0;
const byId = {};
function makeEl(id) {
 const attrs = {};
 const children = [];
 return {
  id,
  hidden: false,
  dataset: {},
  title: '',
  textContent: '',
  attrs,
  children,
  setAttribute(k, v) { attrs[k] = String(v); },
  getAttribute(k) { return k in attrs ? attrs[k] : null; },
  addEventListener() {},
  querySelector(sel) {
   if (sel === '.kub-lbl') return children.find(c => c.cls === 'kub-lbl') || null;
   return null;
  },
 };
}
const uiBtn = makeEl('uiModeToggleBtn');
const uiSlot = { cls: 'kub-ico-slot', svg: true };
const uiLbl = { cls: 'kub-lbl', textContent: '고급 도구: 끔' };
uiBtn.children.push(uiSlot, uiLbl);
byId.uiModeToggleBtn = uiBtn;

const pill = makeEl('simplePendingPill');
pill.hidden = true;
const pillLbl = makeEl('simplePendingPillLabel');
const pillShort = makeEl('simplePendingPillShort');
byId.simplePendingPill = pill;
byId.simplePendingPillLabel = pillLbl;
byId.simplePendingPillShort = pillShort;

const ceoBadge = makeEl('ceoInboxBadge');
ceoBadge.hidden = true;
const openInboxBtn = makeEl('openCeoInboxBtn');
byId.ceoInboxBadge = ceoBadge;
byId.openCeoInboxBtn = openInboxBtn;

let ceoInboxState = { data: null };
let displayed = { approvals: [{ status: 'pending' }, { status: 'pending' }] };

const $ = id => byId[id] || null;
const document = { documentElement: { dataset: {} } };
let storageThrows = true;
const store = {};
const localStorage = {
 getItem(k) { if (storageThrows) throw new Error('blocked'); return k in store ? store[k] : null; },
 setItem(k, v) { if (storageThrows) throw new Error('blocked'); store[k] = String(v); },
};
let schedLedgerState;
"""
            + "\n"
            + ui_mode_src
            + "\n"
            + ledger_src
            + "\n"
            + inbox_badge_src
            + r"""
const fallbackMode = getUiMode();
const fallbackLedger = schedLedgerExpanded();

storageThrows = false;
setUiMode('simple', true);
syncSimplePendingPill(0);
const simpleZeroHidden = pill.hidden;
syncSimplePendingPill(3);
const simpleThreeHidden = pill.hidden;
const simpleKoLbl = uiLbl.textContent;
const simpleLedger = schedLedgerExpanded();

setUiMode('advanced', true);
const advThreeHidden = pill.hidden;
const advPressed = uiBtn.getAttribute('aria-pressed');
const advKoLbl = uiLbl.textContent;
const advLedger = schedLedgerExpanded();

lang = 'en';
syncUiModeUi();
const advEnLbl = uiLbl.textContent;
setUiMode('simple', true);
syncSimplePendingPill(2);
const simpleEnLbl = uiLbl.textContent;
const simpleEnPill = pillLbl.textContent;

store.schedLedgerExpanded = '1';
const explicitExpandedInSimple = schedLedgerExpanded();

// Behavioral check: #simplePendingPill strictly counts decide + unblock, never respond or #ceoInboxBadge / displayed.approvals
lang = 'ko';
setUiMode('simple', true);
ceoInboxState = { data: { counts: { decide: 0, unblock: 0, respond: 50, total_action: 50 } } };
updateCeoInboxBadge(ceoInboxState.data.counts);
const respondOnlyBadge = ceoBadge.textContent;
const respondOnlyBadgeHidden = ceoBadge.hidden;
const respondOnlyPillHidden = pill.hidden;
const respondOnlyPillCount = pill.dataset.count;

// No-arg syncSimplePendingPill() and syncUiModeUi() must NOT leak #ceoInboxBadge ("50") or displayed.approvals
syncSimplePendingPill();
const respondOnlyNoArgHidden = pill.hidden;
const respondOnlyNoArgCount = pill.dataset.count;
ceoInboxState = { data: null };
syncUiModeUi();
const noDataNoArgHidden = pill.hidden;
const noDataNoArgCount = pill.dataset.count;

// decide=2, unblock=1, respond=50 (legacy payload without canonical_ceo_total) -> pill shows 3 (KO + EN), badge shows 53
ceoInboxState = { data: { counts: { decide: 2, unblock: 1, respond: 50, total_action: 53 } } };
updateCeoInboxBadge(ceoInboxState.data.counts);
const decideUnblockBadge = ceoBadge.textContent;
const decideUnblockHidden = pill.hidden;
const decideUnblockCount = pill.dataset.count;
const decideUnblockKoLbl = pillLbl.textContent;
const decideUnblockShort = pillShort.textContent;
lang = 'en';
syncSimplePendingPill();
const decideUnblockEnLbl = pillLbl.textContent;
const decideUnblockEnAria = pill.getAttribute('aria-label');

// Issue #541: when canonical_ceo_total is present (e.g. unblock=7 overdue tasks/schedules, canonical_ceo_total=1),
// #simplePendingPill strictly displays canonical_ceo_total (1, NOT 7) and hides when canonical_ceo_total===0
lang = 'ko';
ceoInboxState = { data: { canonical_ceo_total: 1, counts: { decide: 0, unblock: 7, respond: 4, total_action: 11, canonical_ceo_total: 1 } } };
updateCeoInboxBadge(ceoInboxState.data.counts);
const canonicalOneHidden = pill.hidden;
const canonicalOneCount = pill.dataset.count;
const canonicalOneKoLbl = pillLbl.textContent;
ceoInboxState = { data: { canonical_ceo_total: 0, counts: { decide: 0, unblock: 7, respond: 4, total_action: 11, canonical_ceo_total: 0 } } };
updateCeoInboxBadge(ceoInboxState.data.counts);
const canonicalZeroHidden = pill.hidden;
const canonicalZeroCount = pill.dataset.count;

console.log(JSON.stringify({
 fallbackMode,
 fallbackLedger,
 simpleZeroHidden,
 simpleThreeHidden,
 simpleKoLbl,
 simpleLedger,
 advThreeHidden,
 advPressed,
 advKoLbl,
 advLedger,
 advEnLbl,
 simpleEnLbl,
 simpleEnPill,
 explicitExpandedInSimple,
 slotIntact: uiBtn.children[0] === uiSlot,
 respondOnlyBadge,
 respondOnlyBadgeHidden,
 respondOnlyPillHidden,
 respondOnlyPillCount,
 respondOnlyNoArgHidden,
 respondOnlyNoArgCount,
 noDataNoArgHidden,
 noDataNoArgCount,
 decideUnblockBadge,
 decideUnblockHidden,
 decideUnblockCount,
 decideUnblockKoLbl,
 decideUnblockShort,
 decideUnblockEnLbl,
 decideUnblockEnAria,
 canonicalOneHidden,
 canonicalOneCount,
 canonicalOneKoLbl,
 canonicalZeroHidden,
 canonicalZeroCount,
}));
"""
        )
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
            fh.write(js)
            fh.flush()
            proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"Node uiMode test failed:\n{proc.stderr}")
        import json as _json
        res = _json.loads(proc.stdout)
        self.assertEqual(res["fallbackMode"], "simple")
        self.assertFalse(res["fallbackLedger"])
        self.assertTrue(res["simpleZeroHidden"])
        self.assertFalse(res["simpleThreeHidden"])
        self.assertEqual(res["simpleKoLbl"], "고급 도구: 끔")
        self.assertFalse(res["simpleLedger"])
        self.assertTrue(res["advThreeHidden"])
        self.assertEqual(res["advPressed"], "true")
        self.assertEqual(res["advKoLbl"], "고급 도구: 켬")
        self.assertTrue(res["advLedger"])
        self.assertEqual(res["advEnLbl"], "Advanced tools: On")
        self.assertNotRegex(res["advEnLbl"], r"[가-힣]")
        self.assertEqual(res["simpleEnLbl"], "Advanced tools: Off")
        self.assertNotRegex(res["simpleEnLbl"], r"[가-힣]")
        self.assertEqual(res["simpleEnPill"], "2 decisions needed")
        self.assertNotRegex(res["simpleEnPill"], r"[가-힣]")
        self.assertTrue(res["explicitExpandedInSimple"])
        self.assertTrue(res["slotIntact"])

        # Strict decide + unblock fallback scoping assertions (legacy payloads without canonical_ceo_total)
        self.assertEqual(res["respondOnlyBadge"], "50")
        self.assertFalse(res["respondOnlyBadgeHidden"])
        self.assertTrue(res["respondOnlyPillHidden"])
        self.assertEqual(res["respondOnlyPillCount"], "0")
        self.assertTrue(res["respondOnlyNoArgHidden"])
        self.assertEqual(res["respondOnlyNoArgCount"], "0")
        self.assertTrue(res["noDataNoArgHidden"])
        self.assertEqual(res["noDataNoArgCount"], "0")
        self.assertEqual(res["decideUnblockBadge"], "53")
        self.assertFalse(res["decideUnblockHidden"])
        self.assertEqual(res["decideUnblockCount"], "3")
        self.assertEqual(res["decideUnblockKoLbl"], "결정 필요 3건")
        self.assertEqual(res["decideUnblockShort"], "3")
        self.assertEqual(res["decideUnblockEnLbl"], "3 decisions needed")
        self.assertNotRegex(res["decideUnblockEnLbl"], r"[가-힣]")
        self.assertNotRegex(res["decideUnblockEnAria"], r"[가-힣]")

        # Issue #541: canonical_ceo_total SSOT takes precedence over legacy unblock count
        self.assertFalse(res["canonicalOneHidden"])
        self.assertEqual(res["canonicalOneCount"], "1")
        self.assertEqual(res["canonicalOneKoLbl"], "결정 필요 1건")
        self.assertTrue(res["canonicalZeroHidden"])
        self.assertEqual(res["canonicalZeroCount"], "0")

    def test_css_var_resolver_handles_recursion_fallbacks_and_fails_loudly(self) -> None:
        sample_css = (
            ":root{--base:#112233;--alias:var(--base);--only-root:#aabbcc;--loop-a:var(--loop-b);--loop-b:var(--loop-a)}\n"
            ':root[data-theme="light"]{--base:#ddeeff}\n'
            ".sample{color:var(--alias);background:var(--missing, var(--only-root, #000000))}\n"
        )
        self.assertEqual(_extract_css_decl(sample_css, ".sample", "color", theme="dark"), "#112233")
        self.assertEqual(_extract_css_decl(sample_css, ".sample", "color", theme="light"), "#ddeeff")
        self.assertEqual(_extract_css_decl(sample_css, ".sample", "background", theme="light"), "#aabbcc")
        self.assertEqual(_resolve_css_var("var(--nope, #123456)", {}), "#123456")
        with self.assertRaises(AssertionError):
            _resolve_css_var("var(--unresolved-token)", _extract_css_vars(sample_css, "dark"))
        with self.assertRaises(AssertionError):
            _resolve_css_var("var(--loop-a)", _extract_css_vars(sample_css, "dark"))


if __name__ == "__main__":
    unittest.main()
