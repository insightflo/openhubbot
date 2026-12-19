"""Web Chat UX regression tests for unanswered auto-scroll/jump bar and composer dismiss/delete controls."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_section(html: str, start_marker: str, end_marker: str) -> str:
    start = html.index(start_marker)
    end = html.index(end_marker, start)
    return html[start:end]


def _extract_styles(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<style\b[^>]*>([\s\S]*?)</style>", html, re.IGNORECASE)]


def _extract_messenger_dialog_html(html: str) -> str:
    m = re.search(r'<dialog\s+id="messengerDialog"[^>]*>[\s\S]*?</dialog>', html, re.IGNORECASE)
    if m is None:
        raise AssertionError('Could not find <dialog id="messengerDialog"> in dashboard.html')
    return m.group(0)


def _find_chrome_binary() -> str | None:
    env_bin = os.environ.get("CHROME_BIN") or os.environ.get("CHROMIUM_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return str(cand)
    return None


class _ButtonCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.buttons_by_id: dict[str, dict[str, str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "button":
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        btn_id = attr_map.get("id", "")
        if btn_id:
            self.buttons_by_id[btn_id] = attr_map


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


def _parse_hex(color_str: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"#([0-9a-f]{6})", color_str.strip().lower())
    if not m:
        raise AssertionError(f"Expected 6-digit #rrggbb color, got: {color_str!r}")
    h = m.group(1)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _contrast(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    def _lum(rgb: tuple[int, int, int]) -> float:
        def _c(v: int) -> float:
            s = v / 255.0
            return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

        return 0.2126 * _c(rgb[0]) + 0.7152 * _c(rgb[1]) + 0.0722 * _c(rgb[2])

    l1, l2 = _lum(fg), _lum(bg)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _extract_css_decl(html: str, selector: str, prop: str) -> str:
    matches = list(re.finditer(rf"(?<![\w.-]){re.escape(selector)}\{{([^}}]+)\}}", html))
    if not matches:
        raise AssertionError(f"Missing CSS rule for selector: {selector!r}")
    for m in reversed(matches):
        pm = re.search(rf"(?:^|;)\s*{re.escape(prop)}\s*:\s*([^;}}]+)", m.group(1))
        if pm is not None:
            return pm.group(1).strip()
    raise AssertionError(f"Missing CSS property {prop!r} in {selector!r}")


class ChatUnansweredAndDismissStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        parser = _ButtonCollector()
        parser.feed(cls.html)
        cls.buttons_by_id = parser.buttons_by_id

    def test_security_scripts_and_pure_helper_markers(self) -> None:
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "state.peers", "eval(", "new Function"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.html)

        self.assertIn("// --- Chat UX Unanswered & Composer Dismiss Pure Helpers ---", self.html)
        self.assertIn("// --- End Chat UX Unanswered & Composer Dismiss Pure Helpers ---", self.html)

        scripts = _extract_scripts(self.html)
        self.assertEqual(len(scripts), 2)
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required")
        for idx, script in enumerate(scripts):
            with self.subTest(script=idx):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, f"script[{idx}] failed node --check: {proc.stderr}")

    def test_dom_markup_aria_and_ko_en_i18n(self) -> None:
        m_start = self.html.index('<dialog id="messengerDialog"')
        m_end = self.html.index("</dialog>", m_start)
        m_block = self.html[m_start:m_end]

        for req_id in (
            "ktmUnansweredJumpBar",
            "ktmUnansweredJumpBtn",
            "ktmUnansweredJumpDismissBtn",
            "ktmStatusRow",
            "ktmStatus",
            "ktmStatusDismissBtn",
            "ktmOutboxBar",
            "ktmOutboxRetryBtn",
            "ktmOutboxDiscardBtn",
            "ktmOutboxList",
            "ktmQueueBar",
        ):
            with self.subTest(element_id=req_id):
                self.assertIn(f'id="{req_id}"', m_block)

        # #ktmStatus must live inside #ktmStatusRow with aria-live="polite" and dismiss button
        status_row_start = m_block.index('id="ktmStatusRow"')
        status_row_end = m_block.index("</div>", m_block.index('id="ktmStatusDismissBtn"', status_row_start))
        status_row_block = m_block[status_row_start:status_row_end]
        self.assertIn('id="ktmStatus"', status_row_block)
        self.assertIn('aria-live="polite"', status_row_block)
        self.assertIn('id="ktmStatusDismissBtn"', status_row_block)

        # Dynamic controls rendered via safe DOM
        self.assertIn("ktm-outbox-item-del", self.html)
        self.assertIn("ktm-queue-clear-all", self.html)
        self.assertIn("cancelAllQueuedMessagesForRoom", self.html)
        self.assertIn("kt-opt-btn discard", self.html)
        self.assertIn("t('✕ 삭제', '✕ Discard')", self.html)
        self.assertIn("t('전송 실패 메시지 삭제', 'Discard failed message')", self.html)
        self.assertIn("kt-unans-clear-btn", self.html)
        self.assertIn("clearBtn.type = 'button'", self.html)
        self.assertIn("t('이 메시지의 봇 답장 대기 해제', 'Clear waiting-on-bot notice for this message')", self.html)
        self.assertIn("api('/api/messages/clear-unanswered'", self.html)
        self.assertIn("clearUnansweredMessages", self.html)
        self.assertIn("setTxt('#ktmUnansweredJumpDismissBtn .kub-lbl', '해제', 'Clear')", self.html)
        self.assertIn("내 승인 ", self.html)
        self.assertIn("Your approval ", self.html)
        self.assertIn("봇 답장 대기 ", self.html)
        self.assertIn("Awaiting bot ", self.html)

        # All new static buttons must have explicit aria-labels and type="button"
        for bid in (
            "ktmUnansweredJumpBtn",
            "ktmUnansweredJumpDismissBtn",
            "ktmStatusDismissBtn",
            "ktmOutboxRetryBtn",
            "ktmOutboxDiscardBtn",
        ):
            with self.subTest(button_id=bid):
                self.assertIn(bid, self.buttons_by_id)
                self.assertEqual(self.buttons_by_id[bid].get("type"), "button")
                self.assertTrue(self.buttons_by_id[bid].get("aria-label", "").strip(), f"Missing aria-label on #{bid}")

        # KO + EN localization wired in applyStaticLang()
        lang_start = self.html.index("function applyStaticLang()")
        lang_end = self.html.index("function applyTheme(", lang_start)
        lang_block = self.html[lang_start:lang_end]
        for key_id in (
            "ktmUnansweredJumpBar",
            "ktmUnansweredJumpBtn",
            "ktmUnansweredJumpDismissBtn",
            "ktmStatusDismissBtn",
            "ktmOutboxBar",
            "ktmOutboxRetryBtn",
            "ktmOutboxDiscardBtn",
        ):
            with self.subTest(i18n_id=key_id):
                self.assertIn(key_id, lang_block)
        self.assertIn("renderKtmOutboxBar", lang_block)
        self.assertIn("renderKtmUnansweredJumpBar", lang_block)

        # Room open auto-jump nonce + explicit jump guards
        self.assertIn("ktmRoomOpenNonce", self.html)
        self.assertIn("ktmUnansweredAutoJumpedNonce", self.html)
        self.assertIn("jumpToUnansweredMessage", self.html)
        self.assertIn("maybeAutoJumpToUnanswered", self.html)
        self.assertIn("focusUnanswered: true", self.html)

    def test_compositor_only_transitions_reduced_motion_and_wcag_aa_contrast(self) -> None:
        css_start = self.html.index("/* --- Chat UX: Unanswered Jump Bar & Composer Dismiss Controls --- */")
        css_end = self.html.index("</style>", css_start)
        css_block = self.html[css_start:css_end]

        self.assertIn("@media (max-width: 760px)", css_block)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css_block)
        self.assertIn(":focus-visible", css_block)

        transitions = list(re.finditer(r"transition\s*:\s*([^;}]+)", css_block))
        self.assertGreaterEqual(len(transitions), 1)
        for m in transitions:
            val = m.group(1)
            self.assertNotRegex(
                val,
                r"\b(width|height|left|right|top|bottom|margin|padding|all|background|color|border)\b",
                f"Disallowed non-compositor transition: {val!r}",
            )
            for ms in re.finditer(r"(\d+)ms", val):
                self.assertLessEqual(int(ms.group(1)), 180, f"Transition exceeds 180ms: {val!r}")

        contrast_pairs = [
            (".ktm-unanswered-jump-bar", "color", "background"),
            (':root[data-theme="light"] .ktm-unanswered-jump-bar', "color", "background"),
            (".ktm-unanswered-jump-btn", "color", "background"),
            (':root[data-theme="light"] .ktm-unanswered-jump-btn', "color", "background"),
            (".ktm-unanswered-jump-dismiss", "color", "background"),
            (':root[data-theme="light"] .ktm-unanswered-jump-dismiss', "color", "background"),
            (".kt-unans-clear-btn", "color", "background"),
            (':root[data-theme="light"] .kt-unans-clear-btn', "color", "background"),
            (".ktm-status-dismiss", "color", "background"),
            (':root[data-theme="light"] .ktm-status-dismiss', "color", "background"),
            (".ktm-status-row.success .ktm-status-dismiss", "color", "background"),
            (':root[data-theme="light"] .ktm-status-row.success .ktm-status-dismiss', "color", "background"),
            (".ktm-outbox-item", "color", "background"),
            (':root[data-theme="light"] .ktm-outbox-item', "color", "background"),
            (".ktm-outbox-item-del", "color", "background"),
            (':root[data-theme="light"] .ktm-outbox-item-del', "color", "background"),
            (".ktm-queue-clear-all", "color", "background"),
            (':root[data-theme="light"] .ktm-queue-clear-all', "color", "background"),
            (".kt-opt-btn.discard", "color", "background"),
            (':root[data-theme="light"] .kt-opt-btn.discard', "color", "background"),
        ]
        for sel, fg_p, bg_p in contrast_pairs:
            with self.subTest(selector=sel):
                fg = _parse_hex(_extract_css_decl(css_block, sel, fg_p))
                bg = _parse_hex(_extract_css_decl(css_block, sel, bg_p))
                ratio = _contrast(fg, bg)
                self.assertGreaterEqual(ratio, 4.5, f"{sel} contrast {ratio:.2f}:1 < 4.5:1")

        # WCAG 2.5.8 target size >= 24x24px and <= 150ms GPU-only transitions on clear controls
        for sel in (".kt-unans-clear-btn", ".ktm-unanswered-jump-dismiss"):
            with self.subTest(target_size=sel):
                self.assertEqual(_extract_css_decl(css_block, sel, "min-width"), "24px")
                self.assertEqual(_extract_css_decl(css_block, sel, "min-height"), "24px")
                tr_val = _extract_css_decl(css_block, sel, "transition")
                for ms in re.finditer(r"(\d+)ms", tr_val):
                    self.assertLessEqual(int(ms.group(1)), 150, f"{sel} transition exceeds 150ms: {tr_val!r}")


    def test_mobile_bubble_status_layout_structure_contracts(self) -> None:
        render_block = _extract_section(self.html, "function renderMessengerMain(", "function syncTypingHost(")
        self.assertNotIn("meta.append(unansRow)", render_block)
        self.assertNotIn("meta.append(unanswered)", render_block)
        self.assertIn("col.append(wrap);\n   if (unansRow) col.append(unansRow);", render_block)
        self.assertLess(
            render_block.index("col.append(wrap);"),
            render_block.index("if (unansRow) col.append(unansRow);"),
        )

        optimistic_start = render_block.index("for (const opt of pendingOptimistic)")
        optimistic_block = render_block[optimistic_start:]
        self.assertNotIn("wrap.append(bubble, meta);", optimistic_block)
        self.assertIn("wrap.append(bubble);\n   col.append(wrap, meta);", optimistic_block)

        self.assertIn(".kt-bubble-wrap{display:flex;align-items:flex-end;gap:5px;max-width:100%;position:relative}", self.html)
        action_start = self.html.index(".kt-bubble-acts:not(.msg-doc-actions){position:absolute")
        mobile_start = self.html.rindex("@media(max-width:760px){", 0, action_start)
        mobile_end = self.html.index("\n}\n@media(min-width:1700px)", action_start)
        mobile_actions = self.html[mobile_start:mobile_end]
        self.assertIn("position:absolute", mobile_actions)
        self.assertIn("z-index:6", mobile_actions)
        self.assertIn("bottom:calc(100% + 2px)", mobile_actions)
        self.assertIn("top:auto", mobile_actions)
        self.assertNotIn("top:calc(100% + 2px)", mobile_actions)
        self.assertIn(".kt-row.left .kt-bubble-acts:not(.msg-doc-actions){left:0;right:auto}", mobile_actions)
        self.assertIn(
            ".kt-row:hover .kt-bubble-wrap:not(:hover):not(:focus-within)>.kt-bubble-acts:not(.msg-doc-actions),",
            mobile_actions,
        )
        self.assertIn(
            ".kt-row:focus-within .kt-bubble-wrap:not(:hover):not(:focus-within)>.kt-bubble-acts:not(.msg-doc-actions){opacity:0;pointer-events:none}",
            mobile_actions,
        )
        self.assertIn(".kt-row:hover:has(.kt-act-btn.tts-playing)", mobile_actions)
        self.assertIn(".kt-row:focus-within:has(.kt-act-btn.tts-playing)", mobile_actions)
        self.assertNotIn("transition", mobile_actions)
        self.assertIn(".ktm-log,.ktm-log.density-compact{padding-top:34px}", self.html)
        self.assertIn(".kt-unans-row{display:inline-flex;align-items:center;gap:4px;flex-wrap:wrap;justify-content:flex-end;margin-top:4px;max-width:100%}", self.html)
        self.assertIn(".kt-row.left .kt-unans-row{justify-content:flex-start;align-self:flex-start}", self.html)
        self.assertIn(".kt-opt-meta{display:inline-flex;flex-direction:row;align-items:center;gap:6px;flex-wrap:wrap;justify-content:flex-end;margin-top:4px;max-width:100%", self.html)


class ChatUnansweredAndDismissLogicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.html = html
        cls.r6_helpers = _extract_section(html, "// --- R6-10 UX Pure Helpers ---", "// --- End R6-10 UX Pure Helpers ---")
        cls.chat_helpers = _extract_section(
            html,
            "// --- Chat UX Unanswered & Composer Dismiss Pure Helpers ---",
            "// --- End Chat UX Unanswered & Composer Dismiss Pure Helpers ---",
        )

    def test_collect_room_unanswered_ids_cycling_and_window_expansion(self) -> None:
        res = _run_node_json(
            self.r6_helpers
            + "\n"
            + self.chat_helpers
            + r"""
