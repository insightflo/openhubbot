"""Issue #232: HubBot Brain Settings provider list UI, master-detail view and credential isolation.

Covers:
- Static UI Gate hygiene for the touched dashboard modules.
- Real headless Chrome CDP scenarios for the provider list (icons, server-driven
  grouping, search filtering, tick focus preservation, detail header/status/sticky
  footer geometry, saveIntent flows, theme contrast and narrow viewport layout).
- Backend credential isolation in ``hubbot_auth.ts`` (provider switch + connection probe).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
PROVIDER_LIST_JS = ROOT / "web" / "dashboard" / "js" / "79-hubbot-provider-list.js"
DRAWER_JS = ROOT / "web" / "dashboard" / "js" / "70-hubbot-drawer.js"
JOBS_JS = ROOT / "web" / "dashboard" / "js" / "78-hubbot-jobs.js"
WEB_SEARCH_JS = ROOT / "web" / "dashboard" / "js" / "73-hubbot-web-search.js"
ROUTINES_JS = ROOT / "web" / "dashboard" / "js" / "74-hubbot-routines.js"
CHAT_CSS = ROOT / "web" / "dashboard" / "styles" / "10-hubbot-chat.css"
DIALOG_MARKUP = ROOT / "web" / "dashboard" / "markup" / "10-dialogs-core.html"
AUTH_TS = ROOT / "hubbot_auth.ts"
DASHBOARD_DIR = ROOT / "web" / "dashboard"

EM_DASH = "\u2014"


# ---------------------------------------------------------------------------
# Generic helpers (markup / CSS / JS extraction)
# ---------------------------------------------------------------------------


def _extract_styles(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<style\b[^>]*>([\s\S]*?)</style>", html, re.IGNORECASE)]


def _extract_dialog_html(html: str, dialog_id: str) -> str:
    m = re.search(
        r'<dialog\s+id="' + re.escape(dialog_id) + r'"[^>]*>[\s\S]*?</dialog>',
        html,
        re.IGNORECASE,
    )
    if m is None:
        raise AssertionError(f'Could not find <dialog id="{dialog_id}"> in dashboard.html')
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


def _skip_js_string(src: str, start: int) -> int:
    """Return the index just past a JS string/template literal starting at ``start``."""
    quote = src[start]
    i = start + 1
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            return i + 1
        i += 1
    raise AssertionError("unterminated JS string literal")


def _skip_js_trivia(src: str, i: int) -> int:
    n = len(src)
    while i < n:
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        break
    return i


def _scan_balanced_block(src: str, brace_idx: int) -> int:
    """Given the index of an opening ``{``, return the index just past its match."""
    depth = 0
    i = brace_idx
    n = len(src)
    while i < n:
        ch = src[i]
        if ch in ('"', "'", "`"):
            i = _skip_js_string(src, i)
            continue
        if src.startswith("//", i) or src.startswith("/*", i):
            i = _skip_js_trivia(src, i)
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise AssertionError("unbalanced JS braces while extracting code")


def _extract_js_function(src: str, name: str) -> str:
    m = re.search(r"^(?:async\s+)?function\s+" + re.escape(name) + r"\s*\(", src, re.M)
    if m is None:
        raise AssertionError(f"Could not find JS function {name!r}")
    start = m.start()
    i = src.index("(", m.start())
    depth = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch in ('"', "'", "`"):
            i = _skip_js_string(src, i)
            continue
        if src.startswith("//", i) or src.startswith("/*", i):
            i = _skip_js_trivia(src, i)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                break
        i += 1
    brace = src.index("{", i)
    end = _scan_balanced_block(src, brace)
    return src[start:end]


def _extract_js_const(src: str, name: str) -> str:
    m = re.search(r"^const\s+" + re.escape(name) + r"\s*=", src, re.M)
    if m is None:
        raise AssertionError(f"Could not find JS const {name!r}")
    start = m.start()
    i = m.end()
    n = len(src)
    depth = 0
    while i < n:
        ch = src[i]
        if ch in ('"', "'", "`"):
            i = _skip_js_string(src, i)
            continue
        if src.startswith("//", i) or src.startswith("/*", i):
            i = _skip_js_trivia(src, i)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == ";" and depth <= 0:
            return src[start : i + 1]
        i += 1
    raise AssertionError(f"unterminated JS const {name!r}")


def _extract_tab_id_declarations(src: str) -> str:
    start = src.index("const HUBBOT_TAB_IDS")
    end_marker = "HUBBOT_PANEL_IDS.push('hubbotPanelModels');"
    end = src.index(end_marker, start) + len(end_marker)
    return src[start:end]


# ---------------------------------------------------------------------------
# Static contract tests
# ---------------------------------------------------------------------------


class HubBotProviderListStaticGateTests(unittest.TestCase):
    def test_authored_modules_under_2500_lines_with_trailing_newline(self) -> None:
        authored = sorted(
            p
            for sub in ("js", "styles", "markup")
            for p in (DASHBOARD_DIR / sub).iterdir()
            if p.is_file()
        )
        self.assertTrue(authored, "no authored dashboard files found")
        for path in authored:
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                line_count = text.count("\n") + (0 if text.endswith("\n") else 1)
                self.assertLess(line_count, 2500, f"{path.name} is {line_count} lines (>= 2500)")
                self.assertTrue(text.endswith("\n"), f"{path.name} does not end with a trailing newline")

    def test_provider_list_and_drawer_modules_stay_under_cap(self) -> None:
        for path in (PROVIDER_LIST_JS, DRAWER_JS, JOBS_JS):
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                self.assertLess(text.count("\n"), 2500)
                self.assertTrue(text.endswith("\n"))

    def test_zero_unsafe_dom_sinks_in_touched_modules(self) -> None:
        for path in (PROVIDER_LIST_JS, DRAWER_JS, JOBS_JS):
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function"):
                    self.assertNotIn(forbidden, text, f"{path.name} must not use {forbidden}")

    def test_zero_new_em_dashes_in_touched_files(self) -> None:
        for path in (PROVIDER_LIST_JS, DRAWER_JS, JOBS_JS, CHAT_CSS):
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                self.assertNotIn(EM_DASH, text, f"{path.name} contains a U+2014 em dash")
        dash_html = DASHBOARD_PATH.read_text(encoding="utf-8")
        dialog_block = _extract_dialog_html(dash_html, "hubbotSettingsDialog")
        self.assertNotIn(EM_DASH, dialog_block)
        self.assertNotIn(EM_DASH, _extract_dialog_html(DIALOG_MARKUP.read_text(encoding="utf-8"), "hubbotSettingsDialog"))

    def test_provider_icons_use_current_color_strokes(self) -> None:
        js = PROVIDER_LIST_JS.read_text(encoding="utf-8")
        self.assertIn("function hubBotProviderIconSvg(providerId)", js)
        icon_fn = _extract_js_function(js, "hubBotProviderIconSvg")
        self.assertIn("stroke', 'currentColor'", icon_fn)
        self.assertIn("fill', 'none'", icon_fn)
        self.assertIn("createElementNS(HUBBOT_PROVIDER_SVG_NS", icon_fn)
        self.assertIn("'aria-hidden', 'true'", icon_fn)
        # Per-service icon shapes must not hardcode hex colors; strokes/fills use currentColor.
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b", icon_fn), "icon shapes must not hardcode hex colors")
        self.assertIn("'currentColor'", icon_fn)
        # Distinct service glyphs exist (not one shared fallback).
        for service in ("openai", "anthropic", "gemini", "xai", "ocx-proxy", "oauth-direct", "opencode", "ollama", "deepseek"):
            self.assertIn(f"case '{service}':", icon_fn, f"missing icon case for {service}")

    def test_search_input_blocks_enter_submit_and_no_select_in_provider_rows(self) -> None:
        js = PROVIDER_LIST_JS.read_text(encoding="utf-8")
        self.assertIn("search.id = 'hubbotProviderSearch'", js)
        self.assertIn("if (event.key === 'Enter')", js)
        self.assertIn("event.preventDefault();", js)
        self.assertIn("event.stopPropagation();", js)
        # Rows are buttons (1-click), not native selects.
        rows_fn = _extract_js_function(js, "hubBotProviderRowButton")
        self.assertIn("el('button', 'hubbot-prov-row')", rows_fn)
        self.assertNotIn("createElement('select')", js)

    def test_ui_gate_dom_style_regressions_absent(self) -> None:
        css = CHAT_CSS.read_text(encoding="utf-8")
        # New provider picker rules keep transitions <= 150ms.
        for m in re.finditer(r"transition\s*:\s*([^;}]+)", css):
            value = m.group(1)
            for dur in re.finditer(r"(\d*\.?\d+)(ms|s)\b", value):
                amount = float(dur.group(1)) * (1000 if dur.group(2) == "s" else 1)
                self.assertLessEqual(amount, 150.0, f"transition exceeds 150ms: {value}")
        # Provider picker uses the single brand accent token, no legacy blue hex values.
        start = css.index("/* --- HubBot provider picker")
        block = css[start:]
        self.assertNotIn("#245fc2", block.lower())
        self.assertNotIn("#91b6ff", block.lower())
        self.assertNotIn("border-left:", block)
        self.assertIn("@media(max-width:760px)", block)
        self.assertIn("@media(prefers-reduced-motion:reduce)", block)
        # Permanent hide contracts untouched.
        hybrid_css = (ROOT / "web" / "dashboard" / "styles" / "36-hybrid-bot-ui.css").read_text(encoding="utf-8")
        self.assertIn(".kt-react-row{display:none!important}", hybrid_css)
        self.assertIn("#boardSavedViewsBar{display:none!important}", hybrid_css)
        self.assertIn("#schedViewAgendaBtn{display:none!important}", hybrid_css)

    def test_unified_provider_tab_and_hidden_key_navigation_contract(self) -> None:
        markup = DIALOG_MARKUP.read_text(encoding="utf-8")
        self.assertIn('id="hubbotTabSub" class="hubbot-tab" role="tab" aria-selected="true" tabindex="0" aria-controls="hubbotPanelSub">제공자</button>', markup)
        key_button = re.search(r'<button[^>]*id="hubbotTabKey"[^>]*>', markup)
        self.assertIsNotNone(key_button)
        self.assertIn('class="hubbot-tab"', key_button.group(0))
        self.assertIn('aria-hidden="true"', key_button.group(0))
        self.assertIn('tabindex="-1"', key_button.group(0))
        self.assertIn('id="hubbotPanelKey" class="hubbot-panel" role="tabpanel" aria-labelledby="hubbotTabSub"', markup)
        onboarding = (ROOT / "web" / "dashboard" / "js" / "20-onboarding-guide.js").read_text(encoding="utf-8")
        self.assertIn("setTxt('#hubbotTabSub', '제공자', 'Providers');", onboarding)
        css = CHAT_CSS.read_text(encoding="utf-8")
        self.assertIn("#hubbotTabKey{display:none!important}", css)
        self.assertIn("#hubbotPanelSub:not(.is-provider-detail) #hubbotSubIntro", css)
        self.assertIn("#hubbotPanelSub:not(.is-provider-detail) #hubbotSubCards", css)
        self.assertIn("#hubbotPanelSub:not(.is-provider-detail) #hubbotOauthCard", css)
        self.assertIn("#hubbotPanelSub:not(.is-provider-detail) #hubbotAuthCard{display:none!important}", css)
        jobs = JOBS_JS.read_text(encoding="utf-8")
        # Roving focus walks the visible [role=tab] buttons in DOM order, so the
        # hidden #hubbotTabKey is skipped and 모델 설정 sits between 제공자 and 운영 동작.
        self.assertIn("function hubBotRovableTabs()", jobs)
        self.assertIn("hubBotNextTabIndex(current < 0 ? 0 : current, event.key, tabs.length)", jobs)
        self.assertIn("if (next && next.id) activateHubBotTab(next.id, true);", jobs)
        self.assertIn("footerMode === 'master' || footerMode === 'detail-sub'", jobs)
        # The new model tiers tab keeps the 3 hubbot-tab (non-extra) contract.
        self.assertEqual(markup.count('class="hubbot-tab"'), 3)
        self.assertIn(
            'id="hubbotTabModels" class="hubbot-tab hubbot-tab-extra" role="tab" aria-selected="false" tabindex="-1" aria-controls="hubbotPanelModels"',
            markup,
        )
        self.assertIn(
            'id="hubbotPanelModels" class="hubbot-panel" role="tabpanel" aria-labelledby="hubbotTabModels" tabindex="0" hidden',
            markup,
        )
        # Tab order: 제공자 | 모델 설정 | 운영 동작 | ...
        self.assertLess(markup.index('id="hubbotTabSub"'), markup.index('id="hubbotTabModels"'))
        self.assertLess(markup.index('id="hubbotTabModels"'), markup.index('id="hubbotTabOps"'))
        # The 모델 설정 / drill-down controls are wired in the jobs module.
        for wiring in (
            "if ($('hubbotModelsEditPrimaryBtn')) $('hubbotModelsEditPrimaryBtn').addEventListener('click'",
            "if ($('hubbotFrontierProvider')) $('hubbotFrontierProvider').addEventListener('change'",
            "if ($('hubbotFrontierReasoningGroup')) {",
            "if ($('hubbotMemNewBtn')) $('hubbotMemNewBtn').addEventListener('click', () => openHubBotMemForm(null));",
            "if ($('hubbotMemFormBackBtn')) $('hubbotMemFormBackBtn').addEventListener('click', () => closeHubBotMemForm());",
            "if ($('hubbotMissionNewBtn')) $('hubbotMissionNewBtn').addEventListener('click', () => openHubBotMissionForm());",
            "if ($('hubbotRoutineNewBtn')) $('hubbotRoutineNewBtn').addEventListener('click', () => openHubBotRoutineForm(null));",
            "if ($('hubbotRoutineFormBackBtn')) $('hubbotRoutineFormBackBtn').addEventListener('click', () => closeHubBotRoutineForm());",
        ):
            with self.subTest(wiring=wiring):
                self.assertIn(wiring, jobs)

    def test_touched_js_files_pass_node_check(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for JS syntax verification")
        for path in (DRAWER_JS, JOBS_JS, PROVIDER_LIST_JS):
            with self.subTest(file=path.name):
                proc = subprocess.run([node, "--check", str(path)], capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, 0, f"node --check failed for {path.name}: {proc.stderr}")

    def test_dashboard_build_parity(self) -> None:
        bun = shutil.which("bun")
        node = shutil.which("node")
        self.assertIsNotNone(bun, "bun is required for dashboard build check")
        self.assertIsNotNone(node, "node is required for dashboard build check")
        script = ROOT / "scripts" / "build_dashboard.mjs"
        for runner in (bun, node):
            proc = subprocess.run([runner, str(script), "--check"], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0, f"{Path(runner).name} build_dashboard --check failed:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("dashboard.html is up to date", proc.stdout)


# ---------------------------------------------------------------------------
# Headless Chrome harness page assembly
# ---------------------------------------------------------------------------

_BOOTSTRAP_JS = r"""
const $ = id => document.getElementById(id);
let lang = 'ko';
function text(value) { return value == null ? '' : String(value); }
function t(ko, en) { return lang === 'en' ? text(en == null ? ko : en) : text(ko == null ? en : ko); }
function el(tag, className, content) {
 const node = document.createElement(tag);
 if (className) node.className = className;
 if (content != null) node.textContent = text(content);
 return node;
}
function createKubaiIcon(name, opts = {}) {
 const svgNode = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
 svgNode.setAttribute('class', 'ktm-ico kub-ico');
 svgNode.setAttribute('viewBox', '0 0 24 24');
 svgNode.setAttribute('aria-hidden', 'true');
 return svgNode;
}
let hubBotConfigCache = null;
let hubBotAuthFlow = null;
let hubBotMemoriesCache = [];
let hubBotMissionsCache = [];
let hubBotMemoriesAvailable = true;
let hubBotMissionsAvailable = true;
let hubBotSkillsCache = [];
let hubBotEnabledSkillsCache = [];
let hubBotSkillsAvailable = true;
let hubBotDreamAvailable = false;
let hubBotDreamLastRun = null;
let hubBotDreamSummaryCache = '';
let hubBotEvolutionsCache = [];
let hubBotEvolutionsAvailable = false;
let hubBotDefaultGuidelinesSeedAvailable = true;
let hubBotReasoningEffort = 'auto';
let hubBotReasoningRendered = '';
let hubBotReasoningWired = false;
let hubBotOpenCodeCardParts = null;
let hubBotOpenCodeDecisionParts = null;
let hubBotOpenCodeWired = false;
let hubBotFallbackProvider = 'none';
let hubBotFallbackWired = false;
function hubBotSnapshot() {
 const cfg = hubBotConfigCache && typeof hubBotConfigCache === 'object' ? hubBotConfigCache : {};
 return {
  id: 'hubbot', room_id: 'direct:hubbot', name: '허브봇', display_name: '허브봇',
  mode: text(cfg.mode) || 'autonomous', activity: 'idle', online: true, avatar_id: 'spark', avatar_color: 'teal',
  provider: text(cfg.provider) || 'none', model: text(cfg.model),
 };
}
async function loadHubBotSkills() {}
async function loadHubBotDreamHistory() {}
async function loadHubBotEvolutions() {}
async function loadHubBotRoutines() {}
async function loadHubBotJobs() {}
function applyHubBotDecisionProviderDefaults() {
 const sel = $('hubbotDecisionProvider');
 if (!sel) return;
 const def = hubBotDecisionProviderDefaultsFor(hubBotConfigCache, sel.value);
 if ($('hubbotDecisionModel')) $('hubbotDecisionModel').value = def.model;
 if ($('hubbotDecisionBaseUrl')) $('hubbotDecisionBaseUrl').value = def.baseUrl;
}
function renderHubBotApiProviderOptions() {}
function renderHubBotDecisionSection() {}
function syncHubBotReasoningGroup() {}
function syncHubBotAutonomyToggle() {}
function hubBotWatchdogEnabled(cfg) { return true; }
function hubBotMainKeyStatusText(cfg) { return ''; }
function hubBotKeyPlaceholder(hasSavedKey) { return ''; }
function hubBotMainKeySaved(cfg) { return false; }
function renderHubBotDefaultGuidelines() {}
function renderHubBotMemories() {}
function renderHubBotMissions() {}
function renderHubBotRoutines() {}
function renderHubBotJobs() {}
function hubBotDefaultGuidelines() { return []; }
function clipText(value, max) { const str = text(value); return str.length > max ? str.slice(0, max) + '…' : str; }
function status(id, message, kind) {
 const node = $(id);
 if (!node) return;
 node.textContent = text(message);
 node.hidden = !text(message).trim();
 node.classList.toggle('error', kind === 'error');
 node.classList.toggle('success', kind === 'success');
}
function showToast() {}
function isHubBotEndpointMissing() { return false; }
function hubBotOptionalGet() { return Promise.resolve(null); }
function normalizeUsageReceipt() { return null; }
function formatUsageReceiptBadge() { return ''; }
function renderHubBotNeedsYouBar() {}
async function api(path, opts) {
 window.__apiCalls = window.__apiCalls || [];
 window.__apiCalls.push({ path, method: (opts && opts.method) || 'GET', body: opts && opts.body ? JSON.parse(opts.body) : null });
 return { routines: [], memories: [] };
}
"""

_WIRE_JS = r"""
for (const id of HUBBOT_TAB_IDS) {
 const tab = $(id);
 if (!tab) continue;
 tab.addEventListener('click', () => activateHubBotTab(id, false));
}
window.__hubbotFormSubmitCount = 0;
window.__hubbotSaveInvoked = 0;
const __hubbotSettingsForm = $('hubbotSettingsForm');
if (__hubbotSettingsForm) {
 __hubbotSettingsForm.addEventListener('submit', event => {
  event.preventDefault();
  window.__hubbotFormSubmitCount += 1;
  const __dlg = $('hubbotSettingsDialog');
  const __mode = __dlg && __dlg.dataset ? __dlg.dataset.footerMode : '';
  if (__mode === 'master' || __mode === 'detail-sub') return;
  window.__hubbotSaveInvoked += 1;
 });
}
window.__searchEnter = { keydowns: 0, prevented: 0 };
const __hubbotSearchProbe = $('hubbotProviderSearch');
if (__hubbotSearchProbe) {
 __hubbotSearchProbe.addEventListener('keydown', event => {
  if (event.key !== 'Enter') return;
  window.__searchEnter.keydowns += 1;
  if (event.defaultPrevented) window.__searchEnter.prevented += 1;
 });
}
"""

_HELPERS_JS = r"""
function __rect(node) {
 if (!node) return null;
 const b = node.getBoundingClientRect();
 return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, width: b.width, height: b.height };
}
function __visibleRect() {
 const dlg = $('hubbotSettingsDialog');
 const dr = dlg.getBoundingClientRect();
 const vis = {
  left: Math.max(dr.left, 0),
  top: Math.max(dr.top, 0),
  right: Math.min(dr.right, window.innerWidth),
  bottom: Math.min(dr.bottom, window.innerHeight),
 };
 return { dialog: __rect(dlg), visible: vis, innerWidth: window.innerWidth, innerHeight: window.innerHeight };
}
function __isInside(rect, area, tol) {
 const t2 = tol == null ? 1.5 : tol;
 return !!rect && rect.width > 0 && rect.height > 0
  && rect.left >= area.left - t2 && rect.right <= area.right + t2
  && rect.top >= area.top - t2 && rect.bottom <= area.bottom + t2;
}
function __isShown(node) {
 if (!node) return false;
 if (node.hidden) return false;
 if (node.closest && node.closest('[hidden]')) return false;
 const cs = getComputedStyle(node);
 return cs.display !== 'none' && cs.visibility !== 'hidden';
}
function __parseRgb(str) {
 const m = /rgba?\(([^)]+)\)/.exec(str || '');
 if (!m) return null;
 const parts = m[1].split(/[,\s\/]+/).filter(Boolean).map(Number);
 if (parts.length < 3 || parts.slice(0, 3).some(n => !Number.isFinite(n))) return null;
 return parts;
}
function __luminance(rgb) {
 const lin = rgb.slice(0, 3).map(v => {
  const c = v / 255;
  return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
 });
 return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
}
function __contrast(fg, bg) {
 const a = __luminance(fg), b = __luminance(bg);
 const hi = Math.max(a, b), lo = Math.min(a, b);
 return (hi + 0.05) / (lo + 0.05);
}
function __effectiveBackground(node) {
 let cur = node;
 while (cur && cur !== document.documentElement) {
  const rgb = __parseRgb(getComputedStyle(cur).backgroundColor);
  if (rgb && (rgb.length < 4 || rgb[3] > 0.99)) return rgb;
  cur = cur.parentElement;
 }
 return __parseRgb(getComputedStyle(document.body).backgroundColor) || [0, 0, 0];
}
function __contrastInfo(node) {
 if (!node) return null;
 const cs = getComputedStyle(node);
 const fg = __parseRgb(cs.color);
 const bg = __effectiveBackground(node);
 if (!fg || !bg) return null;
 return {
  ratio: __contrast(fg, bg),
  color: cs.color,
  bg: 'rgb(' + bg.slice(0, 3).join(',') + ')',
  fontSize: cs.fontSize,
  fontWeight: cs.fontWeight,
  text: text(node.textContent).trim().slice(0, 40),
 };
}
function __overflowReport(rootSel) {
 const root = document.querySelector(rootSel);
 const area = __visibleRect().visible;
 const offenders = [];
 if (root) {
  for (const node of root.querySelectorAll('*')) {
   if (!__isShown(node)) continue;
   const r = __rect(node);
   if (!r || r.width <= 0 || r.height <= 0) continue;
   if (r.right > area.right + 1.5 || r.left < area.left - 1.5) {
    offenders.push({
     tag: node.tagName,
     id: node.id || null,
     cls: typeof node.className === 'string' ? node.className : '',
     rect: r,
    });
    if (offenders.length >= 6) break;
   }
  }
 }
 return offenders;
}
const __HUBBOT_TEST_PROVIDERS = [
 ['openai', 'OpenAI', 'api_key', 'https://api.openai.com/v1', 'gpt-4.1-mini', false, 'disconnected', ''],
 ['anthropic', 'Anthropic (Claude)', 'api_key', 'https://api.anthropic.com', 'claude-sonnet-4-5', true, 'connected', 'sk-aaa...3f2c'],
 ['gemini', 'Google Gemini', 'api_key', 'https://generativelanguage.googleapis.com', 'gemini-2.5-flash', false, 'disconnected', ''],
 ['zai', 'Z.AI GLM Coding Plan', 'api_key', 'https://api.z.ai/api/coding/paas/v4', 'glm-5.3', false, 'disconnected', ''],
 ['zhipu-bigmodel', 'Zhipu BigModel (CN)', 'api_key', 'https://open.bigmodel.cn/api/coding/paas/v4', 'glm-5.3', false, 'disconnected', ''],
 ['xai', 'xAI (Grok API)', 'api_key', 'https://api.x.ai/v1', 'grok-4', false, 'disconnected', ''],
 ['deepseek', 'DeepSeek', 'api_key', 'https://api.deepseek.com', 'deepseek-chat', false, 'disconnected', ''],
 ['moonshot', 'Moonshot (Kimi API)', 'api_key', 'https://api.moonshot.ai/v1', 'kimi-k2', false, 'disconnected', ''],
 ['qwen-cloud', 'Qwen DashScope', 'api_key', 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1', 'qwen3-coder-plus', false, 'disconnected', ''],
 ['minimax', 'MiniMax', 'api_key', 'https://api.minimax.io/v1', 'MiniMax-M1', false, 'disconnected', ''],
 ['groq', 'Groq', 'api_key', 'https://api.groq.com/openai/v1', 'llama-3.3-70b-versatile', false, 'disconnected', ''],
 ['cerebras', 'Cerebras', 'api_key', 'https://api.cerebras.ai/v1', 'llama-3.3-70b', false, 'disconnected', ''],
 ['openrouter', 'OpenRouter', 'api_key', 'https://openrouter.ai/api/v1', 'openai/gpt-4.1-mini', false, 'disconnected', ''],
 ['opencode', 'OpenCode Zen (Free)', 'api_key', 'https://opencode.ai/zen/v1', 'deepseek-v4.1-flash-free', false, 'disconnected', ''],
 ['ollama', 'Ollama Custom OpenAI', 'api_key', 'http://127.0.0.1:11434/v1', 'llama3.1', false, 'disconnected', ''],
 ['openai-compat', 'Custom OpenAI 호환', 'api_key', '', '', false, 'disconnected', ''],
 ['chatgpt-sub', 'ChatGPT 구독 (Codex Device Auth)', 'subscription', '', 'gpt-5-codex', true, 'connected', 'CLI 로그인됨'],
 ['claude-sub', 'Claude 구독 (공식 CLI 로그인)', 'subscription', '', 'claude-sonnet-4-5', false, 'installed', 'CLI 설치됨 · 로그인 필요'],
 ['grok-sub', 'Grok 구독 (Device Auth)', 'subscription', '', 'grok-4', false, 'disconnected', ''],
 ['gemini-sub', 'Gemini 구독 (공식 CLI 로그인)', 'subscription', '', 'gemini-2.5-flash', false, 'disconnected', ''],
 ['ocx-proxy', 'OpenCodex (ocx) 로컬 게이트웨이', 'subscription', 'http://127.0.0.1:8080/v1', 'glm-zcode/glm-5.3', false, 'disconnected', ''],
 ['oauth-bearer', 'OAuth / 구독 토큰 직접 연결', 'subscription', 'https://api.openai.com/v1', 'gpt-4.1-mini', false, 'disconnected', ''],
];
function __hubBotTestProviders(overridesById) {
 const map = overridesById || {};
 return __HUBBOT_TEST_PROVIDERS.map(row => {
  const entry = {
   id: row[0],
   label: row[1],
   auth_type: row[2],
   default_base_url: row[3],
   default_model: row[4],
   connected: row[5],
   connection_status: row[6],
   connection_hint: row[7],
  };
  if (map[row[0]]) Object.assign(entry, map[row[0]]);
  return entry;
 });
}
function __hubBotTestConfig(overrides) {
 const cfg = {
  provider: 'anthropic',
  auth_type: 'api_key',
  base_url: 'https://api.anthropic.com',
  model: 'claude-sonnet-4-5',
  has_api_key: true,
  api_key_hint: 'sk-aaa...3f2c',
  has_oauth_token: false,
  oauth_connected: false,
  mode: 'autonomous',
  providers: __hubBotTestProviders(),
  reasoning_capabilities: { levels: ['auto', 'off', 'low', 'medium', 'high'], supported: ['auto', 'off', 'low', 'medium', 'high'], by_provider: {} },
  decision_mode: 'off',
  decision_provider: 'none',
  decision_model: '',
  fallback_provider: 'none',
  frontier_provider: 'none',
  web_search_provider: 'firecrawl',
 };
 return Object.assign(cfg, overrides || {});
}
"""

# ---------------------------------------------------------------------------
# Browser scenarios
# ---------------------------------------------------------------------------

_SCENARIO_BROWSE = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();

 const collect = () => {
  const rows = Array.from(document.querySelectorAll('.hubbot-prov-row'));
  const ids = sel => Array.from(document.querySelectorAll(sel + ' .hubbot-prov-row')).map(r => r.dataset.providerId);
  return {
   connectedLabel: $('hubbotProviderConnectedLabel') ? $('hubbotProviderConnectedLabel').textContent : null,
   subLabel: $('hubbotProviderSubLabel') ? $('hubbotProviderSubLabel').textContent : null,
   apiLabel: $('hubbotProviderApiLabel') ? $('hubbotProviderApiLabel').textContent : null,
   webSearchLabel: $('hubbotProviderWebSearchLabel') ? $('hubbotProviderWebSearchLabel').textContent : null,
   decisionLabel: $('hubbotProviderDecisionLabel') ? $('hubbotProviderDecisionLabel').textContent : null,
   connected: ids('#hubbotProviderConnectedGroup'),
   subscription: ids('#hubbotProviderSubGroup'),
   api: ids('#hubbotProviderApiGroup'),
   websearch: ids('#hubbotProviderWebSearchGroup'),
   decision: ids('#hubbotProviderDecisionGroup'),
   visible: rows.filter(r => __isShown(r)).map(r => r.dataset.providerId),
   connectedGroupHidden: $('hubbotProviderConnectedGroup').hidden,
   connectedSectionHidden: $('hubbotProviderConnectedSection').hidden,
   subSectionHidden: $('hubbotProviderSubSection').hidden,
   apiSectionHidden: $('hubbotProviderApiSection').hidden,
   webSearchSectionHidden: $('hubbotProviderWebSearchSection').hidden,
   subGroupHidden: $('hubbotProviderSubGroup').hidden,
   apiGroupHidden: $('hubbotProviderApiGroup').hidden,
   webSearchGroupHidden: $('hubbotProviderWebSearchGroup').hidden,
   connectedEmptyHidden: $('hubbotProviderConnectedEmpty').hidden,
   searchEmptyHidden: $('hubbotProviderSearchEmpty').hidden,
   searchShown: __isShown($('hubbotProviderSearch')),
   decisionRowText: $('hubbotProviderDecisionGroup') && $('hubbotProviderDecisionGroup').querySelector('.hubbot-prov-row-title') ? $('hubbotProviderDecisionGroup').querySelector('.hubbot-prov-row-title').textContent : null,
   decisionPill: $('hubbotProviderDecisionGroup') && $('hubbotProviderDecisionGroup').querySelector('.hubbot-prov-row-pill') ? $('hubbotProviderDecisionGroup').querySelector('.hubbot-prov-row-pill').textContent : null,
   defaultTitle: $('hubbotProviderDefaultTitle') ? $('hubbotProviderDefaultTitle').textContent : null,
   footerMode: dlg.dataset.footerMode,
   legacyShown: {
    intro: __isShown($('hubbotSubIntro')),
    cards: __isShown($('hubbotSubCards')),
    oauth: __isShown($('hubbotOauthCard')),
    auth: __isShown($('hubbotAuthCard')),
   },
  };
 };

 const rows = Array.from(document.querySelectorAll('.hubbot-prov-row'));
 const icons = {};
 for (const row of rows) {
  const svgNode = row.querySelector('svg');
  const children = svgNode ? Array.from(svgNode.children) : [];
  icons[row.dataset.providerId] = {
   hasSvg: !!svgNode,
   inIconSlot: !!row.querySelector('.hubbot-prov-ico svg'),
   stroke: svgNode ? svgNode.getAttribute('stroke') : null,
   fill: svgNode ? svgNode.getAttribute('fill') : null,
   ariaHidden: svgNode ? svgNode.getAttribute('aria-hidden') : null,
   childCount: children.length,
   shape: children.map(c => c.tagName + ':' + text(c.getAttribute('d') || c.getAttribute('cx') || c.getAttribute('x') || '')).join('|'),
   computedStroke: svgNode ? getComputedStyle(svgNode).stroke : null,
   pill: row.querySelector('.hubbot-prov-row-pill').textContent,
   pillClass: row.querySelector('.hubbot-prov-row-pill').className,
   pillColor: getComputedStyle(row.querySelector('.hubbot-prov-row-pill')).color,
   rowColor: getComputedStyle(row.querySelector('.hubbot-prov-row-title')).color,
   hidden: row.hidden,
   tag: row.tagName,
   kind: row.dataset.providerKind,
  };
 }

 const contrastBrowse = {
  rowTitle: __contrastInfo(document.querySelector('.hubbot-prov-row .hubbot-prov-row-title')),
  rowSub: __contrastInfo(document.querySelector('.hubbot-prov-row .hubbot-prov-row-sub')),
  pillOk: __contrastInfo(document.querySelector('.hubbot-prov-row-pill.is-ok')),
  pillOff: __contrastInfo(document.querySelector('.hubbot-prov-row-pill.is-off')),
  pillWarn: __contrastInfo(document.querySelector('.hubbot-prov-row-pill.is-warn')),
  sectionTitle: __contrastInfo($('hubbotProviderConnectedLabel')),
  defaultTitle: __contrastInfo($('hubbotProviderDefaultTitle')),
  defaultSub: __contrastInfo($('hubbotProviderDefaultSub')),
  search: __contrastInfo($('hubbotProviderSearch')),
  closeButton: __contrastInfo($('hubbotCloseBtn')),
 };

 const baseGroups = collect();
 const geometry = {
  area: __visibleRect(),
  overflow: __overflowReport('#hubbotProviderMasterShell'),
  rowRects: rows.slice(0, 4).map(r => ({ id: r.dataset.providerId, rect: __rect(r), searchWidth: $('hubbotProviderSearch').getBoundingClientRect().width })),
  dialogBg: getComputedStyle(dlg).backgroundColor,
  searchWidth: $('hubbotProviderSearch').getBoundingClientRect().width,
  searchMaxWidth: getComputedStyle($('hubbotProviderSearch')).maxWidth,
  masterOverflowX: getComputedStyle($('hubbotProviderMasterShell')).overflowX,
  stickyPosition: getComputedStyle(document.querySelector('.hubbot-sticky-foot')).position,
  rowTransition: getComputedStyle(document.querySelector('.hubbot-prov-row')).transitionDuration,
 };

 // Server-driven grouping: flip provider states and re-render.
 hubBotConfigCache = __hubBotTestConfig({
  providers: __hubBotTestProviders({
   openai: { connected: true, connection_status: 'connected', connection_hint: 'sk-ooo...9999', base_url: 'https://api.openai.com/v1' },
   anthropic: { connected: false, connection_status: 'disconnected', connection_hint: '' },
   'chatgpt-sub': { connected: false, connection_status: 'disconnected', connection_hint: '' },
   'oauth-bearer': { connected: true, connection_status: 'connected', connection_hint: 'tok-9a1b...2c4d', base_url: 'http://127.0.0.1:8080/v1' },
  }),
 });
 renderHubBotSubCards();
 const flipped = collect();
 const flippedIcons = {};
 for (const row of document.querySelectorAll('.hubbot-prov-row')) {
  const pill = row.querySelector('.hubbot-prov-row-pill');
  flippedIcons[row.dataset.providerId] = { pill: pill.textContent, pillClass: pill.className };
 }

 // ocx-proxy remap through active oauth-bearer + ocx base_url, then direct token.
 hubBotConfigCache = __hubBotTestConfig({
  provider: 'oauth-bearer', auth_type: 'subscription', base_url: 'https://api.openai.com/v1', model: 'gpt-4.1-mini',
  has_api_key: false, has_oauth_token: true, oauth_connected: true,
  providers: __hubBotTestProviders({ 'oauth-bearer': { connected: true, connection_status: 'connected', connection_hint: 'tok-9a1b...2c4d' } }),
 });
 renderHubBotSubCards();
 const oauthDirect = collect();
 hubBotConfigCache = __hubBotTestConfig({
  provider: 'oauth-bearer', auth_type: 'subscription', base_url: 'http://127.0.0.1:8080/v1', model: 'glm-zcode/glm-5.3',
  has_api_key: false, has_oauth_token: true, oauth_connected: true,
  providers: __hubBotTestProviders({ 'oauth-bearer': { connected: true, connection_status: 'connected', connection_hint: 'tok-9a1b...2c4d', base_url: 'http://127.0.0.1:8080/v1' } }),
 });
 renderHubBotSubCards();
 const ocxRemap = collect();

 // Empty connected group state.
 hubBotConfigCache = __hubBotTestConfig({
  provider: 'none', auth_type: 'none', base_url: '', model: '', has_api_key: false, has_oauth_token: false, mode: 'builtin_stage1',
  providers: __hubBotTestProviders({
   anthropic: { connected: false, connection_status: 'disconnected', connection_hint: '' },
   'chatgpt-sub': { connected: false, connection_status: 'disconnected', connection_hint: '' },
  }),
 });
 renderHubBotSubCards();
 const noneConnected = collect();

 // Restore base config + search filter checks.
 hubBotConfigCache = __hubBotTestConfig();
 renderHubBotSubCards();
 const search = $('hubbotProviderSearch');
 const filter = (value) => {
  search.value = value;
  search.dispatchEvent(new Event('input', { bubbles: true }));
  return collect();
 };
 const f1 = filter('anthro');
 const f2 = filter('zzzz-nothing');
 const f3 = filter('');
 const f4 = filter('ocx');
 const f5 = filter('디시전');
 const back = filter('');

 search.value = 'anthro';
 search.dispatchEvent(new Event('input', { bubbles: true }));
 search.focus();
 search.setSelectionRange(2, 2);

 return {
  initial: baseGroups,
  icons,
  contrastBrowse,
  geometry,
  flipped,
  flippedIcons,
  oauthDirect,
  ocxRemap,
  noneConnected,
  filters: { anthro: f1, none: f2, cleared: f3, ocx: f4, decision: f5, back },
  focus: { activeId: document.activeElement ? document.activeElement.id : null, value: search.value, start: search.selectionStart, end: search.selectionEnd },
  theme: document.documentElement.getAttribute('data-theme'),
  tabs: {
   subLabel: $('hubbotTabSub').textContent.trim(),
   subSelected: $('hubbotTabSub').getAttribute('aria-selected'),
   subActiveClass: $('hubbotTabSub').classList.contains('is-active'),
   keyDisplay: getComputedStyle($('hubbotTabKey')).display,
   keyAriaHidden: $('hubbotTabKey').getAttribute('aria-hidden'),
   panelKeyLabelledBy: $('hubbotPanelKey').getAttribute('aria-labelledby'),
  },
  footer: {
   mode: dlg.dataset.footerMode,
   testShown: __isShown($('hubbotTestBtn')),
   resetShown: __isShown($('hubbotResetBtn')),
   saveShown: __isShown($('hubbotSaveBtn')),
   closeShown: __isShown($('hubbotCloseBtn')),
  },
 };
})()
"""

_AFTER_BROWSE = r"""
(() => {
 const search = $('hubbotProviderSearch');
 return {
  submitCount: window.__hubbotFormSubmitCount,
  searchEnter: window.__searchEnter,
  activeId: document.activeElement ? document.activeElement.id : null,
  value: search ? search.value : null,
  visible: Array.from(document.querySelectorAll('.hubbot-prov-row')).filter(r => __isShown(r)).map(r => r.dataset.providerId),
 };
})()
"""

_SCENARIO_TICK = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();

 const search = $('hubbotProviderSearch');
 search.value = 'anth';
 search.dispatchEvent(new Event('input', { bubbles: true }));
 search.focus();
 search.setSelectionRange(2, 2);
 renderHubBotSubCards();
 const afterSearchTick = {
  activeIsSearch: document.activeElement === search,
  activeId: document.activeElement ? document.activeElement.id : null,
  value: search.value,
  caretStart: search.selectionStart,
  caretEnd: search.selectionEnd,
  visible: Array.from(document.querySelectorAll('.hubbot-prov-row')).filter(r => __isShown(r)).map(r => r.dataset.providerId),
 };

 search.value = '';
 search.dispatchEvent(new Event('input', { bubbles: true }));
 document.querySelector('.hubbot-prov-row[data-provider-id="chatgpt-sub"]').click();
 const signInBtn = document.querySelector('.hubbot-sub-connect[data-provider="chatgpt-sub"]');
 signInBtn.focus();
 renderHubBotSubCards();
 const afterSignInTick = {
  activeIsButton: document.activeElement === signInBtn,
  activeProvider: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.provider : null,
  activeConnected: document.contains(signInBtn),
  label: signInBtn.textContent.trim(),
 };
 document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-back').click();

 const row = document.querySelector('.hubbot-prov-row[data-provider-id="anthropic"]');
 row.click();
 const detailBefore = {
  kind: hubBotProviderDetail && hubBotProviderDetail.kind,
  provider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  headHidden: $('hubbotProvDetailHeadKey').hidden,
  panelKeyHidden: $('hubbotPanelKey').hidden,
  panelSubHidden: $('hubbotPanelSub').hidden,
  masterHidden: $('hubbotProviderMasterShell').hidden,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
 };
 const backBtn = document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back');
 renderHubBotSubCards();
 renderHubBotSubCards();
 const detailAfter = {
  kind: hubBotProviderDetail && hubBotProviderDetail.kind,
  provider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  headHidden: $('hubbotProvDetailHeadKey').hidden,
  panelKeyHidden: $('hubbotPanelKey').hidden,
  panelSubHidden: $('hubbotPanelSub').hidden,
  masterHidden: $('hubbotProviderMasterShell').hidden,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  backBtnShown: __isShown(backBtn),
  backBtnFocused: document.activeElement === backBtn,
 };
 return { afterSearchTick, afterSignInTick, detailBefore, detailAfter };
})()
"""

_SCENARIO_GEOMETRY = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 dlg.scrollTop = 0;

 const measure = (label) => {
  const area = __visibleRect();
  const stickyNode = document.querySelector('.hubbot-sticky-foot');
  return {
   label,
   scrollTop: dlg.scrollTop,
   area,
   sticky: __rect(stickyNode),
   stickyInside: __isInside(__rect(stickyNode), area.visible),
   stickyPosition: getComputedStyle(stickyNode).position,
   stickyBg: getComputedStyle(stickyNode).backgroundColor,
   dialogBg: getComputedStyle(dlg).backgroundColor,
  };
 };

 const out = {};
 out.contrastBrowse = {
  rowTitle: __contrastInfo(document.querySelector('.hubbot-prov-row .hubbot-prov-row-title')),
  rowSub: __contrastInfo(document.querySelector('.hubbot-prov-row .hubbot-prov-row-sub')),
  pillOk: __contrastInfo(document.querySelector('.hubbot-prov-row-pill.is-ok')),
  pillOff: __contrastInfo(document.querySelector('.hubbot-prov-row-pill.is-off')),
  pillWarn: __contrastInfo(document.querySelector('.hubbot-prov-row-pill.is-warn')),
  sectionTitle: __contrastInfo($('hubbotProviderConnectedLabel')),
  defaultTitle: __contrastInfo($('hubbotProviderDefaultTitle')),
  defaultSub: __contrastInfo($('hubbotProviderDefaultSub')),
  search: __contrastInfo($('hubbotProviderSearch')),
  closeButton: __contrastInfo($('hubbotCloseBtn')),
 };
 out.browseGeometry = {
  footerMode: dlg.dataset.footerMode,
  overflow: __overflowReport('#hubbotProviderMasterShell'),
  searchWidth: $('hubbotProviderSearch').getBoundingClientRect().width,
  searchMaxWidth: getComputedStyle($('hubbotProviderSearch')).maxWidth,
  rowHeights: Array.from(document.querySelectorAll('.hubbot-prov-row')).slice(0, 4).map(r => r.getBoundingClientRect().height),
  rowTransition: getComputedStyle(document.querySelector('.hubbot-prov-row')).transitionDuration,
 };

 // --- subscription detail
 document.querySelector('.hubbot-prov-row[data-provider-id="chatgpt-sub"]').click();
 const subHead = $('hubbotProvDetailHeadSub');
 const subBack = subHead.querySelector('.hubbot-prov-back');
 const subCard = document.querySelector('#hubbotSubCards .hubbot-card[data-provider-id="chatgpt-sub"]');
 const subBase = measure('sub');
 const detailTitleStyle = getComputedStyle(subHead.querySelector('.hubbot-prov-detail-title'));
 out.sub = {
  base: subBase,
  detailKind: hubBotProviderDetail && hubBotProviderDetail.kind,
  detailProvider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  masterHidden: $('hubbotProviderMasterShell').hidden,
  headShown: __isShown(subHead),
  headRect: __rect(subHead),
  headInside: __isInside(__rect(subHead), subBase.area.visible),
  backText: subBack.textContent,
  backShown: __isShown(subBack),
  backInside: __isInside(__rect(subBack), subBase.area.visible),
  title: subHead.querySelector('.hubbot-prov-detail-title').textContent,
  titleOrder: detailTitleStyle.order,
  pill: subHead.querySelector('.hubbot-prov-row-pill').textContent,
  pillClass: subHead.querySelector('.hubbot-prov-row-pill').className,
  headSvg: !!subHead.querySelector('.hubbot-prov-ico svg'),
  cardShown: __isShown(subCard),
  cardInside: __isInside(__rect(subCard), subBase.area.visible),
  oauthCardHidden: $('hubbotOauthCard').hidden,
  authCardHidden: $('hubbotAuthCard').hidden,
  scrollTop: dlg.scrollTop,
  detailOverflow: __overflowReport('#hubbotPanelSub'),
 };

 // auth card during an active sign-in flow
 hubBotAuthFlow = { provider: 'chatgpt-sub', flow_id: 'flow-1', status: 'waiting', authorization_url: 'https://example.test/auth', user_code: '', accepts_code_paste: false };
 renderHubBotAuthCard();
 const authCard = $('hubbotAuthCard');
 const authMeasure = measure('auth');
 out.auth = {
  shown: __isShown(authCard),
  rect: __rect(authCard),
  inside: __isInside(__rect(authCard), authMeasure.area.visible),
  title: $('hubbotAuthTitle').textContent,
  headInside: __isInside(__rect(subHead), authMeasure.area.visible),
  footInside: authMeasure.stickyInside,
 };
 hubBotAuthFlow = null;
 setHubBotAuthStatus('', 'success');
 renderHubBotAuthCard();

 // top status/error banner
 setHubBotSettingsStatus('연결 테스트 실패: mock unreachable', 'error');
 const statusEl = subHead.querySelector('.hubbot-prov-detail-status');
 const statusMeasure = measure('status');
 out.status = {
  shown: __isShown(statusEl),
  inside: __isInside(__rect(statusEl), statusMeasure.area.visible),
  text: text(statusEl.textContent).trim(),
  isError: statusEl.classList.contains('is-error'),
  headInside: __isInside(__rect(subHead), statusMeasure.area.visible),
  footInside: statusMeasure.stickyInside,
  settingsStatusShown: __isShown($('hubbotSettingsStatus')),
  settingsStatusInside: __isInside(__rect($('hubbotSettingsStatus')), statusMeasure.area.visible),
 };
 setHubBotSettingsStatus('', 'success');

 // Back to browse
 subBack.click();
 out.backFromSub = {
  detail: hubBotProviderDetail,
  masterHidden: $('hubbotProviderMasterShell').hidden,
  panelSubHidden: $('hubbotPanelSub').hidden,
  focusedRow: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.providerId : null,
 };

 // --- ocx-proxy detail
 document.querySelector('.hubbot-prov-row[data-provider-id="ocx-proxy"]').click();
 const ocxHead = $('hubbotProvDetailHeadSub');
 const ocxCard = document.querySelector('#hubbotSubCards .hubbot-card[data-provider-id="ocx-proxy"]');
 const ocxBtn = ocxCard.querySelector('.hubbot-sub-connect');
 const ocxBase = measure('ocx');
 const ocxBefore = { baseUrl: $('hubbotOauthBaseUrl').value, model: $('hubbotOauthModel').value };
 ocxBtn.click();
 const ocxBaseUrl = $('hubbotOauthBaseUrl');
 const ocxModel = $('hubbotOauthModel');
 ocxBaseUrl.scrollIntoView({ block: 'center' });
 const ocxScrolled = measure('ocx-fields');
 out.ocx = {
  base: ocxBase,
  scrollTopAtEntry: ocxBase.scrollTop,
  kind: hubBotProviderDetail && hubBotProviderDetail.kind,
  provider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  headShown: __isShown(ocxHead),
  headInside: __isInside(__rect(ocxHead), ocxBase.area.visible),
  title: ocxHead.querySelector('.hubbot-prov-detail-title').textContent,
  cardShown: __isShown(ocxCard),
  cardInside: __isInside(__rect(ocxCard), ocxBase.area.visible),
  oauthCardShown: __isShown($('hubbotOauthCard')),
  btnLabel: ocxBtn.textContent.trim(),
  before: ocxBefore,
  after: { baseUrl: ocxBaseUrl.value, model: ocxModel.value },
  baseFieldInside: __isInside(__rect(ocxBaseUrl), ocxScrolled.area.visible),
  modelFieldInside: __isInside(__rect(ocxModel), ocxScrolled.area.visible),
  tokenFocused: document.activeElement === $('hubbotOauthToken'),
  footInsideAfterScroll: ocxScrolled.stickyInside,
 };
 document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-back').click();

 // --- API provider detail
 document.querySelector('.hubbot-prov-row[data-provider-id="openai"]').click();
 const keyHead = $('hubbotProvDetailHeadKey');
 const keyBase = measure('api');
 const apiKeyInput = $('hubbotApiKey');
 const apiBaseInput = $('hubbotApiBaseUrl');
 const apiModelInput = $('hubbotApiModel');
 const apiProviderSel = $('hubbotApiProvider');
 const apiModelSelect = $('hubbotApiModelSelect');
 const apiModelBlock = $('hubbotApiModelBlock');
 const apiBaseWrap = $('hubbotApiBaseUrlWrap');
 const apiSaveKeyBtn = $('hubbotApiSaveKeyBtn');
 apiKeyInput.scrollIntoView({ block: 'center' });
 const apiFieldMeasure = measure('api-fields');
 out.api = {
  base: keyBase,
  scrollTopAtEntry: keyBase.scrollTop,
  kind: hubBotProviderDetail && hubBotProviderDetail.kind,
  provider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  apiConnected: hubBotProviderDetail && hubBotProviderDetail.apiConnected,
  panelKeyHidden: $('hubbotPanelKey').hidden,
  panelSubHidden: $('hubbotPanelSub').hidden,
  headShown: __isShown(keyHead),
  headInside: __isInside(__rect(keyHead), keyBase.area.visible),
  backText: keyHead.querySelector('.hubbot-prov-back').textContent,
  backInside: __isInside(__rect(keyHead.querySelector('.hubbot-prov-back')), keyBase.area.visible),
  title: keyHead.querySelector('.hubbot-prov-detail-title').textContent,
  pill: keyHead.querySelector('.hubbot-prov-row-pill').textContent,
  providerSelectShown: __isShown(apiProviderSel),
  webSearchShown: __isShown($('hubbotWebSearchSection')),
  opencodeCardShown: __isShown($('hubbotOpenCodeCard')),
  modelBlockHidden: apiModelBlock.hidden,
  modelBlockShown: __isShown(apiModelBlock),
  baseWrapHidden: apiBaseWrap.hidden,
  baseWrapShown: __isShown(apiBaseWrap),
  modelSelectShown: __isShown(apiModelSelect),
  saveKeyBtnShown: __isShown(apiSaveKeyBtn),
  values: { provider: apiProviderSel.value, baseUrl: apiBaseInput.value, model: apiModelInput.value, apiKey: apiKeyInput.value },
  keyFieldInside: __isInside(__rect(apiKeyInput), apiFieldMeasure.area.visible),
  baseFieldInside: __isInside(__rect(apiBaseInput), apiFieldMeasure.area.visible),
  modelFieldInside: __isInside(__rect(apiModelInput), apiFieldMeasure.area.visible),
  footInsideAfterScroll: apiFieldMeasure.stickyInside,
  detailOverflow: __overflowReport('#hubbotPanelKey'),
 };
 setHubBotSettingsStatus('연결 테스트 실패: mock unreachable', 'error');
 const apiStatusEl = keyHead.querySelector('.hubbot-prov-detail-status');
 const apiStatusMeasure = measure('api-status');
 out.apiStatus = {
  shown: __isShown(apiStatusEl),
  inside: __isInside(__rect(apiStatusEl), apiStatusMeasure.area.visible),
  isError: apiStatusEl.classList.contains('is-error'),
  footInside: apiStatusMeasure.stickyInside,
 };
 out.contrastDetail = {
  back: __contrastInfo(keyHead.querySelector('.hubbot-prov-back')),
  title: __contrastInfo(keyHead.querySelector('.hubbot-prov-detail-title')),
  pill: __contrastInfo(keyHead.querySelector('.hubbot-prov-row-pill')),
  statusError: __contrastInfo(apiStatusEl),
 };
 setHubBotSettingsStatus('', 'success');

 document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back').click();
 out.backFromApi = {
  detail: hubBotProviderDetail,
  activeTab: HUBBOT_TAB_IDS.find(id => $(id).getAttribute('aria-selected') === 'true'),
  panelSubHidden: $('hubbotPanelSub').hidden,
  panelKeyHidden: $('hubbotPanelKey').hidden,
  masterHidden: $('hubbotProviderMasterShell').hidden,
 };

 // --- connected API provider detail (step 2: model picker visible) ---
 document.querySelector('.hubbot-prov-row[data-provider-id="anthropic"]').click();
 const connectedHead = $('hubbotProvDetailHeadKey');
 const connectedMeasure = measure('connected-api');
 const connectedModelSelect = $('hubbotApiModelSelect');
 out.connectedApi = {
  kind: hubBotProviderDetail && hubBotProviderDetail.kind,
  provider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  apiConnected: hubBotProviderDetail && hubBotProviderDetail.apiConnected,
  headShown: __isShown(connectedHead),
  modelBlockShown: __isShown($('hubbotApiModelBlock')),
  modelBlockHidden: $('hubbotApiModelBlock').hidden,
  modelSelectShown: __isShown(connectedModelSelect),
  modelSelectProvider: connectedModelSelect.dataset.modelProvider || '',
  modelSelectValue: connectedModelSelect.value,
  modelSelectOptions: Array.from(connectedModelSelect.options).map(o => o.value),
  baseWrapShown: __isShown($('hubbotApiBaseUrlWrap')),
  baseWrapHidden: $('hubbotApiBaseUrlWrap').hidden,
  keyFieldShown: __isShown($('hubbotApiKey')),
  modelFieldShown: __isShown($('hubbotApiModel')),
  model: $('hubbotApiModel').value,
  saveKeyBtnShown: __isShown($('hubbotApiSaveKeyBtn')),
  opencodeCardShown: __isShown($('hubbotOpenCodeCard')),
  footInside: connectedMeasure.stickyInside,
  detailOverflow: __overflowReport('#hubbotPanelKey'),
 };
 document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back').click();

 // --- opencode detail (free defaults card)
 document.querySelector('.hubbot-prov-row[data-provider-id="opencode"]').click();
 $('hubbotOpenCodeApplyBtn').click();
 const ocStatusEl = $('hubbotProvDetailHeadKey').querySelector('.hubbot-prov-detail-status');
 out.opencodeDetail = {
  cardShown: __isShown($('hubbotOpenCodeCard')),
  applyLabel: $('hubbotOpenCodeApplyBtn').textContent.trim(),
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  cardInside: __isInside(__rect($('hubbotOpenCodeCard')), measure('opencode').area.visible),
  statusShown: __isShown(ocStatusEl),
  statusIsSuccess: ocStatusEl.classList.contains('is-success'),
  statusText: text(ocStatusEl.textContent).trim(),
  contrastSuccess: __contrastInfo(ocStatusEl),
  footInside: measure('opencode').stickyInside,
 };
 return out;
})()
"""

