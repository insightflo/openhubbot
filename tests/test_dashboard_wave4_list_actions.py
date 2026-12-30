"""Wave 4B (#463) regression tests:
- #17: Direct sort & multi-select filter on List column headers + remove duplicate 40-bot horizontal chip strip
- #18: `담당 봇` multi-select filter with search box, active count badge, select-all & reset
- #20: Inline quick `챌린지 / 독촉` action directly on each list row with presets + custom message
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
HELPERS_A = DASH / "js" / "00-i18n-pure-helpers-a.js"
SHORTCUTS_JS = DASH / "js" / "25-command-palette-shortcuts.js"
BOARD_JS = DASH / "js" / "40-board-routing.js"
LIST_ACTIONS_JS = DASH / "js" / "41-board-list-actions.js"
ROUTE_OWNER_JS = DASH / "js" / "40-board-route-owner.js"
R3A_JS = DASH / "js" / "60-ux-r3-r10-a.js"
OVERVIEW_CSS = DASH / "styles" / "40-home-overview.css"
SHELL_HTML = DASH / "markup" / "00-shell-board-schedule.html"
TEMPLATE_HTML = DASH / "index.template.html"
DASHBOARD_HTML = ROOT / "dashboard.html"

FORBIDDEN_TOKENS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "state.peers")


def _extract_balanced_js(source: str, signature: str) -> str:
    start = source.index(signature)
    brace = source.index("{", start + len(signature))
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


class Wave4BStaticAndGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.helpers_a = HELPERS_A.read_text(encoding="utf-8")
        cls.shortcuts_js = SHORTCUTS_JS.read_text(encoding="utf-8")
        cls.board_js = BOARD_JS.read_text(encoding="utf-8")
        cls.actions_js = LIST_ACTIONS_JS.read_text(encoding="utf-8")
        cls.route_js = ROUTE_OWNER_JS.read_text(encoding="utf-8")
        cls.r3a_js = R3A_JS.read_text(encoding="utf-8")
        cls.css = OVERVIEW_CSS.read_text(encoding="utf-8")
        cls.shell = SHELL_HTML.read_text(encoding="utf-8")
        cls.template = TEMPLATE_HTML.read_text(encoding="utf-8")
        cls.html = DASHBOARD_HTML.read_text(encoding="utf-8")

    def test_module_wiring_line_caps_newlines_and_hygiene(self) -> None:
        self.assertIn("<!-- @include js/41-board-list-actions.js -->", self.template)
        self.assertIn(self.actions_js, self.html)
        for path in (HELPERS_A, SHORTCUTS_JS, BOARD_JS, LIST_ACTIONS_JS, ROUTE_OWNER_JS, R3A_JS, OVERVIEW_CSS, SHELL_HTML):
            raw = path.read_bytes()
            self.assertTrue(raw.endswith(b"\n"), f"{path.name} must end with trailing newline")
            self.assertLess(raw.count(b"\n"), 2500, f"{path.name} exceeds 2,500-line cap")
            text = raw.decode("utf-8")
            for bad in FORBIDDEN_TOKENS:
                with self.subTest(file=path.name, forbidden=bad):
                    self.assertNotIn(bad, text)
        self.assertNotIn("\u2014", self.actions_js, "41-board-list-actions.js must not add em dashes")
        w4_css = self.css[self.css.index("/* --- Wave 4B (#463)") :]
        self.assertNotIn("\u2014", w4_css, "Wave 4B CSS must not add em dashes")

    def test_css_gate_accent_contrast_and_permanent_hide_contracts(self) -> None:
        w4_css = self.css[self.css.index("/* --- Wave 4B (#463)") :]
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", w4_css):
            decl = m.group(1).strip()
            if decl == "none":
                continue
            self.assertNotRegex(decl, r"\b(width|height|left|right|top|bottom|margin|padding|all|background|color|border)\b")
            for ms in re.finditer(r"(\d+(?:\.\d+)?)ms", decl):
                self.assertLessEqual(float(ms.group(1)), 150.0)
        for bad in ("linear-gradient", "radial-gradient", "#245fc2", "#91b6ff"):
            self.assertNotIn(bad, w4_css)
        css_no_hover = re.sub(r"@media \(hover: hover\)\{[\s\S]*?\n\}", "", self.css)
        self.assertNotRegex(css_no_hover, r":hover")
        # Permanent hide contracts preserved in built dashboard.html
        for contract in (
            ".kt-react-row{display:none!important}",
            "#boardSavedViewsBar{display:none!important}",
            "#schedViewAgendaBtn{display:none!important}",
        ):
            self.assertIn(contract, self.html)
        # WCAG AA >= 4.5:1 contrast on Wave 4B light/dark controls & badges
        for label, fg, bg in (
            ("dark active badge", "#062825", "#2dd4bf"),
            ("light active badge", "#ffffff", "#0f766e"),
            ("light active filter chip", "#115e59", "#f0fdfa"),
            ("light challenge btn", "#0f172a", "#f8fafc"),
            ("light send btn", "#ffffff", "#0f766e"),
            ("dark challenge error", "#fecdd3", "#3b121c"),
            ("light challenge error", "#9f1239", "#fff1f2"),
        ):
            with self.subTest(pair=label):
                self.assertGreaterEqual(_contrast(_hex_rgb(fg), _hex_rgb(bg)), 4.5)

    def test_dom_accessibility_escape_and_sse_focus_guards(self) -> None:
        self.assertRegex(
            self.shell,
            r'<div id="boardColFilterPopover"[^>]*role="dialog"[^>]*aria-labelledby="boardColFilterTitle"',
        )
        self.assertRegex(
            self.shell,
            r'<div id="boardChallengePopover"[^>]*role="dialog"[^>]*aria-labelledby="boardChallengeTitle"',
        )
        for req_id in (
            "boardColFilterTitle",
            "boardColFilterCount",
            "boardColFilterCloseBtn",
            "boardColFilterSearch",
            "boardColFilterList",
            "boardColFilterSelectAllBtn",
            "boardColFilterClearBtn",
            "boardColFilterDoneBtn",
            "boardChallengeTitle",
            "boardChallengeTargets",
            "boardChallengeCloseBtn",
            "boardChallengePresets",
            "boardChallengeForm",
            "boardChallengeInput",
            "boardChallengeSendBtn",
            "boardChallengeStatus",
        ):
            self.assertIn(f'id="{req_id}"', self.shell)
        # Global Escape closes both popovers with focus restoration
        self.assertIn("closeBoardChallengePopover(true)", self.shortcuts_js)
        self.assertIn("closeBoardColFilterPopover(true)", self.shortcuts_js)
        # SSE active-control guard does not block live filter/challenge popover interaction
        self.assertIn("active.closest('.board-col-filter-pop, .board-challenge-pop')", self.board_js)
        # Pagination filter key & route reset stay synced with column filters
        self.assertIn("boardListColumnFiltersSig()", self.r3a_js)
        self.assertIn("applyBoardListColumnFilters(", self.r3a_js)
        self.assertIn("clearBoardListColumnFilters()", self.route_js)

    def test_build_parity_bun_and_node(self) -> None:
        for runner in ("bun", "node"):
            exe = shutil.which(runner)
            if exe is None:
                continue
            proc = subprocess.run(
                [exe, str(ROOT / "scripts" / "build_dashboard.mjs"), "--check"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"{runner} --check failed: {proc.stderr}")


@unittest.skipUnless(shutil.which("node"), "node is required")
class Wave4BBehaviorTests(unittest.TestCase):
    def _run_node(self, script: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "wave4b_test.js"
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
  this.nodeType = 1;
  this.tagName = String(tag).toUpperCase(); this.id = id; this.classList = new ClassList(this);
  this.attrs = {}; this.dataset = {}; this.style = {}; this.children = []; this.childNodes = this.children;
  this.parentNode = null; this.listeners = {}; this.hidden = false; this._text = ''; this.title = '';
  this.type = ''; this.value = ''; this.checked = false; this.disabled = false; this.isConnected = true;
  this.offsetHeight = 220;
 }
 get textContent() { return this.children.length ? this.children.map(c => c.textContent || '').join('') : this._text; }
 set textContent(v) { this._text = String(v == null ? '' : v); this.children.length = 0; }
 get className() { return [...this.classList.set].join(' '); }
 set className(v) { this.classList.set.clear(); this.classList.add(v); }
 setAttribute(k, v) { this.attrs[k] = String(v); }
 getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
 getBoundingClientRect() { return { left: 120, right: 240, top: 80, bottom: 108, width: 120, height: 28 }; }
 append(...nodes) {
  for (const n of nodes) {
   if (n == null) continue;
   const item = typeof n === 'object' ? n : { nodeType: 3, textContent: String(n), children: [] };
   item.parentNode = this;
   this.children.push(item);
  }
 }
 appendChild(n) { this.append(n); return n; }
 replaceChildren(...nodes) { for (const c of this.children) if (c) c.parentNode = null; this.children.length = 0; this.append(...nodes); }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 dispatch(type, ev = {}) {
  let stopped = false;
  const e = {
   type, target: this, currentTarget: this, defaultPrevented: false,
   preventDefault() { this.defaultPrevented = true; },
   stopPropagation() { stopped = true; },
   ...ev,
  };
  let cur = this;
  while (cur) {
   e.currentTarget = cur;
   for (const fn of (cur.listeners && cur.listeners[type]) ? cur.listeners[type].slice() : []) fn(e);
   if (stopped) break;
   cur = cur.parentNode;
  }
  return e;
 }
 click() { return this.dispatch('click'); }
 focus() { document.activeElement = this; }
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
   if (s.includes(' ')) {
    const segs = s.split(/\s+/);
    if (!this._matches(segs[segs.length - 1])) continue;
    let p = this.parentNode, ok = false;
    while (p) { if (p._matches && p._matches(segs[0])) { ok = true; break; } p = p.parentNode; }
    if (ok) return true;
    continue;
   }
   if (s.startsWith('#') && !s.includes('[') && this.id === s.slice(1)) return true;
   if (s.startsWith('.') && !s.includes('[') && this.classList.contains(s.slice(1))) return true;
   const m = /^(#([a-zA-Z0-9_-]+)|\.([a-zA-Z0-9_-]+)|([a-zA-Z0-9_-]+))?\[([a-zA-Z0-9_-]+)(?:=['"]?([^'"\]]+)['"]?)?\]$/.exec(s);
   if (m) {
    let ok = true;
    if (m[2]) ok = this.id === m[2];
    else if (m[3]) ok = this.classList.contains(m[3]);
    else if (m[4]) ok = this.tagName === m[4].toUpperCase();
    if (!ok) continue;
    const attr = m[5], val = m[6];
    let actual = attr === 'type' ? this.type : this.getAttribute(attr);
    if (actual == null && attr.startsWith('data-')) {
     const camel = attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
     if (camel in this.dataset) actual = String(this.dataset[camel]);
    }
    if (val === undefined ? actual != null : String(actual) === val) return true;
   }
   if (/^[a-zA-Z]+$/.test(s) && this.tagName === s.toUpperCase()) return true;
  }
  return false;
 }
 querySelectorAll(sel) { return this._walk().filter(n => n._matches(sel)); }
 querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
const nodesById = new Map();
const rootDoc = new El('div', 'root');
function reg(tag, id, parent = rootDoc) {
 const n = new El(tag, id);
 if (id) nodesById.set(id, n);
 parent.append(n);
 return n;
}
const document = {
 activeElement: null,
 listeners: {},
 createElement(tag) { return new El(tag); },
 createElementNS(_ns, tag) { return new El(tag); },
 createTextNode(txt) { return { nodeType: 3, textContent: String(txt == null ? '' : txt), children: [] }; },
 getElementById(id) { return nodesById.get(id) || null; },
 querySelectorAll(sel) { return rootDoc.querySelectorAll(sel); },
 querySelector(sel) { return rootDoc.querySelector(sel); },
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); },
};
const window = { innerWidth: 1280, innerHeight: 800 };
const localStorage = { _m: new Map(), getItem(k) { return this._m.has(k) ? this._m.get(k) : null; }, setItem(k, v) { this._m.set(k, String(v)); } };
function $(id) { return nodesById.get(id) || rootDoc.querySelector('#' + id) || null; }
function el(tag, cls, txt) { const n = document.createElement(tag); if (cls) n.className = cls; if (txt != null) n.textContent = String(txt); return n; }
function text(v) { return v == null ? '' : String(v); }
function t(ko, en) { return lang === 'en' ? en : ko; }
function createKubaiIcon(name) { const s = el('span', 'kub-ico'); s.dataset.ico = name; return s; }
function colorForEndpoint(id) { return '#2dd4bf'; }
function peerActivity() { return { state: 'idle' }; }
function relative(ts) { return String(ts || ''); }
function requestAnimationFrame(fn) { fn(); }
let lang = 'ko';
"""

    def _board_setup_script(self) -> str:
        helpers_a = HELPERS_A.read_text(encoding="utf-8")
        board_js = BOARD_JS.read_text(encoding="utf-8")
        actions_js = LIST_ACTIONS_JS.read_text(encoding="utf-8")
        extracted = "\n".join([
            "const BOARD_STATUS_ORDER = ['queued', 'in_progress', 'review', 'done'];",
            "const BOARD_STATUSES = [",
            " {id:'queued', icon:'⏳', kubIcon:'clock', ko:'대기', en:'Queued'},",
            " {id:'in_progress', icon:'⚡', kubIcon:'bolt', ko:'진행 중', en:'In Progress'},",
            " {id:'review', icon:'👀', kubIcon:'eye', ko:'확인 필요', en:'Needs review'},",
            " {id:'done', icon:'✅', kubIcon:'check', ko:'완료', en:'Done'},",
            "];",
            _extract_balanced_js(helpers_a, "function filterBoardTasks(tasks, opts = {})"),
            _extract_balanced_js(helpers_a, "function filterBoardTasksWithStatus(tasks, opts = {})"),
            _extract_balanced_js(helpers_a, "function boardTaskLinkedScheduleStartMs(task, linkedSchedules, nowMs)"),
            _extract_balanced_js(helpers_a, "function boardTaskDueMs(task)"),
            _extract_balanced_js(helpers_a, "function boardTaskFallbackMs(task)"),
            _extract_balanced_js(helpers_a, "function boardTaskChronoKey(task, linkedSchedules, nowMs)"),
            _extract_balanced_js(helpers_a, "function boardTaskChronoLabel(task, linkedSchedulesByTaskId, nowMs)"),
            _extract_balanced_js(helpers_a, "function sortBoardTasks(tasks, sortKey = 'updated', sortDir = 'desc', linkedSchedulesByTaskId = null, nowMs)"),
            _extract_balanced_js(board_js, "function resolveBoardListRowState(task, linkedById, nowMs)"),
            _extract_balanced_js(board_js, "function renderBoardListTable(visibleTasks, peerById, allTasksLength)"),
            _extract_balanced_js(board_js, "function handleBoardFilterChipClick(event)"),
            _extract_balanced_js(board_js, "function syncBoardFilterChips(filtersEl, allTasks)"),
            _extract_balanced_js(board_js, "function persistBoardListSort()"),
            _extract_balanced_js(board_js, "function resetBoardFilters()"),
        ])
        dom_nodes = r"""
const boardSpace = reg('section', 'boardSpace');
const boardFilters = reg('div', 'boardFilters', boardSpace);
const boardListTable = reg('table', 'boardListTable', boardSpace);
const colPop = reg('div', 'boardColFilterPopover', boardSpace); colPop.className = 'board-col-filter-pop'; colPop.hidden = true;
reg('strong', 'boardColFilterTitle', colPop);
reg('span', 'boardColFilterCount', colPop);
reg('button', 'boardColFilterCloseBtn', colPop);
const colSearchWrap = reg('div', 'boardColFilterSearchWrap', colPop); colSearchWrap.hidden = true;
reg('input', 'boardColFilterSearch', colSearchWrap);
reg('div', 'boardColFilterList', colPop);
const colSelectAll = reg('button', 'boardColFilterSelectAllBtn', colPop); colSelectAll.hidden = true;
reg('button', 'boardColFilterClearBtn', colPop);
reg('button', 'boardColFilterDoneBtn', colPop);

const chPop = reg('div', 'boardChallengePopover', boardSpace); chPop.className = 'board-challenge-pop'; chPop.hidden = true;
reg('strong', 'boardChallengeTitle', chPop);
reg('span', 'boardChallengeTargets', chPop);
reg('button', 'boardChallengeCloseBtn', chPop);
reg('div', 'boardChallengePresets', chPop);
const chForm = reg('form', 'boardChallengeForm', chPop);
reg('input', 'boardChallengeInput', chForm);
reg('button', 'boardChallengeSendBtn', chForm);
const chStatus = reg('p', 'boardChallengeStatus', chPop); chStatus.hidden = true;
"""
        return self._dom_prelude() + dom_nodes + extracted + "\n" + actions_js

    def test_column_sort_multi_filters_and_40_bot_strip_removal(self) -> None:
        scenario = r"""
let boardAssigneeFilter = '';
let boardSearchQuery = '';
let boardHighOnly = false;
let boardUnassignedOnly = false;
let boardHideDone = false;
let boardStatusFilter = '';
let boardListSort = { key: 'scheduled', dir: 'asc' };
const selectedTaskIds = { has: () => false, setSelected: () => {}, selectAll: () => {} };
const fortyBots = Array.from({ length: 40 }, (_, i) => ({
 id: 'bot-' + String(i + 1).padStart(2, '0'),
 alias: (i === 0 ? '원대표' : (i === 1 ? '오대표' : (i === 2 ? '인대표' : '봇' + (i + 1)))),
}));
const allTasks = [
 { id: 101, title: 'Bravo 급한 보고', status: 'in_progress', priority: 'urgent', assignees: ['bot-01'], due_at: '2027-03-04T09:00:00Z', updated_at: '2027-03-02T10:00:00Z' },
 { id: 102, title: 'Alpha 검토 요청', status: 'review', priority: 'high', assignees: ['bot-02'], due_at: '2027-03-03T09:00:00Z', updated_at: '2027-03-02T12:00:00Z' },
 { id: 103, title: 'Delta 일반 대기', status: 'queued', priority: 'normal', assignees: ['bot-03'], due_at: '2027-03-05T09:00:00Z', updated_at: '2027-03-02T08:00:00Z' },
 { id: 104, title: 'Charlie 완료 항목', status: 'done', priority: 'low', assignees: ['bot-01', 'bot-03'], due_at: '2027-03-01T09:00:00Z', updated_at: '2027-03-02T11:00:00Z' },
];
function boardTasks() { return allTasks; }
function botPeers() { return fortyBots; }
function assignableBotsWithHubBot() { return fortyBots; }
function peerLabel(b) { return b.alias || b.id; }
function displayName(id) { const b = fortyBots.find(x => x.id === id); return b ? b.alias : id; }
function boardAssigneeLabel(id) { return displayName(id); }
function renderBoardBulkBar() {}
function renderBoard() {
 syncBoardFilterChips($('boardFilters'), allTasks);
 const base = filterBoardTasksWithStatus(allTasks, {
  assigneeFilter: boardAssigneeFilter, highOnly: boardHighOnly, unassignedOnly: boardUnassignedOnly,
  hideDone: boardHideDone, statusFilter: boardStatusFilter, query: boardSearchQuery, resolveName: displayName,
 });
 const visible = applyBoardListColumnFilters(base);
 renderBoardListTable(visible, new Map(fortyBots.map(b => [b.id, b])), allTasks.length);
}
renderBoard();

// 1) Duplicate 40-bot horizontal strip removed; quick toggles high & hide_done preserved
const toolbarChips = $('boardFilters').querySelectorAll('.board-chip');
const perBotChipCount = toolbarChips.filter(c => Object.prototype.hasOwnProperty.call(c.dataset, 'assigneeId')).length;
const quickKeys = toolbarChips.map(c => c.dataset.quickFilter || c.dataset.colFilter);

// 1-click hide_done and high toggles work immediately
toolbarChips.find(c => c.dataset.quickFilter === 'hide_done').click();
const idsHideDone = $('boardListTable').querySelectorAll('.board-list-row').map(r => Number(r.dataset.taskId));
$('boardFilters').querySelectorAll('.board-chip').find(c => c.dataset.quickFilter === 'hide_done').click();
$('boardFilters').querySelectorAll('.board-chip').find(c => c.dataset.quickFilter === 'high').click();
const idsHighOnly = $('boardListTable').querySelectorAll('.board-list-row').map(r => Number(r.dataset.taskId));
$('boardFilters').querySelectorAll('.board-chip').find(c => c.dataset.quickFilter === 'high').click();

// 2) Sort all 5 columns and verify aria-sort + order
const clickSort = idx => $('boardListTable').querySelectorAll('.board-sort-btn')[idx].click();
const rowIds = () => $('boardListTable').querySelectorAll('.board-list-row').map(r => Number(r.dataset.taskId));
const ariaSorts = () => $('boardListTable').querySelectorAll('th').map(th => th.getAttribute('aria-sort'));

clickSort(0); // Title asc
const titleAsc = { ids: rowIds(), aria: ariaSorts()[1], text: $('boardListTable').querySelectorAll('.board-sort-btn')[0].textContent };
clickSort(0); // Title desc
const titleDesc = { ids: rowIds(), aria: ariaSorts()[1], text: $('boardListTable').querySelectorAll('.board-sort-btn')[0].textContent };
clickSort(2); // Priority desc (urgent > high > normal > low)
const prioDesc = { ids: rowIds(), aria: ariaSorts()[3] };
clickSort(4); // Updated desc
const updatedDesc = { ids: rowIds(), aria: ariaSorts()[6] };
clickSort(3); // Schedule asc
const schedAsc = { ids: rowIds(), aria: ariaSorts()[5] };

// 3) Status column header multi-select filter (review + queued)
$('boardListTable').querySelector('.board-col-filter-btn[data-col-filter="status"]').click();
const statusPopOpen = !$('boardColFilterPopover').hidden;
const statusCbs = $('boardColFilterList').querySelectorAll('input[type="checkbox"]');
statusCbs.find(c => c.value === 'review').dispatch('change');
statusCbs.find(c => c.value === 'queued').dispatch('change');
const statusMultiIds = rowIds();
const statusBadge = $('boardListTable').querySelector('.board-col-filter-btn[data-col-filter="status"] .board-col-filter-badge').textContent;
$('boardColFilterClearBtn').click();
const afterStatusClearCount = rowIds().length;
$('boardColFilterCloseBtn').click();

// 4) Priority column header multi-select filter (urgent + high)
$('boardListTable').querySelector('.board-col-filter-btn[data-col-filter="priority"]').click();
const prioCbs = $('boardColFilterList').querySelectorAll('input[type="checkbox"]');
prioCbs.find(c => c.value === 'urgent').dispatch('change');
prioCbs.find(c => c.value === 'high').dispatch('change');
const prioMultiIds = rowIds();
const prioBadge = $('boardListTable').querySelector('.board-col-filter-btn[data-col-filter="priority"] .board-col-filter-badge').textContent;
$('boardColFilterClearBtn').click();
$('boardColFilterCloseBtn').click();

// 5) #18 Multi-select Assignees filter with search, 2+ bots, select-all, Escape focus restore
const assigneesTrigger = $('boardListTable').querySelector('.board-col-filter-btn[data-col-filter="assignees"]');
assigneesTrigger.click();
$('boardColFilterSearch').value = '대표';
$('boardColFilterSearch').dispatch('input');
const searchMatchCount = $('boardColFilterList').querySelectorAll('input[type="checkbox"]').length;
// Select 2 bots simultaneously (bot-01 & bot-02)
$('boardColFilterList').querySelectorAll('input[type="checkbox"]').find(c => c.value === 'bot-01').dispatch('change');
$('boardColFilterList').querySelectorAll('input[type="checkbox"]').find(c => c.value === 'bot-02').dispatch('change');
const multiBotIds = rowIds();
const headerBotLabel = $('boardListTable').querySelector('.board-col-filter-btn[data-col-filter="assignees"] .bcf-trigger-lbl').textContent;
const toolbarBotLabel = $('boardToolbarAssigneeFilterBtn').textContent;
// Select all visible ('대표' -> 3 bots: bot-01, bot-02, bot-03)
$('boardColFilterSelectAllBtn').click();
const afterSelectAllCount = boardListColumnFilters.assignees.size;
// Escape closes popover and restores focus
$('boardColFilterPopover').dispatch('keydown', { key: 'Escape' });
const closedByEsc = $('boardColFilterPopover').hidden;
const focusRestored = Boolean(document.activeElement && document.activeElement.dataset && document.activeElement.dataset.colFilter === 'assignees');

console.log(JSON.stringify({
 perBotChipCount, quickKeys, idsHideDone, idsHighOnly,
 titleAsc, titleDesc, prioDesc, updatedDesc, schedAsc,
 statusPopOpen, statusMultiIds, statusBadge, afterStatusClearCount,
 prioMultiIds, prioBadge,
 searchMatchCount, multiBotIds, headerBotLabel, toolbarBotLabel, afterSelectAllCount,
 closedByEsc, focusRestored,
}));
"""
        res = self._run_node(self._board_setup_script() + "\n" + scenario)

        # #17 Duplicate 40-bot strip gone; quick toggles intact
        self.assertEqual(res["perBotChipCount"], 0)
        self.assertIn("high", res["quickKeys"])
        self.assertIn("hide_done", res["quickKeys"])
        self.assertIn("assignees", res["quickKeys"])
        self.assertEqual(sorted(res["idsHideDone"]), [101, 102, 103])
        self.assertEqual(sorted(res["idsHighOnly"]), [101, 102])

        # #17 Column header sort + aria-sort
        self.assertEqual(res["titleAsc"]["ids"], [102, 101, 104, 103])
        self.assertEqual(res["titleAsc"]["aria"], "ascending")
        self.assertIn("▲", res["titleAsc"]["text"])
        self.assertEqual(res["titleDesc"]["ids"], [103, 104, 101, 102])
        self.assertEqual(res["titleDesc"]["aria"], "descending")
        self.assertIn("▼", res["titleDesc"]["text"])
        self.assertEqual(res["prioDesc"]["ids"], [101, 102, 103, 104])
        self.assertEqual(res["prioDesc"]["aria"], "descending")
        self.assertEqual(res["updatedDesc"]["ids"], [102, 104, 101, 103])
        self.assertEqual(res["updatedDesc"]["aria"], "descending")
        self.assertEqual(res["schedAsc"]["ids"], [104, 102, 101, 103])
        self.assertEqual(res["schedAsc"]["aria"], "ascending")

        # #17 Status & Priority column multi-select filters
        self.assertTrue(res["statusPopOpen"])
        self.assertEqual(sorted(res["statusMultiIds"]), [102, 103])
        self.assertEqual(res["statusBadge"], "2")
        self.assertEqual(res["afterStatusClearCount"], 4)
        self.assertEqual(sorted(res["prioMultiIds"]), [101, 102])
        self.assertEqual(res["prioBadge"], "2")

        # #18 Multi-select Assignees filter
        self.assertEqual(res["searchMatchCount"], 3)
        self.assertEqual(sorted(res["multiBotIds"]), [101, 102, 104])
        self.assertEqual(res["headerBotLabel"], "담당 봇 (2)")
        self.assertIn("담당 봇 (2)", res["toolbarBotLabel"])
        self.assertEqual(res["afterSelectAllCount"], 3)
        self.assertTrue(res["closedByEsc"])
        self.assertTrue(res["focusRestored"])

    def test_inline_row_challenge_popover_presets_custom_error_and_escape(self) -> None:
        scenario = r"""
let boardAssigneeFilter = '';
let boardSearchQuery = '';
let boardHighOnly = false;
let boardUnassignedOnly = false;
let boardHideDone = false;
let boardStatusFilter = '';
let boardListSort = { key: 'scheduled', dir: 'asc' };
const selectedTaskIds = { has: () => false, setSelected: () => {}, selectAll: () => {} };
const apiCalls = [];
let shouldFail = false;
let inspectorOpens = 0;
let refreshCount = 0;
const toasts = [];
const bots = [
 { id: 'bot-a', alias: '알파봇' },
 { id: 'bot-b', alias: '베타봇' },
];
const allTasks = [
 { id: 201, title: '진행 중 할당 업무', status: 'in_progress', priority: 'high', assignees: ['bot-a', 'bot-b'], updated_at: '2027-03-02T10:00:00Z' },
 { id: 202, title: '완료된 업무', status: 'done', priority: 'normal', assignees: ['bot-a'], updated_at: '2027-03-02T09:00:00Z' },
 { id: 203, title: '미배정 업무', status: 'queued', priority: 'normal', assignees: [], updated_at: '2027-03-02T08:00:00Z' },
];
function boardTasks() { return allTasks; }
function botPeers() { return bots; }
function assignableBotsWithHubBot() { return bots; }
function peerLabel(b) { return b.alias || b.id; }
function displayName(id) { const b = bots.find(x => x.id === id); return b ? b.alias : id; }
function boardAssigneeLabel(id) { return displayName(id); }
function mePeer() { return { id: 'ceo-me' }; }
function openTaskInspector() { inspectorOpens += 1; }
function showToast(msg, kind) { toasts.push({ msg, kind }); }
function refresh() { refreshCount += 1; return Promise.resolve(); }
function renderBoardBulkBar() {}
async function api(url, opts) {
 apiCalls.push({ url, method: opts && opts.method, body: opts && opts.body ? JSON.parse(opts.body) : null });
 if (shouldFail) throw new Error('All assigned bots are paused');
 return { ok: true, sent: [999] };
}

renderBoardListTable(allTasks, new Map(bots.map(b => [b.id, b])), allTasks.length);

(async () => {
 const btns = $('boardListTable').querySelectorAll('.board-row-challenge-btn');
 const btnMeta = btns.map(b => ({
  taskId: b.dataset.taskId,
  ariaLabel: b.getAttribute('aria-label'),
  text: b.textContent,
 }));

 // Click Challenge button on task #201 -> opens popover, does NOT open task inspector
 btns[0].click();
 const opened = !$('boardChallengePopover').hidden;
 const targetsText = $('boardChallengeTargets').textContent;
 const presetTexts = $('boardChallengePresets').querySelectorAll('.bch-preset-btn').map(b => b.textContent);

 // Click 1-click preset ('진행 상황 공유해줘')
 $('boardChallengePresets').querySelectorAll('.bch-preset-btn')[0].click();
 await new Promise(r => setTimeout(r, 20));
 const afterPreset = {
  apiCall: apiCalls[0],
  statusText: $('boardChallengeStatus').textContent,
  statusOk: $('boardChallengeStatus').classList.contains('is-ok'),
  rowBtnText: btns[0].textContent,
  rowBtnSentClass: btns[0].classList.contains('is-sent'),
  inspectorOpens,
  refreshCount,
 };

 // Re-open for custom message submit
 closeBoardChallengePopover(false);
 btns[0].click();
 $('boardChallengeInput').value = '오늘 5시까지 초안 부탁합니다';
 $('boardChallengeForm').dispatch('submit');
 await new Promise(r => setTimeout(r, 20));
 const afterCustom = {
  apiCall: apiCalls[1],
  inputCleared: $('boardChallengeInput').value === '',
 };

 // Failure surfaces inline error without crashing
 closeBoardChallengePopover(false);
 shouldFail = true;
 btns[0].click();
 $('boardChallengeInput').value = '다시 확인 부탁';
 $('boardChallengeForm').dispatch('submit');
 await new Promise(r => setTimeout(r, 20));
 const afterError = {
  stillOpen: !$('boardChallengePopover').hidden,
  errorText: $('boardChallengeStatus').textContent,
  isError: $('boardChallengeStatus').classList.contains('is-error'),
 };

 // Escape closes popover and restores focus to row button
 $('boardChallengePopover').dispatch('keydown', { key: 'Escape' });
 const afterEsc = {
  hidden: $('boardChallengePopover').hidden,
  focusRestored: document.activeElement === btns[0],
 };

 console.log(JSON.stringify({ btnMeta, opened, targetsText, presetTexts, afterPreset, afterCustom, afterError, afterEsc }));
})();
"""
        res = self._run_node(self._board_setup_script() + "\n" + scenario)

        # Only non-done assigned task #201 gets the inline Challenge button
        self.assertEqual(len(res["btnMeta"]), 1)
        self.assertEqual(res["btnMeta"][0]["taskId"], "201")
        self.assertEqual(res["btnMeta"][0]["ariaLabel"], "담당 봇에게 바로 챌린지 보내기")
        self.assertEqual(res["btnMeta"][0]["text"], "챌린지")

        self.assertTrue(res["opened"])
        self.assertIn("알파봇", res["targetsText"])
        self.assertIn("베타봇", res["targetsText"])
        self.assertEqual(res["presetTexts"], ["진행 상황 공유해줘", "마감 확인 부탁", "막힌 부분 알려줘"])

        # Preset sends via real /api/tasks/201/followup endpoint & shows inline feedback without opening inspector
        self.assertEqual(res["afterPreset"]["apiCall"]["url"], "/api/tasks/201/followup")
        self.assertEqual(res["afterPreset"]["apiCall"]["method"], "POST")
        self.assertEqual(
            res["afterPreset"]["apiCall"]["body"],
            {"text": "진행 상황 공유해줘", "from_id": "ceo-me"},
        )
        self.assertEqual(res["afterPreset"]["statusText"], "전송됨")
        self.assertTrue(res["afterPreset"]["statusOk"])
        self.assertEqual(res["afterPreset"]["rowBtnText"], "전송됨 ✓")
        self.assertTrue(res["afterPreset"]["rowBtnSentClass"])
        self.assertEqual(res["afterPreset"]["inspectorOpens"], 0)
        self.assertGreaterEqual(res["afterPreset"]["refreshCount"], 1)

        # Custom message submit
        self.assertEqual(res["afterCustom"]["apiCall"]["url"], "/api/tasks/201/followup")
        self.assertEqual(res["afterCustom"]["apiCall"]["body"]["text"], "오늘 5시까지 초안 부탁합니다")
        self.assertTrue(res["afterCustom"]["inputCleared"])

        # Error shown inline
        self.assertTrue(res["afterError"]["stillOpen"])
        self.assertIn("paused", res["afterError"]["errorText"])
        self.assertTrue(res["afterError"]["isError"])

        # Escape closes & restores focus
        self.assertTrue(res["afterEsc"]["hidden"])
        self.assertTrue(res["afterEsc"]["focusRestored"])


if __name__ == "__main__":
    unittest.main()
