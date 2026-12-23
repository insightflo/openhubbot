"""Huly S8/S9 regression tests: saved views v2 and confirm-gated command palette."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_r1_and_r2_pure_helpers(html: str) -> str:
    start = html.index("// --- R1 UX Pure Helpers ---")
    end = html.index("// --- End R2 UX Pure Helpers ---", start)
    return html[start:end]


def _extract_js_function(html: str, name: str) -> str:
    """Extract one top-level JavaScript function by balancing braces."""
    start = html.index(f"function {name}(")
    brace_start = html.index("{", start)
    depth = 0
    quote: str | None = None
    escaped = False
    line_comment = False
    block_comment = False
    i = brace_start
    while i < len(html):
        ch = html[i]
        nxt = html[i + 1] if i + 1 < len(html) else ""
        if line_comment:
            if ch in "\r\n":
                line_comment = False
        elif block_comment:
            if ch == "*" and nxt == "/":
                block_comment = False
                i += 1
        elif quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        else:
            if ch == "/" and nxt == "/":
                line_comment = True
                i += 1
            elif ch == "/" and nxt == "*":
                block_comment = True
                i += 1
            elif ch in ("'", '"', "`"):
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return html[start : i + 1]
        i += 1
    raise AssertionError(f"Could not extract function {name}")


def _run_node_json(js_body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for JS logic tests")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}\n--- script tail ---\n{js_body[-3000:]}")
    return json.loads(proc.stdout)


# Minimal DOM/event implementation used to execute the real dashboard wiring in Node.
# It intentionally implements only the standard DOM surface used by the extracted code.
_FAKE_DOM_JS = r"""
class FakeTextNode {
 constructor(text, ownerDocument) {
  this.nodeType = 3;
  this.textContent = String(text == null ? '' : text);
  this.ownerDocument = ownerDocument;
  this.parentNode = null;
  this.isConnected = true;
 }
}
class FakeClassList {
 constructor(el) { this.el = el; }
 _set() { return new Set(String(this.el.className || '').split(/\s+/).filter(Boolean)); }
 _write(set) { this.el.className = [...set].join(' '); }
 add(...names) { const s = this._set(); for (const n of names) s.add(n); this._write(s); }
 remove(...names) { const s = this._set(); for (const n of names) s.delete(n); this._write(s); }
 toggle(name, force) {
  const s = this._set();
  const want = force === undefined ? !s.has(name) : Boolean(force);
  if (want) s.add(name); else s.delete(name);
  this._write(s);
  return want;
 }
 contains(name) { return this._set().has(name); }
}
class FakeElement {
 constructor(tag, ownerDocument) {
  this.nodeType = 1;
  this.tagName = String(tag || 'div').toUpperCase();
  this.ownerDocument = ownerDocument;
  this.parentNode = null;
  this.children = [];
  this._listeners = Object.create(null);
  this.attributes = Object.create(null);
  this.className = '';
  this.classList = new FakeClassList(this);
  this.dataset = {};
  this.style = {};
  this.hidden = false;
  this.open = false;
  this.value = '';
  this.checked = false;
  this.type = '';
  this.id = '';
  this.title = '';
  this.textContent = '';
  this.disabled = false;
  this.required = false;
  this.maxLength = 0;
  this.isConnected = true;
  this.focusCount = 0;
 }
 append(...nodes) {
  for (let node of nodes) {
   if (typeof node === 'string') node = new FakeTextNode(node, this.ownerDocument);
   if (!node) continue;
   node.parentNode = this;
   this.children.push(node);
   if (this.ownerDocument) this.ownerDocument._registerTree(node);
  }
 }
 appendChild(node) { this.append(node); return node; }
 replaceChildren(...nodes) {
  for (const child of this.children) if (this.ownerDocument) this.ownerDocument._unregisterTree(child);
  this.children = [];
  this.append(...nodes);
 }
 remove() {
  if (!this.parentNode) return;
  const idx = this.parentNode.children.indexOf(this);
  if (idx >= 0) this.parentNode.children.splice(idx, 1);
  if (this.ownerDocument) this.ownerDocument._unregisterTree(this);
  this.parentNode = null;
 }
 setAttribute(name, value) {
  const v = String(value);
  this.attributes[name] = v;
  if (name === 'class') this.className = v;
  if (name === 'id' && this.ownerDocument) { this.id = v; this.ownerDocument.elements.set(v, this); }
 }
 getAttribute(name) {
  if (Object.prototype.hasOwnProperty.call(this.attributes, name)) return this.attributes[name];
  if (name === 'id') return this.id || null;
  if (name === 'class') return this.className || null;
  if (name === 'type') return this.type || null;
  return null;
 }
 removeAttribute(name) { delete this.attributes[name]; }
 addEventListener(type, fn) {
  if (!this._listeners[type]) this._listeners[type] = [];
  this._listeners[type].push(fn);
 }
 removeEventListener(type, fn) {
  this._listeners[type] = (this._listeners[type] || []).filter(x => x !== fn);
 }
 dispatchEvent(event) {
  if (!event || !event.type) throw new Error('event.type required');
  if (!event.target) event.target = this;
  let node = this;
  while (node && !event.__stopped) {
   event.currentTarget = node;
   const listeners = (node._listeners && node._listeners[event.type]) || [];
   for (const fn of listeners.slice()) fn.call(node, event);
   node = node.parentNode;
  }
  return !event.defaultPrevented;
 }
 click() { this.dispatchEvent(makeFakeEvent('click', this, {})); }
 focus() { this.ownerDocument.activeElement = this; this.focusCount += 1; }
 blur() { if (this.ownerDocument.activeElement === this) this.ownerDocument.activeElement = null; }
 select() { this.selected = true; }
 scrollIntoView() {}
 getBoundingClientRect() { return { left: 0, top: 0, width: 100, height: 30 }; }
 showModal() { this.open = true; }
 close() {
  if (!this.open) return;
  this.open = false;
  this.dispatchEvent(makeFakeEvent('close', this, {}));
 }
 _walk(out) {
  for (const child of this.children) {
   if (child && child.nodeType === 1) {
    out.push(child);
    child._walk(out);
   }
  }
  return out;
 }
 matches(selector) {
  const sel = String(selector || '').trim();
  if (!sel) return false;
  if (sel === 'dialog[open]') return this.tagName === 'DIALOG' && this.open === true;
  const attrMatch = /^(?:(\w+))?\[([a-zA-Z0-9_-]+)(?:=['"]?([^'"\]]+)['"]?)?\]$/.exec(sel);
  if (attrMatch) {
   if (attrMatch[1] && this.tagName !== attrMatch[1].toUpperCase()) return false;
   const attr = attrMatch[1];
   if (attrMatch[3] !== undefined) return this.getAttribute(attr) === attrMatch[3] || this.dataset[attr.replace(/^data-/, '').replace(/-([a-z])/g, (_, c) => c.toUpperCase())] === attrMatch[3];
   return this.getAttribute(attr) != null;
  }
  if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
  if (sel.startsWith('#')) return this.id === sel.slice(1);
  return this.tagName === sel.toUpperCase();
 }
 closest(selector) {
  let node = this;
  while (node && node.nodeType === 1) {
   if (node.matches(selector)) return node;
   node = node.parentNode;
  }
  return null;
 }
 contains(node) {
  let cur = node;
  while (cur) {
   if (cur === this) return true;
   cur = cur.parentNode;
  }
  return false;
 }
 querySelectorAll(selector) {
  return this._walk([]).filter(node => node.matches(selector));
 }
 querySelector(selector) {
  return this.querySelectorAll(selector)[0] || null;
 }
}
class FakeDocument {
 constructor() {
  this.elements = new Map();
  this.activeElement = null;
  this.body = new FakeElement('body', this);
  this.documentElement = new FakeElement('html', this);
 }
 createElement(tag) { return new FakeElement(tag, this); }
 createElementNS(ns, tag) { return new FakeElement(tag, this); }
 createTextNode(text) { return new FakeTextNode(text, this); }
 getElementById(id) { return this.elements.get(String(id)) || null; }
 addElement(id, tag = 'div', parent = null) {
  const node = this.createElement(tag);
  node.id = id;
  this.elements.set(id, node);
  if (parent) parent.append(node);
  return node;
 }
 _registerTree(node) {
  if (!node) return;
  if (node.nodeType === 1 && node.id) this.elements.set(node.id, node);
  if (node.children) for (const child of node.children) this._registerTree(child);
 }
 _unregisterTree(node) {
  if (!node) return;
  if (node.nodeType === 1 && node.id && this.elements.get(node.id) === node) this.elements.delete(node.id);
  if (node.children) for (const child of node.children) this._unregisterTree(child);
 }
}
function makeFakeEvent(type, target, opts = {}) {
 const ev = {
  type,
  target,
  key: '',
  repeat: false,
  isComposing: false,
  keyCode: 0,
  defaultPrevented: false,
  __stopped: false,
  preventDefault() { this.defaultPrevented = true; },
  stopPropagation() { this.__stopped = true; },
  stopImmediatePropagation() { this.__stopped = true; },
 };
 Object.assign(ev, opts);
 if (!ev.target) ev.target = target;
 return ev;
}
function makeMemoryStorage(seed = {}) {
 const map = new Map(Object.entries(seed));
 return {
  get length() { return map.size; },
  key(i) { return [...map.keys()][i] || null; },
  getItem(k) { return map.has(String(k)) ? map.get(String(k)) : null; },
  setItem(k, v) { map.set(String(k), String(v)); },
  removeItem(k) { map.delete(String(k)); },
  clear() { map.clear(); },
  _map: map,
 };
}
"""


class SavedViewsPaletteStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_security_script_count_and_kubai_slice_preserved(self) -> None:
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function", "state.peers"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.html)
        scripts = _extract_scripts(self.html)
        self.assertEqual(len(scripts), 2)
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required")
        for idx, script in enumerate(scripts):
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                fh.write(script)
                fh.flush()
                proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, f"script[{idx}] node --check failed: {proc.stderr}")

        c_start = self.html.index("function buildCommandPaletteCatalog()")
        c_end = self.html.index("const segs =", c_start)
        self.assertIn("createKubaiIcon(item.kubIcon", self.html[c_start:c_end])

    def test_s8_dom_contract_and_localized_density_save_view_controls(self) -> None:
        sv = self.html.index('id="boardSavedViewsBar"')
        ba = self.html.index('id="boardAnalyticsStrip"')
        bf = self.html.index('id="boardFilters"')
        bg = self.html.index('id="boardGroupBy"')
        self.assertLess(sv, ba)
        self.assertLess(ba, bf)
        self.assertLess(bf, bg)

        density_match = re.search(r'<button\b[^>]*id="boardDensityBtn"[^>]*>', self.html)
        self.assertIsNotNone(density_match)
        density_tag = density_match.group(0)
        self.assertIn('type="button"', density_tag)
        self.assertIn('aria-pressed="false"', density_tag)
        self.assertIn('aria-label=', density_tag)
        density_start = density_match.start()
        density_end = self.html.index("</button>", density_start)
        density_block = self.html[density_start:density_end]
        self.assertIn('class="kub-ico-slot"', density_block)
        self.assertIn('class="kub-lbl"', density_block)
        self.assertNotRegex(density_block, r"[\U0001F300-\U0001FAFF☀☑⌨⏳👀✅]")
        self.assertLess(bg, density_start, "#boardDensityBtn must be a sibling after #boardGroupBy")

        self.assertIn(".board-save-view-form input[type=\"text\"]{width:148px", self.html)
        self.assertIn("includeCb.id = 'boardSaveIncludeLayout'", self.html)
        self.assertIn("t('레이아웃 포함', 'Include layout')", self.html)
        self.assertIn("form.addEventListener('keydown'", self.html)
        self.assertIn("boardSaveViewDraftName = inp.value", self.html)
        self.assertIn("boardSaveViewIncludeLayout = includeCb.checked", self.html)
        self.assertIn("const layout = includeCb.checked ? currentBoardLayoutSnapshot() : null", self.html)

        group_fn = _extract_js_function(self.html, "syncBoardGroupByUi")
        self.assertIn("if (barEl) barEl.hidden = false;", group_fn)
        self.assertIn("if (labelEl) labelEl.hidden = groupingHidden;", group_fn)
        self.assertIn("if (groupEl) groupEl.hidden = groupingHidden;", group_fn)
        self.assertNotIn("barEl.hidden = groupingHidden", group_fn)

    def test_s9_static_confirm_gate_escape_and_navigation_contract(self) -> None:
        palette_start = self.html.index("let cmdPaletteActiveIdx = 0;")
        palette_end = self.html.index("if ($('shortcutDialogClose')) $('shortcutDialogClose').addEventListener", palette_start)
        block = self.html[palette_start:palette_end]
        for needle in (
            "let cmdPalettePendingConfirm = null;",
            "function getCommandPaletteRegistry(ctx)",
            "function filterCommandPaletteRegistryEntries(entries, ctx)",
            "for (const key of ['boardOpen', 'roomOpen', 'hasSelection'])",
            "event.repeat || event.isComposing || event.keyCode === 229",
            "target.id === 'cmdPaletteCancelConfirmBtn' || target.id === 'cmdPaletteConfirmBtn'",
            "if (source === 'enter-input') commitCommandPalettePendingConfirm();",
            "if (item.id === 'qcmd:dm')",
            "resolveQuickCommandDmTarget(payload.botQuery)",
            "cmdPalettePendingConfirm = null;",
            "$('cmdPaletteDialog').addEventListener('keydown', event => handleCommandPaletteKeydown(event));",
            "$('cmdPaletteDialog').addEventListener('cancel', event => { handleCommandPaletteEscapeDecision(event); });",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, block)
        self.assertIn("run: () => { openMessengerRoom(targetRoom); },", block)
        self.assertNotIn("submitApprovalDecision", block)

        dialog_start = self.html.index('<dialog id="cmdPaletteDialog"')
        dialog_end = self.html.index("</dialog>", dialog_start)
        dialog_block = self.html[dialog_start:dialog_end]
        for required in ("cmdPaletteConfirmBar", "cmdPaletteConfirmText", "cmdPaletteConfirmBtn", "cmdPaletteCancelConfirmBtn"):
            self.assertIn(f'id="{required}"', dialog_block)
        self.assertNotRegex(dialog_block, r"[\U0001F300-\U0001FAFF☀☑⌨⏳👀✅]")
        self.assertIn("↑↓ 이동 · Enter 실행/확인 · Esc 확인 취소/닫기", dialog_block)

        capture_anchor = self.html.index("closeHubBotStalledPopover(true);", self.html.index("hubbotNeedsYouStalledBtn"))
        capture_start = self.html.rindex("document.addEventListener('keydown', event => {", 0, capture_anchor)
        capture_block = self.html[capture_start : capture_start + 700]
        self.assertIn("cmdPaletteDialog", capture_block)
        self.assertIn("contains(event.target)", capture_block)


class SavedViewsDynamicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.helpers = _extract_r1_and_r2_pure_helpers(cls.html)

    def _build_s8_script(self) -> str:
        html = self.html
        board_start = html.index("let boardOpen = location.pathname.startsWith('/board')")
        board_end = html.index("async function moveTaskStatus(", board_start)
        board_block = html[board_start:board_end]
        sync_group_fn = _extract_js_function(html, "syncBoardGroupByUi")
        saved_views_fn = _extract_js_function(html, "renderBoardSavedViewsBar")
        list_table_fn = _extract_js_function(html, "renderBoardListTable")
        density_listener = "if ($('boardDensityBtn')) $('boardDensityBtn').addEventListener('click', () => setBoardDensity(boardDensity === 'compact' ? 'comfortable' : 'compact'));"
        self.assertIn(density_listener, html)
        palette_start = html.index("let cmdPaletteActiveIdx = 0;")
        palette_end = html.index("if ($('shortcutDialogClose')) $('shortcutDialogClose').addEventListener", palette_start)
        palette_block = html[palette_start:palette_end]
        palette_helpers = "\n".join(
            _extract_js_function(html, name)
            for name in (
                "fuzzyMatchScore",
                "filterCommandPaletteItems",
                "parseQuickCommandInput",
                "createRecentCommandsStore",
                "splitHighlightSegments",
            )
        )

        seed = [
            {
                "id": "legacy-v1",
                "name": "Legacy v1",
                "v": 1,
                "filters": {"search": "legacy", "high": True, "unassigned": False, "hideDone": False, "assignee": "", "status": "review"},
            },
            {
                "id": "seed-v2",
                "name": "Seed v2",
                "v": 2,
                "query": {"search": "seed", "high": False, "unassigned": True, "hideDone": True, "assignee": "", "status": "queued"},
                "filters": {"search": "ignored-fallback", "high": False, "unassigned": False, "hideDone": False, "assignee": "", "status": ""},
                "layout": {"viewMode": "timeline", "sortKey": "priority", "sortDir": "asc", "groupBy": "assignee", "density": "compact"},
            },
        ]

        prelude = _FAKE_DOM_JS + r"""
