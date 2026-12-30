"""Regression tests for Issue #470 Phase 2 (Frontend / UI 2-tier unification).

Covers:
1. Static UI Gate & hygiene checks on all modified dashboard modules
   (line caps, trailing newlines, zero forbidden sinks, zero new em dashes,
   script include ordering, CSS accent & motion budgets, build parity).
2. Real headless Chrome CDP end-to-end DOM tests against the built
   ``dashboard.html`` served from a local mock broker verifying:
   - Task Detail Modal: linked ``bot_schedules`` (status badge, KST/local time,
     bot label, click-to-jump, empty state), linked ``WorkingPlan`` steps
     (step number, status icon, assignee, ``done/total``, hidden with zero fake
     steps when absent), and one-click owning Topic Room (``room_id``) jump.
   - Topic Room side panel (``#ktmBotPanel``): calls ``GET /api/schedules?room_id=...``,
     deduplicates with local schedule state, renders unified
     ``Topic Room -> Tasks -> WorkingPlan progress & nested bot_schedules``
     hierarchy, clicking nested task opens Task Detail Modal, clicking nested
     schedule opens Schedule Inspector, and zero console/runtime errors.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "web" / "dashboard"
DASHBOARD_HTML = ROOT / "dashboard.html"
TEMPLATE_HTML = DASH / "index.template.html"
BUILD_SCRIPT = ROOT / "scripts" / "build_dashboard.mjs"

SHELL_HTML = DASH / "markup" / "00-shell-board-schedule.html"
ROUTING_JS = DASH / "js" / "40-board-routing.js"
SETTINGS_JS = DASH / "js" / "42-board-settings.js"
LIST_ACTIONS_JS = DASH / "js" / "41-board-list-actions.js"
BOT_PANEL_JS = DASH / "js" / "33-messenger-bot-panel-trace.js"
UX_CSS = DASH / "styles" / "20-ux-r1-r10.css"
BOT_PANEL_CSS = DASH / "styles" / "35-bot-panel-trace.css"

FORBIDDEN_TOKENS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "state.peers",
)

HIDE_CONTRACTS = (
    ".kt-react-row{display:none!important}",
    "#boardSavedViewsBar{display:none!important}",
    "#schedViewAgendaBtn{display:none!important}",
)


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


class Issue470Phase2UiStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_HTML.read_text(encoding="utf-8")
        cls.template = TEMPLATE_HTML.read_text(encoding="utf-8")
        cls.shell = SHELL_HTML.read_text(encoding="utf-8")
        cls.routing_js = ROUTING_JS.read_text(encoding="utf-8")
        cls.list_actions_js = LIST_ACTIONS_JS.read_text(encoding="utf-8")
        cls.bot_panel_js = BOT_PANEL_JS.read_text(encoding="utf-8")
        cls.ux_css = UX_CSS.read_text(encoding="utf-8")
        cls.bot_panel_css = BOT_PANEL_CSS.read_text(encoding="utf-8")

    def test_module_line_caps_newlines_and_hygiene(self) -> None:
        for path in (SHELL_HTML, ROUTING_JS, SETTINGS_JS, LIST_ACTIONS_JS, BOT_PANEL_JS, UX_CSS, BOT_PANEL_CSS):
            raw = path.read_bytes()
            self.assertTrue(raw.endswith(b"\n"), f"{path.name} must end with trailing newline")
            self.assertLess(raw.count(b"\n"), 2500, f"{path.name} exceeds 2,500-line cap")
            content = raw.decode("utf-8")
            for bad in FORBIDDEN_TOKENS:
                with self.subTest(file=path.name, forbidden=bad):
                    self.assertNotIn(bad, content)

        # Zero new em dashes in Issue #470 Phase 2 blocks
        new_actions = self.list_actions_js[self.list_actions_js.index("// --- Issue #470 Phase 2:") :]
        self.assertNotIn("\u2014", new_actions)
        new_ux_css = self.ux_css[self.ux_css.index("/* --- Issue #470 Phase 2:") :]
        self.assertNotIn("\u2014", new_ux_css)

        # Script include ordering preserved (40-board-routing.js -> 42-board-settings.js -> 41-board-list-actions.js)
        self.assertIn(
            "<!-- @include js/40-board-routing.js -->\n"
            "<!-- @include js/42-board-settings.js -->\n"
            "<!-- @include js/41-board-list-actions.js -->",
            self.template,
        )

    def test_css_gate_single_accent_motion_and_hide_contracts(self) -> None:
        new_ux_css = self.ux_css[self.ux_css.index("/* --- Issue #470 Phase 2:") :]
        for forbidden in ("linear-gradient", "radial-gradient", "#245fc2", "#91b6ff"):
            self.assertNotIn(forbidden, new_ux_css)
            self.assertNotIn(forbidden, self.bot_panel_css)

        # Compositor-only transitions <= 150ms in new Task Inspector CSS
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", new_ux_css):
            decl = m.group(1).strip()
            if decl == "none":
                continue
            self.assertNotRegex(decl, r"\b(width|height|left|right|top|bottom|margin|padding|all|background|color|border)\b")
            for ms in re.finditer(r"(\d+(?:\.\d+)?)ms", decl):
                self.assertLessEqual(float(ms.group(1)), 150.0)

        # Zero non-none transitions in 35-bot-panel-trace.css
        self.assertEqual(0, len(re.findall(r"transition\s*:\s*(?!none\b)", self.bot_panel_css)))

        for contract in HIDE_CONTRACTS:
            self.assertIn(contract, self.html)

    def test_ko_en_parity_in_new_ui_blocks(self) -> None:
        new_actions = self.list_actions_js[self.list_actions_js.index("// --- Issue #470 Phase 2:") :]
        pairs = re.findall(r"\bt\('((?:[^'\\\n]|\\.)*)'\s*,\s*'((?:[^'\\\n]|\\.)*)'\)", new_actions)
        self.assertGreaterEqual(len(pairs), 12)
        hangul = re.compile(r"[\uac00-\ud7af]")
        for ko, en in pairs:
            self.assertTrue(ko.strip())
            self.assertTrue(en.strip())
            self.assertIsNone(hangul.search(en), f"Hangul leaked into EN literal: {en!r}")

    def test_build_parity_and_node_syntax_check(self) -> None:
        for runtime in ("bun", "node"):
            with self.subTest(runtime=runtime):
                exe = shutil.which(runtime)
                if exe is None:
                    self.skipTest(f"{runtime} not installed")
                proc = subprocess.run([exe, str(BUILD_SCRIPT), "--check"], cwd=ROOT, capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        node = shutil.which("node")
        if node is not None:
            for js_path in (ROUTING_JS, LIST_ACTIONS_JS, BOT_PANEL_JS):
                proc = subprocess.run([node, "--check", str(js_path)], cwd=ROOT, capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


_CDP_E2E_SCRIPT = r"""
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const chromeBin = process.argv[2];
const pageUrl = process.argv[3];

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
    if (process.platform === 'linux') args.push('--no-sandbox');
    const proc = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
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
    this.listeners = new Map();
    ws.addEventListener('message', ev => {
      const msg = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString('utf8'));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method && this.listeners.has(msg.method)) {
        for (const fn of this.listeners.get(msg.method)) fn(msg.params);
      }
    });
  }
  on(method, fn) {
    if (!this.listeners.has(method)) this.listeners.set(method, []);
    this.listeners.get(method).push(fn);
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

async function waitFor(cdp, sessionId, expr, label, timeoutMs = 8000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const res = await cdp.send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }, sessionId);
    if (res.result && res.result.value) return res.result.value;
    await new Promise(r => setTimeout(r, 60));
  }
  throw new Error('Timed out waiting for: ' + label);
}

