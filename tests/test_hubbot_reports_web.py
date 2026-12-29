"""Static and behavior tests for the HubBot reports web UI (T3).

Covers the new module ``web/dashboard/js/71-hubbot-reports.js`` plus its hooks:

1. the template include sits right after ``70-hubbot-drawer.js`` and the
   composer hook delegates ``[[report:<id>|<title>]]`` markers,
2. the module has zero ``innerHTML`` / ``outerHTML`` / ``insertAdjacentHTML`` /
   ``document.write`` and zero em dashes (UI gate),
3. the toolbar entry, drawer, viewer, and inline-card CSS classes exist with
   the ``--teal`` accent and the 760px / line-height 1.7 reading sheet,
4. the markdown body renderer emits headings, lists, code fences, tables,
   blockquotes and inline runs through pure DOM nodes under Node,
5. the SSE handler defers while a viewer modal is open and refreshes the open
   list otherwise (focus-safe, search input never re-rendered),
6. the report drawer and viewer Escape/stacking behavior is deterministic.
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
DASHBOARD_PATH = ROOT / "dashboard.html"
MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "71-hubbot-reports.js"
TEMPLATE_PATH = ROOT / "web" / "dashboard" / "index.template.html"
COMPOSER_PATH = ROOT / "web" / "dashboard" / "js" / "37-messenger-composer.js"
CSS_PATH = ROOT / "web" / "dashboard" / "styles" / "10-hubbot-chat.css"

FORBIDDEN_DOM_WRITERS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write")

# Minimal fake DOM + shared-scope stubs so the module runs under node:vm.
NODE_STUBS = r"""
let __lang = 'ko';
const __elements = new Map();
const __listeners = { document: [] };
const __openDialogs = [];
const __timers = [];
let __apiQueue = [];
const apiCalls = [];
class FakeNode {
 constructor(tag) {
  this.tagName = String(tag).toUpperCase();
  this.children = [];
  this.attrs = {};
  this.dataset = {};
  this.style = {};
  this._text = '';
  this._id = '';
  this._hidden = false;
  this.classList = {
   _set: new Set(),
   add(...names) { for (const n of names) this._set.add(n); },
   remove(...names) { for (const n of names) this._set.delete(n); },
   toggle(name, force) { const on = force === undefined ? !this._set.has(name) : Boolean(force); if (on) this._set.add(name); else this._set.delete(name); return on; },
   contains(name) { return this._set.has(name); },
  };
 }
 get className() { return [...this.classList._set].join(' '); }
 set className(value) { this.classList._set = new Set(String(value).split(/\s+/).filter(Boolean)); }
 get id() { return this._id; }
 set id(value) { this._id = String(value); __elements.set(this._id, this); }
 get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
 set textContent(value) { this.children = []; this._text = value == null ? '' : String(value); }
 get childNodes() { return this.children; }
 get childElementCount() { return this.children.filter(c => c && c.tagName && c.tagName[0] !== '#').length; }
 get hidden() { return this._hidden; }
 set hidden(value) { this._hidden = Boolean(value); }
 append(...nodes) { for (const n of nodes) this.children.push(n); }
 replaceChildren(...nodes) { this._text = ''; this.children = [...nodes]; }
 setAttribute(name, value) { this.attrs[name] = String(value); if (name === 'id') { this._id = String(value); __elements.set(this._id, this); } }
 getAttribute(name) { return this.attrs[name]; }
 removeAttribute(name) { delete this.attrs[name]; }
 addEventListener(name, fn) { (this._ownListeners || (this._ownListeners = {}))[name] = fn; }
 contains() { return false; }
 focus() {}
 showModal() { this.attrs.open = 'open'; __openDialogs.push(this); }
 close() { const idx = __openDialogs.indexOf(this); if (idx >= 0) __openDialogs.splice(idx, 1); delete this.attrs.open; if (this._ownListeners && this._ownListeners.close) this._ownListeners.close(); }
 querySelector() { return null; }
 get scrollTop() { return 0; }
 set scrollTop(value) {}
}
const document = {
 readyState: 'complete',
 body: new FakeNode('body'),
 activeElement: null,
 createElement(tag) { return new FakeNode(tag); },
 createTextNode(textValue) { const n = new FakeNode('#text'); n._text = String(textValue); return n; },
 querySelector() { return null; },
 querySelectorAll(selector) { return selector === 'dialog[open]' ? [...__openDialogs] : []; },
 getElementById(id) { return __elements.get(id) || null; },
 addEventListener(name, fn) { __listeners.document.push({ name, fn }); },
};
const window = { handleHubBotReportsUpdated: null };
function setTimeout(fn, delay) { const timer = { fn, delay }; __timers.push(timer); return timer; }
function clearTimeout(timer) { if (timer) timer.fn = null; }
function setInterval() { return 0; }
function requestAnimationFrame(fn) { fn(); return 0; }
let source = null;
const $ = id => document.getElementById(id);
const el = (tag, className, content) => {
 const node = document.createElement(tag);
 if (className) node.className = className;
 if (content != null) node.textContent = content;
 return node;
};
const text = value => (value == null ? '' : String(value));
const t = (ko, en) => (__lang === 'en' ? en : ko);
const lang = 'ko';
const num = value => (Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0);
const relative = value => (Date.parse(value) ? 'just now' : '');
const setKubBtnLabel = (node, label) => { if (node) node.textContent = label; };
const createKubaiIcon = () => document.createElement('svg');
const hasSelectionInside = () => false;
const copyPlainText = () => Promise.resolve(true);
const showToast = () => {};
const renderMentionParagraph = rawText => el('p', 'kt-text', rawText);
const openLinkWithSafetyCheck = () => {};
const api = (path, options) => {
 apiCalls.push({ path, options: options || {} });
 if (__apiQueue && __apiQueue.length) {
  const queued = __apiQueue.shift();
  if (queued && queued.__reject) {
   const err = new Error(queued.__reject.message || 'request failed');
   err.status = queued.__reject.status;
   return Promise.reject(err);
  }
  return Promise.resolve(queued);
 }
 return Promise.resolve({});
};
"""

BODY_HELPERS = """
const apiCallsRef = apiCalls;
const elementsRef = __elements;
const setSource = value => { source = value; };
const getLang = () => __lang;
const setLang = value => { __lang = value; };
const runTimers = () => { const pending = __timers.splice(0); for (const timer of pending) if (timer.fn) timer.fn(); };
const pushOpenDialog = value => { __openDialogs.push(value); };
const clearOpenDialogs = () => { __openDialogs.length = 0; };
const fireDocumentKeydown = event => { for (const l of __listeners.document) { if (l.name === 'keydown') l.fn(event); } };
const keyEvent = extra => Object.assign({ key: 'Escape', defaultPrevented: false, isComposing: false, keyCode: 0, preventDefault() { this.prevented = true; }, stopPropagation() {} }, extra);
"""


def _extract_function(html: str, signature: str) -> str:
    # Extract a top-level function by line structure: the codebase closes
    # top-level functions with a `}` line at column 0, while nested braces stay
    # indented. A naive brace counter mis-cuts on braces inside regex/strings.
    start = html.index(signature)
    lines = html[start:].splitlines(keepends=True)
    end_idx = None
    for offset, line in enumerate(lines):
        if offset == 0:
            continue
        if line.rstrip("\r\n") == "}":
            end_idx = offset
            break
    if end_idx is None:
        raise AssertionError(f"could not extract function starting at {signature!r}")
    return "".join(lines[: end_idx + 1])


class HubBotReportsStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.module = MODULE_PATH.read_text(encoding="utf-8")
        cls.template = TEMPLATE_PATH.read_text(encoding="utf-8")
        cls.composer = COMPOSER_PATH.read_text(encoding="utf-8")
        cls.css = CSS_PATH.read_text(encoding="utf-8")

    def test_module_included_right_after_hubbot_drawer(self) -> None:
        lines = [line.strip() for line in self.template.splitlines()]
        include = "<!-- @include js/71-hubbot-reports.js -->"
        self.assertIn(include, lines)
        idx = lines.index(include)
        self.assertEqual(lines[idx - 1], "<!-- @include js/70-hubbot-drawer.js -->")
        self.assertEqual(lines[idx + 1], "<!-- @include js/72-hubbot-telegram-watchers.js -->")
        self.assertIn("// --- HubBot Reports (T3 web)", self.html)

    def test_module_has_no_forbidden_dom_writers_or_em_dashes(self) -> None:
        for forbidden in FORBIDDEN_DOM_WRITERS:
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.module)
        self.assertNotIn("\u2014", self.module)
        self.assertNotIn("\u2014", self.css)
        self.assertTrue(self.module.endswith("\n"))
        self.assertLess(self.module.count("\n"), 2500)

    def test_composer_hook_delegates_report_markers(self) -> None:
        hook = re.search(
            r"function renderMentionParagraph\(rawText, bubbleEl = null\) \{[\s\S]*?\n const lines =",
            self.composer,
        )
        self.assertIsNotNone(hook)
        assert hook is not None
        self.assertIn("hbrTryRenderReportMessage(str, bubbleEl)", hook.group(0))

    def test_module_exposes_required_api(self) -> None:
        for token in (
            "function openHubBotReportsDrawer()",
            "function openHubBotReportViewer(reportId)",
            "function renderInlineReportCards(container, rawText)",
            "window.handleHubBotReportsUpdated",
            "hubbot_reports_updated",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.module)
        self.assertIn("[[report:", self.module)

    def test_report_css_uses_teal_accent_and_reading_sheet_typography(self) -> None:
        for token in (
            ".hbr-drawer{",
            "dialog.hbr-viewer{width:min(760px,",
            ".hbr-viewer-body{",
            ".hbr-inline-card{",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.css)
        self.assertRegex(self.css, r"\.hbr-viewer-body\{[^}]*line-height:1\.7")
        self.assertRegex(self.css, r"\.hbr-inline-card\{[^}]*border-left:3px solid var\(--teal\)")
        self.assertRegex(self.css, r"\.hbr-viewer-summary\{[^}]*var\(--teal\)")
        # Single brand accent: no secondary accent hex values smuggled into the new rules.
        for m in re.finditer(r"\.hbr-[a-z-]+\{[^}]*\}", self.css):
            with self.subTest(rule=m.group(0)[:40]):
                self.assertNotRegex(m.group(0), r"#(?:245fc2|91b6ff|fee500)")


    def test_html_report_module_tokens_and_sandboxed_frame(self) -> None:
        for token in (
            "function hbrRenderHtmlBody(container, report)",
            "frame.srcdoc = text(report.view_html || report.body_html)",
            "setAttribute('sandbox', '')",
            "setAttribute('referrerpolicy', 'no-referrer')",
            "function hbrDownloadHtml(report)",
            "function hbrRenderViewerTools(report)",
            "'noopener noreferrer'",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.module)

    def test_html_report_css_frame_badge_and_mode_chips(self) -> None:
        self.assertIn(".hbr-html-badge{", self.css)
        self.assertIn(".hbr-mode-chip.is-active{", self.css)
        self.assertIn(".hbr-viewer-tools{", self.css)
        self.assertRegex(self.css, r"\.hbr-html-frame\{[^}]*min-height:560px")
        self.assertRegex(self.css, r"\.hbr-html-frame\{[^}]*border:1px solid var\(--border\)")
        # Mode chip accent stays on the single --teal brand accent.
        self.assertRegex(self.css, r"\.hbr-mode-chip\.is-active\{[^}]*background:var\(--teal\)")

class HubBotReportsBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.module = MODULE_PATH.read_text(encoding="utf-8")
        # Real shared helpers the module reuses (safe DOM inline renderer + md table parsers).
        cls.append_inline = _extract_function(cls.html, "function appendInlineRich(container, rawStr) {")
        cls.split_row = _extract_function(cls.html, "function splitMdTableRow(line) {")
        cls.parse_align = _extract_function(cls.html, "function parseMdTableAlign(line) {")

    def _run(self, body: str, api_queue: list | None = None) -> object:
        stubs = NODE_STUBS.replace("let __apiQueue = [];", "let __apiQueue = " + json.dumps(api_queue or []) + ";")
        sources = [
            stubs,
            self.append_inline,
            self.split_row,
            self.parse_align,
            self.module,
            BODY_HELPERS + body,
        ]
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for HubBot reports behavior tests")
        script = (
            "const vm = require('node:vm');\n"
            "const sources = " + json.dumps(sources) + ";\n"
            "const context = vm.createContext({});\n"
            "context.URLSearchParams = URLSearchParams;\n"
            "context.__hostTick = () => new Promise(resolve => setTimeout(resolve, 0));\n"
            "vm.runInContext(sources.slice(0, -1).join('\\n'), context);\n"
            "(async () => {\n"
            "  const result = await vm.runInContext('(async function(){' + sources[sources.length - 1] + '})()', context);\n"
            "  console.log(JSON.stringify(result));\n"
            "})().catch(err => { console.error(err && err.stack || err); process.exit(1); });\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as fh:
            fh.write(script)
            fh.flush()
            proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
        Path(fh.name).unlink(missing_ok=True)
        if proc.returncode != 0:
            raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
        return json.loads(proc.stdout)

    def test_markdown_body_renders_blocks_through_dom_nodes(self) -> None:
        result = self._run(
            """