const now = Date.parse('2026-12-09T12:10:00Z');
const peerList = [
 { id: 'bot-a', role: 'bot' },
 { id: 'bot-b', role: 'bot' },
 { id: 'human-me', role: 'human' },
];
const items = [
 // Unsorted chronological timestamps; id 20 is newer than id 10
 { id: 20, sent_at: '2026-12-09T12:05:00Z', recipients: [{ id: 'bot-a', delivered: true, replied_at: null, sent_at: '2026-12-09T12:05:00Z' }] },
 { id: 10, sent_at: '2026-12-09T12:02:00Z', recipients: [{ id: 'bot-b', delivered: true, replied_at: null, sent_at: '2026-12-09T12:02:00Z' }] },
 // Too recent (< 2 min threshold) -> excluded
 { id: 30, sent_at: '2026-12-09T12:09:00Z', recipients: [{ id: 'bot-a', delivered: true, replied_at: null, sent_at: '2026-12-09T12:09:00Z' }] },
 // Already replied -> excluded
 { id: 40, sent_at: '2026-12-09T12:01:00Z', recipients: [{ id: 'bot-a', delivered: true, replied_at: '2026-12-09T12:02:00Z', sent_at: '2026-12-09T12:01:00Z' }] },
 // Not delivered -> excluded
 { id: 50, sent_at: '2026-12-09T12:01:00Z', recipients: [{ id: 'bot-a', delivered: false, replied_at: null, sent_at: '2026-12-09T12:01:00Z' }] },
 // Human target -> excluded
 { id: 60, sent_at: '2026-12-09T12:01:00Z', recipients: [{ id: 'human-me', delivered: true, replied_at: null, sent_at: '2026-12-09T12:01:00Z' }] },
 // System message -> excluded
 { id: 70, kind: 'system', sent_at: '2026-12-09T12:00:00Z', recipients: [{ id: 'bot-a', delivered: true, replied_at: null, sent_at: '2026-12-09T12:00:00Z' }] },
 // Raw/flat message shape targeting non-human bot -> included (oldest at 12:00:30Z)
 { id: 5, delivered: 1, replied_at: null, to_id: 'bot-a', sent_at: '2026-12-09T12:00:30Z' },
 // Permanently cleared top-level message -> excluded
 { id: 80, delivered: 1, replied_at: null, unanswered_cleared_at: '2026-12-09T12:09:00Z', to_id: 'bot-a', sent_at: '2026-12-09T12:00:10Z' },
 // Permanently cleared recipient -> excluded
 { id: 81, sent_at: '2026-12-09T12:00:20Z', recipients: [{ id: 'bot-a', delivered: true, replied_at: null, unanswered_cleared_at: '2026-12-09T12:09:00Z', sent_at: '2026-12-09T12:00:20Z' }] },
 // Duplicate id -> deduplicated
 { id: 10, sent_at: '2026-12-09T12:02:00Z', recipients: [{ id: 'bot-b', delivered: true, replied_at: null, sent_at: '2026-12-09T12:02:00Z' }] },
];