const document = new FakeDocument();
const localStorage = makeMemoryStorage();
const location = { pathname: '/board', hash: '#board' };
const rafQueue = [];
function requestAnimationFrame(fn) { rafQueue.push(fn); return rafQueue.length; }
function t(ko, en) { return String(ko); }
function text(v) { return String(v == null ? '' : v); }
function el(tag, className, content) { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = text(content); return node; }
const $ = id => document.getElementById(id);
function showToast() {}
function displayName(id) { return String(id || ''); }
function botPeers() { return []; }
function peerLabel(bot) { return String((bot && (bot.alias || bot.id)) || ''); }
function colorForEndpoint() { return ''; }
function renderBoardAnalyticsStrip() {}
function syncBoardMultiFilterUi() {}
function markOnboardingMilestone() {}
function closeTaskInspector() {}
function closeBoardExportMenu() {}
function renderTopology() {}
function updateWorkingLight() {}
function refreshTopologyActivityInPlace() {}
function refreshOpenHostPopover() {}
function renderMessengerIfOpen() {}
function renderMessengerWorkBar() {}
function peerActivity() { return { state: 'online' }; }
function online() { return true; }
function renderBoardBulkBar() {}
function filterBoardTasksWithStatus(tasks) { return Array.isArray(tasks) ? tasks : []; }
function applyBoardMultiFilter(tasks) { return Array.isArray(tasks) ? tasks : []; }
function messengerMessagePool() { return []; }
function buildRoomIndex() { return {}; }
function roomRawMessages() { return []; }
function unreadForMe() { return []; }
function roomConfig(id) { return { id, name: id, members: [], isTaskRoom: false }; }
function boardTasks() { return displayed.tasks; }
function taskStatusLabel(status) { return String(status || ''); }
const boardMultiFilterCriteria = { status: 'all', priority: 'all', assignee: 'all', age: 'all', hasChecklist: 'all' };
const displayed = { tasks: [], approvals: [] };
let boardGroupBy = 'status';
let activeRoomId = 'direct:alpha-bot';
let theme = 'dark';
const customRooms = [];
const bar = document.addElement('boardSavedViewsBar');
document.addElement('boardSearch', 'input');
document.addElement('boardListTable', 'table');
document.addElement('boardSpace');
document.addElement('boardGroupBar');
document.addElement('boardGroupLabel');
const groupByEl = document.addElement('boardGroupBy');
for (const mode of ['status', 'priority', 'assignee']) {
 const btn = document.createElement('button');
 btn.type = 'button';
 btn.setAttribute('data-group-by', mode);
 btn.dataset.groupBy = mode;
 groupByEl.append(btn);
}
const densityBtn = document.addElement('boardDensityBtn', 'button');
densityBtn.type = 'button';
densityBtn.setAttribute('aria-pressed', 'false');
const densityLabel = document.createElement('span');
densityLabel.className = 'kub-lbl';
densityBtn.append(densityLabel);
function clipText(v, max) { const s = text(v); return s.length > max ? s.slice(0, Math.max(1, max - 1)) + '…' : s; }
function createKubaiIcon(name) { const node = document.createElement('span'); node.className = 'fake-kub-icon fake-kub-' + String(name || 'x'); return node; }
const cmdPaletteDialog = document.addElement('cmdPaletteDialog', 'dialog');
const cmdPaletteInput = document.addElement('cmdPaletteInput', 'input', cmdPaletteDialog);
cmdPaletteInput.type = 'search';
document.addElement('cmdPaletteList', 'div', cmdPaletteDialog);
const cmdPaletteConfirmBar = document.addElement('cmdPaletteConfirmBar', 'div', cmdPaletteDialog);
cmdPaletteConfirmBar.hidden = true;
document.addElement('cmdPaletteConfirmText', 'span', cmdPaletteConfirmBar);
const cmdPaletteConfirmBtn = document.addElement('cmdPaletteConfirmBtn', 'button', cmdPaletteConfirmBar);
cmdPaletteConfirmBtn.type = 'button';
const cmdPaletteCancelConfirmBtn = document.addElement('cmdPaletteCancelConfirmBtn', 'button', cmdPaletteConfirmBar);
cmdPaletteCancelConfirmBtn.type = 'button';
document.addElement('cmdPaletteCount', 'span', cmdPaletteDialog);
document.addElement('cmdPaletteBtn', 'button');
document.addElement('messengerDialog', 'dialog');
document.addElement('themeToggle', 'button');
"""
        seed_js = (
            "localStorage.setItem('peers_bridge.boardSavedViews', " + json.dumps(json.dumps(seed)) + ");\n"
            + "localStorage.setItem('peers_bridge.boardListSort', '{\"key\":\"priority\",\"dir\":\"asc\"}');\n"
            + "localStorage.setItem('peers_bridge.boardDensity', 'compact');\n"
        )

        scenario = r"""
