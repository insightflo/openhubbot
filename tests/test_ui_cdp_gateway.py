import base64
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
DASHBOARD_PATH = os.path.join(ROOT, 'dashboard.html')
BOT_A = 'bot-alpha'
BOT_B = 'bot-beta'
BOT_A_ALIAS = 'AlphaBot'
BOT_B_ALIAS = 'BetaBot'
CHAT_ROOM = 'direct:' + BOT_A
FAILED_TEXT = 'This intentionally long gateway probe message is forced to fail so the retry and discard controls render.'
assert len(FAILED_TEXT) >= 80


FD_TRAMPOLINE = r"""
import os
import sys

r_in = int(sys.argv[1])
w_out = int(sys.argv[2])
argv = sys.argv[3:]


def dup_high(fd):
    holders = []
    while True:
        new_fd = os.dup(fd)
        if new_fd > 4:
            for holder in holders:
                os.close(holder)
            return new_fd
        holders.append(new_fd)


tmp_r = dup_high(r_in)
tmp_w = dup_high(w_out)
os.dup2(tmp_r, 3)
os.dup2(tmp_w, 4)
os.set_inheritable(3, True)
os.set_inheritable(4, True)
for fd in {r_in, w_out, tmp_r, tmp_w}:
    if fd > 4:
        try:
            os.close(fd)
        except OSError:
            pass
os.execv(argv[0], argv)
"""


def utc_iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def make_fixture_data():
    now = datetime.now(timezone.utc)
    kst = timezone(timedelta(hours=9))
    now_kst = now.astimezone(kst)

    def inside_today(dt):
        return dt.astimezone(kst).date() == now_kst.date()

    start1 = now + timedelta(minutes=25)
    if not inside_today(start1 + timedelta(minutes=120)):
        start1 = now - timedelta(minutes=105)
    if not inside_today(start1):
        start1 = now_kst.replace(hour=12, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    start2 = start1 + timedelta(minutes=30)
    start3 = start1 + timedelta(minutes=75)

    peers = [
        {'id': 'me', 'role': 'human', 'alias': '나', 'status': 'online', 'last_seen': utc_iso(now)},
        {'id': BOT_A, 'role': 'bot', 'alias': BOT_A_ALIAS, 'status': 'online', 'last_seen': utc_iso(now)},
        {'id': BOT_B, 'role': 'bot', 'alias': BOT_B_ALIAS, 'status': 'online', 'last_seen': utc_iso(now)},
    ]
    messages = [
        {
            'id': 11,
            'from_id': 'me',
            'to_id': BOT_A,
            'text': 'Please inspect the gateway rendering contract with a deliberately long first outgoing message body.',
            'sent_at': utc_iso(now - timedelta(minutes=5)),
            'delivered': True,
            'replied_at': None,
            'room_id': CHAT_ROOM,
        },
        {
            'id': 12,
            'from_id': 'me',
            'to_id': BOT_A,
            'text': 'Control outgoing bubble with enough text to exercise wrapping and bubble geometry in the narrow viewport.',
            'sent_at': utc_iso(now - timedelta(minutes=4)),
            'delivered': True,
            'replied_at': utc_iso(now - timedelta(minutes=3, seconds=30)),
            'room_id': CHAT_ROOM,
        },
        {
            'id': 13,
            'from_id': BOT_A,
            'to_id': 'me',
            'text': 'Incoming reply bubble with a reasonably long line so the mobile vertical crushing regression remains visible.',
            'sent_at': utc_iso(now - timedelta(minutes=3)),
            'delivered': True,
            'replied_at': None,
            'room_id': CHAT_ROOM,
        },
    ]
    tasks = [
        {'id': 101, 'title': 'Gateway linked task', 'description': 'Linked to one schedule row.', 'status': 'in_progress', 'priority': 'high', 'assignees': [BOT_A], 'owner_id': 'me', 'created_at': utc_iso(now - timedelta(hours=2)), 'updated_at': utc_iso(now - timedelta(minutes=10))},
        {'id': 102, 'title': 'Review queued evidence', 'description': 'Review task fixture.', 'status': 'review', 'priority': 'normal', 'assignees': [BOT_B], 'owner_id': 'me', 'created_at': utc_iso(now - timedelta(hours=3)), 'updated_at': utc_iso(now - timedelta(minutes=12))},
        {'id': 103, 'title': 'Queued follow-up', 'description': 'Queued task fixture.', 'status': 'queued', 'priority': 'normal', 'assignees': [BOT_A], 'owner_id': 'me', 'created_at': utc_iso(now - timedelta(hours=4)), 'updated_at': utc_iso(now - timedelta(minutes=14))},
        {'id': 104, 'title': 'Second review evidence', 'description': 'Second review task fixture.', 'status': 'review', 'priority': 'low', 'assignees': [BOT_B], 'owner_id': 'me', 'created_at': utc_iso(now - timedelta(hours=5)), 'updated_at': utc_iso(now - timedelta(minutes=16))},
    ]
    schedules = [
        {'id': 501, 'bot_id': BOT_A, 'title': 'Overlapping alpha block', 'scheduled_at': utc_iso(start1), 'duration_min': 60, 'status': 'pending', 'task_id': 101},
        {'id': 502, 'bot_id': BOT_A, 'title': 'Overlap partner', 'scheduled_at': utc_iso(start2), 'duration_min': 60, 'status': 'pending'},
        {'id': 503, 'bot_id': BOT_B, 'title': 'Beta independent block', 'scheduled_at': utc_iso(start3), 'duration_min': 45, 'status': 'done'},
    ]
    approvals = [
        {'id': 301, 'status': 'pending', 'title': 'Deploy approval', 'summary': 'Approve the staged gateway deployment after checking the evidence.', 'requester_id': BOT_A, 'created_at': utc_iso(now - timedelta(minutes=8))},
        {'id': 302, 'status': 'pending', 'title': 'Choose rollout path', 'summary': 'Pick one rollout strategy for the next hub release.', 'options': ['Canary first', 'Full rollout', 'Hold release'], 'requester_id': BOT_B, 'created_at': utc_iso(now - timedelta(minutes=7))},
    ]
    counts = {'total': len(schedules), 'pending': 2, 'done': 1, 'hold': 0, 'deferred': 0}
    return {
        'created_at': now,
        'peers': peers,
        'messages': messages,
        'tasks': tasks,
        'schedules': schedules,
        'approvals': approvals,
        'schedule_counts': counts,
    }


def make_handler(fixtures, stop_event):
    dashboard_bytes = open(DASHBOARD_PATH, 'rb').read()

    class GatewayHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            path = urlparse(self.path).path
            if path == '/api/messages':
                length = int(self.headers.get('Content-Length') or 0)
                if length:
                    self.rfile.read(length)
                self._json({'error': 'gateway_forced_failure'}, status=500)
                return
            self._json({'error': 'not_found'}, status=404)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if path == '/':
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(dashboard_bytes)))
                self.end_headers()
                self.wfile.write(dashboard_bytes)
                return
            if path == '/api/stream':
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Cache-Control', 'no-cache')
                self.send_header('Connection', 'keep-alive')
                self.end_headers()
                try:
                    self.wfile.write(b': ok\n\n')
                    self.wfile.flush()
                    while not stop_event.is_set():
                        time.sleep(0.5)
                        self.wfile.write(b': ping\n\n')
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
                return
            if path == '/api/snapshot':
                now = datetime.now(timezone.utc)
                self._json({
                    'peers': fixtures['peers'],
                    'recent_messages': fixtures['messages'],
                    'tasks': fixtures['tasks'],
                    'approvals': fixtures['approvals'],
                    'rooms': [],
                    'topology_edges': [],
                    'schedules_summary': {
                        'total': len(fixtures['schedules']),
                        'pending': 2,
                        'done': 1,
                        'hold': 0,
                        'deferred': 0,
                        'updated_at': utc_iso(now),
                    },
                })
                return
            if path == '/api/messages':
                room = (query.get('room_id') or [''])[0]
                rows = [m for m in fixtures['messages'] if not room or m.get('room_id') == room]
                rows = sorted(rows, key=lambda m: int(m['id']), reverse=True)
                limit = int((query.get('limit') or ['50'])[0])
                self._json({'messages': rows[:limit], 'has_more': False, 'next_before_id': None})
                return
            if path == '/api/schedules':
                rows = list(fixtures['schedules'])
                from_raw = (query.get('from') or [''])[0]
                to_raw = (query.get('to') or [''])[0]
                status = (query.get('status') or [''])[0]

                def parse_iso(raw):
                    if not raw:
                        return None
                    return datetime.fromisoformat(raw.replace('Z', '+00:00'))

                def row_time(row):
                    return datetime.fromisoformat(row['scheduled_at'].replace('Z', '+00:00'))

                if from_raw:
                    start = parse_iso(from_raw)
                    rows = [r for r in rows if row_time(r) >= start]
                if to_raw:
                    end = parse_iso(to_raw)
                    rows = [r for r in rows if row_time(r) < end]
                if status:
                    rows = [r for r in rows if r.get('status') == status]
                counts = {'total': len(rows), 'pending': 0, 'done': 0, 'hold': 0, 'deferred': 0}
                for row in rows:
                    key = row.get('status') if row.get('status') in ('pending', 'done', 'hold', 'deferred') else 'pending'
                    counts[key] += 1
                bots = [
                    {'id': BOT_A, 'alias': BOT_A_ALIAS, 'online': True, 'status': 'online', 'role': 'bot'},
                    {'id': BOT_B, 'alias': BOT_B_ALIAS, 'online': True, 'status': 'online', 'role': 'bot'},
                ]
                self._json({
                    'ok': True,
                    'schedules': sorted(rows, key=lambda r: (r['scheduled_at'], r['id'])),
                    'has_more': False,
                    'next_cursor': None,
                    'counts': counts,
                    'bots': bots,
                    'themes': [],
                    'timezone': 'Asia/Seoul',
                })
                return
            if path == '/api/inbox':
                decide = fixtures['approvals']
                self._json({
                    'counts': {'decide': len(decide), 'unblock': 0, 'respond': 0, 'activity': 0, 'total_action': len(decide)},
                    'decide': decide,
                    'unblock': [],
                    'respond': [],
                    'activity': [],
                    'generated_at': utc_iso(datetime.now(timezone.utc)),
                })
                return
            self._json({'error': 'not_found'}, status=404)

    return GatewayHandler


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