const body = el('div', 'hbr-viewer-body');
hbrRenderMarkdownBody(body, [
 '# 제목 한 개',
 '',
 '첫 문단에 **굵게**와 `코드`가 함께 있습니다.',
 '',
 '- 항목 A',
 '- 항목 B',
 '  이어지는 설명',
 '',
 '1. 첫째',
 '2. 둘째',
 '',
 '> 인용문의 한 줄',
 '',
 '```ts',
 'const x = 1;',
 '```',
 '',
 '| 열1 | 열2 |',
 '| --- |:---:|',
 '| a | b |',
 '',
 '---',
 '',
 '마지막 문단',
].join('\\n'));
const shape = [];
const walk = (node, depth) => {
 shape.push('  '.repeat(depth) + node.tagName + (node.className ? '.' + String(node.className).split(' ').join('.') : ''));
 for (const child of node.children) walk(child, depth + 1);
};
walk(body, 0);
const codeNode = body.children.find(n => n.classList.contains('hbr-code'));
const preText = codeNode ? codeNode.children.find(n => n.classList.contains('hbr-pre')).textContent : '';
const tableWrap = body.children.find(n => n.classList.contains('hbr-table-wrap'));
const table = tableWrap ? tableWrap.children[0] : null;
const thCount = table ? table.children[0].children[0].children.filter(c => c.tagName === 'TH').length : 0;
const firstRowTds = table && table.children[1] ? table.children[1].children[0].children.filter(c => c.tagName === 'TD') : [];
const listNode = body.children.find(n => n.classList.contains('hbr-list') && n.tagName === 'UL');
const secondItemText = listNode ? listNode.children[1].textContent : '';
const paragraphCount = body.children.filter(n => n.tagName === 'P').length;
const strongNodes = [];
for (const p of body.children.filter(n => n.tagName === 'P')) {
 for (const c of p.children) if (c.tagName === 'STRONG') strongNodes.push(c.textContent);
}
return { shape, preText, thCount, secondItemText, paragraphCount, strongNodes, centerAlign: firstRowTds.length > 1 ? (firstRowTds[1].style.textAlign || '') : 'x' };
"""
        )
        shape_dump = "\n".join(result["shape"])
        self.assertIn("H2.hbr-heading.hbr-h1", shape_dump)
        self.assertIn("P.hbr-p", shape_dump)
        self.assertIn("UL.hbr-list", shape_dump)
        self.assertIn("OL.hbr-list", shape_dump)
        self.assertIn("BLOCKQUOTE.hbr-quote", shape_dump)
        self.assertIn("HR.hbr-hr", shape_dump)
        self.assertIn("DIV.hbr-code", shape_dump)
        self.assertIn("DIV.hbr-table-wrap", shape_dump)
        self.assertIn("TABLE.hbr-table", shape_dump)
        self.assertEqual(result["preText"], "const x = 1;")
        self.assertEqual(result["thCount"], 2)
        self.assertEqual(result["centerAlign"], "center")
        self.assertEqual(result["secondItemText"], "항목 B 이어지는 설명")
        self.assertEqual(result["paragraphCount"], 2)
        self.assertEqual(result["strongNodes"], ["굵게"])

    def test_inline_report_cards_split_text_and_markers(self) -> None:
        result = self._run(
            """