function renderBoard() {
 renderBoardSavedViewsBar();
 syncBoardGroupByUi();
 syncBoardDensityUi();
}
function fire(type, node, opts = {}) { node.dispatchEvent(makeFakeEvent(type, node, opts)); }
function chipByText(label) {
 return ($('boardSavedViewsBar').querySelectorAll('.board-view-chip') || []).find(btn => btn.textContent === label) || null;
}
const out = {};
out.bootPersistence = {
 sort: { key: boardListSort.key, dir: boardListSort.dir },
 density: boardDensity,
};
const initial = boardSavedViewsStore.list();
const legacy = initial.find(x => x.id === 'legacy-v1');
const seeded = initial.find(x => x.id === 'seed-v2');
out.mixedRoundTrip = {
 len: initial.length,
 legacyV: legacy && legacy.v,
 legacyLayout: legacy && legacy.layout,
 legacyQuery: legacy && legacy.query,
 legacyFiltersCopy: legacy && legacy.filters,
 seededV: seeded && seeded.v,
 seededLayout: seeded && seeded.layout,
 seededUsedQueryNotFilters: seeded && seeded.query.search,
};
const direct = boardSavedViewsStore.save('Direct v2', { search: 'direct', high: false, unassigned: false, hideDone: false, assignee: '', status: 'done' }, { viewMode: 'list', sortKey: 'title', sortDir: 'asc', groupBy: 'priority', density: 'compact' });
boardSavedViewsStore.remove('seed-v2');
const rawAfterRemove = JSON.parse(localStorage.getItem('peers_bridge.boardSavedViews') || '[]');
const rawLegacy = rawAfterRemove.find(x => x.id === 'legacy-v1');
const rawDirect = rawAfterRemove.find(x => x.id === (direct && direct.id));
out.writeRoundTrip = {
 directV: direct && direct.v,
 directLayout: direct && direct.layout,
 rawLegacyLayout: rawLegacy && rawLegacy.layout,
 rawLegacyHasLayout: rawLegacy ? Object.prototype.hasOwnProperty.call(rawLegacy, 'layout') : false,
 rawLegacyV: rawLegacy && rawLegacy.v,
 rawDirectLayout: rawDirect && rawDirect.layout,
};
// Start the UI scenario from custom views only after clearing storage.
localStorage.setItem('peers_bridge.boardSavedViews', '[]');
renderBoardSavedViewsBar();
out.initialUi = {
 builtinChips: $('boardSavedViewsBar').querySelectorAll('.board-view-chip').length,
 hasSaveButton: Boolean($('boardSaveViewBtn')),
};
$('boardSaveViewBtn').click();
const form1 = $('boardSaveViewForm');
const name1 = form1.querySelector('input');
const include1 = $('boardSaveIncludeLayout');
name1.value = 'Layout View';
fire('input', name1);
include1.checked = false;
fire('change', include1);
// Simulate the SSE-triggered re-render which must not destroy the draft or unchecked layout choice.
renderBoardSavedViewsBar();
const form2 = $('boardSaveViewForm');
const name2 = form2.querySelector('input');
const include2 = $('boardSaveIncludeLayout');
out.draftPreserved = {
 open: Boolean(form2),
 name: name2 && name2.value,
 includeChecked: include2 && include2.checked,
};
// Re-include layout, then save a v2 view while every layout field is non-default.
include2.checked = true;
fire('change', include2);
boardSearchQuery = 'alpha';
boardHighOnly = true;
boardUnassignedOnly = false;
boardHideDone = true;
boardAssigneeFilter = 'alpha-bot';
boardStatusFilter = 'review';
boardViewMode = 'list';
boardListSort = { key: 'title', dir: 'asc' };
boardGroupBy = 'priority';
boardDensity = 'compact';
fire('submit', form2);
const savedRows = JSON.parse(localStorage.getItem('peers_bridge.boardSavedViews') || '[]');
const savedRow = savedRows.find(x => x.name === 'Layout View');
out.savedV2 = savedRow;
// Move every query and layout field away from the saved snapshot.
boardSearchQuery = '';
boardHighOnly = false;
boardUnassignedOnly = true;
boardHideDone = false;
boardAssigneeFilter = '';
boardStatusFilter = '';
boardViewMode = 'board';
boardListSort = { key: 'updated', dir: 'desc' };
boardGroupBy = 'status';
boardDensity = 'comfortable';
renderBoardSavedViewsBar();
const chip = chipByText('Layout View');
out.beforeChip = { found: Boolean(chip), aria: chip && chip.getAttribute('aria-pressed') };
chip.click();
const activeChip = chipByText('Layout View');
out.afterChip = {
 query: currentBoardFilterSnapshot(),
 layout: currentBoardLayoutSnapshot(),
 aria: activeChip && activeChip.getAttribute('aria-pressed'),
 activeWrap: activeChip && activeChip.parentNode && activeChip.parentNode.className,
 storedSort: JSON.parse(localStorage.getItem('peers_bridge.boardListSort') || 'null'),
 storedDensity: localStorage.getItem('peers_bridge.boardDensity'),
 storedViewMode: localStorage.getItem('peers_bridge.boardViewMode'),
 storedLegacyView: localStorage.getItem('peers_bridge.boardView'),
};
const layoutBeforeBuiltin = currentBoardLayoutSnapshot();
const builtinAll = $('boardSavedViewsBar').querySelectorAll('.board-view-chip')[0];
builtinAll.click();
out.builtinClick = {
 firstLabel: builtinAll.textContent,
 query: currentBoardFilterSnapshot(),
 layout: currentBoardLayoutSnapshot(),
 layoutBefore: layoutBeforeBuiltin,
 activeAria: builtinAll.getAttribute('aria-pressed'),
};
// Exercise the real density click listener in all three board view modes.
out.densityModes = [];
for (const mode of ['board', 'list', 'timeline']) {
 boardViewMode = mode;
 boardDensity = 'comfortable';
 syncBoardDensityUi();
 syncBoardGroupByUi();
 const before = {
  barHidden: $('boardGroupBar').hidden,
  groupHidden: $('boardGroupBy').hidden,
  labelHidden: $('boardGroupLabel').hidden,
  btnHidden: $('boardDensityBtn').hidden,
 };
 $('boardDensityBtn').click();
 out.densityModes.push({
  mode,
  before,
  afterDensity: boardDensity,
  aria: $('boardDensityBtn').getAttribute('aria-pressed'),
  compactClass: $('boardSpace').classList.contains('is-board-compact'),
  stored: localStorage.getItem('peers_bridge.boardDensity'),
 });
}
localStorage.setItem('peers_bridge.boardSavedViews', '[]');
const densityQuery = { search: 'density-hit', high: false, unassigned: false, hideDone: false, assignee: '', status: '' };
boardSavedViewsStore.save('Density Layout', densityQuery, { viewMode: 'board', sortKey: 'updated', sortDir: 'desc', groupBy: 'status', density: 'comfortable' });
boardSavedViewsStore.save('Density Query', densityQuery, null);
boardSearchQuery = 'density-hit';
boardHighOnly = false;
boardUnassignedOnly = false;
boardHideDone = false;
boardAssigneeFilter = '';
boardStatusFilter = '';
boardViewMode = 'board';
boardListSort = { key: 'updated', dir: 'desc' };
boardGroupBy = 'status';
boardDensity = 'comfortable';
renderBoardSavedViewsBar();
function densityChipState() {
 const layoutChip = chipByText('Density Layout');
 const queryChip = chipByText('Density Query');
 return {
  density: boardDensity,
  layoutAria: layoutChip && layoutChip.getAttribute('aria-pressed'),
  layoutActive: Boolean(layoutChip && layoutChip.parentNode && layoutChip.parentNode.classList.contains('active')),
  queryAria: queryChip && queryChip.getAttribute('aria-pressed'),
  queryActive: Boolean(queryChip && queryChip.parentNode && queryChip.parentNode.classList.contains('active')),
 };
}
function runPaletteDensityCommand() {
 boardOpen = true;
 openCommandPalette();
 const idx = cmdPaletteItems.findIndex(x => x.id === 'act:toggle-board-density');
 if (idx < 0) throw new Error('palette density command unavailable');
 cmdPaletteActiveIdx = idx;
 syncCommandPaletteActiveDom();
 $('cmdPaletteInput').dispatchEvent(makeFakeEvent('keydown', $('cmdPaletteInput'), { key: 'Enter' }));
}
out.densityChipSync = { initial: densityChipState(), buttonAway: null, buttonBack: null, paletteAway: null, paletteBack: null };
$('boardDensityBtn').click();
out.densityChipSync.buttonAway = densityChipState();
$('boardDensityBtn').click();
out.densityChipSync.buttonBack = densityChipState();
runPaletteDensityCommand();
out.densityChipSync.paletteAway = densityChipState();
runPaletteDensityCommand();
out.densityChipSync.paletteBack = densityChipState();