_SCENARIO_SAVE_API_EDIT = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 document.querySelector('.hubbot-prov-row[data-provider-id="openai"]').click();
 const detailBefore = { panel: hubBotProviderDetail && hubBotProviderDetail.panel, provider: hubBotProviderDetail && hubBotProviderDetail.providerId };
 const keyInput = $('hubbotApiKey');
 keyInput.value = 'sk-new-openai-key';
 keyInput.dispatchEvent(new Event('input', { bubbles: true }));
 const beforeSwitchValues = collectHubBotConfigFormValues();
 const beforeSwitchPayload = buildHubBotConfigPayload(beforeSwitchValues, hubBotConfigCache);
 $('hubbotTabSub').click();
 const values = collectHubBotConfigFormValues();
 const payload = buildHubBotConfigPayload(values, hubBotConfigCache);
 return {
  detailBefore,
  detailIntent: beforeSwitchValues.saveIntent,
  detailPayload: beforeSwitchPayload,
  detailAfter: hubBotProviderDetail,
  activeTab: HUBBOT_TAB_IDS.find(id => $(id).getAttribute('aria-selected') === 'true'),
  panelSubHidden: $('hubbotPanelSub').hidden,
  panelKeyHidden: $('hubbotPanelKey').hidden,
  masterHidden: $('hubbotProviderMasterShell').hidden,
  footerMode: dlg.dataset.footerMode,
  saveIntent: values.saveIntent,
  payload,
  keyFieldValue: keyInput.value,
  fieldsAfterDiscard: {
   provider: $('hubbotApiProvider').value,
   baseUrl: $('hubbotApiBaseUrl').value,
   model: $('hubbotApiModel').value,
  },
 };
})()
"""

_SCENARIO_SAVE_OAUTH_EDIT = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 document.querySelector('.hubbot-prov-row[data-provider-id="oauth-direct"]').click();
 const detailBefore = { panel: hubBotProviderDetail && hubBotProviderDetail.panel, kind: hubBotProviderDetail && hubBotProviderDetail.kind, provider: hubBotProviderDetail && hubBotProviderDetail.providerId };
 const setInput = (id, value) => { const node = $(id); node.value = value; node.dispatchEvent(new Event('input', { bubbles: true })); };
 setInput('hubbotOauthBaseUrl', 'https://oauth.example.test/v1');
 setInput('hubbotOauthModel', 'oauth-custom-model');
 setInput('hubbotOauthToken', 'oauth-token-abc');
 const beforeSwitchValues = collectHubBotConfigFormValues();
 const beforeSwitchPayload = buildHubBotConfigPayload(beforeSwitchValues, hubBotConfigCache);
 $('hubbotTabSub').click();
 const values = collectHubBotConfigFormValues();
 const payload = buildHubBotConfigPayload(values, hubBotConfigCache);
 return {
  detailBefore,
  detailIntent: beforeSwitchValues.saveIntent,
  detailPayload: beforeSwitchPayload,
  detailAfter: hubBotProviderDetail,
  activeTab: HUBBOT_TAB_IDS.find(id => $(id).getAttribute('aria-selected') === 'true'),
  panelSubHidden: $('hubbotPanelSub').hidden,
  panelKeyHidden: $('hubbotPanelKey').hidden,
  masterHidden: $('hubbotProviderMasterShell').hidden,
  footerMode: dlg.dataset.footerMode,
  saveIntent: values.saveIntent,
  payload,
  oauthFieldValue: $('hubbotOauthToken').value,
  oauthBaseValue: $('hubbotOauthBaseUrl').value,
  oauthModelValue: $('hubbotOauthModel').value,
 };
})()
"""