const wrap = el('div', 'hbr-inline-wrap');
const cards = renderInlineReportCards(wrap, '보고서가 준비되었습니다.\\n[[report:12|주간 브리핑]]\\n[[report:15|장애 회고]]');
const cardButtons = wrap.children.filter(n => n.classList.contains('hbr-inline-card'));
const titles = cardButtons.map(btn => {
 const main = btn.children.find(c => c.classList.contains('hbr-inline-main'));
 return main.children.find(c => c.classList.contains('hbr-inline-title')).textContent;
});
const cta = cardButtons.map(btn => {
 const main = btn.children.find(c => c.classList.contains('hbr-inline-main'));
 return main.children.find(c => c.classList.contains('hbr-inline-cta')).textContent;
});
const textNodes = wrap.children.filter(n => n.tagName === 'P').map(n => n.textContent);
const viaHelper = hbrTryRenderReportMessage('[[report:3|단독 마커]]');
const noMarker = hbrTryRenderReportMessage('그냥 텍스트');
return { cards, titles, cta, textNodes, helperCards: viaHelper ? viaHelper.children.filter(n => n.classList.contains('hbr-inline-card')).length : 0, noMarkerIsNull: noMarker === null, aria: cardButtons[0].attrs['aria-label'] };
"""
        )
        self.assertEqual(result["cards"], 2)
        self.assertEqual(result["titles"], ["주간 브리핑", "장애 회고"])
        self.assertTrue(all(label == "보고서 열기" for label in result["cta"]))
        self.assertEqual(result["textNodes"], ["보고서가 준비되었습니다."])
        self.assertEqual(result["helperCards"], 1)
        self.assertTrue(result["noMarkerIsNull"])
        self.assertIn("주간 브리핑", result["aria"])

    def test_viewer_renders_sandboxed_html_frame_with_mode_toggle(self) -> None:
        report = {
            "id": 21,
            "title": "HTML 보고서",
            "summary": "요약",
            "category": "briefing",
            "status": "published",
            "format": "html",
            "has_html": True,
            "body_md": "# 마크다운 본문",
            "body_html": "<h1>HTML 본문</h1><script>alert(1)</script>",
            "html_view_url": "/api/hubbot/reports/21/html?exp=999&sig=ab",
            "body_len": 14,
            "sections_count": 0,
            "created_at": "2026-11-20T09:00:00Z",
            "updated_at": "2026-11-20T09:00:00Z",
        }
        result = self._run(
            """