// Real table header clicks persist boardListSort.
localStorage.removeItem('peers_bridge.boardListSort');
boardListSort = { key: 'updated', dir: 'desc' };
renderBoardListTable([], new Map(), 0);
const sortButtons = $('boardListTable').querySelectorAll('.board-sort-btn');
sortButtons[0].click();
const afterTitleAsc = { sort: { key: boardListSort.key, dir: boardListSort.dir }, stored: JSON.parse(localStorage.getItem('peers_bridge.boardListSort') || 'null') };
sortButtons[0].click();
const afterTitleDesc = { sort: { key: boardListSort.key, dir: boardListSort.dir }, stored: JSON.parse(localStorage.getItem('peers_bridge.boardListSort') || 'null') };
sortButtons[1].click();
out.headerSortPersistence = {
 buttonCount: sortButtons.length,
 afterTitleAsc,
 afterTitleDesc,
 afterStatus: { sort: { key: boardListSort.key, dir: boardListSort.dir }, stored: JSON.parse(localStorage.getItem('peers_bridge.boardListSort') || 'null') },
};
console.log(JSON.stringify(out));
"""
        return prelude + seed_js + self.helpers + "\n" + board_block + "\n" + sync_group_fn + "\n" + saved_views_fn + "\n" + list_table_fn + "\n" + density_listener + "\n" + palette_helpers + "\n" + palette_block + "\n" + scenario

    def test_s8_mixed_roundtrip_real_chip_restore_builtin_density_and_draft(self) -> None:
        res = _run_node_json(self._build_s8_script())

        mixed = res["mixedRoundTrip"]
        self.assertEqual(mixed["len"], 2)
        self.assertEqual(mixed["legacyV"], 1)
        self.assertIsNone(mixed["legacyLayout"])
        self.assertEqual(mixed["legacyQuery"]["search"], "legacy")
        self.assertEqual(mixed["legacyQuery"]["status"], "review")
        self.assertEqual(mixed["legacyFiltersCopy"], mixed["legacyQuery"])
        self.assertEqual(mixed["seededV"], 2)
        self.assertEqual(mixed["seededUsedQueryNotFilters"], "seed")
        self.assertEqual(
            mixed["seededLayout"],
            {"viewMode": "timeline", "sortKey": "priority", "sortDir": "asc", "groupBy": "assignee", "density": "compact"},
        )

        write_rt = res["writeRoundTrip"]
        self.assertEqual(write_rt["directV"], 2)
        self.assertEqual(
            write_rt["directLayout"],
            {"viewMode": "list", "sortKey": "title", "sortDir": "asc", "groupBy": "priority", "density": "compact"},
        )
        self.assertEqual(write_rt["rawLegacyV"], 1)
        self.assertTrue(write_rt["rawLegacyHasLayout"])
        self.assertIsNone(write_rt["rawLegacyLayout"])
        self.assertEqual(write_rt["rawDirectLayout"], write_rt["directLayout"])

        self.assertGreaterEqual(res["initialUi"]["builtinChips"], 4)
        self.assertTrue(res["initialUi"]["hasSaveButton"])
        self.assertEqual(res["draftPreserved"], {"open": True, "name": "Layout View", "includeChecked": False})

        saved = res["savedV2"]
        self.assertIsNotNone(saved)
        self.assertEqual(saved["v"], 2)
        self.assertEqual(
            saved["query"],
            {"search": "alpha", "high": True, "unassigned": False, "hideDone": True, "assignee": "alpha-bot", "status": "review"},
        )
        self.assertEqual(saved["filters"], saved["query"])
        self.assertEqual(
            saved["layout"],
            {"viewMode": "list", "sortKey": "title", "sortDir": "asc", "groupBy": "priority", "density": "compact"},
        )

        self.assertTrue(res["beforeChip"]["found"])
        after = res["afterChip"]
        self.assertEqual(after["query"], saved["query"])
        self.assertEqual(after["layout"], saved["layout"])
        self.assertEqual(after["aria"], "true")
        self.assertIn("active", after["activeWrap"])
        self.assertEqual(after["storedSort"], {"key": "title", "dir": "asc"})
        self.assertEqual(after["storedDensity"], "compact")
        self.assertEqual(after["storedViewMode"], "list")
        self.assertEqual(after["storedLegacyView"], "list")

        builtin = res["builtinClick"]
        self.assertEqual(builtin["firstLabel"], "전체")
        self.assertEqual(
            builtin["query"],
            {"search": "", "high": False, "unassigned": False, "hideDone": False, "assignee": "", "status": ""},
        )
        self.assertEqual(builtin["layout"], builtin["layoutBefore"])
        self.assertEqual(builtin["layout"], saved["layout"])

        self.assertEqual(res["bootPersistence"], {"sort": {"key": "priority", "dir": "asc"}, "density": "compact"})

        header_sort = res["headerSortPersistence"]
        self.assertEqual(header_sort["buttonCount"], 5)
        self.assertEqual(header_sort["afterTitleAsc"], {"sort": {"key": "title", "dir": "asc"}, "stored": {"key": "title", "dir": "asc"}})
        self.assertEqual(header_sort["afterTitleDesc"], {"sort": {"key": "title", "dir": "desc"}, "stored": {"key": "title", "dir": "desc"}})
        self.assertEqual(header_sort["afterStatus"], {"sort": {"key": "status", "dir": "desc"}, "stored": {"key": "status", "dir": "desc"}})

        density_sync = res["densityChipSync"]
        expected_on = {"density": "comfortable", "layoutAria": "true", "layoutActive": True, "queryAria": "true", "queryActive": True}
        expected_off = {"density": "compact", "layoutAria": "false", "layoutActive": False, "queryAria": "true", "queryActive": True}
        self.assertEqual(density_sync["initial"], expected_on)
        self.assertEqual(density_sync["buttonAway"], expected_off)
        self.assertEqual(density_sync["buttonBack"], expected_on)
        self.assertEqual(density_sync["paletteAway"], expected_off)
        self.assertEqual(density_sync["paletteBack"], expected_on)

        self.assertEqual(len(res["densityModes"]), 3)
        for row in res["densityModes"]:
            with self.subTest(density_mode=row["mode"]):
                self.assertFalse(row["before"]["barHidden"])
                self.assertFalse(row["before"]["btnHidden"])
                self.assertEqual(row["before"]["groupHidden"], row["mode"] != "board")
                self.assertEqual(row["before"]["labelHidden"], row["mode"] != "board")
                self.assertEqual(row["afterDensity"], "compact")
                self.assertEqual(row["aria"], "true")
                self.assertTrue(row["compactClass"])
                self.assertEqual(row["stored"], "compact")


class CommandPaletteDynamicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def _build_palette_script(self) -> str:
        html = self.html
        palette_start = html.index("let cmdPaletteActiveIdx = 0;")
        palette_end = html.index("if ($('shortcutDialogClose')) $('shortcutDialogClose').addEventListener", palette_start)
        palette_block = html[palette_start:palette_end]
        helper_names = (
            "fuzzyMatchScore",
            "filterCommandPaletteItems",
            "parseQuickCommandInput",
            "createRecentCommandsStore",
            "splitHighlightSegments",
            "resolveCanonicalApprovalRoomId",
        )
        helpers = "\n".join(_extract_js_function(html, name) for name in helper_names)

        prelude = _FAKE_DOM_JS + r"""
