"""Web Hybrid Bot-First UI tests (Track 3 — Live Bots rail + cute/clean polish).

Covers the CEO-approved Hybrid Bot-First UI surfaces in ``dashboard.html``:
1. Static invariants: module wiring (33 modular sources, 2 include directives
   added to ``index.template.html``), zero HTML-string sinks / ``eval`` /
   ``state.peers``, zero layout-property transitions (only
   opacity/transform/background-color/border-color/box-shadow <= 180ms),
   ``:hover`` strictly inside ``@media (hover: hover)``, KO/EN parity, WCAG AA
   contrast in both themes, and the cute/clean menu polish keeping every
   existing DOM id intact.
2. Bun + linkedom behavioral tests for the new column-0 helpers in
   ``js/34-messenger-live-bots-rail.js``: the live-bots rail model (HubBot
   first, working/online/idle ranking, offline/human exclusion), the
   dynamically mounted ``#ktmLiveBotsRail`` DOM (role/aria/1-line alias/status
   ring), click routing to ``direct:<bot_id>`` via ``openMessengerRoom()``,
   the active-room ``aria-current`` highlight, and the sidebar render bridge.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
TEMPLATE_PATH = ROOT / "web" / "dashboard" / "index.template.html"
RAIL_MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "34-messenger-live-bots-rail.js"
HYBRID_CSS_PATH = ROOT / "web" / "dashboard" / "styles" / "36-hybrid-bot-ui.css"

RAIL_JS_START = "// --- Hybrid Bot-First UI: Top Live Bots Presence Rail (#ktmLiveBotsRail) (start) ---"
RAIL_JS_END = "// --- Hybrid Bot-First UI: Top Live Bots Presence Rail (#ktmLiveBotsRail) (end) ---"
HYBRID_CSS_MARKER = "/* --- Hybrid Bot-First UI: Live Bots Presence Rail + Cute/Clean Menu Polish --- */"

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
ALLOWED_TRANSITION_PROPS = {"opacity", "transform", "background-color", "border-color", "box-shadow"}

RAIL_PURE_FUNCTIONS = (
    "ktmLiveBotsStatusLabel",
    "ktmLiveBotsStateRank",
    "ktmLiveBotsStateForActivity",
    "ktmLiveBotsInitial",
    "buildKtmLiveBotsRailModel",
    "buildKtmLiveBotsRailButton",
    "ensureKtmLiveBotsRailMounted",
    "renderKtmLiveBotsRail",
    "installKtmLiveBotsRailBridge",
)


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_style_css(html: str) -> str:
    m = re.search(r"<style>([\s\S]*?)</style>", html, re.IGNORECASE)
    assert m is not None, "dashboard.html lost its <style> block"
    return m.group(1)


def _extract_rail_js(html: str) -> str:
    start = html.index(RAIL_JS_START)
    end = html.index(RAIL_JS_END, start) + len(RAIL_JS_END)
    return html[start:end]


def _extract_hybrid_css(html: str) -> str:
    start = html.index(HYBRID_CSS_MARKER)
    end = html.index("</style>", start)
    return html[start:end]


def _extract_top_level_function(source: str, name: str) -> str:
    lines = source.split("\n")
    starts = [i for i, line in enumerate(lines) if line.startswith(f"function {name}(")]
    if len(starts) != 1:
        raise AssertionError(f"expected exactly one column-0 definition of {name}, found {len(starts)}")
    start = starts[0]
    end = start + 1
    while end < len(lines) and lines[end] != "}":
        end += 1
    if end >= len(lines):
        raise AssertionError(f"could not locate column-0 closing brace for {name}")
    return "\n".join(lines[start : end + 1])


def _parse_hex(color_str: str) -> tuple[int, int, int]:
    h = color_str.strip().lstrip("#")
    if len(h) != 6:
        raise AssertionError(f"Expected 6-digit hex color, got {color_str!r}")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _contrast(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    def _lum(rgb: tuple[int, int, int]) -> float:
        def _c(v: int) -> float:
            s = v / 255.0
            return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

        return 0.2126 * _c(rgb[0]) + 0.7152 * _c(rgb[1]) + 0.0722 * _c(rgb[2])

    l1, l2 = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _parse_root_vars(rule_body: str) -> dict[str, str]:
    return {
        m.group(1)[2:]: m.group(2).strip()
        for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})(?![0-9a-fA-F])", rule_body)
    }


def _linkedom_path() -> Path | None:
    candidates = [
        ROOT / "node_modules" / "linkedom",
        Path.home() / ".bun" / "install" / "global" / "node_modules" / "linkedom",
    ]
    bun_install = os.environ.get("BUN_INSTALL")
    if bun_install:
        candidates.append(Path(bun_install) / "install" / "global" / "node_modules" / "linkedom")
    for cand in candidates:
        if (cand / "esm" / "index.js").exists():
            return cand
    return None


def _run_bun_json(js_body: str) -> dict:
    bun = shutil.which("bun")
    if bun is None:
        raise unittest.SkipTest("bun is required for live bots rail behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


def _build_rail_harness(html: str, body: str, lang: str = "ko") -> str:
    linkedom = _linkedom_path()
    if linkedom is None:
        raise unittest.SkipTest("linkedom is required for live bots rail behavior tests")
    sidebar_markup = (
        '<aside class="ktm-sidebar">'
        '<div id="ktmSideTools"></div>'
        '<div id="ktmGroupEditor" hidden></div>'
        '<div id="ktmRoomList" class="ktm-room-list"></div>'
        "</aside>"
    )
    parts = [
        f"import {{ parseHTML }} from '{(linkedom / 'esm' / 'index.js').as_posix()}';",
        f"const page = parseHTML({json.dumps('<!doctype html><html><body>' + sidebar_markup + '</body></html>')});",
        "const document = page.document;",
        f"let lang = {json.dumps(lang)};",
        "const t = (ko, en) => lang === 'en' ? en : ko;",
        "const $ = id => document.getElementById(id);",
        "const text = value => value == null ? '' : String(value);",
        "const el = (tag, className, content) => { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = text(content); return node; };",
        "let activeRoomId = 'all';",
        "const HUBBOT_ROOM_ID = 'direct:hubbot';",
        "const peerList = "
        + json.dumps(
            [
                {"id": "me", "role": "human", "alias": "Me", "status": "online"},
                {"id": "bot-alpha", "role": "bot", "alias": "AlphaBot", "status": "online", "activity": "working"},
                {"id": "bot-beta", "role": "bot", "alias": "BetaBot", "status": "online"},
                {"id": "bot-gamma", "role": "bot", "alias": "GammaBot", "status": "online", "presence_reason": "awaiting_input"},
                {"id": "bot-delta", "role": "bot", "alias": "DeltaBot", "status": "offline"},
            ]
        )
        + ";",
        "const peers = () => peerList;",
        "const botPeers = () => peers().filter(p => p.role === 'bot');",
        "const online = p => p.status === 'online';",
        "const peerLabel = p => p.alias || p.id;",
        "const peerActivity = p => {"
        " if (p.activity === 'working') return { state: 'working', label: 'W', detail: '', since: 0, explicit: true };"
        " if (p.presence_reason) return { state: 'idle', label: '', detail: '', since: 0, presence_reason: p.presence_reason, presence: true };"
        " return { state: 'idle', label: '', detail: '', since: 0 };"
        "};",
        "let hubbotRaw = { display_name: '허브봇', activity: 'working', online: true };",
        "const hubBotSnapshot = () => hubbotRaw;",
        "const hubBotPeer = hb => ({ id: 'hubbot', kind: 'hubbot', role: 'hubbot', alias: hb.display_name, name: hb.display_name, status: 'online', activity: hb.activity });",
        "const deriveHubBotPresenceReason = () => '';",
        "const createBotAvatarEl = (peer, size, opts) => { const node = document.createElement('span'); node.className = 'bot-av bot-av--sm'; return node; };",
        "const openedRooms = [];",
        "const openMessengerRoom = roomId => { openedRooms.push(roomId); activeRoomId = roomId; };",
        "let baseSidebarCalls = 0;",
        "function renderMessengerSidebar() { baseSidebarCalls++; }",
    ]
    rail_js = _extract_rail_js(html)
    for fn_name in RAIL_PURE_FUNCTIONS:
        parts.append(_extract_top_level_function(rail_js, fn_name))
    parts.append("if (typeof renderMessengerSidebar === 'function') installKtmLiveBotsRailBridge();")
    parts.append(body)
    return "\n\n".join(parts)


class HybridBotUiStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.rail_js = _extract_rail_js(cls.html)
        cls.hybrid_css = _extract_hybrid_css(cls.html)
        cls.template = TEMPLATE_PATH.read_text(encoding="utf-8")

    def test_two_scripts_node_check_zero_forbidden_tokens(self) -> None:
        for bad in FORBIDDEN_TOKENS:
            with self.subTest(forbidden=bad):
                self.assertNotIn(bad, self.html)
        scripts = _extract_scripts(self.html)
        self.assertEqual(len(scripts), 2, f"Expected exactly 2 inline <script> tags, got {len(scripts)}")
        node = shutil.which("node")
        if node is not None:
            for idx, script in enumerate(scripts):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, f"Inline script #{idx} failed node --check:\n{proc.stderr}")
        self.assertIn(RAIL_JS_START, self.rail_js)
        self.assertIn(RAIL_JS_END, self.rail_js)
        # The rail module lives inside the second (main) script, before the IIFE closes.
        self.assertLess(self.html.index(RAIL_JS_END), self.html.rindex("})();"))

    def test_module_wiring_33_modules_and_include_order(self) -> None:
        template = self.template
        css_35 = template.index("<!-- @include styles/35-bot-panel-trace.css -->")
        css_36 = template.index("<!-- @include styles/36-hybrid-bot-ui.css -->")
        self.assertLess(css_35, css_36, "36-hybrid-bot-ui.css must include right after 35-bot-panel-trace.css")
        js_33 = template.index("<!-- @include js/33-messenger-bot-panel-trace.js -->")
        js_34 = template.index("<!-- @include js/34-messenger-live-bots-rail.js -->")
        js_35 = template.index("<!-- @include js/35-messenger-visuals.js -->")
        self.assertLess(js_33, js_34, "34-messenger-live-bots-rail.js must include right after 33-messenger-bot-panel-trace.js")
        self.assertLess(js_34, js_35, "the rail module must stay inside the single main script")
        self.assertEqual(template.count("<!-- @include"), 33, "template must wire exactly 33 include directives")

        modules: list[Path] = []
        for subdir in MODULE_DIRS:
            directory = ROOT / "web" / "dashboard" / subdir
            self.assertTrue(directory.is_dir(), f"missing module directory: {directory}")
            modules.extend(sorted(p for p in directory.iterdir() if p.is_file()))
        self.assertEqual(len(modules), 33, f"expected 33 modular sources, found {len(modules)}")
        for module_path in (RAIL_MODULE_PATH, HYBRID_CSS_PATH):
            with self.subTest(module=module_path.name):
                data = module_path.read_bytes()
                self.assertTrue(data, f"{module_path.name} is empty")
                self.assertLess(data.count(b"\n"), 2500, f"{module_path.name} exceeds the 2500-line cap")
                self.assertTrue(data.endswith(b"\n"), f"{module_path.name} must end with a newline")

    def test_css_zero_layout_transitions_within_motion_budget(self) -> None:
        css = self.hybrid_css
        # The Track-3 CSS slice (35 + this module) enforces zero non-none
        # transitions, so the rail keeps state changes instant and only the
        # motion-safe keyframe pulse + press scale provide feedback. Any future
        # transition must still stay GPU-paint-only and <= 180ms.
        transitions = re.findall(r"transition\s*:\s*([^;}]+)", css)
        for declaration in transitions:
            with self.subTest(transition=declaration.strip()):
                self.assertTrue(
                    declaration.strip().startswith("none"),
                    f"the hybrid CSS must declare zero non-none transitions: {declaration.strip()!r}",
                )
                for part in declaration.split(","):
                    part = part.strip()
                    if not part or part.startswith("none"):
                        continue
                    prop = re.match(r"([a-z-]+)", part)
                    self.assertIsNotNone(prop, f"cannot parse transition item {part!r}")
                    assert prop is not None
                    self.assertIn(
                        prop.group(1),
                        ALLOWED_TRANSITION_PROPS,
                        f"layout/forbidden transition property {prop.group(1)!r} in {part!r}",
                    )
                    for ms in re.finditer(r"(\d+)ms", part):
                        self.assertLessEqual(int(ms.group(1)), 180, f"transition exceeds 180ms: {part!r}")
        self.assertNotIn("transition:all", css.replace(" ", ""))
        self.assertNotIn("will-change", css)
        self.assertNotIn("blur(", css)

    def test_css_hover_gating_and_reduced_motion(self) -> None:
        css = self.hybrid_css
        # Strictest form of the hover gate: the module declares zero :hover
        # selectors of its own (hover feedback inherits the app-wide
        # button:hover rule from the base tokens layer), so nothing can leak
        # outside @media (hover: hover).
        self.assertNotRegex(css, r":hover")
        self.assertIn("@media (prefers-reduced-motion:reduce){", css)
        self.assertIn(".ktm-live-bots-rail *{transition:none!important;animation:none!important}", css)
        # The working-ring pulse is gated behind motion-safe media.
        self.assertIn("@media (prefers-reduced-motion: no-preference){", css)
        motion_safe_start = css.index("@media (prefers-reduced-motion: no-preference){")
        motion_safe = css[motion_safe_start:]
        self.assertIn("ktmLiveBotsRingPulse", motion_safe)
        self.assertIn("@keyframes ktmLiveBotsRingPulse{", css)
        kf = re.search(r"@keyframes ktmLiveBotsRingPulse\{([\s\S]*?)\}\s*(?=@|\.|#|:|\s|$)", css)
        self.assertIsNotNone(kf)
        assert kf is not None
        for prop in re.findall(r"([a-z-]+)\s*:", kf.group(1)):
            self.assertIn(prop, ("box-shadow",), "the ring pulse must only animate box-shadow")
        # Keyboard focus keeps a visible teal ring (tactile + accessible).
        self.assertIn(".ktm-lb-btn:focus-visible{outline:2px solid var(--teal)", css)

    def test_rail_css_contract_status_rings_and_truncation(self) -> None:
        css = self.hybrid_css
        self.assertIn(".ktm-live-bots-rail{", css)
        self.assertIn("display:flex", css.split("}", 1)[0])
        self.assertIn("overflow-x:auto", css)
        self.assertIn("scrollbar-width:none", css)
        self.assertIn(".ktm-live-bots-rail[hidden]{display:none!important}", css)
        self.assertIn(".ktm-lb-btn{", css)
        self.assertIn(".ktm-lb-name{", css)
        for fragment in (
            "white-space:nowrap",
            "overflow:hidden",
            "text-overflow:ellipsis",
        ):
            self.assertIn(fragment, css, "the rail alias must stay a 1-line truncated label")
        # Live status rings: working / online / idle.
        self.assertIn(".ktm-lb-btn.is-online .ktm-lb-ring{border-color:var(--live-dot)}", css)
        self.assertIn(".ktm-lb-btn.is-idle .ktm-lb-ring{border-color:var(--amber)}", css)
        self.assertIn(".ktm-lb-btn.is-working .ktm-lb-ring{border-color:var(--cyan)}", css)
        self.assertIn(".ktm-lb-ring{position:absolute;inset:-3px;border-radius:999px", css)
        # Active room highlight + tactile press feedback.
        self.assertIn('.ktm-lb-btn[aria-current="true"]{', css)
        self.assertIn("transform:scale(.96)", css)
        # Mobile compact strip: names collapse into aria-labels, zero 360px overflow.
        mobile = re.search(r"@media \(max-width:760px\)\{([\s\S]*?)\n\}", css)
        self.assertIsNotNone(mobile, "the rail needs a mobile <=760px block")
        assert mobile is not None
        self.assertIn(".ktm-lb-name{display:none}", mobile.group(1))
        self.assertIn("max-width:46vw", mobile.group(1))

    def test_rail_created_dynamically_not_in_static_markup(self) -> None:
        # The rail element is never hand-authored markup: it only exists after
        # js/34-messenger-live-bots-rail.js mounts it above #ktmRoomList.
        self.assertNotIn('id="ktmLiveBotsRail"', self.html)
        self.assertIn("rail.id = 'ktmLiveBotsRail'", self.rail_js)
        self.assertIn("list.parentElement.insertBefore(rail, list)", self.rail_js)
        self.assertIn("$('ktmRoomList')", self.rail_js)
        # The room list itself keeps its existing static id (no DOM id changes).
        self.assertIn('id="ktmRoomList"', self.html)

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

    def test_ko_en_parity_and_zero_hangul_in_en(self) -> None:
        pairs = re.findall(r"\bt\('((?:[^'\\\n]|\\.)*)'\s*,\s*'((?:[^'\\\n]|\\.)*)'\)", self.rail_js)
        self.assertGreaterEqual(len(pairs), 4, "expected the rail surface to be fully bilingual")
        hangul = re.compile(r"[\uac00-\ud7af]")
        for ko, en in pairs:
            with self.subTest(ko=ko[:32]):
                self.assertTrue(ko.strip(), f"empty KO literal for EN {en!r}")
                self.assertTrue(en.strip(), f"empty EN literal for KO {ko!r}")
                self.assertIsNone(hangul.search(en), f"Hangul leaked into EN literal: {en!r}")
        for ko, en in (
            ("실시간 봇 프레즌스", "Live bots presence"),
            ("작업 중", "Working"),
            ("온라인", "Online"),
            ("대기 중", "Idle"),
        ):
            with self.subTest(pair=ko):
                self.assertIn(f"t('{ko}', '{en}')", self.rail_js)

    def test_wcag_aa_contrast_both_themes(self) -> None:
        m_dark = re.search(r":root\{([^}]+)\}", self.html)
        m_light = re.search(r':root\[data-theme="light"\]\{([^}]+)\}', self.html)
        self.assertIsNotNone(m_dark)
        self.assertIsNotNone(m_light)
        assert m_dark is not None and m_light is not None
        dark = _parse_root_vars(m_dark.group(1))
        light = _parse_root_vars(m_light.group(1))
        self.assertTrue(dark and light)

        pairs = [
            (".ktm-lb-name (idle button)", "muted", "chrome-bg"),
            (".ktm-lb-name (active button)", "text", "chrome-bg"),
        ]
        for theme_name, vmap in (("dark", dark), ("light", light)):
            for label, fg_var, bg_var in pairs:
                with self.subTest(theme=theme_name, pair=label):
                    fg = _parse_hex(vmap[fg_var])
                    bg = _parse_hex(vmap[bg_var])
                    self.assertGreaterEqual(
                        _contrast(fg, bg),
                        4.5,
                        f"{theme_name} {label} contrast {_contrast(fg, bg):.2f}:1 < 4.5:1",
                    )

    def test_click_contract_routes_through_open_messenger_room(self) -> None:
        rail_js = self.rail_js
        self.assertIn("roomId: 'direct:' + botId", rail_js)
        self.assertIn("typeof HUBBOT_ROOM_ID === 'string' ? HUBBOT_ROOM_ID : 'direct:hubbot'", rail_js)
        self.assertIn("btn.dataset.roomId = entry.roomId", rail_js)
        self.assertIn("openMessengerRoom(entry.roomId)", rail_js)
        # Tactile button semantics: role, aria-label, and the live ring.
        self.assertIn("btn.setAttribute('role', 'button')", rail_js)
        self.assertIn("btn.setAttribute('aria-label', fullLabel)", rail_js)
        self.assertIn("btn.title = fullLabel", rail_js)
        self.assertIn("el('i', 'ktm-lb-ring')", rail_js)
        self.assertIn("el('span', 'ktm-lb-name', entry.name)", rail_js)
        self.assertIn("btn.setAttribute('aria-current'", rail_js)

    def test_sidebar_bridge_wraps_without_touching_module_32(self) -> None:
        rail_js = self.rail_js
        self.assertIn("function installKtmLiveBotsRailBridge()", rail_js)
        self.assertIn("renderMessengerSidebarWithLiveBotsRail", rail_js)
        self.assertIn("baseSidebarRender()", rail_js)
        self.assertIn("renderKtmLiveBotsRail()", rail_js)
        rooms_module = (ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js").read_text(encoding="utf-8")
        self.assertNotIn("renderMessengerSidebarWithLiveBotsRail", rooms_module)
        self.assertIn("function renderMessengerSidebar()", rooms_module)


class HybridBotUiBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_rail_model_hub_first_ranking_and_exclusions(self) -> None:
        script = _build_rail_harness(
            self.html,
            r"""