_SCENARIO_SAVE_OPENCODE = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig({ provider: 'none', auth_type: 'none', base_url: '', model: '', has_api_key: false, has_oauth_token: false, mode: 'builtin_stage1' });
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 document.querySelector('.hubbot-prov-row[data-provider-id="opencode"]').click();
 const card = $('hubbotOpenCodeCard');
 const applyBtn = $('hubbotOpenCodeApplyBtn');
 const before = {
  cardShown: __isShown(card),
  applyLabel: applyBtn.textContent.trim(),
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  apiKey: $('hubbotApiKey').value,
 };
 applyBtn.click();
 const afterClick = {
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  apiKey: $('hubbotApiKey').value,
 };
 const values = collectHubBotConfigFormValues();
 const payload = buildHubBotConfigPayload(values, hubBotConfigCache);
 const statusEl = $('hubbotProvDetailHeadKey').querySelector('.hubbot-prov-detail-status');
 return {
  before,
  afterClick,
  saveIntent: values.saveIntent,
  payload,
  payloadKeys: Object.keys(payload),
  statusText: text(statusEl.textContent).trim(),
  statusShown: __isShown(statusEl),
 };
})()
"""

_SCENARIO_SAVE_OAUTH_ZERO = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 document.querySelector('.hubbot-prov-row[data-provider-id="oauth-direct"]').click();
 const before = {
  key: $('hubbotOauthToken').value,
  base: $('hubbotOauthBaseUrl').value,
  model: $('hubbotOauthModel').value,
  refreshUrl: $('hubbotOauthRefreshUrl').value,
  refreshToken: $('hubbotOauthRefreshToken').value,
 };
 const values = collectHubBotConfigFormValues();
 const payload = buildHubBotConfigPayload(values, hubBotConfigCache);
 const merged = Object.assign({}, hubBotConfigCache, payload);
 return {
  detail: hubBotProviderDetail,
  before,
  saveIntent: values.saveIntent,
  payload,
  payloadKeys: Object.keys(payload),
  merged: { provider: merged.provider, model: merged.model, base_url: merged.base_url, auth_type: merged.auth_type, api_key: merged.api_key, has_api_key: merged.has_api_key },
 };
})()
"""

_SCENARIO_SAVE_BACK = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 // Browse form state as syncHubBotDialog() would leave it.
 $('hubbotApiProvider').value = 'anthropic';
 $('hubbotApiBaseUrl').value = 'https://api.anthropic.com';
 $('hubbotApiModel').value = 'claude-sonnet-4-5';
 $('hubbotApiKey').value = '';
 const savedBefore = JSON.stringify(hubBotConfigCache);
 const before = {
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  key: $('hubbotApiKey').value,
 };
 document.querySelector('.hubbot-prov-row[data-provider-id="openai"]').click();
 const inDetail = {
  panelKeyHidden: $('hubbotPanelKey').hidden,
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  key: $('hubbotApiKey').value,
  saveIntent: hubBotProviderSaveIntent(),
 };
 const keyInput = $('hubbotApiKey');
 keyInput.value = 'sk-unsaved-draft';
 keyInput.dispatchEvent(new Event('input', { bubbles: true }));
 const dirtyIntent = hubBotProviderSaveIntent();
 const dirtyPayload = buildHubBotConfigPayload(collectHubBotConfigFormValues(), hubBotConfigCache);
 document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back').click();
 const afterBack = {
  detail: hubBotProviderDetail,
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  key: $('hubbotApiKey').value,
  activeTab: HUBBOT_TAB_IDS.find(id => $(id).getAttribute('aria-selected') === 'true'),
  panelSubHidden: $('hubbotPanelSub').hidden,
  panelKeyHidden: $('hubbotPanelKey').hidden,
  masterHidden: $('hubbotProviderMasterShell').hidden,
  focusedRow: document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.providerId : null,
 };
 const values = collectHubBotConfigFormValues();
 const payload = buildHubBotConfigPayload(values, hubBotConfigCache);
 const savedAfter = JSON.stringify(hubBotConfigCache);
 return {
  before,
  inDetail,
  dirtyIntent,
  dirtyPayloadKeys: Object.keys(dirtyPayload),
  dirtyPayloadApiKey: dirtyPayload.api_key || null,
  afterBack,
  saveIntent: values.saveIntent,
  payload,
  payloadKeys: Object.keys(payload),
  savedUnchanged: savedBefore === savedAfter,
 };
})()
"""

_SCENARIO_RESYNC_BEFORE_FETCH_DEEPSEEK = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = null;
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 document.querySelector('.hubbot-prov-row[data-provider-id="deepseek"]').click();
 const beforeSync = {
  detailProvider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
 };
 hubBotConfigCache = __hubBotTestConfig({
  provider: 'openai',
  auth_type: 'api_key',
  base_url: 'https://api.openai.com/v1',
  model: 'gpt-4.1-mini',
  has_api_key: true,
  api_key_hint: 'sk-openai...9999',
 });
 syncHubBotDialog();
 const afterSync = {
  detailProvider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  apiKey: $('hubbotApiKey').value,
  keyClear: $('hubbotApiKeyClear').checked,
  headTitle: document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-detail-title').textContent,
 };
 const keyInput = $('hubbotApiKey');
 keyInput.value = 'sk-deepseek-scenario-a';
 keyInput.dispatchEvent(new Event('input', { bubbles: true }));
 const values = collectHubBotConfigFormValues();
 const payload = buildHubBotConfigPayload(values, hubBotConfigCache);
 return {
  beforeSync,
  afterSync,
  saveIntent: values.saveIntent,
  payload,
 };
})()
"""

_SCENARIO_REOPEN_SAVED_PROVIDER_RESETS_FIELDS = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig({
  provider: 'openai',
  auth_type: 'api_key',
  base_url: 'https://api.openai.com/v1',
  model: 'gpt-4.1-mini',
  has_api_key: true,
  api_key_hint: 'sk-openai...9999',
 });
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 document.querySelector('.hubbot-prov-row[data-provider-id="deepseek"]').click();
 const setInput = (id, value) => {
  const node = $(id);
  node.value = value;
  node.dispatchEvent(new Event('input', { bubbles: true }));
 };
 setInput('hubbotApiBaseUrl', 'https://api.deepseek.com');
 setInput('hubbotApiModel', 'deepseek-chat');
 setInput('hubbotApiKey', 'sk-deepseek-stale-b');
 $('hubbotTabSub').click();
 const afterTabSwitch = {
  detail: hubBotProviderDetail,
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  apiKey: $('hubbotApiKey').value,
 };
 document.querySelector('.hubbot-prov-row[data-provider-id="openai"]').click();
 const afterOpenSaved = {
  detailProvider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  apiKey: $('hubbotApiKey').value,
  keyClear: $('hubbotApiKeyClear').checked,
 };
 const values = collectHubBotConfigFormValues();
 const payload = buildHubBotConfigPayload(values, hubBotConfigCache);
 return {
  afterTabSwitch,
  afterOpenSaved,
  saveIntent: values.saveIntent,
  payload,
 };
})()
"""

_SCENARIO_RESYNC_IN_DETAIL_DEEPSEEK = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 document.querySelector('.hubbot-prov-row[data-provider-id="deepseek"]').click();
 const beforeSync = {
  detailProvider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
 };
 hubBotConfigCache = __hubBotTestConfig({
  provider: 'openai',
  auth_type: 'api_key',
  base_url: 'https://api.openai.com/v1',
  model: 'gpt-4.1-mini',
  has_api_key: true,
  api_key_hint: 'sk-openai...9999',
 });
 syncHubBotDialog();
 const afterSync = {
  detailProvider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  provider: $('hubbotApiProvider').value,
  baseUrl: $('hubbotApiBaseUrl').value,
  model: $('hubbotApiModel').value,
  apiKey: $('hubbotApiKey').value,
  keyClear: $('hubbotApiKeyClear').checked,
  headTitle: document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-detail-title').textContent,
 };
 const keyInput = $('hubbotApiKey');
 keyInput.value = 'sk-deepseek-scenario-c';
 keyInput.dispatchEvent(new Event('input', { bubbles: true }));
 const values = collectHubBotConfigFormValues();
 const payload = buildHubBotConfigPayload(values, hubBotConfigCache);
 return {
  beforeSync,
  afterSync,
  saveIntent: values.saveIntent,
  payload,
 };
})()
"""

_SCENARIO_FOOTER_MODES = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 const snap = () => ({
  mode: dlg.dataset.footerMode,
  testShown: __isShown($('hubbotTestBtn')),
  resetShown: __isShown($('hubbotResetBtn')),
  saveShown: __isShown($('hubbotSaveBtn')),
  closeShown: __isShown($('hubbotCloseBtn')),
  testHidden: $('hubbotTestBtn').hidden,
  resetHidden: $('hubbotResetBtn').hidden,
  saveHidden: $('hubbotSaveBtn').hidden,
  closeHidden: $('hubbotCloseBtn').hidden,
 });
 const submitProbe = () => {
  const before = window.__hubbotSaveInvoked || 0;
  const ev = new Event('submit', { bubbles: true, cancelable: true });
  $('hubbotSettingsForm').dispatchEvent(ev);
  const after = window.__hubbotSaveInvoked || 0;
  return { before, after, defaultPrevented: ev.defaultPrevented };
 };
 const out = {};
 out.master = {
  ...snap(),
  legacyShown: {
   intro: __isShown($('hubbotSubIntro')),
   cards: __isShown($('hubbotSubCards')),
   oauth: __isShown($('hubbotOauthCard')),
   auth: __isShown($('hubbotAuthCard')),
  },
  submit: submitProbe(),
 };
 // Logged-in-but-inactive subscription: chatgpt-sub is connected while anthropic stays active.
 document.querySelector('.hubbot-prov-row[data-provider-id="chatgpt-sub"]').click();
 out.detailSubLoggedInInactive = { ...snap(), submit: submitProbe(), selectedTab: $('hubbotTabSub').getAttribute('aria-selected') };
 document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-back').click();
 // Currently active subscription: chatgpt-sub is the saved active provider.
 hubBotConfigCache = __hubBotTestConfig({ provider: 'chatgpt-sub' });
 syncHubBotDialog();
 document.querySelector('.hubbot-prov-row[data-provider-id="chatgpt-sub"]').click();
 out.detailSubActive = { ...snap(), submit: submitProbe(), selectedTab: $('hubbotTabSub').getAttribute('aria-selected') };
 document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-back').click();
 hubBotConfigCache = __hubBotTestConfig();
 syncHubBotDialog();
 document.querySelector('.hubbot-prov-row[data-provider-id="claude-sub"]').click();
 out.detailSubUnconnected = { ...snap(), submit: submitProbe() };
 document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-back').click();
 document.querySelector('.hubbot-prov-row[data-provider-id="openai"]').click();
 out.detailEditApi = {
  ...snap(),
  submit: submitProbe(),
  selectedTab: $('hubbotTabSub').getAttribute('aria-selected'),
  selectedKey: $('hubbotTabKey').getAttribute('aria-selected'),
  subActiveClass: $('hubbotTabSub').classList.contains('is-active'),
 };
 document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back').click();
 document.querySelector('.hubbot-prov-row[data-provider-id="oauth-direct"]').click();
 out.detailEditOauth = { ...snap() };
 document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-back').click();
 document.querySelector('.hubbot-prov-row[data-provider-id="web-search"]').click();
 out.detailWebsearch = {
  ...snap(),
  panelKeyHidden: $('hubbotPanelKey').hidden,
  panelSubHidden: $('hubbotPanelSub').hidden,
  webSearchShown: __isShown($('hubbotWebSearchSection')),
  directGridShown: __isShown($('hubbotPanelKey').querySelector(':scope > .hubbot-field-grid')),
  opencodeShown: __isShown($('hubbotOpenCodeCard')),
  selectedTab: $('hubbotTabSub').getAttribute('aria-selected'),
  selectedKey: $('hubbotTabKey').getAttribute('aria-selected'),
 };
 document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back').click();
 $('hubbotTabOps').click();
 out.ops = { ...snap(), submit: submitProbe() };
 $('hubbotTabMemories').click();
 out.other = { ...snap() };
 return out;
})()
"""

_SCENARIO_WEBSEARCH_SAVE_BACK = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig({ has_firecrawl_api_key: false, has_tavily_api_key: true, tavily_api_key_hint: 'tvly-...1234' });
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 syncHubBotDialog();
 const webRow = document.querySelector('.hubbot-prov-row[data-provider-id="web-search"]');
 const masterBefore = {
  rowExists: !!webRow,
  rowKind: webRow ? webRow.dataset.providerKind : null,
  rowTitle: webRow ? webRow.querySelector('.hubbot-prov-row-title').textContent : null,
  rowPill: webRow ? webRow.querySelector('.hubbot-prov-row-pill').textContent : null,
  rowPillClass: webRow ? webRow.querySelector('.hubbot-prov-row-pill').className : null,
  apiProvider: $('hubbotApiProvider').value,
 };
 webRow.click();
 const detail = {
  kind: hubBotProviderDetail && hubBotProviderDetail.kind,
  provider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  panel: hubBotProviderDetail && hubBotProviderDetail.panel,
  panelKeyHidden: $('hubbotPanelKey').hidden,
  panelSubHidden: $('hubbotPanelSub').hidden,
  keyClass: $('hubbotPanelKey').className,
  webSearchShown: __isShown($('hubbotWebSearchSection')),
  directGridShown: __isShown($('hubbotPanelKey').querySelector(':scope > .hubbot-field-grid')),
  opencodeShown: __isShown($('hubbotOpenCodeCard')),
  apiProvider: $('hubbotApiProvider').value,
  scrollTop: dlg.scrollTop,
  footerMode: dlg.dataset.footerMode,
  selectedTab: $('hubbotTabSub').getAttribute('aria-selected'),
  selectedKey: $('hubbotTabKey').getAttribute('aria-selected'),
  headTitle: document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-detail-title').textContent,
 };
 const setInput = (id, value) => { const n = $(id); n.value = value; n.dispatchEvent(new Event('input', { bubbles: true })); };
 setInput('hubbotFirecrawlApiKey', 'fc-key-1');
 setInput('hubbotTavilyApiKey', 'tvly-key-2');
 const buildSavePayload = () => {
  const values = collectHubBotConfigFormValues();
  return Object.assign({}, buildHubBotConfigPayload(values, hubBotConfigCache), buildHubBotWebSearchPayload());
 };
 const saveIntent = hubBotProviderSaveIntent();
 const payload1 = buildSavePayload();
 hubBotConfigCache = Object.assign({}, hubBotConfigCache, payload1, {
  has_firecrawl_api_key: true, firecrawl_api_key_hint: 'fc-...1111',
  has_tavily_api_key: true, tavily_api_key_hint: 'tvly-...2222',
 });
 hubBotOnProviderConfigSynced();
 syncHubBotDialog();
 const afterSync = {
  detailKind: hubBotProviderDetail && hubBotProviderDetail.kind,
  detailProvider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  apiProvider: $('hubbotApiProvider').value,
  webSearchShown: __isShown($('hubbotWebSearchSection')),
  snapshotNull: hubBotProviderDetailSnapshot === null,
  saveIntent: hubBotProviderSaveIntent(),
 };
 setInput('hubbotFirecrawlApiKey', 'fc-key-3');
 const payload2 = buildSavePayload();
 const snapshotAfterSave = hubBotProviderDetailSnapshot === null;
 document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back').click();
 const afterBack = {
  detail: hubBotProviderDetail,
  activeTab: HUBBOT_TAB_IDS.find(id => $(id).getAttribute('aria-selected') === 'true'),
  panelSubHidden: $('hubbotPanelSub').hidden,
  panelKeyHidden: $('hubbotPanelKey').hidden,
  masterHidden: $('hubbotProviderMasterShell').hidden,
  masterShown: __isShown($('hubbotProviderMasterShell')),
  panelSubClass: $('hubbotPanelSub').className,
  panelKeyClass: $('hubbotPanelKey').className,
  footerMode: dlg.dataset.footerMode,
  apiProvider: $('hubbotApiProvider').value,
 };
 return {
  masterBefore,
  detail,
  saveIntent,
  payload1,
  payload2,
  payloadKeys: [Object.keys(payload1), Object.keys(payload2)],
  afterSync,
  snapshotAfterSave,
  afterBack,
 };
})()
"""

_SCENARIO_WEBSEARCH_DELETE_RESET = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig({ has_tavily_api_key: true, tavily_api_key_hint: 'tvly-...9999' });
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 document.querySelector('.hubbot-prov-row[data-provider-id="web-search"]').click();
 const checkbox = $('hubbotTavilyApiKeyClear');
 checkbox.checked = true;
 checkbox.dispatchEvent(new Event('change', { bubbles: true }));
 const checkedBefore = checkbox.checked;
 const payloadBeforeBack = Object.assign({}, buildHubBotConfigPayload(collectHubBotConfigFormValues(), hubBotConfigCache), buildHubBotWebSearchPayload());
 document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back').click();
 const checkedAfter = checkbox.checked;
 const payloadAfterBack = Object.assign({}, buildHubBotConfigPayload(collectHubBotConfigFormValues(), hubBotConfigCache), buildHubBotWebSearchPayload());
 return { checkedBefore, payloadBeforeBack, checkedAfter, payloadAfterBack, detail: hubBotProviderDetail };
})()
"""

_SCENARIO_OAUTH_RESYNC_TAB_DISCARD = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig({
  provider: 'oauth-bearer', auth_type: 'subscription', base_url: 'https://oauth.saved.test/v1', model: 'oauth-saved-model',
  oauth_base_url: 'https://oauth.saved.test/v1', oauth_model: 'oauth-saved-model',
  has_api_key: false, has_oauth_token: true, oauth_connected: true,
 });
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 document.querySelector('.hubbot-prov-row[data-provider-id="oauth-direct"]').click();
 const setInput = (id, value) => { const n = $(id); n.value = value; n.dispatchEvent(new Event('input', { bubbles: true })); };
 setInput('hubbotOauthBaseUrl', 'https://draft.one.test/v1');
 setInput('hubbotOauthModel', 'draft-one-model');
 setInput('hubbotOauthToken', 'draft-token-one');
 const beforeResync = {
  base: $('hubbotOauthBaseUrl').value,
  model: $('hubbotOauthModel').value,
  token: $('hubbotOauthToken').value,
  saveIntent: hubBotProviderSaveIntent(),
 };
 hubBotConfigCache = __hubBotTestConfig({
  provider: 'oauth-bearer', auth_type: 'subscription', base_url: 'https://oauth.resynced.test/v1', model: 'oauth-resynced-model',
  oauth_base_url: 'https://oauth.resynced.test/v1', oauth_model: 'oauth-resynced-model',
  has_api_key: false, has_oauth_token: true, oauth_connected: true,
 });
 syncHubBotDialog();
 const afterResync = {
  detailKind: hubBotProviderDetail && hubBotProviderDetail.kind,
  detailProvider: hubBotProviderDetail && hubBotProviderDetail.providerId,
  snapshotNull: hubBotProviderDetailSnapshot === null,
  base: $('hubbotOauthBaseUrl').value,
  model: $('hubbotOauthModel').value,
  token: $('hubbotOauthToken').value,
 };
 setInput('hubbotOauthBaseUrl', 'https://draft.two.test/v1');
 setInput('hubbotOauthModel', 'draft-two-model');
 setInput('hubbotOauthToken', 'draft-token-two');
 const beforeTab = { saveIntent: hubBotProviderSaveIntent(), base: $('hubbotOauthBaseUrl').value };
 $('hubbotTabOps').click();
 const values = collectHubBotConfigFormValues();
 const payload = buildHubBotConfigPayload(values, hubBotConfigCache);
 return {
  beforeResync,
  afterResync,
  beforeTab,
  detailAfter: hubBotProviderDetail,
  activeTab: HUBBOT_TAB_IDS.find(id => $(id).getAttribute('aria-selected') === 'true'),
  footerMode: dlg.dataset.footerMode,
  base: $('hubbotOauthBaseUrl').value,
  model: $('hubbotOauthModel').value,
  token: $('hubbotOauthToken').value,
  saveIntent: values.saveIntent,
  payload,
 };
})()
"""

_SCENARIO_AUTH_MATCHING = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 const setFlow = (provider) => {
  hubBotAuthFlow = provider ? {
   provider, flow_id: 'flow-1', status: 'waiting',
   authorization_url: 'https://example.test/auth', user_code: '', accepts_code_paste: false,
  } : null;
  renderHubBotAuthCard();
 };
 const banner = () => {
  const node = document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-detail-status');
  return { shown: node ? __isShown(node) : false, text: node ? text(node.textContent).trim() : '' };
 };
 setFlow('chatgpt-sub');
 const inMaster = { authShown: __isShown($('hubbotAuthCard')), masterShown: __isShown($('hubbotProviderMasterShell')) };
 document.querySelector('.hubbot-prov-row[data-provider-id="chatgpt-sub"]').click();
 const chatgptDetail = {
  authShown: __isShown($('hubbotAuthCard')),
  authTitle: $('hubbotAuthTitle').textContent,
  banner: banner(),
 };
 document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-back').click();
 const afterLeave = { authShown: __isShown($('hubbotAuthCard')), masterShown: __isShown($('hubbotProviderMasterShell')) };
 document.querySelector('.hubbot-prov-row[data-provider-id="chatgpt-sub"]').click();
 const afterReenter = { authShown: __isShown($('hubbotAuthCard')), banner: banner() };
 document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-back').click();
 document.querySelector('.hubbot-prov-row[data-provider-id="claude-sub"]').click();
 const mismatchDetail = {
  authShown: __isShown($('hubbotAuthCard')),
  banner: banner(),
 };
 document.querySelector('#hubbotProvDetailHeadSub .hubbot-prov-back').click();
 setFlow(null);
 return { inMaster, chatgptDetail, afterLeave, afterReenter, mismatchDetail };
})()
"""

_SCENARIO_TOGGLE_ROW = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();

 const measure = (id) => {
  const input = $(id);
  const row = input.closest('.hubbot-toggle-row');
  const textSpan = row.querySelector(':scope > span');
  const brNode = row.querySelector(':scope > span > br');
  const cs = getComputedStyle(row);
  const inputCs = getComputedStyle(input);
  return {
   display: cs.display,
   flexDirection: cs.flexDirection,
   alignItems: cs.alignItems,
   row: __rect(row),
   input: __rect(input),
   text: __rect(textSpan),
   brDisplay: brNode ? getComputedStyle(brNode).display : null,
   inputMarginTop: inputCs.marginTop,
   inputWidth: inputCs.width,
   inputHeight: inputCs.height,
   inputRadius: inputCs.borderRadius,
   inputAppearance: inputCs.appearance,
   thumbWidth: getComputedStyle(input, '::after').width,
   thumbHeight: getComputedStyle(input, '::after').height,
  };
 };

 document.querySelector('.hubbot-prov-row[data-provider-id="openai"]').click();
 const legacyKeyRow = $('hubbotApiKeyClear').closest('.hubbot-toggle-row');
 const legacyApiKeyDelete = {
  hidden: legacyKeyRow.hidden,
  display: getComputedStyle(legacyKeyRow).display,
  deleteButtonShown: __isShown($('hubbotApiDeleteKeyBtn')),
 };
 document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back').click();

 document.querySelector('.hubbot-prov-row[data-provider-id="web-search"]').click();
 const websearch = measure('hubbotFirecrawlApiKeyClear');
 const tavily = measure('hubbotTavilyApiKeyClear');
 const webRow = $('hubbotTavilyApiKeyClear').closest('.hubbot-toggle-row');
 webRow.scrollIntoView({ block: 'center' });
 const websearchScrolled = measure('hubbotTavilyApiKeyClear');
 return {
  legacyApiKeyDelete,
  websearch,
  tavily,
  websearchScrolled,
  viewport: { width: window.innerWidth, height: window.innerHeight },
  detail: hubBotProviderDetail && { kind: hubBotProviderDetail.kind, provider: hubBotProviderDetail.providerId },
 };
})()
"""

