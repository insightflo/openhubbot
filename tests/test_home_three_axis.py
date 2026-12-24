"""Stage 4 PR-2: home three-axis strip (Chat / Board / Schedule).

Pins the contract of ``web/dashboard/js/08-home-axis.js``: static wiring and
hygiene, the permanent header hide contracts it must not disturb, and its
behavior (Node VM over a small fake DOM).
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
MODULE_PATH = DASH / "js" / "08-home-axis.js"
TEMPLATE_PATH = DASH / "index.template.html"
CSS_PATH = DASH / "styles" / "36-hybrid-bot-ui.css"
BASE_CSS_PATH = DASH / "styles" / "00-tokens-base.css"
SHELL_PATH = DASH / "markup" / "00-shell-board-schedule.html"
DASHBOARD_PATH = ROOT / "dashboard.html"

CSS_MARKER = "/* --- Stage 4 PR-2: home three-axis strip"
FORBIDDEN_TEXT = ("innerHTML", "eval(", "state.peers", "setInterval", "\u2014")

_HARNESS = r"""
const observers = [];
class MutationObserver {
 constructor(cb) { this.cb = cb; this.targets = []; observers.push(this); }
 observe(target, options) { this.targets.push({ target, options }); }
}
function fire(target) {
 for (const ob of observers) if (ob.targets.some(t => t.target === target)) ob.cb([]);
}
let writes = 0;
class El {
 constructor(tag) {
  this.tagName = tag; this.children = []; this.parentNode = null; this.attrs = {};
  this.listeners = {}; this.className = ''; this.id = ''; this._text = ''; this._hidden = false; this.clicks = 0;
 }
 get textContent() { return this._text; }
 set textContent(v) { writes += 1; this._text = String(v); }
 get hidden() { return this._hidden; }
 set hidden(v) { writes += 1; this._hidden = Boolean(v); }
 get classList() { return { contains: n => this.className.split(/\s+/).includes(n) }; }
 setAttribute(n, v) { writes += 1; this.attrs[n] = String(v); }
 getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; }
 append(...nodes) { for (const n of nodes) { n.parentNode = this; this.children.push(n); } }
 after(node) { const p = this.parentNode; node.parentNode = p; p.children.splice(p.children.indexOf(this) + 1, 0, node); }
 addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
 closest(sel) {
  const attr = sel.slice(1, -1);
  let node = this;
  while (node && !(attr in node.attrs)) node = node.parentNode;
  return node;
 }
 click() {
  this.clicks += 1;
  let node = this;
  while (node) { for (const fn of node.listeners.click || []) fn({ target: this }); node = node.parentNode; }
 }
}
function all(node, out = []) { out.push(node); for (const c of node.children) all(c, out); return out; }
const documentElement = new El('html'); documentElement.lang = 'ko';
const body = new El('body');
const canvas = new El('section'); const head = new El('div'); const diag = new El('div');
head.className = 'canvas-head';
canvas.append(head, diag); body.append(canvas); documentElement.append(body);
const sources = {};
for (const id of ['openMessenger', 'toggleBoard', 'toggleSchedule', 'messengerUnread', 'boardReviewBadge', 'schedulePendingBadge']) {
 const el = new El('button'); el.id = id; sources[id] = el; body.append(el);
}
for (const id of ['messengerUnread', 'boardReviewBadge', 'schedulePendingBadge']) { sources[id].hidden = true; sources[id].textContent = '0'; }
const domReady = [];
const document = {
 readyState: __READY__, documentElement, body,
 createElement: tag => new El(tag),
 querySelector: sel => sel === '.canvas > .canvas-head' ? head : null,
 addEventListener: (type, fn) => { if (type === 'DOMContentLoaded') domReady.push(fn); },
};
const $ = id => all(documentElement).find(n => n.id === id) || null;
const strips = () => all(documentElement).filter(n => n.id === 'homeAxisStrip').length;
const view = () => Object.fromEntries(['homeAxisChat', 'homeAxisBoard', 'homeAxisSchedule'].map(id => [id, {
 label: $(id + 'Label').textContent, count: $(id + 'Count').textContent, countHidden: $(id + 'Count').hidden,
 aria: $(id).getAttribute('aria-label'), pressed: $(id).getAttribute('aria-pressed'), cls: $(id).className,
}]));
"""


def _strip_css() -> str:
    css = CSS_PATH.read_text(encoding="utf-8")
    return css[css.index(CSS_MARKER):]


class HomeAxisStaticTest(unittest.TestCase):
    def test_wired_between_helpers_and_topology_and_built(self) -> None:
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        self.assertIn(
            "<!-- @include js/05-pure-helpers-b.js -->\n"
            "<!-- @include js/08-home-axis.js -->\n"
            "<!-- @include js/10-topology-canvas-a.js -->\n",
            template,
        )
        built = DASHBOARD_PATH.read_text(encoding="utf-8")
        self.assertIn(MODULE_PATH.read_text(encoding="utf-8"), built)
        self.assertIn(_strip_css(), built)

    def test_module_and_css_hygiene(self) -> None:
        for path in (MODULE_PATH, CSS_PATH):
            data = path.read_bytes()
            self.assertTrue(data.endswith(b"\n"), path.name)
            self.assertLess(data.count(b"\n"), 2500, path.name)
        for text in (MODULE_PATH.read_text(encoding="utf-8"), _strip_css()):
            for token in FORBIDDEN_TEXT:
                self.assertNotIn(token, text)

    def test_css_motion_hover_and_accent_contract(self) -> None:
        css = _strip_css()
        for banned in ("transition", "will-change", "blur("):
            self.assertIsNone(re.search(re.escape(banned) + r"\s*[:(]?\s*[\w-]", css.split("*/", 2)[-1]), banned)
        for line in css.splitlines():
            if ":hover" in line:
                self.assertTrue(line.startswith("@media (hover: hover){"), line)
        # Every colour override skips the approved yellow Chat button.
        for selector, rules in re.findall(r"(\.home-axis-btn[^{}]*)\{([^{}]*)\}", css):
            if "background:" in rules:
                self.assertIn(":not(.chat-launch)", selector)
        self.assertIn("body.board-mode .home-axis-strip,body.schedule-mode .home-axis-strip{display:none!important}", css)

    def test_header_contracts_untouched(self) -> None:
        css = CSS_PATH.read_text(encoding="utf-8")
        self.assertIn(".top-actions #toggleSchedule{display:none!important}", css)
        self.assertIn(".top-actions #toggleViewSettingsBtn{display:none!important}", css)
        self.assertIn(
            ".chat-launch{display:inline-flex;align-items:center;gap:6px;background:#fee500;"
            "border-color:#e5ce00;color:#191919;font-weight:700}",
            BASE_CSS_PATH.read_text(encoding="utf-8"),
        )
        shell = SHELL_PATH.read_text(encoding="utf-8")
        self.assertIn('id="simplePendingPill"', shell)
        self.assertNotIn("homeAxis", shell)
        self.assertNotIn("CORE_TOP_ACTION_IDS", MODULE_PATH.read_text(encoding="utf-8"))


@unittest.skipUnless(shutil.which("node"), "node is required")
class HomeAxisBehaviorTest(unittest.TestCase):
    def _run(self, scenario: str, ready: str = "'interactive'", before: str = ""):
        source = "\n".join((
            _HARNESS.replace("__READY__", ready),
            before,
            MODULE_PATH.read_text(encoding="utf-8"),
            scenario,
        ))
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "home_axis.js"
            script.write_text(source, encoding="utf-8")
            proc = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_waits_for_dom_ready_and_injects_once(self) -> None:
        out = self._run(
            "const early = strips(); domReady.forEach(fn => fn()); initHomeAxis(); initHomeAxis();\n"
            "console.log(JSON.stringify({early, count: strips(), at: canvas.children.map(c => c.id || c.className),\n"
            " role: $('homeAxisStrip').getAttribute('role'), aria: $('homeAxisStrip').getAttribute('aria-label'), view: view()}));",
            ready="'loading'",
        )
        self.assertEqual((out["early"], out["count"]), (0, 1))
        self.assertEqual(out["at"], ["canvas-head", "homeAxisStrip", ""])
        self.assertEqual(out["role"], "group")
        self.assertTrue(out["aria"])
        self.assertEqual([v["label"] for v in out["view"].values()], ["대화방", "현황판", "일정"])
        self.assertEqual(out["view"]["homeAxisChat"]["cls"], "home-axis-btn chat-launch")
        self.assertIsNone(out["view"]["homeAxisChat"]["pressed"])
        self.assertTrue(all(v["countHidden"] and v["aria"] for v in out["view"].values()))

    def test_mirrors_badges_and_does_not_rewrite_unchanged_dom(self) -> None:
        out = self._run(r"""