const collected = collectRoomUnansweredMsgIds(items, now, { peers: peerList });
const collectedWithLocalClear = collectRoomUnansweredMsgIds(items, now, { peers: peerList, clearedIds: new Set(['10']) });

// Cycling index 0 -> 1 -> 2 -> 0
const cycleSeq = [];
let idx = -1;
for (let i = 0; i < 5; i++) {
 idx = nextUnansweredJumpIndex(idx, collected.length);
 cycleSeq.push(idx);
}
const emptyCycle = nextUnansweredJumpIndex(0, 0);
const singleCycle = [nextUnansweredJumpIndex(-1, 1), nextUnansweredJumpIndex(0, 1)];

// Window expansion when target is older than default 120-msg slice
const bigRoom = [];
for (let i = 1; i <= 260; i++) {
 bigRoom.push({ id: i, sent_at: new Date(now - (300 - i) * 60000).toISOString() });
}
const initialSlice = sliceRoomWindow(bigRoom, 120);
const targetOldId = 15; // index 14 -> outside last 120 (141..260)
const inInitial = initialSlice.visible.some(x => x.id === targetOldId);
const exp = computeExpandedWindowLimit(bigRoom, targetOldId, 120, 120);
const expandedSlice = sliceRoomWindow(bigRoom, exp.requiredLimit);
const inExpanded = expandedSlice.visible.some(x => x.id === targetOldId);

// Target already inside window -> no expansion needed
const expRecent = computeExpandedWindowLimit(bigRoom, 250, 120, 120);

const koLbl = formatUnansweredJumpLabel(3, 0, 'ko');
const enLbl = formatUnansweredJumpLabel(3, 1, 'en');

// Per-item offline outbox deletion removes ONLY the selected item
const mem = new Map();
const storage = { getItem: k => mem.has(k) ? mem.get(k) : null, setItem: (k, v) => mem.set(k, String(v)) };
const outbox = createOfflineOutboxStore(storage, 'test.outbox');
outbox.enqueue({ id: 'c1', roomId: 'direct:bot-a', text: 'first offline msg' });
outbox.enqueue({ id: 'c2', roomId: 'direct:bot-a', text: 'second offline msg' });
outbox.enqueue({ id: 'c3', roomId: 'direct:bot-b', text: 'third offline msg' });
outbox.remove('c2');
const remainingOutboxIds = outbox.list().map(x => x.id);

console.log(JSON.stringify({
 collected,
 collectedWithLocalClear,
 cycleSeq,
 emptyCycle,
 singleCycle,
 inInitial,
 exp,
 inExpanded,
 expRecent,
 koLbl,
 enLbl,
 remainingOutboxIds,
}));
"""
        )
        self.assertEqual(res["collected"], [5, 10, 20])
        self.assertEqual(res["collectedWithLocalClear"], [5, 20])
        self.assertEqual(res["cycleSeq"], [0, 1, 2, 0, 1])
        self.assertEqual(res["emptyCycle"], -1)
        self.assertEqual(res["singleCycle"], [0, 0])
        self.assertFalse(res["inInitial"])
        self.assertTrue(res["exp"]["found"])
        self.assertTrue(res["exp"]["expanded"])
        self.assertGreaterEqual(res["exp"]["requiredLimit"], 246)
        self.assertTrue(res["inExpanded"])
        self.assertTrue(res["expRecent"]["found"])
        self.assertFalse(res["expRecent"]["expanded"])
        self.assertEqual(res["expRecent"]["requiredLimit"], 120)
        self.assertEqual(res["koLbl"], "봇 답장 대기 3건 · 이동 (1/3)")
        self.assertEqual(res["enLbl"], "Awaiting bot (3) · Jump (2/3)")
        self.assertEqual(res["remainingOutboxIds"], ["c1", "c3"])

    def test_unanswered_cleared_at_exclusion_and_optimistic_clear_rollback(self) -> None:
        helper_start = self.html.index("const UNANSWERED_UI_THRESHOLD_MS")
        helper_end = self.html.index("// Peers without `kind`", helper_start)
        helper_block = self.html[helper_start:helper_end]

        sig_start = self.html.index("const msgSig = [")
        sig_end = self.html.index("].join('|');", sig_start) + len("].join('|');")
        sig_block = self.html[sig_start:sig_end]

        clear_start = self.html.index("async function clearUnansweredMessages(")
        clear_end = self.html.index("function jumpToUnansweredMessage(", clear_start)
        clear_block = self.html[clear_start:clear_end]

        res = _run_node_json(
            r"""