openHubBotReportViewer(21);
await __hostTick();
const body = elementsRef.get('hubbotReportViewerBody');
const frame = body.children.find(n => n.tagName === 'IFRAME');
const tools = elementsRef.get('hubbotReportViewerTools');
const modes = tools.children.find(n => n.classList.contains('hbr-mode-toggle'));
const chips = modes ? modes.children.map(c => ({ label: c.textContent, pressed: c.attrs['aria-pressed'] })) : [];
const acts = tools.children.find(n => n.classList.contains('hbr-viewer-tools-acts'));
const openLink = acts ? acts.children.find(n => n.tagName === 'A') : null;
const downloadBtn = acts ? acts.children.find(n => n.classList.contains('hbr-html-download')) : null;
// Toggle to markdown mode: the iframe is replaced by the markdown renderer.
hubBotReportsState.viewerMode = 'md';
hbrRenderViewer();
const bodyAfter = elementsRef.get('hubbotReportViewerBody');
const frameAfter = bodyAfter.children.find(n => n.tagName === 'IFRAME');
const mdHeading = bodyAfter.children.find(n => n.classList.contains('hbr-heading'));
return {
 frame: Boolean(frame), srcdoc: frame ? frame.srcdoc : '', sandbox: frame ? frame.attrs['sandbox'] : '',
 referrerpolicy: frame ? frame.attrs['referrerpolicy'] : '', frameClass: frame ? frame.className : '',
 toolsVisible: !tools.hidden, chips,
 openHref: openLink ? openLink.href : '', openRel: openLink ? openLink.rel : '',
 openTarget: openLink ? openLink.target : '', openLabel: openLink ? openLink.textContent : '',
 downloadLabel: downloadBtn ? downloadBtn.textContent : '', downloadType: downloadBtn ? downloadBtn.type : '',
 frameAfter: Boolean(frameAfter), mdHeading: mdHeading ? mdHeading.textContent : '',
};
""",
            api_queue=[{"report": report}],
        )
        self.assertTrue(result["frame"])
        self.assertEqual(result["srcdoc"], report["body_html"])
        self.assertEqual(result["sandbox"], "")
        self.assertEqual(result["referrerpolicy"], "no-referrer")
        self.assertIn("hbr-html-frame", result["frameClass"])
        self.assertTrue(result["toolsVisible"])
        self.assertEqual(result["chips"], [
            {"label": "HTML", "pressed": "true"},
            {"label": "마크다운", "pressed": "false"},
        ])
        self.assertEqual(result["openHref"], report["html_view_url"])
        self.assertEqual(result["openRel"], "noopener noreferrer")
        self.assertEqual(result["openTarget"], "_blank")
        self.assertEqual(result["openLabel"], "새 탭 열기")
        self.assertEqual(result["downloadLabel"], "HTML 다운로드")
        self.assertEqual(result["downloadType"], "button")
        self.assertFalse(result["frameAfter"])
        self.assertEqual(result["mdHeading"], "마크다운 본문")

    def test_viewer_html_only_report_has_no_mode_toggle(self) -> None:
        report = {
            "id": 22,
            "title": "HTML 단독",
            "summary": "",
            "category": "briefing",
            "status": "published",
            "format": "html",
            "has_html": True,
            "body_md": "",
            "body_html": "<p>html 만 있음</p>",
            "html_view_url": "/api/hubbot/reports/22/html?exp=999&sig=ab",
            "body_len": 0,
            "sections_count": 0,
            "created_at": "2026-11-20T09:00:00Z",
            "updated_at": "2026-11-20T09:00:00Z",
        }
        result = self._run(
            """
