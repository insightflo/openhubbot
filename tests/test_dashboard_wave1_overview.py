"""Wave 1 (#460) regression tests: Executive Overview Home, Slim Chrome, Status Toggles, Queue Popover & Clean Topology."""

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
OVERVIEW_CSS = DASH / "styles" / "40-home-overview.css"
SHELL_HTML = DASH / "markup" / "00-shell-board-schedule.html"
TEMPLATE_HTML = DASH / "index.template.html"
DASHBOARD_HTML = ROOT / "dashboard.html"

FORBIDDEN_TOKENS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "state.peers", "\u2014")


class Wave1StaticAndGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.js = OVERVIEW_JS.read_text(encoding="utf-8")
        cls.css = OVERVIEW_CSS.read_text(encoding="utf-8")
        cls.shell = SHELL_HTML.read_text(encoding="utf-8")
        cls.template = TEMPLATE_HTML.read_text(encoding="utf-8")
        cls.html = DASHBOARD_HTML.read_text(encoding="utf-8")

    def test_module_wiring_hygiene_and_line_caps(self) -> None:
        self.assertIn("<!-- @include styles/40-home-overview.css -->", self.template)
        self.assertIn("<!-- @include js/07-home-overview.js -->", self.template)
        self.assertIn(self.js, self.html)
        self.assertIn(self.css, self.html)
        for path in (OVERVIEW_JS, OVERVIEW_CSS):
            raw = path.read_bytes()
            self.assertTrue(raw.endswith(b"\n"), f"{path.name} must end with trailing newline")
            self.assertLess(raw.count(b"\n"), 2500, f"{path.name} exceeds 2500-line cap")
            text = raw.decode("utf-8")
            for bad in FORBIDDEN_TOKENS:
                with self.subTest(file=path.name, forbidden=bad):
                    self.assertNotIn(bad, text)

    def test_css_transitions_accent_hover_and_permanent_hide_contracts(self) -> None:
        # Compositor-only transitions <= 150ms, no gradients/glows, hover inside @media (hover: hover)
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", self.css):
            decl = m.group(1).strip()
            if decl == "none":
                continue
            self.assertNotRegex(decl, r"\b(width|height|left|right|top|bottom|margin|padding|all|background|color|border)\b")
            for ms in re.finditer(r"(\d+(?:\.\d+)?)ms", decl):
                self.assertLessEqual(float(ms.group(1)), 150.0)
        self.assertNotIn("linear-gradient", self.css)
        self.assertNotIn("radial-gradient", self.css)
        self.assertNotIn("#245fc2", self.css)
        self.assertNotIn("#91b6ff", self.css)
        css_no_hover = re.sub(r"@media \(hover: hover\)\{[\s\S]*?\n\}", "", self.css)
        self.assertNotRegex(css_no_hover, r":hover")
        # Permanent hide contracts untouched in built dashboard.html
        for contract in (
            ".kt-react-row{display:none!important}",
            "#boardSavedViewsBar{display:none!important}",
            "#schedViewAgendaBtn{display:none!important}",
        ):
            self.assertIn(contract, self.html)

    def test_wave1_dom_contracts_for_all_8_items(self) -> None:
        # #27 Overview default surface + 1-click Home / Topology switcher
        for req_id in (
            "homeSurfaceSwitch",
            "homeViewOverviewBtn",
            "homeViewTopologyBtn",
            "homeOverviewSpace",
        ):
            self.assertIn(f'id="{req_id}"', self.shell)

        # #2 Native button status pills with aria-pressed
        for pill_id in (
            "onlineLight",
            "workingLight",
            "offlineLight",
            "topoOnlinePill",
            "topoWorkingPill",
            "topoOfflinePill",
        ):
            m = re.search(rf'<button\b[^>]*id="{pill_id}"[^>]*>', self.shell)
            self.assertIsNotNone(m, f"#{pill_id} must be a native <button>")
            self.assertIn('type="button"', m.group(0))
            self.assertIn('aria-pressed="false"', m.group(0))

        # #3 Explainable Queue popover
        for q_id in ("queueBreakdownPopover", "queuePopoverTitle", "queuePopoverTotal", "queuePopoverList", "queuePopoverClose"):
            self.assertIn(f'id="{q_id}"', self.shell)

        # #4 Clean Topology header (no noisy hero copy) + ? help popover + stronger edges
        self.assertNotIn("Every peer. One shared signal.", self.shell)
        self.assertNotIn("모든 봇을 하나의 실시간 시그널로.", self.html)
        for help_id in ("topoHelpBtn", "topoHelpPopover", "topoHelpClose"):
            self.assertIn(f'id="{help_id}"', self.shell)
        self.assertIn("stroke-opacity:.88", self.html)
        self.assertIn(".wire{stroke-width:2.3}", self.css)

        # #6 Healthy-collapsed connection bar + compact dot button next to brand
        self.assertIn('id="connHealthBtn"', self.shell)
        self.assertIn('id="connHealthTip"', self.shell)
        self.assertRegex(self.shell, r'<div id="netDiagStrip"[^>]*\bhidden\b')

        # #1/#15/#22 Slim board toolbar with inline analytics/quick-add toggles & hidden-by-default bars
        self.assertIn('id="boardCompactToolbar"', self.shell)
        self.assertIn('id="boardAnalyticsToolbarBtn"', self.shell)
        self.assertIn('id="boardQuickAddToggleBtn"', self.shell)
        self.assertRegex(self.shell, r'<section id="boardAnalyticsStrip"[^>]*\bhidden\b')
        self.assertRegex(self.shell, r'<form id="boardQuickAddForm"[^>]*\bhidden\b')