let lang = 'ko';
let nowMs = Date.parse('2026-12-09T12:10:00Z');
Date.now = () => nowMs;
const text = v => v == null ? '' : String(v);
const t = (ko, en) => lang === 'ko' ? ko : en;
const isHuman = p => p && text(p.role).toLowerCase() === 'human';
const delivered = m => m && (m.delivered === true || m.delivered === 1);
const linkEndpointId = id => text(id);
const displayName = id => id;
const localClearedUnansweredIds = new Set();
const document = { createElement: tag => ({ tag, textContent: '', title: '', attrs: {}, setAttribute(k, v) { this.attrs[k] = String(v); } }) };
const el = (tag, className, content) => { const n = document.createElement(tag); n.className = className || ''; if (content != null) n.textContent = text(content); return n; };
const peerList = [{ id: 'bot-a', role: 'bot', unanswered_count: 2, oldest_unanswered_at: '2026-12-09T12:00:00Z' }];
const peers = () => peerList;
const cfg = { id: 'direct:bot-a' };
const canUseTts = () => false;
const histTopState = 'none';
const typingPeers = [];
const displayed = {
 peers: peerList,
 approvals: [],
 recent_messages: [
  { id: 101, to_id: 'bot-a', delivered: 1, replied_at: null, unanswered_cleared_at: null, sent_at: '2026-12-09T12:00:00Z' },
  { id: 102, to_id: 'bot-a', delivered: 1, replied_at: null, unanswered_cleared_at: null, sent_at: '2026-12-09T12:03:00Z' },
 ],
};
const latest = displayed;
const roomHistoryCache = new Map([['direct:bot-a', displayed.recent_messages.slice()]]);
let ktmRoomOpenNonce = 3;
let ktmUnansweredJumpState = { roomId: 'direct:bot-a', ids: [101, 102], index: 0, hiddenNonce: -1, forceJumpOnHistoryLoad: false };
const jumpBar = { hidden: false };
const $ = id => id === 'ktmUnansweredJumpBar' ? jumpBar : null;
const toasts = [];
const showToast = (msg, kind, action) => toasts.push({ msg, kind, hasRetry: Boolean(action && action.onClick) });
let renderCount = 0;
const renderMessengerSidebar = () => { renderCount += 1; };
const renderMessengerMain = () => { renderCount += 1; };
const render = () => { renderCount += 1; };
let refreshCalls = 0;
const refresh = async () => { refreshCalls += 1; };
const apiCalls = [];
let failNextApi = false;
const api = async (path, opts) => {
 apiCalls.push({ path, method: opts && opts.method, body: opts && opts.body ? JSON.parse(opts.body) : null });
 if (failNextApi) { failNextApi = false; throw new Error('offline'); }
 return { ok: true, cleared: 1, cleared_at: '2026-12-09T12:10:01Z' };
};
"""
            + helper_block
            + "\n"
            + clear_block
            + "\nfunction computeMsgSig(timeline) {\n"
            + sig_block
            + "\nreturn msgSig;\n}\n"
            + r"""
(async () => {
 const item = {
  id: 101,
  ids: [101],
  sent_at: '2026-12-09T12:00:00Z',
  undelivered: 0,
  unanswered_cleared_at: null,
  recipients: [{ id: 'bot-a', msg_id: 101, delivered: true, replied_at: null, unanswered_cleared_at: null, sent_at: '2026-12-09T12:00:00Z' }],
 };
 const sigBefore = computeMsgSig([item]);
 const minBefore = unansweredMinutesForMsg(item, nowMs);
 const badgeBefore = messageUnansweredBadge(item);

 // 1) Network failure -> rollback restores message, peer count, local set, and jump bar
 failNextApi = true;
 const btn = { disabled: false };
 await clearUnansweredMessages({ ids: [101], scope: 'message', triggerBtn: btn });
 const afterFail = {
  disabled: btn.disabled,
  localSize: localClearedUnansweredIds.size,
  msgCleared: displayed.recent_messages[0].unanswered_cleared_at,
  peerCount: peerList[0].unanswered_count,
  toastKind: toasts[toasts.length - 1].kind,
  toastRetry: toasts[toasts.length - 1].hasRetry,
 };

 // 2) Success -> persists cleared_at, decrements peer count, shows success toast, refreshes
 await clearUnansweredMessages({ ids: [101], scope: 'message', triggerBtn: btn });
 item.unanswered_cleared_at = displayed.recent_messages[0].unanswered_cleared_at;
 item.recipients[0].unanswered_cleared_at = displayed.recent_messages[0].unanswered_cleared_at;
 const sigAfter = computeMsgSig([item]);
 const minAfter = unansweredMinutesForMsg(item, nowMs);
 const badgeAfter = messageUnansweredBadge(item);
 const afterSuccess = {
  disabled: btn.disabled,
  msgCleared: displayed.recent_messages[0].unanswered_cleared_at,
  peerCount: peerList[0].unanswered_count,
  toastKind: toasts[toasts.length - 1].kind,
  toastMsg: toasts[toasts.length - 1].msg,
  refreshCalls,
  lastCall: apiCalls[apiCalls.length - 1],
 };

 // 3) Room-level clear hides banner and zeros direct peer count
 await clearUnansweredMessages({ ids: [102], roomId: 'direct:bot-a', peerId: 'bot-a', scope: 'room', triggerBtn: btn });
 const afterRoomClear = {
  barHidden: jumpBar.hidden,
  peerCount: peerList[0].unanswered_count,
  lastCall: apiCalls[apiCalls.length - 1],
 };

 console.log(JSON.stringify({
  sigChanged: sigBefore !== sigAfter,
  minBefore,
  minAfter,
  badgeBeforeText: badgeBefore && badgeBefore.textContent,
  badgeAfterNull: badgeAfter === null,
  afterFail,
  afterSuccess,
  afterRoomClear,
 }));
})();
"""
        )
        self.assertTrue(res["sigChanged"])
        self.assertEqual(res["minBefore"], 10)
        self.assertEqual(res["minAfter"], 0)
        self.assertEqual(res["badgeBeforeText"], "수신됨 · 봇 답장 대기 10분")
        self.assertTrue(res["badgeAfterNull"])
        self.assertFalse(res["afterFail"]["disabled"])
        self.assertEqual(res["afterFail"]["localSize"], 0)
        self.assertIsNone(res["afterFail"]["msgCleared"])
        self.assertEqual(res["afterFail"]["peerCount"], 2)
        self.assertEqual(res["afterFail"]["toastKind"], "error")
        self.assertTrue(res["afterFail"]["toastRetry"])
        self.assertFalse(res["afterSuccess"]["disabled"])
        self.assertEqual(res["afterSuccess"]["msgCleared"], "2026-12-09T12:10:01Z")
        self.assertEqual(res["afterSuccess"]["peerCount"], 1)
        self.assertEqual(res["afterSuccess"]["toastKind"], "success")
        self.assertIn("봇 답장 대기 1건을 영구 해제했습니다", res["afterSuccess"]["toastMsg"])
        self.assertEqual(res["afterSuccess"]["refreshCalls"], 1)
        self.assertEqual(res["afterSuccess"]["lastCall"]["path"], "/api/messages/clear-unanswered")
        self.assertEqual(res["afterSuccess"]["lastCall"]["method"], "POST")
        self.assertEqual(res["afterSuccess"]["lastCall"]["body"], {"ids": [101]})
        self.assertTrue(res["afterRoomClear"]["barHidden"])
        self.assertEqual(res["afterRoomClear"]["peerCount"], 0)
        self.assertEqual(
            res["afterRoomClear"]["lastCall"]["body"],
            {"ids": [102], "room_id": "direct:bot-a", "peer_id": "bot-a"},
        )

    def test_status_row_toggle_and_dismiss_behavior(self) -> None:
        status_start = self.html.index("function status(id, message, kind = 'error')")
        status_end = self.html.index("function relative(", status_start)
        status_fn = self.html[status_start:status_end]
        res = _run_node_json(
            r"""
