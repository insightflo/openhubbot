"""Regression: "입력하기" must surface the requested pending approval in the
inbox drawer even after the drawer refresh and SSE re-renders.

focusWorkspaceApprovalCard() stores the approval on ceoInboxState.focusApproval
instead of relying on a one-shot requestAnimationFrame before refresh settles.
renderCeoInboxItems() renders the focused pending approval first and scrolls /
focuses it once (never on every SSE re-render), and the focus request is
cleared on decision/cancellation or drawer close.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOARD_JS = ROOT / "web" / "dashboard" / "js" / "40-board-routing.js"
CORE_JS = ROOT / "web" / "dashboard" / "js" / "30-messenger-core.js"
DASHBOARD_PATH = ROOT / "dashboard.html"
POST_V080_CSS = ROOT / "web" / "dashboard" / "styles" / "30-post-v080.css"

MAX_MODULE_LINES = 2500


def _function_body(text: str, name: str) -> str:
    pattern = r"^(?:async\s+)?function " + re.escape(name) + r"\([^)]*\) \{[\s\S]*?^\}$"
    m = re.search(pattern, text, re.MULTILINE)
    assert m is not None, f"{name} not found"
    return m.group(0)


class InboxFocusApprovalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.board = BOARD_JS.read_text(encoding="utf-8")
        cls.core = CORE_JS.read_text(encoding="utf-8")
        cls.bundle = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.css = POST_V080_CSS.read_text(encoding="utf-8")

    def test_focus_card_stores_focus_request_without_one_shot_raf(self) -> None:
        for label, text in (("source", self.board), ("bundle", self.bundle)):
            body = _function_body(text, "focusWorkspaceApprovalCard")
            self.assertIn("ceoInboxState.focusApproval = item;", body, label)
            self.assertIn("ceoInboxState.focusApprovalNeedsScroll = true;", body, label)
            self.assertIn("ceoInboxState.data.decide.unshift(item)", body, label)
            self.assertNotIn("requestAnimationFrame", body, f"{label}: one-shot rAF must be removed")
            self.assertLess(body.index("md.close()"), body.index("openCeoInboxDrawer()"), label)

    def test_state_declares_focus_fields_and_close_clears_them(self) -> None:
        for label, text in (("source", self.core), ("bundle", self.bundle)):
            self.assertIn("focusApproval: null,", text, label)
            self.assertIn("focusApprovalNeedsScroll: false,", text, label)
            close_body = _function_body(text, "closeCeoInboxDrawer")
            self.assertIn("ceoInboxState.focusApproval = null;", close_body, label)
            self.assertIn("ceoInboxState.focusApprovalNeedsScroll = false;", close_body, label)

    def test_render_orders_focus_approval_first_and_clears_non_pending(self) -> None:
        body = _function_body(self.core, "renderCeoInboxItems")
        self.assertIn("ceoInboxState.focusApproval", body)
        self.assertIn("items = [activeFocus, ...items];", body)
        self.assertIn("items = [items[matching], ...items.slice(0, matching), ...items.slice(matching + 1)];", body)
        self.assertIn("text(items[matching].status || 'pending') !== 'pending'", body)
        self.assertIn("card.classList.add('is-focus-target')", body)
        self.assertIn("card.scrollIntoView({ behavior: 'smooth', block: 'center' })", body)
        self.assertIn("card.querySelector('input:not([type=\"hidden\"]), textarea')", body)
        # Once-only scroll/focus guarded by the needsScroll flag and non-loading refresh.
        self.assertIn("ceoInboxState.focusApprovalNeedsScroll = false;", body)
        self.assertIn("ceoInboxState.focusApprovalNeedsScroll && !ceoInboxState.loading", body)
        # The non-pending clear happens before focusCardId is computed.
        self.assertLess(
            body.index("ceoInboxState.focusApproval = null;"),
            body.index("const focusCardId ="),
        )

    def test_focus_class_uses_existing_accent_token(self) -> None:
        rule = ".ceo-inbox-drawer .kt-approval-card.is-focus-target{"
        self.assertIn(rule, self.css)
        segment = self.css[self.css.index(rule): self.css.index(rule) + 220]
        self.assertIn("var(--accent)", segment)

    def test_refresh_sends_focus_approval_id(self) -> None:
        body = _function_body(self.core, "refreshCeoInbox")
        self.assertIn("params.set('focus_approval_id', String(focusApproval.id))", body)
        self.assertIn("text(focusApproval.status || 'pending') === 'pending'", body)

    def test_touched_modules_under_line_cap(self) -> None:
        for path in (BOARD_JS, CORE_JS):
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), MAX_MODULE_LINES, f"{path.name} exceeds 2,500-line cap")


if __name__ == "__main__":
    unittest.main()
