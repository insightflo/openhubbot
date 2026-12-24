"""W7 unread->read 2-stage settling motion: static hygiene + real headless Chrome behavior.

Stage 1: ktmRoomSettleBegin() dims the still-unread room row (opacity .75), swaps the
unread dot for a "✓ 읽음 / ✓ Read" pill and runs a 1800ms scaleX(1->0) progress bar.
Stage 2: when the room becomes read on a non-force renderMessengerSidebar(), the row
FLIP-animates 150ms down out of the 안 읽음 section. Unread regrowth cancels settling.
reduced-motion disables both stages.

The browser tests drive the real dashboard.html served from a local HTTP gateway with
fixture /api/snapshot data (pattern from tests/test_ui_cdp_gateway.py) using the same
headless Chrome CDP driver pattern as tests/test_chat_header_portrait_layout.py.

dashboard.html bundles every web/dashboard/js/*.js module inside ONE top-level IIFE
(``(() => { 'use strict'; ... })();`` in index.template.html), so ``displayed``,
``renderMessengerSidebar``, ``ktmRoomSettleBegin`` and friends are closure-scoped,
NOT window globals. A bare ``typeof ktmRoomSettleBegin`` boot probe therefore never
passes and "dashboard never booted" is the symptom. The gateway below serves a
test-only copy of dashboard.html with a small bridge appended just before the IIFE's
closing ``})();``; the bridge re-exposes the real closure internals (same live
variables, same functions) on ``window.__w7Test`` so the scenarios drive the real
render/settle pipeline. The repository dashboard.html itself is never modified.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
VISUALS_JS = ROOT / "web" / "dashboard" / "js" / "35-messenger-visuals.js"
CONTROLS_JS = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
CORE_JS = ROOT / "web" / "dashboard" / "js" / "30-messenger-core.js"
HYBRID_CSS = ROOT / "web" / "dashboard" / "styles" / "36-hybrid-bot-ui.css"
TOUCHED_FILES = [CORE_JS, CONTROLS_JS, VISUALS_JS, HYBRID_CSS]

ROOM_A = "direct:w7bota"
ROOM_B = "direct:w7botb"
ROOM_C = "direct:w7botc"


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


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _make_fixture_data() -> dict:
    now = datetime.now(timezone.utc)
    peers = [
        {"id": "me", "role": "human", "alias": "대표님", "status": "online", "registered_at": _utc_iso(now - timedelta(days=30)), "last_seen": _utc_iso(now)},
        {"id": "w7bota", "role": "bot", "alias": "알파봇", "status": "online", "registered_at": _utc_iso(now - timedelta(days=3)), "last_seen": _utc_iso(now)},
        {"id": "w7botb", "role": "bot", "alias": "베타봇", "status": "online", "registered_at": _utc_iso(now - timedelta(days=2)), "last_seen": _utc_iso(now)},
        {"id": "w7botc", "role": "bot", "alias": "감마봇", "status": "online", "registered_at": _utc_iso(now - timedelta(days=1)), "last_seen": _utc_iso(now)},
    ]
    messages = [
        # Room A carries 2 undelivered messages (newest first in the pool) so it sorts
        # to the top of the 안 읽음 section and owns a big FLIP distance when read.
        {"id": 102, "from_id": "w7bota", "to_id": "me", "text": "두 번째 확인 필요 항목입니다.", "sent_at": _utc_iso(now - timedelta(minutes=1)), "delivered": False, "room_id": ROOM_A},
        {"id": 101, "from_id": "w7bota", "to_id": "me", "text": "첫 번째 확인 필요 항목입니다.", "sent_at": _utc_iso(now - timedelta(minutes=2)), "delivered": False, "room_id": ROOM_A},
        {"id": 201, "from_id": "w7botb", "to_id": "me", "text": "베타봇 보고 대기 중입니다.", "sent_at": _utc_iso(now - timedelta(minutes=4)), "delivered": False, "room_id": ROOM_B},
        {"id": 301, "from_id": "w7botc", "to_id": "me", "text": "감마봇 질문이 있습니다.", "sent_at": _utc_iso(now - timedelta(minutes=6)), "delivered": False, "room_id": ROOM_C},
    ]
    return {"peers": peers, "messages": messages}


# Test-only bridge injected into the SERVED copy of dashboard.html right before the
# closing `})();` of the single bundling IIFE. It exposes the live closure internals
# (same let bindings, same function objects) on window.__w7Test so the CDP scenarios
# can read/mutate the real state and call the real render/settle functions. It is
# appended to the served bytes only and never lands in the repository build.
_W7_TEST_BRIDGE_JS = """/* W7 CDP test bridge - injected into the test-gateway copy only, never in the repo build. */
(function () {
 if (globalThis.__w7Test) return;
 Object.defineProperty(globalThis, '__w7Test', { value: {}, configurable: false, enumerable: false, writable: false });
 Object.defineProperties(globalThis.__w7Test, {
  displayed: { get() { return displayed; }, set(v) { displayed = v; } },
  ktmSidebarFilter: { get() { return ktmSidebarFilter; }, set(v) { ktmSidebarFilter = v; } },
  ktmRoomSettleState: { get() { return ktmRoomSettleState; } },
  renderMessengerSidebar: { value: renderMessengerSidebar },
  ktmRoomSettleBegin: { value: ktmRoomSettleBegin },
 });
})();
"""


def _dashboard_test_bytes() -> bytes:
    """dashboard.html bytes with the W7 test bridge appended inside the bundling IIFE."""
    html = DASHBOARD_PATH.read_text(encoding="utf-8")
    anchor = "})();\n</script>"
    idx = html.rfind(anchor)
    if idx == -1:
        raise AssertionError(
            "dashboard.html: cannot locate the closing bundling-IIFE `})();` before </script>"
        )
    patched = html[:idx] + _W7_TEST_BRIDGE_JS + html[idx:]
    return patched.encode("utf-8")


def _make_handler(fixtures: dict, stop_event: threading.Event):
    dashboard_bytes = _dashboard_test_bytes()

    class GatewayHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            path = urlparse(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            self._json({"error": "not_found"}, status=404)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(dashboard_bytes)))
                self.end_headers()
                self.wfile.write(dashboard_bytes)
                return
            if path == "/api/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                try:
                    self.wfile.write(b": ok\n\n")
                    self.wfile.flush()
                    while not stop_event.is_set():
                        time.sleep(0.25)
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
                return
            if path == "/api/snapshot":
                self._json({
                    "peers": fixtures["peers"],
                    "recent_messages": fixtures["messages"],
                    "tasks": [],
                    "approvals": [],
                    "rooms": [],
                    "topology_edges": [],
                })
                return
            if path == "/api/messages":
                room = (query.get("room_id") or [""])[0]
                rows = [m for m in fixtures["messages"] if not room or m.get("room_id") == room]
                rows = sorted(rows, key=lambda m: int(m["id"]), reverse=True)
                self._json({"messages": rows, "has_more": False, "next_before_id": None})
                return
            self._json({"error": "not_found"}, status=404)

    return GatewayHandler


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# In-page helpers shared by every scenario expression. $W is the W7 test bridge
# (window.__w7Test) that exposes the real closure internals of the bundled dashboard.
_PREAMBLE_JS = r"""
const $id = id => document.getElementById(id);
const q = sel => document.querySelector(sel);
const roomItem = rid => q('#ktmRoomList .ktm-room-item[data-room-id="' + rid + '"]');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const raf2 = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
const $W = window.__w7Test;
function parseColor(str) {
  if (!str) return null;
  let m = String(str).match(/^rgba?\(([^)]+)\)$/);
  if (m) {
    const p = m[1].split(',').map(s => parseFloat(s));
    return p.length >= 3 ? [p[0], p[1], p[2], p.length >= 4 ? p[3] : 1] : null;
  }
  m = String(str).match(/^color\(srgb\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)(?:\s*\/\s*([\d.]+))?\)$/);
  if (m) return [parseFloat(m[1]) * 255, parseFloat(m[2]) * 255, parseFloat(m[3]) * 255, m[4] != null ? parseFloat(m[4]) : 1];
  return null;
}
function over(top, bottom) {
  const ta = top[3], ba = bottom[3], oa = ta + ba * (1 - ta);
  if (oa <= 0) return [0, 0, 0, 0];
  return [
    (top[0] * ta + bottom[0] * ba * (1 - ta)) / oa,
    (top[1] * ta + bottom[1] * ba * (1 - ta)) / oa,
    (top[2] * ta + bottom[2] * ba * (1 - ta)) / oa,
    oa,
  ];
}
function lin(c) { c = c / 255; return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
function lum(rgb) { return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]); }
function contrastRatio(fg, bg) {
  const l1 = lum(fg), l2 = lum(bg);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}