# Multi-width geometry probe for EVERY HubBot checkbox row shape (key delete,
# ops toggles, inline value rows, skills) plus the pill-toggle paint contract.
_SCENARIO_TOGGLE_GRID = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();

 const probe = document.createElement('div');
 probe.style.background = 'var(--teal)';
 document.body.append(probe);
 const tealRgb = getComputedStyle(probe).backgroundColor;
 probe.remove();

 const rowInfo = (row) => {
  const input = row.querySelector('input');
  const span = row.querySelector(':scope > span');
  const cs = getComputedStyle(row);
  const ics = input ? getComputedStyle(input) : null;
  const thumb = input ? getComputedStyle(input, '::after') : null;
  const wasTransition = input ? input.style.transition : '';
  if (input) input.style.transition = 'none';
  const bg = input ? getComputedStyle(input).backgroundColor : null;
  if (input) input.style.transition = wasTransition;
  return {
   display: cs.display,
   flexDirection: cs.flexDirection,
   alignItems: cs.alignItems,
   row: __rect(row),
   input: input ? __rect(input) : null,
   text: span ? __rect(span) : null,
   inputWidth: ics ? ics.width : null,
   inputHeight: ics ? ics.height : null,
   inputRadius: ics ? ics.borderRadius : null,
   thumbWidth: thumb ? thumb.width : null,
   thumbHeight: thumb ? thumb.height : null,
   checked: input ? input.checked : null,
   background: bg,
   textAlign: ics ? ics.textAlign : null,
   fontVariant: ics ? ics.fontVariantNumeric : null,
   ariaPressed: input ? input.getAttribute('aria-pressed') : null,
  };
 };

 // Ops tab: plain checkbox rows + the two inline value rows.
 activateHubBotTab('hubbotTabOps', false);
 const opsCheckbox = rowInfo($('hubbotConfirmBeforeAction').closest('.hubbot-toggle-row'));
 const watchdog = rowInfo($('hubbotProactiveWatchdog').closest('.hubbot-toggle-row'));
 const stallRow = $('hubbotStallMinutes').closest('.hubbot-toggle-row');
 const stall = rowInfo(stallRow);
 const tzRow = $('hubbotUserTimezone').closest('.hubbot-toggle-row');
 const tz = rowInfo(tzRow);
 const stallClasses = stallRow.className;
 const tzClasses = tzRow.className;

 // Skills list: 17 rows with exactly the DOM shape renderHubBotSkills emits.
 const skillsSection = $('hubbotSkillsSection');
 const host = $('hubbotSkillsList');
 skillsSection.hidden = false;
 host.replaceChildren();
 for (let i = 0; i < 17; i += 1) {
  const row = document.createElement('label');
  row.className = 'hubbot-toggle-row';
  const body = document.createElement('span');
  const head = document.createElement('span');
  head.className = 'hubbot-ops-badges';
  const strong = document.createElement('strong');
  strong.className = 'hubbot-card-title';
  strong.textContent = 'Skill ' + (i + 1);
  head.append(strong);
  body.append(head, document.createElement('br'));
  const hint = document.createElement('span');
  hint.className = 'hubbot-key-hint';
  hint.textContent = 'Built-in skill summary line.';
  body.append(hint);
  const input = document.createElement('input');
  input.type = 'checkbox';
  input.checked = i % 3 === 0;
  row.append(body, input);
  host.append(row);
 }
 const skills = Array.from(host.querySelectorAll('label.hubbot-toggle-row')).map(rowInfo);

 // Key-delete row inside a provider detail is hidden by Issue #243 (the
 // 2-step detail saves/deletes credentials via dedicated buttons instead).
 activateHubBotTab('hubbotTabSub', false);
 document.querySelector('.hubbot-prov-row[data-provider-id="openai"]').click();
 const keyDeleteRow = $('hubbotApiKeyClear').closest('.hubbot-toggle-row');
 const keyDeleteHidden = keyDeleteRow.hidden;
 const keyDeleteDisplay = getComputedStyle(keyDeleteRow).display;
 document.querySelector('#hubbotProvDetailHeadKey .hubbot-prov-back').click();

 // Routine day chips + mobile pair toggle shapes.
 const dayRow = document.querySelector('.hubbot-routine-day');
 const day = rowInfo(dayRow);

 return {
  viewport: { width: window.innerWidth, height: window.innerHeight },
  tealRgb,
  opsCheckbox,
  watchdog,
  keyDeleteHidden,
  keyDeleteDisplay,
  stall,
  tz,
  stallClasses,
  tzClasses,
  skills,
  skillCount: skills.length,
  day,
 };
})()
"""

_SCENARIO_DECISION_DETAIL = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();

 const before = { provider: $('hubbotApiProvider').value, base: $('hubbotApiBaseUrl').value, model: $('hubbotApiModel').value };
 const row = document.querySelector('.hubbot-prov-row[data-provider-id="decision"]');
 const rowKind = row ? row.dataset.providerKind : null;
 const rowMode = row ? row.dataset.providerMode : null;
 row.click();
 const foot = (id) => __isShown($(id));
 return {
  before,
  rowKind,
  rowMode,
  detail: hubBotProviderDetail && { kind: hubBotProviderDetail.kind, providerId: hubBotProviderDetail.providerId, panel: hubBotProviderDetail.panel },
  footerMode: dlg.dataset.footerMode,
  footer: { test: foot('hubbotTestBtn'), reset: foot('hubbotResetBtn'), save: foot('hubbotSaveBtn'), close: foot('hubbotCloseBtn') },
  isDecisionDetail: $('hubbotPanelKey').classList.contains('is-decision-detail'),
  decisionShown: __isShown($('hubbotDecisionSection')),
  decisionHeadShown: __isShown($('hubbotDecisionSection').querySelector('.hubbot-decision-head')),
  apiGridShown: __isShown($('hubbotApiFieldGrid')),
  webSearchShown: __isShown($('hubbotWebSearchSection')),
  apiProvider: $('hubbotApiProvider').value,
  apiBase: $('hubbotApiBaseUrl').value,
  apiModel: $('hubbotApiModel').value,
  saveIntent: hubBotProviderSaveIntent(),
  payloadKeys: Object.keys(buildHubBotConfigPayload(collectHubBotConfigFormValues(), hubBotConfigCache)),
  headTitle: $('hubbotProvDetailHeadKey').querySelector('.hubbot-prov-detail-title').textContent,
  headPill: $('hubbotProvDetailHeadKey').querySelector('.hubbot-prov-row-pill').textContent,
 };
})()
"""

_SCENARIO_MODELS_TAB = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();

 // Hydration guard: nothing is hydrated before the tab is rendered, so an
 // early save must not be able to wipe stored frontier settings.
 const preHydration = buildHubBotFrontierPayload(hubBotConfigCache);

 activateHubBotTab('hubbotTabModels', false);
 const foot = (id) => __isShown($(id));
 const effortButtons = Array.from($('hubbotReasoningEffortGroup').querySelectorAll('button')).map(b => b.textContent);
 const frontierButtons = Array.from($('hubbotFrontierReasoningGroup').querySelectorAll('button[data-frontier-effort]'));

 const base = {
  footerMode: dlg.dataset.footerMode,
  footer: { test: foot('hubbotTestBtn'), reset: foot('hubbotResetBtn'), save: foot('hubbotSaveBtn'), close: foot('hubbotCloseBtn') },
  panelShown: __isShown($('hubbotPanelModels')),
  fast: {
   shown: __isShown($('hubbotFastModelCard')),
   title: $('hubbotFastModelTitle').textContent,
   name: $('hubbotFastModelName').textContent,
   meta: $('hubbotFastModelMeta').textContent,
   pill: $('hubbotFastModelPill').textContent,
   pillClass: $('hubbotFastModelPill').className,
   jump: $('hubbotModelsEditPrimaryBtn').textContent,
   jumpProvider: $('hubbotModelsEditPrimaryBtn').dataset.primaryProvider,
   iconSvg: !!$('hubbotFastModelIcon').querySelector('svg'),
   reasoningInside: !!$('hubbotFastModelCard').querySelector('#hubbotReasoningSection'),
   effortButtons,
   primaryOptions: Array.from($('hubbotPrimaryModelProvider').options).map(o => o.value),
   primarySelected: $('hubbotPrimaryModelProvider').value,
   primaryModel: $('hubbotPrimaryModelInput').value,
  },
  frontier: {
   shown: __isShown($('hubbotFrontierSection')),
   title: $('hubbotFrontierTitle').textContent,
   state: $('hubbotFrontierState').textContent,
   intro: $('hubbotFrontierIntro').textContent,
   options: Array.from($('hubbotFrontierProvider').options).map(o => o.value),
   selected: $('hubbotFrontierProvider').value,
   fieldsHidden: $('hubbotFrontierFields').hidden,
   effortCount: frontierButtons.length,
   effortLabels: frontierButtons.map(b => b.textContent),
   effortChecked: frontierButtons.filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.dataset.frontierEffort),
   modelSelect: {
    exists: !!$('hubbotFrontierModelSelect'),
    provider: $('hubbotFrontierModelSelect') ? $('hubbotFrontierModelSelect').dataset.modelProvider || '' : null,
    value: $('hubbotFrontierModelSelect') ? $('hubbotFrontierModelSelect').value : null,
    options: $('hubbotFrontierModelSelect') ? Array.from($('hubbotFrontierModelSelect').options).map(o => o.value) : [],
   },
   credentialNote: $('hubbotFrontierCredentialNote') ? $('hubbotFrontierCredentialNote').textContent : null,
   legacyBadgeHidden: $('hubbotFrontierLegacyCredentialBadge') ? $('hubbotFrontierLegacyCredentialBadge').hidden : null,
  },
  fallbackChips: Array.from($('hubbotFallbackProviderGroup').querySelectorAll('button[data-fallback-provider]')).map(b => b.dataset.fallbackProvider),
  fallbackPressed: Array.from($('hubbotFallbackProviderGroup').querySelectorAll('button[data-fallback-provider]')).filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.dataset.fallbackProvider),
  fallbackInsideModels: !!$('hubbotPanelModels').querySelector('#hubbotFallbackSection'),
  fallbackShown: __isShown($('hubbotFallbackSection')),
  modelsPayload: buildHubBotModelsPrimaryPayload(hubBotConfigCache),
 };

 // Card 1 inline provider/model switch works without leaving 모델 설정.
 hubBotConfigCache = __hubBotTestConfig({
  providers: __hubBotTestProviders({
   openai: { connected: true, connection_status: 'connected', connection_hint: 'sk-ooo••••1111', saved_model: 'gpt-5.1-custom', saved_base_url: 'https://api.openai.com/v2' },
  }),
 });
 renderHubBotPrimaryModelCard(hubBotConfigCache);
 renderHubBotFrontierSection(hubBotConfigCache);
 $('hubbotPrimaryModelProvider').value = 'openai';
 $('hubbotPrimaryModelProvider').dispatchEvent(new Event('change', { bubbles: true }));
 const primaryCustomWrap = $('hubbotPrimaryModelInput').closest('[data-model-custom-wrap]');
 const primaryInline = {
  selected: $('hubbotPrimaryModelProvider').value,
  model: $('hubbotPrimaryModelInput').value,
  meta: $('hubbotFastModelMeta').textContent,
  hint: $('hubbotPrimaryModelHint').textContent,
  payload: buildHubBotModelsPrimaryPayload(hubBotConfigCache),
  footerMode: dlg.dataset.footerMode,
  effortButtons: Array.from($('hubbotReasoningEffortGroup').querySelectorAll('button')).map(b => b.dataset.effort),
  modelSelect: {
   exists: !!$('hubbotPrimaryModelSelect'),
   provider: $('hubbotPrimaryModelSelect') ? $('hubbotPrimaryModelSelect').dataset.modelProvider || '' : null,
   value: $('hubbotPrimaryModelSelect') ? $('hubbotPrimaryModelSelect').value : null,
   options: $('hubbotPrimaryModelSelect') ? Array.from($('hubbotPrimaryModelSelect').options).map(o => o.value) : [],
   customHidden: primaryCustomWrap ? primaryCustomWrap.hidden : null,
  },
 };

 // Single-control picker: dropdown and manual input never appear together.
 const primarySelect = $('hubbotPrimaryModelSelect');
 const primaryManualBtn = $('hubbotPrimaryModelManualBtn');
 const primaryListBtn = $('hubbotPrimaryModelListBtn');
 const pickerMode = () => ({
  selectShown: __isShown(primarySelect),
  customShown: __isShown(primaryCustomWrap),
  manualBtnShown: __isShown(primaryManualBtn),
  listBtnShown: __isShown(primaryListBtn),
  input: $('hubbotPrimaryModelInput').value,
  selected: primarySelect.value,
 });
 const pickerBefore = pickerMode();
 primaryManualBtn.click();
 const pickerManual = pickerMode();
 primaryListBtn.click();
 const pickerBack = pickerMode();

 const sel = $('hubbotFrontierProvider');
 sel.value = 'anthropic';
 sel.dispatchEvent(new Event('change', { bubbles: true }));
 onHubBotFrontierProviderChange();
 const frontierChips = () => Array.from($('hubbotFrontierReasoningGroup').querySelectorAll('button[data-frontier-effort]')).map(b => b.dataset.frontierEffort);
 const afterFixed = {
  fieldsHidden: $('hubbotFrontierFields').hidden,
  model: $('hubbotFrontierModel').value,
  state: $('hubbotFrontierState').textContent,
  effort: $('hubbotFrontierReasoningGroup').dataset.effort,
  frontierChips: frontierChips(),
  modelSelect: {
   provider: $('hubbotFrontierModelSelect').dataset.modelProvider || '',
   value: $('hubbotFrontierModelSelect').value,
  },
  credentialNote: $('hubbotFrontierCredentialNote').textContent,
  legacyBadgeHidden: $('hubbotFrontierLegacyCredentialBadge').hidden,
 };
 sel.value = 'openai';
 sel.dispatchEvent(new Event('change', { bubbles: true }));
 onHubBotFrontierProviderChange();
 const afterSavedOpenAI = {
  model: $('hubbotFrontierModel').value,
  hint: $('hubbotFrontierProviderHint').textContent,
  options: Array.from(sel.options).map(o => o.value),
  frontierChips: frontierChips(),
  modelSelectProvider: $('hubbotFrontierModelSelect').dataset.modelProvider || '',
  modelSelectValue: $('hubbotFrontierModelSelect').value,
 };

 // Custom endpoint: connected openai-compat is selectable; credentials/base URL
 // stay in the Providers vault and are never echoed by model settings.
 hubBotConfigCache = __hubBotTestConfig({
  providers: __hubBotTestProviders({
   'openai-compat': { connected: true, connection_status: 'connected', connection_hint: 'sk-cmp••••2222' },
  }),
 });
 renderHubBotFrontierSection(hubBotConfigCache);
 sel.value = 'openai-compat';
 sel.dispatchEvent(new Event('change', { bubbles: true }));
 onHubBotFrontierProviderChange();
 const customPayloadBeforeModel = buildHubBotFrontierPayload(hubBotConfigCache);
 const afterCustom = {
  fieldsHidden: $('hubbotFrontierFields').hidden,
  model: $('hubbotFrontierModel').value,
  payloadHasBaseUrl: Object.prototype.hasOwnProperty.call(customPayloadBeforeModel, 'frontier_base_url'),
  payloadHasApiKey: Object.prototype.hasOwnProperty.call(customPayloadBeforeModel, 'frontier_api_key'),
  credentialMode: customPayloadBeforeModel.frontier_credential_mode || '',
  modelSelect: {
   provider: $('hubbotFrontierModelSelect').dataset.modelProvider || '',
   customWrap: $('hubbotFrontierModel').closest('[data-model-custom-wrap]').hidden,
  },
 };
 $('hubbotFrontierModel').value = 'gpt-4o-mini';
 $('hubbotFrontierModel').dispatchEvent(new Event('input', { bubbles: true }));
 const customChips = Array.from($('hubbotFrontierReasoningGroup').querySelectorAll('button[data-frontier-effort]')).map(b => b.dataset.frontierEffort);
 $('hubbotFrontierReasoningGroup').dataset.effort = 'low';
 syncHubBotFrontierEffortUi();
 const customEffort = $('hubbotFrontierReasoningGroup').dataset.effort;
 const customPayload = buildHubBotFrontierPayload(hubBotConfigCache);

 // Stored-provider preservation: re-rendering from config keeps the saved
 // provider/model, and model settings never echo legacy slot credentials.
 hubBotConfigCache = __hubBotTestConfig({
  providers: __hubBotTestProviders({ openai: { connected: true, connection_status: 'connected' } }),
  frontier_provider: 'anthropic',
  frontier_model: 'claude-opus-4-1',
  frontier_base_url: 'https://anthropic.example/v1',
  frontier_reasoning_effort: 'medium',
 });
 renderHubBotFrontierSection(hubBotConfigCache);
 const storedPayload = buildHubBotFrontierPayload(hubBotConfigCache);
 const storedRender = {
  selected: $('hubbotFrontierProvider').value,
  model: $('hubbotFrontierModel').value,
  effort: $('hubbotFrontierReasoningGroup').dataset.effort,
  payloadHasBaseUrl: Object.prototype.hasOwnProperty.call(storedPayload, 'frontier_base_url'),
  payloadHasApiKey: Object.prototype.hasOwnProperty.call(storedPayload, 'frontier_api_key'),
  payloadModel: storedPayload.frontier_model,
  payloadEffort: storedPayload.frontier_reasoning_effort,
 };
 sel.value = 'openai';
 sel.dispatchEvent(new Event('change', { bubbles: true }));
 onHubBotFrontierProviderChange();
 const switchedPayload = buildHubBotFrontierPayload(hubBotConfigCache);

 // Blank stored base URL: the legacy endpoint never leaks into payloads.
 hubBotConfigCache = __hubBotTestConfig({ frontier_provider: 'anthropic', frontier_model: 'claude-opus-4-1', frontier_base_url: '', frontier_reasoning_effort: 'medium' });
 renderHubBotFrontierSection(hubBotConfigCache);
 const blankPayload = buildHubBotFrontierPayload(hubBotConfigCache);
 const blankStored = {
  model: $('hubbotFrontierModel').value,
  payloadHasBaseUrl: Object.prototype.hasOwnProperty.call(blankPayload, 'frontier_base_url'),
  payloadBaseUrl: blankPayload.frontier_base_url || '',
 };

 // Legacy/disconnected stored provider IDs stay selectable and never collapse to none.
 hubBotConfigCache = __hubBotTestConfig({
  provider: 'google',
  model: 'legacy-model',
  frontier_provider: 'google',
  frontier_model: 'legacy-frontier',
  frontier_base_url: 'https://legacy.example/v1',
  fallback_provider: 'custom',
  fallback_model: 'legacy-fallback',
  fallback_base_url: 'https://legacy-fb.example/v1',
 });
 renderHubBotPrimaryModelCard(hubBotConfigCache);
 renderHubBotFrontierSection(hubBotConfigCache);
 renderHubBotFallbackSection();
 const legacyPreserved = {
  primaryOptions: Array.from($('hubbotPrimaryModelProvider').options).map(o => o.value),
  primarySelected: $('hubbotPrimaryModelProvider').value,
  primaryPayloadProvider: buildHubBotModelsPrimaryPayload(hubBotConfigCache).provider,
  frontierOptions: Array.from($('hubbotFrontierProvider').options).map(o => o.value),
  frontierSelected: $('hubbotFrontierProvider').value,
  frontierPayloadProvider: buildHubBotFrontierPayload(hubBotConfigCache).frontier_provider,
  fallbackChips: Array.from($('hubbotFallbackProviderGroup').querySelectorAll('button[data-fallback-provider]')).map(b => b.dataset.fallbackProvider),
  fallbackPressed: Array.from($('hubbotFallbackProviderGroup').querySelectorAll('button[data-fallback-provider]')).filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.dataset.fallbackProvider),
  fallbackPayload: buildHubBotFallbackPayload(collectHubBotFallbackFormValues()),
  fallbackCredentialNote: $('hubbotFallbackCredentialNote').textContent,
  fallbackLegacyBadgeHidden: $('hubbotFallbackLegacyCredentialBadge').hidden,
 };

 // Fallback chips overwrite model/base on switch and restore the saved original on return.
 hubBotConfigCache = __hubBotTestConfig({
  providers: __hubBotTestProviders({ openai: { connected: true, connection_status: 'connected', saved_model: 'gpt-4o-saved', saved_base_url: 'https://api.openai.com/v2' } }),
  fallback_provider: 'anthropic',
  fallback_model: 'claude-sonnet-4-5',
  fallback_base_url: 'https://api.anthropic.com',
 });
 renderHubBotFallbackSection();
 const chipsBefore = Array.from($('hubbotFallbackProviderGroup').querySelectorAll('button[data-fallback-provider]')).map(b => b.dataset.fallbackProvider);
 document.querySelector('#hubbotFallbackProviderGroup button[data-fallback-provider="openai"]').click();
 const chipOpenAI = { model: $('hubbotFallbackModel').value, pressed: Array.from($('hubbotFallbackProviderGroup').querySelectorAll('button[data-fallback-provider]')).filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.dataset.fallbackProvider), modelSelectProvider: $('hubbotFallbackModelSelect').dataset.modelProvider || '' };
 document.querySelector('#hubbotFallbackProviderGroup button[data-fallback-provider="anthropic"]').click();
 const chipBack = { model: $('hubbotFallbackModel').value, pressed: Array.from($('hubbotFallbackProviderGroup').querySelectorAll('button[data-fallback-provider]')).filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.dataset.fallbackProvider), modelSelectProvider: $('hubbotFallbackModelSelect').dataset.modelProvider || '', payload: buildHubBotFallbackPayload(collectHubBotFallbackFormValues()) };

 return {
  preHydration,
  base,
  primaryInline,
  pickerBefore,
  pickerManual,
  pickerBack,
  afterFixed,
  afterSavedOpenAI,
  afterCustom,
  customChips,
  customEffort,
  customPayload,
  storedRender,
  switchedPayload,
  blankStored,
  legacyPreserved,
  chipsBefore,
  chipOpenAI,
  chipBack,
 };
})()
"""

_SCENARIO_DETAIL_HEADS = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();

 const headShown = (sel) => {
  const node = document.querySelector(sel);
  return node ? __isShown(node) : null;
 };
 const open = (id) => {
  const row = document.querySelector('.hubbot-prov-row[data-provider-id="' + id + '"]');
  if (row) row.click();
 };
 const back = (panel) => {
  const btn = document.querySelector('#' + panel + ' .hubbot-prov-back');
  if (btn) btn.click();
 };

 open('chatgpt-sub');
 const subDetail = {
  dialogIsProviderDetail: dlg.classList.contains('is-provider-detail'),
  innerCardHead: headShown('#hubbotSubCards .hubbot-card-head'),
  detailId: dlg.getAttribute('data-detail-id'),
 };
 back('hubbotProvDetailHeadSub');

 open('oauth-direct');
 const oauthDirect = {
  dialogIsProviderDetail: dlg.classList.contains('is-provider-detail'),
  oauthHead: headShown('#hubbotOauthCard > .hubbot-card-head'),
  detailId: dlg.getAttribute('data-detail-id'),
 };
 back('hubbotProvDetailHeadSub');

 open('ocx-proxy');
 const ocxProxy = {
  oauthHead: headShown('#hubbotOauthCard > .hubbot-card-head'),
  detailId: dlg.getAttribute('data-detail-id'),
 };
 back('hubbotProvDetailHeadSub');

 open('web-search');
 const websearch = {
  dialogIsWebsearchDetail: dlg.classList.contains('is-websearch-detail'),
  sectionHead: headShown('#hubbotWebSearchSection > .hubbot-card-head'),
  detailId: dlg.getAttribute('data-detail-id'),
 };

 return { subDetail, oauthDirect, ocxProxy, websearch };
})()
"""

_SCENARIO_LIST_FIRST = r"""
(() => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 hubBotMemoriesCache = [{ id: 'mem-1', title: '배포 전 승인', rule: '프로덕션 배포 전 승인', scope: 'global', active: false }];
 hubBotMemoriesAvailable = true;
 hubBotMissionsCache = [{ id: 'mis-1', goal: '랜딩 리뉴얼', status: 'draft', steps: [] }];
 hubBotMissionsAvailable = true;
 hubBotRoutinesCache = [{
  id: 'rt-1', title: '해커톤 감시', prompt: '진행 현황 확인', schedule_kind: 'daily',
  interval_minutes: 120, time_of_day: '09:00', days_of_week: [], timezone: 'Asia/Seoul',
  notify_policy: 'changes_only', allow_bot_outreach: true, quiet_hours_start: '', quiet_hours_end: '',
  enabled: false, status: '', recent_runs: [],
 }];
 hubBotRoutinesAvailable = true;
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 renderHubBotMemories();
 renderHubBotMissions();
 renderHubBotRoutines();

 const state = () => ({
  memList: __isShown($('hubbotMemListView')),
  memForm: __isShown($('hubbotMemFormView')),
  missionList: __isShown($('hubbotMissionListView')),
  missionForm: __isShown($('hubbotMissionFormView')),
  routineList: __isShown($('hubbotRoutineListView')),
  routineForm: __isShown($('hubbotRoutineFormView')),
 });

 activateHubBotTab('hubbotTabMemories', false);
 const memDefault = state();
 openHubBotMemForm(null);
 const memCreate = Object.assign(state(), {
  title: $('hubbotMemFormTitle').textContent,
  btn: ($('hubbotMemAddBtn').querySelector('.kub-lbl') || $('hubbotMemAddBtn')).textContent,
  scopeOptions: Array.from($('hubbotMemScope').options).map(o => o.value),
 });
 closeHubBotMemForm();
 const memBack = state();
 const memEditBtn = $('hubbotMemList').querySelector('.hubbot-ops-edit');
 memEditBtn.click();
 const memEdit = Object.assign(state(), {
  title: $('hubbotMemFormTitle').textContent,
  formTitle: $('hubbotMemTitle').value,
  formRule: $('hubbotMemRule').value,
  formScope: $('hubbotMemScope').value,
  btn: ($('hubbotMemAddBtn').querySelector('.kub-lbl') || $('hubbotMemAddBtn')).textContent,
 });

 activateHubBotTab('hubbotTabMissions', false);
 const missionDefault = state();
 openHubBotMissionForm();
 const missionCreate = Object.assign(state(), { title: $('hubbotMissionFormTitle').textContent });
 closeHubBotMissionForm();
 const missionBack = state();

 activateHubBotTab('hubbotTabRoutines', false);
 const routineDefault = state();
 openHubBotRoutineForm(null);
 const routineCreate = Object.assign(state(), {
  title: $('hubbotRoutineFormTitle').textContent,
  btn: ($('hubbotRoutineCreateBtn').querySelector('.kub-lbl') || $('hubbotRoutineCreateBtn')).textContent,
  quietStart: $('hubbotRoutineQuietStart').value,
  quietEnd: $('hubbotRoutineQuietEnd').value,
 });
 closeHubBotRoutineForm();
 const routineBack = state();
 const routineEditBtn = $('hubbotRoutineList').querySelector('.hubbot-ops-edit');
 routineEditBtn.click();
 const routineEdit = Object.assign(state(), {
  title: $('hubbotRoutineFormTitle').textContent,
  formTitle: $('hubbotRoutineTitle').value,
  formPrompt: $('hubbotRoutinePrompt').value,
  formKind: $('hubbotRoutineKind').value,
  formTime: $('hubbotRoutineTime').value,
  quietStart: $('hubbotRoutineQuietStart').value,
  quietEnd: $('hubbotRoutineQuietEnd').value,
  btn: ($('hubbotRoutineCreateBtn').querySelector('.kub-lbl') || $('hubbotRoutineCreateBtn')).textContent,
 });

 return {
  memDefault, memCreate, memBack, memEdit,
  missionDefault, missionCreate, missionBack,
  routineDefault, routineCreate, routineBack, routineEdit,
  seedBeforeList: (() => {
   const list = $('hubbotMemList');
   const seed = $('hubbotSeedDefaultGuidelinesBar');
   const dream = $('hubbotDreamBar');
   const evo = $('hubbotEvolutionsSection');
   return seed.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING
    && dream.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING
    && list.compareDocumentPosition(evo) & Node.DOCUMENT_POSITION_FOLLOWING ? true : false;
  })(),
 };
})()
"""