const document = new FakeDocument();
const localStorage = makeMemoryStorage();
const rafQueue = [];
function requestAnimationFrame(fn) { rafQueue.push(fn); return rafQueue.length; }
function t(ko, en) { return String(ko); }
function text(v) { return String(v == null ? '' : v); }
function clipText(v, max) { const s = text(v); return s.length > max ? s.slice(0, Math.max(1, max - 1)) + '…' : s; }
function el(tag, className, content) { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = text(content); return node; }
function createKubaiIcon(name, opts = {}) { const node = document.createElement('span'); node.className = 'fake-kub-icon fake-kub-' + String(name || 'x'); return node; }
const $ = id => document.getElementById(id);
const window = { innerWidth: 1024 };
const runQuick = [];
const navCalls = [];
const approvalDecisionCalls = [];
const actionCalls = [];
const bots = [
 { id: 'alpha-bot', alias: 'AlphaBot', role: 'bot', online: true },
 { id: 'beta-bot', alias: 'BetaBot', role: 'bot', online: true },
];
let activeRoomId = 'direct:alpha-bot';
let boardOpen = false;
let scheduleOpen = false;
let theme = 'dark';
let boardDensity = 'comfortable';
const selectedTaskIds = { size: 0 };
let customRooms = [];
const displayed = {
 approvals: [{ id: 77, title: 'Deploy approval', status: 'pending', requester_id: 'alpha-bot', source_room_id: 'direct:alpha-bot' }],
 tasks: [{ id: 9, title: 'Investigate flaky test', status: 'review', priority: 'high', assignees: ['alpha-bot'] }],
};
function botPeers() { return bots; }
function messengerMessagePool() { return []; }
function buildRoomIndex() { return {}; }
function roomRawMessages() { return []; }
function unreadForMe() { return []; }
function roomConfig(id) { return { id, name: id, members: bots.map(x => x.id), isTaskRoom: false }; }
function displayName(id) { const bot = bots.find(x => x.id === id); return bot ? (bot.alias || bot.id) : String(id || ''); }
function peerLabel(bot) { return String((bot && (bot.alias || bot.id)) || ''); }
function peerActivity() { return { state: 'online' }; }
function online() { return true; }
function boardTasks() { return displayed.tasks; }
function taskStatusLabel(status) { return String(status || ''); }
function firstUnreadRoomId() { return ''; }
function focusBoardTask(id) { actionCalls.push(['focusBoardTask', id]); }
function setBoardMode(v) { boardOpen = Boolean(v); actionCalls.push(['setBoardMode', boardOpen]); }
function openTaskDialog() { actionCalls.push(['openTaskDialog']); }
function showGroupEditor() { actionCalls.push(['showGroupEditor']); }
function setScheduleMode(v) { scheduleOpen = Boolean(v); actionCalls.push(['setScheduleMode', scheduleOpen]); }
function openRegisterModal() { actionCalls.push(['openRegisterModal']); }
async function refresh() { actionCalls.push(['refresh']); }
function showToast() { toastCalls.push([...arguments].map(x => String(x)).join('|')); }
function openGlobalSearch() { $('globalSearchDialog').open = true; actionCalls.push(['openGlobalSearch']); }
function revealThemeChange() { actionCalls.push(['revealThemeChange']); }
function resetBoardFilters() { actionCalls.push(['resetBoardFilters']); }
function setBoardDensity(next) { boardDensity = next; actionCalls.push(['setBoardDensity', next]); }
function markOnboardingMilestone() {}
const toastCalls = [];
function runQuickPaletteCommand(cmd, resolvedTargetId) {
 const dlg = $('cmdPaletteDialog');
 runQuick.push({ type: cmd.type, title: cmd.title || '', botQuery: cmd.botQuery || '', message: cmd.message || '', resolvedTargetId: resolvedTargetId || null, dialogOpenAtRun: Boolean(dlg && dlg.open) });
}
function openMessengerRoom(id) { navCalls.push(String(id || '')); }
function submitApprovalDecision() { approvalDecisionCalls.push([...arguments]); }
const cmdPaletteDialog = document.addElement('cmdPaletteDialog', 'dialog');
const cmdInput = document.addElement('cmdPaletteInput', 'input', cmdPaletteDialog);
cmdInput.type = 'search';
const cmdList = document.addElement('cmdPaletteList', 'div', cmdPaletteDialog);
const confirmBar = document.addElement('cmdPaletteConfirmBar', 'div', cmdPaletteDialog);
confirmBar.hidden = true;
document.addElement('cmdPaletteConfirmText', 'span', confirmBar);
const confirmBtn = document.addElement('cmdPaletteConfirmBtn', 'button', confirmBar);
confirmBtn.type = 'button';
const cancelBtn = document.addElement('cmdPaletteCancelConfirmBtn', 'button', confirmBar);
cancelBtn.type = 'button';
document.addElement('cmdPaletteCount', 'span', cmdPaletteDialog);
document.addElement('cmdPaletteBtn', 'button');
document.addElement('messengerDialog', 'dialog');
document.addElement('globalSearchDialog', 'dialog');
document.addElement('themeToggle', 'button');
"""

        scenario = r"""
function fireInput(node) { node.dispatchEvent(makeFakeEvent('input', node, {})); }
function key(node, keyName, opts = {}) {
 const ev = makeFakeEvent('keydown', node, Object.assign({ key: keyName }, opts));
 node.dispatchEvent(ev);
 return ev;
}
function rows() { return $('cmdPaletteList').querySelectorAll('.cmd-palette-item'); }
function resetHarness() {
 if ($('cmdPaletteDialog').open) closeCommandPalette(false);
 invalidateCommandPalettePendingConfirm();
 $('cmdPaletteInput').value = '';
 $('messengerDialog').open = false;
 $('globalSearchDialog').open = false;
 runQuick.length = 0;
 navCalls.length = 0;
 approvalDecisionCalls.length = 0;
 actionCalls.length = 0;
 toastCalls.length = 0;
 localStorage.removeItem('peers_bridge.cmdRecent');
 activeRoomId = 'direct:alpha-bot';
 selectedTaskIds.size = 0;
 boardOpen = false;
 scheduleOpen = false;
 bots[0].id = 'alpha-bot';
 bots[0].alias = 'AlphaBot';
}
function openWithQuery(query) {
 openCommandPalette();
 $('cmdPaletteInput').value = query;
 fireInput($('cmdPaletteInput'));
}
function armQuick(query) {
 openWithQuery(query);
 key($('cmdPaletteInput'), 'Enter');
}
const out = {};

// Declarative requires filtering: remembered room + selection do not make closed surfaces available.
resetHarness();
activeRoomId = 'direct:alpha-bot';
selectedTaskIds.size = 3;
boardOpen = false;
$('messengerDialog').open = false;
const closedCtx = getCommandPaletteContext();
const probeEntries = filterCommandPaletteRegistryEntries([
 { id: 'probe:board', requires: { boardOpen: true } },
 { id: 'probe:room', requires: { roomOpen: true } },
 { id: 'probe:selection', requires: { hasSelection: true } },
 { id: 'probe:open' },
], closedCtx).map(x => x.id);
const catalogClosed = buildCommandPaletteCatalog().map(x => x.id);
boardOpen = true;
const catalogBoardOpen = buildCommandPaletteCatalog().map(x => x.id);
boardOpen = false;
$('messengerDialog').open = true;
const openRoomCtx = getCommandPaletteContext();
$('messengerDialog').open = false;
out.requiresFiltering = {
 closedCtx,
 probeEntries,
 closedHasDensity: catalogClosed.includes('act:toggle-board-density'),
 closedHasReset: catalogClosed.includes('act:reset-board-filters'),
 openHasDensity: catalogBoardOpen.includes('act:toggle-board-density'),
 openHasReset: catalogBoardOpen.includes('act:reset-board-filters'),
 openRoomCtx,
};

// qcmd:task — arm does not execute; repeat/IME cannot commit; fresh second Enter executes exactly once.
resetHarness();
openWithQuery('> task: Ship release');
out.quickTaskMeta = {
 destructive: cmdPaletteItems[0] && cmdPaletteItems[0].destructive,
 isQuickCmd: cmdPaletteItems[0] && cmdPaletteItems[0].isQuickCmd,
 frozenTarget: cmdPaletteItems[0] && Object.isFrozen(cmdPaletteItems[0].resolvedTarget),
 payloadWritable: cmdPaletteItems[0] ? Object.getOwnPropertyDescriptor(cmdPaletteItems[0], 'payloadKey').writable : true,
 confirmPrompt: cmdPaletteItems[0] && cmdPaletteItems[0].confirmPrompt,
};
key($('cmdPaletteInput'), 'Enter');
out.taskArm = {
 calls: runQuick.length,
 barHidden: $('cmdPaletteConfirmBar').hidden,
 dialogOpen: $('cmdPaletteDialog').open,
 activeDesc: $('cmdPaletteInput').getAttribute('aria-activedescendant'),
 focused: document.activeElement && document.activeElement.id,
 pending: Boolean(cmdPalettePendingConfirm),
};
const repeatEv = key($('cmdPaletteInput'), 'Enter', { repeat: true });
out.taskRepeat = { calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, prevented: repeatEv.defaultPrevented, pending: Boolean(cmdPalettePendingConfirm) };
const composingEv = key($('cmdPaletteInput'), 'Enter', { isComposing: true, keyCode: 229 });
out.taskComposing = { calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, prevented: composingEv.defaultPrevented, pending: Boolean(cmdPalettePendingConfirm) };
key($('cmdPaletteInput'), 'Enter');
out.taskCommit = {
 calls: runQuick.length,
 first: runQuick[0] || null,
 dialogOpen: $('cmdPaletteDialog').open,
 barHidden: $('cmdPaletteConfirmBar').hidden,
 pending: Boolean(cmdPalettePendingConfirm),
 recentCount: createRecentCommandsStore(localStorage).list().length,
};

// Explicit confirm button commits exactly once.
resetHarness();
armQuick('> task: Confirm button task');
$('cmdPaletteConfirmBtn').click();
out.confirmButtonCommit = { calls: runQuick.length, first: runQuick[0] || null, dialogOpen: $('cmdPaletteDialog').open };

// A repeated row click never commits.
resetHarness();
openWithQuery('> task: Row click task');
rows()[0].click();
const afterFirstRowClick = { calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, pending: Boolean(cmdPalettePendingConfirm) };
rows()[0].click();
out.rowReclick = { afterFirstRowClick, calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, pending: Boolean(cmdPalettePendingConfirm), dialogOpen: $('cmdPaletteDialog').open };

// Query edits invalidate the armed payload before execution.
resetHarness();
armQuick('> task: Edit invalidates');
$('cmdPaletteInput').value = '> task: Edited query';
fireInput($('cmdPaletteInput'));
out.queryEditInvalidates = { calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, pending: Boolean(cmdPalettePendingConfirm), dialogOpen: $('cmdPaletteDialog').open };