function effectiveBg(el) {
  let acc = null, node = el;
  while (node && node.nodeType === 1) {
    const bg = parseColor(getComputedStyle(node).backgroundColor);
    if (bg && bg[3] > 0) acc = acc ? over(bg, acc) : bg;
    if (acc && acc[3] >= 0.999) break;
    node = node.parentElement;
  }
  if (!acc) acc = [255, 255, 255, 1];
  if (acc[3] < 0.999) acc = over([255, 255, 255, 1], acc);
  return [Math.round(acc[0] * 1000) / 1000, Math.round(acc[1] * 1000) / 1000, Math.round(acc[2] * 1000) / 1000, 1];
}
function blend(c, b, a) {
  return [c[0] * a + b[0] * (1 - a), c[1] * a + b[1] * (1 - a), c[2] * a + b[2] * (1 - a), 1];
}
// Opaque backdrop behind the settling row: composite ancestor backgrounds
// starting at the row's parent (the row itself renders inside the opacity group).
function backdropBehind(item) {
  let acc = null, node = item.parentElement;
  while (node && node.nodeType === 1) {
    const bg = parseColor(getComputedStyle(node).backgroundColor);
    if (bg && bg[3] > 0) acc = acc ? over(bg, acc) : bg;
    if (acc && acc[3] >= 0.999) break;
    node = node.parentElement;
  }
  if (!acc) acc = [255, 255, 255, 1];
  if (acc[3] < 0.999) acc = over([255, 255, 255, 1], acc);
  return acc;
}
// Product of opacity from the element up through the settling row, plus any
// ancestors above the row (e.g. a dimmed wrapper).
function groupOpacity(el, item) {
  let op = 1, node = el;
  while (node && node.nodeType === 1) {
    op *= parseFloat(getComputedStyle(node).opacity) || 1;
    if (node === item) break;
    node = node.parentElement;
  }
  let anc = item.parentElement;
  while (anc && anc.nodeType === 1) {
    op *= parseFloat(getComputedStyle(anc).opacity) || 1;
    anc = anc.parentElement;
  }
  return op;
}
// Background stack from the settling row down to the element, composited over
// the opaque backdrop inside the opacity group.
function innerBackground(el, item, backdrop) {
  const chain = [];
  let node = el;
  while (node && node.nodeType === 1) {
    chain.push(node);
    if (node === item) break;
    node = node.parentElement;
  }
  let bg = backdrop;
  for (let i = chain.length - 1; i >= 0; i--) {
    const c = parseColor(getComputedStyle(chain[i]).backgroundColor);
    if (c && c[3] > 0) bg = over(c, bg);
  }
  return bg;
}
// Effective contrast with ancestor opacity composited: the opacity group (text
// over its own background stack) is blended onto the backdrop, and the
// effective background is the same blend of the inner background stack.
function measureElementContrast(el, item) {
  if (!el) return null;
  const backdrop = backdropBehind(item);
  const op = groupOpacity(el, item);
  const innerBg = innerBackground(el, item, backdrop);
  const effBg = blend(innerBg, backdrop, op);
  const fg = parseColor(getComputedStyle(el).color);
  const innerFg = over(fg, innerBg);
  const effFg = blend(innerFg, backdrop, op);
  const round3 = a => a.map(v => Math.round(v * 1000) / 1000);
  return {
    fg: round3(effFg),
    bg: round3(effBg),
    opacity: Math.round(op * 1000) / 1000,
    ratio: Math.round(contrastRatio(effFg, effBg) * 1000) / 1000,
  };
}
function measureSettlingContrast(rid) {
  const item = roomItem(rid);
  if (!item) return null;
  return {
    pill: measureElementContrast(item.querySelector('.ktm-read-settle-pill'), item),
    time: measureElementContrast(item.querySelector('.ktm-room-time'), item),
    prev: measureElementContrast(item.querySelector('.ktm-room-prev'), item),
  };
}
function setTheme(theme) {
  if (theme === 'dark') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}