const ids = ['messengerUnread', 'boardReviewBadge', 'schedulePendingBadge'];
ids.forEach((id, i) => { sources[id].hidden = false; sources[id].textContent = ['3', '99+', '1'][i]; fire(sources[id]); });
const shown = view();
const before = writes; syncHomeAxis(); const idle = writes - before;
ids.forEach(id => { sources[id].hidden = true; fire(sources[id]); });
console.log(JSON.stringify({shown, idle, cleared: view()}));
""")
        self.assertEqual([v["count"] for v in out["shown"].values()], ["3", "99+", "1"])
        self.assertFalse(any(v["countHidden"] for v in out["shown"].values()))
        self.assertEqual(out["shown"]["homeAxisChat"]["aria"], "대화방, 확인 필요 3건")
        self.assertEqual(out["idle"], 0)
        self.assertTrue(all(v["countHidden"] and v["count"] == "" for v in out["cleared"].values()))
        self.assertEqual(out["cleared"]["homeAxisChat"]["aria"], "대화방")

    def test_lang_and_body_mode_sync(self) -> None:
        out = self._run(r"""
sources.messengerUnread.hidden = false; sources.messengerUnread.textContent = '2';
documentElement.lang = 'en'; fire(documentElement);
const en = view(); const navAria = $('homeAxisStrip').getAttribute('aria-label');
body.className = 'board-mode'; fire(body); const board = view();
body.className = 'schedule-mode'; fire(body); const schedule = view();
documentElement.lang = 'ko'; fire(documentElement);
console.log(JSON.stringify({en, navAria, board, schedule, ko: view()}));
""")
        self.assertEqual([v["label"] for v in out["en"].values()], ["Chat", "Board", "Schedule"])
        self.assertEqual(out["en"]["homeAxisChat"]["aria"], "Chat, 2 need attention")
        self.assertEqual(out["navAria"], "Chat, board and schedule")
        for mode, pressed in (("board", ("true", "false")), ("schedule", ("false", "true"))):
            self.assertEqual((out[mode]["homeAxisBoard"]["pressed"], out[mode]["homeAxisSchedule"]["pressed"]), pressed)
        self.assertEqual(out["ko"]["homeAxisSchedule"]["label"], "일정")

    def test_click_delegation_uses_later_modules_or_legacy_buttons(self) -> None:
        clicks = (
            "['homeAxisChat', 'homeAxisBoard', 'homeAxisSchedule'].forEach(id => $(id + 'Label').click());\n"
            "console.log(JSON.stringify({calls: typeof calls === 'undefined' ? [] : calls,\n"
            " legacy: [sources.openMessenger.clicks, sources.toggleBoard.clicks, sources.toggleSchedule.clicks]}));"
        )
        # Later modules define the mode setters after this module has loaded.
        wired = self._run(
            clicks,
            before="const calls = [];\n"
            "function setBoardMode(open) { calls.push(['board', open]); }\n"
            "function setScheduleMode(open) { calls.push(['schedule', open]); }",
        )
        self.assertEqual(wired, {"calls": [["board", True], ["schedule", True]], "legacy": [1, 0, 0]})
        fallback = self._run(clicks)
        self.assertEqual(fallback, {"calls": [], "legacy": [1, 1, 1]})


if __name__ == "__main__":
    unittest.main()