const model = buildKtmLiveBotsRailModel();
console.log(JSON.stringify({
  entries: model.map(e => [e.id, e.roomId, e.name, e.state, e.isHub]),
  labels: [ktmLiveBotsStatusLabel('working'), ktmLiveBotsStatusLabel('online'), ktmLiveBotsStatusLabel('idle')],
  labelsEn: (lang = 'en', [ktmLiveBotsStatusLabel('working'), ktmLiveBotsStatusLabel('online'), ktmLiveBotsStatusLabel('idle')]),
  ranks: [ktmLiveBotsStateRank('working'), ktmLiveBotsStateRank('online'), ktmLiveBotsStateRank('idle')],
  statesFromActivity: [
    ktmLiveBotsStateForActivity({ state: 'working' }),
    ktmLiveBotsStateForActivity({ state: 'waiting' }),
    ktmLiveBotsStateForActivity({ state: 'idle', presence_reason: 'x' }),
    ktmLiveBotsStateForActivity({ state: 'idle' }),
    ktmLiveBotsStateForActivity(null),
  ],
  initials: [ktmLiveBotsInitial('허브봇'), ktmLiveBotsInitial(''), ktmLiveBotsInitial('beta-bot')],
}));
""",
        )
        res = _run_bun_json(script)
        entries = res["entries"]
        self.assertEqual(
            [e[0] for e in entries],
            ["hubbot", "bot-alpha", "bot-beta", "bot-gamma"],
            "HubBot leads; working < online < idle; offline bot-delta excluded",
        )
        self.assertEqual([e[3] for e in entries], ["working", "working", "online", "idle"])
        self.assertEqual(entries[0][1], "direct:hubbot")
        self.assertEqual(entries[1][1], "direct:bot-alpha")
        self.assertEqual(entries[0][2], "허브봇")
        self.assertTrue(entries[0][4])
        self.assertFalse(entries[1][4])
        self.assertEqual(res["labels"], ["작업 중", "온라인", "대기 중"])
        self.assertEqual(res["labelsEn"], ["Working", "Online", "Idle"])
        self.assertEqual(res["ranks"], [0, 1, 2])
        self.assertEqual(res["statesFromActivity"], ["working", "working", "idle", "online", "online"])
        self.assertEqual(res["initials"], ["허", "#", "B"])

    def test_rail_mount_render_click_routing_and_active_state(self) -> None:
        script = _build_rail_harness(
            self.html,
            r"""
