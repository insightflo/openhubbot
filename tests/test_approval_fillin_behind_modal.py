"""Regression: "입력하기" (Fill in) on a pending approval must close the modal
messenger dialog before opening the CEO inbox drawer.

Bug: focusWorkspaceApprovalCard() opened the non-modal #ceoInboxDrawer while
#messengerDialog was still open via showModal() (top layer), so the drawer
rendered behind the modal backdrop, inert and blurred, and the CEO could not
type. Fix: close the open modal messenger dialog first; the existing dialog
`close` listener saves the unsent draft and closes popovers on its own.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_JS = ROOT / "web" / "dashboard" / "js" / "40-board-routing.js"
ROUTE_OWNER_JS = ROOT / "web" / "dashboard" / "js" / "40-board-route-owner.js"
DASHBOARD_PATH = ROOT / "dashboard.html"
BUILD_SCRIPT = ROOT / "scripts" / "build_dashboard.mjs"
ROOM_CONTROLS_JS = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"

MAX_MODULE_LINES = 2500


def _focus_fill_fn_body(text: str) -> str:
    m = re.search(
        r"^function focusWorkspaceApprovalCard\(approval\) \{[\s\S]*?^\}$",
        text,
        re.MULTILINE,
    )
    assert m is not None, "focusWorkspaceApprovalCard(approval) not found"
    return m.group(0)


class ApprovalFillinBehindModalTest(unittest.TestCase):
    def _assert_closes_modal_before_drawer(self, text: str, label: str) -> None:
        body = _focus_fill_fn_body(text)
        close_idx = body.find("md.close()")
        drawer_idx = body.find("openCeoInboxDrawer()")
        self.assertGreater(close_idx, 0, f"{label}: messengerDialog not closed in focusWorkspaceApprovalCard")
        self.assertGreater(drawer_idx, 0, f"{label}: openCeoInboxDrawer() call missing")
        self.assertLess(close_idx, drawer_idx, f"{label}: messengerDialog must be closed BEFORE openCeoInboxDrawer()")
        self.assertIn("getElementById('messengerDialog')", body, f"{label}: must look up #messengerDialog")
        self.assertRegex(
            body,
            r"if \(md && md\.open\) md\.close\(\);",
            f"{label}: must only close the dialog when it is actually open",
        )

    def test_source_closes_modal_messenger_before_drawer(self) -> None:
        # focusWorkspaceApprovalCard() moved into 40-board-route-owner.js
        # (Stage 5 split); the source contract follows that module.
        self._assert_closes_modal_before_drawer(ROUTE_OWNER_JS.read_text(encoding="utf-8"), "source")

    def test_bundle_matches_source(self) -> None:
        self._assert_closes_modal_before_drawer(DASHBOARD_PATH.read_text(encoding="utf-8"), "dashboard.html")

    def test_touched_module_under_line_cap(self) -> None:
        lines = SOURCE_JS.read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(lines), MAX_MODULE_LINES, "40-board-routing.js exceeds 2,500-line cap")

    def test_dialog_close_handler_still_saves_draft(self) -> None:
        text = ROOM_CONTROLS_JS.read_text(encoding="utf-8")
        self.assertRegex(
            text,
            r"\$\('messengerDialog'\)\.addEventListener\('close',\(\) => \{[\s\S]*?draftStore\.set\(ktmDraftRoomId, \$\('ktmInput'\)\.value\);",
            "messengerDialog close handler must keep saving the unsent draft",
        )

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
