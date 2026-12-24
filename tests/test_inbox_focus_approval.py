"""Regression: "입력하기" must surface the requested pending approval in the
inbox drawer even after the drawer refresh and SSE re-renders.

focusWorkspaceApprovalCard() stores the approval on ceoInboxState.focusApproval
instead of relying on a one-shot requestAnimationFrame before refresh settles.
renderCeoInboxItems() renders the focused pending approval first and scrolls /
focuses it once (never on every SSE re-render), and the focus request is
cleared on decision/cancellation or drawer close.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOARD_JS = ROOT / "web" / "dashboard" / "js" / "40-board-routing.js"
ROUTE_OWNER_JS = ROOT / "web" / "dashboard" / "js" / "40-board-route-owner.js"
CORE_JS = ROOT / "web" / "dashboard" / "js" / "30-messenger-core.js"
DASHBOARD_PATH = ROOT / "dashboard.html"
POST_V080_CSS = ROOT / "web" / "dashboard" / "styles" / "30-post-v080.css"

MAX_MODULE_LINES = 2500


def _function_body(text: str, name: str) -> str:
    pattern = r"^(?:async\s+)?function " + re.escape(name) + r"\([^)]*\) \{[\s\S]*?^\}$"
    m = re.search(pattern, text, re.MULTILINE)
    assert m is not None, f"{name} not found"
    return m.group(0)


def _run_node_json(js_body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for JS logic tests")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class InboxFocusApprovalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # focusWorkspaceApprovalCard() moved into 40-board-route-owner.js
        # (Stage 5 split); the source contract follows that module.
        cls.route_owner = ROUTE_OWNER_JS.read_text(encoding="utf-8")
        cls.core = CORE_JS.read_text(encoding="utf-8")
        cls.bundle = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.css = POST_V080_CSS.read_text(encoding="utf-8")

    def test_focus_card_stores_focus_request_without_one_shot_raf(self) -> None:
        for label, text in (("source", self.route_owner), ("bundle", self.bundle)):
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
        selection = _function_body(self.core, "ceoInboxFocusSelection")
        self.assertIn("ceoInboxState.focusApproval", body)
        self.assertIn("ceoInboxFocusSelection(items, ceoInboxState.focusApproval, ceoInboxState.focusApprovalSettled)", body)
        self.assertIn("if (!selection.focus) clearCeoInboxFocusApproval();", body)
        self.assertIn("[focusApproval, ...list]", selection)
        self.assertIn("[list[matching], ...list.slice(0, matching), ...list.slice(matching + 1)]", selection)
        self.assertIn("text(list[matching].status || 'pending') !== 'pending'", selection)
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
        self.assertIn("ceoInboxReconcileFocusRefresh(ceoInboxState.data, sentFocusId", body)
        self.assertIn("if (reconciliation.clearFocus) clearCeoInboxFocusApproval(sentFocusId);", body)
        self.assertIn("else if (reconciliation.settled) ceoInboxState.focusApprovalSettled = true;", body)

    def test_decide_success_and_conflict_paths_clear_focus_for_matching_id(self) -> None:
        decide = _function_body(self.core, "clearCeoInboxFocusApproval")
        self.assertIn("Number(current.id) !== Number(id)", decide)
        self.assertIn("ceoInboxState.focusApproval = null;", decide)
        self.assertIn("ceoInboxState.focusApprovalNeedsScroll = false;", decide)
        self.assertIn("ceoInboxState.focusApprovalSettled = false;", decide)
        topology = (ROOT / "web" / "dashboard" / "js" / "10-topology-canvas-a.js").read_text(encoding="utf-8")
        for name in ("submitApprovalDecision", "submitApprovalCancel"):
            body = _function_body(topology, name)
            self.assertGreaterEqual(body.count("clearCeoInboxFocusApproval(ap.id)"), 2, name)
            self.assertLess(body.index("clearCeoInboxFocusApproval(ap.id)"), body.index("refreshCeoInbox()"), name)

    def test_focus_selection_behavior_across_refresh_states(self) -> None:
        helpers = (
            "const text = v => v == null ? '' : String(v);\n"
            + _function_body(self.core, "ceoInboxFocusSelection")
            + "\n"
            + _function_body(self.core, "ceoInboxReconcileFocusRefresh")
        )
        res = _run_node_json(
            helpers
            + r"""
const focus = { id: 7, status: 'pending', title: 'pending card' };
const other = { id: 3, status: 'pending', title: 'other card' };
const preRefresh = ceoInboxFocusSelection([other], focus, false);
const afterMissing = ceoInboxFocusSelection([other], focus, true);
const stillPresent = ceoInboxFocusSelection([other, { id: 7, status: 'pending' }], focus, true);
const alreadyDecided = ceoInboxFocusSelection([{ id: 7, status: 'approved' }], focus, false);
const reconcileMissing = ceoInboxReconcileFocusRefresh({ decide: [other] }, 7, true);
const reconcilePresent = ceoInboxReconcileFocusRefresh({ decide: [{ id: 7, status: 'pending' }] }, 7, true);
const reconcileNoFocus = ceoInboxReconcileFocusRefresh({ decide: [] }, 7, false);
console.log(JSON.stringify({
 preRefreshIds: preRefresh.items.map(x => x.id),
 preRefreshFocus: preRefresh.focus && preRefresh.focus.id,
 afterMissingIds: afterMissing.items.map(x => x.id),
 afterMissingFocus: afterMissing.focus,
 stillPresentIds: stillPresent.items.map(x => x.id),
 stillPresentFocus: stillPresent.focus && stillPresent.focus.id,
 alreadyDecidedFocus: alreadyDecided.focus,
 reconcileMissing,
 reconcilePresent,
 reconcileNoFocus,
}));
"""
        )
        self.assertEqual(res["preRefreshIds"], [7, 3])
        self.assertEqual(res["preRefreshFocus"], 7)
        self.assertEqual(res["afterMissingIds"], [3])
        self.assertIsNone(res["afterMissingFocus"])
        self.assertEqual(res["stillPresentIds"], [7, 3])
        self.assertEqual(res["stillPresentFocus"], 7)
        self.assertIsNone(res["alreadyDecidedFocus"])
        self.assertEqual(res["reconcileMissing"], {"clearFocus": True, "settled": False})
        self.assertEqual(res["reconcilePresent"], {"clearFocus": False, "settled": True})
        self.assertEqual(res["reconcileNoFocus"], {"clearFocus": False, "settled": False})

    def test_touched_modules_under_line_cap(self) -> None:
        for path in (BOARD_JS, CORE_JS):
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), MAX_MODULE_LINES, f"{path.name} exceeds 2,500-line cap")


if __name__ == "__main__":
    unittest.main()
