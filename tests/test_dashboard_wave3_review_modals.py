"""Wave 3 (#462) regression tests:
- Retire separate right-side Inbox drawer (header badge jumps to Overview Section 1)
- Dedicated Review / Decision modal (#7 & #8) separate from Task Edit CRUD form
- Unified `확인 필요` / `Needs review` terminology across Board, List, Overview & Schedule (#9)
- Compact searchable bot picker replacing 35+ inline chip wall (#10)
- Single-focus centered modals with dimmed backdrop for Task & Schedule detail (#11, #12, #19, #23)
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
DASH = ROOT / "web" / "dashboard"
OVERVIEW_JS = DASH / "js" / "07-home-overview.js"
REVIEW_MODAL_JS = DASH / "js" / "07b-review-decision-modal.js"
BOARD_JS = DASH / "js" / "40-board-routing.js"
SCHED_JS = DASH / "js" / "85-schedule-agenda-inspector.js"
CORE_JS = DASH / "js" / "30-messenger-core.js"
R3B_JS = DASH / "js" / "65-ux-r3-r10-b.js"
OVERVIEW_CSS = DASH / "styles" / "40-home-overview.css"
SHELL_HTML = DASH / "markup" / "00-shell-board-schedule.html"
DIALOGS_HTML = DASH / "markup" / "10-dialogs-core.html"
TEMPLATE_HTML = DASH / "index.template.html"
DASHBOARD_HTML = ROOT / "dashboard.html"

FORBIDDEN_TOKENS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "state.peers")


def _extract_balanced_js(source: str, signature: str) -> str:
    start = source.index(signature)
    brace = source.index("{", start)
    depth = 0
    in_str: str | None = None
    escaped = False
    for idx in range(brace, len(source)):
        ch = source[idx]
        if in_str is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise AssertionError(f"Unbalanced braces for {signature!r}")


def _hex_rgb(code: str) -> tuple[int, int, int]:
    h = code.strip().lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _contrast(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    def _lum(rgb: tuple[int, int, int]) -> float:
        def _c(v: int) -> float:
            s = v / 255.0
            return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

        return 0.2126 * _c(rgb[0]) + 0.7152 * _c(rgb[1]) + 0.0722 * _c(rgb[2])

    l1, l2 = _lum(fg), _lum(bg)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


class Wave3StaticAndGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.overview_js = OVERVIEW_JS.read_text(encoding="utf-8")
        cls.modal_js = REVIEW_MODAL_JS.read_text(encoding="utf-8")
        cls.board_js = BOARD_JS.read_text(encoding="utf-8")
        cls.sched_js = SCHED_JS.read_text(encoding="utf-8")
        cls.core_js = CORE_JS.read_text(encoding="utf-8")
        cls.r3b_js = R3B_JS.read_text(encoding="utf-8")
        cls.css = OVERVIEW_CSS.read_text(encoding="utf-8")
        cls.shell = SHELL_HTML.read_text(encoding="utf-8")
        cls.dialogs = DIALOGS_HTML.read_text(encoding="utf-8")
        cls.template = TEMPLATE_HTML.read_text(encoding="utf-8")
        cls.html = DASHBOARD_HTML.read_text(encoding="utf-8")

    def test_module_wiring_hygiene_and_line_caps(self) -> None:
        self.assertIn("<!-- @include js/07b-review-decision-modal.js -->", self.template)
        self.assertIn(self.modal_js, self.html)
        for path in (REVIEW_MODAL_JS, OVERVIEW_JS, BOARD_JS, SCHED_JS, OVERVIEW_CSS, SHELL_HTML, DIALOGS_HTML):
            raw = path.read_bytes()
            self.assertTrue(raw.endswith(b"\n"), f"{path.name} must end with trailing newline")
            self.assertLess(raw.count(b"\n"), 2500, f"{path.name} exceeds 2,500-line cap")
            text = raw.decode("utf-8")
            for bad in FORBIDDEN_TOKENS:
                with self.subTest(file=path.name, forbidden=bad):
                    self.assertNotIn(bad, text)
        self.assertNotIn("\u2014", self.modal_js, "07b-review-decision-modal.js must not add em dashes")
        w3_css = self.css[self.css.index("/* --- Wave 3 (#462)") :]
        self.assertNotIn("\u2014", w3_css, "Wave 3 CSS must not add em dashes")

    def test_css_gate_centered_modals_contrast_and_hide_contracts(self) -> None:
        w3_css = self.css[self.css.index("/* --- Wave 3 (#462)") :]
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", w3_css):
            decl = m.group(1).strip()
            if decl == "none":
                continue
            self.assertNotRegex(decl, r"\b(width|height|left|right|top|bottom|margin|padding|all|background|color|border)\b")
            for ms in re.finditer(r"(\d+(?:\.\d+)?)ms", decl):
                self.assertLessEqual(float(ms.group(1)), 150.0)
        for bad in ("linear-gradient", "radial-gradient", "#245fc2", "#91b6ff"):
            self.assertNotIn(bad, w3_css)
        css_no_hover = re.sub(r"@media \(hover: hover\)\{[\s\S]*?\n\}", "", self.css)
        self.assertNotRegex(css_no_hover, r":hover")
        # Permanent hide contracts preserved
        for contract in (
            ".kt-react-row{display:none!important}",
            "#boardSavedViewsBar{display:none!important}",
            "#schedViewAgendaBtn{display:none!important}",
        ):
            self.assertIn(contract, self.html)
        # Centered modal CSS rules for Task Inspector, Schedule Inspector & Review Modal
        self.assertIn("width:min(640px,92vw)", w3_css)
        self.assertIn("max-height:min(86dvh,86vh)", w3_css)
        self.assertIn("#taskInspectorDrawer.task-inspector-drawer{position:fixed;top:50%;left:50%", w3_css)
        self.assertIn("#scheduleInspectorDrawer.schedule-inspector-drawer{position:fixed;top:50%;left:50%", w3_css)
        self.assertIn(".centered-modal-backdrop{position:fixed;inset:0", w3_css)
        # WCAG AA >= 4.5:1 contrast check on key Wave 3 light/dark modal colors
        for label, fg, bg in (
            ("light primary btn", "#ffffff", "#0f766e"),
            ("light danger btn", "#9f1239", "#fff1f2"),
            ("dark danger btn", "#fecdd3", "#3b121c"),
            ("light picker selected", "#115e59", "#f0fdfa"),
            ("dark picker check", "#062825", "#2dd4bf"),
        ):
            with self.subTest(pair=label):
                self.assertGreaterEqual(_contrast(_hex_rgb(fg), _hex_rgb(bg)), 4.5)

    def test_dom_accessibility_contracts_for_centered_modals_and_header_redirect(self) -> None:
        # Dedicated Review / Decision modal markup
        self.assertRegex(
            self.dialogs,
            r'<dialog id="reviewDecisionModal"[^>]*role="dialog"[^>]*aria-modal="true"[^>]*aria-labelledby="rdmTitle"',
        )
        for req_id in (
            "rdmTypePill",
            "rdmTitle",
            "rdmCloseBtn",
            "rdmMetaRow",
            "rdmReasonHeading",
            "rdmReasonText",
            "rdmPrimaryActions",
            "rdmSecondaryActions",
            "rdmNoteInput",
        ):
            self.assertIn(f'id="{req_id}"', self.dialogs)
        # Task & Schedule modals carry dialog semantics + dimmed backdrops
        self.assertIn('id="taskInspectorBackdrop"', self.shell)
        self.assertIn('id="scheduleInspectorBackdrop"', self.shell)
        self.assertRegex(self.shell, r'<aside id="taskInspectorDrawer"[^>]*role="dialog"[^>]*aria-modal="true"')
        self.assertRegex(self.shell, r'<aside id="scheduleInspectorDrawer"[^>]*role="dialog"[^>]*aria-modal="true"')
        # Header badge points to Overview space rather than retired side inbox drawer
        self.assertRegex(self.shell, r'<button[^>]*id="simplePendingPill"[^>]*aria-controls="homeOverviewSpace"')

    def test_unified_review_terminology_across_modules(self) -> None:
        # Task review state unified to `확인 필요` / `Needs review`
        self.assertIn("ko:'확인 필요', en:'Needs review'", self.board_js)
        self.assertIn("review: ['확인 필요', 'Needs review']", self.board_js)
        self.assertIn("review: ['확인 필요', 'Needs review']", self.sched_js)
        self.assertIn("if (status === 'review') return t('확인 필요','Needs review');", self.core_js)
        self.assertIn("badge: tr('확인 필요', 'Needs review')", self.overview_js)
        self.assertNotIn("review: ['검토'", self.board_js)
        self.assertNotIn("review: ['검토'", self.sched_js)


@unittest.skipUnless(shutil.which("node"), "node is required")
class Wave3BehaviorTests(unittest.TestCase):
    def _run_node(self, script: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "wave3_test.js"
            p.write_text(script, encoding="utf-8")
            proc = subprocess.run(["node", str(p)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def _dom_prelude(self) -> str:
        return r"""
