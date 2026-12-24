"""Regression tests: '모든 대화를 업무로 자동 등록' toggle lives in the board settings popover.

The `#boardAutoToggle` checkbox sits inside `#boardSettingsPopover` (gear button next to the
board filter), visible in simple + advanced modes and independent of hub-token state. It must
not live in `#savedTokenTools`/`#tokenDialog` (token-gated, advanced-only trigger) nor directly
in the visible header row. ID, default (OFF) and `PATCH /api/settings` persistence stay unchanged,
logic lives in `42-board-settings.js`, and the permanent ui-gate hide contracts stay intact.
"""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "web" / "dashboard"
SHELL = DASH / "markup" / "00-shell-board-schedule.html"
DIALOGS = DASH / "markup" / "10-dialogs-core.html"
BASE_CSS = DASH / "styles" / "00-tokens-base.css"
UX_CSS = DASH / "styles" / "20-ux-r1-r10.css"
HYBRID_CSS = DASH / "styles" / "36-hybrid-bot-ui.css"
ROUTING_JS = DASH / "js" / "40-board-routing.js"
SETTINGS_JS = DASH / "js" / "42-board-settings.js"
TEMPLATE = DASH / "index.template.html"
UI_GATE = ROOT / "docs" / "gates" / "ui-gate.md"
DASHBOARD_HTML = ROOT / "dashboard.html"
BUILD_SCRIPT = ROOT / "scripts" / "build_dashboard.mjs"