// Arrow movement invalidates even before any execution.
resetHarness();
armQuick('> task: Arrow invalidates');
key($('cmdPaletteInput'), 'ArrowDown');
out.arrowInvalidates = { calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, pending: Boolean(cmdPalettePendingConfirm), activeIdx: cmdPaletteActiveIdx, dialogOpen: $('cmdPaletteDialog').open };

// Cancel button invalidates without closing the palette or executing.
resetHarness();
armQuick('> task: Cancel invalidates');
$('cmdPaletteCancelConfirmBtn').click();
out.cancelInvalidates = { calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, pending: Boolean(cmdPalettePendingConfirm), dialogOpen: $('cmdPaletteDialog').open, focused: document.activeElement && document.activeElement.id };

// qcmd:dm uses the same arm/repeat/IME/fresh-Enter gate and executes exactly once on a fresh second Enter.
resetHarness();
openWithQuery('> dm @alpha: second enter message');
key($('cmdPaletteInput'), 'Enter');
const dmArm = {
 calls: runQuick.length,
 barHidden: $('cmdPaletteConfirmBar').hidden,
 dialogOpen: $('cmdPaletteDialog').open,
 activeDesc: $('cmdPaletteInput').getAttribute('aria-activedescendant'),
 focused: document.activeElement && document.activeElement.id,
 pending: Boolean(cmdPalettePendingConfirm),
};
const dmRepeatEv = key($('cmdPaletteInput'), 'Enter', { repeat: true });
const dmRepeat = { calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, prevented: dmRepeatEv.defaultPrevented, pending: Boolean(cmdPalettePendingConfirm) };
const dmComposeEv = key($('cmdPaletteInput'), 'Enter', { isComposing: true, keyCode: 229 });
const dmComposing = { calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, prevented: dmComposeEv.defaultPrevented, pending: Boolean(cmdPalettePendingConfirm) };
key($('cmdPaletteInput'), 'Enter');
out.dmSecondEnter = {
 arm: dmArm,
 repeat: dmRepeat,
 composing: dmComposing,
 calls: runQuick.length,
 first: runQuick[0] || null,
 dialogOpen: $('cmdPaletteDialog').open,
 pending: Boolean(cmdPalettePendingConfirm),
};

// Row re-clicks and the invalidation paths also disarm/block quick DMs without execution.
resetHarness();
openWithQuery('> dm @alpha: row click message');
rows()[0].click();
rows()[0].click();
out.dmRowReclick = { calls: runQuick.length, barHidden: $('cmdPaletteConfirmBar').hidden, pending: Boolean(cmdPalettePendingConfirm), dialogOpen: $('cmdPaletteDialog').open };
out.dmInvalidations = {};
const dmInvalidators = [
 ['query-edit', () => { $('cmdPaletteInput').value = '> dm @alpha: changed'; fireInput($('cmdPaletteInput')); }],
 ['arrow-move', () => { key($('cmdPaletteInput'), 'ArrowDown'); }],
 ['cancel', () => { $('cmdPaletteCancelConfirmBtn').click(); }],
 ['escape', () => { key($('cmdPaletteInput'), 'Escape'); }],
];
for (const [label, invalidate] of dmInvalidators) {
 resetHarness();
 armQuick('> dm @alpha: invalidate ' + label);
 invalidate();
 out.dmInvalidations[label] = {
  calls: runQuick.length,
  barHidden: $('cmdPaletteConfirmBar').hidden,
  pending: Boolean(cmdPalettePendingConfirm),
  dialogOpen: $('cmdPaletteDialog').open,
 };
}

// Enter keydown on footer buttons is deliberately not intercepted by the palette owner.
resetHarness();
armQuick('> task: Footer enter not intercepted');
const footerConfirmEnter = key($('cmdPaletteConfirmBtn'), 'Enter');
const footerCancelEnter = key($('cmdPaletteCancelConfirmBtn'), 'Enter');
out.footerEnterNotIntercepted = {
 confirmPrevented: footerConfirmEnter.defaultPrevented,
 cancelPrevented: footerCancelEnter.defaultPrevented,
 calls: runQuick.length,
 pending: Boolean(cmdPalettePendingConfirm),
};

// DM recipient resolution drift invalidates instead of sending to a different bot.
resetHarness();
openWithQuery('> dm @alpha: please run tests');
out.quickDmMeta = {
 destructive: cmdPaletteItems[0] && cmdPaletteItems[0].destructive,
 isQuickCmd: cmdPaletteItems[0] && cmdPaletteItems[0].isQuickCmd,
 hasResolvedTargetAtRender: cmdPaletteItems[0] ? Object.prototype.hasOwnProperty.call(cmdPaletteItems[0], 'resolvedTarget') : true,
 hasPayloadKeyAtRender: cmdPaletteItems[0] ? Object.prototype.hasOwnProperty.call(cmdPaletteItems[0], 'payloadKey') : true,
 confirmPrompt: cmdPaletteItems[0] && cmdPaletteItems[0].confirmPrompt,
};
key($('cmdPaletteInput'), 'Enter');
const armedDmTarget = cmdPalettePendingConfirm && cmdPalettePendingConfirm.resolvedTargetId;
bots[0].id = 'alpha-other';
key($('cmdPaletteInput'), 'Enter');
out.recipientDrift = {
 armedDmTarget,
 reResolved: resolveQuickCommandDmTarget('alpha') && resolveQuickCommandDmTarget('alpha').id,
 calls: runQuick.length,
 barHidden: $('cmdPaletteConfirmBar').hidden,
 pending: Boolean(cmdPalettePendingConfirm),
 dialogOpen: $('cmdPaletteDialog').open,
};
bots[0].id = 'alpha-bot';

resetHarness();
bots[0].id = 'alpha-A';
bots[0].alias = 'Alpha A';
openWithQuery('> dm @alpha: pre-arm replacement');
bots[0].id = 'alpha-B';
bots[0].alias = 'Alpha B';
key($('cmdPaletteInput'), 'Enter');
out.preArmReplacement = {
 armedTarget: cmdPalettePendingConfirm && cmdPalettePendingConfirm.resolvedTargetId,
 prompt: $('cmdPaletteConfirmText').textContent,
 snapshotFrozen: Boolean(cmdPalettePendingConfirm && cmdPalettePendingConfirm.armed && Object.isFrozen(cmdPalettePendingConfirm.armed)),
 targetPeerFrozen: Boolean(cmdPalettePendingConfirm && cmdPalettePendingConfirm.armed && cmdPalettePendingConfirm.armed.targetPeer && Object.isFrozen(cmdPalettePendingConfirm.armed.targetPeer)),
 promptFrozen: Boolean(cmdPalettePendingConfirm && cmdPalettePendingConfirm.armed && Object.isFrozen(cmdPalettePendingConfirm.armed.prompt)),
 targetName: cmdPalettePendingConfirm && cmdPalettePendingConfirm.armed && cmdPalettePendingConfirm.armed.targetName,
 key: cmdPalettePendingConfirm && cmdPalettePendingConfirm.armed && cmdPalettePendingConfirm.armed.key,
};
key($('cmdPaletteInput'), 'Enter');
out.preArmReplacement.commit = { calls: runQuick.length, first: runQuick[0] || null, dialogOpen: $('cmdPaletteDialog').open, pending: Boolean(cmdPalettePendingConfirm) };

resetHarness();
bots[0].id = 'alpha-A';
bots[0].alias = 'Alpha A';
armQuick('> dm @alpha: post-arm re-arm');
const firstArmTarget = cmdPalettePendingConfirm && cmdPalettePendingConfirm.resolvedTargetId;
bots[0].id = 'alpha-B';
bots[0].alias = 'Alpha B';
key($('cmdPaletteInput'), 'Enter');
const postArmDriftAttempt = {
 calls: runQuick.length,
 barHidden: $('cmdPaletteConfirmBar').hidden,
 pending: Boolean(cmdPalettePendingConfirm),
 focused: document.activeElement && document.activeElement.id,
};
key($('cmdPaletteInput'), 'Enter');
const postArmRearm = {
 target: cmdPalettePendingConfirm && cmdPalettePendingConfirm.resolvedTargetId,
 prompt: $('cmdPaletteConfirmText').textContent,
 barHidden: $('cmdPaletteConfirmBar').hidden,
 pending: Boolean(cmdPalettePendingConfirm),
 inputValue: $('cmdPaletteInput').value,
};
key($('cmdPaletteInput'), 'Enter');
out.postArmRearm = {
 firstArmTarget,
 postArmDriftAttempt,
 postArmRearm,
 finalCalls: runQuick.length,
 first: runQuick[0] || null,
 dialogOpen: $('cmdPaletteDialog').open,
 pending: Boolean(cmdPalettePendingConfirm),
};

resetHarness();
armQuick('> dm @missing-peer: nobody home');
out.dmNoTarget = {
 calls: runQuick.length,
 pending: Boolean(cmdPalettePendingConfirm),
 barHidden: $('cmdPaletteConfirmBar').hidden,
 dialogOpen: $('cmdPaletteDialog').open,
 focused: document.activeElement && document.activeElement.id,
 toasts: toastCalls.slice(),
};