const text = v => v == null ? '' : String(v);
function makeEl() {
 const classes = new Set();
 return {
  textContent: '',
  hidden: true,
  focused: false,
  classList: {
   toggle(cls, force) { if (force) classes.add(cls); else classes.delete(cls); },
   has(cls) { return classes.has(cls); },
   list() { return [...classes]; },
  },
  focus() { this.focused = true; },
 };
}
const nodes = { ktmStatus: makeEl(), ktmStatusRow: makeEl(), ktmInput: makeEl() };
const $ = id => nodes[id] || null;
"""
            + status_fn
            + r"""
status('ktmStatus', 'Network error', 'error');
const afterErr = {
 rowHidden: nodes.ktmStatusRow.hidden,
 statusHidden: nodes.ktmStatus.hidden,
 text: nodes.ktmStatus.textContent,
 rowErr: nodes.ktmStatusRow.classList.has('error'),
 statusErr: nodes.ktmStatus.classList.has('error'),
};
// Simulate #ktmStatusDismissBtn click handler
status('ktmStatus', '');
nodes.ktmInput.focus();
const afterDismiss = {
 rowHidden: nodes.ktmStatusRow.hidden,
 statusHidden: nodes.ktmStatus.hidden,
 text: nodes.ktmStatus.textContent,
 rowErr: nodes.ktmStatusRow.classList.has('error'),
 inputFocused: nodes.ktmInput.focused,
};
status('ktmStatus', 'Sent ok', 'success');
const afterOk = {
 rowHidden: nodes.ktmStatusRow.hidden,
 rowOk: nodes.ktmStatusRow.classList.has('success'),
 statusOk: nodes.ktmStatus.classList.has('success'),
};
console.log(JSON.stringify({ afterErr, afterDismiss, afterOk }));
"""
        )
        self.assertFalse(res["afterErr"]["rowHidden"])
        self.assertFalse(res["afterErr"]["statusHidden"])
        self.assertEqual(res["afterErr"]["text"], "Network error")
        self.assertTrue(res["afterErr"]["rowErr"])
        self.assertTrue(res["afterErr"]["statusErr"])

        self.assertTrue(res["afterDismiss"]["rowHidden"])
        self.assertTrue(res["afterDismiss"]["statusHidden"])
        self.assertEqual(res["afterDismiss"]["text"], "")
        self.assertFalse(res["afterDismiss"]["rowErr"])
        self.assertTrue(res["afterDismiss"]["inputFocused"])

        self.assertFalse(res["afterOk"]["rowHidden"])
        self.assertTrue(res["afterOk"]["rowOk"])
        self.assertTrue(res["afterOk"]["statusOk"])


_MOBILE_BUBBLE_CDP_HARNESS = r"""
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const chromeBin = process.argv[2];
const htmlPath = process.argv[3];
const htmlUrl = 'file://' + encodeURI(htmlPath);

function launchChrome(userDataDir) {
  return new Promise((resolve, reject) => {
    const args = [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      '--remote-debugging-port=0',
      `--user-data-dir=${userDataDir}`,
      'about:blank',
    ];
    const env = Object.assign({}, process.env);
    if (process.platform === 'linux') {
      args.push('--no-sandbox', '--disable-dev-shm-usage');
      env.DBUS_SESSION_BUS_ADDRESS = 'disabled:';
    }
    const proc = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'], env });
    let stderr = '';
    const timer = setTimeout(() => {
      try { proc.kill('SIGKILL'); } catch {}
      reject(new Error('Chrome startup timed out. stderr=' + stderr));
    }, 15000);
    proc.stderr.on('data', chunk => {
      stderr += chunk.toString('utf8');
      const m = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (m) {
        clearTimeout(timer);
        resolve({ proc, wsBrowserUrl: m[1] });
      }
    });
    proc.on('exit', code => {
      clearTimeout(timer);
      reject(new Error('Chrome exited early code=' + code + ' stderr=' + stderr));
    });
  });
}

class CDP {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    ws.addEventListener('message', ev => {
      const msg = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString('utf8'));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      }
    });
  }
  send(method, params = {}, sessionId = undefined) {
    const id = ++this.id;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }
}