@unittest.skipUnless(shutil.which("node"), "node is required")
class Wave1BehaviorTests(unittest.TestCase):
    def _run_node(self, script: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wave1_test.js"
            path.write_text(script, encoding="utf-8")
            proc = subprocess.run(["node", str(path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_overview_model_status_toggles_queue_popover_and_conn_health(self) -> None:
        harness = r"""
class ClassList {
 constructor(el) { this.el = el; this.set = new Set(); }
 add(...xs) { for (const x of xs) if (x) this.set.add(x); }
 remove(...xs) { for (const x of xs) this.set.delete(x); }
 toggle(x, force) {
  const on = force === undefined ? !this.set.has(x) : Boolean(force);
  if (on) this.set.add(x); else this.set.delete(x);
  return on;
 }
 contains(x) { return this.set.has(x); }
}
class El {
 constructor(tag, id = '') {
  this.tagName = tag; this.id = id; this.className = ''; this.classList = new ClassList(this);
  this.attrs = {}; this.dataset = {}; this.style = {}; this.children = []; this.parentNode = null;
  this.listeners = {}; this.hidden = false; this.textContent = ''; this.isConnected = true;
 }
 setAttribute(k, v) { this.attrs[k] = String(v); }
 getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
 append(...nodes) { for (const n of nodes) { if (n && typeof n === 'object') { n.parentNode = this; this.children.push(n); } } }
 replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 click() { for (const fn of this.listeners.click || []) fn({ currentTarget: this, target: this, preventDefault() {} }); }
 focus() { document.activeElement = this; }
 contains(n) { let cur = n; while (cur) { if (cur === this) return true; cur = cur.parentNode; } return false; }
 querySelector(sel) {
  const m = /\[data-ov-key="([^"]+)"\]/.exec(sel);
  const all = [];
  const walk = x => { all.push(x); for (const c of x.children || []) walk(c); };
  walk(this);
  if (m) return all.find(x => x.dataset && x.dataset.ovKey === m[1]) || null;
  return null;
 }
 querySelectorAll() { return []; }
 getBoundingClientRect() { return { left: 120, top: 60, width: 80, height: 28, bottom: 88 }; }
}
const els = {};
const reg = (id, tag = 'div', hidden = false) => { const e = new El(tag, id); e.hidden = hidden; els[id] = e; return e; };
for (const id of [
 'homeOverviewSpace', 'homeSurfaceSwitch', 'homeViewOverviewBtn', 'homeViewTopologyBtn',
 'onlineLight', 'workingLight', 'offlineLight', 'queueLight',
 'topoAllPill', 'topoOnlinePill', 'topoWorkingPill', 'topoOfflinePill', 'topoManagedPill',
 'topoAllCount', 'topoOnlineCount', 'topoWorkingCount', 'topoOfflineCount', 'topoManagedCount',
 'topoAllLabel', 'topoOnlineLabel', 'topoWorkingLabel', 'topoOfflineLabel', 'topoManagedLabel',
 'topoOnlineDot', 'topoWorkingDot', 'topoOfflineDot',
 'queueLightLabel', 'topoZoomOnlineBtn',
 'topoHelpBtn', 'topoHelpPopover', 'topoHelpClose', 'topoHelpTitle', 'topoHelpBody', 'topoHelpHubMeta',
 'queueBreakdownPopover', 'queuePopoverTitle', 'queuePopoverTotal', 'queuePopoverSub', 'queuePopoverList', 'queuePopoverClose',
 'connHealthBtn', 'connHealthTip', 'netDiagStrip',
 'boardQuickAddForm', 'boardQuickAddInput', 'boardQuickAddToggleBtn', 'boardQuickAddToggleLabel',
 'boardAnalyticsToolbarBtn', 'boardAnalyticsToolbarLabel', 'boardAnalyticsToggle',
]) reg(id, id.includes('Btn') || id.includes('Pill') || id.includes('Light') ? 'button' : 'div', id.includes('Popover') || id === 'netDiagStrip' || id === 'boardQuickAddForm');

const document = {
 readyState: 'interactive',
 documentElement: { lang: 'ko' },
 body: new El('body'),
 activeElement: null,
 createElement: tag => new El(tag),
 addEventListener() {},
};
const window = { innerWidth: 1280, innerHeight: 720 };
const location = { hash: '', pathname: '/' };
const requestAnimationFrame = fn => fn();
const $ = id => els[id] || null;

let filter = 'all';
let renderPeersCalls = 0, renderTopoCalls = 0;
function renderPeers() { renderPeersCalls += 1; }
function renderTopology() { renderTopoCalls += 1; }
function relative() { return '방금'; }
function peerActivity(p) { return { state: p.working ? 'working' : 'idle' }; }
const now = Date.parse('2026-12-30T10:00:00Z');
const displayed = {
 ts: '2026-12-30T10:00:00Z',
 stats: { messages_undelivered: 5 },
 peers: [
  { id: 'bot-a', alias: 'Alpha', online: true, working: true, undelivered_count: 3 },
  { id: 'bot-b', alias: 'Beta', online: false, undelivered_count: 2 },
 ],
 approvals: [
  { id: 11, status: 'pending', title: 'Deploy v2', requester_alias: 'Alpha', summary: 'Ready for prod' },
 ],
 tasks: [
  { id: 21, title: 'Audit metrics', status: 'review', assignees: ['bot-a'], updated_at: '2026-12-30T09:00:00Z' },
  { id: 22, title: 'Ship patch', status: 'done', assignees: ['bot-a'], updated_at: '2026-12-30T08:00:00Z' },
  { id: 23, title: 'Late report', status: 'in_progress', assignees: ['bot-b'], due_at: '2026-12-30T07:00:00Z' },
 ],
 schedules_summary: {
  items: [
   { id: 31, title: 'Morning sync', status: 'pending', scheduled_at: '2026-12-30T08:00:00Z', wakeup_skip_reason: 'rate_limited' },
  ],
 },
};
const hubBotCompany = {
 data: {
  units: [
   { id: 1, name: 'Growth', status: 'active', goal: 'Reach 100 signups', measures: [{ name: 'Signups', kind: 'result', unit_label: '', now: { value: 42 }, target: 100 }] },
  ],
 },
};
"""
        scenario = r"""
const model = computeOverviewModel(displayed, { nowMs: now, en: false });
const defaultOverviewMode = document.body.classList.contains('overview-mode');

// Toggle status pill ON -> filter becomes 'online', click again -> back to 'all'
els.topoOnlinePill.click();
const afterFirstClick = { filter, pressed: els.topoOnlinePill.getAttribute('aria-pressed'), lightPressed: els.onlineLight.getAttribute('aria-pressed') };
els.topoOnlinePill.click();
const afterSecondClick = { filter, pressed: els.topoOnlinePill.getAttribute('aria-pressed') };

// Queue popover opens with per-bot breakdown via single #queueLight trigger
els.queueLight.click();
const queueOpen = !els.queueBreakdownPopover.hidden;
const queueTotal = els.queuePopoverTotal.textContent;
const queueRows = els.queuePopoverList.children[0] ? els.queuePopoverList.children[0].children.length : 0;
closeQueuePopover(true);
const queueClosed = els.queueBreakdownPopover.hidden;

// Healthy vs unhealthy connection strip collapse
syncConnHealthUi(true, { stateLabel: 'LIVE STREAM', rttLabel: 'RTT 14 ms', lastSyncLabel: '10:00:00' }, '연결됨');
const stripHiddenHealthy = els.netDiagStrip.hidden;
const healthyTip = els.connHealthTip.textContent;
syncConnHealthUi(false, { stateLabel: 'RECONNECTING', rttLabel: 'RTT — ms', lastSyncLabel: '10:00:00' }, '다시 연결하는 중');
const stripShownUnhealthy = !els.netDiagStrip.hidden;

// Board quick-add toggle
const quickAddHiddenDefault = els.boardQuickAddForm.hidden;
els.boardQuickAddToggleBtn.click();
const quickAddOpened = !els.boardQuickAddForm.hidden;

// Switch to topology and back to overview
setHomeSurface('topology');
const inTopology = !document.body.classList.contains('overview-mode');
setHomeSurface('overview');
const backInOverview = document.body.classList.contains('overview-mode');

console.log(JSON.stringify({
 defaultOverviewMode,
 decisionsTotal: model.decisions.total,
 issuesTotal: model.issues.total,
 progress: { todayDone: model.progress.todayDone, completionRate: model.progress.completionRate, companyCount: model.progress.companyUnits.length },
 bots: { online: model.bots.online, working: model.bots.working, offline: model.bots.offline, queued: model.bots.queued, breakdownLen: model.bots.queuedBreakdown.length },
 afterFirstClick,
 afterSecondClick,
 queueOpen, queueTotal, queueRows, queueClosed,
 stripHiddenHealthy, healthyTip, stripShownUnhealthy,
 quickAddHiddenDefault, quickAddOpened,
 inTopology, backInOverview,
}));
"""
        out = self._run_node("\n".join((harness, OVERVIEW_JS.read_text(encoding="utf-8"), scenario)))
        self.assertTrue(out["defaultOverviewMode"])
        self.assertEqual(out["decisionsTotal"], 3)  # 1 approval + 1 review task + 1 wake-limited/overdue schedule
        self.assertEqual(out["issuesTotal"], 4)  # 1 offline bot + 1 overdue task + 2 queued bots
        self.assertEqual(out["progress"]["todayDone"], 1)
        self.assertEqual(out["progress"]["completionRate"], 33)
        self.assertEqual(out["progress"]["companyCount"], 1)
        self.assertEqual(out["bots"], {"online": 1, "working": 1, "offline": 1, "queued": 5, "breakdownLen": 2})
        self.assertEqual(out["afterFirstClick"], {"filter": "online", "pressed": "true", "lightPressed": "true"})
        self.assertEqual(out["afterSecondClick"], {"filter": "all", "pressed": "false"})
        self.assertTrue(out["queueOpen"])
        self.assertEqual(out["queueTotal"], "5건")
        self.assertEqual(out["queueRows"], 2)
        self.assertTrue(out["queueClosed"])
        self.assertTrue(out["stripHiddenHealthy"])
        self.assertIn("RTT 14 ms", out["healthyTip"])
        self.assertTrue(out["stripShownUnhealthy"])
        self.assertTrue(out["quickAddHiddenDefault"])
        self.assertTrue(out["quickAddOpened"])
        self.assertTrue(out["inTopology"])
        self.assertTrue(out["backInOverview"])


if __name__ == "__main__":
    unittest.main()