_SCENARIO_EDIT_PAYLOADS = r"""
(async () => {
 const dlg = $('hubbotSettingsDialog');
 hubBotConfigCache = __hubBotTestConfig();
 hubBotMemoriesCache = [{ id: 'mem-9', title: '기존 규칙', rule: '기존 내용', scope: 'custom-scope', active: false }];
 hubBotMemoriesAvailable = true;
 hubBotRoutinesCache = [{
  id: 'rt-9', title: '기존 루틴', prompt: '기존 요청', schedule_kind: 'interval',
  interval_minutes: 30, time_of_day: '09:00', days_of_week: [], timezone: 'America/New_York',
  notify_policy: 'always', allow_bot_outreach: false, quiet_hours_start: '', quiet_hours_end: '',
  enabled: false, status: '', recent_runs: [],
 }];
 hubBotRoutinesAvailable = true;
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 renderHubBotMemories();
 renderHubBotRoutines();

 activateHubBotTab('hubbotTabMemories', false);
 window.__apiCalls = [];
 $('hubbotMemList').querySelector('.hubbot-ops-edit').click();
 const scopeOptions = Array.from($('hubbotMemScope').options).map(o => o.value);
 $('hubbotMemTitle').value = '수정된 규칙';
 $('hubbotMemRule').value = '수정된 내용';
 await addHubBotMemory();
 const memCall = window.__apiCalls.filter(c => c.method === 'PATCH').pop() || null;
 const afterMemSave = {
  formShown: __isShown($('hubbotMemFormView')),
  listShown: __isShown($('hubbotMemListView')),
  editingId: hubBotMemoryEditingId,
  titleValue: $('hubbotMemTitle').value,
 };

 activateHubBotTab('hubbotTabRoutines', false);
 window.__apiCalls = [];
 $('hubbotRoutineList').querySelector('.hubbot-ops-edit').click();
 const quietOnOpen = { start: $('hubbotRoutineQuietStart').value, end: $('hubbotRoutineQuietEnd').value };
 $('hubbotRoutinePrompt').value = '수정된 요청';
 await createHubBotRoutine();
 const routineCall = window.__apiCalls.filter(c => c.path.indexOf('/routines/') >= 0).pop() || null;
 const afterRoutineSave = {
  formShown: __isShown($('hubbotRoutineFormView')),
  listShown: __isShown($('hubbotRoutineListView')),
  editingId: hubBotRoutineEditingId,
  quietStart: $('hubbotRoutineQuietStart').value,
  quietEnd: $('hubbotRoutineQuietEnd').value,
 };

 return {
  scopeOptions,
  memCall,
  afterMemSave,
  routineCall,
  quietOnOpen,
  afterRoutineSave,
 };
})()
"""

_SCENARIOS = [
    {
        "name": "browse_icons_groups_filter_and_enter",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_BROWSE,
        "pressEnter": True,
        "afterScript": _AFTER_BROWSE,
    },
    {
        "name": "tick_preserves_focus_and_detail",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_TICK,
    },
    {
        "name": "geometry_desktop_dark",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_GEOMETRY,
    },
    {
        "name": "geometry_desktop_light",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "light",
        "script": _SCENARIO_GEOMETRY,
    },
    {
        "name": "geometry_narrow_dark",
        "width": 390,
        "height": 844,
        "mobile": True,
        "theme": "dark",
        "script": _SCENARIO_GEOMETRY,
    },
    {
        "name": "geometry_narrow_light",
        "width": 390,
        "height": 844,
        "mobile": True,
        "theme": "light",
        "script": _SCENARIO_GEOMETRY,
    },
    {
        "name": "geometry_narrow_window_dark",
        "width": 720,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_GEOMETRY,
    },
    {
        "name": "toggle_row_geometry",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_TOGGLE_ROW,
        "screenshot": "/tmp/toggle-row-after.png",
    },
    {
        "name": "decision_detail",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_DECISION_DETAIL,
    },
    {
        "name": "models_tab",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_MODELS_TAB,
    },
    {
        "name": "detail_heads",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_DETAIL_HEADS,
    },
    {
        "name": "list_first_views",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_LIST_FIRST,
    },
    {
        "name": "edit_payloads",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_EDIT_PAYLOADS,
    },
    {
        "name": "toggle_grid_1280",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_TOGGLE_GRID,
    },
    {
        "name": "toggle_grid_600",
        "width": 600,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_TOGGLE_GRID,
    },
    {
        "name": "toggle_grid_360",
        "width": 360,
        "height": 780,
        "mobile": True,
        "theme": "dark",
        "script": _SCENARIO_TOGGLE_GRID,
    },
    {
        "name": "save_api_edit_switch_tab",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_SAVE_API_EDIT,
    },
    {
        "name": "save_oauth_edit_switch_tab",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_SAVE_OAUTH_EDIT,
    },
    {
        "name": "save_opencode_free_defaults",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_SAVE_OPENCODE,
    },
    {
        "name": "save_oauth_zero_input_preserve",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_SAVE_OAUTH_ZERO,
    },
    {
        "name": "save_back_restores_snapshot",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_SAVE_BACK,
    },
    {
        "name": "resync_before_fetch_deepseek_detail",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_RESYNC_BEFORE_FETCH_DEEPSEEK,
    },
    {
        "name": "reopen_saved_provider_resets_fields",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_REOPEN_SAVED_PROVIDER_RESETS_FIELDS,
    },
    {
        "name": "resync_in_detail_deepseek",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_RESYNC_IN_DETAIL_DEEPSEEK,
    },
    {
        "name": "footer_modes_and_submit_guard",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_FOOTER_MODES,
    },
    {
        "name": "websearch_save_and_back",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_WEBSEARCH_SAVE_BACK,
    },
    {
        "name": "websearch_delete_reset_on_back",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_WEBSEARCH_DELETE_RESET,
    },
    {
        "name": "oauth_resync_edit_switch_ops",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_OAUTH_RESYNC_TAB_DISCARD,
    },
    {
        "name": "auth_card_matches_viewed_provider",
        "width": 1280,
        "height": 900,
        "mobile": False,
        "theme": "dark",
        "script": _SCENARIO_AUTH_MATCHING,
    },
]


def _extracted_provider_helpers_js() -> str:
    drawer_src = DRAWER_JS.read_text(encoding="utf-8")
    jobs_src = JOBS_JS.read_text(encoding="utf-8")
    consts = [
        "HUBBOT_PROVIDER_DEFAULTS",
        "HUBBOT_API_PROVIDER_FALLBACK",
        "HUBBOT_AUTH_PROVIDERS",
        "HUBBOT_DECISION_MODES",
        "HUBBOT_DECISION_PROVIDER_FALLBACK",
        "HUBBOT_REASONING_KNOWN",
        "HUBBOT_REASONING_DEFAULT_LEVELS",
        "HUBBOT_REASONING_LABELS",
        "HUBBOT_REASONING_FALLBACK_BY_MODEL",
        "HUBBOT_OPENCODE_ID",
        "HUBBOT_OPENCODE_AUTH_URL",
        "HUBBOT_MEMORY_SCOPES",
        "HUBBOT_MISSION_STATUS_ALIASES",
    ]
    functions = [
        "hubBotProviderCatalog",
        "hubBotProviderDefaultsFor",
        "hubBotPlainObject",
        "hubBotSubscriptionCliKeys",
        "buildHubBotConfigPayload",
        "hubBotProviderStatus",
        "hubBotSettingsSummaryText",
        "hubBotDecisionMode",
        "hubBotDecisionModeFromConfig",
        "hubBotDecisionProviderEntry",
        "hubBotDecisionProviderCatalog",
        "hubBotDecisionProviderDefaultsFor",
        "hubBotClampStallMinutes",
        "hubBotNormalizeReasoningEffort",
        "hubBotReasoningLevelsFor",
        "hubBotReasoningLabel",
        "hubBotWireReasoningListeners",
        "renderHubBotReasoningGroup",
        "setHubBotSettingsStatus",
        "setHubBotAuthStatus",
        "hubBotKeySavedFlag",
        "hubBotKeyStatusText",
        "renderHubBotSubCards",
        "syncHubBotDialog",
        "renderHubBotAuthCard",
        "hubBotIsTerminalAuthStatus",
        "activateHubBotTab",
        "collectHubBotConfigFormValues",
        "hubBotOpenCodeLlmDefaults",
        "hubBotOpenCodeDecisionDefaults",
        "hubBotLlmUnconfigured",
        "hubBotDecisionUnconfigured",
        "hubBotSelectedOpenCodeLlm",
        "hubBotSelectedOpenCodeDecision",
        "hubBotOpenCodeCardVisible",
        "hubBotSelectOptionExists",
        "hubBotChooseOpenCode",
        "applyHubBotOpenCodeDefaults",
        "hubBotOpenCodeAuthLink",
        "hubBotOpenCodeCard",
        "hubBotOpenCodeDecisionRow",
        "hubBotWireOpenCodeListeners",
        "renderHubBotOpenCodeCard",
        "addHubBotMemory",
        "hubBotMemoryScopeLabel",
        "hubBotMissionStatusLabel",
        "normalizeHubBotMissionStatus",
        "hubBotFallbackProviderFor",
        "hubBotFallbackKeySaved",
        "collectHubBotFallbackFormValues",
        "buildHubBotFallbackPayload",
        "syncHubBotFallbackChips",
        "renderHubBotFallbackSection",
    ]
    parts = [_extract_js_const(drawer_src, name) for name in consts]
    parts.append(_extract_tab_id_declarations(drawer_src))
    parts.extend(_extract_js_function(drawer_src, name) for name in functions)
    parts.append(_extract_js_function(jobs_src, "applyHubBotProviderDefaults"))
    parts.append(_extract_js_function(jobs_src, "applyHubBotProviderPreset"))
    return "\n".join(parts)


def _build_provider_test_page() -> str:
    html = DASHBOARD_PATH.read_text(encoding="utf-8")
    styles = "\n".join(_extract_styles(html))
    dialog_html = _extract_dialog_html(html, "hubbotSettingsDialog")
    scripts = [
        _BOOTSTRAP_JS,
        _extracted_provider_helpers_js(),
        PROVIDER_LIST_JS.read_text(encoding="utf-8"),
        WEB_SEARCH_JS.read_text(encoding="utf-8"),
        ROUTINES_JS.read_text(encoding="utf-8"),
        _WIRE_JS,
        _HELPERS_JS,
    ]
    parts = [
        "<!doctype html>\n",
        '<html lang="ko" data-theme="dark"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<style>{styles}</style></head><body>",
        dialog_html,
    ]
    for script in scripts:
        parts.append("<script>\n" + script + "\n</script>")
    parts.append("</body></html>")
    return "".join(parts)