async function evalJs(cdp, sessionId, expr) {
  const res = await cdp.send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }, sessionId);
  if (res.exceptionDetails) {
    throw new Error('JS exception: ' + JSON.stringify(res.exceptionDetails));
  }
  return res.result ? res.result.value : undefined;
}

(async () => {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'issue470-p2-ui-'));
  let proc = null;
  const consoleErrors = [];
  const pageErrors = [];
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
      width: 1280,
      height: 920,
      deviceScaleFactor: 1,
      mobile: false,
    }, sessionId);

    cdp.on('Runtime.consoleAPICalled', params => {
      if (params.type === 'error') {
        consoleErrors.push((params.args || []).map(a => a.value || a.description || '').join(' '));
      }
    });
    cdp.on('Runtime.exceptionThrown', params => {
      pageErrors.push(params.exceptionDetails ? (params.exceptionDetails.text || JSON.stringify(params.exceptionDetails)) : 'unknown exception');
    });

    // Pin KO lang & skip onboarding via localStorage before load
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', {
      source: `
        try {
          localStorage.setItem('peers_bridge.lang', 'ko');
          localStorage.setItem('peers_bridge.onboardingDismissed', '1');
          localStorage.setItem('peers_bridge.reducedMotion', '1');
          localStorage.setItem('peers_bridge.boardViewMode', 'board');
        } catch {}
      `,
    }, sessionId);

    await cdp.send('Page.navigate', { url: pageUrl + '#board' }, sessionId);
    await waitFor(cdp, sessionId, 'document.readyState === "complete" && Boolean(document.getElementById("boardSpace")) && !document.getElementById("boardSpace").hidden', 'board ready');
    await evalJs(cdp, sessionId, `document.getElementById('boardViewKanbanBtn')?.click(); true;`);
    try {
      await waitFor(cdp, sessionId, 'Boolean(document.querySelector(".task-card[data-task-id=\\"101\\"]"))', 'task 101 card', 4000);
    } catch (e) {
      const diag = await evalJs(cdp, sessionId, `({
        conn: document.getElementById('connection')?.textContent,
        cards: document.querySelectorAll('.task-card').length,
        rows: document.querySelectorAll('#boardListTable tbody tr').length,
        boardHidden: document.getElementById('boardSpace')?.hidden,
        boardCols: document.getElementById('boardColumns')?.textContent?.slice(0, 200),
      })`);
      throw new Error(e.message + ' diag=' + JSON.stringify(diag) + ' console=' + JSON.stringify(consoleErrors) + ' pageErr=' + JSON.stringify(pageErrors));
    }

    // 1) Open Task #101 detail modal -> check Topic Room link, WorkingPlan steps, linked bot_schedules
    await evalJs(cdp, sessionId, `document.querySelector('.task-card[data-task-id="101"] .task-title').click(); true;`);
    await waitFor(cdp, sessionId, '!document.getElementById("taskInspectorDrawer").hidden && document.querySelectorAll("#taskInspectorSchedulesList .ti-sched-row").length === 2', 'task 101 inspector with 2 schedules');

    const task101 = await evalJs(cdp, sessionId, `(() => {
      const roomRow = document.getElementById('taskInspectorRoomRow');
      const roomLink = document.getElementById('taskInspectorRoomLink');
      const planSec = document.getElementById('taskInspectorPlanSection');
      const planBadge = document.getElementById('taskInspectorPlanBadge');
      const planSteps = [...document.querySelectorAll('#taskInspectorPlanList .ti-plan-step')].map(li => ({
        num: li.querySelector('.ti-plan-step-num')?.textContent,
        ico: li.querySelector('.ti-plan-step-ico')?.textContent,
        icoAria: li.querySelector('.ti-plan-step-ico')?.getAttribute('aria-label'),
        title: li.querySelector('.ti-plan-step-title')?.textContent,
        assignee: li.querySelector('.ti-plan-step-assignee')?.textContent || '',
        detail: li.querySelector('.ti-plan-step-detail')?.textContent || '',
      }));
      const schedBadge = document.getElementById('taskInspectorSchedulesBadge')?.textContent;
      const schedRows = [...document.querySelectorAll('#taskInspectorSchedulesList .ti-sched-row')].map(btn => ({
        id: btn.dataset.scheduleId,
        pill: btn.querySelector('.ti-sched-pill')?.textContent,
        title: btn.querySelector('.ti-sched-title')?.textContent,
        meta: btn.querySelector('.ti-sched-meta')?.textContent,
      }));
      return {
        roomHidden: roomRow.hidden,
        roomLinkText: roomLink ? roomLink.textContent : '',
        planHidden: planSec.hidden,
        planBadge: planBadge ? planBadge.textContent : '',
        planSteps,
        schedBadge,
        schedRows,
      };
    })()`);

    // Click schedule #501 inside Task #101 detail modal -> must jump to Schedule view & open Schedule Inspector
    await evalJs(cdp, sessionId, `document.querySelector('#taskInspectorSchedulesList .ti-sched-row[data-schedule-id="501"]').click(); true;`);
    await waitFor(cdp, sessionId, '!document.getElementById("scheduleInspectorDrawer").hidden && document.getElementById("taskInspectorDrawer").hidden', 'jump to schedule 501');
    const schedJumpCheck = await evalJs(cdp, sessionId, `({
      taskInspectorHidden: document.getElementById('taskInspectorDrawer').hidden,
      schedInspectorHidden: document.getElementById('scheduleInspectorDrawer').hidden,
      schedTitle: document.getElementById('scheduleInspectorDrawer').textContent,
    })`);

    // 2) Return to Board and open Task #102 (NO WorkingPlan, NO schedules) -> verify hidden plan + empty schedule state
    await evalJs(cdp, sessionId, `document.getElementById('schedInspCloseBtn')?.click(); document.getElementById('schedNavBoardBtn')?.click(); true;`);
    await waitFor(cdp, sessionId, 'Boolean(document.querySelector(".task-card[data-task-id=\\"102\\"]"))', 'task 102 card');
    await evalJs(cdp, sessionId, `document.querySelector('.task-card[data-task-id="102"] .task-title').click(); true;`);
    await waitFor(cdp, sessionId, '!document.getElementById("taskInspectorDrawer").hidden && document.getElementById("taskInspectorId").value === "102"', 'task 102 inspector');

    const task102 = await evalJs(cdp, sessionId, `({
      planHidden: document.getElementById('taskInspectorPlanSection').hidden,
      planStepCount: document.querySelectorAll('#taskInspectorPlanList .ti-plan-step').length,
      schedBadge: document.getElementById('taskInspectorSchedulesBadge').textContent,
      schedEmptyText: document.querySelector('#taskInspectorSchedulesList .ti-sched-empty')?.textContent || '',
      hasAddBtn: Boolean(document.querySelector('#taskInspectorSchedulesList .ti-sched-add-btn')),
      roomLinkText: document.getElementById('taskInspectorRoomLink')?.textContent || '',
    })`);

    // Click Topic Room link from Task #102 -> must close Task Inspector and open #messengerDialog on grp:ops
    await evalJs(cdp, sessionId, `document.getElementById('taskInspectorRoomLink').click(); true;`);
    await waitFor(cdp, sessionId, 'Boolean(document.getElementById("messengerDialog")?.open) && document.getElementById("taskInspectorDrawer").hidden', 'open topic room grp:ops');

    // 3) Open #ktmBotPanel inside Topic Room grp:ops -> verify unified Topic Room -> Tasks -> Steps & Schedules hierarchy
    await evalJs(cdp, sessionId, `document.getElementById('ktmBotPanelBtn').click(); true;`);
    await waitFor(cdp, sessionId, '!document.getElementById("ktmBotPanel").hidden && document.querySelectorAll("#ktmBotPanel .ktm-bp-task-card").length === 2 && document.querySelectorAll("#ktmBotPanel .ktm-bp-nested-sched").length >= 3', 'ktmBotPanel unified hierarchy');

    const roomPanel = await evalJs(cdp, sessionId, `(() => {
      const panel = document.getElementById('ktmBotPanel');
      const summary = panel.querySelector('.ktm-bp-room-summary')?.textContent || '';
      const card101 = panel.querySelector('.ktm-bp-task-card[data-task-id="101"]');
      const card102 = panel.querySelector('.ktm-bp-task-card[data-task-id="102"]');
      const unlinkedList = document.getElementById('ktmBpSchedList');
      return {
        summary,
        card101PlanBadge: card101?.querySelector('.ktm-bp-plan-badge')?.textContent || '',
        card101PlanMini: card101?.querySelector('.ktm-bp-plan-mini')?.textContent || '',
        card101NestedSchedIds: [...(card101?.querySelectorAll('.ktm-bp-nested-sched') || [])].map(b => b.dataset.scheduleId),
        card102HasPlanBadge: Boolean(card102?.querySelector('.ktm-bp-plan-badge')),
        card102NestedSchedIds: [...(card102?.querySelectorAll('.ktm-bp-nested-sched') || [])].map(b => b.dataset.scheduleId),
        unlinkedSchedIds: [...(unlinkedList?.querySelectorAll('.ktm-bp-nested-sched') || [])].map(b => b.dataset.scheduleId),
      };
    })()`);

    // Click nested task #101 inside #ktmBotPanel -> must open Task Detail Modal for #101
    await evalJs(cdp, sessionId, `document.querySelector('#ktmBotPanel .ktm-bp-task-card[data-task-id="101"] .ktm-bp-task-btn').click(); true;`);
    await waitFor(cdp, sessionId, '!document.getElementById("taskInspectorDrawer").hidden && document.getElementById("taskInspectorId").value === "101"', 'click task in panel opens task inspector');
    const panelToTask = await evalJs(cdp, sessionId, `({
      messengerOpen: Boolean(document.getElementById('messengerDialog')?.open),
      taskInspectorOpen: !document.getElementById('taskInspectorDrawer').hidden,
      taskId: document.getElementById('taskInspectorId').value,
    })`);

    // Re-open Topic Room via room link -> open #ktmBotPanel -> click nested schedule #501 -> opens Schedule Inspector
    await evalJs(cdp, sessionId, `document.getElementById('taskInspectorRoomLink').click(); true;`);
    await waitFor(cdp, sessionId, 'Boolean(document.getElementById("messengerDialog")?.open)', 'reopen topic room');
    await evalJs(cdp, sessionId, `document.getElementById('ktmBotPanelBtn').click(); true;`);
    await waitFor(cdp, sessionId, 'Boolean(document.querySelector("#ktmBotPanel .ktm-bp-task-card[data-task-id=\\"101\\"] .ktm-bp-nested-sched[data-schedule-id=\\"501\\"]"))', 'nested sched 501 ready');
    await evalJs(cdp, sessionId, `document.querySelector('#ktmBotPanel .ktm-bp-task-card[data-task-id="101"] .ktm-bp-nested-sched[data-schedule-id="501"]').click(); true;`);
    await waitFor(cdp, sessionId, '!document.getElementById("scheduleInspectorDrawer").hidden && !document.getElementById("messengerDialog")?.open', 'click nested schedule opens schedule inspector');
    const panelToSched = await evalJs(cdp, sessionId, `({
      messengerOpen: Boolean(document.getElementById('messengerDialog')?.open),
      schedInspectorOpen: !document.getElementById('scheduleInspectorDrawer').hidden,
      schedInspectorText: document.getElementById('scheduleInspectorDrawer').textContent,
    })`);

    // 4) Switch to English and check EN copy inside Task #101 Detail Modal
    await evalJs(cdp, sessionId, `
      document.getElementById('schedInspCloseBtn')?.click();
      document.getElementById('schedNavBoardBtn')?.click();
      document.getElementById('langToggle')?.click();
      true;
    `);
    await waitFor(cdp, sessionId, 'document.documentElement.lang === "en" && Boolean(document.querySelector(".task-card[data-task-id=\\"101\\"]"))', 'english board ready');
    await evalJs(cdp, sessionId, `document.querySelector('.task-card[data-task-id="101"] .task-title').click(); true;`);
    await waitFor(cdp, sessionId, '!document.getElementById("taskInspectorDrawer").hidden && document.getElementById("taskInspectorPlanBadge")?.textContent.includes("done")', 'english task 101');
    const enTask101 = await evalJs(cdp, sessionId, `({
      roomLinkText: document.getElementById('taskInspectorRoomLink')?.textContent || '',
      planLbl: document.getElementById('taskInspectorPlanLbl')?.textContent || '',
      planBadge: document.getElementById('taskInspectorPlanBadge')?.textContent || '',
      schedLbl: document.getElementById('taskInspectorSchedulesLbl')?.textContent || '',
    })`);

    console.log(JSON.stringify({
      task101,
      schedJumpCheck,
      task102,
      roomPanel,
      panelToTask,
      panelToSched,
      enTask101,
      consoleErrors,
      pageErrors,
    }));
  } finally {
    if (proc) { try { proc.kill('SIGKILL'); } catch {} }
    try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
  }
})().catch(err => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""


class Issue470Phase2UiChromeE2ETests(unittest.TestCase):
    def test_task_modal_and_topic_room_panel_real_chrome_dom(self) -> None:
        chrome_bin = _find_chrome_binary()
        node_bin = shutil.which("node")
        if not chrome_bin or not node_bin:
            self.skipTest("Chrome and node are required for real headless Chrome DOM verification")

        now_iso = "2026-12-30T14:30:00.000Z"
        peers = [
            {"id": "me", "role": "human", "alias": "대표", "status": "online", "last_seen": now_iso},
            {"id": "bot-alpha", "role": "bot", "alias": "AlphaBot", "status": "online", "last_seen": now_iso},
            {"id": "bot-beta", "role": "bot", "alias": "BetaBot", "status": "online", "last_seen": now_iso},
        ]
        rooms = [
            {
                "id": "grp:ops",
                "name": "운영 배포방",
                "type": "group",
                "members": ["me", "bot-alpha", "bot-beta"],
                "created_at": now_iso,
                "updated_at": now_iso,
            }
        ]
        tasks = [
            {
                "id": 101,
                "title": "배포 체크리스트 완료",
                "description": "카나리 배포 후 모니터링 확인",
                "status": "in_progress",
                "priority": "high",
                "assignees": ["bot-alpha", "bot-beta"],
                "room_id": "grp:ops",
                "created_at": now_iso,
                "updated_at": now_iso,
                "working_plan": {
                    "goal": "안전한 릴리스 완료",
                    "phase": "executing",
                    "steps": [
                        {"content": "CI 확인", "status": "completed", "owner_bot_id": "bot-alpha"},
                        {"content": "카나리 배포", "status": "in_progress", "owner_bot_id": "bot-beta", "evidence": "50% 진행"},
                        {"content": "모니터링 확인", "status": "waiting"},
                        {"content": "최종 보고", "status": "pending"},
                    ],
                },
            },
            {
                "id": 102,
                "title": "단일 단순 업무",
                "description": "계획 단계가 없는 업무",
                "status": "queued",
                "priority": "normal",
                "assignees": ["bot-alpha"],
                "room_id": "grp:ops",
                "created_at": now_iso,
                "updated_at": now_iso,
            },
        ]
        schedules = [
            {
                "id": 501,
                "bot_id": "bot-alpha",
                "bot_alias": "AlphaBot",
                "title": "카나리 배포 체크",
                "theme": "릴리스",
                "why": "오류율 점검",
                "status": "pending",
                "task_id": 101,
                "room_id": "grp:ops",
                "scheduled_at": "2026-12-31T06:30:00.000Z",
                "duration_min": 30,
                "created_at": now_iso,
                "updated_at": now_iso,
            },
            {
                "id": 502,
                "bot_id": "bot-beta",
                "bot_alias": "BetaBot",
                "title": "롤백 창 확인",
                "theme": "릴리스",
                "why": "롤백 준비",
                "status": "done",
                "task_id": 101,
                "room_id": "grp:ops",
                "scheduled_at": "2026-12-31T07:00:00.000Z",
                "duration_min": 30,
                "created_at": now_iso,
                "updated_at": now_iso,
            },
            {
                "id": 503,
                "bot_id": "bot-alpha",
                "bot_alias": "AlphaBot",
                "title": "방 정기 브리핑",
                "theme": "운영",
                "why": "주간 공유",
                "status": "hold",
                "task_id": None,
                "room_id": "grp:ops",
                "scheduled_at": "2026-12-31T08:00:00.000Z",
                "duration_min": 20,
                "created_at": now_iso,
                "updated_at": now_iso,
            },
        ]

        recorded_queries: list[str] = []
        stop_event = threading.Event()
        html_bytes = DASHBOARD_HTML.read_bytes()

        class MockBrokerHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def _send_json(self, obj: dict, status: int = 200) -> None:
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                self._send_json({"ok": True, "authenticated": True, "via": "mock"})

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                if parsed.path in ("/api/session", "/api/auth/session", "/api/health"):
                    self._send_json({"ok": True, "authenticated": True, "auth_required": False, "via": "mock"})
                    return
                if parsed.path in ("/", "/dashboard.html"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html_bytes)))
                    self.end_headers()
                    self.wfile.write(html_bytes)
                    return
                if parsed.path in ("/api/stream", "/api/events"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()
                    try:
                        self.wfile.write(b": ok\n\n")
                        self.wfile.flush()
                        while not stop_event.wait(0.25):
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                    except OSError:
                        pass
                    return
                if parsed.path == "/api/snapshot":
                    self._send_json(
                        {
                            "ok": True,
                            "peers": peers,
                            "rooms": rooms,
                            "recent_messages": [],
                            "messages": [],
                            "tasks": tasks,
                            "approvals": [],
                            "shared_states": [],
                            "topology_edges": [],
                            "schedules_summary": {
                                "total": len(schedules),
                                "pending": 1,
                                "done": 1,
                                "hold": 1,
                                "deferred": 0,
                                "updated_at": now_iso,
                            },
                            "server_time": now_iso,
                        }
                    )
                    return
                if parsed.path == "/api/messages":
                    self._send_json({"ok": True, "messages": [], "has_more": False, "next_before_id": None})
                    return
                if parsed.path == "/api/tasks":
                    recorded_queries.append(self.path)
                    room_id = (qs.get("room_id") or [""])[0]
                    rows = [tk for tk in tasks if not room_id or tk.get("room_id") == room_id]
                    self._send_json({"ok": True, "tasks": rows, "counts": {"total": len(rows)}})
                    return
                if parsed.path == "/api/schedules":
                    recorded_queries.append(self.path)
                    room_id = (qs.get("room_id") or [""])[0]
                    rows = [sc for sc in schedules if not room_id or sc.get("room_id") == room_id]
                    self._send_json(
                        {
                            "ok": True,
                            "schedules": rows,
                            "has_more": False,
                            "next_cursor": None,
                            "counts": {"total": len(rows), "pending": 1, "done": 1, "hold": 1, "deferred": 0},
                            "bots": peers[1:],
                            "timezone": "Asia/Seoul",
                        }
                    )
                    return
                if parsed.path.startswith("/api/schedules/"):
                    sid = parsed.path.rsplit("/", 1)[-1]
                    found = next((sc for sc in schedules if str(sc["id"]) == sid), None)
                    self._send_json({"ok": bool(found), "schedule": found}, 200 if found else 404)
                    return
                if parsed.path == "/api/schedule-series":
                    self._send_json({"ok": True, "series": []})
                    return
                if parsed.path == "/api/hubbot/jobs":
                    self._send_json({"ok": True, "cards": [], "jobs": [], "pending": 0})
                    return
                self._send_json({"ok": True})

        server = ThreadingHTTPServer(("127.0.0.1", 0), MockBrokerHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                fh.write(_CDP_E2E_SCRIPT)
                fh.flush()
                proc = subprocess.run(
                    [node_bin, fh.name, chrome_bin, f"http://127.0.0.1:{port}/"],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=45,
                    check=False,
                )
        finally:
            stop_event.set()
            server.shutdown()
            server.server_close()

        self.assertEqual(proc.returncode, 0, f"Chrome E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        res = json.loads(proc.stdout)

        # Zero console or page errors
        self.assertEqual(res["consoleErrors"], [], f"Console errors: {res['consoleErrors']}")
        self.assertEqual(res["pageErrors"], [], f"Page errors: {res['pageErrors']}")

        # Backend room_id filter query was actually invoked
        self.assertTrue(
            any("/api/schedules?room_id=grp%3Aops" in q or "/api/schedules?room_id=grp:ops" in q for q in recorded_queries),
            f"Expected room_id schedule query, got: {recorded_queries}",
        )

        # Task #101 Detail Modal: Topic Room link + WorkingPlan steps + linked bot_schedules
        t101 = res["task101"]
        self.assertFalse(t101["roomHidden"])
        self.assertIn("운영 배포방", t101["roomLinkText"])
        self.assertFalse(t101["planHidden"])
        self.assertEqual(t101["planBadge"], "1/4 완료")
        self.assertEqual(len(t101["planSteps"]), 4)
        self.assertEqual([s["num"] for s in t101["planSteps"]], ["1", "2", "3", "4"])
        self.assertEqual([s["ico"] for s in t101["planSteps"]], ["✓", "●", "◷", "○"])
        self.assertEqual(t101["planSteps"][0]["assignee"], "AlphaBot")
        self.assertEqual(t101["planSteps"][1]["assignee"], "BetaBot")
        self.assertEqual(t101["planSteps"][1]["detail"], "50% 진행")
        self.assertEqual(t101["schedBadge"], "2")
        self.assertEqual([r["id"] for r in t101["schedRows"]], ["501", "502"])
        self.assertEqual(t101["schedRows"][0]["pill"], "예정")
        self.assertEqual(t101["schedRows"][1]["pill"], "완료")
        self.assertIn("AlphaBot", t101["schedRows"][0]["meta"])
        self.assertIn("15:30", t101["schedRows"][0]["meta"])  # 06:30Z -> 15:30 KST

        # Clicking schedule #501 inside Task Detail Modal jumps cleanly to Schedule Inspector
        self.assertTrue(res["schedJumpCheck"]["taskInspectorHidden"])
        self.assertFalse(res["schedJumpCheck"]["schedInspectorHidden"])
        self.assertIn("카나리 배포 체크", res["schedJumpCheck"]["schedTitle"])

        # Task #102 Detail Modal: NO WorkingPlan (hidden cleanly, zero fake steps) + empty schedule state
        t102 = res["task102"]
        self.assertTrue(t102["planHidden"])
        self.assertEqual(t102["planStepCount"], 0)
        self.assertEqual(t102["schedBadge"], "0")
        self.assertIn("연결된 예약 일정이 없습니다", t102["schedEmptyText"])
        self.assertTrue(t102["hasAddBtn"])
        self.assertIn("운영 배포방", t102["roomLinkText"])

        # Topic Room #ktmBotPanel unified 2-tier hierarchy
        rp = res["roomPanel"]
        self.assertIn("업무 2", rp["summary"])
        self.assertIn("예약 3", rp["summary"])
        self.assertEqual(rp["card101PlanBadge"], "1/4 완료")
        self.assertIn("카나리 배포", rp["card101PlanMini"])
        self.assertEqual(rp["card101NestedSchedIds"], ["501", "502"])
        self.assertFalse(rp["card102HasPlanBadge"])
        self.assertEqual(rp["card102NestedSchedIds"], [])
        self.assertEqual(rp["unlinkedSchedIds"], ["503"])

        # Clicking nested task in #ktmBotPanel opens Task Detail Modal
        self.assertFalse(res["panelToTask"]["messengerOpen"])
        self.assertTrue(res["panelToTask"]["taskInspectorOpen"])
        self.assertEqual(res["panelToTask"]["taskId"], "101")

        # Clicking nested schedule in #ktmBotPanel opens Schedule Inspector
        self.assertFalse(res["panelToSched"]["messengerOpen"])
        self.assertTrue(res["panelToSched"]["schedInspectorOpen"])
        self.assertIn("카나리 배포 체크", res["panelToSched"]["schedInspectorText"])

        # English mode parity
        en = res["enTask101"]
        self.assertIn("Topic Room", en["roomLinkText"])
        self.assertIn("Working Plan Steps", en["planLbl"])
        self.assertEqual(en["planBadge"], "1/4 done")
        self.assertIn("Linked Schedules", en["schedLbl"])


if __name__ == "__main__":
    unittest.main()