// Toggle each theme and wait out the 120ms .ktm-room-item background transition
// (250ms) before sampling the default .has-unread row and the .active row.
async function measureSettlingContrasts(rid) {
  const item = roomItem(rid);
  const out = { dark: {}, light: {} };
  if (!item) return out;
  for (const theme of ['dark', 'light']) {
    setTheme(theme);
    item.classList.remove('active');
    await sleep(250);
    out[theme].hasUnread = measureSettlingContrast(rid);
    item.classList.add('active');
    await sleep(250);
    out[theme].active = measureSettlingContrast(rid);
  }
  item.classList.remove('active');
  setTheme('dark');
  await sleep(250);
  return out;
}
// Hover variant: the CDP harness keeps the real pointer over the row, so the
// :hover background is live while theme and active states are sampled.
async function measureSettlingHoverContrasts(rid) {
  const item = roomItem(rid);
  const out = { dark: {}, light: {} };
  if (!item) return out;
  for (const theme of ['dark', 'light']) {
    setTheme(theme);
    item.classList.remove('active');
    await sleep(250);
    out[theme].hasUnreadHover = measureSettlingContrast(rid);
    item.classList.add('active');
    await sleep(250);
    out[theme].activeHover = measureSettlingContrast(rid);
  }
  item.classList.remove('active');
  setTheme('dark');
  await sleep(250);
  return out;
}
function setDisplayedMessages(mutator) {
  const msgs = $W.displayed.recent_messages.slice();
  const next = mutator(msgs);
  $W.displayed = Object.assign({}, $W.displayed, { recent_messages: Array.isArray(next) ? next : msgs });
}
// A fixed sleep alone can sample the row mid-transition on a slow runner (e.g.
// opacity 0.751758), so also wait for the row's own CSS transitions to finish.
async function waitRowTransitions(rid) {
  const item = roomItem(rid);
  if (!item) return;
  await Promise.allSettled(item.getAnimations().map(a => a.finished));
}
function settleSnapshot(rid) {
  const item = roomItem(rid);
  const wrap = item ? item.closest('.ktm-room-row-wrap') : null;
  const bar = wrap ? wrap.querySelector('.ktm-read-settle-bar') : null;
  const dot = item ? item.querySelector('.unread-dot') : null;
  return {
    settling: item ? item.classList.contains('is-read-settling') : false,
    opacity: item ? getComputedStyle(item).opacity : null,
    pill: item ? !!item.querySelector('.ktm-read-settle-pill') : false,
    pillText: item && item.querySelector('.ktm-read-settle-pill') ? item.querySelector('.ktm-read-settle-pill').textContent : null,
    pillDisplay: item && item.querySelector('.ktm-read-settle-pill') ? getComputedStyle(item.querySelector('.ktm-read-settle-pill')).display : null,
    pillWidth: item && item.querySelector('.ktm-read-settle-pill') ? item.querySelector('.ktm-read-settle-pill').getBoundingClientRect().width : 0,
    bar: !!bar,
    barAnimation: bar ? { name: getComputedStyle(bar).animationName, duration: getComputedStyle(bar).animationDuration, fillMode: getComputedStyle(bar).animationFillMode, timing: getComputedStyle(bar).animationTimingFunction } : null,
    dotDisplay: dot ? getComputedStyle(dot).display : 'missing',
    dotText: dot ? dot.textContent : null,
    stateSize: $W.ktmRoomSettleState.size,
  };
}
function openDialogAndRender(filter) {
  const dlg = $id('messengerDialog');
  if (!dlg.open) dlg.showModal();
  $W.ktmSidebarFilter = filter;
  $W.renderMessengerSidebar({ force: true });
}
"""

_STAGE1_ALL_JS = _PREAMBLE_JS + r"""
(async () => {
  const out = {};
  openDialogAndRender('all');
  const rid = '""" + ROOM_A + r"""';
  const before = settleSnapshot(rid);
  out.before = { hasUnread: roomItem(rid).classList.contains('has-unread'), dotDisplay: before.dotDisplay, dotText: before.dotText, settling: before.settling };
  $W.ktmRoomSettleBegin(rid);
  // Let the 150ms opacity transition (.ktm-room-item{transition:opacity .15s}) finish
  // so the computed opacity rests at the settling value.
  await sleep(220);
  await waitRowTransitions(rid);
  out.after = settleSnapshot(rid);
  out.stateEntry = $W.ktmRoomSettleState.size;
  // WCAG AA effective contrast (ancestor opacity composited) for pill, time and
  // preview on the default .has-unread row and the .active row, in dark then
  // light theme, after the 120ms background transition settles.
  out.contrasts = await measureSettlingContrasts(rid);
  // Let the settle clock advance so the re-applied bar provably carries a negative
  // animation-delay (ktmApplyRoomSettleDom only sets it when elapsed > 0).
  await sleep(30);
  // Non-force re-render while the room is STILL unread (pool grows with a delivered
  // outgoing message so the sidebar signature changes): Stage 1 visuals must survive.
  setDisplayedMessages(msgs => msgs.unshift({
    id: 9001, from_id: 'me', to_id: 'w7botb', text: 'delivered re-render probe',
    sent_at: new Date(Date.now() - 30000).toISOString(), delivered: true, room_id: '""" + ROOM_B + r"""',
  }));
  $W.renderMessengerSidebar();
  // The re-rendered row re-enters the settling state via ktmRoomListFlipPlay, so its
  // opacity transition restarts; wait it out before asserting the visuals.
  await sleep(220);
  await waitRowTransitions(rid);
  out.survive = settleSnapshot(rid);
  const wrap = roomItem(rid).closest('.ktm-room-row-wrap');
  const bar = wrap ? wrap.querySelector('.ktm-read-settle-bar') : null;
  out.surviveBarDelayMs = bar ? (parseFloat(getComputedStyle(bar).animationDelay) || 0) * 1000 : null;
  // Probe: the 150ms FLIP transition exists when motion is allowed.
  const probeWrap = document.createElement('div');
  probeWrap.className = 'ktm-room-row-wrap ktm-flip-settling';
  $id('ktmRoomList').append(probeWrap);
  out.flipTransition = { property: getComputedStyle(probeWrap).transitionProperty, duration: getComputedStyle(probeWrap).transitionDuration };
  probeWrap.remove();
  return out;
})()
"""

_STAGE1_UNREAD_JS = _PREAMBLE_JS + r"""
(async () => {
  const out = {};
  openDialogAndRender('unread');
  const rid = '""" + ROOM_A + r"""';
  out.rowsInUnreadOnlyView = Array.from(document.querySelectorAll('#ktmRoomList .ktm-room-item')).map(b => b.dataset.roomId);
  $W.ktmRoomSettleBegin(rid);
  out.after = settleSnapshot(rid);
  out.contrasts = await measureSettlingContrasts(rid);
  // Non-force re-render while still unread, inside the 'unread' filter view.
  setDisplayedMessages(msgs => msgs.unshift({
    id: 9002, from_id: 'me', to_id: 'w7botc', text: 'delivered re-render probe unread view',
    sent_at: new Date(Date.now() - 20000).toISOString(), delivered: true, room_id: '""" + ROOM_C + r"""',
  }));
  $W.renderMessengerSidebar();
  // ktmRoomListFlipCapture schedules ktmRoomListFlipPlay in a microtask; await it
  // and let the re-applied settling opacity transition settle before sampling.
  await Promise.resolve();
  await sleep(220);
  await waitRowTransitions(rid);
  out.survive = settleSnapshot(rid);
  return out;
})()
"""

_SETTLING_HOVER_SETUP_JS = _PREAMBLE_JS + r"""
(async () => {
  openDialogAndRender('all');
  const rid = '""" + ROOM_A + r"""';
  $W.ktmRoomSettleBegin(rid);
  // Let the 150ms opacity transition finish before the pointer hovers the row.
  await sleep(220);
  await waitRowTransitions(rid);
  const item = roomItem(rid);
  const setup = {
    settling: item.classList.contains('is-read-settling'),
    opacity: getComputedStyle(item).opacity,
  };
  globalThis.__w7HoverSetup = setup;
  return setup;
})()
"""

_SETTLING_HOVER_SAMPLE_JS = _PREAMBLE_JS + r"""
(async () => {
  const out = {};
  const rid = '""" + ROOM_A + r"""';
  out.setup = globalThis.__w7HoverSetup || null;
  out.hoverActiveBefore = roomItem(rid).matches(':hover');
  out.contrasts = await measureSettlingHoverContrasts(rid);
  out.hoverActiveAfter = roomItem(rid).matches(':hover');
  return out;
})()
"""

_REGROWTH_JS = _PREAMBLE_JS + r"""
(async () => {
  const out = {};
  openDialogAndRender('all');
  const rid = '""" + ROOM_A + r"""';
  $W.ktmRoomSettleBegin(rid);
  await sleep(220);
  await waitRowTransitions(rid);
  out.during = settleSnapshot(rid);
  // Unread regrowth: a NEW undelivered message arrives for the settling room.
  setDisplayedMessages(msgs => msgs.unshift({
    id: 9101, from_id: 'w7bota', to_id: 'me', text: '새 안 읽은 메시지 도착',
    sent_at: new Date().toISOString(), delivered: false, room_id: rid,
  }));
  $W.renderMessengerSidebar();
  await Promise.resolve();
  out.afterRegrowth = settleSnapshot(rid);
  // Same guard inside the 'unread' filter view.
  openDialogAndRender('unread');
  $W.ktmRoomSettleBegin(rid);
  await sleep(220);
  await waitRowTransitions(rid);
  out.duringUnreadView = settleSnapshot(rid);
  setDisplayedMessages(msgs => msgs.unshift({
    id: 9102, from_id: 'w7bota', to_id: 'me', text: 'unread view 새 안 읽은 메시지',
    sent_at: new Date().toISOString(), delivered: false, room_id: rid,
  }));
  $W.renderMessengerSidebar();
  await Promise.resolve();
  out.afterRegrowthUnreadView = settleSnapshot(rid);
  return out;
})()
"""

_FLIP_JS = _PREAMBLE_JS + r"""
(async () => {
  const out = {};
  openDialogAndRender('all');
  const rid = '""" + ROOM_A + r"""';
  const wrapBefore = roomItem(rid).closest('.ktm-room-row-wrap');
  const beforeTop = wrapBefore.getBoundingClientRect().top;
  $W.ktmRoomSettleBegin(rid);
  // Make the room read so it leaves the 안 읽음 section on a NON-force render.
  setDisplayedMessages(msgs => msgs.map(m => (m.room_id === rid && m.from_id === 'w7bota' && !m.delivered) ? Object.assign({}, m, { delivered: true }) : m));
  $W.renderMessengerSidebar();
  // The flip capture schedules ktmRoomListFlipPlay in a microtask; await it so the
  // settle entry is cleared before sampling the re-rendered DOM.
  await Promise.resolve();
  const itemAfter = roomItem(rid);
  const wrapAfter = itemAfter.closest('.ktm-room-row-wrap');
  out.readNow = { hasUnread: itemAfter.classList.contains('has-unread'), settling: itemAfter.classList.contains('is-read-settling'), stateSize: $W.ktmRoomSettleState.size };
  // Two rAFs: the flip play's own rAF has added .ktm-flip-settling and cleared the
  // transform, so the 150ms transition is running by the time this resolves.
  await raf2();
  out.early = { cls: wrapAfter.classList.contains('ktm-flip-settling'), transform: getComputedStyle(wrapAfter).transform };
  await sleep(60);
  out.mid = { cls: wrapAfter.classList.contains('ktm-flip-settling'), transform: getComputedStyle(wrapAfter).transform };
  await sleep(300);
  out.late = { cls: wrapAfter.classList.contains('ktm-flip-settling'), transform: getComputedStyle(wrapAfter).transform };
  const afterTop = wrapAfter.getBoundingClientRect().top;
  // Positive distance for the room moving DOWN out of the unread section.
  out.moveDistancePx = Math.round((afterTop - beforeTop) * 10) / 10;
  return out;
})()
"""

_REDUCED_MOTION_JS = _PREAMBLE_JS + r"""
(async () => {
  const out = {};
  document.documentElement.classList.add('reduced-motion');
  try {
    openDialogAndRender('all');
    const rid = '""" + ROOM_A + r"""';
    $W.ktmRoomSettleBegin(rid);
    out.noop = settleSnapshot(rid);
    // CSS probes: animation and FLIP transition are disabled under :root.reduced-motion.
    const probeWrap = document.createElement('div');
    probeWrap.className = 'ktm-room-row-wrap ktm-flip-settling';
    const probeBar = document.createElement('i');
    probeBar.className = 'ktm-read-settle-bar';
    probeWrap.append(probeBar);
    $id('ktmRoomList').append(probeWrap);
    const barCs = getComputedStyle(probeBar);
    const wrapCs = getComputedStyle(probeWrap);
    out.cssDisabled = {
      barAnimationName: barCs.animationName,
      barAnimationDuration: barCs.animationDuration,
      barTransform: barCs.transform,
      flipTransitionDuration: wrapCs.transitionDuration,
    };
    probeWrap.remove();
  } finally {
    document.documentElement.classList.remove('reduced-motion');
  }
  return out;
})()
"""

_HARNESS_JS = r"""
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const chromeBin = process.argv[2];
const baseUrl = process.argv[3];
const scenarios = JSON.parse(process.argv[4]);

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