openHubBotReportViewer(22);
await __hostTick();
const tools = elementsRef.get('hubbotReportViewerTools');
const modes = tools.children.find(n => n.classList.contains('hbr-mode-toggle'));
const body = elementsRef.get('hubbotReportViewerBody');
const frame = body.children.find(n => n.tagName === 'IFRAME');
return { toolsVisible: !tools.hidden, hasToggle: Boolean(modes), hasFrame: Boolean(frame) };
""",
            api_queue=[{"report": report}],
        )
        self.assertTrue(result["toolsVisible"])
        self.assertFalse(result["hasToggle"])
        self.assertTrue(result["hasFrame"])

    def test_list_card_shows_html_badge_for_html_reports(self) -> None:
        rows = [
            {
                "id": 2,
                "title": "HTML 카드",
                "summary": "s",
                "category": "briefing",
                "status": "published",
                "format": "html",
                "has_html": True,
                "body_len": 10,
                "sections_count": 0,
                "created_at": "2026-11-20T09:00:00Z",
                "updated_at": "2026-11-20T09:00:00Z",
            }
        ]
        result = self._run(
            """
const state = hubBotReportsState;
state.open = true;
hbrEnsureDrawer();
await loadHubBotReports({ force: true });
const list = elementsRef.get('hubbotReportsList');
const card = list.children.find(n => n.classList.contains('hbr-card'));
const top = card.children[0];
const badge = top.children.find(n => n.classList.contains('hbr-html-badge'));
return { hasBadge: Boolean(badge), badgeText: badge ? badge.textContent : '' };
""",
            api_queue=[{"reports": rows}],
        )
        self.assertTrue(result["hasBadge"])
        self.assertEqual(result["badgeText"], "HTML")

    def test_sse_handler_defers_while_viewer_open_and_refreshes_open_list(self) -> None:
        result = self._run(
            """