function escapeFromActiveElementWithDocumentFallback() {
 const target = document.activeElement || document.body;
 const ev = key(target, 'Escape');
 if (!ev.__stopped && !ev.defaultPrevented) {
  const gs = $('globalSearchDialog'), cmd = $('cmdPaletteDialog');
  if (gs && gs.open) gs.open = false;
  else if (cmd && cmd.open) closeCommandPalette(true);
 }
 return ev;
}
out.footerFocusRestore = {};
for (const btnId of ['cmdPaletteCancelConfirmBtn', 'cmdPaletteConfirmBtn']) {
 resetHarness();
 openGlobalSearch();
 armQuick('> task: hi');
 const footerBtn = $(btnId);
 footerBtn.focus();
 key(footerBtn, 'ArrowDown');
 const afterArrow = {
  focused: document.activeElement && (document.activeElement.id || 'body'),
  barHidden: $('cmdPaletteConfirmBar').hidden,
  pending: Boolean(cmdPalettePendingConfirm),
  dialogOpen: $('cmdPaletteDialog').open,
  globalSearchOpen: $('globalSearchDialog').open,
 };
 const escapeEv = escapeFromActiveElementWithDocumentFallback();
 out.footerFocusRestore[btnId] = {
  afterArrow,
  afterEscape: {
   dialogOpen: $('cmdPaletteDialog').open,
   globalSearchOpen: $('globalSearchDialog').open,
   prevented: escapeEv.defaultPrevented,
   focused: document.activeElement && (document.activeElement.id || 'body'),
  },
 };
}

resetHarness();
openGlobalSearch();
openCommandPalette();
$('cmdPaletteDialog').focus();
const dialogContainerEscapeEv = escapeFromActiveElementWithDocumentFallback();
out.dialogContainerEscape = {
 tabindex: $('cmdPaletteDialog').getAttribute('tabindex'),
 initialFocus: 'cmdPaletteDialog',
 prevented: dialogContainerEscapeEv.defaultPrevented,
 dialogOpen: $('cmdPaletteDialog').open,
 globalSearchOpen: $('globalSearchDialog').open,
};

// A non-drifting DM can still be confirmed by the button exactly once.
resetHarness();
armQuick('> dm @alpha: safe message');
const dmArmedTarget = cmdPalettePendingConfirm && cmdPalettePendingConfirm.resolvedTargetId;
$('cmdPaletteConfirmBtn').click();
out.dmConfirm = { armedTarget: dmArmedTarget, calls: runQuick.length, first: runQuick[0] || null };

// Two-level Escape from the input: repeat is ignored, first fresh Escape disarms, second closes only the palette.
resetHarness();
$('messengerDialog').open = true;
armQuick('> task: Escape levels');
key($('cmdPaletteInput'), 'Escape', { repeat: true });
const afterRepeatEsc = { pending: Boolean(cmdPalettePendingConfirm), barHidden: $('cmdPaletteConfirmBar').hidden, dialogOpen: $('cmdPaletteDialog').open };
key($('cmdPaletteInput'), 'Escape');
const afterFirstEsc = { pending: Boolean(cmdPalettePendingConfirm), barHidden: $('cmdPaletteConfirmBar').hidden, dialogOpen: $('cmdPaletteDialog').open, messengerOpen: $('messengerDialog').open, calls: runQuick.length };
key($('cmdPaletteInput'), 'Escape');
out.escapeInput = { afterRepeatEsc, afterFirstEsc, dialogOpen: $('cmdPaletteDialog').open, messengerOpen: $('messengerDialog').open, calls: runQuick.length };

// The same two levels are owned by the dialog for input, rows, footer buttons, and native cancel events.
out.escapeSurfaces = {};
const escapeCases = [
 ['input', () => $('cmdPaletteInput'), false],
 ['option-row', () => rows()[0], false],
 ['confirm-footer', () => $('cmdPaletteConfirmBtn'), false],
 ['cancel-footer', () => $('cmdPaletteCancelConfirmBtn'), false],
 ['native-cancel', () => $('cmdPaletteDialog'), true],
];
for (const [label, targetFn, native] of escapeCases) {
 resetHarness();
 $('messengerDialog').open = true;
 armQuick('> task: Escape ' + label);
 const target = targetFn();
 const firstEv = native ? makeFakeEvent('cancel', target, {}) : key(target, 'Escape');
 if (native) target.dispatchEvent(firstEv);
 const first = {
  pending: Boolean(cmdPalettePendingConfirm),
  barHidden: $('cmdPaletteConfirmBar').hidden,
  dialogOpen: $('cmdPaletteDialog').open,
  messengerOpen: $('messengerDialog').open,
  prevented: firstEv.defaultPrevented,
  calls: runQuick.length,
 };
 const secondTarget = targetFn() || target;
 const secondEv = native ? makeFakeEvent('cancel', secondTarget, {}) : key(secondTarget, 'Escape');
 if (native) secondTarget.dispatchEvent(secondEv);
 out.escapeSurfaces[label] = {
  first,
  second: {
   dialogOpen: $('cmdPaletteDialog').open,
   messengerOpen: $('messengerDialog').open,
   prevented: secondEv.defaultPrevented,
   calls: runQuick.length,
  },
 };
}

// Non-destructive navigation executes on the first Enter without arming.
resetHarness();
displayed.approvals = [];
openCommandPalette();
const navIdx = cmdPaletteItems.findIndex(x => x.id === 'act:switch-board');
cmdPaletteActiveIdx = navIdx;
syncCommandPaletteActiveDom();
key($('cmdPaletteInput'), 'Enter');
out.nonDestructiveFirstEnter = {
 navIdx,
 boardCalls: actionCalls.filter(x => x[0] === 'setBoardMode').length,
 boardOpen,
 dialogOpen: $('cmdPaletteDialog').open,
 barHidden: $('cmdPaletteConfirmBar').hidden,
 recentFirst: createRecentCommandsStore(localStorage).list()[0] || null,
};

// Approval palette entries navigate only — both direct and via Recent — and never submit decisions.
resetHarness();
displayed.approvals = [{ id: 77, title: 'Deploy approval', status: 'pending', requester_id: 'alpha-bot', source_room_id: 'direct:alpha-bot' }];
openCommandPalette();
const approvalIdx = cmdPaletteItems.findIndex(x => x.id === 'approval:77');
cmdPaletteActiveIdx = approvalIdx;
syncCommandPaletteActiveDom();
key($('cmdPaletteInput'), 'Enter');
const directApproval = { approvalIdx, navCalls: navCalls.slice(), decisions: approvalDecisionCalls.length };
openCommandPalette();
const recentApprovalIdx = cmdPaletteItems.findIndex(x => x.id === 'approval:77');
cmdPaletteActiveIdx = recentApprovalIdx;
syncCommandPaletteActiveDom();
key($('cmdPaletteInput'), 'Enter');
out.approvalNavigationOnly = {
 directApproval,
 recentApprovalIdx,
 navCalls: navCalls.slice(),
 decisions: approvalDecisionCalls.length,
 recentFirstId: cmdPaletteItems[recentApprovalIdx] && cmdPaletteItems[recentApprovalIdx].id,
};