class CDPError(RuntimeError):
    pass


class PipeCDP:
    def __init__(self, proc, read_fd, write_fd, stderr_tail):
        self.proc = proc
        self.read_fd = read_fd
        self.write_fd = write_fd
        self.stderr_tail = stderr_tail
        self.next_id = 0
        self.send_lock = threading.Lock()
        self.responses = {}
        self.cond = threading.Condition()
        self.reader_error = None
        self.alive = True
        self.thread = threading.Thread(target=self._reader, name='cdp-pipe-reader', daemon=True)
        self.thread.start()

    def _reader(self):
        buf = b''
        try:
            while self.alive:
                try:
                    chunk = os.read(self.read_fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b'\0' in buf:
                    raw, buf = buf.split(b'\0', 1)
                    if not raw:
                        continue
                    try:
                        msg = json.loads(raw.decode('utf-8'))
                    except Exception:
                        continue
                    if 'id' in msg:
                        with self.cond:
                            self.responses[int(msg['id'])] = msg
                            self.cond.notify_all()
        except Exception as exc:
            self.reader_error = exc
        finally:
            with self.cond:
                self.alive = False
                self.cond.notify_all()

    def command(self, method, params=None, session_id=None, timeout=15):
        with self.send_lock:
            self.next_id += 1
            msg_id = self.next_id
            msg = {'id': msg_id, 'method': method, 'params': params or {}}
            if session_id:
                msg['sessionId'] = session_id
            raw = json.dumps(msg, separators=(',', ':')).encode('utf-8') + b'\0'
            try:
                os.write(self.write_fd, raw)
            except OSError as exc:
                raise CDPError('CDP pipe write failed: %s; chrome stderr tail: %s' % (exc, self.stderr_tail())) from exc
        deadline = time.monotonic() + timeout
        with self.cond:
            while msg_id not in self.responses:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise CDPError('CDP command timed out: %s; chrome stderr tail: %s' % (method, self.stderr_tail()))
                if not self.alive:
                    raise CDPError('CDP reader stopped during %s: %r; chrome stderr tail: %s' % (method, self.reader_error, self.stderr_tail()))
                self.cond.wait(min(remaining, 0.5))
            msg = self.responses.pop(msg_id)
        if 'error' in msg:
            raise CDPError('%s failed: %s' % (method, msg['error']))
        return msg.get('result') or {}

    def evaluate(self, session_id, expression, timeout=15):
        result = self.command('Runtime.evaluate', {
            'expression': expression,
            'returnByValue': True,
            'awaitPromise': True,
            'userGesture': True,
        }, session_id=session_id, timeout=timeout)
        if 'exceptionDetails' in result:
            detail = result['exceptionDetails']
            text = detail.get('text', 'evaluation failed')
            exc = detail.get('exception') or {}
            if exc.get('description'):
                text += ': ' + exc['description']
            raise CDPError('Runtime.evaluate exception: ' + text)
        return (result.get('result') or {}).get('value')


def discover_binary(env_names, path_candidates, command_names):
    for name in env_names:
        value = os.environ.get(name)
        if value and os.path.exists(value):
            return value
    for candidate in path_candidates:
        if os.path.exists(candidate):
            return candidate
    for command in command_names:
        found = shutil.which(command)
        if found:
            return found
    return None


def ci_truthy():
    return os.environ.get('CI', '').strip().lower() in {'1', 'true', 'yes', 'on'}


HELPERS_JS = r'''
function px(v) { return Math.round((Number(v) || 0) * 100) / 100; }
function nextFrame() { return new Promise(resolve => requestAnimationFrame(() => resolve())); }
function rectObj(el) {
  const r = el && el.getBoundingClientRect ? el.getBoundingClientRect() : null;
  return r ? {left:px(r.left), right:px(r.right), top:px(r.top), bottom:px(r.bottom), width:px(r.width), height:px(r.height), x:px(r.x), y:px(r.y)} : null;
}
function describe(el) {
  if (!el) return 'null';
  const bits = [el.tagName ? el.tagName.toLowerCase() : 'node'];
  if (el.id) bits.push('#' + el.id);
  if (el.className && typeof el.className === 'string') bits.push('.' + el.className.trim().split(/\s+/).slice(0,3).join('.'));
  return bits.join('');
}
function visibleTarget(el) {
  if (!el || !el.getClientRects || el.getClientRects().length === 0) return false;
  const r = el.getBoundingClientRect();
  if (!(r.width > 0 && r.height > 0)) return false;
  const cs = getComputedStyle(el);
  if (cs.visibility === 'hidden' || cs.pointerEvents === 'none') return false;
  for (let node = el; node; node = node.parentElement) {
    if (getComputedStyle(node).opacity === '0') return false;
  }
  return true;
}
function overlapArea(a, b) {
  if (!a || !b) return 0;
  const w = Math.min(a.right, b.right) - Math.max(a.left, b.left);
  const h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
  return (w > 0.5 && h > 0.5) ? w * h : 0;
}
function insideRect(inner, outer, eps = 1) {
  return inner.left >= outer.left - eps && inner.right <= outer.right + eps && inner.top >= outer.top - eps && inner.bottom <= outer.bottom + eps;
}
function nearestScrollContainer(el) {
  for (let node = el ? el.parentElement : null; node; node = node.parentElement) {
    const cs = getComputedStyle(node);
    const scrollable = /(auto|scroll|overlay)/.test(cs.overflowX + ' ' + cs.overflowY);
    if (scrollable && (node.scrollWidth > node.clientWidth + 1 || node.scrollHeight > node.clientHeight + 1)) return node;
  }
  return null;
}
async function hitTest(el) {
  el.scrollIntoView({block:'center', inline:'nearest'});
  await nextFrame();
  const r = el.getBoundingClientRect();
  const rr = rectObj(el);
  const cx = r.left + r.width / 2;
  const cy = r.top + r.height / 2;
  const hit = document.elementFromPoint(cx, cy);
  const hitOk = Boolean(hit && (hit === el || el.contains(hit)));
  const clientWidth = document.documentElement.clientWidth;
  const inX = r.left >= -0.5 && r.right <= clientWidth + 0.5;
  const container = nearestScrollContainer(el);
  let inContainer = true;
  if (container) inContainer = insideRect(r, container.getBoundingClientRect(), 1);
  const reasons = [];
  if (!hitOk) reasons.push('covered-by-' + describe(hit));
  if (!inX) reasons.push('outside-viewport-x');
  if (!inContainer) reasons.push('outside-scroll-container');
  return {ok: hitOk && inX && inContainer, hitOk, inX, inContainer, reasons, rect: rr, hit: describe(hit), target: describe(el), cx:px(cx), cy:px(cy)};
}
function circleRectGap(cx, cy, radius, rect) {
  const nx = Math.max(rect.left, Math.min(cx, rect.right));
  const ny = Math.max(rect.top, Math.min(cy, rect.bottom));
  return Math.hypot(cx - nx, cy - ny) - radius;
}
function isAncestorPair(a, b) {
  return a.contains(b) || b.contains(a);
}
function wcagFailures(elements) {
  const failures = [];
  const items = elements.filter(visibleTarget).map(el => ({el, rect: el.getBoundingClientRect()}));
  for (let i = 0; i < items.length; i++) {
    const a = items[i];
    if (a.rect.width >= 24 && a.rect.height >= 24) continue;
    const ax = a.rect.left + a.rect.width / 2;
    const ay = a.rect.top + a.rect.height / 2;
    for (let j = 0; j < items.length; j++) {
      if (i === j) continue;
      const b = items[j];
      if (isAncestorPair(a.el, b.el)) continue;
      const rectGap = circleRectGap(ax, ay, 12, b.rect);
      const bx = b.rect.left + b.rect.width / 2;
      const by = b.rect.top + b.rect.height / 2;
      const centerGap = Math.hypot(ax - bx, ay - by) - 24;
      const bSmall = !(b.rect.width >= 24 && b.rect.height >= 24);
      if (rectGap < -0.01 || (bSmall && centerGap < -0.01)) {
        failures.push(describe(a.el) + ' undersized circle intersects ' + describe(b.el));
        break;
      }
    }
  }
  return failures;
}
function overlapFailures(elements) {
  const failures = [];
  const items = elements.filter(visibleTarget);
  for (let i = 0; i < items.length; i++) {
    for (let j = i + 1; j < items.length; j++) {
      if (isAncestorPair(items[i], items[j])) continue;
      if (overlapArea(items[i].getBoundingClientRect(), items[j].getBoundingClientRect()) > 0) {
        failures.push(describe(items[i]) + ' overlaps ' + describe(items[j]));
      }
    }
  }
  return failures;
}
async function auditTargets(elements, label) {
  const visible = [...new Set(elements)].filter(visibleTarget);
  const failures = [];
  const hitFailures = [];
  for (const el of visible) {
    const hit = await hitTest(el);
    if (!hit.ok) {
      const msg = label + ' hit-test ' + describe(el) + ': ' + hit.reasons.join(',');
      failures.push(msg);
      hitFailures.push({target: hit.target, hit: hit.hit, reasons: hit.reasons, rect: hit.rect});
    }
  }
  for (const msg of wcagFailures(visible)) failures.push(label + ' WCAG 2.5.8: ' + msg);
  for (const msg of overlapFailures(visible)) failures.push(label + ' overlap: ' + msg);
  return {count: elements.length, visibleCount: visible.length, failures, hitFailures};
}
function commonMetrics() {
  return {
    clientWidth: document.documentElement.clientWidth,
    outerScrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    bodyScrollWidth: document.body ? document.body.scrollWidth : 0,
  };
}
'''


def js_string(value):
    return json.dumps(value, ensure_ascii=False)


CHAT_REST_JS = HELPERS_JS + r'''
(async () => {
  const metrics = commonMetrics();
  const log = document.getElementById('ktmLog');
  const rows = [...document.querySelectorAll('#ktmLog .kt-row')];
  const failures = [];
  const longBubbles = [...document.querySelectorAll('#ktmLog .kt-bubble')].filter(el => (el.textContent || '').trim().length >= 80).map(el => {
    const r = rectObj(el);
    if (document.documentElement.clientWidth === 360) {
      if (!(r.width >= 150)) failures.push('long bubble width ' + r.width + ' < 150 at 360');
      if (!(r.height <= 260)) failures.push('long bubble height ' + r.height + ' > 260 at 360');
    }
    return r;
  });
  const chipRows = rows.map(row => {
    const bubble = row.querySelector('.kt-bubble[data-msg-id]');
    return bubble ? {msgId: bubble.dataset.msgId, chips: row.querySelectorAll('.kt-react-chip').length} : null;
  }).filter(Boolean);
  for (const row of chipRows) {
    if (row.chips !== 4) failures.push('message ' + row.msgId + ' has ' + row.chips + ' reaction chips');
  }
  const targets = [
    ...document.querySelectorAll('#ktmLog .kt-react-chip'),
    ...document.querySelectorAll('#ktmLog .kt-unans-clear-btn'),
    ...document.querySelectorAll('#ktmLog .kt-opt-btn'),
  ];
  const targetAudit = await auditTargets(targets, 'chat rest');
  failures.push(...targetAudit.failures);
  return {
    ...metrics,
    logClientWidth: log ? log.clientWidth : 0,
    logScrollWidth: log ? log.scrollWidth : 0,
    rowCount: rows.length,
    failedRows: document.querySelectorAll('#ktmLog .kt-row.failed').length,
    retryButtons: document.querySelectorAll('#ktmLog .kt-row.failed .kt-opt-meta .kt-opt-btn.retry').length,
    discardButtons: document.querySelectorAll('#ktmLog .kt-row.failed .kt-opt-meta .kt-opt-btn.discard').length,
    unansweredBadges: document.querySelectorAll('#ktmLog .kt-unans-row .badge.unanswered-pill').length,
    clearButtons: document.querySelectorAll('#ktmLog .kt-unans-row .kt-unans-clear-btn').length,
    longBubbles,
    chipRows,
    targetAudit,
    failures,
  };
})()
'''


CHAT_TARGETS_ONLY_JS = HELPERS_JS + r'''
(async () => {
  const targets = [
    ...document.querySelectorAll('#ktmLog .kt-react-chip'),
    ...document.querySelectorAll('#ktmLog .kt-unans-clear-btn'),
    ...document.querySelectorAll('#ktmLog .kt-opt-btn'),
  ];
  return await auditTargets(targets, 'chat dismissal');
})()
'''


CHAT_REVEALED_JS = HELPERS_JS + r'''
(async rowIndex => {
  const rows = [...document.querySelectorAll('#ktmLog .kt-row')].filter(row => row.querySelector('.kt-bubble-acts .kt-act-btn'));
  const row = rows[rowIndex];
  const failures = [];
  if (!row) return {failures: ['missing reveal row ' + rowIndex], acts: [], targetAudit: {failures: []}, bar: null, opacity: '0'};
  const bar = row.querySelector('.kt-bubble-acts');
  const barRect = rectObj(bar);
  const opacity = bar ? getComputedStyle(bar).opacity : '0';
  for (const sel of ['.kt-unans-row', '.kt-react-row', '.kt-bubble']) {
    const other = row.querySelector(sel);
    if (other && bar && overlapArea(bar.getBoundingClientRect(), other.getBoundingClientRect()) > 0) {
      failures.push('revealed bar overlaps same-row ' + sel);
    }
  }
  const acts = [...row.querySelectorAll('.kt-act-btn')];
  const actHits = [];
  for (const btn of acts) {
    const hit = await hitTest(btn);
    actHits.push(hit);
    if (!hit.ok) failures.push('revealed act hit-test ' + describe(btn) + ': ' + hit.reasons.join(','));
  }
  const targets = [
    ...row.querySelectorAll('.kt-act-btn'),
    ...row.querySelectorAll('.kt-react-chip'),
    ...row.querySelectorAll('.kt-unans-clear-btn'),
    ...row.querySelectorAll('.kt-opt-btn'),
  ];
  const targetAudit = await auditTargets(targets, 'chat revealed row ' + rowIndex);
  failures.push(...targetAudit.failures);
  return {failures, acts: actHits, targetAudit, bar: barRect, opacity, rowCount: rows.length};
})(%ROW_INDEX%)
'''


BOARD_JS = HELPERS_JS + r'''
(async expectedTasks => {
  const metrics = commonMetrics();
  const failures = [];
  const states = [];
  async function collect(label) {
    await nextFrame();
    const cards = [...document.querySelectorAll('#boardSpace .task-card[data-task-id]')].filter(el => el.getClientRects().length > 0);
    const cardReports = [];
    for (const card of cards) {
      const cr = rectObj(card);
      const chip = card.querySelector('.task-sched-chip');
      const report = {id: card.dataset.taskId, rect: cr, chip: chip ? rectObj(chip) : null, scheduled: chip ? chip.classList.contains('task-sched-chip--scheduled') : false, unscheduled: chip ? chip.classList.contains('task-sched-chip--unscheduled') : false};
      if (!(cr.width >= 240)) failures.push(label + ' card #' + report.id + ' width ' + cr.width + ' < 240');
      if (!chip) {
        failures.push(label + ' card #' + report.id + ' missing schedule chip');
      } else {
        if (!insideRect(chip.getBoundingClientRect(), card.getBoundingClientRect(), 1)) failures.push(label + ' schedule chip outside card #' + report.id);
        for (const other of card.querySelectorAll('.task-tag, .task-acts button')) {
          if (other !== chip && overlapArea(chip.getBoundingClientRect(), other.getBoundingClientRect()) > 0) {
            failures.push(label + ' schedule chip overlaps ' + describe(other) + ' in card #' + report.id);
          }
        }
      }
      cardReports.push(report);
    }
    const targets = [
      ...document.querySelectorAll('#boardSpace .task-card .task-acts button'),
      ...document.querySelectorAll('#boardSpace .task-card .task-sched-chip'),
    ];
    const targetAudit = await auditTargets(targets, label + ' board');
    failures.push(...targetAudit.failures);
    states.push({label, cardCount: cards.length, cards: cardReports, targetAudit});
  }
  if (document.documentElement.clientWidth < 761) {
    const tabs = [...document.querySelectorAll('#boardMobileTabs button')];
    for (let i = 0; i < tabs.length; i++) {
      const label = 'mobile-tab-' + i;
      tabs[i].click();
      await collect(label);
    }
  } else {
    await collect('desktop');
  }
  const uniqueCards = new Set();
  let scheduled = 0, unscheduled = 0;
  for (const state of states) for (const card of state.cards) {
    uniqueCards.add(card.id);
    if (card.scheduled) scheduled += 1;
    if (card.unscheduled) unscheduled += 1;
  }
  if (uniqueCards.size !== expectedTasks) failures.push('board visible unique task count ' + uniqueCards.size + ' != ' + expectedTasks);
  if (scheduled < 1) failures.push('no scheduled task chip rendered');
  if (unscheduled < 1) failures.push('no unscheduled task chip rendered');
  return {...metrics, states, uniqueCards: uniqueCards.size, scheduledChips: scheduled, unscheduledChips: unscheduled, failures};
})(%EXPECTED_TASKS%)
'''


SCHEDULE_JS = HELPERS_JS + r'''
(async expectedCards => {
  const metrics = commonMetrics();
  const failures = [];
  const width = document.documentElement.clientWidth;
  const head = document.querySelector('.schedule-head');
  const headRect = rectObj(head);
  if (width === 360) {
    if (!(headRect && headRect.height <= 200)) failures.push('schedule head height ' + (headRect && headRect.height) + ' > 200 at 360');
    if (!(headRect && headRect.bottom <= 360)) failures.push('schedule head bottom ' + (headRect && headRect.bottom) + ' > 360 at 360');
  }
  const mobileBtn = document.getElementById('schedMobileFilterBtn');
  const mobileDisplay = mobileBtn ? getComputedStyle(mobileBtn).display : 'missing';
  if (width === 1280 && mobileDisplay !== 'none') failures.push('#schedMobileFilterBtn display ' + mobileDisplay + ' != none at 1280');
  if (width === 360) {
    if (!mobileBtn || !visibleTarget(mobileBtn)) failures.push('#schedMobileFilterBtn not rendered at 360');
    else {
      const mr = mobileBtn.getBoundingClientRect();
      if (!(mr.left >= -0.5 && mr.right <= width + 0.5)) failures.push('#schedMobileFilterBtn outside viewport x');
      for (const sel of ['#schedViewDayBtn', '#schedViewWeekBtn', '#schedViewAgendaBtn', '#schedTodayBtn']) {
        const other = document.querySelector(sel);
        if (other && visibleTarget(other) && overlapArea(mr, other.getBoundingClientRect()) > 0) failures.push('#schedMobileFilterBtn overlaps ' + sel);
      }
    }
  }
  const rows = [];
  let overlapPills = 0;
  for (const row of document.querySelectorAll('.sched-bot-row')) {
    const load = row.querySelector('.sched-bot-load-text');
    const name = row.querySelector('.sched-bot-name');
    const count = row.querySelector('.sched-bot-count');
    const item = {botId: row.dataset.botId || '', load: load ? rectObj(load) : null, row: rectObj(row), loadScrollWidth: load ? load.scrollWidth : 0, loadClientWidth: load ? load.clientWidth : 0};
    if (!load) failures.push('bot row missing load text');
    else {
      if (!insideRect(load.getBoundingClientRect(), row.getBoundingClientRect(), 1)) failures.push('load text outside bot row');
      if (!(load.scrollWidth <= load.clientWidth + 1)) failures.push('load text horizontal overflow ' + load.scrollWidth + ' > ' + load.clientWidth + ' + 1');
      for (const [other, label] of [[name, 'name'], [count, 'count']]) {
        if (other && overlapArea(load.getBoundingClientRect(), other.getBoundingClientRect()) > 0) failures.push('load text overlaps bot ' + label);
      }
    }
    for (const pill of row.querySelectorAll('.sched-bot-overlap-pill')) {
      if (visibleTarget(pill)) overlapPills += 1;
      else failures.push('overlap pill exists but is not visibly rendered');
    }
    rows.push(item);
  }
  if (overlapPills < 1) failures.push('no visible overlap pill');
  const scroller = document.getElementById('schedTimelineScroll');
  const cards = [];
  for (const card of document.querySelectorAll('#schedTimelineScroll .sched-card')) {
    card.scrollIntoView({inline:'nearest', block:'nearest'});
    await nextFrame();
    const cr = card.getBoundingClientRect();
    const sr = scroller ? scroller.getBoundingClientRect() : null;
    const report = {id: card.getAttribute('data-schedule-id') || '', rect: rectObj(card)};
    if (!(sr && insideRect(cr, sr, 1))) failures.push('schedule card outside #schedTimelineScroll');
    if (!(cr.width >= 40 && cr.height >= 24)) failures.push('schedule card unreadable dimensions ' + px(cr.width) + 'x' + px(cr.height));
    cards.push(report);
  }
  if (cards.length !== expectedCards) failures.push('schedule card count ' + cards.length + ' != ' + expectedCards);
  const targets = [
    ...['#schedMobileFilterBtn', '#schedViewDayBtn', '#schedViewWeekBtn', '#schedViewAgendaBtn', '#schedTodayBtn'].map(sel => document.querySelector(sel)).filter(Boolean),
  ];
  const targetAudit = await auditTargets(targets, 'schedule');
  failures.push(...targetAudit.failures);
  return {...metrics, head: headRect, mobileDisplay, rows, overlapPills, cards, targetAudit, failures};
})(%EXPECTED_CARDS%)
'''


INBOX_JS = HELPERS_JS + r'''
(async expectedCards => {
  const metrics = commonMetrics();
  const failures = [];
  const legacyDrawer = document.getElementById('ceoInboxDrawer');
  if (legacyDrawer && !legacyDrawer.hidden) failures.push('retired #ceoInboxDrawer must remain hidden');
  const card = document.getElementById('ovCardDecisions');
  if (!card) failures.push('missing #ovCardDecisions in overview-mode');
  const approvalBtns = card ? [...card.querySelectorAll('.ov-item-act[data-ov-key^="ap:"]')] : [];
  const items = card ? [...card.querySelectorAll('.ov-item')] : [];
  if (approvalBtns.length !== expectedCards) failures.push('decision approval count ' + approvalBtns.length + ' != ' + expectedCards);
  const cardRect = rectObj(card);
  for (const item of items) {
    if (card && !insideRect(item.getBoundingClientRect(), card.getBoundingClientRect(), 2)) failures.push('decision item outside #ovCardDecisions');
  }
  const overviewTargets = card ? [
    ...card.querySelectorAll('.ov-item-act'),
    ...card.querySelectorAll('.ov-card-link'),
  ] : [];
  const overviewAudit = await auditTargets(overviewTargets, 'decisions overview');
  failures.push(...overviewAudit.failures);

  // Open the dedicated centered Review / Decision modal from the first approval item.
  const bodies = [];
  let modalRect = null;
  let modalAudit = {count: 0, visibleCount: 0, failures: [], hitFailures: []};
  if (approvalBtns.length) {
    approvalBtns[0].click();
    await nextFrame();
    await nextFrame();
    const modal = document.getElementById('reviewDecisionModal');
    const crudDrawer = document.getElementById('taskInspectorDrawer');
    if (!modal || !modal.open || modal.hidden) {
      failures.push('clicking approval decision item did not open #reviewDecisionModal');
    } else {
      if (crudDrawer && !crudDrawer.hidden) failures.push('generic #taskInspectorDrawer opened instead of #reviewDecisionModal');
      modalRect = rectObj(modal);
      const reasonBox = document.getElementById('rdmReasonBox');
      const r = reasonBox ? rectObj(reasonBox) : null;
      bodies.push(r);
      if (document.documentElement.clientWidth === 360 && !(r && r.width >= 240)) {
        failures.push('review modal reason box width ' + (r && r.width) + ' < 240 at 360');
      }
      const modalTargets = [
        ...modal.querySelectorAll('#rdmPrimaryActions button'),
        ...modal.querySelectorAll('#rdmSecondaryActions button'),
        document.getElementById('rdmCloseBtn'),
      ].filter(Boolean);
      for (const btn of modalTargets) {
        if (!insideRect(btn.getBoundingClientRect(), modal.getBoundingClientRect(), 2)) {
          failures.push('review modal control outside modal bounds: ' + describe(btn));
        }
      }
      modalAudit = await auditTargets(modalTargets, 'review modal');
      failures.push(...modalAudit.failures);
      const closeBtn = document.getElementById('rdmCloseBtn');
      if (closeBtn) closeBtn.click();
      await nextFrame();
    }
  }
  const targetAudit = {
    count: overviewAudit.count + modalAudit.count,
    visibleCount: overviewAudit.visibleCount + modalAudit.visibleCount,
    failures: [...overviewAudit.failures, ...modalAudit.failures],
    hitFailures: [...overviewAudit.hitFailures, ...modalAudit.hitFailures],
  };
  return {...metrics, drawer: cardRect, modal: modalRect, cardCount: approvalBtns.length, bodies, targetAudit, failures};
})(%EXPECTED_CARDS%)
'''


class UiCdpGatewayTest(unittest.TestCase):
    server = None
    server_thread = None
    stop_event = None
    chrome_proc = None
    cdp = None
    tempdir = None
    chrome_stderr = bytearray()
    stderr_lock = threading.Lock()
    measurements = {}
    shot_seq = 0

    @classmethod
    def stderr_tail(cls):
        with cls.stderr_lock:
            data = bytes(cls.chrome_stderr[-32768:])
        return data.decode('utf-8', 'replace')

    @classmethod
    def setUpClass(cls):
        chrome = discover_binary(
            ['PEERS_CHROME_BIN', 'CHROME_BIN', 'CHROMIUM_BIN'],
            ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'],
            ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser'],
        )
        node = shutil.which('node')
        missing = []
        if not chrome:
            missing.append('Chrome/Chromium (set PEERS_CHROME_BIN or install google-chrome/chromium)')
        if not node:
            missing.append('node (required for the inline-script hygiene gate)')
        if missing:
            message = 'Missing required UI gateway dependency: ' + '; '.join(missing)
            if ci_truthy():
                raise AssertionError(message)
            raise unittest.SkipTest(message)

        cls.stop_event = threading.Event()
        fixtures = make_fixture_data()
        cls.fixtures = fixtures
        handler = make_handler(fixtures, cls.stop_event)
        cls.server = QuietThreadingHTTPServer(('127.0.0.1', 0), handler)
        cls.server.daemon_threads = True
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, name='ui-gateway-http', daemon=True)
        cls.server_thread.start()
        cls.base_url = 'http://127.0.0.1:%d' % cls.server.server_address[1]

        cls.tempdir = tempfile.TemporaryDirectory(prefix='ui-cdp-gateway-chrome-')
        args = [
            '--headless=new',
            '--disable-gpu',
            '--no-first-run',
            '--no-default-browser-check',
            '--disable-extensions',
            '--disable-background-networking',
            '--disable-background-timer-throttling',
            '--disable-renderer-backgrounding',
            '--disable-backgrounding-occluded-windows',
            '--user-data-dir=' + cls.tempdir.name,
            '--remote-debugging-pipe',
        ]
        is_linux = platform.system().lower() == 'linux'
        if is_linux:
            args.extend(['--no-sandbox', '--disable-dev-shm-usage'])
        chrome_env = os.environ.copy()
        if is_linux:
            chrome_env['DBUS_SESSION_BUS_ADDRESS'] = 'disabled:'
        p2c_r, p2c_w = os.pipe()
        c2p_r, c2p_w = os.pipe()
        cls.chrome_proc = subprocess.Popen(
            [sys.executable, '-c', FD_TRAMPOLINE, str(p2c_r), str(c2p_w), chrome] + args,
            pass_fds=(p2c_r, c2p_w),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=chrome_env,
        )
        os.close(p2c_r)
        os.close(c2p_w)

        def drain_stderr():
            try:
                while True:
                    chunk = os.read(cls.chrome_proc.stderr.fileno(), 4096)
                    if not chunk:
                        return
                    with cls.stderr_lock:
                        cls.chrome_stderr.extend(chunk)
                        if len(cls.chrome_stderr) > 32768:
                            del cls.chrome_stderr[:-32768]
            except OSError:
                return

        threading.Thread(target=drain_stderr, name='chrome-stderr-drain', daemon=True).start()
        cls.cdp = PipeCDP(cls.chrome_proc, c2p_r, p2c_w, cls.stderr_tail)

    @classmethod
    def tearDownClass(cls):
        if cls.cdp:
            try:
                cls.cdp.command('Browser.close', timeout=3)
            except Exception:
                pass
        if cls.chrome_proc:
            try:
                cls.chrome_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.chrome_proc.kill()
                try:
                    cls.chrome_proc.wait(timeout=3)
                except Exception:
                    pass
        if cls.stop_event:
            cls.stop_event.set()
        if cls.server:
            cls.server.shutdown()
            cls.server.server_close()
        if cls.cdp:
            for fd in (cls.cdp.read_fd, cls.cdp.write_fd):
                try:
                    os.close(fd)
                except OSError:
                    pass
            cls.cdp.alive = False
        if cls.tempdir:
            cls.tempdir.cleanup()

    @classmethod
    def wait_js(cls, session_id, expression, timeout=10, description='DOM readiness'):
        deadline = time.monotonic() + timeout
        last_error = None
        while time.monotonic() < deadline:
            try:
                if cls.cdp.evaluate(session_id, expression, timeout=5):
                    return
            except Exception as exc:
                last_error = exc
            time.sleep(0.04)
        detail = '; last error: %r' % last_error if last_error else ''
        raise AssertionError('Timed out waiting for %s%s. chrome stderr tail: %s' % (description, detail, cls.stderr_tail()))

    @classmethod
    def wait_stable(cls, session_id, expression, timeout=8, description='stable geometry'):
        deadline = time.monotonic() + timeout
        previous = None
        while time.monotonic() < deadline:
            value = cls.cdp.evaluate(session_id, expression, timeout=5)
            if value == previous and value is not None:
                return
            previous = value
            time.sleep(0.05)
        raise AssertionError('Timed out waiting for %s' % description)

    @classmethod
    def screenshot(cls, session_id, surface, width, theme, lang, reason):
        shot_dir = os.environ.get('PEERS_UI_GATEWAY_SCREENSHOT_DIR') or (os.path.join(os.environ.get('RUNNER_TEMP', ''), 'ui-cdp-gateway-shots') if os.environ.get('RUNNER_TEMP') else '')
        if not shot_dir:
            return ''
        try:
            os.makedirs(shot_dir, exist_ok=True)
            cls.shot_seq += 1
            safe_reason = re.sub(r'[^A-Za-z0-9_.-]+', '-', reason)[:80] or 'failure'
            name = '%02d-%s-%s-%s-%s-%s.png' % (cls.shot_seq, surface, width, theme, lang, safe_reason)
            path = os.path.join(shot_dir, name)
            result = cls.cdp.command('Page.captureScreenshot', {'format': 'png'}, session_id=session_id, timeout=8)
            with open(path, 'wb') as fh:
                fh.write(base64.b64decode(result.get('data') or ''))
            return path
        except Exception:
            return ''

    @classmethod
    def mouse_move(cls, session_id, x, y):
        cls.cdp.command('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y}, session_id=session_id, timeout=5)

    @classmethod
    def touch_tap(cls, session_id, x, y):
        point = {'x': x, 'y': y, 'radiusX': 2, 'radiusY': 2, 'force': 1, 'id': 1}
        cls.cdp.command('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [point]}, session_id=session_id, timeout=5)
        cls.cdp.command('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []}, session_id=session_id, timeout=5)

    @classmethod
    def boot_page(cls, surface, width, theme, lang):
        browser_context = cls.cdp.command('Target.createBrowserContext', timeout=25)
        context_id = browser_context.get('browserContextId')
        target = cls.cdp.command('Target.createTarget', {'url': 'about:blank', 'browserContextId': context_id}, timeout=25)
        target_id = target.get('targetId')
        attached = cls.cdp.command('Target.attachToTarget', {'targetId': target_id, 'flatten': True}, timeout=25)
        session_id = attached.get('sessionId')
        cls.cdp.command('Runtime.enable', session_id=session_id, timeout=8)
        cls.cdp.command('Page.enable', session_id=session_id, timeout=8)
        cls.cdp.command('Emulation.setDeviceMetricsOverride', {
            'width': width,
            'height': 800,
            'deviceScaleFactor': 1,
            'mobile': width < 761,
        }, session_id=session_id, timeout=8)
        cls.cdp.command('Emulation.setTouchEmulationEnabled', {
            'enabled': width < 761,
            'maxTouchPoints': 5,
        }, session_id=session_id, timeout=8)
        cls.cdp.command('Emulation.setTimezoneOverride', {'timezoneId': 'Asia/Seoul'}, session_id=session_id, timeout=8)
        cls.cdp.command('Emulation.setEmulatedMedia', {
            'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}],
        }, session_id=session_id, timeout=8)
        cls.cdp.command('Emulation.setScrollbarsHidden', {'hidden': True}, session_id=session_id, timeout=8)
        prenav = "(()=>{try{localStorage.clear();localStorage.setItem('peers_bridge.lang',%s);localStorage.setItem('peers_bridge.theme',%s);localStorage.setItem('peers_bridge.onboardingDismissed','1');localStorage.setItem('peers_bridge.reducedMotion','1');}catch(e){}})();" % (js_string(lang), js_string(theme))
        cls.cdp.command('Page.addScriptToEvaluateOnNewDocument', {'source': prenav}, session_id=session_id, timeout=8)
        if surface == 'chat':
            url = cls.base_url + '/#room=' + 'direct%3A' + BOT_A
        elif surface == 'board':
            url = cls.base_url + '/#board'
        elif surface == 'schedule':
            url = cls.base_url + '/#schedule'
        else:
            url = cls.base_url + '/'
        cls.cdp.command('Page.navigate', {'url': url}, session_id=session_id, timeout=10)
        boot_expr = "document.readyState === 'complete' && document.getElementById('connection') && document.getElementById('connection').textContent === 'LIVE STREAM' && document.getElementById('sseDot') && !document.getElementById('sseDot').classList.contains('off') && document.documentElement.lang === %s && (%s ? document.documentElement.dataset.theme === 'light' : !('theme' in document.documentElement.dataset))" % (js_string(lang), 'true' if theme == 'light' else 'false')
        cls.wait_js(session_id, boot_expr, timeout=12, description='boot readiness')
        return context_id, target_id, session_id

    @classmethod
    def prepare_chat(cls, session_id):
        chat_ready = "document.getElementById('messengerDialog') && document.getElementById('messengerDialog').open && document.getElementById('ktmRoomTitle').textContent === %s && document.querySelectorAll('#ktmLog .kt-row').length === 3 && [...document.querySelectorAll('#ktmLog .kt-row')].every(row => !row.querySelector('.kt-bubble[data-msg-id]') || row.querySelectorAll('.kt-react-chip').length === 4)" % js_string(BOT_A_ALIAS)
        cls.wait_js(session_id, chat_ready, timeout=12, description='chat readiness')
        cls.wait_stable(session_id, "JSON.stringify((()=>{const log=document.getElementById('ktmLog');return log?[log.scrollTop,log.scrollHeight,[...log.querySelectorAll('.kt-row')].map(r=>{const x=r.getBoundingClientRect();return [Math.round(x.top),Math.round(x.height)]})]:null})())", timeout=8, description='chat stable geometry')
        send_expr = "(()=>{const input=document.getElementById('ktmInput'),form=document.getElementById('ktmForm');if(!input||!form)return false;input.value=%s;input.dispatchEvent(new Event('input',{bubbles:true}));form.requestSubmit();return true})()" % js_string(FAILED_TEXT)
        if not cls.cdp.evaluate(session_id, send_expr, timeout=5):
            raise AssertionError('Could not submit failed chat message through the real composer UI')
        cls.wait_js(session_id, "document.querySelectorAll('#ktmLog .kt-row.failed .kt-opt-meta .kt-opt-btn.retry').length === 1 && document.querySelectorAll('#ktmLog .kt-row.failed .kt-opt-meta .kt-opt-btn.discard').length === 1", timeout=8, description='failed-send row readiness')

    @classmethod
    def prepare_board(cls, session_id):
        expected = len(cls.fixtures['tasks'])
        expr = "document.getElementById('boardSpace') && !document.getElementById('boardSpace').hidden && document.querySelectorAll('#boardSpace .task-card[data-task-id]').length === %d && [...document.querySelectorAll('#boardSpace .task-card[data-task-id]')].every(card => card.querySelector('.task-sched-chip'))" % expected
        cls.wait_js(session_id, expr, timeout=12, description='board readiness')

    @classmethod
    def prepare_schedule(cls, session_id):
        cls.wait_js(session_id, "document.getElementById('scheduleSpace') && !document.getElementById('scheduleSpace').classList.contains('hidden')", timeout=10, description='schedule space readiness')
        cls.cdp.evaluate(session_id, "(()=>{document.getElementById('schedViewDayBtn').click();return true})()", timeout=5)
        expected_cards = len(cls.fixtures['schedules'])
        expr = "(()=>{const rows=[...document.querySelectorAll('.sched-bot-row')];const loads=[...document.querySelectorAll('.sched-bot-load-text')];return rows.length === 2 && loads.length === rows.length && loads.every(el => el.textContent !== '확인 중…' && el.textContent !== 'Checking…') && document.querySelectorAll('#schedTimelineScroll .sched-card').length === %d})()" % expected_cards
        cls.wait_js(session_id, expr, timeout=12, description='schedule readiness')

    @classmethod
    def prepare_inbox(cls, session_id):
        cls.cdp.evaluate(session_id, "(()=>{document.getElementById('openCeoInboxBtn').click();return true})()", timeout=5)
        expected = len(cls.fixtures['approvals'])
        expr = "document.body.classList.contains('overview-mode') && document.getElementById('ceoInboxDrawer') && document.getElementById('ceoInboxDrawer').hidden && document.getElementById('ovCardDecisions') && document.querySelectorAll('#ovCardDecisions .ov-item-act[data-ov-key^=\"ap:\"]').length === %d" % expected
        cls.wait_js(session_id, expr, timeout=12, description='inbox readiness')

    @classmethod
    def eval_center(cls, session_id, expression):
        value = cls.cdp.evaluate(session_id, expression, timeout=5)
        if not value:
            raise AssertionError('No center point for expression')
        return value['x'], value['y']

    @classmethod
    def measure_revealed_chat(cls, session_id, width, report):
        rows_count = cls.cdp.evaluate(session_id, "[...document.querySelectorAll('#ktmLog .kt-row')].filter(row => row.querySelector('.kt-bubble-acts .kt-act-btn')).length", timeout=5)
        methods = ['focus', 'hover' if width >= 761 else 'tap']
        for method in methods:
            for row_index in range(rows_count):
                cls.cdp.evaluate(session_id, "(()=>{if(document.activeElement&&document.activeElement.blur)document.activeElement.blur();return true})()", timeout=5)
                if width >= 761:
                    cls.mouse_move(session_id, 2, 2)
                cls.wait_js(session_id, "[...document.querySelectorAll('#ktmLog .kt-bubble-acts')].every(el => getComputedStyle(el).opacity === '0')", timeout=5, description='pre-reveal dismissal')
                center_expr = "(()=>{const rows=[...document.querySelectorAll('#ktmLog .kt-row')].filter(row=>row.querySelector('.kt-bubble-acts .kt-act-btn'));const row=rows[%d];if(!row)return null;const el=row.querySelector('.kt-bubble');el.scrollIntoView({block:'center',inline:'nearest'});const r=el.getBoundingClientRect();return {x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2)}})()" % row_index
                x, y = cls.eval_center(session_id, center_expr)
                if method == 'hover':
                    cls.mouse_move(session_id, x, y)
                elif method == 'tap':
                    cls.touch_tap(session_id, x, y)
                else:
                    cls.cdp.evaluate(session_id, "(()=>{const rows=[...document.querySelectorAll('#ktmLog .kt-row')].filter(row=>row.querySelector('.kt-bubble-acts .kt-act-btn'));const btn=rows[%d].querySelector('.kt-act-btn');btn.focus();return document.activeElement===btn})()" % row_index, timeout=5)
                reveal_wait = "(()=>{const rows=[...document.querySelectorAll('#ktmLog .kt-row')].filter(row=>row.querySelector('.kt-bubble-acts .kt-act-btn'));const row=rows[%d];return row && getComputedStyle(row.querySelector('.kt-bubble-acts')).opacity === '1'})()" % row_index
                cls.wait_js(session_id, reveal_wait, timeout=5, description='%s reveal row %s' % (method, row_index))
                revealed = cls.cdp.evaluate(session_id, CHAT_REVEALED_JS.replace('%ROW_INDEX%', str(row_index)), timeout=15)
                for failure in revealed.get('failures', []):
                    report['failures'].append('row %s %s reveal: %s' % (row_index, method, failure))
                if method == 'hover':
                    cls.mouse_move(session_id, 2, 2)
                elif method == 'tap':
                    tx, ty = cls.eval_center(session_id, "(()=>{const el=document.getElementById('ktmRoomTitle');const r=el.getBoundingClientRect();return {x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2)}})()")
                    cls.touch_tap(session_id, tx, ty)
                else:
                    cls.cdp.evaluate(session_id, "(()=>{if(document.activeElement&&document.activeElement.blur)document.activeElement.blur();return true})()", timeout=5)
                cls.wait_js(session_id, "[...document.querySelectorAll('#ktmLog .kt-bubble-acts')].every(el => getComputedStyle(el).opacity === '0')", timeout=5, description='%s dismissal row %s' % (method, row_index))
                dismissal = cls.cdp.evaluate(session_id, CHAT_TARGETS_ONLY_JS, timeout=15)
                for failure in dismissal.get('failures', []):
                    report['failures'].append('row %s after %s dismissal: %s' % (row_index, method, failure))
        report['revealRows'] = rows_count

    @classmethod
    def measure_cell(cls, surface, width, theme, lang):
        context_id = None
        target_id = None
        session_id = None
        report = {'surface': surface, 'width': width, 'theme': theme, 'lang': lang, 'failures': [], 'screenshots': []}
        try:
            context_id, target_id, session_id = cls.boot_page(surface, width, theme, lang)
            if surface == 'chat':
                cls.prepare_chat(session_id)
                cls.cdp.evaluate(session_id, "(()=>{if(document.activeElement&&document.activeElement.blur)document.activeElement.blur();return true})()", timeout=5)
                if width >= 761:
                    cls.mouse_move(session_id, 2, 2)
                cls.wait_js(session_id, "[...document.querySelectorAll('#ktmLog .kt-bubble-acts')].every(el => getComputedStyle(el).opacity === '0')", timeout=5, description='chat rest readiness')
                rest = cls.cdp.evaluate(session_id, CHAT_REST_JS, timeout=20)
                report.update(rest)
                base_failures = list(report.get('failures') or [])
                report['failures'] = base_failures
                cls.measure_revealed_chat(session_id, width, report)
            elif surface == 'board':
                cls.prepare_board(session_id)
                measured = cls.cdp.evaluate(session_id, BOARD_JS.replace('%EXPECTED_TASKS%', str(len(cls.fixtures['tasks']))), timeout=25)
                report.update(measured)
            elif surface == 'schedule':
                cls.prepare_schedule(session_id)
                measured = cls.cdp.evaluate(session_id, SCHEDULE_JS.replace('%EXPECTED_CARDS%', str(len(cls.fixtures['schedules']))), timeout=20)
                report.update(measured)
            elif surface == 'inbox':
                cls.prepare_inbox(session_id)
                measured = cls.cdp.evaluate(session_id, INBOX_JS.replace('%EXPECTED_CARDS%', str(len(cls.fixtures['approvals']))), timeout=20)
                report.update(measured)
            else:
                raise AssertionError('unknown surface ' + surface)
            if report.get('clientWidth') != width:
                report['failures'].append('clientWidth %r != expected %r' % (report.get('clientWidth'), width))
            if report.get('failures'):
                shot = cls.screenshot(session_id, surface, width, theme, lang, 'contract-failure')
                if shot:
                    report['screenshots'].append(shot)
            return report
        except Exception as exc:
            if session_id:
                shot = cls.screenshot(session_id, surface, width, theme, lang, 'exception')
                if shot:
                    report['screenshots'].append(shot)
            report['exception'] = exc
            report['traceback'] = traceback.format_exc()
            return report
        finally:
            if target_id:
                try:
                    cls.cdp.command('Target.closeTarget', {'targetId': target_id}, timeout=4)
                except Exception:
                    pass
            if context_id:
                try:
                    cls.cdp.command('Target.disposeBrowserContext', {'browserContextId': context_id}, timeout=4)
                except Exception:
                    pass

    @classmethod
    def measurement(cls, surface, width, theme, lang):
        key = (surface, width, theme, lang)
        if key not in cls.measurements:
            cls.measurements[key] = cls.measure_cell(surface, width, theme, lang)
        return cls.measurements[key]

    def valid_measurement(self, surface, width, theme, lang):
        measured = self.measurement(surface, width, theme, lang)
        if measured.get('exception') is not None:
            self.fail('measurement exception in %s %s %s %s: %r\n%s' % (surface, width, theme, lang, measured['exception'], measured.get('traceback', '')))
        self.assertEqual(width, measured.get('clientWidth'), 'emulated clientWidth mismatch')
        self.assertIsInstance(measured.get('outerScrollWidth'), int, 'outer scrollWidth must be an integer')
        return measured

    def assert_clean_report(self, measured):
        self.assertEqual([], measured.get('failures', []), 'contract failures: ' + json.dumps(measured.get('failures', []), ensure_ascii=False, indent=2) + '; screenshots: ' + ', '.join(measured.get('screenshots', [])))

    def assert_matrix_cell(self, surface, width, theme, lang):
        measured = self.valid_measurement(surface, width, theme, lang)
        self.assert_clean_report(measured)
        # All 32 matrix cells strictly enforce zero outer horizontal overflow,
        # including the chat/inbox en@1280 cells fixed by moving the inbox action
        # into the overflow menu.
        self.assertLessEqual(measured['outerScrollWidth'], measured['clientWidth'], 'outer horizontal overflow')
        if surface == 'chat':
            self.assertLessEqual(measured['logScrollWidth'], measured['logClientWidth'], 'chat log horizontal overflow')
            self.assertEqual(4, measured['rowCount'])
            self.assertEqual(1, measured['failedRows'])
            self.assertEqual(1, measured['retryButtons'])
            self.assertEqual(1, measured['discardButtons'])
            self.assertEqual(1, measured['unansweredBadges'])
            self.assertEqual(1, measured['clearButtons'])
            self.assertGreaterEqual(measured.get('revealRows', 0), 3)
        elif surface == 'board':
            self.assertEqual(len(self.fixtures['tasks']), measured['uniqueCards'])
            self.assertGreaterEqual(measured['scheduledChips'], 1)
            self.assertGreaterEqual(measured['unscheduledChips'], 1)
        elif surface == 'schedule':
            self.assertEqual(len(self.fixtures['schedules']), len(measured['cards']))
            if width == 1280:
                self.assertEqual('none', measured['mobileDisplay'])
            else:
                self.assertNotEqual('none', measured['mobileDisplay'])
        elif surface == 'inbox':
            self.assertEqual(len(self.fixtures['approvals']), measured['cardCount'])

    def cells(self, surface):
        for width in (360, 1280):
            for theme in ('dark', 'light'):
                for lang in ('ko', 'en'):
                    yield width, theme, lang

    def test_fd_trampoline_accepts_high_and_edge_fds(self):
        harness = r'''
import os
import subprocess
import sys

mode = sys.argv[1]
trampoline = sys.argv[2]


def raise_fd(fd, minimum):
    if fd >= minimum:
        return fd
    holders = []
    while True:
        new_fd = os.dup(fd)
        if new_fd >= minimum:
            for holder in holders:
                os.close(holder)
            os.close(fd)
            return new_fd
        holders.append(new_fd)


def move_exact(fd, target):
    if fd == target:
        return fd
    os.dup2(fd, target)
    os.close(fd)
    return target


p2c_r, p2c_w = os.pipe()
c2p_r, c2p_w = os.pipe()
p2c_r = raise_fd(p2c_r, 5)
p2c_w = raise_fd(p2c_w, 5)
c2p_r = raise_fd(c2p_r, 5)
c2p_w = raise_fd(c2p_w, 5)

if mode == 'high':
    p2c_r = raise_fd(p2c_r, 10)
    c2p_w = raise_fd(c2p_w, 10)
elif mode == 'r4':
    p2c_r = move_exact(p2c_r, 4)
elif mode == 'w3':
    c2p_w = move_exact(c2p_w, 3)
elif mode == 'swap':
    p2c_r = move_exact(p2c_r, 4)
    c2p_w = move_exact(c2p_w, 3)
else:
    raise SystemExit('unknown mode: ' + mode)

if mode == 'high':
    assert p2c_r >= 10 and c2p_w >= 10, (p2c_r, c2p_w)
if mode in {'r4', 'swap'}:
    assert p2c_r == 4, p2c_r
if mode in {'w3', 'swap'}:
    assert c2p_w == 3, c2p_w

verify = 'import os; data = os.read(3, 64); os.write(4, data.upper())'
proc = subprocess.Popen(
    [sys.executable, '-c', trampoline, str(p2c_r), str(c2p_w), sys.executable, '-c', verify],
    pass_fds=(p2c_r, c2p_w),
    stdin=subprocess.DEVNULL,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
)
os.close(p2c_r)
os.close(c2p_w)
os.write(p2c_w, b'probe')
os.close(p2c_w)
payload = bytearray()
while True:
    chunk = os.read(c2p_r, 64)
    if not chunk:
        break
    payload.extend(chunk)
os.close(c2p_r)
out, err = proc.communicate(timeout=10)
if proc.returncode != 0:
    sys.stderr.write(err.decode('utf-8', 'replace'))
    raise SystemExit(proc.returncode)
if bytes(payload) != b'PROBE':
    raise SystemExit('payload mismatch: %r' % bytes(payload))
'''

        for mode in ('high', 'r4', 'w3', 'swap'):
            with self.subTest(mode=mode):
                result = subprocess.run(
                    [sys.executable, '-c', harness, mode, FD_TRAMPOLINE],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(0, result.returncode, 'mode=%s stdout=%r stderr=%r' % (mode, result.stdout, result.stderr))

    def test_static_hygiene_gate(self):
        source = open(DASHBOARD_PATH, encoding='utf-8').read()
        for forbidden in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write'):
            self.assertEqual(0, source.count(forbidden), 'forbidden DOM sink present: ' + forbidden)
        scripts = re.findall(r'<script(?![^>]*src=)[^>]*>([\s\S]*?)</script>', source, flags=re.IGNORECASE)
        self.assertGreaterEqual(len(scripts), 1)
        node = shutil.which('node')
        self.assertTrue(node, 'node is required for inline script syntax checks')
        with tempfile.TemporaryDirectory(prefix='ui-cdp-inline-js-') as tmp:
            for idx, script in enumerate(scripts):
                path = os.path.join(tmp, 'inline-%d.js' % idx)
                with open(path, 'w', encoding='utf-8') as fh:
                    fh.write(script)
                result = subprocess.run([node, '--check', path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
                self.assertEqual(0, result.returncode, 'node --check failed for inline script %d: %s' % (idx, result.stderr))

    def test_chat_matrix_cells(self):
        for width, theme, lang in self.cells('chat'):
            with self.subTest(surface='chat', width=width, theme=theme, lang=lang):
                self.assert_matrix_cell('chat', width, theme, lang)

    def test_board_matrix_cells(self):
        for width, theme, lang in self.cells('board'):
            with self.subTest(surface='board', width=width, theme=theme, lang=lang):
                self.assert_matrix_cell('board', width, theme, lang)

    def test_schedule_matrix_cells(self):
        for width, theme, lang in self.cells('schedule'):
            with self.subTest(surface='schedule', width=width, theme=theme, lang=lang):
                self.assert_matrix_cell('schedule', width, theme, lang)

    def test_inbox_matrix_cells(self):
        for width, theme, lang in self.cells('inbox'):
            with self.subTest(surface='inbox', width=width, theme=theme, lang=lang):
                self.assert_matrix_cell('inbox', width, theme, lang)

    def test_d2_chat_en_1280_dark_outer_overflow(self):
        measured = self.measurement('chat', 1280, 'dark', 'en')
        with self.subTest(surface='chat', width=1280, theme='dark', lang='en'):
            self.assertLessEqual(measured['outerScrollWidth'], measured['clientWidth'])

    def test_d2_chat_en_1280_light_outer_overflow(self):
        measured = self.measurement('chat', 1280, 'light', 'en')
        with self.subTest(surface='chat', width=1280, theme='light', lang='en'):
            self.assertLessEqual(measured['outerScrollWidth'], measured['clientWidth'])

    def test_d2_inbox_en_1280_dark_outer_overflow(self):
        measured = self.measurement('inbox', 1280, 'dark', 'en')
        with self.subTest(surface='inbox', width=1280, theme='dark', lang='en'):
            self.assertLessEqual(measured['outerScrollWidth'], measured['clientWidth'])

    def test_d2_inbox_en_1280_light_outer_overflow(self):
        measured = self.measurement('inbox', 1280, 'light', 'en')
        with self.subTest(surface='inbox', width=1280, theme='light', lang='en'):
            self.assertLessEqual(measured['outerScrollWidth'], measured['clientWidth'])


if __name__ == '__main__':
    unittest.main()
