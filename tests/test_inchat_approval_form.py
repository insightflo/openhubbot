"""In-chat approval form sheet ("입력하기" resolved inside #messengerDialog).

CEO feedback: clicking "입력하기" on a pending approval while reading a chat room
closed the chat dialog and opened the CEO inbox drawer on the right. The form
must now be resolved in place, inside the chat dialog.

Coverage:
- Static: markup lives inside #messengerDialog, focusApprovalFullCard routes to
  openInChatApprovalForm when the dialog is open (workspace fallback only when
  closed), Escape / dialog close hooks, line caps, bundle parity.
- Behavior: real headless Chrome (CDP) against the bundled dashboard.html,
  reusing the harness from tests/test_approval_forms_ui.py.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

from tests.test_approval_forms_ui import (
    _HARNESS_JS,
    _PREAMBLE_JS,
    _QuietThreadingHTTPServer,
    _find_chrome_binary,
    _make_base_fixture,
    _make_handler,
)

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
BUILD_SCRIPT = ROOT / "scripts" / "build_dashboard.mjs"
JS_DIR = ROOT / "web" / "dashboard" / "js"
MARKUP = ROOT / "web" / "dashboard" / "markup" / "20-dialogs-chat-drawers.html"
FORMS_JS = JS_DIR / "12-approval-forms.js"
TOPOLOGY_JS = JS_DIR / "10-topology-canvas-a.js"
SHORTCUTS_JS = JS_DIR / "25-command-palette-shortcuts.js"
CSS = ROOT / "web" / "dashboard" / "styles" / "30-post-v080.css"
TOUCHED_JS = [
    FORMS_JS,
    TOPOLOGY_JS,
    SHORTCUTS_JS,
    JS_DIR / "32-messenger-room-controls.js",
    JS_DIR / "40-board-routing.js",
]
MAX_LINES = 2500


def _fn_body(src: str, name: str) -> str:
    m = re.search(r"^function " + re.escape(name) + r"\([^)]*\) \{[\s\S]*?^\}$", src, re.MULTILINE)
    assert m is not None, f"{name} not found"
    return m.group(0)


class InChatApprovalStaticTests(unittest.TestCase):
    def test_sheet_markup_inside_messenger_dialog(self) -> None:
        html = MARKUP.read_text(encoding="utf-8")
        start = html.find('<dialog id="messengerDialog"')
        end = html.find("</dialog>", start)
        self.assertGreaterEqual(start, 0)
        dialog = html[start:end]
        for needle in (
            'id="ktmApprovalFormSheet"',
            'role="dialog"',
            'aria-modal="false"',
            'id="ktmApprovalFormSheetScrim"',
            'id="ktmApprovalFormSheetTitle"',
            'id="ktmApprovalFormSheetClose"',
            'id="ktmApprovalFormSheetBody"',
        ):
            self.assertIn(needle, dialog, f"{needle} missing inside #messengerDialog")
        self.assertRegex(dialog, r'<div id="ktmApprovalFormSheet"[^>]*\bhidden>')
        self.assertNotIn("<select", dialog[dialog.find("ktmApprovalFormSheet"):dialog.find("ktmApprovalFormSheetBody") + 60])

    def _assert_routing(self, src: str, label: str) -> None:
        body = _fn_body(src, "focusApprovalFullCard")
        chat_idx = body.find("openInChatApprovalForm(ap)")
        ws_idx = body.find("focusWorkspaceApprovalCard(ap)")
        self.assertGreater(chat_idx, 0, f"{label}: must route to openInChatApprovalForm")
        self.assertGreater(ws_idx, 0, f"{label}: workspace fallback must remain")
        self.assertLess(chat_idx, ws_idx, f"{label}: in-chat route must win when dialog is open")
        self.assertRegex(body, r"if \(md && md\.open\) \{\s*openInChatApprovalForm\(ap\);\s*return true;\s*\}")
        self.assertIn("getElementById('messengerDialog')", body)

    def test_focus_full_card_routes_in_chat_when_dialog_open(self) -> None:
        self._assert_routing(FORMS_JS.read_text(encoding="utf-8"), "source")

    def test_bundle_routes_in_chat_when_dialog_open(self) -> None:
        self._assert_routing(DASHBOARD_PATH.read_text(encoding="utf-8"), "dashboard.html")

    def test_open_never_closes_dialog_or_opens_inbox(self) -> None:
        src = FORMS_JS.read_text(encoding="utf-8")
        for name in ("openInChatApprovalForm", "syncInChatApprovalForm", "renderInChatApprovalFormBody"):
            body = _fn_body(src, name)
            self.assertNotIn("openCeoInboxDrawer", body, name)
            self.assertNotIn(".close()", body, name)
            self.assertNotIn("focusWorkspaceApprovalCard", body, name)

    def test_sync_protects_typing_and_closes_resolved(self) -> None:
        body = _fn_body(FORMS_JS.read_text(encoding="utf-8"), "syncInChatApprovalForm")
        self.assertIn("isApprovalFormFocused(body)", body)
        self.assertIn("inChatApprovalFormDeferred = true", body)
        self.assertIn("!== 'pending'", body)
        render = _fn_body(FORMS_JS.read_text(encoding="utf-8"), "renderInChatApprovalFormBody")
        self.assertIn("captureApprovalFormDrafts(body)", render)
        self.assertIn("restoreApprovalFormDrafts(body)", render)
        flush = _fn_body(FORMS_JS.read_text(encoding="utf-8"), "flushApprovalFormDeferredRefreshes")
        self.assertIn("syncInChatApprovalForm()", flush)

    def test_banner_and_submit_paths_wired(self) -> None:
        src = TOPOLOGY_JS.read_text(encoding="utf-8")
        self.assertIn("syncInChatApprovalForm()", _fn_body(src, "renderKtmApprovalBanner"))
        self.assertIn("finishInChatApprovalForm(ap.id)", src[src.find("async function submitApprovalDecision"):src.find("function renderApprovalCard")])

    def test_escape_closes_sheet_before_dialog(self) -> None:
        src = SHORTCUTS_JS.read_text(encoding="utf-8")
        sheet_idx = src.find("$('ktmApprovalFormSheet') && !$('ktmApprovalFormSheet').hidden")
        gallery_idx = src.find("$('ktmGalleryDrawer') && !$('ktmGalleryDrawer').hidden && $('messengerDialog')")
        self.assertGreater(sheet_idx, 0)
        self.assertLess(sheet_idx, gallery_idx)
        self.assertIn("closeInChatApprovalForm(true)", src[sheet_idx:gallery_idx])

    def test_css_uses_existing_tokens(self) -> None:
        css = CSS.read_text(encoding="utf-8")
        start = css.find(".ktm-approval-form-sheet{")
        self.assertGreater(start, 0)
        block = css[start:]
        self.assertIn("max-height:78%", block)
        self.assertNotRegex(block, r"#[0-9a-fA-F]{3,8}\b", "sheet CSS must use tokens, not raw hex colors")

    def test_touched_js_under_line_cap(self) -> None:
        for path in TOUCHED_JS:
            n = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLess(n, MAX_LINES, f"{path.name} has {n} lines")
        n = len((JS_DIR / "40-board-routing.js").read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(n, 2494, "40-board-routing.js must not grow")

    def test_dashboard_bundle_is_up_to_date(self) -> None:
        runtime = shutil.which("node") or shutil.which("bun")
        self.assertIsNotNone(runtime)
        proc = subprocess.run([runtime, str(BUILD_SCRIPT), "--check"], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)


_SHEET_HELPERS = r"""
const sheet = $id('ktmApprovalFormSheet');
const sheetBody = $id('ktmApprovalFormSheetBody');
const md = $id('messengerDialog');
const drawer = $id('ceoInboxDrawer');
async function openSheetFromBanner() {
 await openChat();
 $A.renderKtmApprovalBanner();
 const btn = $id('ktmApprovalBanner').querySelector('.ktm-approval-open');
 btn.click();
 await waitUntil('sheet open', () => !sheet.hidden && !!approvalForm(sheetBody, 101));
 return btn;
}
function snap() {
 return {
  dialogOpen: md.open,
  drawerHidden: drawer.hidden,
  sheetHidden: sheet.hidden,
  sheetHasForm: !!approvalForm(sheetBody, 101),
 };
}
function escape() {
 const target = document.activeElement || document.body;
 const ev = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
 target.dispatchEvent(ev);
 return ev.defaultPrevented;
}
"""

_SCENARIO_OPEN_TYPE_SUBMIT = _PREAMBLE_JS + _SHEET_HELPERS + r"""
const btn = await openSheetFromBanner();
const afterOpen = snap();
const input = sheetBody.querySelector('#sheet-ap-101-f0');
const focusInSheet = sheet.contains(document.activeElement);
const firstFocusId = document.activeElement ? document.activeElement.id : '';
const chatInputCount = document.querySelectorAll('#chat-ap-101-f0').length;
const sheetInputCount = document.querySelectorAll('#sheet-ap-101-f0').length;
setValue(input, '시트 초안');
// SSE refresh while typing: must not re-render (same node, same value).
$A.displayed = { ...$A.displayed, approvals: $A.displayed.approvals.map(a => Number(a.id) === 101 ? { ...a, summary: '업데이트된 요약' } : a) };
$A.renderKtmApprovalBanner();
const duringTyping = {
 sameNode: sheetBody.querySelector('#sheet-ap-101-f0') === input,
 value: input.value,
 summary: (sheetBody.querySelector('.kt-approval-summary') || {}).textContent || '',
};
// Focus leaves the form: deferred re-render flushes with the draft restored.
$id('ktmApprovalFormSheetClose').focus();
await waitUntil('deferred sheet re-render', () => ((sheetBody.querySelector('.kt-approval-summary') || {}).textContent || '') === '업데이트된 요약');
const afterFlush = {
 newNode: sheetBody.querySelector('#sheet-ap-101-f0') !== input,
 value: sheetBody.querySelector('#sheet-ap-101-f0').value,
 sheetHidden: sheet.hidden,
};
approvalForm(sheetBody, 101).querySelector('.ap-form-submit').click();
const state = await waitForPayloads(1);
await waitUntil('sheet closes after submit', () => sheet.hidden);
return { afterOpen, focusInSheet, firstFocusId, chatInputCount, sheetInputCount, duringTyping, afterFlush, afterSubmit: snap(), sheetEmpty: sheetBody.childElementCount === 0, payloads: state.payloads, focusAfter: document.activeElement ? document.activeElement.id : '' };
"""

_SCENARIO_ESCAPE_AND_CLOSE = _PREAMBLE_JS + _SHEET_HELPERS + r"""
await openSheetFromBanner();
const escPrevented = escape();
const afterEscape = snap();
$A.renderKtmApprovalBanner();
$id('ktmApprovalBanner').querySelector('.ktm-approval-open').click();
await waitUntil('sheet reopened', () => !sheet.hidden);
$id('ktmApprovalFormSheetClose').click();
const afterCloseBtn = snap();
$A.renderKtmApprovalBanner();
$id('ktmApprovalBanner').querySelector('.ktm-approval-open').click();
await waitUntil('sheet reopened 2', () => !sheet.hidden);
$id('ktmApprovalFormSheetScrim').click();
const afterScrim = snap();
$A.renderKtmApprovalBanner();
$id('ktmApprovalBanner').querySelector('.ktm-approval-open').click();
await waitUntil('sheet reopened 3', () => !sheet.hidden);
md.close();
await sleep(30);
const afterDialogClose = snap();
return { escPrevented, afterEscape, afterCloseBtn, afterScrim, afterDialogClose };
"""

_SCENARIO_RESOLVED_ELSEWHERE = _PREAMBLE_JS + _SHEET_HELPERS + r"""
await openSheetFromBanner();
const input = sheetBody.querySelector('#sheet-ap-101-f0');
setValue(input, '다른 곳에서 결정됨');
$A.displayed = { ...$A.displayed, approvals: $A.displayed.approvals.map(a => Number(a.id) === 101 ? { ...a, status: 'approved' } : a) };
$A.renderKtmApprovalBanner();
const after = snap();
return { after, sheetEmpty: sheetBody.childElementCount === 0, draftKept: $A.approvalFormDrafts.has('101') };
"""

_SCENARIOS = [
    {"name": "open_type_submit", "expr": _SCENARIO_OPEN_TYPE_SUBMIT},
    {"name": "escape_and_close", "expr": _SCENARIO_ESCAPE_AND_CLOSE},
    {"name": "resolved_elsewhere", "expr": _SCENARIO_RESOLVED_ELSEWHERE},
]


class InChatApprovalBrowserTests(unittest.TestCase):
    results: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        chrome = _find_chrome_binary()
        node = shutil.which("node")
        if chrome is None or node is None:
            raise AssertionError(f"Headless Chrome tests require chrome and node (chrome={chrome!r}, node={node!r})")
        cls.stop_event = threading.Event()
        handler = _make_handler(_make_base_fixture(), cls.stop_event)
        cls.server = _QuietThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, name="inchat-approval-http", daemon=True)
        cls.server_thread.start()
        base_url = "http://127.0.0.1:%d" % cls.server.server_address[1]
        with tempfile.TemporaryDirectory(prefix="inchat_approval_cdp_") as tmp:
            js_path = Path(tmp) / "run_cdp.js"
            js_path.write_text(_HARNESS_JS, encoding="utf-8")
            proc = subprocess.run(
                [node, str(js_path), chrome, base_url, json.dumps(_SCENARIOS, ensure_ascii=False)],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
        if proc.returncode != 0:
            raise AssertionError(f"CDP harness failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
        cls.results = json.loads(lines[-1])

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "server", None):
            cls.stop_event.set()
            cls.server.shutdown()
            cls.server.server_close()

    def test_fill_in_opens_sheet_inside_open_dialog(self) -> None:
        v = self.results["open_type_submit"]["value"]
        self.assertEqual(
            v["afterOpen"],
            {"dialogOpen": True, "drawerHidden": True, "sheetHidden": False, "sheetHasForm": True},
        )
        self.assertTrue(v["focusInSheet"])
        self.assertEqual(v["firstFocusId"], "sheet-ap-101-f0")
        self.assertEqual(v["chatInputCount"], 1, "sheet must not duplicate the inline chat input id")
        self.assertEqual(v["sheetInputCount"], 1)

    def test_sse_refresh_never_loses_typing(self) -> None:
        v = self.results["open_type_submit"]["value"]
        self.assertTrue(v["duringTyping"]["sameNode"])
        self.assertEqual(v["duringTyping"]["value"], "시트 초안")
        self.assertNotEqual(v["duringTyping"]["summary"], "업데이트된 요약")
        self.assertTrue(v["afterFlush"]["newNode"])
        self.assertEqual(v["afterFlush"]["value"], "시트 초안")
        self.assertFalse(v["afterFlush"]["sheetHidden"])

    def test_submit_once_and_land_back_in_chat(self) -> None:
        v = self.results["open_type_submit"]["value"]
        self.assertEqual(len(v["payloads"]), 1, "exactly one decision submitted")
        payload = v["payloads"][0]
        self.assertEqual(payload["approval_id"], 101)
        self.assertEqual(payload["payload"]["decision"], "approved")
        self.assertEqual(payload["payload"]["answers"], {"memo": "시트 초안"})
        self.assertEqual(
            v["afterSubmit"],
            {"dialogOpen": True, "drawerHidden": True, "sheetHidden": True, "sheetHasForm": False},
        )
        self.assertTrue(v["sheetEmpty"])
        self.assertEqual(v["focusAfter"], "ktmInput")

    def test_escape_close_button_and_scrim_close_only_sheet(self) -> None:
        v = self.results["escape_and_close"]["value"]
        self.assertTrue(v["escPrevented"])
        closed_only_sheet = {"dialogOpen": True, "drawerHidden": True, "sheetHidden": True, "sheetHasForm": False}
        self.assertEqual(v["afterEscape"], closed_only_sheet)
        self.assertEqual(v["afterCloseBtn"], closed_only_sheet)
        self.assertEqual(v["afterScrim"], closed_only_sheet)

    def test_closing_dialog_closes_sheet(self) -> None:
        v = self.results["escape_and_close"]["value"]
        self.assertFalse(v["afterDialogClose"]["dialogOpen"])
        self.assertTrue(v["afterDialogClose"]["sheetHidden"])
        self.assertTrue(v["afterDialogClose"]["drawerHidden"])

    def test_resolved_elsewhere_auto_closes_sheet(self) -> None:
        v = self.results["resolved_elsewhere"]["value"]
        self.assertTrue(v["after"]["dialogOpen"])
        self.assertTrue(v["after"]["sheetHidden"])
        self.assertTrue(v["sheetEmpty"])
        self.assertTrue(v["after"]["drawerHidden"])


if __name__ == "__main__":
    unittest.main()