const state = hubBotReportsState;
// Drawer closed: nothing happens.
window.handleHubBotReportsUpdated();
const afterClosed = apiCallsRef.length;
// Drawer open with viewer closed: a debounced list refresh fires.
state.open = true;
window.handleHubBotReportsUpdated();
runTimers();
await __hostTick();
const afterOpen = apiCallsRef.length;
// Viewer open: no refresh, dirty flag set instead.
state.viewerId = 7;
apiCallsRef.length = 0;
window.handleHubBotReportsUpdated();
runTimers();
await __hostTick();
const afterViewer = apiCallsRef.length;
const dirtyWhileViewer = state.listDirty;
// Viewer closed later flushes the dirty list.
state.viewerId = 0;
window.handleHubBotReportsUpdated();
runTimers();
await __hostTick();
const afterFlush = apiCallsRef.length;
return { afterClosed, afterOpen, afterViewer, dirtyWhileViewer, afterFlush, firstCall: apiCallsRef[0] ? apiCallsRef[0].path : '' };
"""
        )
        self.assertEqual(result["afterClosed"], 0)
        self.assertEqual(result["afterOpen"], 1)
        self.assertEqual(result["afterViewer"], 0)
        self.assertTrue(result["dirtyWhileViewer"])
        self.assertEqual(result["afterFlush"], 1)
        self.assertTrue(result["firstCall"].startswith("/api/hubbot/reports?"))

    def test_stream_binder_listens_for_reports_events_without_duplicates(self) -> None:
        result = self._run(
            """