_CDP_HARNESS_JS = r"""
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const chromeBin = process.argv[2];
const htmlPath = process.argv[3];
const scenariosPath = process.argv[4];
const scenarios = JSON.parse(fs.readFileSync(scenariosPath, 'utf8'));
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
    const env = { ...process.env };
    if (process.platform === 'linux') {
      args.push('--no-sandbox', '--disable-dev-shm-usage');
      env.DBUS_SESSION_BUS_ADDRESS = '/dev/null';
    }
    const proc = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'], env });
    let stderr = '';
    const timer = setTimeout(() => {
      try { proc.kill('SIGKILL'); } catch {}
      reject(new Error('Chrome startup timed out. stderr=' + stderr));
    }, 45000);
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

async function evaluate(cdp, sessionId, expression) {
  const res = await cdp.send('Runtime.evaluate', {
    expression,
    returnByValue: true,
    awaitPromise: true,
  }, sessionId);
  if (res.exceptionDetails) {
    const desc = res.exceptionDetails.exception && res.exceptionDetails.exception.description;
    throw new Error('Page evaluation failed: ' + (desc || JSON.stringify(res.exceptionDetails)));
  }
  return res.result ? res.result.value : undefined;
}

async function waitReady(cdp, sessionId) {
  for (let i = 0; i < 120; i++) {
    const ready = await evaluate(cdp, sessionId, 'document.readyState === "complete" && !!document.getElementById("hubbotSettingsDialog") && !!document.getElementById("hubbotProviderMasterShell")');
    if (ready) return;
    await new Promise(r => setTimeout(r, 50));
  }
  throw new Error('Test page did not become ready');
}

async function pressEnter(cdp, sessionId) {
  const base = { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 };
  await cdp.send('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base }, sessionId);
  await cdp.send('Input.dispatchKeyEvent', { type: 'char', ...base, text: '\r', unmodifiedText: '\r' }, sessionId);
  await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', ...base }, sessionId);
  await new Promise(r => setTimeout(r, 150));
}

(async () => {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'hubbot-prov-cdp-'));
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

    const results = {};
    for (let index = 0; index < scenarios.length; index++) {
      const sc = scenarios[index];
      await cdp.send('Emulation.setDeviceMetricsOverride', {
        width: sc.width,
        height: sc.height,
        deviceScaleFactor: 1,
        mobile: Boolean(sc.mobile),
      }, sessionId);
      await cdp.send('Page.navigate', { url: htmlUrl + '?run=' + index }, sessionId);
      await waitReady(cdp, sessionId);
      if (sc.theme) {
        await evaluate(cdp, sessionId, 'document.documentElement.setAttribute("data-theme", ' + JSON.stringify(sc.theme) + '); true');
      }
      const first = await evaluate(cdp, sessionId, sc.script);
      if (sc.screenshot) {
        await new Promise(r => setTimeout(r, 120));
        const shot = await cdp.send('Page.captureScreenshot', { format: 'png' }, sessionId);
        fs.writeFileSync(sc.screenshot, Buffer.from(shot.data, 'base64'));
      }
      let after = null;
      if (sc.pressEnter || sc.focusSelector) {
        if (sc.focusSelector) {
          await evaluate(cdp, sessionId, '(() => { const el = document.querySelector(' + JSON.stringify(sc.focusSelector) + '); if (el) el.focus(); return true; })()');
        }
        if (sc.pressEnter) await pressEnter(cdp, sessionId);
        if (sc.afterScript) after = await evaluate(cdp, sessionId, sc.afterScript);
      }
      results[sc.name] = { first, after };
    }

    ws.close();
    console.log(JSON.stringify(results));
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


class HubBotProviderListBrowserTests(unittest.TestCase):
    results: dict

    @classmethod
    def setUpClass(cls) -> None:
        chrome = _find_chrome_binary()
        node = shutil.which("node")
        if chrome is None or node is None:
            raise AssertionError(f"Headless Chrome tests require chrome and node (chrome={chrome!r}, node={node!r})")

        page = _build_provider_test_page()
        with tempfile.TemporaryDirectory(prefix="hubbot_prov_cdp_") as tmp:
            tmp_path = Path(tmp)
            html_path = tmp_path / "hubbot_provider_page.html"
            js_path = tmp_path / "run_cdp.js"
            scenarios_path = tmp_path / "scenarios.json"
            html_path.write_text(page, encoding="utf-8")
            js_path.write_text(_CDP_HARNESS_JS, encoding="utf-8")
            scenarios_path.write_text(json.dumps(_SCENARIOS), encoding="utf-8")
            proc = subprocess.run(
                [node, str(js_path), chrome, str(html_path), str(scenarios_path)],
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
        if proc.returncode != 0:
            raise AssertionError(
                f"Headless Chrome CDP provider harness failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
        cls.results = json.loads(lines[-1])

    # --- 1. Icons, grouping, search filtering, Enter guard ----------------

    def test_browse_icons_grouping_and_search_filter(self) -> None:
        r = self.results["browse_icons_groups_filter_and_enter"]["first"]

        initial = r["initial"]
        # Five clean sections, in the order the brief pins them.
        self.assertEqual(initial["connectedLabel"], "\uc5f0\uacb0\ub428")
        self.assertEqual(initial["subLabel"], "\uad6c\ub3c5 \uc778\uc99d")
        self.assertEqual(initial["apiLabel"], "API \uc81c\uacf5\uc790")
        self.assertEqual(initial["webSearchLabel"], "\uc6f9 \uac80\uc0c9")
        self.assertEqual(initial["decisionLabel"], "\ube60\ub978 \ud310\ub2e8(\ub514\uc2dc\uc804) \ubaa8\ub378")
        self.assertEqual(sorted(initial["connected"]), ["anthropic", "chatgpt-sub"])
        self.assertEqual(
            sorted(initial["subscription"]),
            ["claude-sub", "gemini-sub", "grok-sub", "oauth-direct", "ocx-proxy"],
        )
        self.assertIn("openai", initial["api"])
        self.assertIn("openai-compat", initial["api"])
        self.assertIn("opencode", initial["api"])
        self.assertEqual(initial["websearch"], ["web-search"])
        self.assertEqual(initial["decision"], ["decision"])
        self.assertEqual(initial["decisionRowText"], "\ube60\ub978 \ud310\ub2e8(\ub514\uc2dc\uc804) \ubaa8\ub378")
        self.assertEqual(initial["decisionPill"], "\ub044\uae30")
        self.assertFalse(initial["connectedGroupHidden"])
        self.assertFalse(initial["connectedSectionHidden"], "the search header section must always stay visible")
        self.assertTrue(initial["searchShown"])
        self.assertFalse(initial["subSectionHidden"])
        self.assertFalse(initial["apiSectionHidden"])
        self.assertFalse(initial["webSearchSectionHidden"])
        self.assertTrue(initial["connectedEmptyHidden"])
        self.assertTrue(initial["searchEmptyHidden"])
        self.assertEqual(initial["defaultTitle"], "Anthropic (Claude)")
        self.assertEqual(initial["footerMode"], "master")
        self.assertEqual(initial["legacyShown"], {"intro": False, "cards": False, "oauth": False, "auth": False})
        self.assertEqual(r["tabs"]["subLabel"], "\uc81c\uacf5\uc790")
        self.assertEqual(r["tabs"]["subSelected"], "true")
        self.assertTrue(r["tabs"]["subActiveClass"])
        self.assertEqual(r["tabs"]["keyDisplay"], "none")
        self.assertEqual(r["tabs"]["keyAriaHidden"], "true")
        self.assertEqual(r["tabs"]["panelKeyLabelledBy"], "hubbotTabSub")
        self.assertEqual(r["footer"], {"mode": "master", "testShown": False, "resetShown": False, "saveShown": False, "closeShown": True})

        # Every row renders a per-service inline SVG icon stroked with currentColor.
        icons = r["icons"]
        self.assertGreaterEqual(len(icons), 22)
        for pid, info in icons.items():
            with self.subTest(provider=pid):
                self.assertTrue(info["hasSvg"], f"{pid} row missing svg")
                self.assertTrue(info["inIconSlot"], f"{pid} svg must live inside .hubbot-prov-ico")
                self.assertEqual(info["stroke"], "currentColor")
                self.assertEqual(info["fill"], "none")
                self.assertEqual(info["ariaHidden"], "true")
                self.assertGreaterEqual(info["childCount"], 1)
                self.assertEqual(info["tag"], "BUTTON")
                self.assertIn(info["pillClass"], ("hubbot-prov-row-pill is-ok", "hubbot-prov-row-pill is-warn", "hubbot-prov-row-pill is-off"))
        self.assertNotIn("currentColor", [icons[pid]["computedStroke"] for pid in ("openai", "anthropic")])

        # Distinct per-service glyph shapes + alias mapping to the base service icon.
        canonical = [
            "openai", "anthropic", "gemini", "xai", "deepseek", "openrouter", "moonshot", "zai",
            "qwen-cloud", "minimax", "groq", "cerebras", "opencode", "ollama", "ocx-proxy", "oauth-direct",
            "openai-compat", "decision",
        ]
        shapes = {pid: icons[pid]["shape"] for pid in canonical}
        self.assertEqual(len(set(shapes.values())), len(canonical), f"icons are not distinct per service: {shapes}")
        self.assertEqual(icons["chatgpt-sub"]["shape"], icons["openai"]["shape"])
        self.assertEqual(icons["claude-sub"]["shape"], icons["anthropic"]["shape"])
        self.assertEqual(icons["grok-sub"]["shape"], icons["xai"]["shape"])
        self.assertEqual(icons["gemini-sub"]["shape"], icons["gemini"]["shape"])
        self.assertNotEqual(icons["openai-compat"]["shape"], icons["ollama"]["shape"])
        self.assertNotEqual(icons["openai-compat"]["shape"], icons["anthropic"]["shape"])

        # Server-driven grouping: flipping providers[].connected / connection_status moves rows.
        flipped = r["flipped"]
        self.assertEqual(sorted(flipped["connected"]), ["ocx-proxy", "openai"])
        self.assertNotIn("anthropic", flipped["connected"])
        self.assertIn("anthropic", flipped["api"])
        self.assertIn("chatgpt-sub", flipped["subscription"])
        self.assertEqual(r["flippedIcons"]["openai"]["pill"], "\uc5f0\uacb0\ub428")
        self.assertIn("is-ok", r["flippedIcons"]["openai"]["pillClass"])
        self.assertEqual(r["flippedIcons"]["anthropic"]["pill"], "\ubbf8\uc5f0\uacb0")
        self.assertIn("is-off", r["flippedIcons"]["anthropic"]["pillClass"])
        self.assertEqual(r["flippedIcons"]["claude-sub"]["pill"], "\uc124\uce58\ub428")
        self.assertIn("is-warn", r["flippedIcons"]["claude-sub"]["pillClass"])

        # oauth-bearer row maps onto oauth-direct vs ocx-proxy based on base_url.
        self.assertIn("oauth-direct", r["oauthDirect"]["connected"])
        self.assertNotIn("ocx-proxy", r["oauthDirect"]["connected"])
        self.assertIn("ocx-proxy", r["oauthDirect"]["subscription"])
        self.assertIn("ocx-proxy", r["ocxRemap"]["connected"])
        self.assertNotIn("oauth-direct", r["ocxRemap"]["connected"])
        self.assertIn("oauth-direct", r["ocxRemap"]["subscription"])

        # No connected providers -> connected group hidden + empty hint, but the
        # section header (with the search input) stays visible.
        none_connected = r["noneConnected"]
        self.assertEqual(none_connected["connected"], [])
        self.assertTrue(none_connected["connectedGroupHidden"])
        self.assertFalse(none_connected["connectedSectionHidden"])
        self.assertTrue(none_connected["searchShown"])
        self.assertFalse(none_connected["connectedEmptyHidden"])
        self.assertIn("anthropic", none_connected["api"])

        # Search filtering narrows rows; empty query restores everything.
        filters = r["filters"]
        self.assertEqual(filters["anthro"]["visible"], ["anthropic"])
        self.assertFalse(filters["anthro"]["connectedGroupHidden"])
        self.assertTrue(filters["anthro"]["apiSectionHidden"])
        self.assertTrue(filters["anthro"]["subSectionHidden"])
        self.assertTrue(filters["anthro"]["webSearchSectionHidden"])
        self.assertTrue(filters["anthro"]["searchShown"])
        self.assertEqual(filters["none"]["visible"], [])
        self.assertFalse(filters["none"]["searchEmptyHidden"])
        self.assertTrue(filters["none"]["connectedGroupHidden"])
        self.assertFalse(filters["none"]["connectedSectionHidden"])
        self.assertTrue(filters["none"]["subSectionHidden"])
        self.assertTrue(filters["none"]["apiSectionHidden"])
        self.assertTrue(filters["cleared"]["searchEmptyHidden"])
        self.assertFalse(filters["cleared"]["connectedGroupHidden"])
        self.assertFalse(filters["cleared"]["subSectionHidden"])
        self.assertFalse(filters["cleared"]["apiSectionHidden"])
        self.assertFalse(filters["cleared"]["webSearchSectionHidden"])
        self.assertEqual(filters["ocx"]["visible"], ["ocx-proxy"])
        self.assertTrue(filters["ocx"]["connectedGroupHidden"])
        self.assertFalse(filters["ocx"]["subSectionHidden"])
        self.assertEqual(filters["decision"]["visible"], ["decision"])
        self.assertTrue(filters["decision"]["connectedGroupHidden"])
        self.assertFalse(filters["decision"]["connectedSectionHidden"])
        self.assertEqual(filters["back"]["connected"], initial["connected"])
        self.assertEqual(sorted(filters["back"]["visible"]), sorted(initial["connected"] + initial["subscription"] + initial["api"] + initial["websearch"] + initial["decision"]))

        # Search retains typed value + caret before the Enter key press.
        focus = r["focus"]
        self.assertEqual(focus["activeId"], "hubbotProviderSearch")
        self.assertEqual(focus["value"], "anthro")
        self.assertEqual((focus["start"], focus["end"]), (2, 2))

    def test_enter_in_provider_search_does_not_submit_form(self) -> None:
        after = self.results["browse_icons_groups_filter_and_enter"]["after"]
        self.assertEqual(after["submitCount"], 0, "Enter in provider search submitted the settings form")
        self.assertEqual(after["searchEnter"]["keydowns"], 1)
        self.assertEqual(after["searchEnter"]["prevented"], 1)
        self.assertEqual(after["activeId"], "hubbotProviderSearch")
        self.assertEqual(after["value"], "anthro")
        self.assertEqual(after["visible"], ["anthropic"])

    # --- 2. Periodic tick preserves focus and active detail ----------------

    def test_periodic_tick_preserves_search_focus_signin_focus_and_detail(self) -> None:
        r = self.results["tick_preserves_focus_and_detail"]["first"]

        search = r["afterSearchTick"]
        self.assertTrue(search["activeIsSearch"], "tick moved focus away from #hubbotProviderSearch")
        self.assertEqual(search["value"], "anth")
        self.assertEqual((search["caretStart"], search["caretEnd"]), (2, 2))
        self.assertEqual(search["visible"], ["anthropic"])

        signin = r["afterSignInTick"]
        self.assertTrue(signin["activeIsButton"], "tick moved focus away from subscription sign-in button")
        self.assertEqual(signin["activeProvider"], "chatgpt-sub")
        self.assertTrue(signin["activeConnected"], "tick replaced the subscription sign-in button node")
        self.assertIn("구독 연결 시작", signin["label"])

        before = r["detailBefore"]
        after = r["detailAfter"]
        self.assertEqual(before["kind"], "api")
        self.assertEqual(before["provider"], "anthropic")
        self.assertFalse(before["headHidden"])
        self.assertFalse(before["panelKeyHidden"])
        self.assertTrue(before["panelSubHidden"])
        self.assertTrue(before["masterHidden"])
        self.assertEqual(after["kind"], "api", "tick dropped the active detail view")
        self.assertEqual(after["provider"], "anthropic")
        self.assertEqual(after["headHidden"], before["headHidden"])
        self.assertEqual(after["panelKeyHidden"], before["panelKeyHidden"])
        self.assertEqual(after["panelSubHidden"], before["panelSubHidden"])
        self.assertEqual(after["masterHidden"], before["masterHidden"])
        self.assertEqual(after["baseUrl"], before["baseUrl"])
        self.assertEqual(after["model"], before["model"])
        self.assertTrue(after["backBtnShown"])
        self.assertTrue(after["backBtnFocused"], "tick lost focus on the detail back button")

    # --- 3. Detail view geometry (desktop/narrow x dark/light) -------------

    def _assert_geometry(self, r: dict, label: str, narrow: bool) -> None:
        with self.subTest(case=label, part="subscription"):
            sub = r["sub"]
            self.assertEqual(sub["detailKind"], "sub")
            self.assertEqual(sub["detailProvider"], "chatgpt-sub")
            self.assertEqual(sub["scrollTop"], 0.0, f"{label}: detail entry must reset dlg.scrollTop to 0")
            self.assertTrue(sub["masterHidden"])
            self.assertTrue(sub["headShown"])
            self.assertTrue(sub["headInside"], f"{label}: detail header off-screen: {sub['headRect']} vs {sub['base']['area']['visible']}")
            self.assertTrue(sub["backShown"])
            self.assertTrue(sub["backInside"], f"{label}: back button off-screen: {sub['base']['area']['visible']}")
            self.assertIn("제공자", sub["backText"])
            self.assertIn("←", sub["backText"])
            self.assertTrue(sub["headSvg"])
            self.assertIn("ChatGPT", sub["title"])
            self.assertEqual(sub["pill"], "연결됨")
            self.assertIn("is-ok", sub["pillClass"])
            self.assertTrue(sub["cardShown"])
            self.assertTrue(sub["cardInside"], f"{label}: subscription card off-screen: {sub['base']['area']['visible']}")
            self.assertTrue(sub["oauthCardHidden"])
            self.assertTrue(sub["authCardHidden"])
            self.assertEqual(sub["base"]["stickyPosition"], "sticky")
            self.assertTrue(sub["base"]["stickyInside"], f"{label}: sticky footer off-screen at detail entry: {sub['base']['sticky']} vs {sub['base']['area']['visible']}")
            self.assertEqual(sub["detailOverflow"], [], f"{label}: horizontal overflow in subscription detail")

        with self.subTest(case=label, part="auth_card"):
            auth = r["auth"]
            self.assertTrue(auth["shown"], f"{label}: #hubbotAuthCard hidden during active flow")
            self.assertTrue(auth["inside"], f"{label}: #hubbotAuthCard off-screen: {auth['rect']} vs {r['sub']['base']['area']['visible']}")
            self.assertIn("chatgpt-sub", auth["title"])
            self.assertTrue(auth["headInside"])
            self.assertTrue(auth["footInside"])

        with self.subTest(case=label, part="top_status_banner"):
            status = r["status"]
            self.assertTrue(status["shown"], f"{label}: detail status banner not shown")
            self.assertTrue(status["inside"], f"{label}: detail status banner off-screen")
            self.assertTrue(status["isError"])
            self.assertIn("연결 테스트 실패", status["text"])
            self.assertTrue(status["headInside"])
            self.assertTrue(status["footInside"])
            self.assertTrue(status["settingsStatusShown"])
            self.assertTrue(status["settingsStatusInside"], f"{label}: #hubbotSettingsStatus off-screen in sticky footer")

        with self.subTest(case=label, part="back_to_browse"):
            back = r["backFromSub"]
            self.assertIsNone(back["detail"])
            self.assertFalse(back["masterHidden"])
            self.assertFalse(back["panelSubHidden"])
            self.assertEqual(back["focusedRow"], "chatgpt-sub")

        with self.subTest(case=label, part="ocx_proxy"):
            ocx = r["ocx"]
            self.assertEqual(ocx["scrollTopAtEntry"], 0.0)
            self.assertEqual(ocx["provider"], "ocx-proxy")
            self.assertTrue(ocx["headShown"])
            self.assertTrue(ocx["headInside"])
            self.assertIn("OpenCodex", ocx["title"])
            self.assertTrue(ocx["cardShown"])
            self.assertTrue(ocx["cardInside"])
            self.assertTrue(ocx["oauthCardShown"])
            self.assertIn("게이트웨이 설정 불러오기", ocx["btnLabel"])
            self.assertEqual(ocx["before"], {"baseUrl": "", "model": ""})
            self.assertEqual(ocx["after"]["baseUrl"], "http://127.0.0.1:8080/v1")
            self.assertEqual(ocx["after"]["model"], "glm-zcode/glm-5.3")
            self.assertTrue(ocx["baseFieldInside"], f"{label}: ocx filled base_url field off-screen after scroll")
            self.assertTrue(ocx["modelFieldInside"], f"{label}: ocx filled model field off-screen after scroll")
            self.assertTrue(ocx["tokenFocused"], f"{label}: ocx preset should focus the token input")
            self.assertTrue(ocx["footInsideAfterScroll"], f"{label}: sticky footer lost inside viewport after scrolling ocx fields")

        with self.subTest(case=label, part="api_provider"):
            api = r["api"]
            self.assertEqual(api["scrollTopAtEntry"], 0.0)
            self.assertEqual(api["kind"], "api")
            self.assertEqual(api["provider"], "openai")
            self.assertFalse(api["apiConnected"])
            self.assertFalse(api["panelKeyHidden"])
            self.assertTrue(api["panelSubHidden"])
            self.assertTrue(api["headShown"])
            self.assertTrue(api["headInside"], f"{label}: API detail head off-screen: {api['base']['area']['visible']}")
            self.assertTrue(api["backInside"])
            self.assertIn("제공자", api["backText"])
            self.assertEqual(api["title"], "OpenAI")
            self.assertEqual(api["pill"], "미연결")
            self.assertFalse(api["providerSelectShown"], f"{label}: provider <select> must be hidden in detail view")
            self.assertFalse(api["webSearchShown"])
            self.assertFalse(api["opencodeCardShown"])
            # Issue #243 step 1: unconnected fixed-cloud provider only exposes
            # the credential stage; base URL and model picker stay hidden.
            self.assertTrue(api["baseWrapHidden"])
            self.assertFalse(api["baseWrapShown"])
            self.assertTrue(api["modelBlockHidden"])
            self.assertFalse(api["modelBlockShown"])
            self.assertFalse(api["modelSelectShown"])
            self.assertTrue(api["saveKeyBtnShown"])
            self.assertEqual(api["values"]["baseUrl"], "https://api.openai.com/v1")
            self.assertEqual(api["values"]["model"], "gpt-4.1-mini")
            self.assertEqual(api["values"]["apiKey"], "")
            self.assertTrue(api["keyFieldInside"], f"{label}: API credential key field off-screen after scroll")
            self.assertFalse(api["baseFieldInside"], f"{label}: hidden API base_url field must not count as visible")
            self.assertFalse(api["modelFieldInside"], f"{label}: hidden API model field must not count as visible")
            self.assertTrue(api["footInsideAfterScroll"], f"{label}: sticky footer off-screen after scrolling API fields")
            self.assertEqual(api["detailOverflow"], [], f"{label}: horizontal overflow in API detail")

        with self.subTest(case=label, part="connected_api_model_step"):
            api = r["connectedApi"]
            self.assertEqual(api["kind"], "api")
            self.assertEqual(api["provider"], "anthropic")
            self.assertTrue(api["apiConnected"])
            self.assertTrue(api["headShown"])
            self.assertTrue(api["footInside"])
            # Issue #243 step 2: connected provider exposes the model picker,
            # while fixed-cloud endpoint/key fields stay in the Providers vault.
            self.assertFalse(api["modelBlockHidden"])
            self.assertTrue(api["modelBlockShown"])
            self.assertTrue(api["modelSelectShown"])
            self.assertEqual(api["modelSelectProvider"], "anthropic")
            self.assertEqual(api["modelSelectValue"], "claude-sonnet-4-5")
            self.assertIn("__custom__", api["modelSelectOptions"])
            self.assertTrue(api["baseWrapHidden"])
            self.assertFalse(api["baseWrapShown"])
            self.assertTrue(api["keyFieldShown"])
            self.assertTrue(api["saveKeyBtnShown"])
            self.assertEqual(api["model"], "claude-sonnet-4-5")
            self.assertFalse(api["opencodeCardShown"])
            self.assertEqual(api["detailOverflow"], [])

        with self.subTest(case=label, part="api_status_and_back"):
            self.assertTrue(r["apiStatus"]["shown"])
            self.assertTrue(r["apiStatus"]["inside"])
            self.assertTrue(r["apiStatus"]["isError"])
            self.assertTrue(r["apiStatus"]["footInside"])
            back = r["backFromApi"]
            self.assertIsNone(back["detail"])
            self.assertEqual(back["activeTab"], "hubbotTabSub")
            self.assertFalse(back["panelSubHidden"])
            self.assertTrue(back["panelKeyHidden"])
            self.assertFalse(back["masterHidden"])

        with self.subTest(case=label, part="opencode"):
            oc = r["opencodeDetail"]
            self.assertTrue(oc["cardShown"])
            self.assertTrue(oc["cardInside"])
            self.assertEqual(oc["applyLabel"], "무료 기본값 사용")
            self.assertEqual(oc["baseUrl"], "https://opencode.ai/zen/v1")
            self.assertEqual(oc["model"], "deepseek-v4.1-flash-free")
            self.assertTrue(oc["statusShown"])
            self.assertTrue(oc["statusIsSuccess"])
            self.assertIn("OpenCode", oc["statusText"])
            self.assertTrue(oc["footInside"])

        with self.subTest(case=label, part="theme"):
            area = r["sub"]["base"]["area"]
            dialog = area["dialog"]
            if narrow:
                self.assertAlmostEqual(dialog["width"], area["innerWidth"], delta=1.5)
                self.assertAlmostEqual(area["visible"]["right"] - area["visible"]["left"], area["innerWidth"], delta=1.5)
            else:
                self.assertLessEqual(dialog["width"], 560.5)
                self.assertAlmostEqual(dialog["right"], area["innerWidth"], delta=1.5)
                self.assertAlmostEqual(dialog["top"], 0.0, delta=1.5)
                self.assertAlmostEqual(dialog["bottom"], area["innerHeight"], delta=1.5)

        # Theme contrast (WCAG AA >= 4.5) across key text surfaces.
        contrast_samples = {}
        for key, info in r["contrastDetail"].items():
            contrast_samples["detail." + key] = info
        for key in ("back", "title", "pill", "statusError"):
            info = r["contrastDetail"][key]
            self.assertIsNotNone(info, f"{label}: missing contrast sample detail.{key}")
            with self.subTest(case=label, contrast="detail." + key):
                self.assertGreaterEqual(info["ratio"], 4.5, f"{label}: detail.{key} contrast {info['ratio']:.2f} < 4.5 ({info})")
        success = r["opencodeDetail"]["contrastSuccess"]
        self.assertIsNotNone(success)
        self.assertGreaterEqual(success["ratio"], 4.5, f"{label}: success banner contrast {success['ratio']:.2f} < 4.5 ({success})")

    def _assert_desktop_rules(self, name: str) -> None:
        r = self.results[name]["first"]
        geometry = r["browseGeometry"]
        self.assertEqual(geometry["searchMaxWidth"], "190px", f"{name}: desktop search should cap at 190px")
        self.assertLessEqual(geometry["searchWidth"], 190.5, f"{name}: desktop search input wider than cap")
        self.assertEqual(r["sub"]["titleOrder"], "0", f"{name}: desktop detail title keeps flex default order")

    def test_geometry_desktop_dark(self) -> None:
        self._assert_geometry(self.results["geometry_desktop_dark"]["first"], "desktop_dark", narrow=False)
        self._assert_theme("geometry_desktop_dark", "dark")
        self._assert_desktop_rules("geometry_desktop_dark")

    def test_geometry_desktop_light(self) -> None:
        self._assert_geometry(self.results["geometry_desktop_light"]["first"], "desktop_light", narrow=False)
        self._assert_theme("geometry_desktop_light", "light")
        self._assert_desktop_rules("geometry_desktop_light")

    def test_geometry_narrow_dark(self) -> None:
        self._assert_geometry(self.results["geometry_narrow_dark"]["first"], "narrow_dark", narrow=True)
        self._assert_theme("geometry_narrow_dark", "dark")
        self._assert_narrow_rules("geometry_narrow_dark")

    def test_geometry_narrow_light(self) -> None:
        self._assert_geometry(self.results["geometry_narrow_light"]["first"], "narrow_light", narrow=True)
        self._assert_theme("geometry_narrow_light", "light")
        self._assert_narrow_rules("geometry_narrow_light")

    def test_geometry_narrow_window_dark(self) -> None:
        self._assert_geometry(self.results["geometry_narrow_window_dark"]["first"], "narrow_window_dark", narrow=True)
        self._assert_theme("geometry_narrow_window_dark", "dark")
        self._assert_narrow_rules("geometry_narrow_window_dark")

    def _assert_theme(self, name: str, theme: str) -> None:
        r = self.results[name]["first"]
        dark_browse = self.results["browse_icons_groups_filter_and_enter"]["first"]["contrastBrowse"]
        browse = r["contrastBrowse"]
        dialog_bg = r["sub"]["base"]["dialogBg"]
        if theme == "light":
            self.assertIn("255, 255, 255", dialog_bg, f"light theme dialog bg expected white, got {dialog_bg}")
        else:
            self.assertNotIn("255, 255, 255", dialog_bg, f"dark theme dialog bg should not be white, got {dialog_bg}")
        # Light vs dark palettes must actually switch the row text colors.
        color = r["contrastDetail"]["title"]["color"]
        if theme == "light":
            self.assertNotEqual(color, dark_browse["rowTitle"]["color"], "light theme did not switch text color")
            self.assertNotEqual(browse["rowTitle"]["color"], dark_browse["rowTitle"]["color"], "light theme row text color unchanged")
        else:
            self.assertEqual(color, dark_browse["rowTitle"]["color"])
            self.assertEqual(browse["rowTitle"]["color"], dark_browse["rowTitle"]["color"])
        for key, info in browse.items():
            self.assertIsNotNone(info, f"{name}: missing browse contrast sample {key}")
            with self.subTest(case=name, contrast="browse." + key):
                self.assertGreaterEqual(info["ratio"], 4.5, f"{name}: browse.{key} contrast {info['ratio']:.2f} < 4.5 ({info})")
        geometry = r["browseGeometry"]
        self.assertEqual(geometry["overflow"], [], f"{name}: horizontal overflow in provider master list")
        for height in geometry["rowHeights"]:
            self.assertGreaterEqual(height, 53.5, f"{name}: provider row below 54px min-height: {height}")
        for raw_duration in geometry["rowTransition"].split(","):
            duration = raw_duration.strip()
            seconds = float(duration.rstrip("s")) if duration.endswith("s") else float(duration.rstrip("ms")) / 1000.0
            self.assertLessEqual(seconds, 0.15, f"{name}: row transition {duration} exceeds 150ms")

    def _assert_narrow_rules(self, name: str) -> None:
        r = self.results[name]["first"]
        sub = r["sub"]
        self.assertEqual(sub["titleOrder"], "3", f"{name}: narrow detail title should wrap below controls via order:3")
        self.assertAlmostEqual(sub["base"]["area"]["dialog"]["width"], sub["base"]["area"]["innerWidth"], delta=1.5)
        self.assertEqual(r["api"]["detailOverflow"], [])
        self.assertEqual(sub["detailOverflow"], [])
        geometry = r["browseGeometry"]
        self.assertEqual(geometry["searchMaxWidth"], "none", f"{name}: narrow search should drop max-width")
        self.assertGreater(geometry["searchWidth"], sub["base"]["area"]["dialog"]["width"] * 0.6, f"{name}: narrow search input too narrow")
        self.assertFalse(r["api"]["providerSelectShown"])
        self.assertFalse(r["api"]["webSearchShown"])

    # --- 4. saveIntent flows -------------------------------------------------

    def test_save_intent_api_edit_switch_tab(self) -> None:
        r = self.results["save_api_edit_switch_tab"]["first"]
        self.assertEqual(r["detailBefore"], {"panel": "hubbotPanelKey", "provider": "openai"})
        # Before switching, the edit is still an API save.
        self.assertEqual(r["detailIntent"], "api")
        self.assertEqual(r["detailPayload"]["provider"], "openai")
        self.assertEqual(r["detailPayload"]["base_url"], "https://api.openai.com/v1")
        self.assertEqual(r["detailPayload"]["model"], "gpt-4.1-mini")
        self.assertEqual(r["detailPayload"]["api_key"], "sk-new-openai-key")
        self.assertEqual(r["detailPayload"]["auth_type"], "api_key")
        self.assertNotIn("oauth_token", r["detailPayload"])
        self.assertNotIn("oauth_base_url", r["detailPayload"])
        # Switching tabs discards the hidden draft and clears the detail view.
        self.assertIsNone(r["detailAfter"], "switching tab must leave the detail view")
        self.assertEqual(r["activeTab"], "hubbotTabSub")
        self.assertFalse(r["panelSubHidden"])
        self.assertTrue(r["panelKeyHidden"])
        self.assertFalse(r["masterHidden"])
        self.assertEqual(r["footerMode"], "master")
        self.assertEqual(r["keyFieldValue"], "")
        self.assertEqual(r["fieldsAfterDiscard"], {
            "provider": "anthropic",
            "baseUrl": "https://api.anthropic.com",
            "model": "claude-sonnet-4-5",
        })
        self.assertEqual(r["saveIntent"], "preserve")
        payload = r["payload"]
        for key in ("provider", "base_url", "model", "api_key", "auth_type", "oauth_token", "oauth_base_url"):
            self.assertNotIn(key, payload, f"discarded draft must not leak {key}")
        self.assertEqual(payload["reasoning_effort"], "auto")

    def test_save_intent_oauth_edit_switch_tab(self) -> None:
        r = self.results["save_oauth_edit_switch_tab"]["first"]
        self.assertEqual(r["detailBefore"], {"panel": "hubbotPanelSub", "kind": "oauth", "provider": "oauth-direct"})
        self.assertEqual(r["detailIntent"], "oauth")
        self.assertEqual(r["detailPayload"]["oauth_token"], "oauth-token-abc")
        self.assertEqual(r["detailPayload"]["provider"], "oauth-bearer")
        self.assertIsNone(r["detailAfter"])
        self.assertEqual(r["activeTab"], "hubbotTabSub")
        self.assertFalse(r["panelSubHidden"])
        self.assertTrue(r["panelKeyHidden"])
        self.assertFalse(r["masterHidden"])
        self.assertEqual(r["footerMode"], "master")
        self.assertEqual(r["oauthFieldValue"], "")
        self.assertEqual(r["oauthBaseValue"], "")
        self.assertEqual(r["oauthModelValue"], "")
        self.assertEqual(r["saveIntent"], "preserve")
        payload = r["payload"]
        for key in ("provider", "base_url", "model", "auth_type", "oauth_token", "oauth_base_url", "oauth_model", "api_key"):
            self.assertNotIn(key, payload, f"discarded OAuth draft must not leak {key}")

    def test_save_intent_opencode_free_defaults(self) -> None:
        r = self.results["save_opencode_free_defaults"]["first"]
        self.assertTrue(r["before"]["cardShown"])
        self.assertEqual(r["before"]["applyLabel"], "무료 기본값 사용")
        self.assertEqual(r["before"]["baseUrl"], "https://opencode.ai/zen/v1")
        self.assertEqual(r["before"]["model"], "deepseek-v4.1-flash-free")
        self.assertEqual(r["afterClick"]["provider"], "opencode")
        self.assertEqual(r["afterClick"]["baseUrl"], "https://opencode.ai/zen/v1")
        self.assertEqual(r["afterClick"]["model"], "deepseek-v4.1-flash-free")
        self.assertEqual(r["afterClick"]["apiKey"], "")
        self.assertEqual(r["saveIntent"], "api")
        payload = r["payload"]
        self.assertEqual(payload["provider"], "opencode")
        self.assertEqual(payload["base_url"], "https://opencode.ai/zen/v1")
        self.assertEqual(payload["model"], "deepseek-v4.1-flash-free")
        self.assertEqual(payload["auth_type"], "none")
        self.assertNotIn("api_key", payload)
        self.assertNotIn("clear_api_key", payload)
        self.assertTrue(r["statusShown"])
        self.assertIn("OpenCode", r["statusText"])

    def test_save_intent_oauth_zero_input_preserves_provider_and_key(self) -> None:
        r = self.results["save_oauth_zero_input_preserve"]["first"]
        self.assertEqual(r["before"], {"key": "", "base": "", "model": "", "refreshUrl": "", "refreshToken": ""})
        self.assertEqual(r["saveIntent"], "preserve")
        payload = r["payload"]
        for key in ("provider", "base_url", "model", "auth_type", "api_key", "oauth_token", "oauth_base_url", "oauth_model", "clear_api_key", "clear_oauth_token"):
            self.assertNotIn(key, payload, f"preserve mode must not send {key}")
        self.assertEqual(r["merged"]["provider"], "anthropic")
        self.assertEqual(r["merged"]["base_url"], "https://api.anthropic.com")
        self.assertEqual(r["merged"]["model"], "claude-sonnet-4-5")
        self.assertEqual(r["merged"]["auth_type"], "api_key")
        self.assertTrue(r["merged"]["has_api_key"])

    def test_back_restores_browse_snapshot_without_mutating_saved_config(self) -> None:
        r = self.results["save_back_restores_snapshot"]["first"]
        self.assertEqual(r["before"], {"provider": "anthropic", "baseUrl": "https://api.anthropic.com", "model": "claude-sonnet-4-5", "key": ""})
        self.assertFalse(r["inDetail"]["panelKeyHidden"])
        self.assertEqual(r["inDetail"]["provider"], "openai")
        self.assertEqual(r["inDetail"]["baseUrl"], "https://api.openai.com/v1")
        self.assertEqual(r["inDetail"]["model"], "gpt-4.1-mini")
        self.assertEqual(r["inDetail"]["key"], "")
        self.assertEqual(r["inDetail"]["saveIntent"], "api")
        self.assertEqual(r["dirtyIntent"], "api")
        self.assertEqual(r["dirtyPayloadApiKey"], "sk-unsaved-draft")
        back = r["afterBack"]
        self.assertIsNone(back["detail"])
        self.assertEqual(back["provider"], "anthropic")
        self.assertEqual(back["baseUrl"], "https://api.anthropic.com")
        self.assertEqual(back["model"], "claude-sonnet-4-5")
        self.assertEqual(back["key"], "")
        self.assertEqual(back["activeTab"], "hubbotTabSub")
        self.assertFalse(back["panelSubHidden"])
        self.assertTrue(back["panelKeyHidden"])
        self.assertFalse(back["masterHidden"])
        self.assertEqual(back["focusedRow"], "openai")
        self.assertEqual(r["saveIntent"], "preserve")
        for key in ("provider", "base_url", "model", "api_key", "oauth_token"):
            self.assertNotIn(key, r["payload"], f"Back must not leak unsaved {key} into save payload")
        self.assertTrue(r["savedUnchanged"], "Back mutated saved hubBotConfigCache")

    # --- 5. Gate 3 provider-detail resync / stale-field scenarios (A, B, C) ---

    def test_scenario_a_resync_before_initial_fetch_keeps_deepseek_detail(self) -> None:
        r = self.results["resync_before_fetch_deepseek_detail"]["first"]
        self.assertEqual(r["beforeSync"]["detailProvider"], "deepseek")
        self.assertEqual(r["beforeSync"]["provider"], "deepseek")
        self.assertEqual(r["beforeSync"]["baseUrl"], "https://api.deepseek.com")
        after = r["afterSync"]
        self.assertEqual(after["detailProvider"], "deepseek")
        self.assertEqual(after["headTitle"], "DeepSeek")
        self.assertEqual(after["provider"], "deepseek")
        self.assertEqual(after["baseUrl"], "https://api.deepseek.com", "sync leaked saved OpenAI base_url into DeepSeek detail")
        self.assertEqual(after["model"], "deepseek-chat", "sync leaked saved OpenAI model into DeepSeek detail")
        self.assertEqual(after["apiKey"], "")
        self.assertFalse(after["keyClear"])
        self.assertEqual(r["saveIntent"], "api")
        payload = r["payload"]
        self.assertEqual(payload["provider"], "deepseek")
        self.assertEqual(payload["base_url"], "https://api.deepseek.com")
        self.assertEqual(payload["model"], "deepseek-chat")
        self.assertEqual(payload["api_key"], "sk-deepseek-scenario-a")
        self.assertNotEqual(payload["base_url"], "https://api.openai.com/v1")
        self.assertNotEqual(payload["model"], "gpt-4.1-mini")

    def test_scenario_b_reopening_saved_provider_resets_stale_edits(self) -> None:
        r = self.results["reopen_saved_provider_resets_fields"]["first"]
        switched = r["afterTabSwitch"]
        self.assertIsNone(switched["detail"])
        # Tab switch discards hidden drafts from the saved server config (openai).
        self.assertEqual(switched["provider"], "openai")
        self.assertEqual(switched["baseUrl"], "https://api.openai.com/v1")
        self.assertEqual(switched["model"], "gpt-4.1-mini")
        self.assertEqual(switched["apiKey"], "")
        opened = r["afterOpenSaved"]
        self.assertEqual(opened["detailProvider"], "openai")
        self.assertEqual(opened["provider"], "openai")
        self.assertEqual(opened["baseUrl"], "https://api.openai.com/v1", "stale DeepSeek base_url survived reopening saved OpenAI")
        self.assertEqual(opened["model"], "gpt-4.1-mini", "stale DeepSeek model survived reopening saved OpenAI")
        self.assertEqual(opened["apiKey"], "", "stale DeepSeek api key survived reopening saved OpenAI")
        self.assertFalse(opened["keyClear"])
        self.assertEqual(r["saveIntent"], "api")
        payload = r["payload"]
        self.assertEqual(payload["provider"], "openai")
        self.assertEqual(payload["base_url"], "https://api.openai.com/v1")
        self.assertEqual(payload["model"], "gpt-4.1-mini")
        self.assertNotIn("api_key", payload)
        self.assertNotEqual(payload.get("api_key"), "sk-deepseek-stale-b")

    def test_scenario_c_config_resync_in_detail_keeps_deepseek_detail(self) -> None:
        r = self.results["resync_in_detail_deepseek"]["first"]
        self.assertEqual(r["beforeSync"]["detailProvider"], "deepseek")
        self.assertEqual(r["beforeSync"]["baseUrl"], "https://api.deepseek.com")
        after = r["afterSync"]
        self.assertEqual(after["detailProvider"], "deepseek")
        self.assertEqual(after["headTitle"], "DeepSeek")
        self.assertEqual(after["provider"], "deepseek")
        self.assertEqual(after["baseUrl"], "https://api.deepseek.com", "config resync leaked saved OpenAI base_url into DeepSeek detail")
        self.assertEqual(after["model"], "deepseek-chat", "config resync leaked saved OpenAI model into DeepSeek detail")
        self.assertEqual(after["apiKey"], "")
        self.assertFalse(after["keyClear"])
        self.assertEqual(r["saveIntent"], "api")
        payload = r["payload"]
        self.assertEqual(payload["provider"], "deepseek")
        self.assertEqual(payload["base_url"], "https://api.deepseek.com")
        self.assertEqual(payload["model"], "deepseek-chat")
        self.assertEqual(payload["api_key"], "sk-deepseek-scenario-c")
        self.assertNotEqual(payload["base_url"], "https://api.openai.com/v1")
        self.assertNotEqual(payload["model"], "gpt-4.1-mini")


    # --- 6. Issue #234: unified Providers tab, zero duplicate cards, footer ---

    def test_footer_modes_and_enter_submit_guard(self) -> None:
        r = self.results["footer_modes_and_submit_guard"]["first"]
        m = r["master"]
        self.assertEqual(m["mode"], "master")
        self.assertFalse(m["testShown"])
        self.assertFalse(m["resetShown"])
        self.assertFalse(m["saveShown"])
        self.assertTrue(m["closeShown"])
        self.assertEqual(m["legacyShown"], {"intro": False, "cards": False, "oauth": False, "auth": False})
        self.assertEqual(m["submit"]["after"], m["submit"]["before"])
        self.assertTrue(m["submit"]["defaultPrevented"])

        sub_logged_in_inactive = r["detailSubLoggedInInactive"]
        self.assertEqual(sub_logged_in_inactive["mode"], "detail-sub")
        self.assertFalse(sub_logged_in_inactive["saveShown"])
        self.assertTrue(sub_logged_in_inactive["saveHidden"])
        self.assertFalse(sub_logged_in_inactive["testShown"])
        self.assertFalse(sub_logged_in_inactive["resetShown"])
        self.assertTrue(sub_logged_in_inactive["testHidden"])
        self.assertTrue(sub_logged_in_inactive["resetHidden"])
        self.assertTrue(sub_logged_in_inactive["closeShown"])
        self.assertEqual(sub_logged_in_inactive["submit"]["after"], sub_logged_in_inactive["submit"]["before"])
        self.assertEqual(sub_logged_in_inactive["selectedTab"], "true")

        sub_active = r["detailSubActive"]
        self.assertEqual(sub_active["mode"], "detail-sub")
        self.assertFalse(sub_active["saveShown"])
        self.assertTrue(sub_active["saveHidden"])
        self.assertTrue(sub_active["testShown"])
        self.assertTrue(sub_active["resetShown"])
        self.assertFalse(sub_active["testHidden"])
        self.assertFalse(sub_active["resetHidden"])
        self.assertTrue(sub_active["closeShown"])
        self.assertEqual(sub_active["submit"]["after"], sub_active["submit"]["before"])
        self.assertEqual(sub_active["selectedTab"], "true")

        sub_unconnected = r["detailSubUnconnected"]
        self.assertEqual(sub_unconnected["mode"], "detail-sub")
        self.assertFalse(sub_unconnected["saveShown"])
        self.assertFalse(sub_unconnected["testShown"])
        self.assertFalse(sub_unconnected["resetShown"])
        self.assertTrue(sub_unconnected["closeShown"])
        self.assertEqual(sub_unconnected["submit"]["after"], sub_unconnected["submit"]["before"])

        api = r["detailEditApi"]
        self.assertEqual(api["mode"], "detail-edit")
        self.assertTrue(api["testShown"])
        self.assertTrue(api["saveShown"])
        self.assertFalse(api["resetShown"])
        self.assertTrue(api["closeShown"])
        # PanelKey detail keeps the visible Providers tab selected.
        self.assertEqual(api["selectedTab"], "true")
        self.assertEqual(api["selectedKey"], "false")
        self.assertTrue(api["subActiveClass"])

        oauth = r["detailEditOauth"]
        self.assertEqual(oauth["mode"], "detail-edit")
        self.assertTrue(oauth["testShown"])
        self.assertTrue(oauth["saveShown"])
        self.assertFalse(oauth["resetShown"])
        self.assertTrue(oauth["closeShown"])

        web = r["detailWebsearch"]
        self.assertEqual(web["mode"], "detail-websearch")
        self.assertTrue(web["saveShown"])
        self.assertTrue(web["closeShown"])
        self.assertFalse(web["testShown"])
        self.assertFalse(web["resetShown"])
        self.assertFalse(web["panelKeyHidden"])
        self.assertTrue(web["panelSubHidden"])
        self.assertTrue(web["webSearchShown"])
        self.assertFalse(web["directGridShown"])
        self.assertFalse(web["opencodeShown"])
        self.assertEqual(web["selectedTab"], "true")
        self.assertEqual(web["selectedKey"], "false")

        ops = r["ops"]
        self.assertEqual(ops["mode"], "ops")
        self.assertFalse(ops["testShown"], "ops footer must show only 닫기 + 저장")
        self.assertFalse(ops["resetShown"], "ops footer must show only 닫기 + 저장")
        self.assertTrue(ops["saveShown"])
        self.assertTrue(ops["closeShown"])
        self.assertEqual(ops["submit"]["after"], ops["submit"]["before"] + 1)

        other = r["other"]
        self.assertEqual(other["mode"], "other")
        self.assertFalse(other["testShown"], "list/form tabs must show only 닫기")
        self.assertFalse(other["resetShown"], "list/form tabs must show only 닫기")
        self.assertFalse(other["saveShown"], "list/form tabs must show only 닫기")
        self.assertTrue(other["closeShown"])

    def test_websearch_row_detail_double_save_and_back(self) -> None:
        r = self.results["websearch_save_and_back"]["first"]
        before = r["masterBefore"]
        self.assertTrue(before["rowExists"])
        self.assertEqual(before["rowKind"], "websearch")
        self.assertEqual(before["rowTitle"], "웹 검색 (Firecrawl / Tavily)")
        self.assertEqual(before["rowPill"], "연결됨")
        self.assertIn("is-ok", before["rowPillClass"])
        self.assertEqual(before["apiProvider"], "anthropic")

        detail = r["detail"]
        self.assertEqual(detail["kind"], "websearch")
        self.assertEqual(detail["provider"], "web-search")
        self.assertEqual(detail["panel"], "hubbotPanelKey")
        self.assertFalse(detail["panelKeyHidden"])
        self.assertTrue(detail["panelSubHidden"])
        self.assertIn("is-provider-detail", detail["keyClass"])
        self.assertIn("is-websearch-detail", detail["keyClass"])
        self.assertTrue(detail["webSearchShown"])
        self.assertFalse(detail["directGridShown"])
        self.assertFalse(detail["opencodeShown"])
        self.assertEqual(detail["apiProvider"], "anthropic")
        self.assertEqual(detail["scrollTop"], 0.0)
        self.assertEqual(detail["footerMode"], "detail-websearch")
        self.assertEqual(detail["selectedTab"], "true")
        self.assertEqual(detail["selectedKey"], "false")
        self.assertEqual(detail["headTitle"], "웹 검색 (Firecrawl / Tavily)")

        self.assertEqual(r["saveIntent"], "preserve")
        for idx, payload in enumerate((r["payload1"], r["payload2"])):
            self.assertEqual(payload["web_search_provider"], "firecrawl")
            for key in ("provider", "base_url", "model", "auth_type", "api_key"):
                self.assertNotIn(key, payload, f"websearch save #{idx + 1} leaked {key}")
        self.assertEqual(r["payload1"]["firecrawl_api_key"], "fc-key-1")
        self.assertEqual(r["payload1"]["tavily_api_key"], "tvly-key-2")
        self.assertEqual(r["payload2"]["firecrawl_api_key"], "fc-key-3")
        self.assertNotIn("tavily_api_key", r["payload2"])

        after_sync = r["afterSync"]
        self.assertEqual(after_sync["detailKind"], "websearch")
        self.assertEqual(after_sync["detailProvider"], "web-search")
        self.assertEqual(after_sync["apiProvider"], "anthropic")
        self.assertTrue(after_sync["webSearchShown"])
        self.assertTrue(after_sync["snapshotNull"])
        self.assertEqual(after_sync["saveIntent"], "preserve")
        self.assertTrue(r["snapshotAfterSave"], "config sync must null the detail snapshot")

        back = r["afterBack"]
        self.assertIsNone(back["detail"])
        self.assertEqual(back["activeTab"], "hubbotTabSub")
        self.assertFalse(back["panelSubHidden"])
        self.assertTrue(back["panelKeyHidden"])
        self.assertFalse(back["masterHidden"])
        self.assertTrue(back["masterShown"])
        self.assertNotIn("is-provider-detail", back["panelSubClass"])
        self.assertNotIn("is-provider-detail", back["panelKeyClass"])
        self.assertNotIn("is-websearch-detail", back["panelKeyClass"])
        self.assertEqual(back["footerMode"], "master")
        self.assertEqual(back["apiProvider"], "anthropic")

    def test_toggle_row_compact_horizontal_geometry_and_screenshot(self) -> None:
        r = self.results["toggle_row_geometry"]["first"]
        legacy = r["legacyApiKeyDelete"]
        self.assertTrue(legacy["hidden"], "legacy API key delete checkbox row must stay hidden in 2-step detail")
        self.assertEqual(legacy["display"], "none")
        for label, key in (("websearch", "websearch"), ("tavily", "tavily"), ("websearch_scrolled", "websearchScrolled")):
            info = r[key]
            with self.subTest(target=label):
                self.assertEqual(info["display"], "flex")
                self.assertEqual(info["flexDirection"], "row")
                self.assertEqual(info["alignItems"], "center")
                self.assertGreater(info["input"]["left"], info["text"]["left"])
                self.assertGreaterEqual(info["text"]["top"], info["row"]["top"] - 2)
                self.assertLessEqual(info["text"]["bottom"], info["row"]["bottom"] + 2)
                self.assertLessEqual(info["row"]["height"], 96)
                self.assertEqual(info["brDisplay"], "none")
                self.assertEqual(info["inputMarginTop"], "0px")
                # Pure-CSS pill toggle switch, never the legacy 16px box.
                self.assertEqual(info["inputWidth"], "38px")
                self.assertEqual(info["inputHeight"], "22px")
                self.assertEqual(info["inputRadius"], "999px")
                self.assertEqual(info["inputAppearance"], "none")
                self.assertEqual(info["thumbWidth"], "16px")
                self.assertEqual(info["thumbHeight"], "16px")
                row = info["row"]
                inp = info["input"]
                self.assertGreaterEqual(inp["top"], row["top"])
                self.assertLessEqual(inp["bottom"], row["bottom"])
                input_mid = (inp["top"] + inp["bottom"]) / 2
                row_mid = (row["top"] + row["bottom"]) / 2
                self.assertLessEqual(abs(input_mid - row_mid), 4)
        shot = Path("/tmp/toggle-row-after.png")
        self.assertTrue(shot.is_file(), "headless Chrome screenshot missing at /tmp/toggle-row-after.png")
        self.assertGreater(shot.stat().st_size, 4096)

    def test_toggle_rows_stay_horizontal_at_every_width(self) -> None:
        for width in (1280, 600, 360):
            r = self.results[f"toggle_grid_{width}"]["first"]
            with self.subTest(width=width):
                self.assertEqual(r["viewport"]["width"], width)
                self.assertTrue(r["keyDeleteHidden"], "legacy API key delete checkbox row must stay hidden")
                self.assertEqual(r["keyDeleteDisplay"], "none")
                rows = [("ops", r["opsCheckbox"]), ("watchdog", r["watchdog"])]
                rows += [(f"skill-{i}", info) for i, info in enumerate(r["skills"])]
                self.assertEqual(r["skillCount"], 17, "the built-in skills list must render 17 toggle rows")
                for label, info in rows:
                    with self.subTest(width=width, row=label):
                        self.assertEqual(info["display"], "flex")
                        self.assertEqual(info["flexDirection"], "row")
                        self.assertEqual(info["alignItems"], "center")
                        self.assertGreater(info["input"]["left"], info["text"]["left"])
                        self.assertLessEqual(info["row"]["height"], 96)
                        self.assertEqual(info["inputWidth"], "38px")
                        self.assertEqual(info["inputHeight"], "22px")
                        self.assertEqual(info["inputRadius"], "999px")
                # The pill track paints with the single brand teal when checked.
                checked = [info for info in r["skills"] if info["checked"]]
                self.assertTrue(checked, "expected some checked skill rows")
                for info in checked:
                    self.assertEqual(info["background"], r["tealRgb"])
                unchecked = [info for info in r["skills"] if not info["checked"]]
                self.assertTrue(unchecked, "expected some unchecked skill rows")
                for info in unchecked:
                    self.assertNotEqual(info["background"], r["tealRgb"])
                # Inline value rows keep a real 36px field, never a 16px circle.
                self.assertIn("hubbot-inline-field-row", r["stallClasses"])
                self.assertIn("hubbot-inline-field-row", r["tzClasses"])
                self.assertGreaterEqual(r["stall"]["input"]["width"], 80)
                self.assertGreaterEqual(r["stall"]["input"]["height"], 30)
                self.assertGreaterEqual(r["tz"]["input"]["width"], 140)
                self.assertGreaterEqual(r["tz"]["input"]["height"], 30)
                self.assertEqual(r["stall"]["inputRadius"], "8px")
                self.assertEqual(r["tz"]["inputRadius"], "8px")
                self.assertEqual(r["stall"]["fontVariant"], "tabular-nums")
                if width <= 520:
                    # Only the value rows stack; checkbox rows stay horizontal.
                    self.assertEqual(r["stall"]["flexDirection"], "column")
                    self.assertEqual(r["tz"]["flexDirection"], "column")
                    self.assertGreaterEqual(r["stall"]["input"]["width"], 200)
                else:
                    self.assertEqual(r["stall"]["flexDirection"], "row")
                    self.assertEqual(r["tz"]["flexDirection"], "row")
                    self.assertEqual(r["stall"]["textAlign"], "right")
                # Routine weekday chips stay a horizontal inline pill (a flex
                # item blockifies inline-flex to flex, so accept both).
                self.assertIn(r["day"]["display"], ("inline-flex", "flex"))
                self.assertEqual(r["day"]["flexDirection"], "row")
                self.assertEqual(r["day"]["alignItems"], "center")

    def test_decision_row_drills_into_isolated_detail(self) -> None:
        r = self.results["decision_detail"]["first"]
        self.assertEqual(r["rowKind"], "decision")
        self.assertEqual(r["rowMode"], "decision")
        self.assertEqual(r["detail"], {"kind": "decision", "providerId": "decision", "panel": "hubbotPanelKey"})
        self.assertEqual(r["footerMode"], "detail-decision")
        self.assertEqual(r["footer"], {"test": False, "reset": False, "save": True, "close": True})
        self.assertTrue(r["isDecisionDetail"])
        self.assertTrue(r["decisionShown"])
        # The detail head already carries the title, so the duplicate inner head hides.
        self.assertFalse(r["decisionHeadShown"])
        # The main LLM API form never leaks into the decision detail.
        self.assertFalse(r["apiGridShown"])
        self.assertFalse(r["webSearchShown"])
        self.assertEqual(r["saveIntent"], "preserve")
        self.assertEqual(r["apiProvider"], r["before"]["provider"])
        self.assertEqual(r["apiBase"], r["before"]["base"])
        self.assertEqual(r["apiModel"], r["before"]["model"])
        for key in ("provider", "base_url", "model", "auth_type", "api_key", "oauth_token"):
            self.assertNotIn(key, r["payloadKeys"], f"decision detail leaked main provider key {key}")
        self.assertEqual(r["headTitle"], "\ube60\ub978 \ud310\ub2e8(\ub514\uc2dc\uc804) \ubaa8\ub378")
        self.assertEqual(r["headPill"], "\ub044\uae30")

    def test_models_tab_renders_three_cards_and_guards_frontier_payload(self) -> None:
        r = self.results["models_tab"]["first"]
        # Hydration guard: an early save cannot wipe stored frontier settings.
        self.assertEqual(r["preHydration"], {})
        base = r["base"]
        self.assertEqual(base["footerMode"], "models")
        self.assertEqual(base["footer"], {"test": False, "reset": False, "save": True, "close": True})
        self.assertTrue(base["panelShown"])

        fast = base["fast"]
        self.assertTrue(fast["shown"])
        self.assertEqual(fast["title"], "\ub2e8\uc21c\u00b7\uc77c\ubc18 \uc791\uc5c5\uc6a9 \ubaa8\ub378 (\uae30\ubcf8 \ubaa8\ub378)")
        self.assertEqual(fast["name"], "claude-sonnet-4-5")
        self.assertIn("anthropic", fast["meta"])
        self.assertEqual(fast["pill"], "\uc5f0\uacb0\ub428")
        self.assertIn("is-ok", fast["pillClass"])
        self.assertEqual(fast["jump"], "\uc81c\uacf5\uc790 \uad00\ub9ac")
        self.assertEqual(fast["jumpProvider"], "anthropic")
        self.assertTrue(fast["iconSvg"])
        self.assertTrue(fast["reasoningInside"], "reasoning effort must sit inside the fast-model card")
        self.assertEqual(fast["effortButtons"], ["\uc790\ub3d9", "\ub044\uae30", "\ub0ae\uc74c", "\ubcf4\ud1b5", "\ub192\uc74c"])
        self.assertEqual(fast["primarySelected"], "anthropic")
        self.assertEqual(fast["primaryModel"], "claude-sonnet-4-5")
        self.assertIn("none", fast["primaryOptions"])
        self.assertIn("anthropic", fast["primaryOptions"])
        self.assertNotIn("openai", fast["primaryOptions"], "disconnected providers must not be listed")
        self.assertNotIn("websearch", fast["primaryOptions"])
        self.assertNotIn("decision", fast["primaryOptions"])
        self.assertNotIn("base_url", base["modelsPayload"], "models intent must never emit base_url")
        self.assertEqual(base["modelsPayload"]["provider"], "anthropic")
        self.assertEqual(base["modelsPayload"]["model"], "claude-sonnet-4-5")

        frontier = base["frontier"]
        self.assertTrue(frontier["shown"])
        self.assertEqual(frontier["title"], "\uc5b4\ub824\uc6b4 \uc791\uc5c5\uc6a9 \ubaa8\ub378 (\uc2ec\ud654 \ubaa8\ub378 \u00b7 \uc790\ub3d9 \uc2b9\uaca9)")
        self.assertEqual(frontier["state"], "\uc0ac\uc6a9 \uc548 \ud568")
        self.assertIn("5\ubd84\uac04", frontier["intro"])
        self.assertEqual(frontier["options"], ["none", "anthropic"])
        self.assertEqual(base["fallbackChips"], ["none", "anthropic"])
        self.assertEqual(base["fallbackPressed"], ["none"])
        self.assertEqual(frontier["selected"], "none")
        self.assertTrue(frontier["fieldsHidden"])
        # Provider "none" is not reasoning-capable, so the unified Fast/Frontier
        # resolver keeps Frontier on the Auto-only chip.
        self.assertEqual(frontier["effortCount"], 1)
        self.assertEqual(frontier["effortLabels"], ["\uc790\ub3d9"])
        self.assertEqual(frontier["effortChecked"], ["auto"])
        self.assertTrue(frontier["modelSelect"]["exists"], "model picker select missing from frontier card")
        self.assertEqual(frontier["modelSelect"]["provider"], "")
        self.assertIn("__custom__", frontier["modelSelect"]["options"])
        self.assertIn("\uc81c\uacf5\uc790", frontier["credentialNote"])
        self.assertTrue(frontier["legacyBadgeHidden"])
        self.assertTrue(base["fallbackInsideModels"])
        self.assertTrue(base["fallbackShown"])

        inline = r["primaryInline"]
        self.assertEqual(inline["selected"], "openai")
        self.assertEqual(inline["model"], "gpt-5.1-custom")
        self.assertIn("openai", inline["meta"])
        self.assertIn("\uc81c\uacf5\uc790", inline["hint"])
        self.assertEqual(inline["footerMode"], "models")
        self.assertEqual(inline["payload"]["provider"], "openai")
        self.assertEqual(inline["payload"]["model"], "gpt-5.1-custom")
        self.assertNotIn("base_url", inline["payload"])
        self.assertTrue(inline["modelSelect"]["exists"], "primary model picker select missing")
        self.assertEqual(inline["modelSelect"]["provider"], "openai")
        self.assertEqual(inline["modelSelect"]["value"], "gpt-5.1-custom")
        self.assertIn("__custom__", inline["modelSelect"]["options"])
        self.assertTrue(inline["modelSelect"]["customHidden"])
        self.assertEqual(
            inline["effortButtons"],
            ["auto", "off", "minimal", "low", "medium", "high", "xhigh"],
            "Fast reasoning chips must resolve dynamically for gpt-5.1-custom",
        )
        # Single-control picker: dropdown and manual input are mutually exclusive.
        self.assertEqual(r["pickerBefore"], {
            "selectShown": True,
            "customShown": False,
            "manualBtnShown": True,
            "listBtnShown": False,
            "input": "gpt-5.1-custom",
            "selected": "gpt-5.1-custom",
        })
        self.assertEqual(r["pickerManual"], {
            "selectShown": False,
            "customShown": True,
            "manualBtnShown": False,
            "listBtnShown": True,
            "input": "gpt-5.1-custom",
            "selected": "__custom__",
        })
        self.assertEqual(r["pickerBack"], r["pickerBefore"])
        self.assertEqual(r["afterSavedOpenAI"]["options"], ["none", "openai", "anthropic"])
        self.assertEqual(r["afterSavedOpenAI"]["model"], "gpt-5.1-custom")
        self.assertEqual(r["afterSavedOpenAI"]["modelSelectProvider"], "openai")
        self.assertEqual(r["afterSavedOpenAI"]["modelSelectValue"], "gpt-5.1-custom")
        self.assertEqual(
            r["afterSavedOpenAI"]["frontierChips"],
            inline["effortButtons"],
            "Frontier reasoning chips must match Fast chips for the same provider/model",
        )
        self.assertIn("\uc81c\uacf5\uc790", r["afterSavedOpenAI"]["hint"])

        # Fixed cloud provider: model defaults in; credentials/base URL stay in vault.
        self.assertFalse(r["afterFixed"]["fieldsHidden"])
        self.assertEqual(r["afterFixed"]["model"], "claude-opus-4-1")
        self.assertEqual(r["afterFixed"]["state"], "\ud65c\uc131")
        self.assertEqual(r["afterFixed"]["modelSelect"]["provider"], "anthropic")
        self.assertEqual(r["afterFixed"]["modelSelect"]["value"], "claude-opus-4-1")
        self.assertEqual(r["afterFixed"]["effort"], "auto")
        self.assertEqual(
            r["afterFixed"]["frontierChips"],
            ["auto", "off", "low", "high"],
            "reasoning-capable provider must expose the multi-level Frontier chips",
        )
        self.assertIn("\uc81c\uacf5\uc790", r["afterFixed"]["credentialNote"])
        self.assertTrue(r["afterFixed"]["legacyBadgeHidden"])

        # Custom endpoint: model picker exists, but base/key are never echoed.
        self.assertFalse(r["afterCustom"]["fieldsHidden"])
        self.assertEqual(r["afterCustom"]["model"], "")
        self.assertFalse(r["afterCustom"]["payloadHasBaseUrl"])
        self.assertFalse(r["afterCustom"]["payloadHasApiKey"])
        self.assertEqual(r["afterCustom"]["credentialMode"], "inherit")
        self.assertEqual(r["afterCustom"]["modelSelect"]["provider"], "openai-compat")
        self.assertFalse(r["afterCustom"]["modelSelect"]["customWrap"], "empty custom model should reveal manual input")

        self.assertEqual(r["customChips"], ["auto"], "openai-compat is auto-only")
        self.assertEqual(r["customEffort"], "auto")
        payload = r["customPayload"]
        self.assertEqual(payload["frontier_provider"], "openai-compat")
        self.assertEqual(payload["frontier_model"], "gpt-4o-mini")
        self.assertEqual(payload["frontier_reasoning_effort"], "auto")
        self.assertEqual(payload["frontier_credential_mode"], "inherit")
        self.assertNotIn("frontier_base_url", payload)
        self.assertNotIn("frontier_api_key", payload)

        stored = r["storedRender"]
        self.assertEqual(stored["selected"], "anthropic")
        self.assertEqual(stored["model"], "claude-opus-4-1")
        # claude-opus-4 does not expose medium in the shared reasoning map, so
        # the unified resolver snaps the unsupported stored value to its high fallback.
        self.assertEqual(stored["effort"], "high")
        self.assertFalse(stored["payloadHasBaseUrl"])
        self.assertFalse(stored["payloadHasApiKey"])
        self.assertEqual(stored["payloadModel"], "claude-opus-4-1")
        self.assertEqual(stored["payloadEffort"], "high")
        switched = r["switchedPayload"]
        self.assertEqual(switched["frontier_provider"], "openai")
        self.assertEqual(switched["frontier_model"], "gpt-5.1")
        self.assertEqual(switched["frontier_credential_mode"], "inherit")
        self.assertNotIn("frontier_base_url", switched)
        self.assertNotIn("frontier_api_key", switched)
        self.assertEqual(r["blankStored"]["model"], "claude-opus-4-1")
        self.assertFalse(r["blankStored"]["payloadHasBaseUrl"], "model settings must never emit legacy base_url")

        legacy = r["legacyPreserved"]
        self.assertIn("google", legacy["primaryOptions"])
        self.assertEqual(legacy["primarySelected"], "google")
        self.assertEqual(legacy["primaryPayloadProvider"], "google")
        self.assertIn("google", legacy["frontierOptions"])
        self.assertEqual(legacy["frontierSelected"], "google")
        self.assertEqual(legacy["frontierPayloadProvider"], "google")
        self.assertIn("custom", legacy["fallbackChips"])
        self.assertEqual(legacy["fallbackPressed"], ["custom"])
        self.assertEqual(legacy["fallbackPayload"]["fallback_provider"], "custom")
        self.assertEqual(legacy["fallbackPayload"]["fallback_model"], "legacy-fallback")
        self.assertNotIn("fallback_base_url", legacy["fallbackPayload"])
        self.assertNotIn("fallback_api_key", legacy["fallbackPayload"])
        self.assertIn("\uc81c\uacf5\uc790", legacy["fallbackCredentialNote"])
        self.assertTrue(legacy["fallbackLegacyBadgeHidden"])

        self.assertEqual(r["chipsBefore"], ["none", "openai", "anthropic"])
        self.assertEqual(r["chipOpenAI"]["model"], "gpt-4o-saved")
        self.assertEqual(r["chipOpenAI"]["pressed"], ["openai"])
        self.assertEqual(r["chipOpenAI"]["modelSelectProvider"], "openai")
        self.assertEqual(r["chipBack"]["model"], "claude-sonnet-4-5")
        self.assertEqual(r["chipBack"]["pressed"], ["anthropic"])
        self.assertEqual(r["chipBack"]["modelSelectProvider"], "anthropic")
        self.assertEqual(r["chipBack"]["payload"]["fallback_provider"], "anthropic")
        self.assertEqual(r["chipBack"]["payload"]["fallback_model"], "claude-sonnet-4-5")
        self.assertNotIn("fallback_base_url", r["chipBack"]["payload"])

    def test_duplicate_inner_card_heads_hidden_in_detail_views(self) -> None:
        r = self.results["detail_heads"]["first"]
        self.assertTrue(r["subDetail"]["dialogIsProviderDetail"])
        self.assertFalse(r["subDetail"]["innerCardHead"], "subscription detail must drop the inner card head")
        self.assertEqual(r["subDetail"]["detailId"], "chatgpt-sub")
        self.assertFalse(r["oauthDirect"]["oauthHead"], "oauth-direct detail must drop the duplicate oauth card head")
        self.assertEqual(r["oauthDirect"]["detailId"], "oauth-direct")
        self.assertTrue(r["ocxProxy"]["oauthHead"], "ocx-proxy preset keeps its gateway card head")
        self.assertEqual(r["ocxProxy"]["detailId"], "ocx-proxy")
        self.assertTrue(r["websearch"]["dialogIsWebsearchDetail"])
        self.assertFalse(r["websearch"]["sectionHead"], "web search detail must drop the duplicate section head")
        self.assertEqual(r["websearch"]["detailId"], "web-search")

    def test_rules_missions_routines_are_list_first(self) -> None:
        r = self.results["list_first_views"]["first"]
        for key, label in (("memDefault", "\uacf5\uc720 \uaddc\uce59"), ("missionDefault", "\ubbf8\uc158"), ("routineDefault", "\ub8e8\ud2f4" )):
            info = r[key]
            with self.subTest(tab=label):
                self.assertFalse(info["memList"] is False and key == "memDefault")
                self.assertFalse(info["memForm"])
                self.assertFalse(info["missionForm"])
                self.assertFalse(info["routineForm"])
        self.assertTrue(r["memDefault"]["memList"])
        self.assertTrue(r["missionDefault"]["missionList"])
        self.assertTrue(r["routineDefault"]["routineList"])
        self.assertTrue(r["seedBeforeList"], "Seed/Dream bars must precede the rule list and evolutions must follow it")

        self.assertTrue(r["memCreate"]["memForm"])
        self.assertFalse(r["memCreate"]["memList"])
        self.assertEqual(r["memCreate"]["title"], "\uc0c8 \uacf5\uc720 \uaddc\uce59")
        self.assertEqual(r["memCreate"]["btn"], "\uaddc\uce59 \ucd94\uac00")
        self.assertEqual(r["memCreate"]["scopeOptions"], ["global", "tasks", "bots"])
        self.assertTrue(r["memBack"]["memList"])
        self.assertFalse(r["memBack"]["memForm"])

        self.assertTrue(r["memEdit"]["memForm"])
        self.assertEqual(r["memEdit"]["title"], "\uacf5\uc720 \uaddc\uce59 \uc218\uc815")
        self.assertEqual(r["memEdit"]["formTitle"], "\ubc30\ud3ec \uc804 \uc2b9\uc778")
        self.assertEqual(r["memEdit"]["formRule"], "\ud504\ub85c\ub355\uc158 \ubc30\ud3ec \uc804 \uc2b9\uc778")
        self.assertEqual(r["memEdit"]["formScope"], "global")
        self.assertEqual(r["memEdit"]["btn"], "\uaddc\uce59 \uc800\uc7a5")

        self.assertTrue(r["missionCreate"]["missionForm"])
        self.assertFalse(r["missionCreate"]["missionList"])
        self.assertEqual(r["missionCreate"]["title"], "\uc0c8 \ubbf8\uc158 \uacc4\ud68d")
        self.assertTrue(r["missionBack"]["missionList"])

        self.assertTrue(r["routineCreate"]["routineForm"])
        self.assertFalse(r["routineCreate"]["routineList"])
        self.assertEqual(r["routineCreate"]["title"], "\uc0c8 \ub8e8\ud2f4")
        self.assertEqual(r["routineCreate"]["btn"], "\ub8e8\ud2f4 \ucd94\uac00")
        self.assertEqual(r["routineCreate"]["quietStart"], "")
        self.assertEqual(r["routineCreate"]["quietEnd"], "")
        self.assertTrue(r["routineBack"]["routineList"])

        self.assertTrue(r["routineEdit"]["routineForm"])
        self.assertEqual(r["routineEdit"]["title"], "\ub8e8\ud2f4 \uc218\uc815")
        self.assertEqual(r["routineEdit"]["formTitle"], "\ud574\ucee4\ud1a4 \uac10\uc2dc")
        self.assertEqual(r["routineEdit"]["formPrompt"], "\uc9c4\ud589 \ud604\ud669 \ud655\uc778")
        self.assertEqual(r["routineEdit"]["formKind"], "daily")
        self.assertEqual(r["routineEdit"]["formTime"], "09:00")
        self.assertEqual(r["routineEdit"]["quietStart"], "")
        self.assertEqual(r["routineEdit"]["quietEnd"], "")
        self.assertEqual(r["routineEdit"]["btn"], "\ub8e8\ud2f4 \uc800\uc7a5")

    def test_edit_paths_patch_without_clobbering_active_or_enabled(self) -> None:
        r = self.results["edit_payloads"]["first"]
        # Unknown rule scopes survive an edit through a temporary option.
        self.assertIn("custom-scope", r["scopeOptions"])
        self.assertEqual(r["memCall"]["method"], "PATCH")
        self.assertEqual(r["memCall"]["path"], "/api/hubbot/memories/mem-9")
        self.assertEqual(r["memCall"]["body"], {"title": "\uc218\uc815\ub41c \uaddc\uce59", "rule": "\uc218\uc815\ub41c \ub0b4\uc6a9", "scope": "custom-scope"})
        self.assertNotIn("active", r["memCall"]["body"], "editing must not re-enable a paused rule")
        self.assertFalse(r["afterMemSave"]["formShown"])
        self.assertTrue(r["afterMemSave"]["listShown"])
        self.assertEqual(r["afterMemSave"]["editingId"], "")
        self.assertEqual(r["afterMemSave"]["titleValue"], "")

        self.assertEqual(r["quietOnOpen"], {"start": "", "end": ""})
        self.assertEqual(r["routineCall"]["method"], "PATCH")
        self.assertEqual(r["routineCall"]["path"], "/api/hubbot/routines/rt-9")
        body = r["routineCall"]["body"]
        for key in ("title", "prompt", "schedule_kind", "interval_minutes", "time_of_day", "days_of_week", "quiet_hours_start", "quiet_hours_end", "allow_bot_outreach", "timezone"):
            self.assertIn(key, body)
        self.assertNotIn("enabled", body, "editing must not resume a paused routine")
        self.assertEqual(body["timezone"], "America/New_York")
        self.assertFalse(r["afterRoutineSave"]["formShown"])
        self.assertTrue(r["afterRoutineSave"]["listShown"])
        self.assertEqual(r["afterRoutineSave"]["editingId"], "")
        self.assertEqual(r["afterRoutineSave"]["quietStart"], "")
        self.assertEqual(r["afterRoutineSave"]["quietEnd"], "")

    def test_websearch_delete_checkbox_resets_on_back(self) -> None:
        r = self.results["websearch_delete_reset_on_back"]["first"]
        self.assertTrue(r["checkedBefore"])
        self.assertTrue(r["payloadBeforeBack"].get("clear_tavily_api_key"))
        self.assertFalse(r["checkedAfter"], "Back must reset the Tavily delete checkbox")
        self.assertNotIn("clear_tavily_api_key", r["payloadAfterBack"])
        self.assertIsNone(r["detail"])

    def test_oauth_detail_resync_edit_switch_ops_discards_draft(self) -> None:
        r = self.results["oauth_resync_edit_switch_ops"]["first"]
        self.assertEqual(r["beforeResync"], {
            "base": "https://draft.one.test/v1",
            "model": "draft-one-model",
            "token": "draft-token-one",
            "saveIntent": "oauth",
        })
        self.assertEqual(r["afterResync"]["detailKind"], "oauth")
        self.assertEqual(r["afterResync"]["detailProvider"], "oauth-direct")
        self.assertTrue(r["afterResync"]["snapshotNull"])
        self.assertEqual(r["afterResync"]["base"], "https://oauth.resynced.test/v1")
        self.assertEqual(r["afterResync"]["model"], "oauth-resynced-model")
        self.assertEqual(r["afterResync"]["token"], "")
        self.assertEqual(r["beforeTab"], {"saveIntent": "oauth", "base": "https://draft.two.test/v1"})
        self.assertIsNone(r["detailAfter"])
        self.assertEqual(r["activeTab"], "hubbotTabOps")
        self.assertEqual(r["footerMode"], "ops")
        self.assertEqual(r["base"], "https://oauth.resynced.test/v1")
        self.assertEqual(r["model"], "oauth-resynced-model")
        self.assertEqual(r["token"], "")
        self.assertEqual(r["saveIntent"], "preserve")
        for key in ("provider", "base_url", "model", "auth_type", "oauth_token", "oauth_base_url", "oauth_model", "api_key"):
            self.assertNotIn(key, r["payload"], f"hidden OAuth draft leaked {key} on ops tab")

    def test_auth_card_and_banner_only_for_matching_provider(self) -> None:
        r = self.results["auth_card_matches_viewed_provider"]["first"]
        self.assertEqual(r["inMaster"], {"authShown": False, "masterShown": True})
        detail = r["chatgptDetail"]
        self.assertTrue(detail["authShown"])
        self.assertIn("chatgpt-sub", detail["authTitle"])
        self.assertTrue(detail["banner"]["shown"])
        self.assertIn("인증", detail["banner"]["text"])
        self.assertEqual(r["afterLeave"], {"authShown": False, "masterShown": True})
        self.assertTrue(r["afterReenter"]["authShown"])
        self.assertTrue(r["afterReenter"]["banner"]["shown"])
        mismatch = r["mismatchDetail"]
        self.assertFalse(mismatch["authShown"], "auth card must hide for non-matching provider")
        self.assertFalse(mismatch["banner"]["shown"], "top banner must hide stale auth status for other provider")
        self.assertEqual(mismatch["banner"]["text"], "")


# ---------------------------------------------------------------------------
# Backend credential isolation (hubbot_auth.ts)
# ---------------------------------------------------------------------------

_BACKEND_SCRIPT = r"""
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { saveHubBotConfig, loadHubBotConfig, testHubBotConnection } from __AUTH_IMPORT__;