HIDE_CONTRACTS = (
    ".kt-react-row{display:none!important}",
    "#boardSavedViewsBar{display:none!important}",
    "#schedViewAgendaBtn{display:none!important}",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _saved_token_tools(html: str) -> str:
    start = html.index('<div id="savedTokenTools"')
    end = html.index('<div id="mobilePairBlock"', start)
    return html[start:end]


def _token_dialog(html: str) -> str:
    start = html.index('<dialog id="tokenDialog"')
    return html[start : html.index("</dialog>", start)]


def _settings_wrap(html: str) -> str:
    start = html.index('<div id="boardSettingsWrap"')
    end = html.index('<div id="boardExportWrap"', start)
    return html[start:end]


def _popover(html: str) -> str:
    start = html.index('<div id="boardSettingsPopover"')
    end = html.index('<div class="bmf-foot">', start)
    return html[start:end]


class BoardAutoRegisterSettingTest(unittest.TestCase):
    def test_toggle_not_in_token_dialog(self) -> None:
        dialogs = _read(DIALOGS)
        self.assertNotIn("boardAutoToggle", dialogs)
        self.assertNotIn("boardAutoSetting", dialogs)
        built = _read(DASHBOARD_HTML)
        self.assertNotIn("boardAutoToggle", _saved_token_tools(built))
        self.assertNotIn("boardAutoToggle", _token_dialog(built))

    def test_toggle_only_inside_settings_popover(self) -> None:
        for path in (SHELL, DASHBOARD_HTML):
            html = _read(path)
            self.assertEqual(html.count('id="boardAutoToggle"'), 1, path.name)
            header = html[html.index('<header class="board-head">') :]
            header = header[: header.index("</header>")]
            wrap = _settings_wrap(header)
            # Wrap sits right after the multi-filter wrap, before export.
            self.assertLess(header.index('id="boardMultiFilterWrap"'), header.index('id="boardSettingsWrap"'))
            pop = _popover(wrap)
            self.assertIn('id="boardAutoToggle"', pop)
            self.assertIn('for="boardAutoToggle"', pop)
            # Not directly in the visible header row.
            self.assertNotIn("boardAutoToggle", header.replace(wrap, ""))
            self.assertRegex(pop, r'<div id="boardSettingsPopover"[^>]*\bhidden>')
            self.assertNotRegex(pop, r'id="boardAutoToggle"[^>]*checked')

    def test_settings_button_visible_in_all_modes(self) -> None:
        html = _read(SHELL)
        wrap = _settings_wrap(html)
        btn = re.search(r'<button[^>]*id="boardSettingsBtn"[^>]*>', wrap)
        self.assertIsNotNone(btn)
        self.assertNotIn("ui-adv-only", btn.group(0))
        self.assertNotIn("ui-adv-only", wrap[: wrap.index("<button")])
        self.assertIn('aria-controls="boardSettingsPopover"', btn.group(0))
        self.assertIn('aria-expanded="false"', btn.group(0))

    def test_label_and_hint_copy(self) -> None:
        pop = _popover(_read(SHELL))
        label = re.search(r'<span id="boardAutoToggleLabel">([^<]*)</span>', pop)
        self.assertIsNotNone(label)
        self.assertEqual(label.group(1), "모든 대화를 업무로 자동 등록")
        self.assertNotIn("끄면 /일·/task만", pop)
        self.assertNotIn('id="boardAutoLabel"', pop)
        hint = re.search(r'<p id="boardAutoHint"[^>]*>([^<]*)</p>', pop)
        self.assertIsNotNone(hint)
        self.assertIn("기본값 꺼짐", hint.group(1))
        self.assertIn("/일·/task", hint.group(1))

    def test_settings_js_wiring(self) -> None:
        js = _read(SETTINGS_JS)
        self.assertIn("function syncBoardAutoSetting()", js)
        self.assertIn("function setBoardSettingsOpen(open", js)
        self.assertIn("displayed.auto_task_enabled === true", js)
        self.assertIn("!boardAutoSettingInFlight", js)
        self.assertIn("boardAutoSettingInFlight = true;", js)
        self.assertRegex(js, r"t\('모든 대화를 업무로 자동 등록', 'Auto-register all chats as tasks'\)")
        self.assertRegex(js, r"t\('기본값 꺼짐[^']*', 'Default OFF[^']*'\)")
        self.assertIn(
            "api('/api/settings', {method:'PATCH', body:JSON.stringify({auto_task_enabled: enabled})})",
            js,
        )
        self.assertIn("catch { cb.checked = !enabled;", js)
        self.assertIn("await refresh();", js)
        self.assertIn("ev.key !== 'Escape'", js)
        self.assertIn("!wrap.contains(ev.target)", js)
        self.assertIn("$('boardAutoToggle').focus()", js)
        self.assertIn("boardMultiFilterPopover", js)
        self.assertIn("boardExportMenu", js)
        for banned in ("innerHTML", "eval(", "state.peers", "\u2014"):
            self.assertNotIn(banned, js)

    def test_routing_js_delegates_sync(self) -> None:
        js = _read(ROUTING_JS)
        self.assertNotIn("boardAutoToggle", js)
        self.assertNotIn("syncBoardAutoToggle", js)
        self.assertRegex(
            js,
            r"function renderBoardIfOpen\(\) \{\n if \(typeof syncBoardAutoSetting === 'function'\) syncBoardAutoSetting\(\);\n if \(boardOpen\) renderBoard\(\);",
        )
        tpl = _read(TEMPLATE)
        self.assertIn("<!-- @include js/40-board-routing.js -->\n<!-- @include js/42-board-settings.js -->", tpl)

    def test_line_caps(self) -> None:
        self.assertLess(_read(ROUTING_JS).count("\n"), 2490)
        self.assertLess(_read(SETTINGS_JS).count("\n"), 2500)

    def test_css_mobile_popover_and_toggle(self) -> None:
        ux = _read(UX_CSS)
        self.assertNotIn(".board-auto-toggle{display:none}", ux)
        mobile = ux[ux.index("@media(max-width:760px){\n .board-head{") :]
        mobile = mobile[: mobile.index("\n}\n")]
        self.assertIn(".board-settings-popover{position:fixed;", mobile)
        self.assertIn("left:12px;right:12px;width:auto", mobile)
        base = _read(BASE_CSS)
        self.assertIn(".board-auto-setting{display:flex;", base)
        self.assertIn(".board-settings-popover .board-auto-toggle{", base)
        self.assertIn("white-space:normal", base)

    def test_ui_gate_hide_contracts_intact(self) -> None:
        gate = _read(UI_GATE)
        css = _read(HYBRID_CSS)
        for rule in HIDE_CONTRACTS:
            self.assertIn(rule, gate)
            self.assertIn(rule, css)

    def test_build_check_parity(self) -> None:
        for runtime in ("bun", "node"):
            with self.subTest(runtime=runtime):
                try:
                    proc = subprocess.run(
                        [runtime, str(BUILD_SCRIPT), "--check"],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )
                except FileNotFoundError:
                    self.skipTest(f"{runtime} not installed")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
