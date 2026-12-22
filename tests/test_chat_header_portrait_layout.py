"""Regression & real-markup headless browser geometry tests for portrait/narrow desktop chat header."""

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


def _extract_styles(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<style\b[^>]*>([\s\S]*?)</style>", html, re.IGNORECASE)]


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_messenger_dialog_html(html: str) -> str:
    m = re.search(
        r'<dialog\s+id="messengerDialog"[^>]*>[\s\S]*?</dialog>',
        html,
        re.IGNORECASE,
    )
    if m is None:
        raise AssertionError('Could not find <dialog id="messengerDialog"> in dashboard.html')
    return m.group(0)


def _extract_balanced_block(css: str, header_pattern: str) -> str:
    m = re.search(header_pattern, css)
    if m is None:
        raise AssertionError(f"Could not find CSS block matching {header_pattern!r}")
    brace_start = css.index("{", m.start())
    depth = 0
    for i in range(brace_start, len(css)):
        ch = css[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[m.start() : i + 1]
    raise AssertionError(f"Unbalanced braces for CSS block matching {header_pattern!r}")


def _extract_all_balanced_blocks(css: str, header_pattern: str) -> list[str]:
    """Every balanced CSS block whose header matches the pattern (not just the first)."""
    blocks: list[str] = []
    for m in re.finditer(header_pattern, css):
        brace_start = css.index("{", m.start())
        depth = 0
        for i in range(brace_start, len(css)):
            ch = css[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    blocks.append(css[m.start() : i + 1])
                    break
    return blocks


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


class _IdClassParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.attrs_by_id: dict[str, dict[str, str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): ("" if v is None else v) for k, v in attrs}
        if amap.get("id"):
            self.attrs_by_id[amap["id"]] = amap


class ChatHeaderPortraitStaticContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.styles = _extract_styles(cls.html)
        cls.css = "\n".join(cls.styles)
        cls.desktop_media_block = _extract_balanced_block(
            cls.css,
            r"@media\s*\(\s*min-width\s*:\s*761px\s*\)\s*\{",
        )
        cls.cq_980_block = _extract_balanced_block(
            cls.desktop_media_block,
            r"@container\s+ktm-main\s*\(\s*max-width\s*:\s*980px\s*\)\s*\{",
        )
        cls.cq_520_block = _extract_balanced_block(
            cls.desktop_media_block,
            r"@container\s+ktm-main\s*\(\s*max-width\s*:\s*520px\s*\)\s*\{",
        )
        parser = _IdClassParser()
        parser.feed(_extract_messenger_dialog_html(cls.html))
        cls.dialog_attrs = parser.attrs_by_id

    def test_desktop_responsive_rules_and_container_queries_scoped_to_min_width_761px(self) -> None:
        # Placed cleanly after @keyframes vcBtnPulse (L343) and before messenger @media(max-width:760px)
        idx_keyframes = self.css.index("@keyframes vcBtnPulse")
        idx_desktop = self.css.index(self.desktop_media_block)
        idx_mobile = self.css.index("@media(max-width:760px){\n dialog.kt-messenger[open]")
        self.assertLess(idx_keyframes, idx_desktop)
        self.assertLess(idx_desktop, idx_mobile)

        # Ensure container-type / @container ktm-main do NOT leak outside @media (min-width: 761px)
        css_without_desktop = self.css.replace(self.desktop_media_block, "", 1)
        self.assertNotIn("container-name:ktm-main", css_without_desktop)
        self.assertNotIn("@container ktm-main", css_without_desktop)

        # Desktop grid column fluid clamping + container declaration
        self.assertIn(
            "dialog.kt-messenger[open]{grid-template-columns:clamp(208px,27%,276px) minmax(0,1fr)}",
            self.desktop_media_block,
        )
        self.assertIn(
            ".ktm-main{container-type:inline-size;container-name:ktm-main}",
            self.desktop_media_block,
        )

        # Desktop safe flex-wrap & single-line title ellipsis
        self.assertIn(".ktm-head{flex-wrap:wrap;row-gap:4px}", self.desktop_media_block)
        self.assertIn(".ktm-head-left{flex:1 1 160px;min-width:min(160px,100%)}", self.desktop_media_block)
        self.assertIn(
            ".ktm-head-title{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex-wrap:nowrap;max-width:100%}",
            self.desktop_media_block,
        )
        self.assertIn(
            ".ktm-head-title .kub-ico-slot{display:inline-flex;vertical-align:-2px;margin-right:6px}",
            self.desktop_media_block,
        )
        self.assertIn(".ktm-bot-relay-badge{flex-shrink:0}", self.desktop_media_block)
        self.assertIn(".ktm-head-acts{flex:0 1 auto;max-width:100%;margin-left:auto}", self.desktop_media_block)

    def test_container_query_980_and_520_contracts(self) -> None:
        # 2-row compact stack, degraded chip protection, WCAG 2.4.11 scroll-padding-inline-end, sticky close, focus outline, fillet suppression
        self.assertIn(".ktm-head{padding:8px 12px 0;gap:4px 8px}", self.cq_980_block)
        self.assertIn(".ktm-head-left{flex:1 1 100%;min-width:0;padding-bottom:4px}", self.cq_980_block)
        self.assertIn(".ktm-head-title{font-size:14px}", self.cq_980_block)
        self.assertIn(
            ".ktm-chips{flex-wrap:nowrap;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;margin-top:4px}",
            self.cq_980_block,
        )
        self.assertIn(".ktm-chips::-webkit-scrollbar{display:none}", self.cq_980_block)
        self.assertIn(".ktm-chip,.ktm-degraded-chip{flex-shrink:0;white-space:nowrap}", self.cq_980_block)
        self.assertIn("scroll-padding-inline-end:40px", self.cq_980_block)
        self.assertIn("overflow-x:auto;overflow-y:hidden", self.cq_980_block)
        self.assertIn("width:100%;justify-content:flex-start", self.cq_980_block)
        self.assertIn(".ktm-head .ktm-head-acts button:focus-visible{outline-offset:-2px}", self.cq_980_block)
        self.assertIn(".ktm-head .ktm-head-acts .ktm-tab-fillet{display:none!important}", self.cq_980_block)
        self.assertIn("box-shadow:inset 0 -2px 0 var(--accent)", self.cq_980_block)
        self.assertIn(
            ".ktm-head .ktm-head-acts .ktm-close-btn{position:sticky;right:0;margin-left:auto;z-index:3;background:var(--kt-head-bg);box-shadow:-6px 0 8px -4px var(--kt-head-bg)}",
            self.cq_980_block,
        )

        # Ultra-narrow 520px rules
        self.assertIn(".ktm-head .ktm-head-acts button{padding:4px 6px 5px}", self.cq_520_block)
        self.assertIn(".ktm-head .ktm-head-acts button.ktm-icon-tab{padding:4px 6px 5px;min-width:28px}", self.cq_520_block)

        # Confirm #ktmClose carries .ktm-close-btn
        close_classes = set(self.dialog_attrs["ktmClose"].get("class", "").split())
        self.assertIn("ktm-close-btn", close_classes)

    def test_hubbot_settings_button_is_compact_title_row_gear(self) -> None:
        attrs = self.dialog_attrs["ktmHubBotSettingsBtn"]
        self.assertIn("ktm-hubbot-settings-btn", attrs.get("class", "").split())
        self.assertIn("hidden", attrs)
        self.assertEqual(attrs.get("aria-label"), "허브봇 AI 두뇌 설정")
        self.assertEqual(attrs.get("aria-haspopup"), "dialog")
        self.assertEqual(attrs.get("aria-controls"), "hubbotSettingsDialog")
        self.assertEqual(attrs.get("title"), "AI 두뇌 · 구독 인증 · API 키 설정")

        title_start = self.html.index('<div class="ktm-title-row">')
        acts_start = self.html.index('<div class="ktm-head-acts">', title_start)
        title_block = self.html[title_start:acts_start]
        acts_end = self.html.index('</header>', acts_start)
        acts_block = self.html[acts_start:acts_end]
        self.assertNotIn('id="ktmHubBotSettingsBtn"', acts_block)
        self.assertRegex(
            title_block,
            r'<h3 id="ktmRoomTitle" class="ktm-head-title">허브봇</h3>\s*<button type="button" id="ktmHubBotSettingsBtn"',
        )

        btn_start = title_block.index('<button type="button" id="ktmHubBotSettingsBtn"')
        btn_end = title_block.index('</button>', btn_start)
        btn_html = title_block[btn_start:btn_end]
        inner = btn_html[btn_html.index('>') + 1 :]
        self.assertIn('<svg class="ktm-ico" aria-hidden="true" viewBox="0 0 24 24"', inner)
        self.assertIn('ktm-ico-gear', inner)
        self.assertNotIn('kub-lbl', inner)
        self.assertNotIn('ktm-btn-lbl', inner)
        self.assertNotIn('AI 두뇌 설정', re.sub(r'<[^>]+>', '', inner))

        self.assertIn('.ktm-title-row .ktm-hubbot-settings-btn{', self.css)
        self.assertIn('min-width:24px;min-height:24px', self.css)
        hover_media = re.search(r'@media \(hover: hover\)\{[\s\S]*?\.ktm-title-row \.ktm-hubbot-settings-btn:hover', self.css)
        self.assertIsNotNone(hover_media)

    def test_wide_container_query_pins_close_button_to_right_edge(self) -> None:
        # Issue #228: on the single wide row (> 981px main), .ktm-head reserves a
        # 48px right gutter and #ktmClose is pinned to the far right edge.
        cq_981_block = _extract_balanced_block(
            self.desktop_media_block,
            r"@container\s+ktm-main\s*\(\s*min-width\s*:\s*981px\s*\)\s*\{",
        )
        self.assertIn(".ktm-head{padding-right:48px}", cq_981_block)
        self.assertIn(
            ".ktm-title-row #ktmClose{position:absolute;top:50%;right:10px;transform:translateY(-50%);margin-left:0}",
            cq_981_block,
        )
        # The pin lives only inside @media (min-width: 761px): the 2-row
        # (@container max-width: 980px) and mobile paths keep the static,
        # margin-left:auto close of the base .ktm-title-row rule.
        css_without_desktop = self.css.replace(self.desktop_media_block, "", 1)
        self.assertNotIn("(min-width: 981px)", css_without_desktop)

    def test_compact_room_list_sidebar_button_markup(self) -> None:
        attrs = self.dialog_attrs["ktmSidebarCompactBtn"]
        self.assertEqual(attrs.get("type"), "button")
        self.assertIn("ktm-side-compact-btn", attrs.get("class", "").split())
        self.assertEqual(attrs.get("aria-pressed"), "false")
        self.assertEqual(attrs.get("aria-label"), "대화방 목록 좁게 보기")
        self.assertEqual(attrs.get("title"), "대화방 목록 좁게 보기")

        markup = (ROOT / "web" / "dashboard" / "markup" / "20-dialogs-chat-drawers.html").read_text(encoding="utf-8")
        head_start = markup.index('<header class="ktm-side-head">')
        head_end = markup.index("</header>", head_start)
        head_block = markup[head_start:head_end]
        self.assertIn('id="ktmSidebarCompactBtn"', head_block)
        self.assertLess(head_block.index('id="ktmNewGroup"'), head_block.index('id="ktmSidebarCompactBtn"'))
        # W6: icon-only toggle. The visible text label span is gone; an inline
        # 14x14 SVG (16x16 viewBox) carries the glyph, ARIA carries the state.
        btn_start = head_block.index('id="ktmSidebarCompactBtn"')
        btn_end = head_block.index("</button>", btn_start)
        btn_html = head_block[btn_start:btn_end]
        self.assertIn('<svg class="ktm-ico" aria-hidden="true" viewBox="0 0 16 16"', btn_html)
        self.assertIn('width="14" height="14"', btn_html)
        self.assertIn('aria-pressed="false"', btn_html)
        self.assertIn('aria-label="대화방 목록 좁게 보기"', btn_html)
        self.assertNotIn("kub-lbl", btn_html)
        self.assertNotIn("간결", btn_html)

    def test_compact_room_list_sidebar_css_scoped_to_desktop(self) -> None:
        hybrid_css = (ROOT / "web" / "dashboard" / "styles" / "36-hybrid-bot-ui.css").read_text(encoding="utf-8")
        desktop_blocks = _extract_all_balanced_blocks(
            hybrid_css, r"@media\s*\(\s*min-width\s*:\s*761px\s*\)\s*\{"
        )
        compact_blocks = [b for b in desktop_blocks if "is-side-compact" in b]
        self.assertTrue(compact_blocks, "no @media (min-width:761px) block carries .is-side-compact rules")
        joined = "\n".join(compact_blocks)
        self.assertIn(
            "dialog.kt-messenger.is-side-compact[open]{grid-template-columns:188px minmax(0,1fr)}",
            joined,
        )
        self.assertIn(".is-side-compact .ktm-room-item{padding:5px 8px", joined)
        self.assertIn(".is-side-compact .ktm-room-av{width:24px;height:24px", joined)
        # Single-line rows hide the timestamp and preview, never .ktm-room-sub
        # itself, because the .unread-dot badge lives inside it.
        self.assertIn(".is-side-compact .ktm-room-time,.is-side-compact .ktm-room-prev", joined)
        self.assertIn("display:none", joined)
        for block in compact_blocks:
            self.assertNotIn(".ktm-room-sub{display:none", block)
        self.assertIn(".is-side-compact .ktm-room-sub .unread-dot{", joined)
        self.assertIn(".is-side-compact .ktm-room-info{display:flex", joined)
        # Single teal accent while pressed + mobile toggle stays hidden.
        self.assertIn('.ktm-side-compact-btn[aria-pressed="true"]', hybrid_css)
        self.assertIn("color:var(--teal)", hybrid_css[hybrid_css.index('.ktm-side-compact-btn[aria-pressed="true"]'):])
        self.assertIn("@media (max-width:760px){\n #ktmSidebarCompactBtn{display:none}\n}", hybrid_css)
        # W6: 28x28 icon-only square (scoped under .ktm-side-head so padding:0
        # beats the generic ".ktm-side-head button" pad) and a compact-mode
        # padding guard against ".is-side-compact .ktm-side-head button".
        self.assertIn(".ktm-side-head .ktm-side-compact-btn{width:28px;height:28px;padding:0;display:inline-flex", hybrid_css)
        self.assertIn(".ktm-side-compact-btn .ktm-ico{width:14px;height:14px", hybrid_css)
        self.assertIn(".is-side-compact .ktm-side-head .ktm-side-compact-btn{padding:0}", joined)
        # No compact rule leaks outside the desktop-only blocks.
        outside = hybrid_css
        for block in compact_blocks:
            outside = outside.replace(block, "", 1)
        self.assertNotIn("grid-template-columns:188px", outside)
        self.assertNotIn("is-side-compact .ktm-room-item", outside)

    def test_compact_room_list_sidebar_persistence_js(self) -> None:
        js = (ROOT / "web" / "dashboard" / "js" / "35-messenger-visuals.js").read_text(encoding="utf-8")
        self.assertIn("const KTM_SIDEBAR_COMPACT_KEY = 'peers_bridge.ktmSidebarCompact';", js)
        self.assertIn("localStorage.getItem(KTM_SIDEBAR_COMPACT_KEY) === '1'", js)
        self.assertIn("localStorage.setItem(KTM_SIDEBAR_COMPACT_KEY, compact ? '1' : '0')", js)
        self.assertIn("classList.toggle('is-side-compact', compact)", js)
        self.assertIn("btn.setAttribute('aria-pressed', String(compact))", js)
        # W6: icon-only toggle syncs aria-label/title only; zero textContent wipe
        # (a textContent write would destroy the inline SVG icon).
        self.assertIn("btn.setAttribute('aria-label', label)", js)
        self.assertIn("btn.title = label", js)
        self.assertIn("대화방 목록 넓게 보기", js)
        self.assertIn("대화방 목록 좁게 보기", js)
        fn_start = js.index("function applyKtmSidebarCompact")
        fn_end = js.index("if ($('ktmSidebarCompactBtn'))", fn_start)
        fn_body = js[fn_start:fn_end]
        self.assertNotIn("textContent", fn_body)
        self.assertNotIn(".kub-lbl", fn_body)
        # DOM-safe wiring: no banned sinks anywhere in the module.
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
            self.assertNotIn(forbidden, js)

    def test_existing_literal_css_preserved_hover_guard_and_script_security(self) -> None:
        # Original desktop CSS lines remain untouched
        self.assertIn(".ktm-head{display:flex;align-items:flex-end;justify-content:space-between;gap:10px;padding:10px 16px 0;", self.css)
        self.assertIn(".ktm-head-left{min-width:0;flex:1;padding-bottom:10px}", self.css)
        self.assertIn(".ktm-head-acts{display:flex;align-items:flex-end;align-self:flex-end;gap:2px;flex-shrink:0}", self.css)

        # Zero .ktm-head-acts :hover rules outside @media (hover: hover)
        css_no_hover = re.sub(r"@media\s*\(\s*hover\s*:\s*hover\s*\)\s*\{(?:[^{}]|\{[^{}]*\})*\}", "", self.css)
        self.assertNotRegex(css_no_hover, r"\.ktm-head-acts[^\{]*:hover")

        # Zero unsafe DOM sinks
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function"):
            self.assertNotIn(forbidden, self.html)

        # Exactly 2 <script> blocks passing node --check
        scripts = _extract_scripts(self.html)
        self.assertEqual(len(scripts), 2, f"Expected exactly 2 <script> blocks, found {len(scripts)}")
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for script syntax verification")
        for idx, script in enumerate(scripts):
            with self.subTest(script_index=idx):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, f"script[{idx}] failed node --check: {proc.stderr}")


_HARNESS_JS = r"""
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

const EVAL_SETUP_AND_MEASURE = (scenario) => `(() => {
  const dlg = document.getElementById('messengerDialog');
  if (!dlg.open) dlg.showModal();
  dlg.style.width = ${JSON.stringify(scenario.dialogWidth || '')};
  dlg.style.height = ${JSON.stringify(scenario.dialogHeight || '')};

  // Populate realistic task-room header markup using real DOM nodes
  const titleEl = document.getElementById('ktmRoomTitle');
  titleEl.classList.add('editable');
  titleEl.replaceChildren();
  const icoSlot = document.createElement('span');
  icoSlot.className = 'kub-ico-slot';
  icoSlot.setAttribute('data-kub-ico', 'board');
  icoSlot.setAttribute('aria-hidden', 'true');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'kub-ico');
  svg.setAttribute('viewBox', '0 0 24 24');
  icoSlot.appendChild(svg);
  titleEl.appendChild(icoSlot);
  titleEl.appendChild(document.createTextNode('#5 업무 정리 및 배부'));

  const renameBtn = document.getElementById('ktmRenameBtn');
  renameBtn.hidden = false;
  const renameSlot = renameBtn.querySelector('.kub-ico-slot');
  if (renameSlot && !renameSlot.querySelector('svg')) {
    const rSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    rSvg.setAttribute('class', 'kub-ico kub-ico--sm');
    rSvg.setAttribute('viewBox', '0 0 24 24');
    renameSlot.appendChild(rSvg);
  }

  const chips = document.getElementById('ktmChips');
  chips.replaceChildren();
  // New inline rendering (renderKtmMemberChips + task status pill): ONE
  // representative participant button + status pill inside .ktm-title-row.
  const repBtn = document.createElement('button');
  repBtn.type = 'button';
  repBtn.className = 'ktm-member-rep-btn';
  repBtn.setAttribute('aria-expanded', 'false');
  repBtn.setAttribute('aria-controls', 'ktmMembersPopover');
  const repDot = document.createElement('i');
  repDot.style.background = 'var(--live-dot)';
  repBtn.appendChild(repDot);
  repBtn.appendChild(document.createTextNode('Grok +4'));
  chips.appendChild(repBtn);
  const statusPill = document.createElement('span');
  statusPill.className = 'ktm-chip ktm-chip-task-status st-in_progress';
  statusPill.textContent = '진행 중';
  chips.appendChild(statusPill);

  // Unhide all 13 task-room header action buttons
  const taskRoomIds = [
    'ktmNextUnreadBtn',
    'ktmTaskBoardBtn',
    'ktmAutoReadBtn',
    'ktmSummarizeBtn',
    'ktmInviteBtn',
    'ktmReactionFilterBtn',
    'ktmBookmarksBtn',
    'ktmGalleryBtn',
    'ktmSplitBtn',
    'ktmDensityBtn',
    'ktmSoundBtn',
    'ktmRoomSearchToggle',
    'ktmClose',
  ];
  for (const btn of document.querySelectorAll('.ktm-head-acts > button, .ktm-head-acts > div')) {
    btn.hidden = !taskRoomIds.includes(btn.id);
  }
  const nextLbl = document.getElementById('ktmNextUnreadLabel');
  if (nextLbl) nextLbl.textContent = '다음 확인: 오대표';
  const nextCnt = document.getElementById('ktmNextUnreadCount');
  if (nextCnt) nextCnt.textContent = '1';
  const taskLbl = document.querySelector('#ktmTaskBoardBtn .ktm-btn-lbl');
  if (taskLbl) taskLbl.textContent = '업무 #5 · 진행 중';

  // Mark one tab active for fillet verification
  const soundBtn = document.getElementById('ktmSoundBtn');
  soundBtn.setAttribute('aria-pressed', 'true');

  // Force layout
  const main = document.querySelector('.ktm-main');
  const head = document.querySelector('.ktm-head');
  const left = document.querySelector('.ktm-head-left');
  const acts = document.querySelector('.ktm-head-acts');
  const closeBtn = document.getElementById('ktmClose');
  const repChip = document.querySelector('.ktm-member-rep-btn');
  const activeFillet = soundBtn.querySelector('.ktm-tab-fillet-l');

  acts.scrollLeft = 0;
  const r = el => {
    const b = el.getBoundingClientRect();
    return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, width: b.width, height: b.height };
  };

  const base = {
    viewport: { w: window.innerWidth, h: window.innerHeight },
    dialog: r(dlg),
    main: r(main),
    head: r(head),
    left: r(left),
    title: r(titleEl),
    renameBtn: r(renameBtn),
    chips: r(chips),
    repChip: r(repChip),
    acts: r(acts),
    closeBtn: r(closeBtn),
    actsScrollWidth: acts.scrollWidth,
    actsClientWidth: acts.clientWidth,
    styles: {
      mainContainerType: getComputedStyle(main).containerType,
      chipsDisplay: getComputedStyle(chips).display,
      repChipWhiteSpace: getComputedStyle(repChip).whiteSpace,
      repChipFlexShrink: getComputedStyle(repChip).flexShrink,
      actsOverflowX: getComputedStyle(acts).overflowX,
      actsScrollPaddingInlineEnd: getComputedStyle(acts).scrollPaddingInlineEnd,
      closePosition: getComputedStyle(closeBtn).position,
      closeMinWidth: getComputedStyle(closeBtn).minWidth,
      activeFilletDisplay: getComputedStyle(activeFillet).display,
      activeFilletOpacity: getComputedStyle(activeFillet).opacity,
      titleWhiteSpace: getComputedStyle(titleEl).whiteSpace,
      titleTextOverflow: getComputedStyle(titleEl).textOverflow,
    },
  };

  // Test scrolling action strip keeps sticky #ktmClose inside .ktm-head right bound
  let closeAfterScroll = null;
  if (acts.scrollWidth > acts.clientWidth) {
    acts.scrollLeft = Math.min(120, acts.scrollWidth - acts.clientWidth);
    closeAfterScroll = r(closeBtn);
    acts.scrollLeft = 0;
  }
  base.closeAfterScroll = closeAfterScroll;

  // Test popovers render cleanly unclipped when unhidden
  const scanVisibleFixed = (root) => {
    const found = [];
    for (const el of root.querySelectorAll('*')) {
      if (el.hidden || el.closest('[hidden]')) continue;
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') continue;
      if (cs.position === 'fixed') {
        found.push({
          tag: el.tagName,
          id: el.id || null,
          className: typeof el.className === 'string' ? el.className : '',
          rect: r(el),
        });
      }
    }
    return found;
  };

  const popovers = {};
  const fixedDescendants = scanVisibleFixed(main);
  for (const pid of ['ktmBookmarksPopover', 'ktmApprovalsPopover', 'ktmComposerToolsPopover']) {
    const pop = document.getElementById(pid);
    pop.hidden = false;
    const pr = r(pop);
    const mr = r(main);
    const computedPosition = getComputedStyle(pop).position;
    popovers[pid] = {
      rect: pr,
      computedPosition,
      withinMainHoriz: pr.left >= mr.left - 1 && pr.right <= mr.right + 1,
      withinDialogVert: pr.top >= base.dialog.top - 1 && pr.bottom <= base.dialog.bottom + 1,
      withinViewport: pr.left >= 0 && pr.top >= 0 && pr.right <= window.innerWidth + 1 && pr.bottom <= window.innerHeight + 1,
    };
    if (computedPosition === 'fixed') {
      fixedDescendants.push({
        tag: pop.tagName,
        id: pop.id || null,
        className: typeof pop.className === 'string' ? pop.className : '',
        rect: pr,
      });
    }
    for (const f of scanVisibleFixed(pop)) {
      fixedDescendants.push(f);
    }
    pop.hidden = true;
  }
  base.popovers = popovers;
  base.fixedDescendants = fixedDescendants;
  return base;
})()`;

const SCENARIOS = [
  { name: 'portrait_desktop_1000x950', width: 1000, height: 950, mobile: false },
  { name: 'narrow_portrait_desktop_820x1100', width: 820, height: 1100, mobile: false },
  { name: 'resized_narrow_dialog_680x900_in_1440x1000', width: 1440, height: 1000, mobile: false, dialogWidth: '680px', dialogHeight: '900px' },
  { name: 'wide_desktop_1440x900_dialog_1320x820', width: 1440, height: 900, mobile: false, dialogWidth: '1320px', dialogHeight: '820px' },
  { name: 'mobile_390x844', width: 390, height: 844, mobile: true },
];

(async () => {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ktm-cdp-'));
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
    for (const sc of SCENARIOS) {
      await cdp.send('Emulation.setDeviceMetricsOverride', {
        width: sc.width,
        height: sc.height,
        deviceScaleFactor: 1,
        mobile: sc.mobile,
      }, sessionId);

      await cdp.send('Page.navigate', { url: htmlUrl }, sessionId);
      // Wait for DOM ready + layout stabilization
      for (let i = 0; i < 40; i++) {
        const ready = await cdp.send('Runtime.evaluate', {
          expression: 'document.readyState === "complete" && !!document.getElementById("messengerDialog")',
          returnByValue: true,
        }, sessionId);
        if (ready.result && ready.result.value) break;
        await new Promise(r => setTimeout(r, 50));
      }

      const evalRes = await cdp.send('Runtime.evaluate', {
        expression: EVAL_SETUP_AND_MEASURE(sc),
        returnByValue: true,
      }, sessionId);
      if (evalRes.exceptionDetails) {
        throw new Error(`Scenario ${sc.name} failed: ` + JSON.stringify(evalRes.exceptionDetails));
      }
      results[sc.name] = evalRes.result.value;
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


class ChatHeaderPortraitBrowserGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        chrome = _find_chrome_binary()
        node = shutil.which("node")
        if chrome is None or node is None:
            reason = f"Headless browser geometry tests skipped (chrome={chrome!r}, node={node!r})"
            print(reason)
            raise unittest.SkipTest(reason)

        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        styles = _extract_styles(html)
        dialog_html = _extract_messenger_dialog_html(html)

        doc = (
            "<!doctype html>\n"
            '<html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            + "".join(f"<style>{s}</style>" for s in styles)
            + "</head><body>"
            + dialog_html
            + "</body></html>"
        )

        with tempfile.TemporaryDirectory(prefix="ktm_geom_") as tmp:
            html_path = Path(tmp) / "real_messenger.html"
            js_path = Path(tmp) / "run_cdp.js"
            html_path.write_text(doc, encoding="utf-8")
            js_path.write_text(_HARNESS_JS, encoding="utf-8")

            proc = subprocess.run(
                [node, str(js_path), chrome, str(html_path)],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
        if proc.returncode != 0:
            raise AssertionError(
                f"Headless Chrome CDP geometry harness failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        cls.results = json.loads(proc.stdout)

    def _assert_compact_2row_invariants(self, r: dict, label: str) -> None:
        self.assertLessEqual(r["main"]["width"], 980.5, f"{label}: expected .ktm-main <= 980px, got {r['main']}")
        self.assertLessEqual(r["title"]["height"], 32.0, f"{label}: title wrapped vertically: {r['title']}")
        # On Ubuntu headless Chrome without macOS Korean fonts, the single-line uncrushed title
        # measures ~133.64px wide (vs ~148px on macOS and ~16px when crushed horizontally).
        self.assertGreaterEqual(r["title"]["width"], 100.0, f"{label}: title crushed horizontally: {r['title']}")
        self.assertGreater(r["renameBtn"]["width"], 0.0, f"{label}: #ktmRenameBtn invisible")
        self.assertGreater(r["renameBtn"]["height"], 0.0, f"{label}: #ktmRenameBtn zero height")
        self.assertLessEqual(r["renameBtn"]["right"], r["head"]["right"] + 1.0, f"{label}: #ktmRenameBtn overflowed header")
        self.assertLessEqual(r["head"]["height"], 115.0, f"{label}: header inflated: {r['head']}")

        # Zero vertical overlap between .ktm-head-left / .ktm-chips and .ktm-head-acts
        self.assertLessEqual(
            r["left"]["bottom"],
            r["acts"]["top"] + 1.0,
            f"{label}: .ktm-head-left overlapped .ktm-head-acts: left={r['left']} acts={r['acts']}",
        )
        self.assertLessEqual(
            r["chips"]["bottom"],
            r["acts"]["top"] + 1.0,
            f"{label}: .ktm-chips overlapped .ktm-head-acts: chips={r['chips']} acts={r['acts']}",
        )

        # Representative participant chip never wraps or gets crushed
        self.assertEqual(r["styles"]["repChipWhiteSpace"], "nowrap")
        self.assertEqual(r["styles"]["repChipFlexShrink"], "0")
        self.assertLessEqual(r["repChip"]["height"], 28.0, f"{label}: representative chip wrapped: {r['repChip']}")
        self.assertGreater(r["repChip"]["width"], 40.0, f"{label}: representative chip crushed: {r['repChip']}")

        # WCAG 2.4.11 scroll-padding-inline-end & #ktmClose pinned in the title row (top-right)
        self.assertEqual(r["styles"]["actsScrollPaddingInlineEnd"], "40px")
        # #ktmClose moved into .ktm-title-row (CEO feedback): static position, pinned
        # to the far right of the first row via margin-left:auto.
        self.assertEqual(r["styles"]["closePosition"], "static")
        # Close stays on the title row, never inside/below the action strip.
        self.assertLess(r["closeBtn"]["bottom"], r["acts"]["top"] + 1.0)
        self.assertGreaterEqual(r["closeBtn"]["width"], 24.0)
        self.assertLessEqual(
            r["closeBtn"]["right"],
            r["head"]["right"] + 1.0,
            f"{label}: #ktmClose clipped past header right edge: close={r['closeBtn']} head={r['head']}",
        )
        self.assertGreaterEqual(r["closeBtn"]["left"], r["head"]["left"] - 1.0)
        if r["closeAfterScroll"] is not None:
            self.assertLessEqual(
                r["closeAfterScroll"]["right"],
                r["head"]["right"] + 1.0,
                f"{label}: sticky #ktmClose moved outside header after scroll",
            )
            self.assertGreaterEqual(r["closeAfterScroll"]["left"], r["head"]["left"] - 1.0)

        # Fillets suppressed in scrollable compact mode
        self.assertEqual(r["styles"]["activeFilletDisplay"], "none")

    def _assert_popovers_unclipped(self, r: dict, label: str) -> None:
        self.assertEqual(
            r["fixedDescendants"],
            [],
            f"{label}: unexpected position:fixed descendants inside .ktm-main (would be trapped by container-type:inline-size): {r['fixedDescendants']}",
        )
        for pid in ("ktmBookmarksPopover", "ktmApprovalsPopover", "ktmComposerToolsPopover"):
            with self.subTest(label=label, popover=pid):
                pop = r["popovers"][pid]
                self.assertEqual(
                    pop["computedPosition"],
                    "absolute",
                    f"{label} {pid}: expected position:absolute (not fixed), got {pop}",
                )
                self.assertGreater(pop["rect"]["width"], 120.0, f"{label} {pid} collapsed: {pop}")
                self.assertGreater(pop["rect"]["height"], 30.0, f"{label} {pid} zero height: {pop}")
                self.assertTrue(pop["withinMainHoriz"], f"{label} {pid} clipped horizontally: {pop}")
                self.assertTrue(pop["withinDialogVert"], f"{label} {pid} clipped vertically: {pop}")
                self.assertTrue(pop["withinViewport"], f"{label} {pid} clipped by viewport: {pop}")

    def test_1_portrait_desktop_1000x950(self) -> None:
        r = self.results["portrait_desktop_1000x950"]
        self._assert_compact_2row_invariants(r, "portrait_desktop_1000x950")
        self._assert_popovers_unclipped(r, "portrait_desktop_1000x950")

    def test_2_narrow_portrait_desktop_820x1100(self) -> None:
        r = self.results["narrow_portrait_desktop_820x1100"]
        self._assert_compact_2row_invariants(r, "narrow_portrait_desktop_820x1100")

    def test_3_resized_narrow_dialog_680x900_in_wide_1440x1000_viewport(self) -> None:
        r = self.results["resized_narrow_dialog_680x900_in_1440x1000"]
        self.assertEqual(r["viewport"]["w"], 1440)
        self.assertLessEqual(r["main"]["width"], 520.0, f"Expected .ktm-main <= 520px, got {r['main']}")
        self._assert_compact_2row_invariants(r, "resized_narrow_dialog_680x900")
        # Proves @container ktm-main (max-width: 520px) fired inside 1440px viewport
        # (#ktmClose in .ktm-title-row keeps its base 32px min-width from 36-hybrid-bot-ui.css)
        self.assertEqual(r["styles"]["closeMinWidth"], "32px")
        self._assert_popovers_unclipped(r, "resized_narrow_dialog_680x900")

    def test_4_wide_desktop_1440x900_dialog_1320x820_stays_single_row_with_fillets(self) -> None:
        r = self.results["wide_desktop_1440x900_dialog_1320x820"]
        self.assertGreater(r["main"]["width"], 980.0, f"Expected .ktm-main > 980px, got {r['main']}")
        self.assertLessEqual(r["title"]["height"], 32.0, f"Wide desktop title wrapped: {r['title']}")
        self.assertLessEqual(
            r["left"]["right"],
            r["acts"]["left"] + 1.0,
            f"Wide desktop should stay 1 single row: left={r['left']} acts={r['acts']}",
        )
        self.assertEqual(r["styles"]["actsOverflowX"], "visible")
        self.assertNotEqual(r["styles"]["activeFilletDisplay"], "none")
        self.assertEqual(r["styles"]["activeFilletOpacity"], "1")
        # Issue #228: on the single wide row, #ktmClose is pinned to the far
        # right edge of .ktm-head (absolute, in the 48px reserved gutter),
        # fully clear of the .ktm-head-acts tab strip on its left.
        self.assertEqual(
            r["styles"]["closePosition"],
            "absolute",
            f"wide desktop #ktmClose should be absolutely pinned: {r['styles']}",
        )
        self.assertGreaterEqual(
            r["closeBtn"]["left"],
            r["acts"]["right"] - 2.0,
            f"wide desktop #ktmClose should sit right of .ktm-head-acts: close={r['closeBtn']} acts={r['acts']}",
        )
        self.assertGreaterEqual(
            r["closeBtn"]["right"],
            r["head"]["right"] - 12.0,
            f"wide desktop #ktmClose should hug the header right edge: close={r['closeBtn']} head={r['head']}",
        )
        self.assertLessEqual(r["closeBtn"]["right"], r["head"]["right"] + 1.0)
        self.assertGreaterEqual(r["closeBtn"]["top"], r["head"]["top"] - 1.0)
        self.assertLessEqual(r["closeBtn"]["bottom"], r["head"]["bottom"] + 1.0)

    def test_5_mobile_390x844_zero_desktop_leakage(self) -> None:
        r = self.results["mobile_390x844"]
        self.assertEqual(r["styles"]["mainContainerType"], "normal")
        self.assertEqual(r["styles"]["chipsDisplay"], "none")
        self.assertLessEqual(r["title"]["height"], 32.0, f"Mobile title wrapped: {r['title']}")
        self.assertGreaterEqual(r["closeBtn"]["width"], 24.0)
        self.assertGreater(r["closeBtn"]["height"], 0.0)


if __name__ == "__main__":
    unittest.main()