const out = {};
renderMessengerSidebar();
const rail = document.getElementById('ktmLiveBotsRail');
out.mounted = Boolean(rail);
out.parentClass = rail.parentElement.className;
out.insertBeforeRoomList = rail.nextElementSibling.id === 'ktmRoomList';
out.railRole = rail.getAttribute('role');
out.railAria = rail.getAttribute('aria-label');
out.buttonCount = rail.querySelectorAll('.ktm-lb-btn').length;
out.buttons = [...rail.querySelectorAll('.ktm-lb-btn')].map(b => ({
  botId: b.dataset.botId,
  roomId: b.dataset.roomId,
  cls: b.className,
  type: b.type,
  role: b.getAttribute('role'),
  aria: b.getAttribute('aria-label'),
  title: b.title,
  current: b.getAttribute('aria-current'),
  ring: Boolean(b.querySelector('.ktm-lb-ring')),
  ringAriaHidden: b.querySelector('.ktm-lb-ring').getAttribute('aria-hidden'),
  avatar: Boolean(b.querySelector('.ktm-lb-av .bot-av')),
  name: b.querySelector('.ktm-lb-name').textContent,
}));
out.baseCallsAfterFirstRender = baseSidebarCalls;
rail.querySelectorAll('.ktm-lb-btn')[1].click();
out.openedRooms = openedRooms.slice();
out.activeRoomId = activeRoomId;
renderMessengerSidebar();
const activeBtn = rail.querySelector('.ktm-lb-btn[aria-current="true"]');
out.activeBotAfterSwitch = activeBtn ? activeBtn.dataset.botId : null;
out.activeCount = rail.querySelectorAll('.ktm-lb-btn[aria-current="true"]').length;
out.baseCallsTotal = baseSidebarCalls;
hubbotRaw = null;
peerList.forEach(p => { p.status = 'offline'; });
renderMessengerSidebar();
out.emptyHidden = rail.hidden;
out.emptyButtons = rail.querySelectorAll('.ktm-lb-btn').length;
lang = 'en';
peerList.forEach(p => { p.status = 'online'; });
renderMessengerSidebar();
out.enRailAria = rail.getAttribute('aria-label');
out.enFirstAria = rail.querySelector('.ktm-lb-btn').getAttribute('aria-label');
console.log(JSON.stringify(out));
""",
        )
        res = _run_bun_json(script)
        self.assertTrue(res["mounted"])
        self.assertEqual(res["parentClass"], "ktm-sidebar")
        self.assertTrue(res["insertBeforeRoomList"], "#ktmLiveBotsRail must mount directly above #ktmRoomList")
        self.assertEqual(res["railRole"], "group")
        self.assertEqual(res["railAria"], "실시간 봇 프레즌스")
        self.assertEqual(res["buttonCount"], 4)
        self.assertGreaterEqual(res["baseCallsAfterFirstRender"], 1)
        buttons = res["buttons"]
        self.assertEqual([b["botId"] for b in buttons], ["hubbot", "bot-alpha", "bot-beta", "bot-gamma"])
        self.assertEqual([b["roomId"] for b in buttons], ["direct:hubbot", "direct:bot-alpha", "direct:bot-beta", "direct:bot-gamma"])
        self.assertEqual(
            [b["cls"] for b in buttons],
            ["ktm-lb-btn is-working", "ktm-lb-btn is-working", "ktm-lb-btn is-online", "ktm-lb-btn is-idle"],
        )
        for button in buttons:
            with self.subTest(button=button["botId"]):
                self.assertEqual(button["type"], "button")
                self.assertEqual(button["role"], "button")
                self.assertTrue(button["aria"])
                self.assertEqual(button["title"], button["aria"])
                self.assertIn(" · ", button["aria"])
                self.assertTrue(button["ring"])
                self.assertEqual(button["ringAriaHidden"], "true")
                self.assertTrue(button["avatar"])
                self.assertEqual(button["current"], "false")
        self.assertIn("허브봇 · 작업 중", buttons[0]["aria"])
        self.assertEqual(buttons[0]["name"], "허브봇")
        # Click routing: the AlphaBot rail button jumps to direct:bot-alpha.
        self.assertEqual(res["openedRooms"], ["direct:bot-alpha"])
        self.assertEqual(res["activeRoomId"], "direct:bot-alpha")
        self.assertEqual(res["activeBotAfterSwitch"], "bot-alpha")
        self.assertEqual(res["activeCount"], 1)
        # Empty presence: the rail hides instead of leaving dead chrome.
        self.assertTrue(res["emptyHidden"])
        self.assertEqual(res["emptyButtons"], 0)
        # KO/EN parity refreshes the group label and per-button labels.
        self.assertEqual(res["enRailAria"], "Live bots presence")
        self.assertIn("Working", res["enFirstAria"])

    def test_sidebar_bridge_semantics_and_idempotence(self) -> None:
        script = _build_rail_harness(
            self.html,
            r"""