const stream = { addEventListener(name, fn) { __listeners.stream = __listeners.stream || {}; __listeners.stream[name] = fn; } };
setSource(stream);
hbrBindReportsStream();
const bound = Boolean(__listeners.stream.hubbot_reports_updated);
// Rebinding the same stream must not double-register.
hbrBindReportsStream();
const state = hubBotReportsState;
state.open = true;
__listeners.stream.hubbot_reports_updated();
runTimers();
await __hostTick();
return { bound, listenerNames: Object.keys(__listeners.stream), refreshed: apiCallsRef.length > 0 };
"""
        )
        self.assertTrue(result["bound"])
        self.assertEqual(result["listenerNames"], ["hubbot_reports_updated"])
        self.assertTrue(result["refreshed"])

    def test_viewer_fetches_report_and_renders_safe_dom_body(self) -> None:
        report = {
            "id": 12,
            "title": "주간 브리핑 <script>alert(1)</script>",
            "summary": "요약 <b>텍스트</b>",
            "category": "briefing",
            "status": "published",
            "body_md": "# 안전하게\n\n<script>alert('x')</script> 가 아닌 **본문**",
            "body_len": 40,
            "sections_count": 0,
            "created_at": "2026-11-20T09:00:00Z",
            "updated_at": "2026-11-20T09:00:00Z",
        }
        result = self._run(
            """
openHubBotReportViewer(12);
await __hostTick();
const dlg = elementsRef.get('hubbotReportViewer');
const state = hubBotReportsState;
const bodyText = elementsRef.get('hubbotReportViewerBody').textContent;
const titleText = elementsRef.get('hubbotReportViewerTitle').textContent;
const summaryText = elementsRef.get('hubbotReportViewerSummary').textContent;
const copyLabel = elementsRef.get('hubbotReportViewerCopy').textContent;
const metaText = elementsRef.get('hubbotReportViewerMeta').textContent;
return { open: Boolean(dlg && dlg.attrs.open), title: titleText, summary: summaryText, metaText, bodyContainsScriptTag: bodyText.includes('<script>'), bodyHasBoldText: bodyText.includes('본문'), copyLabel, status: state.viewerError };
""",
            api_queue=[{"report": report}],
        )
        self.assertTrue(result["open"])
        self.assertIn("주간 브리핑", result["title"])
        # The script tag stays literal text: it is never parsed as markup.
        self.assertIn("<script>alert(1)</script>", result["title"])
        self.assertIn("요약 <b>텍스트</b>", result["summary"])
        self.assertFalse(result["bodyContainsScriptTag"])
        self.assertTrue(result["bodyHasBoldText"])
        self.assertEqual(result["copyLabel"], "마크다운 복사")
        self.assertEqual(result["status"], "")
        self.assertIn("생성", result["metaText"])
        self.assertIn("40자", result["metaText"])

    def test_viewer_archive_toggle_patches_status(self) -> None:
        report = {
            "id": 5,
            "title": "장애 회고",
            "summary": "",
            "category": "incident",
            "status": "published",
            "body_md": "본문",
            "created_at": "2026-11-20T09:00:00Z",
            "updated_at": "2026-11-20T09:00:00Z",
        }
        patched = dict(report)
        patched["status"] = "archived"
        result = self._run(
            """
openHubBotReportViewer(5);
await __hostTick();
const archiveBtn = elementsRef.get('hubbotReportViewerArchive');
const before = archiveBtn.textContent;
await hbrToggleViewerArchive();
const after = archiveBtn.textContent;
return { before, after, patchPath: apiCallsRef[1] ? apiCallsRef[1].path : '', patchMethod: apiCallsRef[1] ? apiCallsRef[1].options.method : '', patchBody: apiCallsRef[1] ? apiCallsRef[1].options.body : '', listDirty: hubBotReportsState.listDirty };
""",
            api_queue=[{"report": report}, {"report": patched}],
        )
        self.assertEqual(result["before"], "보관")
        self.assertEqual(result["after"], "복원")
        self.assertEqual(result["patchPath"], "/api/hubbot/reports/5")
        self.assertEqual(result["patchMethod"], "PATCH")
        self.assertEqual(json.loads(result["patchBody"]), {"status": "archived"})
        self.assertTrue(result["listDirty"])

    def test_escape_closes_drawer_but_defers_to_stacked_dialogs(self) -> None:
        result = self._run(
            """