const BOOT_EXPR = `document.readyState === 'complete' && !!window.__w7Test && typeof window.__w7Test.renderMessengerSidebar === 'function' && typeof window.__w7Test.ktmRoomSettleBegin === 'function' && (() => { try { const d = window.__w7Test.displayed; return !!d && Array.isArray(d.peers) && d.peers.length >= 4; } catch (e) { return false; } })()`;

(async () => {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ktm-w7-cdp-'));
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
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: 1440,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    }, sessionId);

    const results = {};
    for (const sc of scenarios) {
      await cdp.send('Page.navigate', { url: baseUrl + '/' }, sessionId);
      let booted = false;
      // The 2.9MB inline bundle takes a moment to parse; allow up to ~15s.
      for (let i = 0; i < 300; i++) {
        const ready = await cdp.send('Runtime.evaluate', { expression: BOOT_EXPR, returnByValue: true }, sessionId);
        if (ready.result && ready.result.value) { booted = true; break; }
        await new Promise(r => setTimeout(r, 50));
      }
      if (!booted) throw new Error('Scenario ' + sc.name + ': dashboard never booted');
      const steps = sc.steps || [{ eval: sc.expr }];
      let lastValue;
      for (const step of steps) {
        if (step.hover) {
          const selJson = JSON.stringify(step.hover);
          const coordRes = await cdp.send('Runtime.evaluate', {
            expression: `(() => { const el = document.querySelector(${selJson}); if (!el) return null; el.scrollIntoView({ block: 'center' }); const r = el.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`,
            returnByValue: true,
          }, sessionId);
          if (coordRes.exceptionDetails) {
            throw new Error('Scenario ' + sc.name + ' hover failed: ' + JSON.stringify(coordRes.exceptionDetails));
          }
          const coords = coordRes.result && coordRes.result.value;
          if (!coords) throw new Error('Scenario ' + sc.name + ': hover target not found: ' + step.hover);
          await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: coords.x, y: coords.y, button: 'none', pointerType: 'mouse' }, sessionId);
          await new Promise(r => setTimeout(r, step.waitMs || 250));
          continue;
        }
        const evalRes = await cdp.send('Runtime.evaluate', {
          // Direct eval gives each step its own lexical scope so shared `const`
          // helpers in the preamble do not collide across multi-step scenarios.
          expression: '(function () { return eval(' + JSON.stringify(step.eval) + '); })()',
          awaitPromise: true,
          returnByValue: true,
        }, sessionId);
        if (evalRes.exceptionDetails) {
          throw new Error('Scenario ' + sc.name + ' failed: ' + JSON.stringify(evalRes.exceptionDetails));
        }
        lastValue = evalRes.result.value;
      }
      results[sc.name] = lastValue;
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


