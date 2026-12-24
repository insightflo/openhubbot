"""Regression: the "봇 관리" (Bot Manager) button in the 더보기 menu must stay
reachable while the task board or schedule view is open.

Bug: body.board-mode hid #toggleInspector with display:none!important, and the
click handler only toggled the inspector class, which is inert while the
workspace is hidden. Fix: keep the button visible and leave board/schedule mode
before opening the inspector.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS_PATH = ROOT / "web" / "dashboard" / "styles" / "00-tokens-base.css"
SOURCE_JS = ROOT / "web" / "dashboard" / "js" / "25-command-palette-shortcuts.js"
MARKUP_PATH = ROOT / "web" / "dashboard" / "markup" / "00-shell-board-schedule.html"
DASHBOARD_PATH = ROOT / "dashboard.html"
BUILD_SCRIPT = ROOT / "scripts" / "build_dashboard.mjs"

MAX_MODULE_LINES = 2500


def _toggle_inspector_handler(text: str) -> str:
    start = text.index("$('toggleInspector').addEventListener('click', () => {")
    end = text.index("$('collapseInspector').addEventListener", start)
    return text[start:end]


def _assert_handler_leaves_mode_before_opening(handler: str, label: str) -> None:
    open_call = "setInspectorCollapsed(false)"
    open_idx = handler.find(open_call)
    assert open_idx >= 0, f"{label}: {open_call} missing"
    board_idx = handler.find("setBoardMode(false")
    schedule_idx = handler.find("setScheduleMode(false")
    assert board_idx >= 0, f"{label}: setBoardMode(false...) missing"
    assert schedule_idx >= 0, f"{label}: setScheduleMode(false...) missing"
    assert board_idx < open_idx, f"{label}: board mode must be left before opening inspector"
    assert schedule_idx < open_idx, f"{label}: schedule mode must be left before opening inspector"
    assert "closeMoreToolsMenu(false)" in handler, f"{label}: 더보기 menu must close after navigation"
    assert "typeof boardOpen" in handler and "typeof scheduleOpen" in handler, f"{label}: mode globals need typeof guards"
    assert "setInspectorCollapsed(!inspectorCollapsed)" in handler, f"{label}: topology toggle behavior must remain"

    branch_start = handler.index("if (inBoardMode || inScheduleMode)")
    branch_end = handler.index("}\n", branch_start)
    branch = handler[branch_start:branch_end]
    assert "setInspectorCollapsed(!inspectorCollapsed)" not in branch, f"{label}: board/schedule branch must open, not toggle"


class BotManagerMenuBoardTest(unittest.TestCase):
    def test_board_and_schedule_rules_do_not_hide_toggle_inspector(self) -> None:
        css = CSS_PATH.read_text(encoding="utf-8")
        for mode in ("board-mode", "schedule-mode"):
            for line in css.splitlines():
                if line.startswith(f"body.{mode}") and "display:none" in line:
                    self.assertNotIn(
                        "#toggleInspector",
                        line,
                        f"body.{mode} rule must not hide #toggleInspector",
                    )

    def test_simple_mode_keeps_bot_manager_visible(self) -> None:
        markup = MARKUP_PATH.read_text(encoding="utf-8")
        match = re.search(r'<button[^>]*id="toggleInspector"[^>]*>', markup)
        self.assertIsNotNone(match)
        assert match is not None
        self.assertNotIn("ui-adv-only", match.group(0), "#toggleInspector must stay visible in simple mode")

    def test_source_leaves_mode_before_opening_inspector(self) -> None:
        _assert_handler_leaves_mode_before_opening(_toggle_inspector_handler(SOURCE_JS.read_text(encoding="utf-8")), "source")

    def test_bundle_matches_source(self) -> None:
        _assert_handler_leaves_mode_before_opening(_toggle_inspector_handler(DASHBOARD_PATH.read_text(encoding="utf-8")), "dashboard.html")

    def test_single_hubbot_settings_entry_in_more_menu(self) -> None:
        markup = MARKUP_PATH.read_text(encoding="utf-8")
        drawer = (ROOT / "web" / "dashboard" / "js" / "70-hubbot-drawer.js").read_text(encoding="utf-8")
        bundle = DASHBOARD_PATH.read_text(encoding="utf-8")
        for label, text in (("markup", markup), ("drawer", drawer), ("dashboard.html", bundle)):
            with self.subTest(target=label):
                self.assertNotIn("hubbotSettingsMenuBtn", text)
                self.assertNotIn("ensureHubBotMenuButton", text)

        # #hubbotAppBtn (허브봇 설정) is the only HubBot settings entry moved
        # into the More menu and stays visible in both UI modes.
        app_btn = re.search(r'<button[^>]*id="hubbotAppBtn"[^>]*>', markup)
        self.assertIsNotNone(app_btn)
        assert app_btn is not None
        self.assertNotIn("ui-adv-only", app_btn.group(0))
        self.assertEqual(bundle.count('id="hubbotAppBtn"'), 1)
        self.assertIn("hubbotEntryGrid.insertBefore($('hubbotAppBtn')", bundle)

        # syncHubBotUi clears hubbotEntryHost hidden and gates the button on HubBot.
        self.assertIn("const host = $('hubbotEntryHost');", drawer)
        self.assertIn("if (host) host.hidden = !hb;", drawer)
        self.assertIn("const appBtn = $('hubbotAppBtn');", drawer)
        self.assertIn("if (appBtn) appBtn.hidden = !hb;", drawer)

        # Advanced toolbar entries no longer surface a duplicate "AI 두뇌" label.
        self.assertNotIn('AI 두뇌 설정', bundle)
        self.assertNotIn('AI Brain Settings', bundle)
        self.assertNotIn('aria-label="AI 두뇌', bundle)
        self.assertNotIn('title="AI 두뇌', bundle)

    def test_touched_module_under_line_cap(self) -> None:
        lines = SOURCE_JS.read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(lines), MAX_MODULE_LINES, "25-command-palette-shortcuts.js exceeds 2,500-line cap")

    def test_dashboard_bundle_is_up_to_date(self) -> None:
        runtime = shutil.which("bun") or shutil.which("node")
        self.assertIsNotNone(runtime, "neither bun nor node is available")
        result = subprocess.run(
            [runtime, str(BUILD_SCRIPT), "--check"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("OK: dashboard.html is up to date", result.stdout)


if __name__ == "__main__":
    unittest.main()