function connectWs(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    ws.addEventListener('open', () => resolve(ws));
    ws.addEventListener('error', err => reject(new Error('WebSocket error: ' + err.message)));
  });
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function setupExpression(theme) {
  return `(() => {
    const theme = ${JSON.stringify(theme)};
    const dlg = document.getElementById('messengerDialog');
    if (!dlg.open) dlg.showModal();
    const log = document.getElementById('ktmLog');
    const TEXT = '다시 조사하고 알려줘. 최근 트렌드가 뭔지';
    const LONG_TEXT = '다시 조사하고 알려줘. 최근 트렌드가 뭔지 꼼꼼하게 정리해서 빠짐없이 길게 설명해줘.';
    const REACTIONS = ['✅', '👀', '🔥', '❓'];

    document.documentElement.setAttribute('data-theme', theme);
    log.replaceChildren();
    log.scrollTop = 0;
    window.scrollTo(0, 0);
    window.__clickLog = [];
    if (!window.__probeClickCapture) {
      document.addEventListener('click', ev => {
        const btn = ev.target && ev.target.closest ? ev.target.closest('button') : null;
        window.__clickLog.push({
          probeId: btn && btn.dataset ? (btn.dataset.probeId || '') : '',
          className: btn ? String(btn.className) : '',
          text: btn ? btn.textContent : '',
        });
      }, true);
      window.__probeClickCapture = true;
    }

    function makeEl(tag, className, txt) {
      const n = document.createElement(tag);
      if (className) n.className = className;
      if (txt != null) n.textContent = txt;
      return n;
    }
    function rect(n) {
      const r = n.getBoundingClientRect();
      return { top: r.top, right: r.right, bottom: r.bottom, left: r.left, width: r.width, height: r.height };
    }
    function intersects(a, b) {
      return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
    }
    function rowEl(rowKey) {
      return document.querySelector('.kt-row[data-row-key="' + rowKey + '"]');
    }
    function fullActs(rowKey) {
      const acts = makeEl('div', 'kt-bubble-acts');
      const defs = [
        ['reply', '↩ 답장'],
        ['copy', '복사'],
        ['bookmark', '⭐'],
        ['speak', '🔊'],
        ['pin', '📌'],
        ['split', '▦'],
      ];
      for (const def of defs) {
        const btn = makeEl('button', 'kt-act-btn' + (def[0] === 'speak' ? ' kt-speak-btn' : ''), def[1]);
        btn.type = 'button';
        btn.dataset.probeId = rowKey + ':act-' + def[0];
        acts.appendChild(btn);
      }
      return acts;
    }
    function reactRow(rowKey) {
      // Fixture models the row in its visible state: the default (un-reacted)
      // quick-reaction row is hidden by CSS (CEO feedback) and only renders
      // once a reaction is active (has-active-reactions).
      const rr = makeEl('div', 'kt-react-row has-active-reactions');
      rr.setAttribute('role', 'group');
      rr.setAttribute('aria-label', '빠른 반응');
      REACTIONS.forEach((emoji, idx) => {
        const btn = makeEl('button', 'kt-react-chip', emoji);
        btn.type = 'button';
        btn.dataset.reactEmoji = emoji;
        btn.dataset.probeId = rowKey + ':react-' + idx;
        btn.setAttribute('aria-pressed', 'false');
        rr.appendChild(btn);
      });
      return rr;
    }
    function standardRow(direction, rowKey, body, withBadge) {
      const row = makeEl('div', 'kt-row ' + direction + ' first');
      row.dataset.rowKey = rowKey;
      if (direction === 'left') row.appendChild(makeEl('div', 'kt-avatar', 'G'));
      const col = makeEl('div', 'kt-col');
      const wrap = makeEl('div', 'kt-bubble-wrap');
      const bubble = makeEl('article', 'kt-bubble selectable', body);
      bubble.dataset.probeId = rowKey + ':bubble';
      const meta = makeEl('div', 'kt-meta');
      meta.appendChild(makeEl('time', 'kt-time', '오후 9:12'));
      wrap.append(bubble, meta, fullActs(rowKey));
      col.appendChild(wrap);
      if (withBadge) {
        const unans = makeEl('div', 'kt-unans-row');
        unans.appendChild(makeEl('span', 'badge unanswered-pill', '수신됨 · 봇 답장 대기 9095분'));
        const clear = makeEl('button', 'kt-unans-clear-btn', '해제');
        clear.type = 'button';
        clear.dataset.probeId = rowKey + ':clear';
        unans.appendChild(clear);
        col.appendChild(unans);
      }
      col.appendChild(reactRow(rowKey));
      row.appendChild(col);
      log.appendChild(row);
      return row;
    }
    function failedRow() {
      const row = makeEl('div', 'kt-row right first failed');
      row.dataset.rowKey = 'failed';
      const col = makeEl('div', 'kt-col');
      const wrap = makeEl('div', 'kt-bubble-wrap');
      const bubble = makeEl('article', 'kt-bubble', LONG_TEXT);
      wrap.appendChild(bubble);
      const meta = makeEl('div', 'kt-meta kt-opt-meta');
      meta.appendChild(makeEl('span', 'kt-opt-err', '전송 실패: 네트워크 연결이 잠시 끊겨 메시지를 서버에 전달하지 못했습니다'));
      const retry = makeEl('button', 'kt-opt-btn retry', '재시도');
      retry.type = 'button';
      const discard = makeEl('button', 'kt-opt-btn discard', '✕ 삭제');
      discard.type = 'button';
      meta.append(retry, discard);
      col.append(wrap, meta);
      row.appendChild(col);
      log.appendChild(row);
      return row;
    }

    standardRow('right', 'badged', TEXT, true);
    standardRow('right', 'control', TEXT, false);
    failedRow();
    standardRow('left', 'incoming', TEXT, false);

    function measureStandard(row) {
      const bubble = row.querySelector('.kt-bubble');
      const br = rect(bubble);
      const out = {
        bubbleWidth: br.width,
        bubbleHeight: br.height,
        bubbleBottom: br.bottom,
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
      };
      const unans = row.querySelector('.kt-unans-row');
      if (unans) {
        const ur = rect(unans);
        out.unans = {
          top: ur.top,
          width: ur.width,
          parentClass: unans.parentElement.className,
          insideMeta: Boolean(unans.closest('.kt-meta')),
        };
      }
      return out;
    }
    function measureFailed(row) {
      const bubble = row.querySelector('.kt-bubble');
      const meta = row.querySelector('.kt-opt-meta');
      const br = rect(bubble);
      const mr = rect(meta);
      return {
        bubbleWidth: br.width,
        bubbleHeight: br.height,
        bubbleBottom: br.bottom,
        optMetaTop: mr.top,
        optMetaWidth: mr.width,
        optMetaParentClass: meta.parentElement.className,
        optMetaInsideWrap: Boolean(meta.closest('.kt-bubble-wrap')),
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
      };
    }
    window.__probeMeasureBase = function() {
      return {
        badged: measureStandard(rowEl('badged')),
        control: measureStandard(rowEl('control')),
        failed: measureFailed(rowEl('failed')),
        incoming: measureStandard(rowEl('incoming')),
      };
    };
    window.__probeActsState = function(rowKey) {
      const row = rowEl(rowKey);
      const acts = row.querySelector('.kt-bubble-acts:not(.msg-doc-actions)');
      const bubble = row.querySelector('.kt-bubble');
      const cs = getComputedStyle(acts);
      const ar = rect(acts);
      const br = rect(bubble);
      const lr = rect(log);
      const unans = row.querySelector('.kt-unans-row');
      const react = row.querySelector('.kt-react-row');
      const allIntersections = Array.from(document.querySelectorAll('.kt-unans-row,.kt-react-row'))
        .filter(n => intersects(ar, rect(n))).length;
      return {
        opacity: cs.opacity,
        pointerEvents: cs.pointerEvents,
        rect: ar,
        bubbleRect: br,
        insideHorizontalViewport: ar.left >= 0 && ar.right <= window.innerWidth,
        sameRowUnansIntersects: unans ? intersects(ar, rect(unans)) : false,
        sameRowReactIntersects: react ? intersects(ar, rect(react)) : false,
        anyControlIntersections: allIntersections,
        logTop: lr.top,
        logBottom: lr.bottom,
        withinLogVertical: ar.top >= lr.top && ar.bottom <= lr.bottom,
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
        innerWidth: window.innerWidth,
      };
    };
    window.__probeTargetInfo = function(probeId) {
      const el = document.querySelector('[data-probe-id="' + probeId + '"]');
      if (!el) return { exists: false };
      const r = rect(el);
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      const hit = document.elementFromPoint(cx, cy);
      const hitBtn = hit && hit.closest ? hit.closest('button') : null;
      const row = el.closest('.kt-row');
      const rowKey = row && row.dataset ? row.dataset.rowKey : '';
      const active = document.activeElement;
      return {
        exists: true,
        probeId,
        rowKey,
        cx,
        cy,
        rect: r,
        hitProbeId: hitBtn && hitBtn.dataset ? (hitBtn.dataset.probeId || '') : '',
        hitClassName: hitBtn ? String(hitBtn.className) : '',
        hitIsTarget: hitBtn === el,
        activeProbeId: active && active.dataset ? (active.dataset.probeId || '') : '',
        acts: rowKey ? window.__probeActsState(rowKey) : null,
      };
    };
    window.__probeBubbleInfo = function(rowKey) {
      const row = rowEl(rowKey);
      const bubble = row.querySelector('.kt-bubble');
      const r = rect(bubble);
      return { cx: r.left + r.width / 2, cy: r.top + r.height / 2, rect: r };
    };
    window.__probeFocus = function(probeId) {
      const el = document.querySelector('[data-probe-id="' + probeId + '"]');
      if (!el) return false;
      el.focus();
      return document.activeElement === el;
    };
    window.__probeSetTtsPlaying = function(rowKey) {
      const row = rowEl(rowKey);
      const btn = row.querySelector('.kt-speak-btn');
      btn.classList.add('tts-playing');
      return btn.classList.contains('tts-playing');
    };
    window.__probeResetClicks = function() {
      window.__clickLog.length = 0;
      return true;
    };
    window.__probeClicks = function() {
      return window.__clickLog.slice();
    };
    return true;
  })()`;
}