class UnreadSettlingStaticHygieneTests(unittest.TestCase):
    """UI Gate hygiene for the W7 two-stage settling motion sources."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.visuals = VISUALS_JS.read_text(encoding="utf-8")
        cls.controls = CONTROLS_JS.read_text(encoding="utf-8")
        cls.core = CORE_JS.read_text(encoding="utf-8")
        css = HYBRID_CSS.read_text(encoding="utf-8")
        marker = css.index("/* --- W7:")
        cls.w7_css = css[marker:]
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_line_caps_and_trailing_newlines(self) -> None:
        for path in TOUCHED_FILES:
            content = path.read_text(encoding="utf-8")
            self.assertTrue(
                content.endswith("\n"),
                f"{path} must end with a trailing newline",
            )
            self.assertLess(
                content.count("\n"),
                2500,
                f"{path} must stay under 2,500 lines (UI Gate cap)",
            )

    def test_w7_sections_have_no_innerhtml_and_no_em_dash(self) -> None:
        marker = self.visuals.index("// --- W7:")
        w7_js = self.visuals[marker:]
        self.assertIn("ktmRoomSettleBegin", w7_js)
        self.assertIn("ktmRoomListFlipCapture", w7_js)
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
            self.assertNotIn(forbidden, w7_js, f"W7 section of 35-messenger-visuals.js must not use {forbidden}")
        self.assertNotIn("\u2014", w7_js, "W7 JS section must not contain U+2014 em dashes")
        self.assertNotIn("innerHTML", self.w7_css, "W7 CSS section must not use innerHTML")
        self.assertNotIn("\u2014", self.w7_css, "W7 CSS section must not contain U+2014 em dashes")

    def test_gate1_contract_constants_present(self) -> None:
        # Stage 1: pill + 1800ms scaleX(1->0) bar, 4s timeout cleanup, regrowth guard.
        self.assertIn(".ktm-room-item.is-read-settling{opacity:.75}", self.w7_css)
        self.assertIn(".ktm-read-settle-pill{", self.w7_css)
        # Light-theme contrast hardening keeps opacity .75 while darkening the
        # settling text/pill foregrounds.
        self.assertIn(
            ':root[data-theme="light"] .ktm-room-item.is-read-settling .ktm-room-time,\n'
            ':root[data-theme="light"] .ktm-room-item.is-read-settling .ktm-room-prev{color:var(--text)}',
            self.w7_css,
        )
        self.assertIn(
            ':root[data-theme="light"] .ktm-room-item.is-read-settling .ktm-read-settle-pill{color:var(--text)}',
            self.w7_css,
        )
        self.assertIn(
            '.ktm-room-item.is-read-settling.active .ktm-room-time,\n'
            '.ktm-room-item.is-read-settling.active .ktm-room-prev{color:var(--text)}',
            self.w7_css,
        )
        self.assertIn(".ktm-read-settle-bar{", self.w7_css)
        self.assertIn("animation:ktmReadSettleBar 1800ms linear forwards", self.w7_css)
        self.assertIn("@keyframes ktmReadSettleBar{from{transform:scaleX(1)}to{transform:scaleX(0)}}", self.w7_css)
        self.assertIn("const KTM_ROOM_SETTLE_TIMEOUT_MS = 4000;", self.visuals)
        # Unread regrowth guard compares the exact live unread count against the count
        # captured when settling started.
        self.assertIn("nextCount > entry.unreadCount", self.visuals)
        # Stage 2 FLIP: forced reflow flush + 150ms transition.
        self.assertIn("void list.offsetWidth;", self.visuals)
        self.assertIn("const KTM_ROOM_FLIP_DURATION_MS = 150;", self.visuals)
        self.assertIn(".ktm-room-row-wrap.ktm-flip-settling{transition:transform 150ms cubic-bezier(.22,1,.36,1)", self.w7_css)
        # reduced-motion skip (both matchMedia and the root class) + CSS kill switches.
        self.assertIn("prefers-reduced-motion: reduce", self.visuals)
        self.assertIn("classList.contains('reduced-motion')", self.visuals)
        self.assertIn("@media (prefers-reduced-motion:reduce){.ktm-read-settle-bar{animation:none", self.w7_css)
        self.assertIn(":root.reduced-motion .ktm-room-row-wrap.ktm-flip-settling{transition:none}", self.w7_css)
        # Production hooks: read-on-leave starts settling; every real sidebar render
        # captures FLIP positions before the list rebuild.
        self.assertIn("if (typeof ktmRoomSettleBegin === 'function') ktmRoomSettleBegin(roomId);", self.core)
        self.assertIn("if (typeof ktmRoomListFlipCapture === 'function') ktmRoomListFlipCapture();", self.controls)

    def test_dashboard_html_carries_w7_symbols_and_css(self) -> None:
        for symbol in (
            "ktmRoomSettleBegin",
            "ktmRoomListFlipCapture",
            "ktmRoomSettleState",
            "ktmReadSettleBar",
            "ktm-read-settle-pill",
            "ktm-read-settle-bar",
            "is-read-settling",
            "ktm-flip-settling",
            "opacity:.75",
            "1800ms",
            "150ms",
            "KTM_ROOM_SETTLE_TIMEOUT_MS = 4000",
            ":root.reduced-motion .ktm-read-settle-bar{animation:none",
        ):
            self.assertIn(symbol, self.html, f"dashboard.html is missing W7 symbol {symbol!r}")


class UnreadSettlingMotionBrowserTests(unittest.TestCase):
    """Real headless Chrome behavior of the 2-stage settling motion."""

    @classmethod
    def setUpClass(cls) -> None:
        chrome = _find_chrome_binary()
        node = shutil.which("node")
        if chrome is None or node is None:
            reason = f"Headless unread settling tests skipped (chrome={chrome!r}, node={node!r})"
            print(reason)
            raise unittest.SkipTest(reason)

        cls.fixtures = _make_fixture_data()
        cls.stop_event = threading.Event()
        handler = _make_handler(cls.fixtures, cls.stop_event)
        cls.server = _QuietThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, name="w7-settling-http", daemon=True)
        cls.server_thread.start()
        cls.base_url = "http://127.0.0.1:%d" % cls.server.server_address[1]

        scenarios = [
            {"name": "stage1_all", "expr": _STAGE1_ALL_JS},
            {"name": "stage1_unread", "expr": _STAGE1_UNREAD_JS},
            {"name": "regrowth", "expr": _REGROWTH_JS},
            {"name": "flip", "expr": _FLIP_JS},
            {"name": "reduced_motion", "expr": _REDUCED_MOTION_JS},
            {"name": "settling_hover", "steps": [
                {"eval": _SETTLING_HOVER_SETUP_JS},
                {"hover": f'#ktmRoomList .ktm-room-item[data-room-id="{ROOM_A}"]', "waitMs": 250},
                {"eval": _SETTLING_HOVER_SAMPLE_JS},
            ]},
        ]

        with tempfile.TemporaryDirectory(prefix="ktm_w7_") as tmp:
            js_path = Path(tmp) / "run_w7_cdp.js"
            js_path.write_text(_HARNESS_JS, encoding="utf-8")
            proc = subprocess.run(
                [node, str(js_path), chrome, cls.base_url, json.dumps(scenarios)],
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
        if proc.returncode != 0:
            raise AssertionError(
                f"Headless Chrome CDP W7 harness failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        cls.results = json.loads(proc.stdout)

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "server", None):
            cls.stop_event.set()
            cls.server.shutdown()
            cls.server.server_close()

    # ----- helpers -----

    def _contrast_from_rgb(self, fg: list, bg: list) -> float:
        def lin(c: float) -> float:
            c = c / 255.0
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        def lum(rgb) -> float:
            return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2])

        l1, l2 = lum(fg), lum(bg)
        return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)

    def _assert_stage1_visuals(self, snap: dict, label: str) -> None:
        self.assertTrue(snap["settling"], f"{label}: .is-read-settling missing on the room row")
        self.assertEqual(snap["opacity"], "0.75", f"{label}: settling opacity must compute to 0.75")
        self.assertTrue(snap["pill"], f"{label}: .ktm-read-settle-pill missing")
        self.assertIn(snap["pillText"], ("✓ 읽음", "✓ Read"), f"{label}: pill text is {snap['pillText']!r}")
        self.assertIn(snap["pillDisplay"], ("flex", "inline-flex"), f"{label}: pill must be a visible flex box")
        self.assertGreater(snap["pillWidth"], 8.0, f"{label}: pill collapsed to zero width")
        self.assertTrue(snap["bar"], f"{label}: .ktm-read-settle-bar missing in the row wrap")
        anim = snap["barAnimation"]
        self.assertEqual(anim["name"], "ktmReadSettleBar", f"{label}: bar animation name is {anim['name']!r}")
        self.assertEqual(anim["duration"], "1.8s", f"{label}: bar animation duration must be 1800ms")
        self.assertEqual(anim["fillMode"], "forwards", f"{label}: bar animation must fill forwards")
        self.assertEqual(anim["timing"], "linear", f"{label}: bar animation must run linearly")
        self.assertEqual(snap["dotDisplay"], "none", f"{label}: .unread-dot must be display:none while settling")

    def _assert_stage1_contrast(self, measured: dict, label: str) -> None:
        self.assertIsNotNone(measured, f"{label}: contrast was not measured")
        for key, name in (
            ("pill", ".ktm-read-settle-pill"),
            ("time", ".ktm-room-time"),
            ("prev", ".ktm-room-prev"),
        ):
            entry = measured.get(key) if isinstance(measured, dict) else None
            self.assertIsNotNone(entry, f"{label}: {name} contrast was not measured")
            # The measurement must include the settling row's ancestor opacity
            # (0.75), otherwise it overstates contrast.
            self.assertAlmostEqual(
                entry["opacity"],
                0.75,
                places=3,
                msg=f"{label}: {name} effective opacity must composite the settling row's 0.75",
            )
            self.assertGreaterEqual(
                entry["ratio"],
                4.5,
                f"{label}: {name} effective WCAG AA contrast {entry['ratio']} < 4.5 "
                f"(fg={entry['fg']} bg={entry['bg']} opacity={entry['opacity']})",
            )
            recomputed = self._contrast_from_rgb(entry["fg"], entry["bg"])
            self.assertGreaterEqual(
                round(recomputed, 3),
                4.5,
                f"{label}: recomputed {name} contrast {recomputed:.3f} < 4.5 "
                f"(fg={entry['fg']} bg={entry['bg']})",
            )

    # ----- tests -----

    def test_1_stage1_settling_all_filter_dark_and_light(self) -> None:
        r = self.results["stage1_all"]
        self.assertTrue(r["before"]["hasUnread"], "room A must start with has-unread")
        self.assertNotEqual(r["before"]["dotDisplay"], "none", "unread dot must be visible before settling")
        self.assertEqual(r["before"]["dotText"], "2")
        self.assertFalse(r["before"]["settling"], "no settling before ktmRoomSettleBegin")
        self._assert_stage1_visuals(r["after"], "all/dark")
        self.assertEqual(r["stateEntry"], 1, "one settle entry must be tracked")
        self.assertEqual(r["after"]["dotText"], "2", "dot text is untouched while hidden")
        for theme in ("dark", "light"):
            for state in ("hasUnread", "active"):
                self._assert_stage1_contrast(r["contrasts"][theme][state], f"all/{theme}/{state}")
        # Stage 1 visuals survive a non-force re-render while still unread ('all' view).
        self._assert_stage1_visuals(r["survive"], "all/survive")
        self.assertEqual(r["survive"]["stateSize"], 1, "settle entry must survive the re-render")
        self.assertLess(
            r["surviveBarDelayMs"],
            0.0,
            f"re-applied bar must carry a negative animation-delay to continue elapsed time, got {r['surviveBarDelayMs']}",
        )
        # The 150ms FLIP transition exists when motion is allowed.
        self.assertEqual(r["flipTransition"]["property"], "transform")
        self.assertEqual(r["flipTransition"]["duration"], "0.15s")

    def test_2_stage1_settling_unread_filter_view(self) -> None:
        r = self.results["stage1_unread"]
        self.assertEqual(
            set(r["rowsInUnreadOnlyView"]),
            {ROOM_A, ROOM_B, ROOM_C},
            "unread filter view must list only the three unread rooms",
        )
        self._assert_stage1_visuals(r["after"], "unread/dark")
        for theme in ("dark", "light"):
            for state in ("hasUnread", "active"):
                self._assert_stage1_contrast(r["contrasts"][theme][state], f"unread/{theme}/{state}")
        # Survival inside the 'unread' filter view.
        self._assert_stage1_visuals(r["survive"], "unread/survive")
        self.assertEqual(r["survive"]["stateSize"], 1)

    def test_3_unread_regrowth_guard_cancels_settling(self) -> None:
        r = self.results["regrowth"]
        self._assert_stage1_visuals(r["during"], "regrowth/all/during")
        after = r["afterRegrowth"]
        self.assertFalse(after["settling"], "'all' view: regrowth must remove .is-read-settling")
        self.assertFalse(after["pill"], "'all' view: regrowth must remove the settle pill")
        self.assertFalse(after["bar"], "'all' view: regrowth must remove the settle bar")
        self.assertEqual(after["stateSize"], 0, "'all' view: regrowth must drop the settle entry")
        self.assertNotEqual(after["dotDisplay"], "none", "'all' view: .unread-dot must be visible again")
        self.assertEqual(after["dotText"], "3", "'all' view: dot must show the regrown unread count")
        # Same guard in the 'unread' filter view.
        self._assert_stage1_visuals(r["duringUnreadView"], "regrowth/unread/during")
        after2 = r["afterRegrowthUnreadView"]
        self.assertFalse(after2["settling"], "'unread' view: regrowth must remove .is-read-settling")
        self.assertFalse(after2["pill"], "'unread' view: regrowth must remove the settle pill")
        self.assertFalse(after2["bar"], "'unread' view: regrowth must remove the settle bar")
        self.assertEqual(after2["stateSize"], 0)
        self.assertNotEqual(after2["dotDisplay"], "none", "'unread' view: .unread-dot must be visible again")
        self.assertEqual(after2["dotText"], "4")

    def test_4_stage2_flip_motion_on_non_force_render(self) -> None:
        r = self.results["flip"]
        self.assertFalse(r["readNow"]["hasUnread"], "room A must be read after marking messages delivered")
        self.assertFalse(r["readNow"]["settling"], "fresh DOM after re-render must not carry settling artifacts")
        self.assertEqual(r["readNow"]["stateSize"], 0, "settled room must clear the settle entry")
        self.assertGreaterEqual(
            r["moveDistancePx"],
            60.0,
            f"room must move down out of the 안 읽음 section by a real distance, moved {r['moveDistancePx']}px",
        )
        # Mid-transition (~60ms into the 150ms run): non-identity matrix with real translateY.
        matrix_re = re.compile(r"^matrix\(([^)]+)\)$")
        mid = r["mid"]
        self.assertTrue(mid["cls"], "wrap must carry .ktm-flip-settling mid-transition")
        m = matrix_re.match(mid["transform"])
        self.assertIsNotNone(
            m,
            f"mid-transition transform must be a matrix(...), got {mid['transform']!r}",
        )
        ty = float(m.group(1).split(",")[-1])
        self.assertGreater(
            abs(ty),
            0.5,
            f"mid-transition translateY must be non-zero, got {ty}",
        )
        # Early sample (right after the flip rAF) must also be mid-flight or at the
        # pre-transform offset; either way a non-identity matrix.
        early = r["early"]
        self.assertTrue(early["cls"], "wrap must carry .ktm-flip-settling right after the flip rAF")
        m2 = matrix_re.match(early["transform"])
        self.assertIsNotNone(
            m2,
            f"early transform must be a matrix(...), got {early['transform']!r}",
        )
        ty_early = float(m2.group(1).split(",")[-1])
        self.assertGreater(
            max(abs(ty), abs(ty_early)),
            8.0,
            f"FLIP must animate a visible distance (early ty={ty_early}, mid ty={ty})",
        )
        # After ~390ms the transition is cleaned up: class removed, identity transform.
        late = r["late"]
        self.assertFalse(late["cls"], ".ktm-flip-settling must be removed after the transition window")
        if late["transform"] == "none":
            pass
        else:
            m3 = matrix_re.match(late["transform"])
            self.assertIsNotNone(m3, f"late transform must be identity or none, got {late['transform']!r}")
            vals = [float(v) for v in m3.group(1).split(",")]
            self.assertEqual(vals, [1.0, 0.0, 0.0, 1.0, 0.0, 0.0], f"late transform must be the identity matrix, got {late['transform']!r}")

    def test_6_settling_hover_contrast_all_states(self) -> None:
        r = self.results["settling_hover"]
        setup = r["setup"]
        self.assertIsNotNone(setup, "hover scenario setup was not recorded")
        self.assertTrue(setup["settling"], "hover scenario row must stay settling")
        self.assertEqual(setup["opacity"], "0.75", "hover scenario row must carry opacity 0.75")
        self.assertTrue(r["hoverActiveBefore"], "pointer must hover the settling row for :hover sampling")
        self.assertTrue(r["hoverActiveAfter"], "hover must remain while theme and active states settle")
        for theme in ("dark", "light"):
            for state in ("hasUnreadHover", "activeHover"):
                self._assert_stage1_contrast(
                    r["contrasts"][theme][state],
                    f"hover/{theme}/{state}",
                )

    def test_5_reduced_motion_is_a_full_noop(self) -> None:
        r = self.results["reduced_motion"]
        noop = r["noop"]
        self.assertFalse(noop["settling"], "reduced-motion: ktmRoomSettleBegin must be a no-op")
        self.assertFalse(noop["pill"], "reduced-motion: no settle pill")
        self.assertFalse(noop["bar"], "reduced-motion: no settle bar")
        self.assertEqual(noop["stateSize"], 0, "reduced-motion: no settle state may be tracked")
        self.assertNotEqual(noop["dotDisplay"], "none", "reduced-motion: .unread-dot stays visible")
        css = r["cssDisabled"]
        self.assertEqual(css["barAnimationName"], "none", "reduced-motion CSS must disable the settle bar animation")
        # 20-ux-r1-r10.css reduces animation/transition durations to 0.01ms (!important),
        # which Chrome computes as ~1e-05s instead of literal 0s.
        for label, value in (
            ("barAnimationDuration", css["barAnimationDuration"]),
            ("flipTransitionDuration", css["flipTransitionDuration"]),
        ):
            durations = [part.strip() for part in str(value).split(",") if part.strip()]
            self.assertTrue(
                durations and all(d.endswith("s") and float(d[:-1]) <= 0.001 for d in durations),
                f"reduced-motion CSS must effectively zero {label}, got {value!r}",
            )
        m = re.match(r"^matrix\(([^)]+)\)$", css["barTransform"])
        self.assertIsNotNone(m, f"reduced-motion bar transform must be a collapsed matrix, got {css['barTransform']!r}")
        self.assertEqual(
            float(m.group(1).split(",")[0]),
            0.0,
            f"reduced-motion bar must rest at scaleX(0), got {css['barTransform']!r}",
        )


if __name__ == "__main__":
    unittest.main()