const out = {};
out.bridgeName = renderMessengerSidebar.name;
out.installedOnce = installKtmLiveBotsRailBridge();
out.stillBridged = renderMessengerSidebar.name;
out.secondInstall = installKtmLiveBotsRailBridge();
out.nameAfterSecond = renderMessengerSidebar.name;
out.baseBefore = baseSidebarCalls;
renderMessengerSidebar();
out.baseAfter = baseSidebarCalls;
out.railButtonsAfterBridge = document.querySelectorAll('#ktmLiveBotsRail .ktm-lb-btn').length;
out.mountStandalone = Boolean(ensureKtmLiveBotsRailMounted());
out.mountSameNode = ensureKtmLiveBotsRailMounted() === document.getElementById('ktmLiveBotsRail');
console.log(JSON.stringify(out));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["bridgeName"], "renderMessengerSidebarWithLiveBotsRail")
        self.assertTrue(res["installedOnce"])
        self.assertEqual(res["stillBridged"], "renderMessengerSidebarWithLiveBotsRail")
        # Idempotent: a second install never double-wraps the sidebar render.
        self.assertTrue(res["secondInstall"])
        self.assertEqual(res["nameAfterSecond"], "renderMessengerSidebarWithLiveBotsRail")
        self.assertEqual(res["baseAfter"], res["baseBefore"] + 1)
        self.assertEqual(res["railButtonsAfterBridge"], 4)
        self.assertTrue(res["mountStandalone"])
        self.assertTrue(res["mountSameNode"])


if __name__ == "__main__":
    unittest.main()