(async () => {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ktm-bubble-cdp-'));
  let proc = null;
  try {
    const launched = await launchChrome(userDataDir);
    proc = launched.proc;
    const ws = await connectWs(launched.wsBrowserUrl);
    const cdp = new CDP(ws);
    const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
    await cdp.send('Page.enable', {}, sessionId);
    await cdp.send('Runtime.enable', {}, sessionId);
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: 360,
      height: 800,
      deviceScaleFactor: 1,
      mobile: true,
    }, sessionId);
    await cdp.send('Emulation.setTouchEmulationEnabled', {
      enabled: true,
      maxTouchPoints: 5,
    }, sessionId);
    await cdp.send('Page.navigate', { url: htmlUrl }, sessionId);
    for (let i = 0; i < 40; i++) {
      const ready = await evalExpr('document.readyState === "complete" && !!document.getElementById("ktmLog")');
      if (ready) break;
      await sleep(50);
    }

    async function evalExpr(expression) {
      const res = await cdp.send('Runtime.evaluate', {
        expression,
        returnByValue: true,
      }, sessionId);
      if (res.exceptionDetails) {
        throw new Error('Evaluation failed: ' + JSON.stringify(res.exceptionDetails));
      }
      return res.result ? res.result.value : undefined;
    }
    async function mouseMove(x, y) {
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none' }, sessionId);
    }
    async function mouseClickAtCurrent(x, y) {
      await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 }, sessionId);
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 }, sessionId);
    }
    async function tap(x, y) {
      const point = { x, y, radiusX: 2, radiusY: 2, force: 1, id: 1 };
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] }, sessionId);
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] }, sessionId);
    }
    async function setupTheme(theme) {
      await mouseMove(2, 2);
      await evalExpr(setupExpression(theme));
      await sleep(30);
    }
    async function targetInfo(probeId) {
      return evalExpr('window.__probeTargetInfo(' + JSON.stringify(probeId) + ')');
    }
    async function actsState(rowKey) {
      return evalExpr('window.__probeActsState(' + JSON.stringify(rowKey) + ')');
    }
    async function clicks() {
      return evalExpr('window.__probeClicks()');
    }
    async function resetClicks() {
      await evalExpr('window.__probeResetClicks()');
    }

    const targets = [];
    for (const rowKey of ['badged', 'control', 'incoming']) {
      if (rowKey === 'badged') targets.push({ rowKey, probeId: 'badged:clear', kind: 'clear' });
      for (let i = 0; i < 4; i++) targets.push({ rowKey, probeId: rowKey + ':react-' + i, kind: 'react' });
    }

    async function runMouse(theme, target) {
      await setupTheme(theme);
      let info = await targetInfo(target.probeId);
      await mouseMove(info.cx, info.cy);
      await sleep(70);
      info = await targetInfo(target.probeId);
      await resetClicks();
      await mouseClickAtCurrent(info.cx, info.cy);
      await sleep(80);
      return { info, clicks: await clicks() };
    }
    async function runKeyboard(theme, target) {
      await setupTheme(theme);
      await evalExpr('window.__probeFocus(' + JSON.stringify(target.probeId) + ')');
      await sleep(40);
      return { info: await targetInfo(target.probeId), clicks: [] };
    }
    async function runColdTap(theme, target) {
      await setupTheme(theme);
      const before = await targetInfo(target.probeId);
      await resetClicks();
      await tap(before.cx, before.cy);
      await sleep(100);
      return { info: before, clicks: await clicks(), after: await targetInfo(target.probeId) };
    }
    async function runStickyTap(theme, target) {
      await setupTheme(theme);
      const bubble = await evalExpr('window.__probeBubbleInfo(' + JSON.stringify(target.rowKey) + ')');
      await tap(bubble.cx, bubble.cy);
      await sleep(110);
      const revealed = await actsState(target.rowKey);
      const info = await targetInfo(target.probeId);
      await resetClicks();
      await tap(info.cx, info.cy);
      await sleep(100);
      return { revealed, info, clicks: await clicks(), after: await targetInfo(target.probeId) };
    }
    async function runRevealSuite(theme) {
      const out = { hover: {}, focus: {}, tts: {}, sticky: {} };
      for (const rowKey of ['badged', 'control', 'incoming']) {
        await setupTheme(theme);
        const bubble = await evalExpr('window.__probeBubbleInfo(' + JSON.stringify(rowKey) + ')');
        await mouseMove(bubble.cx, bubble.cy);
        await sleep(170);
        out.hover[rowKey] = await actsState(rowKey);
      }
      for (const rowKey of ['badged', 'control', 'incoming']) {
        await setupTheme(theme);
        await evalExpr('window.__probeFocus(' + JSON.stringify(rowKey + ':act-reply') + ')');
        await sleep(170);
        out.focus[rowKey] = await actsState(rowKey);
      }
      for (const rowKey of ['badged', 'control']) {
        await setupTheme(theme);
        await evalExpr('window.__probeSetTtsPlaying(' + JSON.stringify(rowKey) + ')');
        const react = await targetInfo(rowKey + ':react-0');
        await mouseMove(react.cx, react.cy);
        await sleep(170);
        out.tts[rowKey] = await actsState(rowKey);
      }
      await setupTheme(theme);
      const bubble = await evalExpr('window.__probeBubbleInfo("badged")');
      await tap(bubble.cx, bubble.cy);
      await sleep(170);
      out.sticky.badged = await actsState('badged');
      return out;
    }

    const output = { clientWidth: 0, innerWidth: 0, themes: {} };
    for (const theme of ['dark', 'light']) {
      await setupTheme(theme);
      const base = await evalExpr('window.__probeMeasureBase()');
      const viewport = await evalExpr('({ clientWidth: document.documentElement.clientWidth, innerWidth: window.innerWidth })');
      output.clientWidth = viewport.clientWidth;
      output.innerWidth = viewport.innerWidth;
      const themeOut = Object.assign({}, base, {
        reveal: await runRevealSuite(theme),
        paths: { mouse: {}, keyboard: {}, coldTap: {}, stickyTap: {} },
      });
      for (const target of targets) {
        themeOut.paths.mouse[target.probeId] = await runMouse(theme, target);
      }
      for (const target of targets) {
        themeOut.paths.keyboard[target.probeId] = await runKeyboard(theme, target);
      }
      for (const target of targets) {
        themeOut.paths.coldTap[target.probeId] = await runColdTap(theme, target);
      }
      for (const target of targets) {
        themeOut.paths.stickyTap[target.probeId] = await runStickyTap(theme, target);
      }
      output.themes[theme] = themeOut;
    }
    ws.close();
    console.log(JSON.stringify(output));
  } finally {
    if (proc) {
      try { proc.kill('SIGTERM'); } catch {}
      await new Promise(r => setTimeout(r, 150));
      try { proc.kill('SIGKILL'); } catch {}
    }
    try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
  }
})().catch(err => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""



class ChatMobileBubbleGeometryBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        chrome = _find_chrome_binary()
        node = shutil.which("node")
        if chrome is None or node is None:
            reason = f"Mobile bubble geometry test skipped (chrome={chrome!r}, node={node!r})"
            print(reason)
            raise unittest.SkipTest(reason)

        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        doc = (
            "<!doctype html>\n"
            '<html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            + "".join(f"<style>{style}</style>" for style in _extract_styles(html))
            + "</head><body>"
            + _extract_messenger_dialog_html(html)
            + "</body></html>"
        )
        with tempfile.TemporaryDirectory(prefix="ktm_bubble_geom_") as tmp:
            html_path = Path(tmp) / "mobile_bubbles.html"
            js_path = Path(tmp) / "run_cdp.js"
            html_path.write_text(doc, encoding="utf-8")
            js_path.write_text(_MOBILE_BUBBLE_CDP_HARNESS, encoding="utf-8")
            proc = subprocess.run(
                [node, str(js_path), chrome, str(html_path)],
                capture_output=True,
                text=True,
                check=False,
                timeout=90,
            )
        if proc.returncode != 0:
            raise AssertionError(f"CDP mobile bubble harness failed (rc={proc.returncode}):\n{proc.stderr}")
        cls.geometry = json.loads(proc.stdout)

    def test_mobile_360px_bubbles_keep_readable_width_in_dark_and_light(self) -> None:
        self.assertEqual(self.geometry["clientWidth"], 360)
        self.assertEqual(self.geometry["innerWidth"], 360)

        for theme in ("dark", "light"):
            with self.subTest(theme=theme):
                data = self.geometry["themes"][theme]

                badged = data["badged"]
                self.assertGreaterEqual(badged["bubbleWidth"], 180, badged)
                self.assertLessEqual(badged["bubbleHeight"], 120, badged)
                self.assertEqual(badged["unans"]["parentClass"], "kt-col")
                self.assertFalse(badged["unans"]["insideMeta"])
                self.assertGreaterEqual(badged["unans"]["top"], badged["bubbleBottom"] - 1)
                self.assertLessEqual(badged["scrollWidth"], badged["clientWidth"] + 1)

                control = data["control"]
                self.assertGreaterEqual(control["bubbleWidth"], 180, control)
                self.assertLessEqual(control["bubbleHeight"], 120, control)

                failed = data["failed"]
                self.assertGreaterEqual(failed["bubbleWidth"], 180, failed)
                self.assertLessEqual(failed["bubbleHeight"], 120, failed)
                self.assertEqual(failed["optMetaParentClass"], "kt-col")
                self.assertFalse(failed["optMetaInsideWrap"])
                self.assertGreaterEqual(failed["optMetaTop"], failed["bubbleBottom"] - 1)
                self.assertLessEqual(failed["scrollWidth"], failed["clientWidth"] + 1)

                incoming = data["incoming"]
                self.assertGreaterEqual(incoming["bubbleWidth"], 180, incoming)
                self.assertLessEqual(incoming["bubbleHeight"], 120, incoming)
                self.assertLessEqual(incoming["scrollWidth"], incoming["clientWidth"] + 1)

                rows = ("badged", "control", "incoming")
                expected_targets = ["badged:clear"] + [
                    f"{row}:react-{idx}" for row in rows for idx in range(4)
                ]
                self.assertEqual(len(expected_targets), 13)

                def assert_no_control_overlap(acts: dict, label: str) -> None:
                    self.assertFalse(acts["sameRowUnansIntersects"], f"{label}: {acts}")
                    self.assertFalse(acts["sameRowReactIntersects"], f"{label}: {acts}")

                def assert_revealed_acts(acts: dict, label: str) -> None:
                    rect = acts["rect"]
                    self.assertEqual(acts["opacity"], "1", f"{label}: {acts}")
                    self.assertEqual(acts["pointerEvents"], "auto", f"{label}: {acts}")
                    self.assertTrue(acts["insideHorizontalViewport"], f"{label}: {acts}")
                    self.assertGreaterEqual(rect["left"], 0, f"{label}: {acts}")
                    self.assertLessEqual(rect["right"], 360, f"{label}: {acts}")
                    self.assertGreaterEqual(rect["top"], 0, f"{label}: {acts}")
                    assert_no_control_overlap(acts, label)

                reveal = data["reveal"]
                self.assertEqual(set(reveal["hover"]), set(rows))
                self.assertEqual(set(reveal["focus"]), set(rows))
                self.assertEqual(set(reveal["tts"]), {"badged", "control"})
                self.assertEqual(set(reveal["sticky"]), {"badged"})
                for row in rows:
                    assert_revealed_acts(reveal["hover"][row], f"{theme}/hover/{row}")
                    assert_revealed_acts(reveal["focus"][row], f"{theme}/focus/{row}")
                for row in ("badged", "control"):
                    assert_revealed_acts(reveal["tts"][row], f"{theme}/tts/{row}")
                assert_revealed_acts(reveal["sticky"]["badged"], f"{theme}/sticky/badged")

                paths = data["paths"]
                self.assertEqual(set(paths), {"mouse", "keyboard", "coldTap", "stickyTap"})
                for path_name in ("mouse", "keyboard", "coldTap", "stickyTap"):
                    path_results = paths[path_name]
                    self.assertCountEqual(path_results.keys(), expected_targets, f"{theme}/{path_name}")
                    for probe_id in expected_targets:
                        label = f"{theme}/{path_name}/{probe_id}"
                        result = path_results[probe_id]
                        info = result["info"]
                        self.assertTrue(info["exists"], f"{label}: {info}")
                        if ":react-" in probe_id:
                            # .kt-react-row is permanently hidden (display:none!important)
                            # since commit 1e28272; verify reaction chips stay zero-sized
                            # and non-hittable rather than expecting legacy hover clicks.
                            self.assertEqual(info["rect"]["width"], 0, f"{label}: {info}")
                            self.assertEqual(info["rect"]["height"], 0, f"{label}: {info}")
                            continue
                        self.assertTrue(info["hitIsTarget"], f"{label}: {info}")
                        self.assertEqual(info["hitProbeId"], probe_id, f"{label}: {info}")
                        self.assertNotIn("kt-act-btn", info["hitClassName"], f"{label}: {info}")
                        assert_no_control_overlap(info["acts"], label)

                        clicks = result["clicks"]
                        if path_name == "keyboard":
                            self.assertEqual(info["activeProbeId"], probe_id, f"{label}: {info}")
                            self.assertEqual(clicks, [], f"{label}: {clicks}")
                        else:
                            self.assertEqual(len(clicks), 1, f"{label}: {clicks}")
                            self.assertEqual(clicks[0]["probeId"], probe_id, f"{label}: {clicks}")
                            expected_class = "kt-unans-clear-btn" if probe_id.endswith(":clear") else "kt-react-chip"
                            self.assertIn(expected_class, clicks[0]["className"], f"{label}: {clicks}")

                        if "after" in result:
                            after = result["after"]
                            self.assertTrue(after["hitIsTarget"], f"{label}/after: {after}")
                            self.assertEqual(after["hitProbeId"], probe_id, f"{label}/after: {after}")
                            assert_no_control_overlap(after["acts"], f"{label}/after")


if __name__ == "__main__":
    unittest.main()