class ClassList {
 constructor(el) { this.el = el; this.set = new Set(); }
 add(...xs) { for (const x of xs) for (const part of String(x || '').split(/\s+/)) if (part) this.set.add(part); }
 remove(...xs) { for (const x of xs) this.set.delete(x); }
 toggle(x, f) { const on = f === undefined ? !this.set.has(x) : Boolean(f); if (on) this.set.add(x); else this.set.delete(x); return on; }
 contains(x) { return this.set.has(x); }
}
class El {
 constructor(tag, id = '') {
  this.tagName = String(tag).toUpperCase(); this.id = id; this.classList = new ClassList(this);
  this.attrs = {}; this.dataset = {}; this.style = {}; this.children = []; this.childNodes = this.children;
  this.parentNode = null; this.listeners = {}; this.hidden = false; this.textContent = ''; this.title = '';
  this.type = ''; this.value = ''; this.checked = false; this.disabled = false; this.open = false;
  this.isConnected = true; this.scrolled = false;
 }
 get className() { return [...this.classList.set].join(' '); }
 set className(v) { this.classList.set.clear(); this.classList.add(v); }
 setAttribute(k, v) { this.attrs[k] = String(v); }
 getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
 append(...nodes) {
  for (const n of nodes) {
   if (n == null) continue;
   const item = typeof n === 'object' ? n : { nodeType: 3, textContent: String(n), children: [] };
   item.parentNode = this;
   this.children.push(item);
  }
 }
 replaceChildren(...nodes) { this.children.length = 0; this.append(...nodes); }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 dispatch(type, ev = {}) {
  const e = { type, target: this, currentTarget: this, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, ...ev };
  for (const fn of this.listeners[type] || []) fn(e);
  return e;
 }
 click() { return this.dispatch('click'); }
 focus() { document.activeElement = this; }
 scrollIntoView() { this.scrolled = true; }
 showModal() { this.open = true; }
 close() { this.open = false; }
 contains(node) { let cur = node; while (cur) { if (cur === this) return true; cur = cur.parentNode; } return false; }
 closest(sel) { let cur = this; while (cur) { if (cur._matches && cur._matches(sel)) return cur; cur = cur.parentNode; } return null; }
 _walk(out = []) {
  for (const c of this.children) { if (c && c.tagName) { out.push(c); c._walk(out); } }
  return out;
 }
 _matches(sel) {
  for (const part of String(sel || '').split(',')) {
   const s = part.trim();
   if (!s) continue;
   if (s === '[hidden]' && this.hidden) return true;
   if (s.startsWith('#') && !s.includes(' ') && this.id === s.slice(1)) return true;
   if (s.startsWith('.') && !s.includes(' ') && !s.includes('[') && this.classList.contains(s.slice(1))) return true;
   const am = /^(?:([a-z0-9_-]+|\.[a-z0-9_-]+))?\[([a-zA-Z0-9_-]+)(?:=['"]?([^'"\]]+)['"]?)?\]$/.exec(s);
   if (am) {
    let ok = true;
    if (am[1]) {
     if (am[1].startsWith('.') && !this.classList.contains(am[1].slice(1))) ok = false;
     if (!am[1].startsWith('.') && this.tagName !== am[1].toUpperCase()) ok = false;
    }
    if (ok) {
     const attr = am[2], val = am[3];
     const camel = attr.replace(/^data-/, '').replace(/-([a-z])/g, (_, c) => c.toUpperCase());
     const actual = attr.startsWith('data-') && camel in this.dataset ? this.dataset[camel] : this.getAttribute(attr);
     if (val === undefined ? actual != null : String(actual) === val) return true;
    }
   }
   const combo = /^([a-z]+)\.([a-z0-9_-]+)\[([a-zA-Z0-9_-]+)=['"]?([^'"\]]+)['"]?\]$/.exec(s);
   if (combo && this.tagName === combo[1].toUpperCase() && this.classList.contains(combo[2]) && this.getAttribute(combo[3]) === combo[4]) return true;
   if (this.tagName === s.toUpperCase()) return true;
  }
  return false;
 }
 querySelectorAll(sel) {
  if (sel.includes(' ') && !sel.includes(',')) {
   const parts = sel.trim().split(/\s+/);
   const roots = this.querySelectorAll(parts[0]);
   const found = [];
   for (const r of roots) for (const sub of r.querySelectorAll(parts.slice(1).join(' '))) if (!found.includes(sub)) found.push(sub);
   return found;
  }
  return this._walk().filter(n => n._matches(sel));
 }
 querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
const els = {};
const reg = (id, tag = 'div', hidden = false) => { const e = new El(tag, id); e.hidden = hidden; els[id] = e; return e; };
const document = {
 readyState: 'interactive',
 documentElement: { lang: 'ko' },
 body: new El('body'),
 activeElement: null,
 createElement: tag => new El(tag),
 getElementById: id => els[id] || null,
 addEventListener() {},
 querySelectorAll: () => [],
};
const window = { innerWidth: 1280, innerHeight: 720 };
const location = { hash: '', pathname: '/' };
const requestAnimationFrame = fn => fn();
const setTimeout = fn => { fn(); return 1; };
const $ = id => els[id] || null;
function el(tag, cls = '', txt = '') {
 const n = document.createElement(tag);
 if (cls) n.className = cls;
 if (txt !== undefined && txt !== null && txt !== '') n.textContent = String(txt);
 return n;
}
const t = (ko, en) => (document.documentElement.lang === 'en' ? en : ko);
const text = v => (v == null ? '' : String(v));
"""

    def test_header_badge_redirects_to_overview_and_review_modal_separates_from_crud(self) -> None:
        scenario = r"""
for (const id of [
 'homeOverviewSpace', 'homeSurfaceSwitch', 'homeViewOverviewBtn', 'homeViewTopologyBtn',
 'ceoInboxDrawer', 'sharedStatesDrawer', 'messengerDialog', 'simplePendingPill',
 'reviewDecisionModal', 'rdmTypePill', 'rdmRefId', 'rdmTitle', 'rdmCloseBtn',
 'rdmMetaRow', 'rdmReasonHeading', 'rdmReasonText', 'rdmContextSection', 'rdmContextHeading',
 'rdmContextBody', 'rdmApprovalHost', 'rdmNoteWrap', 'rdmNoteLabel', 'rdmNoteInput',
 'rdmStatusMsg', 'rdmPrimaryActions', 'rdmSecondaryActions',
]) reg(id, id.includes('Modal') || id.includes('Dialog') ? 'dialog' : id.includes('Btn') || id.includes('Pill') ? 'button' : id.includes('Input') ? 'input' : 'div', id.includes('Drawer') || id === 'reviewDecisionModal');

const dlg = els.reviewDecisionModal;
for (const cid of ['rdmTypePill','rdmRefId','rdmTitle','rdmCloseBtn','rdmMetaRow','rdmReasonHeading','rdmReasonText','rdmContextSection','rdmContextHeading','rdmContextBody','rdmApprovalHost','rdmNoteWrap','rdmNoteLabel','rdmNoteInput','rdmStatusMsg','rdmPrimaryActions','rdmSecondaryActions']) {
 dlg.append(els[cid]);
}
initReviewDecisionModal();
const origQuery = els.homeOverviewSpace.querySelector.bind(els.homeOverviewSpace);
// Register dynamic #ovCardDecisions into els when created
const origCreate = document.createElement;
document.createElement = tag => {
 const node = origCreate(tag);
 Object.defineProperty(node, 'id', {
  configurable: true,
  get() { return this._id || ''; },
  set(v) { this._id = String(v || ''); if (this._id) els[this._id] = this; },
 });
 return node;
};

let boardOpen = true;
let scheduleOpen = false;
document.body.classList.add('board-mode');
function setBoardMode(v) { boardOpen = Boolean(v); document.body.classList.toggle('board-mode', boardOpen); }
function setScheduleMode(v) { scheduleOpen = Boolean(v); document.body.classList.toggle('schedule-mode', scheduleOpen); }
const apiCalls = [];
async function api(url, opts = {}) {
 apiCalls.push({ url, method: opts.method || 'GET', body: opts.body ? JSON.parse(opts.body) : null });
 return { ok: true };
}
let taskEditOpenedId = null;
function openTaskInspector(tid) { taskEditOpenedId = tid; }
let schedInspOpened = null;
function openScheduleInspector(sc) { schedInspOpened = sc; }
const toasts = [];
function showToast(msg) { toasts.push(msg); }
async function refresh() {}
async function loadSchedules() {}
function relative() { return '방금'; }
function displayName(id) { return id === 'bot-a' ? 'AlphaBot' : id; }
function mePeer() { return { id: 'ceo' }; }

const displayed = {
 ts: '2026-12-30T10:00:00Z',
 peers: [{ id: 'bot-a', alias: 'AlphaBot', online: true }],
 approvals: [{ id: 101, status: 'pending', title: 'Production release', requester_alias: 'AlphaBot', summary: 'All 42 checks passed. Ready to deploy?' }],
 tasks: [
  { id: 273, title: 'Quarterly report draft', status: 'review', assignees: ['bot-a'], latest_update: 'Completed Q4 numbers; awaiting CEO sign-off.', updates: [{ by: 'bot-a', text: 'First pass done' }, { by: 'bot-a', text: 'Completed Q4 numbers; awaiting CEO sign-off.' }], room_id: 'task:273' },
 ],
 recent_messages: [{ id: 999, from_id: 'bot-a', text: 'Unread reply should NOT appear in Section 1' }],
 schedules_summary: {
  items: [{ id: 55, title: 'Nightly sync', status: 'pending', bot_id: 'bot-a', scheduled_at: '2026-12-30T08:00:00Z', wakeup_skip_reason: 'max_attempts', why: 'Sync warehouse metrics' }],
 },
};
function boardTasks() { return displayed.tasks; }

// 1. Clicking top header badge exits board-mode straight to overview Section 1 (no side Inbox drawer!)
jumpToOverviewDecisions(els.simplePendingPill);
const afterJump = {
 inOverview: document.body.classList.contains('overview-mode'),
 inBoard: boardOpen,
 inboxDrawerHidden: els.ceoInboxDrawer.hidden,
 decisionsCardExists: Boolean(els.ovCardDecisions),
 decisionsScrolled: Boolean(els.ovCardDecisions && els.ovCardDecisions.scrolled),
};

// 2. Section 1 excludes unread replies and uses unified labels
const model = computeOverviewModel(displayed, { nowMs: Date.parse('2026-12-30T10:00:00Z'), en: false });
const modelEn = computeOverviewModel(displayed, { nowMs: Date.parse('2026-12-30T10:00:00Z'), en: true });

// 3. Click review task item -> opens dedicated Review / Decision modal, NOT generic Task Edit CRUD
const revItem = model.decisions.items.find(i => i.kind === 'review_task');
const fakeTrigger = new El('button');
handleOverviewItemAction(revItem, fakeTrigger);
const afterRevOpen = {
 modalOpen: dlg.open,
 modalHidden: dlg.hidden,
 taskEditOpenedId,
 badge: els.rdmTypePill.textContent,
 reasonHeading: els.rdmReasonHeading.textContent,
 reasonText: els.rdmReasonText.textContent,
 primaryLabels: els.rdmPrimaryActions.children.map(b => b.textContent),
 secondaryLabels: els.rdmSecondaryActions.children.map(b => b.textContent),
};

// Click '수정 · 재작업 요청' -> reveals 1-line note input first, then submits PATCH in_progress + followup
(async () => {
 const reworkBtn = els.rdmPrimaryActions.children.find(b => b.dataset.rdmAction === 'request_rework');
 reworkBtn.click();
 const noteShownAfterFirstClick = !els.rdmNoteWrap.hidden;
 els.rdmNoteInput.value = 'Add YoY comparison table';
 reworkBtn.click();
 await new Promise(r => globalThis.setTimeout(r, 10));

 // Reopen review task and click secondary '업무 편집' -> ONLY THEN opens Task Edit CRUD
 handleOverviewItemAction(revItem, fakeTrigger);
 const editTaskBtn = els.rdmSecondaryActions.children.find(b => b.dataset.rdmSecondary === 'edit_task');
 editTaskBtn.click();
 const afterExplicitEdit = { modalOpen: dlg.open, taskEditOpenedId };

 // Open approval item -> approve wired to /api/approvals/101/decide
 const apItem = model.decisions.items.find(i => i.kind === 'approval');
 handleOverviewItemAction(apItem, fakeTrigger);
 const apApproveBtn = els.rdmPrimaryActions.children.find(b => b.dataset.rdmAction === 'approve');
 apApproveBtn.click();
 await new Promise(r => globalThis.setTimeout(r, 10));

 // Open schedule item -> re-arm wired to /api/schedules/55
 const scItem = model.decisions.items.find(i => i.kind === 'schedule');
 handleOverviewItemAction(scItem, fakeTrigger);
 const scBadge = els.rdmTypePill.textContent;
 const scPrimaryLabels = els.rdmPrimaryActions.children.map(b => b.textContent);
 const scRearmBtn = els.rdmPrimaryActions.children.find(b => b.dataset.rdmAction === 'rearm');
 scRearmBtn.click();
 await new Promise(r => globalThis.setTimeout(r, 10));

 // Escape closes modal and restores focus to trigger
 handleOverviewItemAction(revItem, fakeTrigger);
 dlg.dispatch('keydown', { key: 'Escape' });
 const afterEscape = { modalOpen: dlg.open, focusRestored: document.activeElement === fakeTrigger };

 console.log(JSON.stringify({
  afterJump,
  decisionKinds: model.decisions.items.map(i => i.kind),
  revBadgeKo: model.decisions.items.find(i => i.kind === 'review_task').badge,
  revBadgeEn: modelEn.decisions.items.find(i => i.kind === 'review_task').badge,
  afterRevOpen,
  noteShownAfterFirstClick,
  afterExplicitEdit,
  scBadge,
  scPrimaryLabels,
  afterEscape,
  apiCalls,
 }));
})();
"""
        out = self._run_node("\n".join((self._dom_prelude(), OVERVIEW_JS.read_text(encoding="utf-8"), REVIEW_MODAL_JS.read_text(encoding="utf-8"), scenario)))
        self.assertEqual(
            out["afterJump"],
            {
                "inOverview": True,
                "inBoard": False,
                "inboxDrawerHidden": True,
                "decisionsCardExists": True,
                "decisionsScrolled": True,
            },
        )
        self.assertEqual(out["decisionKinds"], ["approval", "review_task", "schedule"])
        self.assertEqual(out["revBadgeKo"], "확인 필요")
        self.assertEqual(out["revBadgeEn"], "Needs review")
        self.assertTrue(out["afterRevOpen"]["modalOpen"])
        self.assertFalse(out["afterRevOpen"]["modalHidden"])
        self.assertIsNone(out["afterRevOpen"]["taskEditOpenedId"])
        self.assertEqual(out["afterRevOpen"]["badge"], "확인 필요")
        self.assertIn("왜 대표님 확인이 필요한가", out["afterRevOpen"]["reasonHeading"])
        self.assertIn("Completed Q4 numbers", out["afterRevOpen"]["reasonText"])
        self.assertEqual(out["afterRevOpen"]["primaryLabels"], ["확인 완료 (승인)", "수정 · 재작업 요청", "보류"])
        self.assertEqual(out["afterRevOpen"]["secondaryLabels"], ["업무 편집"])
        self.assertTrue(out["noteShownAfterFirstClick"])
        self.assertEqual(out["afterExplicitEdit"], {"modalOpen": False, "taskEditOpenedId": 273})
        self.assertEqual(out["scBadge"], "막힘")
        self.assertEqual(out["scPrimaryLabels"], ["다시 깨우기 / 진행", "완료", "보류"])
        self.assertEqual(out["afterEscape"], {"modalOpen": False, "focusRestored": True})
        # Verify real API actions fired cleanly
        urls = [(c["method"], c["url"]) for c in out["apiCalls"]]
        self.assertIn(("PATCH", "/api/tasks/273"), urls)
        self.assertIn(("POST", "/api/tasks/273/followup"), urls)
        self.assertIn(("POST", "/api/approvals/101/decide"), urls)
        self.assertIn(("PATCH", "/api/schedules/55"), urls)

    def test_item10_compact_searchable_bot_picker_and_centered_inspector_modals(self) -> None:
        board_src = BOARD_JS.read_text(encoding="utf-8")
        sched_src = SCHED_JS.read_text(encoding="utf-8")
        parts = [
            _extract_balanced_js(board_src, "function closeTaskInspector(restoreFocus = true)"),
            _extract_balanced_js(board_src, "function ensureInspectorDraft(serverAssignees)"),
            _extract_balanced_js(board_src, "function getTaskInspectorSelectedAssignees()"),
            _extract_balanced_js(board_src, "function renderTaskInspectorAssigneePicker(assigneesBox, tk, currentSet, botsList)"),
            _extract_balanced_js(board_src, "function openTaskInspector(taskId, triggerEl = null)"),
            _extract_balanced_js(sched_src, "function closeScheduleInspector(restoreFocus = true)"),
            _extract_balanced_js(sched_src, "function openScheduleInspector(item, triggerEl = null)"),
        ]
        scenario = r"""
let inspectorTaskId = null, ceoInboxPinnedTask = null, inspectorReturnFocus = null, inspectorEditDraft = null;
const bots40 = Array.from({ length: 40 }, (_, i) => ({ id: 'bot-' + i, alias: 'WorkerBot ' + i, role: i % 2 === 0 ? 'coder' : 'ops' }));
const assignableBotsWithHubBot = () => bots40;
const peerLabel = b => b.alias || b.id;
const isMuted = () => false;
const boardTasks = () => [{ id: 88, title: 'Ship Wave 3', status: 'review', assignees: ['bot-1', 'bot-2'] }];
const taskBox = reg('taskInspectorAssignees', 'div');
const taskDrawer = reg('taskInspectorDrawer', 'aside', true);
const taskBackdrop = reg('taskInspectorBackdrop', 'div', true);
const taskTitle = reg('taskInspectorTitle', 'input');
const schedDrawer = reg('scheduleInspectorDrawer', 'aside', true);
const schedBackdrop = reg('scheduleInspectorBackdrop', 'div', true);
const schedCloseBtn = reg('schedInspCloseBtn', 'button');
schedDrawer.append(schedCloseBtn);

const origCreate = document.createElement;
document.createElement = tag => {
 const node = origCreate(tag);
 Object.defineProperty(node, 'id', {
  configurable: true,
  get() { return this._id || ''; },
  set(v) { this._id = String(v || ''); if (this._id) els[this._id] = this; },
 });
 return node;
};

let renderTaskCalls = 0;
function renderTaskInspectorIfOpen() {
 renderTaskCalls += 1;
 renderTaskInspectorAssigneePicker(taskBox, boardTasks()[0], new Set(['bot-1', 'bot-2']));
}
const schedState = { inspectorOpen: false, selectedId: null, returnFocusEl: null, bots: bots40, timezone: 'Asia/Seoul' };
function getScheduleState() { return schedState; }
function renderScheduleInspectorContent() {}
function buildScheduleInspectorCallbacks() { return {}; }

// 1. Open centered Task modal -> backdrop shown + compact picker with ONLY 2 inline chips (NOT 40!)
const taskTrigger = new El('button');
openTaskInspector(88, taskTrigger);
const initialChips = taskBox.querySelectorAll('.ti-assignee-chip').length;
const pickerHiddenInitially = els.taskInspectorAssigneePicker.hidden;
const taskModalCenteredOpen = !taskDrawer.hidden && taskDrawer.classList.contains('open') && !taskBackdrop.hidden && taskBackdrop.classList.contains('is-open');

// 2. Open searchable picker, filter for 'bot-37', select it -> 3 total selected even while filtered!
els.taskInspectorAssigneeToggleBtn.click();
const pickerOpened = !els.taskInspectorAssigneePicker.hidden;
els.taskInspectorAssigneeSearch.value = 'bot-37';
els.taskInspectorAssigneeSearch.dispatch('input');
const visibleAfterFilter = els.taskInspectorAssigneePicker.querySelectorAll('.ti-assignee-option').filter(b => !b.hidden).map(b => b.dataset.botId);
const opt37 = els.taskInspectorAssigneePicker.querySelectorAll('.ti-assignee-option').find(b => b.dataset.botId === 'bot-37');
opt37.click();
const selectedAfterMultiAdd = getTaskInspectorSelectedAssignees();

// Escape closes picker only and restores focus to toggle button
els.taskInspectorAssigneePicker.dispatch('keydown', { key: 'Escape' });
const pickerClosedOnEsc = els.taskInspectorAssigneePicker.hidden && document.activeElement === els.taskInspectorAssigneeToggleBtn;

// Close Task modal -> backdrop hidden & focus restored to trigger
closeTaskInspector(true);
const taskClosedCleanly = taskDrawer.hidden && taskBackdrop.hidden && document.activeElement === taskTrigger;

// 3. Open & close centered Schedule modal with backdrop + focus restoration
const schedTrigger = new El('button');
openScheduleInspector({ id: 901, title: 'Daily standup' }, schedTrigger);
const schedOpenClean = !schedDrawer.hidden && schedDrawer.classList.contains('is-open') && !schedBackdrop.hidden && schedBackdrop.classList.contains('is-open');
closeScheduleInspector(true);
const schedClosedClean = schedDrawer.hidden && schedBackdrop.hidden && document.activeElement === schedTrigger;

console.log(JSON.stringify({
 initialChips,
 pickerHiddenInitially,
 taskModalCenteredOpen,
 pickerOpened,
 visibleAfterFilter,
 selectedAfterMultiAdd,
 pickerClosedOnEsc,
 taskClosedCleanly,
 schedOpenClean,
 schedClosedClean,
}));
"""
        out = self._run_node("\n".join((self._dom_prelude(), *parts, scenario)))
        self.assertEqual(out["initialChips"], 2)
        self.assertTrue(out["pickerHiddenInitially"])
        self.assertTrue(out["taskModalCenteredOpen"])
        self.assertTrue(out["pickerOpened"])
        self.assertEqual(out["visibleAfterFilter"], ["bot-37"])
        self.assertEqual(sorted(out["selectedAfterMultiAdd"]), ["bot-1", "bot-2", "bot-37"])
        self.assertTrue(out["pickerClosedOnEsc"])
        self.assertTrue(out["taskClosedCleanly"])
        self.assertTrue(out["schedOpenClean"])
        self.assertTrue(out["schedClosedClean"])


if __name__ == "__main__":
    unittest.main()