console.log(JSON.stringify(out));
"""
        return prelude + helpers + "\nconst cmdRecentStore = createRecentCommandsStore(localStorage);\n" + palette_block + "\n" + scenario

    def test_s9_registry_quick_command_confirm_gate_escape_and_approval_safety(self) -> None:
        res = _run_node_json(self._build_palette_script())

        rf = res["requiresFiltering"]
        self.assertEqual(rf["closedCtx"]["activeRoomId"], "direct:alpha-bot")
        self.assertFalse(rf["closedCtx"]["messengerOpen"])
        self.assertFalse(rf["closedCtx"]["roomOpen"])
        self.assertFalse(rf["closedCtx"]["boardOpen"])
        self.assertEqual(rf["closedCtx"]["selectedTaskCount"], 3)
        self.assertTrue(rf["closedCtx"]["hasSelection"])
        self.assertEqual(rf["probeEntries"], ["probe:selection", "probe:open"])
        self.assertFalse(rf["closedHasDensity"])
        self.assertFalse(rf["closedHasReset"])
        self.assertTrue(rf["openHasDensity"])
        self.assertTrue(rf["openHasReset"])
        self.assertTrue(rf["openRoomCtx"]["roomOpen"])

        meta = res["quickTaskMeta"]
        self.assertTrue(meta["destructive"])
        self.assertTrue(meta["isQuickCmd"])
        self.assertTrue(meta["frozenTarget"])
        self.assertFalse(meta["payloadWritable"])
        self.assertIn("업무", meta["confirmPrompt"]["ko"])
        self.assertIn("Press Enter again", meta["confirmPrompt"]["en"])

        self.assertEqual(res["taskArm"]["calls"], 0)
        self.assertFalse(res["taskArm"]["barHidden"])
        self.assertTrue(res["taskArm"]["dialogOpen"])
        self.assertEqual(res["taskArm"]["activeDesc"], "cmdOpt-0")
        self.assertEqual(res["taskArm"]["focused"], "cmdPaletteInput")
        self.assertTrue(res["taskArm"]["pending"])
        self.assertEqual(res["taskRepeat"], {"calls": 0, "barHidden": False, "prevented": True, "pending": True})
        self.assertEqual(res["taskComposing"], {"calls": 0, "barHidden": False, "prevented": True, "pending": True})

        commit = res["taskCommit"]
        self.assertEqual(commit["calls"], 1)
        self.assertEqual(commit["first"]["type"], "task")
        self.assertEqual(commit["first"]["title"], "Ship release")
        self.assertFalse(commit["first"]["dialogOpenAtRun"], "palette must close before dispatching the quick command")
        self.assertFalse(commit["dialogOpen"])
        self.assertTrue(commit["barHidden"])
        self.assertFalse(commit["pending"])
        self.assertEqual(commit["recentCount"], 0, "quick commands must not be recorded in palette recents")

        self.assertEqual(res["confirmButtonCommit"]["calls"], 1)
        self.assertEqual(res["confirmButtonCommit"]["first"]["title"], "Confirm button task")
        self.assertFalse(res["confirmButtonCommit"]["dialogOpen"])

        rr = res["rowReclick"]
        self.assertEqual(rr["afterFirstRowClick"], {"calls": 0, "barHidden": False, "pending": True})
        self.assertEqual(rr["calls"], 0)
        self.assertFalse(rr["barHidden"])
        self.assertTrue(rr["pending"])
        self.assertTrue(rr["dialogOpen"])

        for key in ("queryEditInvalidates", "arrowInvalidates", "cancelInvalidates"):
            with self.subTest(invalidation=key):
                self.assertEqual(res[key]["calls"], 0)
                self.assertTrue(res[key]["barHidden"])
                self.assertFalse(res[key]["pending"])
                self.assertTrue(res[key]["dialogOpen"])
        self.assertEqual(res["cancelInvalidates"]["focused"], "cmdPaletteInput")

        dm_second = res["dmSecondEnter"]
        self.assertEqual(dm_second["arm"]["calls"], 0)
        self.assertFalse(dm_second["arm"]["barHidden"])
        self.assertTrue(dm_second["arm"]["dialogOpen"])
        self.assertEqual(dm_second["arm"]["activeDesc"], "cmdOpt-0")
        self.assertEqual(dm_second["arm"]["focused"], "cmdPaletteInput")
        self.assertTrue(dm_second["arm"]["pending"])
        self.assertEqual(dm_second["repeat"], {"calls": 0, "barHidden": False, "prevented": True, "pending": True})
        self.assertEqual(dm_second["composing"], {"calls": 0, "barHidden": False, "prevented": True, "pending": True})
        self.assertEqual(dm_second["calls"], 1)
        self.assertEqual(dm_second["first"]["type"], "dm")
        self.assertEqual(dm_second["first"]["resolvedTargetId"], "alpha-bot")
        self.assertFalse(dm_second["first"]["dialogOpenAtRun"])
        self.assertFalse(dm_second["dialogOpen"])
        self.assertFalse(dm_second["pending"])

        self.assertEqual(res["dmRowReclick"], {"calls": 0, "barHidden": False, "pending": True, "dialogOpen": True})
        self.assertEqual(set(res["dmInvalidations"].keys()), {"query-edit", "arrow-move", "cancel", "escape"})
        for label, row in res["dmInvalidations"].items():
            with self.subTest(dm_invalidation=label):
                self.assertEqual(row["calls"], 0)
                self.assertTrue(row["barHidden"])
                self.assertFalse(row["pending"])
                self.assertTrue(row["dialogOpen"])

        self.assertEqual(res["footerEnterNotIntercepted"], {"confirmPrevented": False, "cancelPrevented": False, "calls": 0, "pending": True})

        dm_meta = res["quickDmMeta"]
        self.assertTrue(dm_meta["destructive"])
        self.assertTrue(dm_meta["isQuickCmd"])
        self.assertFalse(dm_meta["hasResolvedTargetAtRender"], "DM recipients must not be frozen when the result row is rendered")
        self.assertFalse(dm_meta["hasPayloadKeyAtRender"], "DM payload keys are built from the live recipient at arm time")
        self.assertIn("@alpha", dm_meta["confirmPrompt"]["ko"])
        self.assertNotIn("AlphaBot", dm_meta["confirmPrompt"]["ko"])

        pre_arm = res["preArmReplacement"]
        self.assertEqual(pre_arm["armedTarget"], "alpha-B")
        self.assertIn("Alpha B", pre_arm["prompt"])
        self.assertIn("alpha-B", pre_arm["prompt"])
        self.assertTrue(pre_arm["snapshotFrozen"])
        self.assertTrue(pre_arm["targetPeerFrozen"])
        self.assertTrue(pre_arm["promptFrozen"])
        self.assertEqual(pre_arm["targetName"], "Alpha B")
        self.assertIn("alpha-B", pre_arm["key"])
        self.assertEqual(pre_arm["commit"]["calls"], 1)
        self.assertEqual(pre_arm["commit"]["first"]["type"], "dm")
        self.assertEqual(pre_arm["commit"]["first"]["resolvedTargetId"], "alpha-B")
        self.assertFalse(pre_arm["commit"]["dialogOpen"])
        self.assertFalse(pre_arm["commit"]["pending"])

        post_arm = res["postArmRearm"]
        self.assertEqual(post_arm["firstArmTarget"], "alpha-A")
        self.assertEqual(post_arm["postArmDriftAttempt"], {"calls": 0, "barHidden": True, "pending": False, "focused": "cmdPaletteInput"})
        self.assertEqual(post_arm["postArmRearm"]["target"], "alpha-B")
        self.assertIn("Alpha B", post_arm["postArmRearm"]["prompt"])
        self.assertIn("alpha-B", post_arm["postArmRearm"]["prompt"])
        self.assertFalse(post_arm["postArmRearm"]["barHidden"])
        self.assertTrue(post_arm["postArmRearm"]["pending"])
        self.assertEqual(post_arm["postArmRearm"]["inputValue"], "> dm @alpha: post-arm re-arm")
        self.assertEqual(post_arm["finalCalls"], 1)
        self.assertEqual(post_arm["first"]["type"], "dm")
        self.assertEqual(post_arm["first"]["resolvedTargetId"], "alpha-B")
        self.assertFalse(post_arm["dialogOpen"])
        self.assertFalse(post_arm["pending"])

        no_target = res["dmNoTarget"]
        self.assertEqual(no_target["calls"], 0)
        self.assertFalse(no_target["pending"])
        self.assertTrue(no_target["barHidden"])
        self.assertTrue(no_target["dialogOpen"])
        self.assertEqual(no_target["focused"], "cmdPaletteInput")
        self.assertTrue(any("missing-peer" in row and "대상 봇" in row for row in no_target["toasts"]))

        self.assertEqual(set(res["footerFocusRestore"].keys()), {"cmdPaletteCancelConfirmBtn", "cmdPaletteConfirmBtn"})
        for btn_id, focus_row in res["footerFocusRestore"].items():
            with self.subTest(focus_restore_button=btn_id):
                self.assertEqual(focus_row["afterArrow"]["focused"], "cmdPaletteInput")
                self.assertTrue(focus_row["afterArrow"]["barHidden"])
                self.assertFalse(focus_row["afterArrow"]["pending"])
                self.assertTrue(focus_row["afterArrow"]["dialogOpen"])
                self.assertTrue(focus_row["afterArrow"]["globalSearchOpen"])
                self.assertFalse(focus_row["afterEscape"]["dialogOpen"])
                self.assertTrue(focus_row["afterEscape"]["globalSearchOpen"])
                self.assertTrue(focus_row["afterEscape"]["prevented"])

        drift = res["recipientDrift"]
        self.assertEqual(drift["armedDmTarget"], "alpha-bot")
        self.assertEqual(drift["reResolved"], "alpha-other")
        self.assertEqual(drift["calls"], 0)
        self.assertTrue(drift["barHidden"])
        self.assertFalse(drift["pending"])
        self.assertTrue(drift["dialogOpen"])

        self.assertEqual(res["dmConfirm"]["armedTarget"], "alpha-bot")
        self.assertEqual(res["dmConfirm"]["calls"], 1)
        self.assertEqual(res["dmConfirm"]["first"]["type"], "dm")
        self.assertEqual(res["dmConfirm"]["first"]["resolvedTargetId"], "alpha-bot")
        self.assertFalse(res["dmConfirm"]["first"]["dialogOpenAtRun"])

        esc = res["escapeInput"]
        self.assertEqual(esc["afterRepeatEsc"], {"pending": True, "barHidden": False, "dialogOpen": True})
        self.assertEqual(esc["afterFirstEsc"], {"pending": False, "barHidden": True, "dialogOpen": True, "messengerOpen": True, "calls": 0})
        self.assertFalse(esc["dialogOpen"])
        self.assertTrue(esc["messengerOpen"])
        self.assertEqual(esc["calls"], 0)

        dialog_escape = res["dialogContainerEscape"]
        self.assertEqual(dialog_escape["tabindex"], "-1")
        self.assertTrue(dialog_escape["prevented"])
        self.assertFalse(dialog_escape["dialogOpen"])
        self.assertTrue(dialog_escape["globalSearchOpen"])

        self.assertEqual(set(res["escapeSurfaces"].keys()), {"input", "option-row", "confirm-footer", "cancel-footer", "native-cancel"})
        for label, row in res["escapeSurfaces"].items():
            with self.subTest(escape_surface=label):
                self.assertFalse(row["first"]["pending"])
                self.assertTrue(row["first"]["barHidden"])
                self.assertTrue(row["first"]["dialogOpen"])
                self.assertTrue(row["first"]["messengerOpen"])
                self.assertTrue(row["first"]["prevented"])
                self.assertEqual(row["first"]["calls"], 0)
                self.assertFalse(row["second"]["dialogOpen"])
                self.assertTrue(row["second"]["messengerOpen"])
                self.assertTrue(row["second"]["prevented"])
                self.assertEqual(row["second"]["calls"], 0)

        nav = res["nonDestructiveFirstEnter"]
        self.assertGreaterEqual(nav["navIdx"], 0)
        self.assertEqual(nav["boardCalls"], 1)
        self.assertTrue(nav["boardOpen"])
        self.assertFalse(nav["dialogOpen"])
        self.assertTrue(nav["barHidden"])
        self.assertEqual(nav["recentFirst"]["id"], "act:switch-board")

        approvals = res["approvalNavigationOnly"]
        self.assertEqual(approvals["directApproval"]["approvalIdx"], 0)
        self.assertEqual(approvals["directApproval"]["navCalls"], ["direct:alpha-bot"])
        self.assertEqual(approvals["directApproval"]["decisions"], 0)
        self.assertEqual(approvals["recentFirstId"], "approval:77")
        self.assertEqual(approvals["navCalls"], ["direct:alpha-bot", "direct:alpha-bot"])
        self.assertEqual(approvals["decisions"], 0)


if __name__ == "__main__":
    unittest.main()
