"""Wave 2 (#461) regression tests: Compact Bot Rows (#14), Slim Kanban Cards (#22),
4-State Semantic Task List Stripes (#16), and Focused Empty-State + Grouped Global Search (#13).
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
TOPO_SSE = DASH / "js" / "15-topology-sse.js"
BOARD_JS = DASH / "js" / "40-board-routing.js"
R3_JS = DASH / "js" / "60-ux-r3-r10-a.js"
OVERVIEW_CSS = DASH / "styles" / "40-home-overview.css"
SHELL_HTML = DASH / "markup" / "00-shell-board-schedule.html"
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


class Wave2StaticAndGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sse_js = TOPO_SSE.read_text(encoding="utf-8")
        cls.board_js = BOARD_JS.read_text(encoding="utf-8")
        cls.r3_js = R3_JS.read_text(encoding="utf-8")
        cls.css = OVERVIEW_CSS.read_text(encoding="utf-8")
        cls.shell = SHELL_HTML.read_text(encoding="utf-8")
        cls.html = DASHBOARD_HTML.read_text(encoding="utf-8")

    def test_file_caps_newlines_and_zero_forbidden_patterns(self) -> None:
        for path in (HELPERS_A, TOPO_SSE, BOARD_JS, R3_JS, OVERVIEW_CSS, SHELL_HTML):
            raw = path.read_bytes()
            self.assertTrue(raw.endswith(b"\n"), f"{path.name} must end with trailing newline")
            self.assertLess(raw.count(b"\n"), 2500, f"{path.name} exceeds 2500-line cap")
            text = raw.decode("utf-8")
            for bad in FORBIDDEN_TOKENS:
                with self.subTest(file=path.name, forbidden=bad):
                    self.assertNotIn(bad, text)
        # Zero em dashes added in Wave 2 CSS block
        w2_css = self.css[self.css.index("/* --- Wave 2 (#461)") :]
        self.assertNotIn("\u2014", w2_css)

    def test_css_gate_compositor_motion_accent_and_permanent_hide_contracts(self) -> None:
        w2_css = self.css[self.css.index("/* --- Wave 2 (#461)") :]
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", w2_css):
            decl = m.group(1).strip()
            if decl == "none":
                continue
            self.assertNotRegex(decl, r"\b(width|height|left|right|top|bottom|margin|padding|all|background|color|border)\b")
            for ms in re.finditer(r"(\d+(?:\.\d+)?)ms", decl):
                self.assertLessEqual(float(ms.group(1)), 150.0)
        for bad in ("linear-gradient", "radial-gradient", "#245fc2", "#91b6ff"):
            self.assertNotIn(bad, w2_css)
        # Hover rules stay strictly inside @media (hover: hover)
        css_no_hover = re.sub(r"@media \(hover: hover\)\{[\s\S]*?\n\}", "", self.css)
        self.assertNotRegex(css_no_hover, r":hover")
        # Permanent hide contracts preserved in built dashboard.html
        for contract in (
            ".kt-react-row{display:none!important}",
            "#boardSavedViewsBar{display:none!important}",
            "#schedViewAgendaBtn{display:none!important}",
        ):
            self.assertIn(contract, self.html)

    def test_item14_compact_bot_rows_static_contracts(self) -> None:
        rp = _extract_balanced_js(self.sse_js, "function renderPeers()")
        self.assertIn("peer-card--compact", rp)
        self.assertIn("dedupePeerTags(", rp)
        self.assertIn("button.title = detailTip", rp)
        # Raw ID, verbose summary <p>, and raw cwd <small> removed from list rows
        self.assertNotIn("el('div','peer-id'", rp)
        self.assertNotIn("card.append(el('p','',summary))", rp)
        self.assertNotIn("card.append(el('small','',peer.cwd))", rp)
        # CTA keeps comfortable >= 40px tap height
        self.assertIn("#inspectorAddPeer.peer-add-cta{min-height:40px", self.css)
        self.assertIn("box-shadow:none", self.css)

    def test_item22_slim_kanban_cards_static_contracts(self) -> None:
        cc = _extract_balanced_js(self.board_js, "const createBoardCard = tk => {")
        self.assertIn("task-card--slim", cc)
        self.assertIn("task-card-top", cc)
        # Verbose 3-line preview and collapsible progress log removed from default card face
        self.assertNotIn("el('p','task-update'", cc)
        self.assertNotIn("el('details','task-log'", cc)
        # 2-line title clamp and keyboard focus-within reveal
        self.assertIn("-webkit-line-clamp:2", self.css)
        self.assertIn(".task-card.task-card--slim:focus-within .task-acts{opacity:1}", self.css)

    def test_item16_task_list_4_semantic_stripes_and_wcag_aa_contrast(self) -> None:
        self.assertIn('id="boardListLegend"', self.shell)
        # Subtle <= 3px inset bar (no thick border-left crescent)
        self.assertIn("width:3px;border-radius:999px;background:var(--list-stripe-color,transparent)", self.css)
        for state in ("urgent", "review", "active", "idle"):
            self.assertIn(f'[data-row-state="{state}"]', self.css)
        # Mathematical WCAG AA >= 4.5:1 contrast check for all 3 visible stripe colors in both themes
        dark_bg = _hex_rgb("#131c2b")
        light_bg = _hex_rgb("#ffffff")
        for label, dark_hex, light_hex in (
            ("urgent", "#fb7185", "#be123c"),
            ("review", "#fbbf24", "#b45309"),
            ("active", "#2dd4bf", "#0f766e"),
        ):
            with self.subTest(stripe=label):
                self.assertGreaterEqual(_contrast(_hex_rgb(dark_hex), dark_bg), 4.5)
                self.assertGreaterEqual(_contrast(_hex_rgb(light_hex), light_bg), 4.5)

    def test_item13_global_search_empty_and_grouped_static_contracts(self) -> None:
        self.assertIn("buildGroupedGlobalSearchPlan(", self.r3_js)
        self.assertIn("buildGlobalSearchEmptyItems(", self.r3_js)
        self.assertIn("buildGlobalSearchQuickShortcuts(", self.r3_js)
        self.assertIn("gs-empty-hint", self.r3_js)
        self.assertIn("gs-group-more", self.r3_js)
        self.assertIn("gs-hit-snippet--one-line", self.r3_js)
        self.assertIn("groups: { rooms: roomHits, messages: msgHits, tasks: taskHits, bots: botHits }", HELPERS_A.read_text(encoding="utf-8"))


@unittest.skipUnless(shutil.which("node"), "node is required")
class Wave2BehaviorTests(unittest.TestCase):
    def _run_node(self, script: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "wave2_test.js"
            p.write_text(script, encoding="utf-8")
            proc = subprocess.run(["node", str(p)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def _mini_dom_prelude(self) -> str:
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
  this.tagName = String(tag).toUpperCase(); this.id = id; this._cls = ''; this.classList = new ClassList(this);
  this.attrs = {}; this.dataset = {}; this.style = {}; this.children = []; this.childNodes = this.children;
  this.parentNode = null; this.listeners = {}; this.hidden = false; this.textContent = ''; this.title = '';
  this.type = ''; this.value = ''; this.checked = false; this.disabled = false; this.open = false;
 }
 get className() { return [...this.classList.set].join(' '); }
 set className(v) { this.classList.set.clear(); this.classList.add(v); }
 setAttribute(k, v) { this.attrs[k] = String(v); }
 getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
 removeAttribute(k) { delete this.attrs[k]; }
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
 click() { for (const fn of this.listeners.click || []) fn({ currentTarget: this, target: this, preventDefault() {}, stopPropagation() {} }); }
 focus() { document.activeElement = this; }
 select() {}
 scrollIntoView() {}
 showModal() { this.open = true; }
 close() { this.open = false; }
 _walk(out = []) {
  for (const c of this.children) {
   if (c && c.tagName) { out.push(c); c._walk(out); }
  }
  return out;
 }
 _matches(sel) {
  const s = sel.trim();
  if (s.startsWith('.') && !s.includes('[')) return this.classList.contains(s.slice(1));
  if (s.startsWith('#') && !s.includes('[')) return this.id === s.slice(1);
  const am = /^(?:([a-z0-9_-]+|\.[a-z0-9_-]+))?\[([a-zA-Z0-9_-]+)(?:=['"]?([^'"\]]+)['"]?)?\]$/.exec(s);
  if (am) {
   if (am[1]) {
    if (am[1].startsWith('.') && !this.classList.contains(am[1].slice(1))) return false;
    if (!am[1].startsWith('.') && this.tagName !== am[1].toUpperCase()) return false;
   }
   const attr = am[2], val = am[3];
   const camel = attr.replace(/^data-/, '').replace(/-([a-z])/g, (_, c) => c.toUpperCase());
   const actual = attr.startsWith('data-') && camel in this.dataset ? this.dataset[camel] : this.getAttribute(attr);
   return val === undefined ? actual != null : String(actual) === val;
  }
  return this.tagName === s.toUpperCase();
 }
 querySelectorAll(sel) { return this._walk().filter(n => n._matches(sel)); }
 querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
function textOf(node) {
 if (!node) return '';
 if (node.nodeType === 3) return node.textContent || '';
 if (!node.children || !node.children.length) return node.textContent || '';
 return node.children.map(textOf).join('');
}
const document = {
 activeElement: null,
 documentElement: { lang: 'ko' },
 createElement: tag => new El(tag),
 createTextNode: s => ({ nodeType: 3, textContent: String(s), children: [] }),
};
function el(tag, cls = '', txt = '') {
 const n = document.createElement(tag);
 if (cls) n.className = cls;
 if (txt !== undefined && txt !== null && txt !== '') n.textContent = String(txt);
 return n;
}
const t = (ko, en) => (document.documentElement.lang === 'en' ? en : ko);
const text = v => (v == null ? '' : String(v));
const num = v => Number(v) || 0;
"""

    def test_item14_bot_rows_dedupe_openbot_and_hide_raw_id_cwd_summary(self) -> None:
        sse_src = TOPO_SSE.read_text(encoding="utf-8")
        dedupe_fn = _extract_balanced_js(sse_src, "function dedupePeerTags(rawTags)")
        render_fn = _extract_balanced_js(sse_src, "function renderPeers()")
        scenario = r"""
const peerList = new El('div', 'peerList');
const listCount = new El('small', 'listCount');
const $ = id => ({ peerList, listCount }[id] || null);
const lang = 'ko';
let selected = '';
const peerReconnectInFlight = new Set();
const displayed = { ts: '2026-12-30T10:00:00Z' };
const mockPeers = [
 { id: 'openbot-host1-alpha', alias: 'Alpha', kind: 'openbot', host_id: 'host-1', role: 'openbot', online: true, summary: 'Very long verbose description that should not clutter list', cwd: 'C:\\Users\\ceo\\Projects\\secret-app', last_seen: '2026-12-30T09:58:00Z', undelivered_count: 0 },
 { id: 'openbot-host1-beta', alias: 'Beta', kind: 'openbot', host_id: 'host-1', role: 'OpenBot', online: true, update_available: true, summary: 'Needs update', cwd: '/Users/ceo/beta', last_seen: '2026-12-30T09:55:00Z', undelivered_count: 2 },
 { id: 'peer-degraded', alias: 'Gamma', kind: 'peer', role: 'worker', online: true, degraded: true, backend_error: 'HTTP 502 local API unreachable', last_seen: '2026-12-30T09:50:00Z' },
];
const peers = () => mockPeers;
const filtered = () => mockPeers;
const renderDeletedPeers = () => {};
const isAgent = p => p.kind === 'openbot';
const isHost = p => p.kind === 'host';
const isService = p => p.kind === 'service';
const online = p => !!p.online;
const peerDegraded = p => !!p.degraded;
const peerBackendError = p => p.backend_error || '';
const peerLabel = p => p.alias || p.id;
const relative = () => '2분 전';
const createBotAvatarEl = () => el('span', 'bot-av');
const createKubaiIcon = name => el('span', 'kub-ico ' + name);
const isMuted = () => false;
const isNotifyMuted = () => false;
const peerUnansweredBadge = () => null;
const peerUpdateAttention = p => !!p.update_available;
const peerUpdateBadgeLabel = () => '업데이트';
const peerVersionLabel = () => 'v1.0 -> v1.1';
const agentCount = () => 0;
function selectPeer(id) { selected = id; }
function openPeerUpdateDialog() {}
function triggerPeerReconnect() {}

renderPeers();
const cards = peerList.children;
const alphaBadges = cards[0].querySelectorAll('.badge').map(b => b.textContent);
const betaBadges = cards[1].querySelectorAll('.badge').map(b => b.textContent);
const betaHasUpdateBtn = Boolean(cards[1].querySelector('.peer-update-btn'));
const betaHasPendingAlso = betaBadges.some(x => x.includes('대기'));
const gammaDegraded = {
 hasPill: Boolean(cards[2].querySelector('.degraded-pill')),
 hasDetail: Boolean(cards[2].querySelector('.peer-degraded-detail')),
 hasReconnectBtns: cards[2].querySelectorAll('.peer-reconnect-btn').length,
};
console.log(JSON.stringify({
 cardCount: cards.length,
 alphaCompact: cards[0].classList.contains('peer-card--compact'),
 alphaPeerIdNodes: cards[0].querySelectorAll('.peer-id').length,
 alphaParagraphNodes: cards[0].querySelectorAll('p').length,
 alphaSmallNodes: cards[0].querySelectorAll('small').length,
 alphaBadges,
 alphaTime: cards[0].querySelector('.peer-time').textContent,
 alphaTitleTooltip: cards[0].querySelector('.select-peer').title,
 betaBadges,
 betaHasUpdateBtn,
 betaHasPendingAlso,
 gammaDegraded,
 dedupeCaseTest: dedupePeerTags([{ label: 'openbot' }, { label: 'OpenBot' }, { label: 'coder' }]).map(x => x.label),
}));
"""
        out = self._run_node("\n".join((self._mini_dom_prelude(), dedupe_fn, render_fn, scenario)))
        self.assertEqual(out["cardCount"], 3)
        self.assertTrue(out["alphaCompact"])
        self.assertEqual(out["alphaPeerIdNodes"], 0)
        self.assertEqual(out["alphaParagraphNodes"], 0)
        self.assertEqual(out["alphaSmallNodes"], 0)
        # Never renders 'openbot' twice, and drops redundant 'online' badge
        self.assertEqual(out["alphaBadges"], ["openbot"])
        self.assertEqual(out["alphaTime"], "2분 전")
        # Raw ID, verbose summary, and cwd moved to hover tooltip (and inspector on click)
        self.assertIn("openbot-host1-alpha", out["alphaTitleTooltip"])
        self.assertIn("C:\\Users\\ceo\\Projects\\secret-app", out["alphaTitleTooltip"])
        self.assertIn("Very long verbose description", out["alphaTitleTooltip"])
        # Beta deduplicates 'openbot' & 'OpenBot', and renders at most 1 actionable badge (update button takes priority)
        self.assertEqual(out["betaBadges"], ["openbot"])
        self.assertTrue(out["betaHasUpdateBtn"])
        self.assertFalse(out["betaHasPendingAlso"])
        # Degraded bot still keeps inline recovery controls
        self.assertEqual(out["gammaDegraded"], {"hasPill": True, "hasDetail": True, "hasReconnectBtns": 2})
        self.assertEqual(out["dedupeCaseTest"], ["openbot", "coder"])

    def test_item16_semantic_list_row_states_strictly_4_values(self) -> None:
        board_src = BOARD_JS.read_text(encoding="utf-8")
        resolve_fn = _extract_balanced_js(board_src, "function resolveBoardListRowState(task, linkedById, nowMs)")
        scenario = r"""
const now = Date.parse('2026-12-30T12:00:00Z');
const linked = new Map([
 [2, [{ id: 100, status: 'pending', scheduled_at: '2026-12-30T10:00:00Z' }]],
 [6, [{ id: 101, status: 'done', scheduled_at: '2026-12-30T10:00:00Z' }]],
]);
const cases = {
 overdueDueAt: resolveBoardListRowState({ id: 1, status: 'in_progress', priority: 'normal', due_at: '2026-12-30T09:00:00Z' }, linked, now),
 overdueLinkedSched: resolveBoardListRowState({ id: 2, status: 'queued', priority: 'normal' }, linked, now),
 highPriority: resolveBoardListRowState({ id: 3, status: 'queued', priority: 'high' }, linked, now),
 reviewStatus: resolveBoardListRowState({ id: 4, status: 'review', priority: 'normal' }, linked, now),
 inProgress: resolveBoardListRowState({ id: 5, status: 'in_progress', priority: 'normal' }, linked, now),
 queuedWithDoneSched: resolveBoardListRowState({ id: 6, status: 'queued', priority: 'normal' }, linked, now),
 doneEvenIfHighAndOverdue: resolveBoardListRowState({ id: 7, status: 'done', priority: 'high', due_at: '2026-12-30T09:00:00Z' }, linked, now),
};
console.log(JSON.stringify(cases));
"""
        out = self._run_node("\n".join((resolve_fn, scenario)))
        self.assertEqual(
            out,
            {
                "overdueDueAt": "urgent",
                "overdueLinkedSched": "urgent",
                "highPriority": "urgent",
                "reviewStatus": "review",
                "inProgress": "active",
                "queuedWithDoneSched": "idle",
                "doneEvenIfHighAndOverdue": "idle",
            },
        )
        self.assertTrue(set(out.values()) <= {"urgent", "review", "active", "idle"})

    def test_item22_slim_kanban_card_omits_body_and_log_and_caps_assignees(self) -> None:
        board_src = BOARD_JS.read_text(encoding="utf-8")
        cc_fn = _extract_balanced_js(board_src, "const createBoardCard = tk => {")
        scenario = r"""
const selectedTaskIds = { has: () => false, setSelected() {} };
let draggedTaskId = null, lastDragEndAt = 0, openFollowupTaskId = null;
const peerById = new Map([
 ['b1', { id: 'b1', alias: 'Alpha' }],
 ['b2', { id: 'b2', alias: 'Beta' }],
 ['b3', { id: 'b3', alias: 'Gamma' }],
 ['b4', { id: 'b4', alias: 'Delta' }],
]);
const peerActivity = () => ({ state: 'idle' });
const colorForEndpoint = () => '#2dd4bf';
const boardAssigneeLabel = id => (peerById.get(id) || {}).alias || id;
const relative = () => '5분 전';
const createKubaiIcon = name => el('span', 'kub-ico ' + name);
const createTaskScheduleChipButton = () => el('button', 'task-sched-chip', '오늘 14:00');
const parseMarkdownChecklist = () => ({ total: 3, done: 1 });
const openTaskInspector = () => {};
const renderBoardBulkBar = () => {};
const openTaskDialog = () => {};
const decorateBoardTaskTopic = () => {};
const card = createBoardCard({
 id: 42,
 title: 'Fix billing checkout latency before Q1 launch',
 status: 'in_progress',
 priority: 'high',
 assignees: ['b1', 'b2', 'b3', 'b4'],
 responded: ['b1'],
 description: 'Very long multi-line body preview that used to bloat the card.',
 latest_update: 'Latest update text that used to add 3 more lines to every card.',
 updates: [{ text: 'u1' }, { text: 'u2' }, { text: 'u3' }],
 updated_at: '2026-12-30T10:00:00Z',
});
console.log(JSON.stringify({
 isSlim: card.classList.contains('task-card--slim'),
 hasTopRow: Boolean(card.querySelector('.task-card-top')),
 hasBodyPreview: Boolean(card.querySelector('.task-update')),
 hasProgressLog: Boolean(card.querySelector('.task-log')),
 hasSchedChip: Boolean(card.querySelector('.task-sched-chip')),
 inlineAssigneeCount: card.querySelectorAll('.task-bot-pill--inline').length,
 overflowTags: card.querySelectorAll('.task-tag').map(n => textOf(n)),
 actGroupCount: card.querySelectorAll('.task-act-group').length,
}));
"""
        out = self._run_node("\n".join((self._mini_dom_prelude(), cc_fn, scenario)))
        self.assertTrue(out["isSlim"])
        self.assertTrue(out["hasTopRow"])
        self.assertFalse(out["hasBodyPreview"])
        self.assertFalse(out["hasProgressLog"])
        self.assertTrue(out["hasSchedChip"])
        self.assertEqual(out["inlineAssigneeCount"], 2)
        self.assertIn("+2", out["overflowTags"])
        self.assertEqual(out["actGroupCount"], 3)

    def test_item13_global_search_empty_state_and_grouped_query_results_with_keyboard(self) -> None:
        helpers_src = HELPERS_A.read_text(encoding="utf-8")
        r3_helpers = helpers_src[
            helpers_src.index("// --- R3 UX Pure Helpers ---") : helpers_src.index("// --- End R3 UX Pure Helpers ---")
        ]
        r3_src = R3_JS.read_text(encoding="utf-8")
        # Extract the global search controller slice from GS_GROUP_ORDER through globalSearchInput keydown
        gs_start = r3_src.index("const GS_GROUP_ORDER =")
        gs_end = r3_src.index("if ($('globalSearchDialog'))", gs_start)
        gs_slice = r3_src[gs_start:gs_end]

        setup_js = r"""
const gsDlg = new El('dialog', 'globalSearchDialog');
const gsInput = new El('input', 'globalSearchInput');
const gsList = new El('div', 'globalSearchList');
const gsTotal = new El('span', 'globalSearchTotal');
const gsFilters = new El('div', 'globalSearchFilters');
for (const k of ['all', 'rooms', 'messages', 'tasks', 'bots']) {
 const b = new El('button'); b.dataset.gsFilter = k;
 const l = el('span', 'gs-pill-lbl', k); const c = el('span', 'gs-pill-cnt', '0'); c.dataset.gsCount = k;
 b.append(l, c); gsFilters.append(b);
}
const $ = id => ({ globalSearchDialog: gsDlg, globalSearchInput: gsInput, globalSearchList: gsList, globalSearchTotal: gsTotal, globalSearchFilters: gsFilters }[id] || null);
const customRooms = [];
const roomHistoryCache = new Map();
const pinnedRoomsStore = { list: () => ['grp:pinned-ops'] };
const displayed = {
 rooms: Array.from({ length: 12 }, (_, i) => ({
  id: i === 0 ? 'grp:pinned-ops' : ('grp:deploy-' + i),
  name: i === 0 ? 'Pinned Deploy HQ' : ('Deploy Room ' + i),
  members: ['b1'],
 })),
 recent_messages: Array.from({ length: 10 }, (_, i) => ({
  id: 100 + i, from_id: 'b1', room_id: 'grp:pinned-ops', text: 'Deploy step ' + i + ' completed cleanly', sent_at: '2026-12-30T10:00:00Z',
 })),
};
const mockTasks = Array.from({ length: 8 }, (_, i) => ({
 id: i + 1, title: 'Deploy task ' + i, status: i < 2 ? 'in_progress' : 'queued', priority: i === 0 ? 'high' : 'normal', assignees: ['b1'], updated_at: '2026-12-30T10:00:00Z',
}));
const mockPeers = Array.from({ length: 7 }, (_, i) => ({
 id: 'b' + i, alias: 'DeployBot ' + i, role: 'worker', online: i < 3, summary: 'Handles deploy ' + i,
}));
const peers = () => mockPeers;
const botPeers = () => mockPeers;
const boardTasks = () => mockTasks;
const displayName = id => id;
const peerLabel = p => p.alias || p.id;
const roomConfig = rid => ({ name: rid, members: ['b1'] });
const isTaskRoomId = rid => String(rid).startsWith('task:');
const isHuman = () => false;
const isHost = () => false;
const hostChildren = () => [];
const linkEndpointId = v => String(v || '');
const isMeSender = () => false;
const relative = () => '방금';
const createDebouncedInputHandler = fn => ({ trigger() { fn(); }, flush() {}, cancel() {} });
const navCalls = [];
function navigateToWorkspaceTarget(target) { navCalls.push(target); }
function setHomeSurface(s) { navCalls.push({ type: 'surface', s }); }
function setBoardMode(v) { navCalls.push({ type: 'board', v }); }
function setScheduleMode(v) { navCalls.push({ type: 'schedule', v }); }
function openMessengerRoom(r) { navCalls.push({ type: 'room', r }); }
function openTaskDialog() { navCalls.push({ type: 'new_task' }); }
function closeMessengerIfOpenForNav() {}
"""

        scenario = r"""
// 1. Open with empty query -> focused empty state (NOT 60-item dump!)
openGlobalSearch();
const emptyHits = gsList.querySelectorAll('.gs-hit');
const emptyGroups = gsList.querySelectorAll('.gs-group').map(g => ({
 key: g.dataset.gsGroup,
 count: g.querySelectorAll('.gs-hit').length,
}));
const emptyFirstPinned = emptyHits[0] ? emptyHits[0].querySelector('.gs-hit-type').textContent : '';
const emptyHasHint = Boolean(gsList.querySelector('.gs-empty-hint'));

// Activate a quick shortcut via ArrowDown + Enter (move to first shortcut after 5 recent items -> index 5)
globalSearchActiveIdx = 5;
syncGlobalSearchActiveDom();
const activeIdBeforeEnter = gsInput.getAttribute('aria-activedescendant');
jumpToGlobalSearchHit(globalSearchHits[5]);

// 2. Type query 'deploy' -> grouped by category, top 5 per group + Show more
openGlobalSearch();
gsInput.value = 'deploy';
renderGlobalSearch();
const groupedSummary = gsList.querySelectorAll('.gs-group').map(g => ({
 key: g.dataset.gsGroup,
 visible: g.querySelectorAll('.gs-hit').length,
 hasMoreBtn: Boolean(g.querySelector('.gs-group-more')),
}));
const totalVisibleBeforeExpand = gsList.querySelectorAll('.gs-hit').length;

// Keyboard ArrowDown crosses group boundary cleanly (from idx 4 in rooms -> idx 5 in messages)
globalSearchActiveIdx = 4;
syncGlobalSearchActiveDom();
const evDown = { key: 'ArrowDown', isComposing: false, preventDefault() {}, stopPropagation() {} };
for (const fn of gsInput.listeners.keydown || []) fn(evDown);
const afterCrossGroupIdx = globalSearchActiveIdx;
const activeDescAfterCross = gsInput.getAttribute('aria-activedescendant');

// Click 'Show more' on rooms group expands rooms beyond 5
const roomsGrpEl = gsList.querySelector('.gs-group[data-gs-group="rooms"]');
const roomsMoreBtn = roomsGrpEl ? roomsGrpEl.querySelector('.gs-group-more') : null;
roomsMoreBtn.click();
const roomsVisibleAfterExpand = gsList.querySelector('.gs-group[data-gs-group="rooms"]').querySelectorAll('.gs-hit').length;

console.log(JSON.stringify({
 emptyTotalHits: emptyHits.length,
 emptyGroups,
 emptyFirstPinned,
 emptyHasHint,
 activeIdBeforeEnter,
 navCalls,
 groupedSummary,
 totalVisibleBeforeExpand,
 afterCrossGroupIdx,
 activeDescAfterCross,
 roomsVisibleAfterExpand,
}));
"""
        out = self._run_node("\n".join((self._mini_dom_prelude(), r3_helpers, setup_js, gs_slice, scenario)))
        # Empty state never dumps 60 items: <=5 recent/pinned + 5 quick shortcuts = 10 max
        self.assertEqual(out["emptyTotalHits"], 10)
        self.assertTrue(out["emptyHasHint"])
        self.assertEqual(out["emptyGroups"], [{"key": "recent", "count": 5}, {"key": "shortcuts", "count": 5}])
        self.assertEqual(out["emptyFirstPinned"], "고정")
        self.assertEqual(out["activeIdBeforeEnter"], "gsOpt-5")
        self.assertEqual(out["navCalls"], [{"type": "surface", "s": "overview"}])
        # Query results grouped across all 4 categories, capped at 5 each with Show more buttons
        self.assertEqual(
            out["groupedSummary"],
            [
                {"key": "rooms", "visible": 5, "hasMoreBtn": True},
                {"key": "messages", "visible": 5, "hasMoreBtn": True},
                {"key": "tasks", "visible": 5, "hasMoreBtn": True},
                {"key": "bots", "visible": 5, "hasMoreBtn": True},
            ],
        )
        self.assertEqual(out["totalVisibleBeforeExpand"], 20)
        self.assertEqual(out["afterCrossGroupIdx"], 5)
        self.assertEqual(out["activeDescAfterCross"], "gsOpt-5")
        self.assertGreater(out["roomsVisibleAfterExpand"], 5)


if __name__ == "__main__":
    unittest.main()
