"""Web Bot Schedule Timeline Dashboard tests (Track 3).

Covers both static HTML/CSS/JS invariants and Bun + linkedom behavioral tests
for the 6 column-0 Schedule Dashboard functions in ``dashboard.html``:
1. ``packScheduleLanes``
2. ``filterScheduleItems``
3. ``validateScheduleDraft``
4. ``buildScheduleCardElement``
5. ``renderScheduleInspectorContent``
6. ``renderScheduleTimelineGrid``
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

SCHED_JS_START = "// --- Bot Schedule Timeline Dashboard (start) ---"
SCHED_JS_END = "// --- Bot Schedule Timeline Dashboard (end) ---"

FORBIDDEN_TOKENS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "state.peers",
)

COLUMN_0_FUNCTIONS = (
    "packScheduleLanes",
    "filterScheduleItems",
    "validateScheduleDraft",
    "formatScheduleDisplayTitle",
    "buildScheduleCardElement",
    "createSchedulePanHandler",
    "renderScheduleInspectorContent",
    "renderScheduleTimelineGrid",
    "renderScheduleAgendaList",
)


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _parse_hex(color_str: str) -> tuple[int, int, int]:
    h = color_str.strip().lstrip("#")
    if len(h) != 6:
        raise AssertionError(f"Expected 6-digit hex color, got {color_str!r}")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _contrast(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    def _lum(rgb: tuple[int, int, int]) -> float:
        def _ch(c: int) -> float:
            s = c / 255.0
            return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

        return 0.2126 * _ch(rgb[0]) + 0.7152 * _ch(rgb[1]) + 0.0722 * _ch(rgb[2])

    l1, l2 = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _parse_root_vars(rule_body: str) -> dict[str, str]:
    return {
        m.group(1): m.group(2).strip()
        for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*([^;]+)", rule_body, re.IGNORECASE)
    }


def _extract_top_level_function(html: str, name: str) -> str:
    lines = html.split("\n")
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


def _extract_schedule_markup(html: str) -> str:
    space = re.search(r'<section id="scheduleSpace"[\s\S]*?</section>', html)
    drawer = re.search(r'<aside id="scheduleInspectorDrawer"[\s\S]*?</aside>', html)
    dialog = re.search(r'<dialog id="scheduleEditDialog"[\s\S]*?</dialog>', html)
    assert space is not None, "dashboard.html missing #scheduleSpace"
    assert drawer is not None, "dashboard.html missing #scheduleInspectorDrawer"
    assert dialog is not None, "dashboard.html missing #scheduleEditDialog"
    return space.group(0) + "\n" + drawer.group(0) + "\n" + dialog.group(0)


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
        raise unittest.SkipTest("bun is required for schedule dashboard behavior tests")
    linkedom = _linkedom_path()
    if linkedom is None:
        raise unittest.SkipTest("linkedom is required for schedule dashboard behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


def _build_bun_harness(html: str, body: str, extra_functions: tuple[str, ...] = ()) -> str:
    linkedom = _linkedom_path()
    if linkedom is None:
        raise unittest.SkipTest("linkedom is required for schedule dashboard behavior tests")
    markup = _extract_schedule_markup(html)
    parts = [
        f"import {{ parseHTML }} from '{(linkedom / 'esm' / 'index.js').as_posix()}';",
        "const page = parseHTML('<!doctype html><html><body>' + " + json.dumps(markup) + " + '</body></html>');",
        "const document = page.document;",
        "globalThis.document = document;",
        "const t = (ko, en) => ko;",
    ]
    for fn_name in COLUMN_0_FUNCTIONS:
        parts.append(_extract_top_level_function(html, fn_name))
    for fn_name in extra_functions:
        parts.append(_extract_top_level_function(html, fn_name))
    parts.append(body)
    return "\n\n".join(parts)


class BotScheduleDashboardStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_exact_two_scripts_valid_node_check_and_zero_forbidden_tokens(self) -> None:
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

        self.assertIn(SCHED_JS_START, self.html)
        self.assertIn(SCHED_JS_END, self.html)
        # Ensure Schedule JS is inside the main IIFE (before closing `})();`)
        self.assertLess(self.html.index(SCHED_JS_END), self.html.rindex("})();"))

    def test_schedule_css_tokens_light_dark_and_zero_banned_styles(self) -> None:
        self.assertIn("body.schedule-mode #workspace", self.html)
        css_start = self.html.index(":root{\n --sched-accent:")
        css_end = self.html.index("</style>", css_start)
        sched_css = self.html[css_start:css_end]

        self.assertNotIn("transition: all", sched_css)
        self.assertNotIn("transition:all", sched_css)
        self.assertNotIn("linear-gradient", sched_css)
        self.assertNotIn("radial-gradient", sched_css)
        self.assertIn("tabular-nums", sched_css)
        self.assertIn("--sched-status-pending:", sched_css)
        self.assertIn("--sched-status-done:", sched_css)
        self.assertIn("--sched-status-hold:", sched_css)
        self.assertIn("--sched-status-deferred:", sched_css)
        self.assertIn(':root[data-theme="light"]', sched_css)
        self.assertIn("prefers-reduced-motion: reduce", sched_css)

    def test_schedule_filter_chips_semantic_status_colors_and_wcag_aa_contrast(self) -> None:
        css_start = self.html.index(":root{\n --sched-accent:")
        css_end = self.html.index("</style>", css_start)
        sched_css = self.html[css_start:css_end]

        m_sched_dark = re.search(r":root\{([^}]+)\}", sched_css)
        m_sched_light = re.search(r':root\[data-theme="light"\]\{([^}]+)\}', sched_css)
        self.assertIsNotNone(m_sched_dark, "missing dark schedule :root token block")
        self.assertIsNotNone(m_sched_light, "missing light schedule :root token block")
        assert m_sched_dark is not None and m_sched_light is not None
        sched_dark = _parse_root_vars(m_sched_dark.group(1))
        sched_light = _parse_root_vars(m_sched_light.group(1))

        # Every status chip binds idle & active [aria-pressed="true"] rules to --sched-status-{st}* tokens
        for st in ("pending", "done", "hold", "deferred"):
            idle_sel = f'.sched-filter-chip[data-sched-status-filter="{st}"]'
            m_idle = re.search(rf"{re.escape(idle_sel)}\{{([^}}]+)\}}", sched_css)
            self.assertIsNotNone(m_idle, f"Missing idle rule for {idle_sel}")
            assert m_idle is not None
            idle_body = m_idle.group(1)
            self.assertIn(f"background:var(--sched-status-{st}-bg)", idle_body)
            self.assertIn(f"border-color:var(--sched-status-{st}-border)", idle_body)
            self.assertIn(f"color:var(--sched-status-{st}-ink)", idle_body)
            self.assertIn(f"--chip-dot:var(--sched-status-{st})", idle_body)

            act_sel = f'{idle_sel}[aria-pressed="true"]'
            m_act = re.search(rf"{re.escape(act_sel)}\{{([^}}]+)\}}", sched_css)
            self.assertIsNotNone(m_act, f"Missing active rule for {act_sel}")
            assert m_act is not None
            act_body = m_act.group(1)
            self.assertIn(f"background:var(--sched-status-{st})", act_body)
            self.assertIn(f"border-color:var(--sched-status-{st})", act_body)
            self.assertIn(f"color:var(--sched-status-{st}-active-ink)", act_body)

            for theme, vmap in (("dark", sched_dark), ("light", sched_light)):
                with self.subTest(theme=theme, status=st):
                    idle_ratio = _contrast(
                        _parse_hex(vmap[f"--sched-status-{st}-ink"]),
                        _parse_hex(vmap[f"--sched-status-{st}-bg"]),
                    )
                    self.assertGreaterEqual(
                        idle_ratio,
                        4.5,
                        f"{theme} idle {st} chip contrast {idle_ratio:.2f}:1 < 4.5:1",
                    )
                    active_ratio = _contrast(
                        _parse_hex(vmap[f"--sched-status-{st}-active-ink"]),
                        _parse_hex(vmap[f"--sched-status-{st}"]),
                    )
                    self.assertGreaterEqual(
                        active_ratio,
                        4.5,
                        f"{theme} active {st} chip contrast {active_ratio:.2f}:1 < 4.5:1",
                    )
                    dot_ratio = _contrast(
                        _parse_hex(vmap[f"--sched-status-{st}"]),
                        _parse_hex(vmap[f"--sched-status-{st}-bg"]),
                    )
                    self.assertGreaterEqual(
                        dot_ratio,
                        3.0,
                        f"{theme} {st} dot contrast {dot_ratio:.2f}:1 < 3.0:1",
                    )

        # Neutral 'all' chip & #schedActiveBotsToggle use KLIC selected cobalt active state
        m_all_act = re.search(
            r'\.sched-filter-chip\[data-sched-status-filter="all"\]\[aria-pressed="true"\]\{([^}]+)\}',
            sched_css,
        )
        self.assertIsNotNone(m_all_act)
        assert m_all_act is not None
        self.assertIn("background:var(--klic-selected)", m_all_act.group(1))
        self.assertIn("color:var(--sched-accent)", m_all_act.group(1))

        m_toggle_act = re.search(r'\.sched-active-toggle\[aria-pressed="true"\]\{([^}]+)\}', sched_css)
        self.assertIsNotNone(m_toggle_act)
        assert m_toggle_act is not None
        self.assertIn("background:var(--klic-selected)", m_toggle_act.group(1))
        self.assertIn("color:var(--sched-accent)", m_toggle_act.group(1))

        # Zone C GPU rule: ZERO transitions on background/color/border/filter/all in schedule CSS
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", sched_css):
            tr = m.group(1).strip()
            if tr.startswith("none"):
                continue
            self.assertNotRegex(
                tr,
                r"\b(all|background|color|border|filter|width|height|left|right|top|bottom|margin|padding)\b",
            )
            for ms in re.finditer(r"(\d+)ms", tr):
                self.assertLessEqual(int(ms.group(1)), 150)

    def test_klic_design_system_tokens_typography_and_wcag_aa_contrast(self) -> None:
        style_m = re.search(r"<style>([\s\S]*?)</style>", self.html, re.IGNORECASE)
        self.assertIsNotNone(style_m)
        assert style_m is not None
        css = style_m.group(1)

        m_dark = re.search(r":root\{([^}]+)\}", css)
        m_light = re.search(r':root\[data-theme="light"\]\{([^}]+)\}', css)
        self.assertIsNotNone(m_dark)
        self.assertIsNotNone(m_light)
        assert m_dark is not None and m_light is not None
        dark = _parse_root_vars(m_dark.group(1))
        light = _parse_root_vars(m_light.group(1))

        expected_light = {
            "--bg": "#fbfcfe",
            "--panel": "#ffffff",
            "--card": "#ffffff",
            "--panel-2": "#f5f7fb",
            "--klic-soft": "#f5f7fb",
            "--klic-selected": "#eaf0fb",
            "--klic-grid": "#dce4f0",
            "--text": "#132c46",
            "--muted": "#52657b",
            "--soft": "#334d68",
            "--border": "#dfe5ee",
            "--accent": "#245fc2",
            "--klic-primary-ink": "#ffffff",
            "--kt-bg": "#b2c7d9",
        }
        for tok, val in expected_light.items():
            with self.subTest(light_token=tok):
                self.assertEqual(light.get(tok), val)

        expected_dark = {
            "--bg": "#101722",
            "--panel": "#172132",
            "--card": "#172132",
            "--panel-2": "#1d2b40",
            "--klic-soft": "#1d2b40",
            "--klic-selected": "#20365c",
            "--klic-grid": "#30435f",
            "--text": "#e8eef8",
            "--muted": "#a8b6cc",
            "--soft": "#c2d0e4",
            "--border": "#31425c",
            "--accent": "#91b6ff",
            "--klic-primary-ink": "#132c46",
            "--r-card": "18px",
            "--r-dialog": "24px",
            "--r-sheet": "26px",
        }
        for tok, val in expected_dark.items():
            with self.subTest(dark_token=tok):
                self.assertEqual(dark.get(tok), val)

        # KLIC typography & shadows
        for font_name in ('"Inter"', '"Pretendard"', '"Noto Sans KR"'):
            self.assertIn(font_name, dark.get("--font-sans", ""))
        self.assertIn("font:13px/1.5 var(--font-sans)", css)
        for vmap in (dark, light):
            self.assertIn("--klic-shadow", vmap)
            self.assertIn("--klic-shadow-sm", vmap)

        # WCAG AA >= 4.5:1 on KLIC accents, inks, and surfaces in both themes
        for theme, vmap in (("dark", dark), ("light", light)):
            pairs = (
                ("--text", "--bg"),
                ("--text", "--panel"),
                ("--text", "--panel-2"),
                ("--text", "--klic-selected"),
                ("--soft", "--panel"),
                ("--soft", "--panel-2"),
                ("--muted", "--panel"),
                ("--muted", "--panel-2"),
                ("--accent", "--panel"),
                ("--accent", "--klic-selected"),
                ("--klic-primary-ink", "--accent"),
            )
            for fg_tok, bg_tok in pairs:
                with self.subTest(theme=theme, fg=fg_tok, bg=bg_tok):
                    ratio = _contrast(_parse_hex(vmap[fg_tok]), _parse_hex(vmap[bg_tok]))
                    self.assertGreaterEqual(
                        ratio,
                        4.5,
                        f"{theme} {fg_tok}({vmap[fg_tok]}) on {bg_tok}({vmap[bg_tok]}) = {ratio:.2f}:1 < 4.5:1",
                    )

        # Schedule KLIC accent parity & primary ink contrast
        css_start = self.html.index(":root{\n --sched-accent:")
        sched_css = self.html[css_start : self.html.index("</style>", css_start)]
        sched_dark = _parse_root_vars(re.search(r":root\{([^}]+)\}", sched_css).group(1))
        sched_light = _parse_root_vars(re.search(r':root\[data-theme="light"\]\{([^}]+)\}', sched_css).group(1))
        self.assertEqual(sched_dark["--sched-accent"], "#2dd4bf")
        self.assertEqual(sched_dark["--sched-accent-text"], "#062320")
        self.assertEqual(sched_light["--sched-accent"], "#0f766e")
        self.assertEqual(sched_light["--sched-accent-text"], "#ffffff")
        for theme, smap, rmap in (("dark", sched_dark, dark), ("light", sched_light, light)):
            self.assertGreaterEqual(
                _contrast(_parse_hex(smap["--sched-accent-text"]), _parse_hex(smap["--sched-accent"])),
                4.5,
            )
            self.assertGreaterEqual(
                _contrast(_parse_hex(smap["--sched-accent"]), _parse_hex(rmap["--klic-selected"])),
                4.5,
            )

    def test_required_schedule_dom_ids_aria_and_wiring_hooks(self) -> None:
        required_ids = (
            "toggleSchedule",
            "toggleScheduleLabel",
            "schedulePendingBadge",
            "scheduleSpace",
            "schedPrevBtn",
            "schedTodayBtn",
            "schedNextBtn",
            "schedRangeLabel",
            "schedViewDayBtn",
            "schedViewWeekBtn",
            "schedViewAgendaBtn",
            "schedAgendaView",
            "schedAskHubbotBtn",
            "schedAddBtn",
            "schedActiveBotsToggle",
            "schedThemeFilter",
            "schedSearchInput",
            "schedTimeAxis",
            "schedBotRows",
            "schedGrid",
            "schedNowLine",
            "schedNowPill",
            "schedEmptyState",
            "schedEmptyFillBtn",
            "schedEmptyAddBtn",
            "scheduleInspectorDrawer",
            "schedInspStatus",
            "schedInspStatusLabel",
            "schedInspTheme",
            "schedInspTitle",
            "schedInspWhyBox",
            "schedInspWhy",
            "schedInspWakeupLabel",
            "schedInspWakeup",
            "schedDeferForm",
            "schedDeferAt",
            "schedDeferReason",
            "schedInspDeferHistory",
            "schedInspEditBtn",
            "schedInspFollowupBtn",
            "schedInspDeleteBtn",
            "scheduleEditDialog",
            "schedEditForm",
            "schedEditError",
            "schedEditBot",
            "schedEditTheme",
            "schedEditTitleInput",
            "schedEditWhy",
            "schedEditScheduledAt",
            "schedEditDuration",
            "schedEditStatus",
            "schedEditDeferField",
            "schedEditDeferReason",
            "schedEditDetails",
        )
        for elem_id in required_ids:
            with self.subTest(elem_id=elem_id):
                self.assertIn(f'id="{elem_id}"', self.html)

        self.assertIn('id="schedEditError" class="sched-edit-error" role="alert"', self.html)
        self.assertIn('id="toggleSchedule" class="schedule-launch mob-primary" aria-pressed="false"', self.html)
        self.assertIn('aria-label="봇 일정표 열기"', self.html)
        self.assertIn("let scheduleOpen = location.hash === '#schedule';", self.html)
        self.assertIn("onScheduleSnapshotUpdate(displayed)", self.html)
        self.assertIn("if (k === 's') return { action: 'nav_schedule', nextChord: null };", self.html)
        self.assertIn("if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(true, false);", self.html)
        self.assertIn('id="hubbotNeedsYouStalledBtn"', self.html)
        self.assertIn('id="hubbotStalledPopover"', self.html)
        self.assertIn("setTxt('#schedInspWakeupLabel', '자동 깨우기', 'Auto-wakeup');", self.html)

        drawer_m = re.search(r'<aside id="scheduleInspectorDrawer"[\s\S]*?</aside>', self.html)
        self.assertIsNotNone(drawer_m)
        assert drawer_m is not None
        drawer_html = drawer_m.group(0)
        self.assertEqual(drawer_html.count("<aside"), 1)
        self.assertEqual(drawer_html.count("</aside>"), 1)
        self.assertIn('id="schedInspWakeupLabel"', drawer_html)
        self.assertIn('id="schedInspWakeup" class="sched-meta-value sched-time is-muted"', drawer_html)

        # Verify all pure functions extract cleanly at column 0
        for fn_name in COLUMN_0_FUNCTIONS:
            extracted = _extract_top_level_function(self.html, fn_name)
            self.assertTrue(extracted.startswith(f"function {fn_name}("))
            self.assertTrue(extracted.endswith("}"))

    def test_mobile_web_responsive_schedule_css_markup_and_wiring(self) -> None:
        css_start = self.html.index(":root{\n --sched-accent:")
        css_end = self.html.index("</style>", css_start)
        sched_css = self.html[css_start:css_end]

        # Zone C GPU banned checks inside schedule CSS
        self.assertNotIn("will-change", sched_css)
        self.assertNotIn("blur(", sched_css)
        self.assertNotIn("linear-gradient", sched_css)
        self.assertNotIn("radial-gradient", sched_css)
        self.assertNotIn("transition: all", sched_css)
        self.assertNotIn("transition:all", sched_css)

        # Native touch momentum + CSS var bot-col offset
        self.assertIn("touch-action:pan-x pan-y", sched_css)
        self.assertIn("--sched-bot-col:196px", sched_css)
        self.assertIn("var(--sched-bot-col,196px)", sched_css)

        # Mobile <= 760px responsive block
        mob_idx = sched_css.index("@media (max-width: 760px){")
        mob_css = sched_css[mob_idx:]
        self.assertIn("--sched-bot-col:124px", mob_css)
        self.assertIn("env(safe-area-inset-bottom)", mob_css)
        self.assertIn(".sched-status-filters{", mob_css)
        self.assertIn("flex-wrap:nowrap", mob_css)
        self.assertIn("overflow-x:auto", mob_css)
        self.assertIn("scrollbar-width:none", mob_css)
        self.assertIn("max-height:84dvh", mob_css)
        self.assertIn("max-height:92dvh", mob_css)
        self.assertIn("border-radius:18px 18px 0 0", mob_css)
        self.assertIn("transform:translateY(102%)", mob_css)
        self.assertIn("transition:transform 140ms ease,opacity 140ms ease", mob_css)
        self.assertIn(".schedule-inspector-drawer.is-open{transform:translateY(0)", mob_css)

        # Markup invariants: sched-view-btn class on #schedViewAgendaBtn, no nested section/aside/dialog
        self.assertIn(
            'id="schedViewAgendaBtn" class="sched-view-btn" data-sched-view="agenda" aria-pressed="false"',
            self.html,
        )
        self.assertIn('id="schedAgendaView" class="sched-agenda-view"', self.html)
        space_m = re.search(r'<section id="scheduleSpace"[\s\S]*?</section>', self.html)
        drawer_m = re.search(r'<aside id="scheduleInspectorDrawer"[\s\S]*?</aside>', self.html)
        dialog_m = re.search(r'<dialog id="scheduleEditDialog"[\s\S]*?</dialog>', self.html)
        self.assertIsNotNone(space_m)
        self.assertIsNotNone(drawer_m)
        self.assertIsNotNone(dialog_m)
        assert space_m is not None and drawer_m is not None and dialog_m is not None
        self.assertEqual(space_m.group(0).count("<section"), 1)
        self.assertEqual(drawer_m.group(0).count("<aside"), 1)
        self.assertEqual(dialog_m.group(0).count("<dialog"), 1)
        self.assertIn('id="schedAgendaView"', space_m.group(0))
        self.assertIn('id="schedEmptyState"', space_m.group(0))

        # Pan handler keeps exactly 1 touch guard (not duplicated)
        pan_fn = _extract_top_level_function(self.html, "createSchedulePanHandler")
        self.assertEqual(pan_fn.count("ev.pointerType === 'touch'"), 1)

        # Wiring invariants: agenda mode hides timeline & now-line, syncs 3 view buttons, defaults narrow viewport
        self.assertIn("if ($('schedViewAgendaBtn')) $('schedViewAgendaBtn').setAttribute('aria-pressed', String(st.viewMode === 'agenda'));", self.html)
        self.assertIn("if (st.viewMode === 'agenda') {", self.html)
        self.assertIn("if (timelineScroll) timelineScroll.hidden = true;", self.html)
        self.assertIn("if (nowLine) nowLine.hidden = true;", self.html)
        self.assertIn("if (agendaView) agendaView.hidden = false;", self.html)
        self.assertIn("if (!st.userPickedView && typeof window !== 'undefined' && window.innerWidth <= 760)", self.html)

    def test_mobile_schedule_header_diet_css_and_markup(self) -> None:
        css_start = self.html.index(":root{\n --sched-accent:")
        css_end = self.html.index("</style>", css_start)
        sched_css = self.html[css_start:css_end]
        mob_idx = sched_css.index("@media (max-width: 760px){")
        desktop_css = sched_css[:mob_idx]
        mob_css = sched_css[mob_idx:]

        # Gate 1 B & D: desktop hides #schedMobileFilterBtn via base CSS (no HTML hidden attr) and never collapses tools
        self.assertIn("#schedMobileFilterBtn{display:none", desktop_css)
        self.assertNotIn(".mobile-filters-open", desktop_css)
        self.assertNotIn("backdrop-filter", sched_css)

        # Gate 1 A, B, C: DOM presence & no hidden attribute on #schedMobileFilterBtn
        space_m = re.search(r'<section id="scheduleSpace"[\s\S]*?</section>', self.html)
        self.assertIsNotNone(space_m)
        assert space_m is not None
        space_html = space_m.group(0)
        btn_m = re.search(r'<button\b[^>]*id="schedMobileFilterBtn"[^>]*>', space_html)
        self.assertIsNotNone(btn_m, "missing #schedMobileFilterBtn in #scheduleSpace")
        assert btn_m is not None
        self.assertNotRegex(btn_m.group(0), r"\bhidden\b")
        self.assertIn('aria-expanded="false"', btn_m.group(0))
        self.assertIn('id="schedAskHubbotBtn"', space_html)
        self.assertNotIn("schedHubBotSyncBtn", self.html)
        self.assertIn('class="schedule-filter-tools"', space_html)
        self.assertIn('id="schedActiveBotsToggle"', space_html)
        self.assertIn('id="schedThemeFilter"', space_html)
        self.assertIn('id="schedSearchInput"', space_html)

        # Mobile <= 760px slim header & collapsible secondary filter CSS
        self.assertIn(".schedule-head{padding:8px 10px;gap:6px}", mob_css)
        self.assertIn(".schedule-title-copy h1{font-size:15px}", mob_css)
        self.assertIn(".schedule-title-copy p{display:none}", mob_css)
        self.assertIn("#schedMobileFilterBtn{display:inline-flex", mob_css)
        self.assertIn(".schedule-space:not(.mobile-filters-open) #schedAskHubbotBtn{display:none}", mob_css)
        self.assertIn(".schedule-space:not(.mobile-filters-open) .schedule-filter-tools{display:none}", mob_css)
        self.assertIn(
            ".sched-nav-btn,.sched-view-btn,.sched-action-btn,.sched-primary-btn,.sched-range-label{min-height:36px;padding:5px 8px;font-size:12px}",
            mob_css,
        )
        self.assertIn(
            ".sched-filter-chip{flex:0 0 auto;white-space:nowrap;min-height:32px;padding:5px 10px;font-size:12px}",
            mob_css,
        )

        # Wiring hooks present in schedule dashboard JS
        self.assertIn("wireScheduleMobileFilterToggle($('scheduleSpace'), $('schedMobileFilterBtn'), st)", self.html)
        self.assertIn("syncScheduleMobileFiltersUi($('scheduleSpace'), $('schedMobileFilterBtn'), st)", self.html)

    def test_style02_chamfer_css_tokens_reduced_motion_and_zero_banned_styles(self) -> None:
        css_start = self.html.index(":root{\n --sched-accent:")
        css_end = self.html.index("</style>", css_start)
        sched_css = self.html[css_start:css_end]

        m_sched_dark = re.search(r":root\{([^}]+)\}", sched_css)
        m_sched_light = re.search(r':root\[data-theme="light"\]\{([^}]+)\}', sched_css)
        self.assertIsNotNone(m_sched_dark)
        self.assertIsNotNone(m_sched_light)
        assert m_sched_dark is not None and m_sched_light is not None
        dark_vars = _parse_root_vars(m_sched_dark.group(1))
        light_vars = _parse_root_vars(m_sched_light.group(1))

        self.assertEqual(dark_vars.get("--sched-card-bg"), "#172132")
        self.assertEqual(dark_vars.get("--sched-card-stroke"), "#31425c")
        self.assertEqual(dark_vars.get("--sched-card-tri"), "#475569")
        self.assertEqual(light_vars.get("--sched-card-bg"), "#ffffff")
        self.assertEqual(light_vars.get("--sched-card-stroke"), "#cbd5e1")
        self.assertEqual(light_vars.get("--sched-card-tri"), "#cbd5e1")

        for required_css in (
            ".sched-chamfer-svg{",
            ".sched-chamfer-bg{",
            ".sched-chamfer-hover{",
            ".sched-chamfer-tri{",
            ".sched-chamfer-tri-active{",
            ".sched-radar-ring{",
            "@keyframes schedRadarPulse{",
            ".sched-time-axis-cell.is-today .sched-axis-today-pill{",
            "min-width:24px;height:24px;padding:0 6px;border-radius:999px",
        ):
            with self.subTest(required_css=required_css):
                self.assertIn(required_css, sched_css)

        # Reduced-motion disables chamfer transitions and radar pulse animation
        rm_idx = sched_css.index("@media (prefers-reduced-motion: reduce){")
        rm_css = sched_css[rm_idx:]
        self.assertIn(".schedule-inspector-drawer{transition:none!important}", rm_css)
        self.assertIn(".sched-radar-ring{animation:none!important}", rm_css)
        self.assertIn(".sched-chamfer-hover", rm_css)
        self.assertIn(".sched-chamfer-tri-active", rm_css)

        # Zero banned CSS tokens anywhere in schedule CSS slice
        for banned in ("linear-gradient", "radial-gradient", "will-change", "blur(", "backdrop-filter", "transition: all", "transition:all"):
            with self.subTest(banned_css=banned):
                self.assertNotIn(banned, sched_css)

        # Every transition in schedule CSS animates ONLY transform and/or opacity with duration <= 150ms
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", sched_css):
            tr = m.group(1).strip()
            if tr.startswith("none"):
                continue
            tr_no_parens = re.sub(r"\([^)]*\)", "", tr)
            for seg in tr_no_parens.split(","):
                prop = seg.strip().split()[0]
                self.assertIn(prop, ("transform", "opacity"), f"Disallowed transition property in schedule CSS: {tr}")
            for ms in re.finditer(r"(\d+)ms", tr):
                self.assertLessEqual(int(ms.group(1)), 150)

        # SVG builder functions use createElementNS + setAttribute('class', ...) and zero forbidden tokens
        for fn_name in ("buildScheduleCardElement", "renderScheduleAgendaList"):
            fn_src = _extract_top_level_function(self.html, fn_name)
            with self.subTest(fn=fn_name):
                self.assertIn("createElementNS(", fn_src)
                self.assertIn("http://www.w3.org/2000/svg", fn_src)
                self.assertIn("setAttribute('class', 'sched-chamfer-svg')", fn_src)
                self.assertNotIn("chamferSvg.className", fn_src)
                for bad in FORBIDDEN_TOKENS:
                    self.assertNotIn(bad, fn_src)


class BotScheduleDashboardBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_pack_schedule_lanes_stacks_overlapping_and_reuses_sequential(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const packed = packScheduleLanes([
  { id: 's1', bot_id: 'bot-a', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60 },
  { id: 's2', bot_id: 'bot-a', scheduled_at: '2026-12-14T01:15:00Z', duration_min: 60 },
  { id: 's3', bot_id: 'bot-a', scheduled_at: '2026-12-14T01:30:00Z', duration_min: 60 },
  { id: 's4', bot_id: 'bot-a', scheduled_at: '2026-12-14T02:00:00Z', duration_min: 30 },
  { id: 's5', bot_id: 'bot-b', scheduled_at: '2026-12-14T00:00:00Z', duration_min: 60 },
  { id: 's6', bot_id: 'bot-b', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60 },
]);
const byId = Object.fromEntries(packed.map(p => [p.id, p]));
console.log(JSON.stringify({ byId }));
""",
        )
        res = _run_bun_json(script)["byId"]
        self.assertEqual(res["s1"]["lane"], 0)
        self.assertEqual(res["s2"]["lane"], 1)
        self.assertEqual(res["s3"]["lane"], 2)
        self.assertEqual(res["s4"]["lane"], 0)  # starts right when s1 ends
        self.assertEqual(res["s1"]["laneCount"], 3)
        self.assertEqual(res["s5"]["lane"], 0)
        self.assertEqual(res["s6"]["lane"], 0)
        self.assertEqual(res["s5"]["laneCount"], 1)

    def test_filter_schedule_items_status_theme_and_query_including_why(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const rows = [
  { id: '1', bot_id: 'bot-a', theme: 'Shipmas 해커톤', title: 'API Key 수령', why: '외부 심사 연동 필수', details: '', status: 'pending' },
  { id: '2', bot_id: 'bot-a', theme: 'Shipmas 해커톤', title: '데모 녹화', why: '제출 영상 확보', details: 'OBS 사용', status: 'done' },
  { id: '3', bot_id: 'bot-b', theme: '보안 점검', title: '토큰 로테이션', why: '분기 감사 대응', details: '', status: 'hold' },
  { id: '4', bot_id: 'bot-b', theme: '보안 점검', title: '방화벽 규칙 리뷰', why: '외부 포트 차단', details: '', status: 'deferred' },
];
console.log(JSON.stringify({
  allIds: filterScheduleItems(rows, { status: 'all' }).map(r => r.id),
  deferredIds: filterScheduleItems(rows, { status: 'deferred' }).map(r => r.id),
  themeIds: filterScheduleItems(rows, { theme: 'Shipmas 해커톤' }).map(r => r.id),
  whyQueryIds: filterScheduleItems(rows, { query: '분기 감사' }).map(r => r.id),
  combinedIds: filterScheduleItems(rows, { status: 'done', theme: 'Shipmas 해커톤', query: 'obs' }).map(r => r.id),
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["allIds"], ["1", "2", "3", "4"])
        self.assertEqual(res["deferredIds"], ["4"])
        self.assertEqual(res["themeIds"], ["1", "2"])
        self.assertEqual(res["whyQueryIds"], ["3"])
        self.assertEqual(res["combinedIds"], ["2"])

    def test_validate_schedule_draft_rejects_invalid_and_normalizes_valid(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', name: '헌터' }, { id: 'sera', name: '세라' }];
const base = {
  bot_id: 'hunter',
  theme: 'Shipmas 해커톤',
  title: 'API Key 수령',
  why: '실시간 결제 연동 테스트를 위해 반드시 필요',
  scheduled_at: '2026-12-14T10:00:00+09:00',
};
console.log(JSON.stringify({
  validDefaultDur: validateScheduleDraft(base, bots),
  blankWhy: validateScheduleDraft({ ...base, why: '   ' }, bots),
  blankTitle: validateScheduleDraft({ ...base, title: '' }, bots),
  blankTheme: validateScheduleDraft({ ...base, theme: '' }, bots),
  unknownBot: validateScheduleDraft({ ...base, bot_id: 'ghost' }, bots),
  tooShort: validateScheduleDraft({ ...base, duration_min: 10 }, bots),
  tooLong: validateScheduleDraft({ ...base, duration_min: 2000 }, bots),
  nonInt: validateScheduleDraft({ ...base, duration_min: 30.5 }, bots),
}));
""",
        )
        res = _run_bun_json(script)
        self.assertTrue(res["validDefaultDur"]["ok"])
        self.assertEqual(res["validDefaultDur"]["normalized"]["duration_min"], 60)
        self.assertEqual(res["validDefaultDur"]["normalized"]["status"], "pending")
        self.assertEqual(res["validDefaultDur"]["normalized"]["updated_by"], "human")
        self.assertEqual(res["validDefaultDur"]["normalized"]["scheduled_at"], "2026-12-14T01:00:00.000Z")

        for key, field in (
            ("blankWhy", "why"),
            ("blankTitle", "title"),
            ("blankTheme", "theme"),
            ("unknownBot", "bot_id"),
            ("tooShort", "duration_min"),
            ("tooLong", "duration_min"),
            ("nonInt", "duration_min"),
        ):
            with self.subTest(case=key):
                self.assertFalse(res[key]["ok"])
                self.assertIn(field, res[key]["fieldErrors"])

    def test_render_schedule_timeline_grid_day_week_cards_deferred_empty_and_click(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [
  { id: 'bot-idle-off', alias: 'Zeta', status: 'offline', role: 'ops' },
  { id: 'bot-idle-on', alias: 'Alpha', status: 'online', role: 'qa' },
  { id: 'bot-busy', alias: '헌터', status: 'online', role: 'dev' },
];
const schedules = [
  { id: 'sc-1', bot_id: 'bot-busy', theme: 'Shipmas 해커톤', title: 'API Key 수령', why: '연동 필수', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60, status: 'pending' },
  { id: 'sc-2', bot_id: 'bot-busy', theme: 'Shipmas 해커톤', title: '배포 검증', why: '무중단 확인', scheduled_at: '2026-12-14T01:30:00Z', duration_min: 90, status: 'deferred', defer_reason: '키 발급 지연' },
  { id: 'sc-3', bot_id: 'bot-busy', theme: '정기 점검', title: '로그 정리', why: '디스크 절약', scheduled_at: '2026-12-14T04:00:00Z', duration_min: 60, status: 'done' },
  { id: 'sc-4', bot_id: 'bot-busy', theme: '정기 점검', title: '알림 튜닝', why: '오탐 감소', scheduled_at: '2026-12-14T05:00:00Z', duration_min: 60, status: 'hold' },
];
const clicked = [];
const dblClicked = [];
const space = document.getElementById('scheduleSpace');
const dayMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z'), selectedId: 'sc-2' },
  {
    onSelect: item => clicked.push(item.id),
    onSlotDblClick: (botId, slotIso) => dblClicked.push({ botId, slotIso }),
  }
);
const axisCellsDay = space.querySelectorAll('#schedTimeAxis .sched-time-axis-cell').length;
const botRowOrder = Array.from(space.querySelectorAll('#schedBotRows .sched-bot-row')).map(n => n.getAttribute('data-bot-id'));
const cards = Array.from(space.querySelectorAll('#schedGrid .sched-card'));
const cardInfo = cards.map(c => ({
  id: c.getAttribute('data-schedule-id'),
  cls: c.className,
  text: c.textContent,
  aria: c.getAttribute('aria-label'),
}));
cards[0].click();
const firstSlot = space.querySelector('#schedGrid .sched-slot');
firstSlot.dispatchEvent(new page.window.Event('dblclick'));
const nowHiddenDay = document.getElementById('schedNowLine').hidden;
const nowPillDay = document.getElementById('schedNowPill').textContent;
const emptyHiddenWithCards = document.getElementById('schedEmptyState').hidden;

// Switch to Week view
const weekMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'week', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z') },
  {}
);
const axisCellsWeek = space.querySelectorAll('#schedTimeAxis .sched-time-axis-cell').length;
const frameViewWeek = space.querySelector('.sched-timeline-frame').getAttribute('data-sched-view');

// Render empty state
const emptyMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules: [] },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z') },
  {}
);
const emptyHiddenWhenEmpty = document.getElementById('schedEmptyState').hidden;
const hasEmptyFillCta = Boolean(document.getElementById('schedEmptyFillBtn'));

console.log(JSON.stringify({
  dayMeta,
  axisCellsDay,
  botRowOrder,
  cardInfo,
  clicked,
  dblClickedCount: dblClicked.length,
  nowHiddenDay,
  nowPillDay,
  emptyHiddenWithCards,
  weekMeta,
  axisCellsWeek,
  frameViewWeek,
  emptyMeta,
  emptyHiddenWhenEmpty,
  hasEmptyFillCta,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["axisCellsDay"], 72)
        self.assertEqual(res["dayMeta"]["renderedCards"], 4)
        # Bots with schedules first, then online, then offline
        self.assertEqual(res["botRowOrder"], ["bot-busy", "bot-idle-on", "bot-idle-off"])
        by_id = {c["id"]: c for c in res["cardInfo"]}
        self.assertIn("sched-st-pending", by_id["sc-1"]["cls"])
        self.assertIn("sched-st-deferred", by_id["sc-2"]["cls"])
        self.assertIn("is-selected", by_id["sc-2"]["cls"])
        self.assertIn("↪", by_id["sc-2"]["text"])
        self.assertIn("sched-st-done", by_id["sc-3"]["cls"])
        self.assertIn("sched-st-hold", by_id["sc-4"]["cls"])
        self.assertIn("Shipmas 해커톤", by_id["sc-1"]["aria"])
        self.assertEqual(res["clicked"], ["sc-1"])
        self.assertEqual(res["dblClickedCount"], 1)
        self.assertFalse(res["nowHiddenDay"])
        self.assertEqual(res["nowPillDay"], "11:30")  # 02:30Z == 11:30 Asia/Seoul
        self.assertTrue(res["emptyHiddenWithCards"])
        self.assertEqual(res["axisCellsWeek"], 9)
        self.assertEqual(res["frameViewWeek"], "week")
        self.assertEqual(res["emptyMeta"]["renderedCards"], 0)
        self.assertFalse(res["emptyHiddenWhenEmpty"])
        self.assertTrue(res["hasEmptyFillCta"])

    def test_now_line_height_uses_full_timeline_content_height(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'bot-busy', alias: '헌터', status: 'online', role: 'dev' }];
const schedules = [
  { id: 'sc-now', bot_id: 'bot-busy', theme: '점검', title: '현재 선 높이 확인', why: '전체 행 높이 검증', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60, status: 'pending' },
];
const space = document.getElementById('scheduleSpace');
const frame = space.querySelector('.sched-timeline-frame');
const grid = space.querySelector('#schedGrid');
const scroller = space.querySelector('#schedTimelineScroll');
const nowLine = space.querySelector('#schedNowLine');
Object.defineProperty(frame, 'scrollHeight', { value: 1440, configurable: true });
Object.defineProperty(frame, 'offsetHeight', { value: 1440, configurable: true });
Object.defineProperty(grid, 'offsetTop', { value: 52, configurable: true });
Object.defineProperty(grid, 'scrollHeight', { value: 1388, configurable: true });
Object.defineProperty(grid, 'offsetHeight', { value: 1388, configurable: true });
Object.defineProperty(scroller, 'scrollHeight', { value: 900, configurable: true });
Object.defineProperty(nowLine, 'offsetTop', { value: 52, configurable: true });
renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z') },
  {}
);
const fullContentHeightResult = {
  height: nowLine.style.height || '',
  bottom: nowLine.style.bottom || '',
  hidden: nowLine.hidden,
};

Object.defineProperty(frame, 'scrollHeight', { value: 0, configurable: true });
Object.defineProperty(frame, 'offsetHeight', { value: 0, configurable: true });
Object.defineProperty(grid, 'offsetTop', { value: 0, configurable: true });
Object.defineProperty(grid, 'scrollHeight', { value: 0, configurable: true });
Object.defineProperty(grid, 'offsetHeight', { value: 0, configurable: true });
Object.defineProperty(scroller, 'scrollHeight', { value: 0, configurable: true });
renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z') },
  {}
);
const zeroLayoutFallbackResult = {
  height: nowLine.style.height || '',
  bottom: nowLine.style.bottom || '',
  hidden: nowLine.hidden,
};

console.log(JSON.stringify({ fullContentHeightResult, zeroLayoutFallbackResult }));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["fullContentHeightResult"]["height"], "1388px")
        self.assertEqual(res["fullContentHeightResult"]["bottom"], "auto")
        self.assertFalse(res["fullContentHeightResult"]["hidden"])
        self.assertEqual(res["zeroLayoutFallbackResult"]["height"], "")
        self.assertEqual(res["zeroLayoutFallbackResult"]["bottom"], "")
        self.assertFalse(res["zeroLayoutFallbackResult"]["hidden"])

    def test_pack_schedule_lanes_min_visual_min_stacks_adjacent_30min_cards(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const items = [
  { id: 'a1', bot_id: 'bot-a', scheduled_at: '2026-12-14T08:00:00Z', duration_min: 30 }, // 17:00 KST
  { id: 'a2', bot_id: 'bot-a', scheduled_at: '2026-12-14T08:30:00Z', duration_min: 30 }, // 17:30 KST
  { id: 'a3', bot_id: 'bot-a', scheduled_at: '2026-12-14T09:00:00Z', duration_min: 30 }, // 18:00 KST
];
const packedVisual = Object.fromEntries(packScheduleLanes(items, { minVisualMin: 52 }).map(p => [p.id, p]));
const packedDefault = Object.fromEntries(packScheduleLanes(items).map(p => [p.id, p]));
console.log(JSON.stringify({ packedVisual, packedDefault }));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["packedVisual"]["a1"]["lane"], 0)
        self.assertEqual(res["packedVisual"]["a2"]["lane"], 1)
        self.assertEqual(res["packedVisual"]["a3"]["lane"], 0)
        self.assertEqual(res["packedVisual"]["a1"]["laneCount"], 2)
        # Default (no minVisualMin) preserves 100% backward-compatible sequential lane reuse
        self.assertEqual(res["packedDefault"]["a1"]["lane"], 0)
        self.assertEqual(res["packedDefault"]["a2"]["lane"], 0)
        self.assertEqual(res["packedDefault"]["a1"]["laneCount"], 1)

    def test_multiday_continuous_day_strip_boundaries_cards_2line_and_tooltip(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', alias: '헌터', status: 'online', role: 'dev' }];
const schedules = [
  { id: 'yday', bot_id: 'hunter', theme: '전날 점검', title: '어제 야간 배치 모니터링', why: '전날 데이터 확인', scheduled_at: '2026-12-13T12:00:00Z', duration_min: 60, status: 'done' }, // 12/13 21:00 KST
  { id: 'tday', bot_id: 'hunter', theme: 'Shipmas 해커톤', title: '실시간 결제 연동 API 키 발급 및 테스트', why: '데모 필수', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60, status: 'pending' }, // 12/14 10:00 KST
  { id: 'tmrw', bot_id: 'hunter', theme: '내일 일정', title: '최종 제출 전 성능 회귀 점검', why: '안정성 확보', scheduled_at: '2026-12-15T00:00:00Z', duration_min: 60, status: 'hold' }, // 12/15 09:00 KST
  { id: 'edge', bot_id: 'hunter', theme: '야간 경계', title: '자정 직전 마감 백업', why: '오버플로우 방지 검증', scheduled_at: '2026-12-15T14:30:00Z', duration_min: 30, status: 'pending' }, // 12/15 23:30 KST
];
const space = document.getElementById('scheduleSpace');
const meta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z') },
  {}
);
const axis = space.querySelector('#schedTimeAxis');
const frame = space.querySelector('.sched-timeline-frame');
const dayBands = Array.from(axis.querySelectorAll('.sched-day-band')).map(el => ({
  key: el.getAttribute('data-day-key'),
  boundary: el.getAttribute('data-day-boundary'),
  text: el.textContent,
}));
const boundaryAxisCells = axis.querySelectorAll('.sched-time-axis-cell[data-day-boundary="1"]').length;
const boundarySlots = space.querySelectorAll('#schedGrid .sched-slot[data-day-boundary="1"]').length;
const totalSlots = space.querySelectorAll('#schedGrid .sched-slot').length;
const cards = Object.fromEntries(Array.from(space.querySelectorAll('#schedGrid .sched-card')).map(c => [
  c.getAttribute('data-schedule-id'),
  {
    left: parseFloat(c.style.left),
    width: parseFloat(c.style.width),
    height: parseFloat(c.style.height),
    titleAttr: c.title,
    timeText: c.querySelector('.sched-card-time')?.textContent || '',
    themeText: c.querySelector('.sched-card-theme')?.textContent || '',
    titleText: c.querySelector('.sched-card-title')?.textContent || '',
  },
]));
console.log(JSON.stringify({
  meta,
  axisGridCols: axis.style.gridTemplateColumns,
  frameMinWidth: frame.style.minWidth,
  dayBands,
  boundaryAxisCells,
  boundarySlots,
  totalSlots,
  cards,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["totalSlots"], 72)
        self.assertEqual(res["axisGridCols"], "repeat(72, 180px)")
        self.assertEqual(res["frameMinWidth"], "13156px")
        self.assertEqual(len(res["dayBands"]), 3)
        self.assertEqual([b["key"] for b in res["dayBands"]], ["2026-12-13", "2026-12-14", "2026-12-15"])
        self.assertIn("오늘", res["dayBands"][1]["text"])
        self.assertEqual(res["boundaryAxisCells"], 3)
        self.assertEqual(res["boundarySlots"], 2)  # midnight dividers between day0/day1 and day1/day2
        cards = res["cards"]
        self.assertEqual(set(cards.keys()), {"yday", "tday", "tmrw", "edge"})
        self.assertLess(cards["yday"]["left"], cards["tday"]["left"])
        self.assertLess(cards["tday"]["left"], cards["tmrw"]["left"])
        self.assertLessEqual(cards["edge"]["left"] + cards["edge"]["width"], 12960)
        self.assertEqual(cards["tday"]["height"], 56)
        self.assertEqual(cards["tday"]["timeText"], "10:00")
        self.assertEqual(cards["tday"]["themeText"], "Shipmas 해커톤")
        self.assertIn("실시간 결제 연동", cards["tday"]["titleText"])
        self.assertIn("[Shipmas 해커톤]", cards["tday"]["titleAttr"])
        self.assertIn("10:00–11:00", cards["tday"]["titleAttr"])
        self.assertIn("미완료", cards["tday"]["titleAttr"])

    def test_active_bots_only_toggle_filters_empty_bots_with_empty_fallback(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [
  { id: 'bot-busy', alias: '헌터', status: 'online' },
  { id: 'bot-idle-1', alias: '세라', status: 'online' },
  { id: 'bot-idle-2', alias: '미라', status: 'offline' },
];
const schedules = [
  { id: 's1', bot_id: 'bot-busy', theme: '개발', title: '테스트 작성', why: '품질 확보', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60, status: 'pending' },
];
const space = document.getElementById('scheduleSpace');
const activeOnlyMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', activeBotsOnly: true },
  {}
);
const activeOnlyRows = Array.from(space.querySelectorAll('#schedBotRows .sched-bot-row')).map(n => n.getAttribute('data-bot-id'));

const allMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', activeBotsOnly: false },
  {}
);
const allRows = Array.from(space.querySelectorAll('#schedBotRows .sched-bot-row')).map(n => n.getAttribute('data-bot-id'));

const emptyFallbackMeta = renderScheduleTimelineGrid(
  space,
  { timezone: 'Asia/Seoul', bots, schedules: [] },
  { viewMode: 'day', anchorDate: '2026-12-14T02:00:00Z', activeBotsOnly: true },
  {}
);
const emptyFallbackRows = Array.from(space.querySelectorAll('#schedBotRows .sched-bot-row')).map(n => n.getAttribute('data-bot-id'));
console.log(JSON.stringify({ activeOnlyMeta, activeOnlyRows, allMeta, allRows, emptyFallbackMeta, emptyFallbackRows }));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["activeOnlyRows"], ["bot-busy"])
        self.assertEqual(res["activeOnlyMeta"]["activeBotCount"], 1)
        self.assertEqual(res["activeOnlyMeta"]["totalBotCount"], 3)
        self.assertEqual(len(res["allRows"]), 3)
        self.assertEqual(len(res["emptyFallbackRows"]), 3)

    def test_create_schedule_pan_handler_drag_suppresses_click_and_small_move_allows_click(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const scroller = document.getElementById('schedTimelineScroll');
const card = document.createElement('button');
card.type = 'button';
card.className = 'sched-card';
let cardClicks = 0;
scroller.appendChild(card);
scroller.scrollLeft = 500;

let now = 1000;
const handler = createSchedulePanHandler(scroller, { nowFn: () => now, thresholdPx: 5, suppressClickMs: 220 });
card.addEventListener('click', () => {
  if (handler.isClickSuppressed()) return;
  cardClicks += 1;
});

const fire = (target, type, props) => {
  const ev = new page.window.Event(type, { bubbles: true, cancelable: true });
  Object.assign(ev, props || {});
  target.dispatchEvent(ev);
  return ev;
};

// 1) Real drag (> 5px): pans scrollLeft, adds is-panning, suppresses click right after mouseup
fire(card, 'pointerdown', { button: 0, pointerType: 'mouse', clientX: 200 });
fire(scroller, 'pointermove', { clientX: 140 });
const panningDuringDrag = scroller.classList.contains('is-panning');
const scrollAfterDrag = scroller.scrollLeft;
fire(scroller, 'pointerup', { clientX: 140 });
const panningAfterDrag = scroller.classList.contains('is-panning');
const suppressedImmediately = handler.isClickSuppressed();
const clickEvDuringSuppress = fire(card, 'click', {});
const clicksWhileSuppressed = cardClicks;

// 2) After suppression window expires, normal click works
now += 250;
const clickEvAfterWindow = fire(card, 'click', {});
const clicksAfterWindow = cardClicks;

// 3) Tiny pointer jitter (<= 5px): never pans, does NOT suppress click
fire(card, 'pointerdown', { button: 0, pointerType: 'mouse', clientX: 300 });
fire(scroller, 'pointermove', { clientX: 297 });
const panningOnSmallMove = scroller.classList.contains('is-panning');
fire(scroller, 'pointerup', { clientX: 297 });
const suppressedOnSmallMove = handler.isClickSuppressed();
const clickEvAfterSmallMove = fire(card, 'click', {});
const clicksAfterSmallMove = cardClicks;

// 4) Shift + Wheel pans horizontally
fire(scroller, 'wheel', { shiftKey: true, deltaY: 120, deltaX: 0 });
const scrollAfterShiftWheel = scroller.scrollLeft;

handler.destroy();
console.log(JSON.stringify({
  panningDuringDrag,
  scrollAfterDrag,
  panningAfterDrag,
  suppressedImmediately,
  clickDefaultPreventedDuringSuppress: clickEvDuringSuppress.defaultPrevented,
  clicksWhileSuppressed,
  clickDefaultPreventedAfterWindow: clickEvAfterWindow.defaultPrevented,
  clicksAfterWindow,
  panningOnSmallMove,
  suppressedOnSmallMove,
  clickDefaultPreventedAfterSmallMove: clickEvAfterSmallMove.defaultPrevented,
  clicksAfterSmallMove,
  scrollAfterShiftWheel,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertTrue(res["panningDuringDrag"])
        self.assertEqual(res["scrollAfterDrag"], 560)
        self.assertFalse(res["panningAfterDrag"])
        self.assertTrue(res["suppressedImmediately"])
        self.assertTrue(res["clickDefaultPreventedDuringSuppress"])
        self.assertEqual(res["clicksWhileSuppressed"], 0)
        self.assertFalse(res["clickDefaultPreventedAfterWindow"])
        self.assertEqual(res["clicksAfterWindow"], 1)
        self.assertFalse(res["panningOnSmallMove"])
        self.assertFalse(res["suppressedOnSmallMove"])
        self.assertFalse(res["clickDefaultPreventedAfterSmallMove"])
        self.assertEqual(res["clicksAfterSmallMove"], 2)
        self.assertEqual(res["scrollAfterShiftWheel"], 680)

    def test_create_schedule_pan_handler_skips_touch_pointer_for_native_scroll(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const scroller = document.getElementById('schedTimelineScroll');
const card = document.createElement('button');
card.type = 'button';
card.className = 'sched-card';
let cardClicks = 0;
scroller.appendChild(card);
scroller.scrollLeft = 400;

let now = 2000;
const handler = createSchedulePanHandler(scroller, { nowFn: () => now, thresholdPx: 5, suppressClickMs: 220 });
card.addEventListener('click', () => {
  if (handler.isClickSuppressed()) return;
  cardClicks += 1;
});

const fire = (target, type, props) => {
  const ev = new page.window.Event(type, { bubbles: true, cancelable: true });
  Object.assign(ev, props || {});
  target.dispatchEvent(ev);
  return ev;
};

// Touch gesture: ignored by custom mouse panner so native touch scroll takes over
fire(card, 'pointerdown', { button: 0, pointerType: 'touch', clientX: 250 });
fire(scroller, 'pointermove', { pointerType: 'touch', clientX: 120 });
const touchPanning = scroller.classList.contains('is-panning');
const touchDragging = handler.isDragging();
const scrollAfterTouch = scroller.scrollLeft;
fire(scroller, 'pointerup', { pointerType: 'touch', clientX: 120 });
const suppressedAfterTouch = handler.isClickSuppressed();
fire(card, 'click', {});
const clicksAfterTouch = cardClicks;

// Mouse drag still works cleanly afterwards
fire(card, 'pointerdown', { button: 0, pointerType: 'mouse', clientX: 250 });
fire(scroller, 'pointermove', { pointerType: 'mouse', clientX: 180 });
const scrollAfterMouse = scroller.scrollLeft;
fire(scroller, 'pointerup', { pointerType: 'mouse', clientX: 180 });

handler.destroy();
console.log(JSON.stringify({
  touchPanning,
  touchDragging,
  scrollAfterTouch,
  suppressedAfterTouch,
  clicksAfterTouch,
  scrollAfterMouse,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertFalse(res["touchPanning"])
        self.assertFalse(res["touchDragging"])
        self.assertEqual(res["scrollAfterTouch"], 400)
        self.assertFalse(res["suppressedAfterTouch"])
        self.assertEqual(res["clicksAfterTouch"], 1)
        self.assertEqual(res["scrollAfterMouse"], 470)

    def test_render_schedule_agenda_list_groups_by_day_cards_select_and_empty_state(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [
  { id: 'hunter', alias: '헌터', status: 'online' },
  { id: 'sera', alias: '세라', status: 'offline' },
];
const schedules = [
  { id: 'ag-prev', bot_id: 'sera', theme: '전날 점검', title: '야간 로그 백업', why: '디스크 용량 확보 필수', scheduled_at: '2026-12-13T12:00:00Z', duration_min: 60, status: 'done' }, // 12/13 21:00-22:00 KST
  { id: 'ag-now1', bot_id: 'hunter', theme: 'Shipmas 해커톤', title: 'API Key 수령', why: '실시간 결제 연동 테스트 필수', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60, status: 'pending' }, // 12/14 10:00-11:00 KST
  { id: 'ag-now2', bot_id: 'hunter', theme: 'Shipmas 해커톤', title: '배포 검증', why: '무중단 전환 최종 확인', scheduled_at: '2026-12-14T04:30:00Z', duration_min: 90, status: 'deferred', defer_reason: '키 발급 지연' }, // 12/14 13:30-15:00 KST
  { id: 'ag-next', bot_id: 'sera', theme: '정기 점검', title: '알림 튜닝', why: '오탐 알림 비율 축소', scheduled_at: '2026-12-15T00:00:00Z', duration_min: 45, status: 'hold' }, // 12/15 09:00-09:45 KST
  { id: 'ag-out', bot_id: 'hunter', theme: '범위 외', title: '다음 주 일정', why: '3일 창 바깥', scheduled_at: '2026-12-20T01:00:00Z', duration_min: 60, status: 'pending' },
];
const agenda = document.getElementById('schedAgendaView');
const selected = [];
const emptyEvents = [];
const meta = renderScheduleAgendaList(
  agenda,
  { timezone: 'Asia/Seoul', bots, schedules },
  { anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z'), selectedId: 'ag-now2' },
  { onSelect: (item, btn) => selected.push({ id: item.id, tag: btn.tagName }) }
);

const days = Array.from(agenda.querySelectorAll('.sched-agenda-day')).map(d => ({
  key: d.getAttribute('data-day-key'),
  headText: d.querySelector('.sched-agenda-day-head')?.textContent || '',
  hasTodayPill: Boolean(d.querySelector('.sched-agenda-today-pill')),
  cardIds: Array.from(d.querySelectorAll('.sched-agenda-card')).map(c => c.getAttribute('data-schedule-id')),
}));

const cards = Object.fromEntries(Array.from(agenda.querySelectorAll('.sched-agenda-card')).map(c => [
  c.getAttribute('data-schedule-id'),
  {
    cls: c.className,
    pressed: c.getAttribute('aria-pressed'),
    time: c.querySelector('.sched-agenda-time')?.textContent || '',
    bot: c.querySelector('.sched-agenda-bot')?.textContent || '',
    hasDot: Boolean(c.querySelector('.sched-card-status-dot')),
    theme: c.querySelector('.sched-agenda-theme')?.textContent || '',
    title: c.querySelector('.sched-agenda-title')?.textContent || '',
    why: c.querySelector('.sched-agenda-why')?.textContent || '',
    deferredMark: c.querySelector('.sched-agenda-deferred')?.textContent || '',
  },
]));

agenda.querySelector('.sched-agenda-card[data-schedule-id="ag-now1"]').click();

// Empty state (Option b): dynamic .sched-agenda-empty inside #schedAgendaView, #schedEmptyState untouched
const emptyMeta = renderScheduleAgendaList(
  agenda,
  { timezone: 'Asia/Seoul', bots, schedules: [] },
  { anchorDate: '2026-12-14T02:00:00Z', nowMs: Date.parse('2026-12-14T02:30:00Z') },
  {
    onEmptyFill: () => emptyEvents.push('fill'),
    onEmptyAdd: () => emptyEvents.push('add'),
  }
);
const emptyBox = agenda.querySelector('.sched-agenda-empty');
const fillBtn = agenda.querySelector('[data-sched-agenda-action="fill"]');
const addBtn = agenda.querySelector('[data-sched-agenda-action="add"]');
if (fillBtn) fillBtn.click();
if (addBtn) addBtn.click();
const timelineEmptyStillInsideScroller = Boolean(document.querySelector('#schedTimelineScroll #schedEmptyState'));
const timelineEmptyStillHidden = document.getElementById('schedEmptyState').hidden;

console.log(JSON.stringify({
  meta,
  days,
  cards,
  selected,
  emptyMeta,
  hasEmptyBox: Boolean(emptyBox),
  fillText: fillBtn ? fillBtn.textContent : '',
  addText: addBtn ? addBtn.textContent : '',
  emptyEvents,
  timelineEmptyStillInsideScroller,
  timelineEmptyStillHidden,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["meta"]["renderedCards"], 4)
        self.assertEqual(res["meta"]["dayCount"], 3)
        self.assertEqual(res["meta"]["viewMode"], "agenda")
        self.assertEqual([d["key"] for d in res["days"]], ["2026-12-13", "2026-12-14", "2026-12-15"])
        self.assertFalse(res["days"][0]["hasTodayPill"])
        self.assertTrue(res["days"][1]["hasTodayPill"])
        self.assertIn("2026-12-14 (월)", res["days"][1]["headText"])
        self.assertIn("오늘", res["days"][1]["headText"])
        self.assertFalse(res["days"][2]["hasTodayPill"])
        self.assertEqual(res["days"][1]["cardIds"], ["ag-now1", "ag-now2"])

        cards = res["cards"]
        self.assertNotIn("ag-out", cards)
        self.assertEqual(cards["ag-now1"]["time"], "10:00–11:00")
        self.assertEqual(cards["ag-now1"]["bot"], "헌터")
        self.assertTrue(cards["ag-now1"]["hasDot"])
        self.assertEqual(cards["ag-now1"]["theme"], "Shipmas 해커톤")
        self.assertEqual(cards["ag-now1"]["title"], "API Key 수령")
        self.assertEqual(cards["ag-now1"]["why"], "실시간 결제 연동 테스트 필수")
        self.assertEqual(cards["ag-now1"]["deferredMark"], "")
        self.assertIn("sched-st-pending", cards["ag-now1"]["cls"])

        self.assertEqual(cards["ag-now2"]["time"], "13:30–15:00")
        self.assertEqual(cards["ag-now2"]["deferredMark"], "↪")
        self.assertIn("sched-st-deferred", cards["ag-now2"]["cls"])
        self.assertIn("is-selected", cards["ag-now2"]["cls"])
        self.assertEqual(cards["ag-now2"]["pressed"], "true")

        self.assertEqual(res["selected"], [{"id": "ag-now1", "tag": "BUTTON"}])
        self.assertEqual(res["emptyMeta"]["renderedCards"], 0)
        self.assertTrue(res["hasEmptyBox"])
        self.assertIn("허브봇", res["fillText"])
        self.assertIn("직접 일정 추가", res["addText"])
        self.assertEqual(res["emptyEvents"], ["fill", "add"])
        self.assertTrue(res["timelineEmptyStillInsideScroller"])
        self.assertTrue(res["timelineEmptyStillHidden"])

    def test_hubbot_stalled_tasks_chip_popover_and_actions(self) -> None:
        bar_start = self.html.index('<div id="hubbotNeedsYouBar"')
        bar_end = self.html.index('<div class="ktm-log-wrap">', bar_start)
        bar_markup = self.html[bar_start:bar_end]
        linkedom = _linkedom_path()
        if linkedom is None:
            self.skipTest("linkedom is required for HubBot Needs-You behavior tests")
        fn_names = (
            "hubBotPlainObject",
            "hubBotCount",
            "normalizeHubBotBriefing",
            "hubBotBriefingSummaryText",
            "hubBotStalledScheduleSource",
            "hubBotStalledScheduleInfo",
            "closeHubBotStalledPopover",
            "renderHubBotStalledPopover",
            "hubBotStalledPopoverCallbacks",
            "renderHubBotNeedsYouBar",
        )
        parts = [
            f"import {{ parseHTML }} from '{(linkedom / 'esm' / 'index.js').as_posix()}';",
            "const page = parseHTML('<!doctype html><html><body>' + " + json.dumps(bar_markup) + " + '</body></html>');",
            "const document = page.document;",
            "globalThis.document = document;",
            "const $ = id => document.getElementById(id);",
            "const t = (ko, en) => ko;",
            "const text = value => value == null ? '' : String(value);",
            "const setKubBtnLabel = (idOrEl, lbl) => { const el = typeof idOrEl === 'string' ? $(idOrEl) : idOrEl; if (!el) return; const s = el.querySelector('.kub-lbl'); if (s) s.textContent = lbl; else el.textContent = lbl; };",
            "const syncChatQuickToolsBellDot = () => {};",
            "const hubBotNeedsBarVisible = () => true;",
            "const hubBotSnapshotNumber = () => 0;",
            "const hubBotMemoriesCache = [];",
            "const hubBotMissionsCache = [];",
            "const hubBotRoutinesCache = [];",
            "const inspected = [];",
            "const openedRooms = [];",
            "const openTaskInspector = (id, btn) => inspected.push({ id, hasBtn: Boolean(btn) });",
            "const openMessengerRoom = (roomId, opts) => openedRooms.push({ roomId, opts });",
            "let hubBotBriefingCache = null;",
        ]
        for fn in fn_names:
            parts.append(_extract_top_level_function(self.html, fn))
        parts.append(r"""
const numericBriefing = normalizeHubBotBriefing({ stalled_tasks: 1, needs_you_count: 1 });
const fullBriefing = normalizeHubBotBriefing({
  needs_you_count: 1,
  stalled_tasks: [
    { id: 49, title: '결제 Webhook 타임아웃 복구', room_id: 'task:49', assignee_names: ['헌터', '세라'], idle_minutes: 42 },
  ],
});
hubBotBriefingCache = fullBriefing;
renderHubBotNeedsYouBar();

const stalledBtn = $('hubbotNeedsYouStalledBtn');
const popover = $('hubbotStalledPopover');

// Wire click toggle & Esc close identically to dashboard
stalledBtn.addEventListener('click', () => {
  if (!popover.hidden) { closeHubBotStalledPopover(false); return; }
  const b = normalizeHubBotBriefing(hubBotBriefingCache || {});
  renderHubBotStalledPopover(popover, b.stalled_task_items, hubBotStalledPopoverCallbacks());
  popover.hidden = false;
  stalledBtn.setAttribute('aria-expanded', 'true');
});
document.addEventListener('keydown', ev => {
  if ((ev.key === 'Escape' || ev.key === 'Esc') && !popover.hidden) closeHubBotStalledPopover(true);
});

const btnHiddenBefore = stalledBtn.hidden;
const btnText = stalledBtn.textContent.trim();
const btnTitle = stalledBtn.title;
const popHiddenInitial = popover.hidden;

// Click chip -> reveals task #49 details
stalledBtn.click();
const popHiddenAfterOpen = popover.hidden;
const ariaExpandedOpen = stalledBtn.getAttribute('aria-expanded');
const popText = popover.textContent;

// Click "업무 보기" -> calls openTaskInspector(49, btn) and closes popover
popover.querySelector('[data-stalled-action="inspect"]').click();
const popHiddenAfterInspect = popover.hidden;

// Re-open & click "대화방" -> calls openMessengerRoom('task:49', { explicitJump: true })
stalledBtn.click();
popover.querySelector('[data-stalled-action="room"]').click();
const popHiddenAfterRoom = popover.hidden;

// Re-open & press Escape -> closes popover
stalledBtn.click();
const escEv = new page.window.Event('keydown', { bubbles: true, cancelable: true });
escEv.key = 'Escape';
document.dispatchEvent(escEv);
const popHiddenAfterEsc = popover.hidden;
const ariaExpandedAfterEsc = stalledBtn.getAttribute('aria-expanded');

console.log(JSON.stringify({
  numericItems: numericBriefing.stalled_task_items,
  fullItems: fullBriefing.stalled_task_items,
  btnHiddenBefore,
  btnText,
  btnTitle,
  popHiddenInitial,
  popHiddenAfterOpen,
  ariaExpandedOpen,
  popText,
  popHiddenAfterInspect,
  popHiddenAfterRoom,
  popHiddenAfterEsc,
  ariaExpandedAfterEsc,
  inspected,
  openedRooms,
}));
""")
        res = _run_bun_json("\n\n".join(parts))
        self.assertEqual(res["numericItems"], [])
        self.assertEqual(len(res["fullItems"]), 1)
        self.assertEqual(res["fullItems"][0]["id"], 49)
        self.assertEqual(res["fullItems"][0]["assignee_names"], ["헌터", "세라"])
        self.assertEqual(res["fullItems"][0]["idle_minutes"], 42)
        self.assertFalse(res["btnHiddenBefore"])
        self.assertEqual(res["btnText"], "멈춘 업무 1")
        self.assertIn("결제 Webhook 타임아웃 복구", res["btnTitle"])
        self.assertTrue(res["popHiddenInitial"])
        self.assertFalse(res["popHiddenAfterOpen"])
        self.assertEqual(res["ariaExpandedOpen"], "true")
        self.assertIn("#49", res["popText"])
        self.assertIn("결제 Webhook 타임아웃 복구", res["popText"])
        self.assertIn("헌터, 세라", res["popText"])
        self.assertIn("42분 무응답", res["popText"])
        self.assertTrue(res["popHiddenAfterInspect"])
        self.assertEqual(res["inspected"], [{"id": 49, "hasBtn": True}])
        self.assertTrue(res["popHiddenAfterRoom"])
        self.assertEqual(res["openedRooms"], [{"roomId": "task:49", "opts": {"explicitJump": True}}])
        self.assertTrue(res["popHiddenAfterEsc"])
        self.assertEqual(res["ariaExpandedAfterEsc"], "false")

    def test_render_schedule_inspector_content_why_deferral_and_status_switcher(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', alias: '헌터' }];
const item = {
  id: 'sc-99',
  bot_id: 'hunter',
  theme: 'Shipmas 해커톤',
  title: 'API Key 수령',
  why: '실시간 결제 연동과 최종 데모 검증을 위해 반드시 오늘 확보해야 함',
  details: '파트너 포털 담당자에게 14시 재확인',
  scheduled_at: '2026-12-14T05:00:00Z',
  duration_min: 45,
  status: 'deferred',
  deferred_from: '2026-12-13T05:00:00Z',
  defer_reason: '파트너사 승인 지연',
  task_id: 42,
  room_id: 'grp:shipmas',
  managed_by: 'hubbot',
  updated_by: 'human',
  updated_at: '2026-12-14T01:00:00Z',
};
const events = [];
const meta = renderScheduleInspectorContent(item, bots, 'Asia/Seoul', {
  onStatusChange: (it, st) => events.push({ type: 'status', id: it.id, st }),
  onDeferSubmit: (it, patch) => events.push({ type: 'defer', id: it.id, patch }),
});
const drawer = document.getElementById('scheduleInspectorDrawer');
const activeBtns = Array.from(drawer.querySelectorAll('.sched-status-btn[aria-pressed="true"]')).map(b => b.getAttribute('data-sched-status'));

// Click "done" -> immediate status callback
drawer.querySelector('.sched-status-btn[data-sched-status="done"]').click();
// Click "deferred" -> opens inline defer form
drawer.querySelector('.sched-status-btn[data-sched-status="deferred"]').click();
const deferFormVisible = !document.getElementById('schedDeferForm').hidden;
document.getElementById('schedDeferAt').value = '2026-12-15T14:00';
document.getElementById('schedDeferReason').value = '일정 재조정';
document.getElementById('schedDeferForm').dispatchEvent(new page.window.Event('submit', { cancelable: true }));

console.log(JSON.stringify({
  meta,
  theme: document.getElementById('schedInspTheme').textContent,
  title: document.getElementById('schedInspTitle').textContent,
  whyHidden: document.getElementById('schedInspWhyBox').hidden,
  whyText: document.getElementById('schedInspWhy').textContent,
  botText: document.getElementById('schedInspBot').textContent,
  taskText: document.getElementById('schedInspTaskId').textContent,
  roomText: document.getElementById('schedInspRoomId').textContent,
  deferHistory: document.getElementById('schedInspDeferHistory').textContent,
  activeBtns,
  deferFormVisible,
  events,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["meta"]["status"], "deferred")
        self.assertTrue(res["meta"]["hasDeferHistory"])
        self.assertEqual(res["theme"], "Shipmas 해커톤")
        self.assertEqual(res["title"], "API Key 수령")
        self.assertFalse(res["whyHidden"])
        self.assertIn("최종 데모 검증", res["whyText"])
        self.assertEqual(res["botText"], "헌터")
        self.assertEqual(res["taskText"], "#42")
        self.assertEqual(res["roomText"], "grp:shipmas")
        self.assertIn("파트너사 승인 지연", res["deferHistory"])
        self.assertEqual(res["activeBtns"], ["deferred"])
        self.assertTrue(res["deferFormVisible"])
        self.assertEqual(res["events"][0], {"type": "status", "id": "sc-99", "st": "done"})
        self.assertEqual(res["events"][1]["type"], "defer")
        self.assertEqual(res["events"][1]["patch"]["defer_reason"], "일정 재조정")

    def test_render_schedule_inspector_content_wakeup_history_woken_and_unwoken(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', alias: '헌터' }];
const base = {
  id: 'sc-wh',
  bot_id: 'hunter',
  theme: 'Shipmas 해커톤',
  title: '자동 깨우기 점검',
  why: '예정 시각 알림 이력 검증',
  scheduled_at: '2026-12-14T01:00:00Z',
  duration_min: 60,
  status: 'pending',
};

const wokenMeta = renderScheduleInspectorContent(
  { ...base, last_wakeup_at: '2026-12-14T01:05:00Z', wakeup_count: 2 },
  bots,
  'Asia/Seoul',
  {}
);
const wokenEl = document.getElementById('schedInspWakeup');
const wokenLabel = document.getElementById('schedInspWakeupLabel').textContent;
const wokenText = wokenEl.textContent;
const wokenMuted = wokenEl.classList.contains('is-muted');

const unwokenMeta = renderScheduleInspectorContent(
  { ...base, last_wakeup_at: null, wakeup_count: 0 },
  bots,
  'Asia/Seoul',
  {}
);
const unwokenText = wokenEl.textContent;
const unwokenMuted = wokenEl.classList.contains('is-muted');

const countOnlyMeta = renderScheduleInspectorContent(
  { ...base, last_wakeup_at: null, wakeup_count: 3 },
  bots,
  'Asia/Seoul',
  {}
);
const countOnlyText = wokenEl.textContent;
const countOnlyMuted = wokenEl.classList.contains('is-muted');

const tsOnlyMeta = renderScheduleInspectorContent(
  { ...base, last_wakeup_at: '2026-12-14T01:05:00Z', wakeup_count: 0 },
  bots,
  'Asia/Seoul',
  {}
);
const tsOnlyText = wokenEl.textContent;

console.log(JSON.stringify({
  wokenMeta,
  wokenLabel,
  wokenText,
  wokenMuted,
  unwokenMeta,
  unwokenText,
  unwokenMuted,
  countOnlyMeta,
  countOnlyText,
  countOnlyMuted,
  tsOnlyMeta,
  tsOnlyText,
}));
""",
        )
        res = _run_bun_json(script)
        self.assertEqual(res["wokenLabel"], "자동 깨우기")
        self.assertTrue(res["wokenMeta"]["hasWakeup"])
        self.assertEqual(res["wokenMeta"]["wakeupCount"], 2)
        self.assertTrue(res["wokenText"].startswith("마지막 "))
        self.assertIn("10:05", res["wokenText"])
        self.assertIn("· 총 2회", res["wokenText"])
        self.assertFalse(res["wokenMuted"])

        self.assertFalse(res["unwokenMeta"]["hasWakeup"])
        self.assertEqual(res["unwokenMeta"]["wakeupCount"], 0)
        self.assertEqual(res["unwokenText"], "미발송")
        self.assertTrue(res["unwokenMuted"])

        self.assertTrue(res["countOnlyMeta"]["hasWakeup"])
        self.assertEqual(res["countOnlyText"], "총 3회")
        self.assertFalse(res["countOnlyMuted"])

        self.assertTrue(res["tsOnlyMeta"]["hasWakeup"])
        self.assertTrue(res["tsOnlyText"].startswith("마지막 "))
        self.assertIn("10:05", res["tsOnlyText"])
        self.assertNotIn("회", res["tsOnlyText"])

        # EN locale check
        en_script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', alias: 'Hunter' }];
const base = {
  id: 'sc-wh-en',
  bot_id: 'hunter',
  theme: 'Shipmas',
  title: 'Wakeup check',
  why: 'Verify EN wakeup rendering',
  scheduled_at: '2026-12-14T01:00:00Z',
  duration_min: 60,
  status: 'pending',
};
renderScheduleInspectorContent(
  { ...base, last_wakeup_at: '2026-12-14T01:05:00Z', wakeup_count: 2 },
  bots,
  'Asia/Seoul',
  {}
);
const wokenEl = document.getElementById('schedInspWakeup');
const enLabel = document.getElementById('schedInspWakeupLabel').textContent;
const enWokenText = wokenEl.textContent;
const enWokenMuted = wokenEl.classList.contains('is-muted');

renderScheduleInspectorContent(
  { ...base, last_wakeup_at: null, wakeup_count: 0 },
  bots,
  'Asia/Seoul',
  {}
);
const enUnwokenText = wokenEl.textContent;
const enUnwokenMuted = wokenEl.classList.contains('is-muted');
console.log(JSON.stringify({ enLabel, enWokenText, enWokenMuted, enUnwokenText, enUnwokenMuted }));
""",
        ).replace("const t = (ko, en) => ko;", "const t = (ko, en) => en;", 1)
        en_res = _run_bun_json(en_script)
        self.assertEqual(en_res["enLabel"], "Auto-wakeup")
        self.assertTrue(en_res["enWokenText"].startswith("Last "))
        self.assertIn("10:05", en_res["enWokenText"])
        self.assertIn("· 2x", en_res["enWokenText"])
        self.assertFalse(en_res["enWokenMuted"])
        self.assertEqual(en_res["enUnwokenText"], "None")
        self.assertTrue(en_res["enUnwokenMuted"])

    def test_render_schedule_inspector_wakeup_skip_reasons_and_clearing_ko(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', alias: '헌터' }];
const base = {
  id: 'sc-skip-ko',
  bot_id: 'hunter',
  theme: 'Shipmas',
  title: '깨우기 건너뜀 사유',
  why: 'skip reason rendering',
  scheduled_at: '2026-12-14T01:00:00Z',
  duration_min: 60,
  status: 'pending',
};
const readSkip = () => {
  const el = document.getElementById('schedInspWakeupSkip');
  const badge = el.querySelector('.sched-wakeup-reply-badge');
  return {
    hidden: el.hidden,
    text: el.textContent,
    badge: badge ? badge.textContent : null,
    muted: el.classList.contains('is-muted'),
    wakeup: document.getElementById('schedInspWakeup').textContent,
  };
};
const render = over => {
  renderScheduleInspectorContent({ ...base, ...over }, bots, 'Asia/Seoul', {});
  return readSkip();
};
const offlineZero = render({
  last_wakeup_at: null,
  wakeup_count: 0,
  last_wakeup_skip_reason: 'bot_offline',
  last_wakeup_skip_at: '2026-12-14T01:10:00Z',
});
const parentDone = render({
  last_wakeup_at: '2026-12-14T01:00:00Z',
  wakeup_count: 1,
  last_wakeup_skip_reason: 'parent_done',
  last_wakeup_skip_at: '2026-12-14T01:12:00Z',
});
const sendFailed = render({
  last_wakeup_at: '2026-12-14T01:00:00Z',
  wakeup_count: 1,
  last_wakeup_skip_reason: 'send_failed:peer_muted: paused',
  last_wakeup_skip_at: '2026-12-14T01:13:00Z',
});
const alreadyReplied = render({
  last_wakeup_at: '2026-12-14T01:00:00Z',
  wakeup_count: 1,
  last_wakeup_skip_reason: 'already_replied',
  last_wakeup_skip_at: '2026-12-14T01:14:00Z',
  last_wakeup_reply_message_id: 777,
});
const clean = render({
  last_wakeup_at: '2026-12-14T01:00:00Z',
  wakeup_count: 1,
  last_wakeup_skip_reason: null,
  last_wakeup_skip_at: null,
  last_wakeup_reply_message_id: null,
});
console.log(JSON.stringify({ offlineZero, parentDone, sendFailed, alreadyReplied, clean }));
""",
        )
        res = _run_bun_json(script)
        self.assertFalse(res["offlineZero"]["hidden"])
        self.assertEqual(res["offlineZero"]["wakeup"], "미발송")
        self.assertIn("건너뜀: 봇 오프라인", res["offlineZero"]["text"])
        self.assertFalse(res["offlineZero"]["muted"])
        self.assertIn("건너뜀: 연결 작업 종료", res["parentDone"]["text"])
        self.assertIn("건너뜀: 전송 실패: peer_muted: paused", res["sendFailed"]["text"])
        self.assertIn("건너뜀: 이미 응답함", res["alreadyReplied"]["text"])
        self.assertEqual(res["alreadyReplied"]["badge"], "#777")
        self.assertTrue(res["clean"]["hidden"])
        self.assertEqual(res["clean"]["text"], "")
        self.assertIsNone(res["clean"]["badge"])
        self.assertTrue(res["clean"]["muted"])

    def test_render_schedule_inspector_wakeup_skip_reasons_en(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', alias: 'Hunter' }];
const base = {
  id: 'sc-skip-en',
  bot_id: 'hunter',
  theme: 'Shipmas',
  title: 'Wakeup skip reasons',
  why: 'EN skip reason rendering',
  scheduled_at: '2026-12-14T01:00:00Z',
  duration_min: 60,
  status: 'pending',
};
const readSkip = () => {
  const el = document.getElementById('schedInspWakeupSkip');
  const badge = el.querySelector('.sched-wakeup-reply-badge');
  return {
    hidden: el.hidden,
    text: el.textContent,
    badge: badge ? badge.textContent : null,
    wakeup: document.getElementById('schedInspWakeup').textContent,
  };
};
const render = over => {
  renderScheduleInspectorContent({ ...base, ...over }, bots, 'Asia/Seoul', {});
  return readSkip();
};
const offlineZero = render({
  last_wakeup_at: null,
  wakeup_count: 0,
  last_wakeup_skip_reason: 'bot_offline',
  last_wakeup_skip_at: '2026-12-14T01:10:00Z',
});
const parentDone = render({
  last_wakeup_at: '2026-12-14T01:00:00Z',
  wakeup_count: 1,
  last_wakeup_skip_reason: 'parent_done',
  last_wakeup_skip_at: '2026-12-14T01:12:00Z',
});
const sendFailed = render({
  last_wakeup_at: '2026-12-14T01:00:00Z',
  wakeup_count: 1,
  last_wakeup_skip_reason: 'send_failed:peer_muted: paused',
  last_wakeup_skip_at: '2026-12-14T01:13:00Z',
});
const alreadyReplied = render({
  last_wakeup_at: '2026-12-14T01:00:00Z',
  wakeup_count: 1,
  last_wakeup_skip_reason: 'already_replied',
  last_wakeup_skip_at: '2026-12-14T01:14:00Z',
  last_wakeup_reply_message_id: 778,
});
console.log(JSON.stringify({ offlineZero, parentDone, sendFailed, alreadyReplied }));
""",
        ).replace("const t = (ko, en) => ko;", "const t = (ko, en) => en;", 1)
        res = _run_bun_json(script)
        self.assertEqual(res["offlineZero"]["wakeup"], "None")
        self.assertIn("Skipped: Bot offline", res["offlineZero"]["text"])
        self.assertIn("Skipped: Parent task finished", res["parentDone"]["text"])
        self.assertIn("Skipped: Send failed: peer_muted: paused", res["sendFailed"]["text"])
        self.assertIn("Skipped: Already replied", res["alreadyReplied"]["text"])
        self.assertEqual(res["alreadyReplied"]["badge"], "#778")

    def test_defer_rearm_checkbox_reset_preserve_and_patch_shape(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const bots = [{ id: 'hunter', alias: '헌터' }];
const base = {
  id: 'sc-rearm-form',
  bot_id: 'hunter',
  theme: 'Shipmas',
  title: '재무장 체크박스',
  why: 're-arm checkbox behavior',
  scheduled_at: '2026-12-14T01:00:00Z',
  duration_min: 60,
  status: 'pending',
};
const captured = [];
const callbacks = { onDeferSubmit: (it, patch) => captured.push({ id: it.id, patch }) };
const submitDefer = () => {
  document.querySelector('.sched-status-btn[data-sched-status="deferred"]').click();
  document.getElementById('schedDeferAt').value = '2026-12-15T14:00';
  document.getElementById('schedDeferReason').value = '사유';
  document.getElementById('schedDeferForm').dispatchEvent(new page.window.Event('submit', { cancelable: true }));
};
renderScheduleInspectorContent(base, bots, 'Asia/Seoul', callbacks);
const rearm = document.getElementById('schedDeferRearm');
const initiallyUnchecked = rearm.checked === false;
rearm.checked = true;
renderScheduleInspectorContent(base, bots, 'Asia/Seoul', callbacks);
const preservedOnSameItem = rearm.checked === true;
submitDefer();
renderScheduleInspectorContent({ ...base, id: 'sc-rearm-other' }, bots, 'Asia/Seoul', callbacks);
const resetOnFreshItem = rearm.checked === false;
submitDefer();
console.log(JSON.stringify({ initiallyUnchecked, preservedOnSameItem, resetOnFreshItem, captured }));
""",
        )
        res = _run_bun_json(script)
        self.assertTrue(res["initiallyUnchecked"])
        self.assertTrue(res["preservedOnSameItem"])
        self.assertTrue(res["resetOnFreshItem"])
        self.assertEqual(len(res["captured"]), 2)
        self.assertEqual(res["captured"][0]["id"], "sc-rearm-form")
        self.assertEqual(res["captured"][0]["patch"]["re_arm"], True)
        self.assertEqual(res["captured"][0]["patch"]["defer_reason"], "사유")
        self.assertEqual(res["captured"][1]["id"], "sc-rearm-other")
        self.assertNotIn("re_arm", res["captured"][1]["patch"])
        self.assertEqual(res["captured"][1]["patch"]["defer_reason"], "사유")

    def test_build_schedule_inspector_callbacks_defer_rearm_exact_patch_bodies_ko_en(self) -> None:
        body = r"""
const apiCalls = [];
const toasts = [];
const getScheduleState = () => ({ bots: [], schedules: [] });
const api = async (path, opts) => {
  apiCalls.push({ path, method: opts.method, body: opts.body });
  return { schedule: null };
};
const showToast = (message, kind) => toasts.push({ message, kind });
const loadSchedules = async () => {};
const openScheduleInspector = () => {};
const callbacks = buildScheduleInspectorCallbacks(false);
const item = { id: 321, bot_id: 'hunter', theme: 'Shipmas', title: 'Exact PATCH', status: 'deferred' };
await callbacks.onDeferSubmit(item, {
  scheduled_at: '2026-12-15T05:00:00.000Z',
  defer_reason: '일정 재조정',
});
await callbacks.onDeferSubmit(item, {
  scheduled_at: '2026-12-16T05:00:00.000Z',
  defer_reason: '재무장',
  re_arm: true,
});
console.log(JSON.stringify({ apiCalls, toasts }));
"""
        expected_bodies = [
            '{"status":"deferred","scheduled_at":"2026-12-15T05:00:00.000Z","defer_reason":"일정 재조정","updated_by":"human"}',
            '{"status":"pending","scheduled_at":"2026-12-16T05:00:00.000Z","defer_reason":"재무장","re_arm":true,"updated_by":"human"}',
        ]
        for locale, expected_toasts in (
            ("ko", ["일정을 이연했습니다.", "일정을 재무장했습니다."]),
            ("en", ["Schedule deferred.", "Schedule re-armed."]),
        ):
            with self.subTest(locale=locale):
                script = _build_bun_harness(
                    self.html,
                    body,
                    extra_functions=("buildScheduleInspectorCallbacks",),
                )
                if locale == "en":
                    script = script.replace("const t = (ko, en) => ko;", "const t = (ko, en) => en;", 1)
                res = _run_bun_json(script)
                self.assertEqual([call["path"] for call in res["apiCalls"]], ["/api/schedules/321", "/api/schedules/321"])
                self.assertEqual([call["method"] for call in res["apiCalls"]], ["PATCH", "PATCH"])
                self.assertEqual([call["body"] for call in res["apiCalls"]], expected_bodies)
                self.assertEqual([toast["message"] for toast in res["toasts"]], expected_toasts)
                self.assertEqual([toast["kind"] for toast in res["toasts"]], ["success", "success"])

    def test_handle_linear_shortcut_gs_preserves_existing_chords(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const g = handleLinearShortcut('g', null, false);
console.log(JSON.stringify({
  gs: handleLinearShortcut('s', g.nextChord, false),
  gb: handleLinearShortcut('b', g.nextChord, false),
  gt: handleLinearShortcut('t', g.nextChord, false),
  j: handleLinearShortcut('j', null, false),
  focused: handleLinearShortcut('s', g.nextChord, true),
}));
""",
            extra_functions=("handleLinearShortcut",),
        )
        res = _run_bun_json(script)
        self.assertEqual(res["gs"]["action"], "nav_schedule")
        self.assertEqual(res["gb"]["action"], "nav_board")
        self.assertEqual(res["gt"]["action"], "nav_topology")
        self.assertEqual(res["j"]["action"], "nav_next")
        self.assertIsNone(res["focused"]["action"])

    def test_mobile_filter_toggle_click_and_active_count_badge(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const space = document.getElementById('scheduleSpace');
const btn = document.getElementById('schedMobileFilterBtn');
const badge = document.getElementById('schedMobileFilterBadge');
const st = { themeFilter: '', searchQuery: '', activeBotsOnly: true, mobileFiltersOpen: false };
const handle = wireScheduleMobileFilterToggle(space, btn, st);

const initial = {
  hasBtn: Boolean(btn),
  hasHiddenAttr: btn ? btn.hasAttribute('hidden') : true,
  hasAskHubbot: Boolean(document.getElementById('schedAskHubbotBtn')),
  hasFilterTools: Boolean(space.querySelector('.schedule-filter-tools')),
  openClass: space.classList.contains('mobile-filters-open'),
  ariaExpanded: btn.getAttribute('aria-expanded'),
  badgeHidden: badge.hidden,
  badgeText: badge.textContent,
  hasActiveCls: btn.classList.contains('has-active-filters'),
};

btn.click();
const afterFirstClick = {
  openClass: space.classList.contains('mobile-filters-open'),
  ariaExpanded: btn.getAttribute('aria-expanded'),
  stateOpen: st.mobileFiltersOpen,
};

btn.click();
const afterSecondClick = {
  openClass: space.classList.contains('mobile-filters-open'),
  ariaExpanded: btn.getAttribute('aria-expanded'),
  stateOpen: st.mobileFiltersOpen,
};

st.themeFilter = 'Shipmas 해커톤';
const oneRes = handle.sync();
const oneFilter = {
  count: oneRes.activeCount,
  badgeHidden: badge.hidden,
  badgeText: badge.textContent,
  hasActiveCls: btn.classList.contains('has-active-filters'),
};

st.searchQuery = 'API';
const twoRes = handle.sync();
const twoFilters = {
  count: twoRes.activeCount,
  badgeHidden: badge.hidden,
  badgeText: badge.textContent,
  hasActiveCls: btn.classList.contains('has-active-filters'),
};

st.themeFilter = '';
st.searchQuery = '   ';
const clearedRes = handle.sync();
const cleared = {
  count: clearedRes.activeCount,
  badgeHidden: badge.hidden,
  badgeText: badge.textContent,
  hasActiveCls: btn.classList.contains('has-active-filters'),
};

console.log(JSON.stringify({
  initial,
  afterFirstClick,
  afterSecondClick,
  oneFilter,
  twoFilters,
  cleared,
}));
""",
            extra_functions=(
                "countScheduleSecondaryFilters",
                "syncScheduleMobileFiltersUi",
                "wireScheduleMobileFilterToggle",
            ),
        )
        res = _run_bun_json(script)
        self.assertTrue(res["initial"]["hasBtn"])
        self.assertFalse(res["initial"]["hasHiddenAttr"])
        self.assertTrue(res["initial"]["hasAskHubbot"])
        self.assertTrue(res["initial"]["hasFilterTools"])
        self.assertFalse(res["initial"]["openClass"])
        self.assertEqual(res["initial"]["ariaExpanded"], "false")
        self.assertTrue(res["initial"]["badgeHidden"])
        self.assertEqual(res["initial"]["badgeText"], "")
        self.assertFalse(res["initial"]["hasActiveCls"])

        self.assertTrue(res["afterFirstClick"]["openClass"])
        self.assertEqual(res["afterFirstClick"]["ariaExpanded"], "true")
        self.assertTrue(res["afterFirstClick"]["stateOpen"])

        self.assertFalse(res["afterSecondClick"]["openClass"])
        self.assertEqual(res["afterSecondClick"]["ariaExpanded"], "false")
        self.assertFalse(res["afterSecondClick"]["stateOpen"])

        self.assertEqual(res["oneFilter"]["count"], 1)
        self.assertFalse(res["oneFilter"]["badgeHidden"])
        self.assertEqual(res["oneFilter"]["badgeText"], "1")
        self.assertTrue(res["oneFilter"]["hasActiveCls"])

        self.assertEqual(res["twoFilters"]["count"], 2)
        self.assertFalse(res["twoFilters"]["badgeHidden"])
        self.assertEqual(res["twoFilters"]["badgeText"], "2")
        self.assertTrue(res["twoFilters"]["hasActiveCls"])

        self.assertEqual(res["cleared"]["count"], 0)
        self.assertTrue(res["cleared"]["badgeHidden"])
        self.assertEqual(res["cleared"]["badgeText"], "")
        self.assertFalse(res["cleared"]["hasActiveCls"])

    def test_style02_chamfer_svg_geometry_radar_ring_timeline_and_agenda(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
const space = document.getElementById('scheduleSpace');
const bots = [
  { id: 'mac', alias: '맥대표', role: 'openbot', online: true },
  { id: 'subs', alias: '섭스', role: 'openbot', online: true },
];
const schedules = [
  {
    id: 'ch-day-1',
    bot_id: 'mac',
    theme: '아침 브리핑',
    title: '아침 브리핑 (매일 09:40 루틴)',
    why: '정기 루틴 점검',
    scheduled_at: '2026-12-15T00:40:00Z', // 09:40 KST
    duration_min: 60,
    status: 'pending',
  },
  {
    id: 'ch-day-2',
    bot_id: 'subs',
    theme: '구독·결제 관리',
    title: '구독 메일 스캔 루틴',
    why: '결제 이상 조기 감지',
    scheduled_at: '2026-12-15T00:00:00Z', // 09:00 KST
    duration_min: 120,
    status: 'done',
  },
];

// 1. Timeline Day view
renderScheduleTimelineGrid(
  space,
  { bots, schedules, timezone: 'Asia/Seoul' },
  { viewMode: 'day', anchorDate: '2026-12-15T00:00:00Z', nowMs: Date.parse('2026-12-15T00:15:00Z'), selectedId: 'ch-day-2' },
  {}
);

const inspectCard = c => {
  const svg = c.querySelector('.sched-chamfer-svg');
  const bg = c.querySelector('.sched-chamfer-bg');
  const hv = c.querySelector('.sched-chamfer-hover');
  const tri = c.querySelector('.sched-chamfer-tri');
  const triAct = c.querySelector('.sched-chamfer-tri-active');
  const radar = c.querySelector('.sched-card-status-dot .sched-radar-ring');
  return {
    id: c.getAttribute('data-schedule-id'),
    width: parseFloat(c.style.width || '0'),
    height: parseFloat(c.style.height || '0'),
    svgTag: svg ? svg.tagName.toLowerCase() : null,
    svgAriaHidden: svg ? svg.getAttribute('aria-hidden') : null,
    viewBox: svg ? svg.getAttribute('viewBox') : null,
    preserveAspectRatio: svg ? svg.getAttribute('preserveAspectRatio') : null,
    bgD: bg ? bg.getAttribute('d') : null,
    hoverD: hv ? hv.getAttribute('d') : null,
    bgVectorEffect: bg ? bg.getAttribute('vector-effect') : null,
    triPts: tri ? tri.getAttribute('points') : null,
    triActPts: triAct ? triAct.getAttribute('points') : null,
    hasRadar: Boolean(radar),
    radarAriaHidden: radar ? radar.getAttribute('aria-hidden') : null,
  };
};

const dayCards = Object.fromEntries(
  Array.from(space.querySelectorAll('#schedGrid .sched-card')).map(c => [c.getAttribute('data-schedule-id'), inspectCard(c)])
);
const todayAxisCell = space.querySelector('#schedTimeAxis .sched-time-axis-cell.is-today');
const todayAxisPill = todayAxisCell ? todayAxisCell.querySelector('.sched-axis-today-pill') : null;

// 2. Timeline Week view
renderScheduleTimelineGrid(
  space,
  { bots, schedules, timezone: 'Asia/Seoul' },
  { viewMode: 'week', anchorDate: '2026-12-15T00:00:00Z', nowMs: Date.parse('2026-12-15T00:15:00Z'), selectedId: 'ch-day-1' },
  {}
);
const weekCard = inspectCard(space.querySelector('#schedGrid .sched-card[data-schedule-id="ch-day-1"]'));

// 3. Direct buildScheduleCardElement with string width only (no widthPx)
const directEl = buildScheduleCardElement(
  schedules[0],
  { left: '10px', width: '240px', top: '8px', height: '56px', timeLabel: '09:40' },
  null,
  null
);
const directCard = inspectCard(directEl);

// 4. Agenda view (without ResizeObserver first, then with mocked ResizeObserver)
const agendaEl = document.getElementById('schedAgendaView');
renderScheduleAgendaList(
  agendaEl,
  { bots, schedules, timezone: 'Asia/Seoul' },
  { anchorDate: '2026-12-15T00:00:00Z', nowMs: Date.parse('2026-12-15T00:15:00Z'), selectedId: 'ch-day-2' },
  {}
);
const agendaInitial = inspectCard(agendaEl.querySelector('.sched-agenda-card[data-schedule-id="ch-day-2"]'));

let roDisconnected = 0;
let roCallback = null;
const observedEls = [];
globalThis.ResizeObserver = class MockResizeObserver {
  constructor(cb) { roCallback = cb; }
  observe(el) { observedEls.push(el); }
  disconnect() { roDisconnected += 1; }
};
renderScheduleAgendaList(
  agendaEl,
  { bots, schedules, timezone: 'Asia/Seoul' },
  { anchorDate: '2026-12-15T00:00:00Z', nowMs: Date.parse('2026-12-15T00:15:00Z'), selectedId: 'ch-day-2' },
  {}
);
const targetAgendaCard = agendaEl.querySelector('.sched-agenda-card[data-schedule-id="ch-day-2"]');
roCallback([{ target: targetAgendaCard, borderBoxSize: [{ inlineSize: 380, blockSize: 84 }] }]);
const agendaResized = inspectCard(targetAgendaCard);

// Re-render must cleanly disconnect prior ResizeObserver
renderScheduleAgendaList(
  agendaEl,
  { bots, schedules, timezone: 'Asia/Seoul' },
  { anchorDate: '2026-12-15T00:00:00Z', nowMs: Date.parse('2026-12-15T00:15:00Z'), selectedId: 'ch-day-2' },
  {}
);

console.log(JSON.stringify({
  dayCards,
  todayAxisText: todayAxisCell ? todayAxisCell.textContent : '',
  todayAxisPillText: todayAxisPill ? todayAxisPill.textContent : '',
  weekCard,
  directCard,
  agendaInitial,
  agendaResized,
  roObservedCount: observedEls.length,
  roDisconnected,
}));
""",
        )
        res = _run_bun_json(script)

        def expected_chamfer(w: int, h: int) -> tuple[str, str]:
            def fmt(val: float) -> str:
                rounded = round(val, 2)
                return str(int(rounded)) if rounded == int(rounded) else f"{rounded:g}"

            d = (
                f"M 7.75 0.75 "
                f"L {fmt(w - 10.75)} 0.75 "
                f"L {fmt(w - 0.75)} 10.75 "
                f"L {fmt(w - 0.75)} {fmt(h - 7.75)} "
                f"Q {fmt(w - 0.75)} {fmt(h - 0.75)} {fmt(w - 7.75)} {fmt(h - 0.75)} "
                f"L 7.75 {fmt(h - 0.75)} "
                f"Q 0.75 {fmt(h - 0.75)} 0.75 {fmt(h - 7.75)} "
                f"L 0.75 7.75 "
                f"Q 0.75 0.75 7.75 0.75 Z"
            )
            pts = f"{fmt(w - 7)},0.75 {fmt(w - 0.75)},0.75 {fmt(w - 0.75)},7"
            return d, pts

        # Day view timeline cards match exact computed widths & 56px height
        for cid in ("ch-day-1", "ch-day-2"):
            card = res["dayCards"][cid]
            w = int(card["width"])
            h = int(card["height"])
            self.assertEqual(h, 56)
            self.assertEqual(card["svgTag"], "svg")
            self.assertEqual(card["svgAriaHidden"], "true")
            self.assertEqual(card["viewBox"], f"0 0 {w} 56")
            exp_d, exp_pts = expected_chamfer(w, 56)
            self.assertEqual(card["bgD"], exp_d)
            self.assertEqual(card["hoverD"], exp_d)
            self.assertEqual(card["triPts"], exp_pts)
            self.assertEqual(card["triActPts"], exp_pts)
            self.assertTrue(card["hasRadar"])
            self.assertEqual(card["radarAriaHidden"], "true")

        # 120m card must be wider than 60m card and have distinct chamfer geometry
        self.assertGreater(res["dayCards"]["ch-day-2"]["width"], res["dayCards"]["ch-day-1"]["width"])
        self.assertNotEqual(res["dayCards"]["ch-day-2"]["bgD"], res["dayCards"]["ch-day-1"]["bgD"])

        # Today axis pill wraps label cleanly
        self.assertEqual(res["todayAxisPillText"], "09:00")
        self.assertEqual(res["todayAxisText"], "09:00")

        # Week view card (230 - 12 = 218px x 56px)
        wk = res["weekCard"]
        self.assertEqual(wk["viewBox"], "0 0 218 56")
        wk_d, wk_pts = expected_chamfer(218, 56)
        self.assertEqual(wk["bgD"], wk_d)
        self.assertEqual(wk["triPts"], wk_pts)
        self.assertTrue(wk["hasRadar"])

        # Direct call with string width '240px' parses W=240 cleanly
        dc = res["directCard"]
        self.assertEqual(dc["viewBox"], "0 0 240 56")
        dc_d, dc_pts = expected_chamfer(240, 56)
        self.assertEqual(dc["bgD"], dc_d)
        self.assertEqual(dc["triPts"], dc_pts)

        # Agenda initial (320x76 + non-scaling-stroke + radar ring)
        ag0 = res["agendaInitial"]
        self.assertEqual(ag0["viewBox"], "0 0 320 76")
        self.assertEqual(ag0["preserveAspectRatio"], "none")
        self.assertEqual(ag0["bgVectorEffect"], "non-scaling-stroke")
        ag0_d, ag0_pts = expected_chamfer(320, 76)
        self.assertEqual(ag0["bgD"], ag0_d)
        self.assertEqual(ag0["hoverD"], ag0_d)
        self.assertEqual(ag0["triPts"], ag0_pts)
        self.assertEqual(ag0["triActPts"], ag0_pts)
        self.assertTrue(ag0["hasRadar"])

        # Agenda ResizeObserver updates viewBox + chamfer path + triangle points and disconnects on re-render
        ag1 = res["agendaResized"]
        self.assertEqual(ag1["viewBox"], "0 0 380 84")
        ag1_d, ag1_pts = expected_chamfer(380, 84)
        self.assertEqual(ag1["bgD"], ag1_d)
        self.assertEqual(ag1["hoverD"], ag1_d)
        self.assertEqual(ag1["triPts"], ag1_pts)
        self.assertEqual(ag1["triActPts"], ag1_pts)
        self.assertGreaterEqual(res["roObservedCount"], 2)
        self.assertGreaterEqual(res["roDisconnected"], 1)

    def test_agenda_left_bot_rail_static_markup_and_css_contracts(self) -> None:
        space_m = re.search(r'<section id="scheduleSpace"[\s\S]*?</section>', self.html)
        self.assertIsNotNone(space_m)
        assert space_m is not None
        space_html = space_m.group(0)
        self.assertIn('id="schedAgendaRail" class="sched-agenda-rail"', space_html)
        self.assertRegex(
            space_html,
            r'id="schedAgendaRail"[^>]*></div>\s*<div id="schedAgendaView" class="sched-agenda-view"',
        )
        css_start = self.html.index(":root{\n --sched-accent:")
        css_end = self.html.index("</style>", css_start)
        sched_css = self.html[css_start:css_end]
        body_idx = sched_css.index(".schedule-body{")
        agenda_idx = sched_css.index(".sched-agenda-view{")
        rail_idx = sched_css.index(".sched-agenda-rail{")
        self.assertGreater(agenda_idx, body_idx)
        self.assertGreater(rail_idx, agenda_idx)
        self.assertIn("min-width:0", sched_css[agenda_idx : sched_css.index("}", agenda_idx)])
        self.assertIn(".sched-agenda-rail-head{", sched_css)
        self.assertIn(".sched-agenda-rail-row{", sched_css)
        self.assertIn(".sched-agenda-rail-row.is-active{", sched_css)
        self.assertIn("@media (min-width: 761px){.sched-agenda-load-strip{display:none}}", sched_css)
        mob_idx = sched_css.index("@media (max-width: 760px){")
        mob_css = sched_css[mob_idx:]
        self.assertIn(".sched-agenda-rail{display:none!important}", mob_css)

    def test_agenda_left_bot_rail_switching_empty_bot_and_dom_child_order(self) -> None:
        script = _build_bun_harness(
            self.html,
            r"""
var schedulePointerGesture = null;
var scheduleRenderDeferred = false;
var _scheduleStateStore = {
  viewMode: 'agenda',
  anchorDate: new Date('2026-12-14T02:00:00Z'),
  timezone: 'Asia/Seoul',
  statusFilter: 'all',
  botFilter: '',
  themeFilter: '',
  searchQuery: '',
  activeBotsOnly: false,
  selectedId: null,
  inspectorOpen: false,
  isComplete: true,
  schedules: [
    { id: 'r-a1', bot_id: 'bot-a', theme: 'ops', title: 'Alpha morning', why: 'check', scheduled_at: '2026-12-14T01:00:00Z', duration_min: 60, status: 'pending' },
    { id: 'r-a2', bot_id: 'bot-a', theme: 'ops', title: 'Alpha noon', why: 'verify', scheduled_at: '2026-12-14T03:00:00Z', duration_min: 30, status: 'done' },
    { id: 'r-b1', bot_id: 'bot-b', theme: 'ops', title: 'Beta review', why: 'review', scheduled_at: '2026-12-14T02:00:00Z', duration_min: 45, status: 'pending' },
  ],
  bots: [
    { id: 'bot-a', alias: '가온봇', status: 'online', online: true },
    { id: 'bot-b', alias: '나래봇', status: 'busy', online: true },
    { id: 'bot-c', alias: '다온봇', status: 'offline', online: false },
  ],
};
function getScheduleState() { return _scheduleStateStore; }
function $(id) { return document.getElementById(id); }
function cancelSchedulePointerGesture() {}
function updateScheduleToolbarUi() {}
function updateScheduleActiveBotsToggle() {}
function openScheduleInspector() {}
function openScheduleEditDialog() {}
function openHubBotWithSchedulePrompt() {}
const hashWrites = [];
function writeWorkspaceRouteHash(mode) { hashWrites.push(mode + ':' + _scheduleStateStore.botFilter); }

// Seed #schedBotFilter options so sync can be verified
const botSel = document.getElementById('schedBotFilter');
for (const b of _scheduleStateStore.bots) {
  const opt = document.createElement('option');
  opt.value = b.id;
  opt.textContent = b.alias;
  botSel.appendChild(opt);
}

const bodyEl = document.querySelector('#scheduleSpace .schedule-body');
const rail = document.getElementById('schedAgendaRail');
const agenda = document.getElementById('schedAgendaView');
const siblingOrderOk = Boolean(rail && agenda && rail.parentNode === bodyEl && rail.nextElementSibling === agenda);

// 1. Render Agenda mode (All bots)
renderScheduleView();
const snapshotRail = () => ({
  railHidden: rail.hidden,
  agendaHidden: agenda.hidden,
  headText: rail.querySelector('.sched-agenda-rail-head')?.textContent || '',
  rows: Array.from(rail.querySelectorAll('.sched-agenda-rail-row')).map(btn => ({
    botId: btn.getAttribute('data-bot-id'),
    active: btn.classList.contains('is-active'),
    pressed: btn.getAttribute('aria-pressed'),
    name: btn.querySelector('.sched-agenda-rail-name')?.textContent || '',
    sub: btn.querySelector('.sched-agenda-rail-sub')?.textContent || '',
    count: btn.querySelector('.sched-agenda-rail-count')?.textContent || '',
    status: btn.querySelector('.sched-status-dot')?.getAttribute('data-bot-status') || '',
  })),
  cardIds: Array.from(agenda.querySelectorAll('.sched-agenda-card')).map(c => c.getAttribute('data-schedule-id')),
  hasEmpty: Boolean(agenda.querySelector('.sched-agenda-empty')),
  child0Class: agenda.childNodes[0] ? String(agenda.childNodes[0].className || '') : '',
  child1Class: agenda.childNodes[1] ? String(agenda.childNodes[1].className || '') : '',
  selectValue: (() => {
    const selOpt = Array.from(botSel.querySelectorAll('option')).find(o => o.selected);
    return selOpt ? String(selOpt.value || selOpt.getAttribute('value') || '') : String(botSel.value || '');
  })(),
  botFilter: _scheduleStateStore.botFilter,
});

const initial = snapshotRail();

// 2. Click Bot A -> filters to Bot A while keeping Bot B & Bot C visible in rail
rail.querySelector('.sched-agenda-rail-row[data-bot-id="bot-a"]').click();
const afterBotA = snapshotRail();

// 3. Direct Bot A -> Bot B switch without returning to All first
rail.querySelector('.sched-agenda-rail-row[data-bot-id="bot-b"]').click();
const afterBotB = snapshotRail();

// 4. Second click on already-selected Bot B toggles back to All
rail.querySelector('.sched-agenda-rail-row[data-bot-id="bot-b"]').click();
const afterToggleOff = snapshotRail();

// 5. Select Bot C (0 schedules) with activeBotsOnly=true -> rail stays rendered with Bot C visible & active beside .sched-agenda-empty
_scheduleStateStore.activeBotsOnly = true;
renderScheduleView();
const activeOnlyAllIds = Array.from(rail.querySelectorAll('.sched-agenda-rail-row')).map(b => b.getAttribute('data-bot-id'));
_scheduleStateStore.activeBotsOnly = false;
renderScheduleView();
rail.querySelector('.sched-agenda-rail-row[data-bot-id="bot-c"]').click();
_scheduleStateStore.activeBotsOnly = true;
renderScheduleView();
const afterBotCEmpty = snapshotRail();

// 6. Click All bots row -> resets filter
rail.querySelector('.sched-agenda-rail-row[data-bot-id=""]').click();
const afterClickAll = snapshotRail();

// 7. Switch to Timeline day mode -> rail hidden
_scheduleStateStore.viewMode = 'day';
renderScheduleView();
const inTimeline = {
  railHidden: rail.hidden,
  agendaHidden: agenda.hidden,
  timelineHidden: document.getElementById('schedTimelineScroll').hidden,
};

console.log(JSON.stringify({
  siblingOrderOk,
  initial,
  afterBotA,
  afterBotB,
  afterToggleOff,
  activeOnlyAllIds,
  afterBotCEmpty,
  afterClickAll,
  inTimeline,
  hashWrites,
}));
""",
            extra_functions=("computeBotScheduleLoad", "renderScheduleView"),
        )
        res = _run_bun_json(script)
        self.assertTrue(res["siblingOrderOk"])

        # Initial Agenda state: rail visible, All bots active, childNodes[0]=load-strip, childNodes[1]=day
        init = res["initial"]
        self.assertFalse(init["railHidden"])
        self.assertFalse(init["agendaHidden"])
        self.assertIn("봇", init["headText"])
        self.assertIn("3", init["headText"])
        self.assertEqual([r["botId"] for r in init["rows"]], ["", "bot-a", "bot-b", "bot-c"])
        self.assertTrue(init["rows"][0]["active"])
        self.assertEqual(init["rows"][0]["pressed"], "true")
        self.assertEqual(init["rows"][0]["name"], "전체 봇")
        self.assertEqual(init["rows"][0]["count"], "3")
        self.assertIn("3건", init["rows"][0]["sub"])
        self.assertEqual(init["rows"][1]["name"], "가온봇")
        self.assertEqual(init["rows"][1]["count"], "2")
        self.assertEqual(init["rows"][1]["sub"], "2건 · 1h30m")
        self.assertEqual(init["rows"][1]["status"], "online")
        self.assertEqual(init["rows"][2]["name"], "나래봇")
        self.assertEqual(init["rows"][2]["count"], "1")
        self.assertEqual(init["rows"][2]["sub"], "1건 · 45m")
        self.assertEqual(init["rows"][2]["status"], "busy")
        self.assertEqual(init["rows"][3]["name"], "다온봇")
        self.assertEqual(init["rows"][3]["count"], "0")
        self.assertEqual(init["rows"][3]["sub"], "0건 · 여유")
        self.assertEqual(init["rows"][3]["status"], "offline")
        self.assertEqual(init["cardIds"], ["r-a1", "r-b1", "r-a2"])
        self.assertEqual(init["child0Class"], "sched-agenda-load-strip")
        self.assertIn("sched-agenda-day", init["child1Class"])

        # After clicking Bot A: cards filtered to Bot A, but rail keeps ALL bots (Bot B & C not collapsed!)
        a = res["afterBotA"]
        self.assertEqual(a["botFilter"], "bot-a")
        self.assertEqual(a["selectValue"], "bot-a")
        self.assertEqual(a["cardIds"], ["r-a1", "r-a2"])
        self.assertEqual([r["botId"] for r in a["rows"]], ["", "bot-a", "bot-b", "bot-c"])
        self.assertFalse(a["rows"][0]["active"])
        self.assertTrue(a["rows"][1]["active"])
        self.assertEqual(a["rows"][1]["pressed"], "true")
        self.assertEqual(a["child0Class"], "sched-agenda-load-strip")
        self.assertIn("sched-agenda-day", a["child1Class"])

        # Direct Bot A -> Bot B switch
        b = res["afterBotB"]
        self.assertEqual(b["botFilter"], "bot-b")
        self.assertEqual(b["selectValue"], "bot-b")
        self.assertEqual(b["cardIds"], ["r-b1"])
        self.assertEqual([r["botId"] for r in b["rows"]], ["", "bot-a", "bot-b", "bot-c"])
        self.assertTrue(b["rows"][2]["active"])
        self.assertEqual(b["rows"][2]["pressed"], "true")
        self.assertFalse(b["rows"][1]["active"])

        # Second click on Bot B toggles back to All
        off = res["afterToggleOff"]
        self.assertEqual(off["botFilter"], "")
        self.assertEqual(off["selectValue"], "")
        self.assertEqual(off["cardIds"], ["r-a1", "r-b1", "r-a2"])
        self.assertTrue(off["rows"][0]["active"])

        # activeBotsOnly=true without selection hides 0-schedule bot-c,
        # but selecting bot-c keeps bot-c visible & active beside .sched-agenda-empty!
        self.assertEqual(res["activeOnlyAllIds"], ["", "bot-a", "bot-b"])
        c = res["afterBotCEmpty"]
        self.assertFalse(c["railHidden"])
        self.assertEqual(c["botFilter"], "bot-c")
        self.assertTrue(c["hasEmpty"])
        self.assertEqual(c["cardIds"], [])
        self.assertEqual([r["botId"] for r in c["rows"]], ["", "bot-a", "bot-b", "bot-c"])
        self.assertTrue(c["rows"][3]["active"])
        self.assertEqual(c["rows"][3]["pressed"], "true")

        # Clicking All bots row resets filter
        all_again = res["afterClickAll"]
        self.assertEqual(all_again["botFilter"], "")
        self.assertEqual(all_again["selectValue"], "")
        self.assertEqual(all_again["cardIds"], ["r-a1", "r-b1", "r-a2"])

        # Timeline mode hides rail & agenda, shows timeline
        tl = res["inTimeline"]
        self.assertTrue(tl["railHidden"])
        self.assertTrue(tl["agendaHidden"])
        self.assertFalse(tl["timelineHidden"])

        # Route hash synced on every bot filter transition
        self.assertEqual(
            res["hashWrites"],
            ["schedule:bot-a", "schedule:bot-b", "schedule:", "schedule:bot-c", "schedule:"],
        )

    def test_agenda_upcoming_static_css_and_nested_helper_contracts(self) -> None:
        css_start = self.html.index(":root{\n --sched-accent:")
        css_end = self.html.index("</style>", css_start)
        sched_css = self.html[css_start:css_end]
        body_idx = sched_css.index(".schedule-body{")
        agenda_idx = sched_css.index(".sched-agenda-view{")
        upcoming_idx = sched_css.index(".sched-agenda-upcoming{")
        self.assertGreater(agenda_idx, body_idx)
        self.assertGreater(upcoming_idx, agenda_idx)
        self.assertIn(".sched-agenda-upcoming-head{", sched_css)
        self.assertIn(".sched-agenda-upcoming-range{", sched_css)

        # appendUpcomingAgendaSection must be nested inside renderScheduleAgendaList (not column-0)
        agenda_fn = _extract_top_level_function(self.html, "renderScheduleAgendaList")
        self.assertIn(" function appendUpcomingAgendaSection(", agenda_fn)
        self.assertNotIn("\nfunction appendUpcomingAgendaSection(", self.html)
        self.assertIn("\nasync function loadUpcomingSchedules(", self.html)

    def test_agenda_upcoming_section_rendering_dedup_filtering_empty_and_inspector(self) -> None:
        lines = self.html.split("\n")
        up_start = next(i for i, line in enumerate(lines) if line.startswith("async function loadUpcomingSchedules("))
        up_end = up_start + 1
        while up_end < len(lines) and lines[up_end] != "}":
            up_end += 1
        load_upcoming_src = "\n".join(lines[up_start : up_end + 1])

        script = _build_bun_harness(
            self.html,
            load_upcoming_src
            + "\n\n"
            + r"""
var scheduleOpen = true;
var schedulePointerGesture = null;
var scheduleRenderDeferred = false;
var _scheduleStateStore = {
  viewMode: 'agenda',
  anchorDate: new Date('2026-12-17T01:00:00Z'), // 2026-12-17 KST => -1..+1 covers 12/16, 12/17, 12/18; windowEnd = 2026-12-19 00:00 KST = 2026-12-18T15:00:00Z
  timezone: 'Asia/Seoul',
  statusFilter: 'all',
  botFilter: '',
  themeFilter: '',
  searchQuery: '',
  activeBotsOnly: false,
  selectedId: null,
  inspectorOpen: false,
  isComplete: true,
  loadRequestGen: 1,
  schedules: [
    { id: 'p-1', bot_id: 'bot-a', theme: 'ops', title: 'Today primary', why: 'today check', scheduled_at: '2026-12-17T02:00:00Z', duration_min: 60, status: 'pending' },
  ],
  upcomingSchedules: [
    // Duplicate id with primary -> must be deduplicated
    { id: 'p-1', bot_id: 'bot-a', theme: 'ops', title: 'Duplicate primary', why: 'dup', scheduled_at: '2026-12-20T01:00:00Z', duration_min: 60, status: 'pending' },
    // Inside primary -1..+1 window (12/18 23:00 KST = 12/18T14:00:00Z < 12/18T15:00:00Z) -> must be excluded
    { id: 'u-early', bot_id: 'bot-a', theme: 'ops', title: 'Still inside window', why: 'early', scheduled_at: '2026-12-18T14:00:00Z', duration_min: 30, status: 'pending' },
    // Done item -> excluded when statusFilter === 'all', included when statusFilter === 'done'
    { id: 'u-done', bot_id: 'bot-a', theme: 'ops', title: 'Future done item', why: 'already finished', scheduled_at: '2026-12-21T01:00:00Z', duration_min: 30, status: 'done' },
    // Out-of-order future items to test chronological sort & range badge (12/19 ~ 01/12 KST)
    { id: 'u-late', bot_id: 'bot-b', theme: 'release', title: 'January milestone', why: 'ship v2', scheduled_at: '2027-01-12T01:30:00Z', duration_min: 60, status: 'hold' },
    { id: 'u-first', bot_id: 'bot-a', theme: 'ops', title: 'Saturday deploy', why: 'weekend rollout', scheduled_at: '2026-12-19T00:00:00Z', duration_min: 45, status: 'pending' },
  ],
  bots: [
    { id: 'bot-a', alias: '가온봇', status: 'online', online: true },
    { id: 'bot-b', alias: '나래봇', status: 'busy', online: true },
  ],
};
function getScheduleState() { return _scheduleStateStore; }
function $(id) { return document.getElementById(id); }
function cancelSchedulePointerGesture() {}
function updateScheduleToolbarUi() {}
function updateScheduleActiveBotsToggle() {}
function openScheduleEditDialog() {}
function openHubBotWithSchedulePrompt() {}
function buildScheduleInspectorCallbacks() { return {}; }
function writeWorkspaceRouteHash() {}
const selectedItems = [];
function openScheduleInspector(item) {
  selectedItems.push(item.id);
  _scheduleStateStore.selectedId = String(item.id);
  _scheduleStateStore.inspectorOpen = true;
  renderScheduleInspectorContent(item, _scheduleStateStore.bots, _scheduleStateStore.timezone, {});
}

const agenda = document.getElementById('schedAgendaView');
const rail = document.getElementById('schedAgendaRail');

// 1. Primary + Upcoming together: childNodes[0]=load-strip, childNodes[1]=day, last=upcoming
renderScheduleView();
const sec1 = agenda.querySelector('.sched-agenda-upcoming');
const upCards1 = sec1 ? Array.from(sec1.querySelectorAll('.sched-agenda-card')) : [];
const withPrimary = {
  child0Class: agenda.childNodes[0] ? String(agenda.childNodes[0].className || '') : '',
  child1Class: agenda.childNodes[1] ? String(agenda.childNodes[1].className || '') : '',
  lastChildTag: agenda.lastChild ? agenda.lastChild.tagName.toLowerCase() : '',
  lastChildClass: agenda.lastChild ? String(agenda.lastChild.className || '') : '',
  headTitle: sec1 ? (sec1.querySelector('.sched-agenda-upcoming-title')?.textContent || '') : '',
  headRange: sec1 ? (sec1.querySelector('.sched-agenda-upcoming-range')?.textContent || '') : '',
  upcomingIds: upCards1.map(c => c.getAttribute('data-schedule-id')),
  firstTimeText: upCards1[0] ? (upCards1[0].querySelector('.sched-agenda-time')?.textContent || '') : '',
  secondTimeText: upCards1[1] ? (upCards1[1].querySelector('.sched-agenda-time')?.textContent || '') : '',
  railBotACount: rail.querySelector('.sched-agenda-rail-row[data-bot-id="bot-a"] .sched-agenda-rail-count')?.textContent || '',
  railBotBCount: rail.querySelector('.sched-agenda-rail-row[data-bot-id="bot-b"] .sched-agenda-rail-count')?.textContent || '',
};

// 2. Click upcoming card -> opens inspector via onSelect AND survives SSE re-render refresh
upCards1[1].click();
const inspectorTitleAfterClick = document.getElementById('schedInspTitle')?.textContent || '';
_scheduleStateStore.upcomingSchedules = _scheduleStateStore.upcomingSchedules.map(item =>
  item.id === 'u-late' ? { ...item, title: 'January milestone (SSE updated)' } : item
);
renderScheduleView();
const inspectorTitleAfterSse = document.getElementById('schedInspTitle')?.textContent || '';

// 3. Left rail click Bot B -> primary is empty (.sched-agenda-empty), upcoming renders cleanly right below it for Bot B only!
rail.querySelector('.sched-agenda-rail-row[data-bot-id="bot-b"]').click();
const secEmpty = agenda.querySelector('.sched-agenda-upcoming');
const emptyWithUpcoming = {
  child0Class: agenda.childNodes[0] ? String(agenda.childNodes[0].className || '') : '',
  child1Class: agenda.childNodes[1] ? String(agenda.childNodes[1].className || '') : '',
  upcomingIds: secEmpty ? Array.from(secEmpty.querySelectorAll('.sched-agenda-card')).map(c => c.getAttribute('data-schedule-id')) : [],
  headRange: secEmpty ? (secEmpty.querySelector('.sched-agenda-upcoming-range')?.textContent || '') : '',
};

// 4. Filter status === 'done' -> includes done upcoming item
_scheduleStateStore.botFilter = '';
_scheduleStateStore.statusFilter = 'done';
renderScheduleView();
const doneUpcomingIds = Array.from(agenda.querySelectorAll('.sched-agenda-upcoming .sched-agenda-card')).map(c => c.getAttribute('data-schedule-id'));

// 5. loadUpcomingSchedules: fetches 30-day window after win.to, discards stale gen, fails soft without touching isComplete
_scheduleStateStore.statusFilter = 'all';
const apiCalls = [];
let apiImpl = async url => {
  apiCalls.push(url);
  return { ok: true, schedules: [{ id: 'u-fetched', bot_id: 'bot-a', theme: 'ops', title: 'Fetched upcoming', why: 'net', scheduled_at: '2026-12-22T02:00:00Z', duration_min: 60, status: 'pending' }] };
};
async function api(url) { return apiImpl(url); }
await loadUpcomingSchedules({ from: '2026-12-15T15:00:00.000Z', to: '2026-12-18T15:00:00.000Z' }, 1);
const afterFetchIds = Array.from(agenda.querySelectorAll('.sched-agenda-upcoming .sched-agenda-card')).map(c => c.getAttribute('data-schedule-id'));

// Stale gen must be ignored
let staleResolve;
apiImpl = async url => {
  apiCalls.push(url);
  return new Promise(resolve => { staleResolve = resolve; });
};
const stalePromise = loadUpcomingSchedules({ from: '2026-12-15T15:00:00.000Z', to: '2026-12-18T15:00:00.000Z' }, 1);
_scheduleStateStore.loadRequestGen = 2;
staleResolve({ ok: true, schedules: [{ id: 'u-stale', bot_id: 'bot-a', theme: 'ops', title: 'Stale', why: 'stale', scheduled_at: '2026-12-23T02:00:00Z', duration_min: 60, status: 'pending' }] });
await stalePromise;
const afterStaleIds = _scheduleStateStore.upcomingSchedules.map(r => r.id);

// Error must fail soft: clears upcomingSchedules, keeps isComplete=true, renders no upcoming section
apiImpl = async url => {
  apiCalls.push(url);
  throw new Error('network boom');
};
await loadUpcomingSchedules({ from: '2026-12-15T15:00:00.000Z', to: '2026-12-18T15:00:00.000Z' }, 2);
const afterError = {
  isComplete: _scheduleStateStore.isComplete,
  upcomingLen: _scheduleStateStore.upcomingSchedules.length,
  hasSection: Boolean(agenda.querySelector('.sched-agenda-upcoming')),
};

console.log(JSON.stringify({
  withPrimary,
  selectedItems,
  inspectorTitleAfterClick,
  inspectorTitleAfterSse,
  emptyWithUpcoming,
  doneUpcomingIds,
  apiCalls,
  afterFetchIds,
  afterStaleIds,
  afterError,
}));
""",
            extra_functions=("computeBotScheduleLoad", "renderScheduleView"),
        )
        res = _run_bun_json(script)

        wp = res["withPrimary"]
        self.assertEqual(wp["child0Class"], "sched-agenda-load-strip")
        self.assertIn("sched-agenda-day", wp["child1Class"])
        self.assertEqual(wp["lastChildTag"], "section")
        self.assertEqual(wp["lastChildClass"], "sched-agenda-upcoming")
        self.assertEqual(wp["headTitle"], "다가오는 예정 (2건)")
        self.assertEqual(wp["headRange"], "12/19 ~ 01/12")
        self.assertEqual(wp["upcomingIds"], ["u-first", "u-late"])
        self.assertEqual(wp["firstTimeText"], "12/19 (토) 09:00")
        self.assertEqual(wp["secondTimeText"], "01/12 (화) 10:30")
        # Left rail counts stay scoped to primary -1..+1 window
        self.assertEqual(wp["railBotACount"], "1")
        self.assertEqual(wp["railBotBCount"], "0")

        # Clicking upcoming card opens inspector and survives SSE re-render
        self.assertEqual(res["selectedItems"], ["u-late"])
        self.assertEqual(res["inspectorTitleAfterClick"], "January milestone")
        self.assertEqual(res["inspectorTitleAfterSse"], "January milestone (SSE updated)")

        # Empty primary (-1..+1) renders .sched-agenda-empty then .sched-agenda-upcoming
        emp = res["emptyWithUpcoming"]
        self.assertEqual(emp["child0Class"], "sched-agenda-empty")
        self.assertEqual(emp["child1Class"], "sched-agenda-upcoming")
        self.assertEqual(emp["upcomingIds"], ["u-late"])
        self.assertEqual(emp["headRange"], "01/12")

        # Done filter includes future done schedule
        self.assertEqual(res["doneUpcomingIds"], ["u-done"])

        # loadUpcomingSchedules query range, stale gen discard, fail-soft error handling
        self.assertIn("from=2026-12-18T15%3A00%3A00.000Z", res["apiCalls"][0])
        self.assertIn("to=2027-01-17T15%3A00%3A00.000Z", res["apiCalls"][0])
        self.assertIn("limit=100", res["apiCalls"][0])
        self.assertEqual(res["afterFetchIds"], ["u-fetched"])
        self.assertEqual(res["afterStaleIds"], ["u-fetched"])
        self.assertTrue(res["afterError"]["isComplete"])
        self.assertEqual(res["afterError"]["upcomingLen"], 0)
        self.assertFalse(res["afterError"]["hasSection"])


if __name__ == "__main__":
    unittest.main()