const dirs: string[] = [];
function makeHost() {
  const dir = mkdtempSync(join(tmpdir(), "hubbot-cred-"));
  dirs.push(dir);
  const settings = new Map<string, string>();
  return {
    getSetting: (k: string) => (settings.has(k) ? settings.get(k)! : null),
    setSetting: (k: string, v: string) => { settings.set(k, String(v)); },
    deleteSetting: (k: string) => { settings.delete(k); },
    credentialsPath: join(dir, "hubbot_credentials.json"),
  };
}

const CANARY_API_KEY = "sk-leak-canary-api-key-2222";
const CANARY_OAUTH = "oauth-leak-canary-token-3333";

const seen: Array<{ path: string; model: string; headers: Record<string, string> }> = [];
const server = Bun.serve({
  port: 0,
  hostname: "127.0.0.1",
  async fetch(req) {
    const body = await req.json().catch(() => ({})) as Record<string, unknown>;
    const headers: Record<string, string> = {};
    for (const [k, v] of req.headers.entries()) headers[k.toLowerCase()] = v;
    seen.push({ path: new URL(req.url).pathname, model: String(body && body.model || ""), headers });
    return new Response(
      JSON.stringify({ choices: [{ message: { role: "assistant", content: "OK" } }] }),
      { status: 200, headers: { "content-type": "application/json" } },
    );
  },
});
const baseUrl = `http://127.0.0.1:${server.port}`;