openHubBotReportsDrawer();
await __hostTick();
const drawer = elementsRef.get('hubbotReportsDrawer');
const stacked = new FakeNode('dialog');
stacked.id = 'hubbotReportViewer';
pushOpenDialog(stacked);
let ev = keyEvent({ target: stacked });
fireDocumentKeydown(ev);
const stayedOpen = !drawer.hidden;
clearOpenDialogs();
ev = keyEvent({ target: drawer });
fireDocumentKeydown(ev);
const closedByEscape = drawer.hidden;
return { stayedOpen, closedByEscape };
""",
            api_queue=[{"reports": []}],
        )
        self.assertTrue(result["stayedOpen"])
        self.assertTrue(result["closedByEscape"])

    def test_list_fetch_uses_filters_search_and_archive_toggle(self) -> None:
        result = self._run(
            """
const state = hubBotReportsState;
state.open = true;
state.query = '배포';
state.category = 'incident';
await loadHubBotReports({ force: true });
state.query = '';
state.category = 'all';
state.archived = true;
await loadHubBotReports({ force: true });
return { paths: apiCallsRef.map(c => c.path) };
""",
            api_queue=[{"reports": []}, {"reports": []}],
        )
        self.assertEqual(len(result["paths"]), 2)
        self.assertIn("q=%EB%B0%B0%ED%8F%AC", result["paths"][0])
        self.assertIn("category=incident", result["paths"][0])
        self.assertIn("status=published", result["paths"][0])
        self.assertIn("status=archived", result["paths"][1])
        self.assertNotIn("category=", result["paths"][1])

    def test_list_cards_render_metadata_and_filters(self) -> None:
        rows = [
            {
                "id": 1,
                "title": "주간 브리핑",
                "summary": "이번 주 진행 상황 요약입니다.",
                "category": "briefing",
                "status": "published",
                "body_len": 1234,
                "sections_count": 2,
                "created_at": "2026-11-20T09:00:00Z",
                "updated_at": "2026-11-21T09:00:00Z",
            }
        ]
        result = self._run(
            """
const state = hubBotReportsState;
state.open = true;
hbrEnsureDrawer();
await loadHubBotReports({ force: true });
const list = elementsRef.get('hubbotReportsList');
const card = list.children.find(n => n.classList.contains('hbr-card'));
const badge = card.children[0].children.find(n => n.classList.contains('hbr-badge'));
const title = card.children.find(n => n.classList.contains('hbr-card-title')).textContent;
const meta = card.children.find(n => n.classList.contains('hbr-card-meta')).children[0].textContent;
const search = elementsRef.get('hubbotReportsSearch');
const chips = elementsRef.get('hubbotReportsChips');
const chipLabels = [...chips.children].map(c => c.textContent);
const chipPressed = [...chips.children].map(c => c.attrs['aria-pressed']);
return { title, badge: badge.textContent, badgeTone: badge.className, meta, cardAria: card.attrs['aria-label'], reportId: card.dataset.reportId, searchTag: search.tagName, chipLabels, chipPressed, placeholder: search.placeholder || '' };
""",
            api_queue=[{"reports": rows}],
        )
        self.assertEqual(result["title"], "주간 브리핑")
        self.assertEqual(result["badge"], "브리핑")
        self.assertIn("is-neutral", result["badgeTone"])
        self.assertIn("1.2k자", result["meta"])
        self.assertIn("2 섹션", result["meta"])
        self.assertEqual(result["reportId"], "1")
        self.assertIn("보고서 열기", result["cardAria"])
        self.assertEqual(result["chipLabels"], ["전체", "브리핑", "분석", "장애", "진행", "결정"])
        self.assertEqual(result["chipPressed"][0], "true")
        self.assertTrue(all(v == "false" for v in result["chipPressed"][1:]))
        self.assertEqual(result["searchTag"], "INPUT")
        self.assertIn("보고서 검색", result["placeholder"])

    def test_unsupported_hub_falls_back_to_empty_state(self) -> None:
        result = self._run(
            """
const state = hubBotReportsState;
state.open = true;
hbrEnsureDrawer();
await loadHubBotReports({ force: true });
const list = elementsRef.get('hubbotReportsList');
const empty = list.children.find(n => n.classList.contains('hbr-empty'));
return { unsupported: state.unsupported, hasEmpty: Boolean(empty), emptyTitle: empty ? empty.children[0].textContent : '' };
""",
            api_queue=[{"__reject": {"status": 404, "message": "not found"}}],
        )
        self.assertTrue(result["unsupported"])
        self.assertTrue(result["hasEmpty"])
        self.assertIn("지원하지 않는", result["emptyTitle"])


if __name__ == "__main__":
    unittest.main()
