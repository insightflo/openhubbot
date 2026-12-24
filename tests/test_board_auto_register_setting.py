"""Regression tests: '모든 대화 자동 등록' toggle lives in settings, not the board header.

The `#boardAutoToggle` checkbox moved from `<header class="board-head">` into
`#savedTokenTools` inside `#tokenDialog`. Its ID, default (OFF) and the
`PATCH /api/settings` persistence must stay unchanged, and the permanent
ui-gate hide contracts must stay intact.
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


class BoardAutoRegisterSettingTest(unittest.TestCase):
    def test_board_header_no_longer_has_toggle(self) -> None:
        html = _read(SHELL)
        start = html.index('<header class="board-head">')
        end = html.index("</header>", start)
        header = html[start:end]
        self.assertNotIn("boardAutoToggle", header)
        self.assertNotIn("모든 대화 자동 등록", header)
        self.assertNotIn("boardAutoToggle", html)

    def test_settings_contains_toggle_once(self) -> None:
        for path in (DIALOGS, DASHBOARD_HTML):
            html = _read(path)
            self.assertEqual(html.count('id="boardAutoToggle"'), 1, path.name)
            block = _saved_token_tools(html)
            self.assertIn('id="boardAutoToggle"', block)
            self.assertIn('for="boardAutoToggle"', block)
            hint = re.search(r'<p id="boardAutoHint"[^>]*>([^<]*)</p>', block)
            self.assertIsNotNone(hint, path.name)
            self.assertIn("기본값 꺼짐", hint.group(1))
            self.assertIn("/일·/task", hint.group(1))
            # Default OFF: no pre-checked attribute in markup.
            self.assertNotRegex(block, r'id="boardAutoToggle"[^>]*checked')

    def test_js_wiring_unchanged_and_synced(self) -> None:
        js = _read(ROUTING_JS)
        self.assertIn("function syncBoardAutoToggle()", js)
        self.assertIn("displayed.auto_task_enabled === true", js)
        self.assertRegex(js, r"t\('기본값 꺼짐[^']*', 'Default OFF[^']*'\)")
        self.assertRegex(
            js,
            r"function renderBoardIfOpen\(\) \{\n syncBoardAutoToggle\(\);\n if \(boardOpen\) renderBoard\(\);",
        )
        self.assertIn(
            "api('/api/settings', {method:'PATCH', body:JSON.stringify({auto_task_enabled: enabled})})",
            js,
        )
        self.assertIn("catch { $('boardAutoToggle').checked = !enabled; }", js)
        render = js[js.index("function renderBoard() {"):]
        render = render[: render.index("\n}\n")]
        self.assertIn("syncBoardAutoToggle();", render)
        self.assertNotIn("const autoCb = $('boardAutoToggle');", render)

    def test_line_cap(self) -> None:
        lines = _read(ROUTING_JS).count("\n")
        self.assertLessEqual(lines, 2494)

    def test_mobile_hide_rule_removed_and_setting_styled(self) -> None:
        self.assertNotIn(".board-auto-toggle{display:none}", _read(UX_CSS))
        base = _read(BASE_CSS)
        self.assertIn(".board-auto-setting{display:flex;", base)
        self.assertIn(".board-auto-setting .form-note{margin:0}", base)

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