const results: Record<string, unknown> = {};
try {
  // 1. saveHubBotConfig: provider switch drops previous api_key and custom base_url.
  {
    const host = makeHost();
    saveHubBotConfig(host, {
      provider: "openai",
      auth_type: "api_key",
      base_url: "https://proxy.example.test/v1",
      model: "custom-gpt",
      api_key: CANARY_API_KEY,
    });
    const afterA = loadHubBotConfig(host);
    saveHubBotConfig(host, { provider: "anthropic", auth_type: "api_key" });
    const afterB = loadHubBotConfig(host);
    results.saveProviderSwitch = {
      providerA: { provider: afterA.provider, base_url: afterA.base_url, model: afterA.model, api_key: afterA.api_key },
      providerB: { provider: afterB.provider, base_url: afterB.base_url, model: afterB.model, api_key: afterB.api_key, auth_type: afterB.auth_type },
    };
  }

  // 2a. testHubBotConnection after saving Provider A (openai) with api_key.
  {
    const host = makeHost();
    saveHubBotConfig(host, {
      provider: "openai",
      auth_type: "api_key",
      base_url: "https://api.openai.com/v1",
      api_key: CANARY_API_KEY,
    });
    seen.length = 0;
    const probe = await testHubBotConnection(host, { overrideConfig: { provider: "ollama", base_url: baseUrl } });
    results.probeAfterApiKey = { probe, requests: seen.slice() };
  }

  // 2b. testHubBotConnection after saving Provider A with oauth_token (oauth-bearer).
  {
    const host = makeHost();
    saveHubBotConfig(host, {
      provider: "oauth-bearer",
      auth_type: "subscription",
      base_url: "https://api.openai.com/v1",
      oauth_token: CANARY_OAUTH,
      oauth_refresh_token: "oauth-refresh-canary-4444",
    });
    const stored = loadHubBotConfig(host);
    seen.length = 0;
    const probe = await testHubBotConnection(host, { overrideConfig: { provider: "ollama", base_url: baseUrl } });
    results.probeAfterOauth = { storedOauthToken: stored.oauth_token, probe, requests: seen.slice() };
  }

  // 2d. Provider switch keeps Provider B's own oauth_refresh_token while blocking Provider A's.
  {
    const host = makeHost();
    saveHubBotConfig(host, {
      provider: "claude-sub",
      auth_type: "subscription",
      oauth_refresh_token: "refresh-token-provider-b",
    });
    saveHubBotConfig(host, {
      provider: "oauth-bearer",
      auth_type: "subscription",
      base_url: "https://api.openai.com/v1",
      oauth_token: "oauth-token-provider-a",
      oauth_refresh_token: "refresh-token-provider-a",
    });
    const afterA = loadHubBotConfig(host);
    saveHubBotConfig(host, { provider: "claude-sub", auth_type: "subscription" });
    const afterB = loadHubBotConfig(host);
    results.saveRefreshTokenScope = {
      providerA: { provider: afterA.provider, oauth_refresh_token: afterA.oauth_refresh_token },
      providerB: { provider: afterB.provider, oauth_token: afterB.oauth_token, oauth_refresh_token: afterB.oauth_refresh_token },
    };
  }

  // 2c. Direct probe of a saved ollama provider still reaches the local mock.
  {
    const host = makeHost();
    saveHubBotConfig(host, { provider: "ollama", auth_type: "api_key", base_url: baseUrl });
    seen.length = 0;
    const probe = await testHubBotConnection(host, {});
    results.directOllamaProbe = { probe, requests: seen.slice() };
  }

  // 2e. Issue #455: switching zai (glm-5.3, api.z.ai) -> chatgpt-sub with
  // omitted model and explicit stale base_url resets model to gpt-5-codex and
  // clears base_url.
  {
    const host = makeHost();
    saveHubBotConfig(host, {
      provider: "zai",
      auth_type: "api_key",
      base_url: "https://api.z.ai/api/coding/paas/v4",
      model: "glm-5.3",
      api_key: "zai-key-canary-5555",
    });
    const afterZai = loadHubBotConfig(host);
    saveHubBotConfig(host, {
      provider: "chatgpt-sub",
      auth_type: "subscription",
      base_url: "https://api.z.ai/api/coding/paas/v4",
    });
    const afterChatgptSub = loadHubBotConfig(host);
    results.switchZaiToChatgptSub = {
      before: { provider: afterZai.provider, model: afterZai.model, base_url: afterZai.base_url },
      after: { provider: afterChatgptSub.provider, model: afterChatgptSub.model, base_url: afterChatgptSub.base_url, api_key: afterChatgptSub.api_key },
    };
  }
} finally {
  server.stop(true);
  for (const dir of dirs) {
    try { rmSync(dir, { recursive: true, force: true }); } catch {}
  }
}
console.log(JSON.stringify(results));
"""


class HubBotAuthCredentialIsolationTests(unittest.TestCase):
    results: dict

    @classmethod
    def setUpClass(cls) -> None:
        bun = shutil.which("bun")
        if bun is None:
            raise AssertionError("bun is required for hubbot_auth.ts credential isolation tests")
        script = _BACKEND_SCRIPT.replace("__AUTH_IMPORT__", json.dumps(str(AUTH_TS)))
        with tempfile.TemporaryDirectory(prefix="hubbot_cred_iso_") as tmp:
            script_path = Path(tmp) / "cred_iso.ts"
            script_path.write_text(script, encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith("HUBBOT_")}
            env["CLAUDE_PEERS_DB"] = str(Path(tmp) / "peers.db")
            proc = subprocess.run(
                [bun, str(script_path)],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        if proc.returncode != 0:
            raise AssertionError(
                f"hubbot_auth.ts credential isolation script failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
        cls.results = json.loads(lines[-1])

    def test_provider_switch_drops_previous_api_key_and_custom_base_url(self) -> None:
        r = self.results["saveProviderSwitch"]
        self.assertEqual(r["providerA"]["provider"], "openai")
        self.assertEqual(r["providerA"]["base_url"], "https://proxy.example.test/v1")
        self.assertEqual(r["providerA"]["model"], "custom-gpt")
        self.assertEqual(r["providerA"]["api_key"], "sk-leak-canary-api-key-2222")
        self.assertEqual(r["providerB"]["provider"], "anthropic")
        self.assertEqual(r["providerB"]["api_key"], "", "previous provider api_key leaked into Provider B")
        self.assertEqual(r["providerB"]["base_url"], "https://api.anthropic.com", "base_url did not reset to Provider B default")
        self.assertEqual(r["providerB"]["auth_type"], "api_key")

    def _assert_probe_isolated(self, payload: dict, secrets: tuple[str, ...], label: str) -> None:
        requests = payload["requests"]
        self.assertGreaterEqual(len(requests), 1, f"{label}: mock server received no request")
        for req in requests:
            with self.subTest(case=label, path=req["path"]):
                self.assertEqual(req["model"], "llama3.1")
                self.assertTrue(req["path"].endswith("/chat/completions"), f"unexpected path {req['path']}")
                headers = req["headers"]
                self.assertNotIn("x-api-key", headers, f"{label}: x-api-key sent to {req['path']}")
                auth = headers.get("authorization")
                self.assertIsNone(auth, f"{label}: Authorization header sent to ollama probe: {auth!r}")
                for secret in secrets:
                    self.assertNotIn(secret, json.dumps(headers), f"{label}: secret leaked into request headers")
                self.assertNotIn("cleared", headers.get("content-type", ""))
        probe = payload["probe"]
        self.assertTrue(probe["ok"], f"{label}: probe failed: {probe}")
        self.assertEqual(probe["provider"], "ollama")
        self.assertEqual(probe["mode"], "autonomous")
        self.assertEqual(probe["model"], "llama3.1")

    def test_probe_preserves_model_and_does_not_leak_saved_api_key(self) -> None:
        payload = self.results["probeAfterApiKey"]
        self._assert_probe_isolated(payload, ("sk-leak-canary-api-key-2222",), "probe_after_api_key")

    def test_probe_does_not_leak_saved_oauth_token(self) -> None:
        payload = self.results["probeAfterOauth"]
        self.assertEqual(payload["storedOauthToken"], "oauth-leak-canary-token-3333")
        self._assert_probe_isolated(payload, ("oauth-leak-canary-token-3333", "oauth-refresh-canary-4444"), "probe_after_oauth")

    def test_provider_switch_preserves_provider_b_refresh_token_and_blocks_a(self) -> None:
        r = self.results["saveRefreshTokenScope"]
        self.assertEqual(r["providerA"]["provider"], "oauth-bearer")
        self.assertEqual(r["providerA"]["oauth_refresh_token"], "refresh-token-provider-a")
        self.assertEqual(r["providerB"]["provider"], "claude-sub")
        self.assertEqual(
            r["providerB"]["oauth_refresh_token"],
            "refresh-token-provider-b",
            "Provider B existing oauth_refresh_token was not preserved on switch",
        )
        self.assertNotEqual(r["providerB"]["oauth_refresh_token"], "refresh-token-provider-a")
        self.assertEqual(r["providerB"]["oauth_token"], "", "Provider A oauth_token leaked on provider switch")

    def test_direct_ollama_probe_reaches_mock_without_credentials(self) -> None:
        payload = self.results["directOllamaProbe"]
        self._assert_probe_isolated(payload, ("sk-leak-canary-api-key-2222", "oauth-leak-canary-token-3333"), "direct_ollama_probe")

    def test_switch_zai_to_chatgpt_sub_resets_model_and_clears_base_url(self) -> None:
        r = self.results["switchZaiToChatgptSub"]
        self.assertEqual(r["before"]["provider"], "zai")
        self.assertEqual(r["before"]["model"], "glm-5.3")
        self.assertEqual(r["before"]["base_url"], "https://api.z.ai/api/coding/paas/v4")
        self.assertEqual(r["after"]["provider"], "chatgpt-sub")
        self.assertEqual(r["after"]["model"], "gpt-5-codex")
        self.assertEqual(r["after"]["base_url"], "")
        self.assertEqual(r["after"]["api_key"], "")


_CHATGPT_SUB_MODELS_SCRIPT = r"""
import { listHubBotProviderModels } from __AUTH_IMPORT__;

function makeHost() {
  const settings = new Map<string, string>();
  return {
    getSetting(key: string) { return settings.get(key) ?? null; },
    setSetting(key: string, value: string) { settings.set(key, value); },
    deleteSetting(key: string) { settings.delete(key); },
  };
}

const host = makeHost();
const result = await listHubBotProviderModels(host, "chatgpt-sub");
console.log(JSON.stringify(result));
"""


class HubBotChatGptSubLocalModelsTests(unittest.TestCase):
    def _run_with_codex_home(self, codex_home: Path) -> dict:
        bun = shutil.which("bun")
        if bun is None:
            raise AssertionError("bun is required for chatgpt-sub local model cache tests")
        script = _CHATGPT_SUB_MODELS_SCRIPT.replace("__AUTH_IMPORT__", json.dumps(str(AUTH_TS)))
        with tempfile.TemporaryDirectory(prefix="hubbot_codex_models_script_") as tmp:
            script_path = Path(tmp) / "codex_models.ts"
            script_path.write_text(script, encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith("HUBBOT_")}
            env["CODEX_HOME"] = str(codex_home)
            proc = subprocess.run(
                [bun, str(script_path)],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        if proc.returncode != 0:
            raise AssertionError(
                f"chatgpt-sub local model cache script failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
        return json.loads(lines[-1])

    def test_reads_visible_native_models_from_codex_cache(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codex_home_valid_") as tmp:
            codex_home = Path(tmp)
            cache = {
                "models": [
                    {
                        "slug": "gpt-5.6-luna",
                        "display_name": "GPT-5.6-Luna",
                        "visibility": "list",
                        "supported_reasoning_levels": [
                            {"effort": "low", "description": "Fast"},
                            {"effort": "high", "description": "Deep"},
                        ],
                    },
                    {
                        "slug": "gpt-reserve",
                        "display_name": "GPT-Reserve",
                        "visibility": "hide",
                    },
                    {
                        "slug": "glm-zcode/glm-5.3",
                        "display_name": "GLM-5.3",
                        "visibility": "list",
                    },
                ]
            }
            (codex_home / "models_cache.json").write_text(json.dumps(cache), encoding="utf-8")
            res = self._run_with_codex_home(codex_home)

        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "chatgpt-sub")
        self.assertEqual(res["source"], "catalog")
        by_id = {m["id"]: m for m in res["models"]}
        self.assertIn("gpt-5-codex", by_id)
        self.assertIn("gpt-5.6-luna", by_id)
        self.assertEqual(by_id["gpt-5.6-luna"]["label"], "GPT-5.6-Luna")
        self.assertEqual(by_id["gpt-5.6-luna"]["reasoning_levels"], ["auto", "low", "high"])
        self.assertNotIn("gpt-reserve", by_id)
        self.assertNotIn("glm-zcode/glm-5.3", by_id)

    def test_missing_or_corrupt_codex_cache_falls_back_to_catalog(self) -> None:
        with tempfile.TemporaryDirectory(prefix="codex_home_missing_") as tmp:
            res_missing = self._run_with_codex_home(Path(tmp))
        self.assertTrue(res_missing["ok"])
        self.assertEqual(res_missing["provider"], "chatgpt-sub")
        self.assertEqual(res_missing["source"], "catalog")
        self.assertEqual([m["id"] for m in res_missing["models"]], ["gpt-5-codex"])

        with tempfile.TemporaryDirectory(prefix="codex_home_corrupt_") as tmp:
            codex_home = Path(tmp)
            (codex_home / "models_cache.json").write_text("{not valid json", encoding="utf-8")
            res_corrupt = self._run_with_codex_home(codex_home)
        self.assertTrue(res_corrupt["ok"])
        self.assertEqual(res_corrupt["provider"], "chatgpt-sub")
        self.assertEqual(res_corrupt["source"], "catalog")
        self.assertEqual([m["id"] for m in res_corrupt["models"]], ["gpt-5-codex"])


_SUBSCRIPTION_CATALOG_REFRESH_SCRIPT = r"""
import {
  HUBBOT_MODEL_CATALOG_CACHE_KEY,
  listHubBotProviderModels,
  refreshSubscriptionModelCatalogs,
  startHubBotModelCatalogRefresher,
} from __AUTH_IMPORT__;
import { rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

function makeHost() {
  const settings = new Map<string, string>();
  return {
    settings,
    getSetting(key: string) { return settings.get(key) ?? null; },
    setSetting(key: string, value: string) { settings.set(key, value); },
    deleteSetting(key: string) { settings.delete(key); },
  };
}

const codexHome = process.env.CODEX_HOME || "";
const cachePath = join(codexHome, "models_cache.json");
const host = makeHost();

// 1. Refresh persists chatgpt-sub from local Codex cache + curated catalogs for others
const firstSummary = refreshSubscriptionModelCatalogs(host);
const firstCacheRaw = host.getSetting(HUBBOT_MODEL_CATALOG_CACHE_KEY);
const firstCache = firstCacheRaw ? JSON.parse(firstCacheRaw) : null;

// 2. Remove cache file and verify refresh preserves previous chatgpt-sub entry
rmSync(cachePath, { force: true });
const missingSummary = refreshSubscriptionModelCatalogs(host);
const missingCache = JSON.parse(host.getSetting(HUBBOT_MODEL_CATALOG_CACHE_KEY) || "{}");
const afterMissingList = await listHubBotProviderModels(host, "chatgpt-sub");

// 3. Corrupt cache file and verify listHubBotProviderModels still falls back to persisted cache
writeFileSync(cachePath, "{corrupt json", "utf8");
const corruptSummary = refreshSubscriptionModelCatalogs(host);
const afterCorruptList = await listHubBotProviderModels(host, "chatgpt-sub");

// 4. Refresh=true writes updated local cache back to hub_settings
writeFileSync(cachePath, JSON.stringify({
  models: [
    { slug: "gpt-5.7-nova", display_name: "GPT-5.7-Nova", visibility: "list" },
  ],
}), "utf8");
const afterRefreshList = await listHubBotProviderModels(host, "chatgpt-sub", { refresh: true });
const refreshedCache = JSON.parse(host.getSetting(HUBBOT_MODEL_CATALOG_CACHE_KEY) || "{}");

// 5. Curated fallback models for claude-sub, grok-sub, gemini-sub
const claudeList = await listHubBotProviderModels(host, "claude-sub");
const grokList = await listHubBotProviderModels(host, "grok-sub");
const geminiList = await listHubBotProviderModels(host, "gemini-sub");

// 6. Refresher starts and stops cleanly without blocking exit
const refresher = startHubBotModelCatalogRefresher(host, { intervalMs: 120_000 });
refresher.stop();

console.log(JSON.stringify({
  firstSummary,
  firstCache,
  missingSummary,
  missingCache,
  afterMissingList,
  corruptSummary,
  afterCorruptList,
  afterRefreshList,
  refreshedCache,
  claudeList,
  grokList,
  geminiList,
}));
"""


class HubBotSubscriptionModelCatalogRefreshTests(unittest.TestCase):
    def test_refresh_persists_codex_cache_and_preserves_on_missing_or_corrupt(self) -> None:
        bun = shutil.which("bun")
        if bun is None:
            raise AssertionError("bun is required for subscription model catalog refresh tests")
        script = _SUBSCRIPTION_CATALOG_REFRESH_SCRIPT.replace("__AUTH_IMPORT__", json.dumps(str(AUTH_TS)))
        with tempfile.TemporaryDirectory(prefix="hubbot_catalog_refresh_") as tmp:
            codex_home = Path(tmp) / "codex_home"
            codex_home.mkdir()
            (codex_home / "models_cache.json").write_text(
                json.dumps({
                    "models": [
                        {
                            "slug": "gpt-5.6-luna",
                            "display_name": "GPT-5.6-Luna",
                            "visibility": "list",
                            "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}],
                        },
                    ]
                }),
                encoding="utf-8",
            )
            script_path = Path(tmp) / "catalog_refresh.ts"
            script_path.write_text(script, encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith("HUBBOT_")}
            env["CODEX_HOME"] = str(codex_home)
            proc = subprocess.run(
                [bun, str(script_path)],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        if proc.returncode != 0:
            raise AssertionError(
                f"catalog refresh script failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        payload = json.loads([line for line in proc.stdout.strip().splitlines() if line.strip()][-1])

        # 1. Initial refresh persisted chatgpt-sub from local Codex cache
        self.assertEqual(payload["firstSummary"]["chatgpt-sub"]["count"], 1)
        self.assertEqual(payload["firstCache"]["chatgpt-sub"]["source"], "cli_cache")
        self.assertEqual(payload["firstCache"]["chatgpt-sub"]["models"][0]["id"], "gpt-5.6-luna")
        self.assertEqual(payload["firstCache"]["claude-sub"]["source"], "catalog")
        self.assertEqual(payload["firstCache"]["gemini-sub"]["source"], "catalog")
        self.assertEqual(payload["firstCache"]["grok-sub"]["source"], "catalog")

        # 2. Missing cache file preserves previously persisted chatgpt-sub entry
        self.assertEqual(payload["missingSummary"]["chatgpt-sub"]["count"], 1)
        self.assertEqual(payload["missingCache"]["chatgpt-sub"]["source"], "cli_cache")
        self.assertEqual(payload["missingCache"]["chatgpt-sub"]["models"][0]["id"], "gpt-5.6-luna")
        self.assertIn("gpt-5.6-luna", [m["id"] for m in payload["afterMissingList"]["models"]])

        # 3. Corrupt cache file still falls back to persisted chatgpt-sub entry
        self.assertEqual(payload["corruptSummary"]["chatgpt-sub"]["count"], 1)
        self.assertIn("gpt-5.6-luna", [m["id"] for m in payload["afterCorruptList"]["models"]])

        # 4. opts.refresh: true writes new local cache back into hub_settings
        self.assertIn("gpt-5.7-nova", [m["id"] for m in payload["afterRefreshList"]["models"]])
        self.assertEqual(payload["refreshedCache"]["chatgpt-sub"]["models"][0]["id"], "gpt-5.7-nova")

        # 5. Curated fallback models for claude-sub, grok-sub, gemini-sub
        self.assertEqual(
            [m["id"] for m in payload["claudeList"]["models"]],
            ["claude-sonnet-4-5", "claude-opus-4-6", "claude-haiku-5-5"],
        )
        self.assertEqual([m["id"] for m in payload["grokList"]["models"]], ["grok-4"])
        self.assertEqual(
            [m["id"] for m in payload["geminiList"]["models"]],
            ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-3-flash", "gemini-3-pro"],
        )


if __name__ == "__main__":
    unittest.main()
