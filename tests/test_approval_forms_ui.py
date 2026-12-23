"""Track 3 web dashboard interactive approval forms (Mode B chips + Mode C fields).

Covers:
- Static UI Gate hygiene: authored dashboard module line caps, zero innerHTML in
  ``12-approval-forms.js``, zero em dashes in the new approval form JS/CSS sections,
  and dashboard build parity under both Bun and Node.
- Real headless Chrome CDP scenarios against the real bundled ``dashboard.html``:
  Mode B multi_select + allow_other payloads, Mode B single-select/other mutual
  exclusion, all 8 Mode C structured field types (including valid ``0`` number and
  ``false`` toggle values), per-surface DOM id/name isolation, banner/popover
  quick-approve guards, Korean IME focus protection across chat and CEO Inbox
  redraws, and decided read-only answer summaries.
"""

from __future__ import annotations

import copy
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
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
DASHBOARD_DIR = ROOT / "web" / "dashboard"
APPROVAL_FORMS_JS = DASHBOARD_DIR / "js" / "12-approval-forms.js"
TOPOLOGY_JS = DASHBOARD_DIR / "js" / "10-topology-canvas-a.js"
MESSENGER_CORE_JS = DASHBOARD_DIR / "js" / "30-messenger-core.js"
ROOM_CONTROLS_JS = DASHBOARD_DIR / "js" / "32-messenger-room-controls.js"
HYBRID_CSS = DASHBOARD_DIR / "styles" / "36-hybrid-bot-ui.css"
EM_DASH = "\u2014"


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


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


def _make_base_fixture() -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    peers = [
        {
            "id": "me",
            "role": "human",
            "alias": "대표님",
            "status": "online",
            "registered_at": _utc_iso(now - timedelta(days=30)),
            "last_seen": _utc_iso(now),
        },
        {
            "id": "bot",
            "role": "bot",
            "alias": "승인봇",
            "status": "online",
            "registered_at": _utc_iso(now - timedelta(days=3)),
            "last_seen": _utc_iso(now),
        },
    ]
    fields_8_types = [
        {
            "id": "choice",
            "label": "단일 선택",
            "type": "single_select",
            "required": True,
            "options": [{"value": "x", "label": "엑스"}, {"value": "y", "label": "와이"}],
        },
        {
            "id": "tags",
            "label": "다중 선택",
            "type": "multi_select",
            "required": True,
            "options": [{"value": "a", "label": "에이"}, {"value": "b", "label": "비"}],
        },
        {"id": "name", "label": "이름", "type": "text", "required": True},
        {"id": "notes", "label": "메모", "type": "textarea", "required": True},
        {"id": "count", "label": "개수", "type": "number", "required": True, "min": 0},
        {"id": "agree", "label": "동의", "type": "toggle", "required": True},
        {"id": "day", "label": "날짜", "type": "date", "required": True},
        {"id": "at", "label": "시간", "type": "time", "required": True},
    ]
    messages = [
        {"id": 501, "from_id": "bot", "to_id": "me", "text": "[승인요청 #101] 메모를 입력해 주세요", "sent_at": _utc_iso(now - timedelta(minutes=4)), "delivered": True, "room_id": "direct:bot"},
        {"id": 502, "from_id": "bot", "to_id": "me", "text": "[승인요청 #102] 여러 선택지", "sent_at": _utc_iso(now - timedelta(minutes=3)), "delivered": True, "room_id": "direct:bot"},
        {"id": 503, "from_id": "bot", "to_id": "me", "text": "[승인요청 #103] 단일 선택지", "sent_at": _utc_iso(now - timedelta(minutes=2)), "delivered": True, "room_id": "direct:bot"},
        {"id": 504, "from_id": "bot", "to_id": "me", "text": "[승인요청 #104] 승인 완료", "sent_at": _utc_iso(now - timedelta(minutes=1)), "delivered": True, "room_id": "direct:bot"},
        {"id": 505, "from_id": "bot", "to_id": "me", "text": "[승인요청 #105] 선택 입력 항목", "sent_at": _utc_iso(now - timedelta(seconds=30)), "delivered": True, "room_id": "direct:bot"},
    ]
    approvals = [
        {
            "id": 101,
            "status": "pending",
            "title": "메모 승인",
            "summary": "한글 입력 보호와 제출 흐름을 검증합니다.",
            "requester_id": "bot",
            "relay_message_id": 501,
            "fields": [{"id": "memo", "label": "결정 메모", "type": "text", "required": True}],
        },
        {
            "id": 102,
            "status": "pending",
            "title": "다중 선택",
            "summary": "2개 선택 + 기타 입력.",
            "requester_id": "bot",
            "relay_message_id": 502,
            "multi_select": True,
            "allow_other": True,
            "options": [{"value": "alpha", "label": "알파"}, {"value": "beta", "label": "베타"}],
        },
        {
            "id": 103,
            "status": "pending",
            "title": "단일 선택",
            "summary": "기타 선택 시 상호 배제.",
            "requester_id": "bot",
            "relay_message_id": 503,
            "multi_select": False,
            "allow_other": True,
            "options": [{"value": "alpha", "label": "알파"}, {"value": "beta", "label": "베타"}],
        },
        {
            "id": 104,
            "status": "approved",
            "title": "승인 완료 카드",
            "summary": "읽기 전용 답변 요약.",
            "requester_id": "bot",
            "relay_message_id": 504,
            "decision_note": "확인 완료",
            "fields": [
                {"id": "memo", "label": "결정 메모", "type": "text"},
                {
                    "id": "path",
                    "label": "배포 경로",
                    "type": "single_select",
                    "options": [{"value": "staging", "label": "스테이징"}, {"value": "prod", "label": "운영"}],
                },
                {
                    "id": "checks",
                    "label": "체크리스트",
                    "type": "multi_select",
                    "options": [{"value": "a", "label": "에이"}, {"value": "b", "label": "비"}],
                },
                {"id": "go", "label": "진행", "type": "toggle"},
            ],
            "answers": {"memo": "배포 승인", "path": "staging", "checks": ["a", "b"], "go": False},
        },
        {
            "id": 105,
            "status": "pending",
            "title": "선택 입력 항목",
            "summary": "비어 있는 선택 항목은 answers에서 생략합니다.",
            "requester_id": "bot",
            "relay_message_id": 505,
            "fields": [
                {"id": "memo", "label": "메모", "type": "text", "required": True},
                {"id": "qty", "label": "수량", "type": "number", "required": False},
                {"id": "day", "label": "날짜", "type": "date", "required": False},
                {"id": "at", "label": "시간", "type": "time", "required": False},
                {"id": "extra", "label": "추가 메모", "type": "textarea", "required": False},
                {
                    "id": "env",
                    "label": "환경",
                    "type": "single_select",
                    "required": False,
                    "options": [{"value": "dev", "label": "개발"}, {"value": "prod", "label": "운영"}],
                },
            ],
        },
    ]
    return {
        "peers": peers,
        "messages": messages,
        "approvals": approvals,
        "fields_8_types": fields_8_types,
    }


# Test-only bridge appended to the served dashboard copy right before the bundling
# IIFE closes. It exposes live closure bindings (same objects/functions as production)
# without touching dashboard.html in the repository.
_TEST_BRIDGE_JS = """/* Approval forms CDP test bridge - served copy only, never in repo build. */
(function () {
 if (globalThis.__apTest) return;
 const bridge = {};
 Object.defineProperties(bridge, {
  displayed: { get() { return displayed; }, set(v) { displayed = v; } },
  ceoInboxState: { get() { return ceoInboxState; } },
  deferredSelectionRenders: { get() { return deferredSelectionRenders; } },
  approvalFormDrafts: { get() { return approvalFormDrafts; } },
  renderApprovalCard: { value: renderApprovalCard },
  renderApprovalOptionsForm: { value: renderApprovalOptionsForm },
  renderApprovalFieldsForm: { value: renderApprovalFieldsForm },
  renderApprovalAnswersSummary: { value: renderApprovalAnswersSummary },
  renderDelegatedApprovalCardForm: { value: renderDelegatedApprovalCardForm },
  renderKtmApprovalBanner: { value: renderKtmApprovalBanner },
  renderApprovalsPopover: { value: renderApprovalsPopover },
  renderCeoInboxItems: { value: renderCeoInboxItems },
  refreshCeoInbox: { value: refreshCeoInbox },
  renderMessengerMain: { value: renderMessengerMain },
  renderMessengerIfOpen: { value: renderMessengerIfOpen },
  openMessengerRoom: { value: openMessengerRoom },
  resolveCanonicalApprovalRoomId: { value: resolveCanonicalApprovalRoomId },
  activeRoomId: { get() { return activeRoomId; } },
  openCeoInboxDrawer: { value: openCeoInboxDrawer },
  setApprovalRenderSurface: { value: setApprovalRenderSurface },
  approvalRequiresInput: { value: approvalRequiresInput },
  approvalFormMode: { value: approvalFormMode },
  isApprovalFormFocused: { value: isApprovalFormFocused },
  flushApprovalFormDeferredRefreshes: { value: flushApprovalFormDeferredRefreshes },
  clearApprovalFormDraft: { value: clearApprovalFormDraft },
  submitApprovalDecision: { value: submitApprovalDecision },
 });
 Object.defineProperty(globalThis, '__apTest', { value: bridge, configurable: false, enumerable: false, writable: false });
})();
"""


def _dashboard_test_bytes() -> bytes:
    html = DASHBOARD_PATH.read_text(encoding="utf-8")
    anchor = "})();\n</script>"
    idx = html.rfind(anchor)
    if idx == -1:
        raise AssertionError("dashboard.html: cannot locate closing bundling-IIFE anchor")
    patched = html[:idx] + _TEST_BRIDGE_JS + html[idx:]
    return patched.encode("utf-8")


def _make_handler(fixture: dict[str, Any], stop_event: threading.Event):
    dashboard_bytes = _dashboard_test_bytes()
    lock = threading.Lock()
    state: dict[str, Any] = {
        "approvals": copy.deepcopy(fixture["approvals"]),
        "payloads": [],
    }

    def reset_state() -> None:
        with lock:
            state["approvals"] = copy.deepcopy(fixture["approvals"])
            state["payloads"] = []

    class GatewayHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _json(self, obj: Any, status: int = 200) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            if not raw:
                return {}
            try:
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            body = self._read_json()
            match = re.fullmatch(r"/api/approvals/(\d+)/(decide|cancel)", path)
            if match:
                ap_id = int(match.group(1))
                action = match.group(2)
                with lock:
                    if action == "decide":
                        state["payloads"].append({"approval_id": ap_id, "payload": body})
                        target = next((a for a in state["approvals"] if int(a.get("id", 0)) == ap_id), None)
                        if target is not None:
                            decision = str(body.get("decision") or "pending").strip().lower()
                            target["status"] = decision if decision in ("approved", "rejected", "revised") else "pending"
                            for key in ("answers", "selected_options", "other_text", "selected_option"):
                                if key in body:
                                    target[key] = copy.deepcopy(body[key])
                            if isinstance(body.get("note"), str) and body["note"].strip():
                                target["decision_note"] = body["note"].strip()
                            target["decided_at"] = _utc_iso(datetime.now(timezone.utc))
                    else:
                        state["payloads"].append({"approval_id": ap_id, "payload": body})
                        target = next((a for a in state["approvals"] if int(a.get("id", 0)) == ap_id), None)
                        if target is not None:
                            target["status"] = "cancelled"
                self._json({"ok": True})
                return
            self._json({"error": "not_found"}, status=404)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if path == "/":
                reset_state()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(dashboard_bytes)))
                self.end_headers()
                self.wfile.write(dashboard_bytes)
                return
            if path == "/__test_state":
                with lock:
                    payload = {"payloads": copy.deepcopy(state["payloads"]), "approvals": copy.deepcopy(state["approvals"])}
                self._json(payload)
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
                with lock:
                    approvals = copy.deepcopy(state["approvals"])
                self._json({
                    "peers": fixture["peers"],
                    "recent_messages": fixture["messages"],
                    "tasks": [],
                    "approvals": approvals,
                    "rooms": [],
                    "topology_edges": [],
                })
                return
            if path == "/api/inbox":
                with lock:
                    approvals = copy.deepcopy(state["approvals"])
                decide_items = [a for a in approvals if a.get("status") in ("pending", "approved", "revised")]
                pending_count = sum(1 for a in decide_items if a.get("status") == "pending")
                self._json({
                    "decide": decide_items,
                    "unblock": [],
                    "respond": [],
                    "activity": [],
                    "counts": {
                        "decide": pending_count,
                        "unblock": 0,
                        "respond": 0,
                        "activity": 0,
                        "total_action": pending_count,
                    },
                    "generated_at": _utc_iso(datetime.now(timezone.utc)),
                })
                return
            if path == "/api/messages":
                room = (query.get("room_id") or [""])[0]
                rows = [m for m in fixture["messages"] if not room or m.get("room_id") == room]
                rows = sorted(rows, key=lambda m: int(m["id"]), reverse=True)
                self._json({"messages": rows, "has_more": False, "next_before_id": None})
                return
            self._json({"error": "not_found"}, status=404)

    return GatewayHandler


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        return


# ---------------------------------------------------------------------------
# Page-side scenario helpers (inside the real dashboard closure via __apTest)
# ---------------------------------------------------------------------------

_PREAMBLE_JS = r"""
const $id = id => document.getElementById(id);
const q = sel => document.querySelector(sel);
const qa = sel => Array.from(document.querySelectorAll(sel));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const $A = window.__apTest;
const KO_EN = (ko, en) => [ko, en];
async function waitUntil(desc, fn, timeout = 10000) {
 const end = Date.now() + timeout;
 let lastErr = null;
 while (Date.now() < end) {
  try {
   const value = await fn();
   if (value) return value;
  } catch (err) { lastErr = err; }
  await sleep(50);
 }
 throw new Error('Timed out waiting for ' + desc + (lastErr ? ': ' + lastErr.message : ''));
}
async function testState() {
 const res = await fetch('/__test_state', { cache: 'no-store' });
 return await res.json();
}
async function waitForPayloads(count) {
 return await waitUntil('payload count ' + count, async () => {
  const s = await testState();
  return s.payloads.length >= count ? s : null;
 });
}
function setValue(input, value) {
 input.focus();
 input.value = value;
 input.dispatchEvent(new Event('input', { bubbles: true }));
 input.dispatchEvent(new Event('change', { bubbles: true }));
}
function approvalForm(root, id) {
 return root.querySelector('.approval-form-card[data-approval-id="' + id + '"]');
}
function approvalCard(root, id) {
 return root.querySelector('.kt-approval-card[data-approval-id="' + id + '"]');
}
async function openChat() {
 $A.openMessengerRoom('direct:bot');
 const log = $id('ktmLog');
 await waitUntil('chat approval form 101', () => !!approvalForm(log, 101));
 return log;
}
async function openInbox() {
 $A.openCeoInboxDrawer();
 const list = $id('ceoInboxList');
 await $A.refreshCeoInbox();
 await waitUntil('inbox approval card 101', () => !!approvalCard(list, 101) && !!approvalForm(list, 101));
 return list;
}
"""

_SCENARIO_MULTI = _PREAMBLE_JS + r"""
const ap = $A.displayed.approvals.find(a => Number(a.id) === 102);
const card = $A.renderApprovalCard(ap, 'chat');
const log = $id('ktmLog');
log.append(card);
const form = approvalForm(log, 102);
const optionInputs = [...form.querySelectorAll('input[data-ap-role="option"]')];
const alpha = optionInputs.find(i => i.value === 'alpha');
const beta = optionInputs.find(i => i.value === 'beta');
alpha.click();
beta.click();
const otherToggle = form.querySelector('[data-ap-role="other-toggle"]');
otherToggle.click();
const otherInput = form.querySelector('[data-ap-role="other-input"]');
const otherRow = otherInput.closest('.ap-other-row');
setValue(otherInput, '직접 입력값');
const submit = form.querySelector('.ap-form-submit');
const before = {
 selected: optionInputs.filter(i => i.checked).map(i => i.value),
 otherChecked: otherToggle.checked,
 otherHidden: otherRow.hidden,
 submitDisabled: submit.disabled,
};
submit.click();
const state = await waitForPayloads(1);
return { before, payload: state.payloads[0], surface: form.dataset.surface };
"""

_SCENARIO_SINGLE_OTHER = _PREAMBLE_JS + r"""
const ap = $A.displayed.approvals.find(a => Number(a.id) === 103);
const card = $A.renderApprovalCard(ap, 'chat');
const log = $id('ktmLog');
log.append(card);
const form = approvalForm(log, 103);
const preset = form.querySelector('input[data-ap-role="option"][value="alpha"]');
preset.click();
const afterPreset = { presetChecked: preset.checked, submitDisabled: form.querySelector('.ap-form-submit').disabled };
const otherRadio = form.querySelector('[data-ap-role="other-toggle"]');
otherRadio.click();
const otherInput = form.querySelector('[data-ap-role="other-input"]');
const otherRow = otherInput.closest('.ap-other-row');
setValue(otherInput, '기타만 전송');
const before = {
 presetChecked: preset.checked,
 otherChecked: otherRadio.checked,
 otherHidden: otherRow.hidden,
 submitDisabled: form.querySelector('.ap-form-submit').disabled,
};
form.querySelector('.ap-form-submit').click();
const state = await waitForPayloads(1);
return { afterPreset, before, payload: state.payloads[0], surface: form.dataset.surface };
"""

_SCENARIO_FIELDS_8 = _PREAMBLE_JS + r"""
const fields = [
 { id: 'choice', label: '단일 선택', type: 'single_select', required: true, options: [{ value: 'x', label: '엑스' }, { value: 'y', label: '와이' }] },
 { id: 'tags', label: '다중 선택', type: 'multi_select', required: true, options: [{ value: 'a', label: '에이' }, { value: 'b', label: '비' }] },
 { id: 'name', label: '이름', type: 'text', required: true },
 { id: 'notes', label: '메모', type: 'textarea', required: true },
 { id: 'count', label: '개수', type: 'number', required: true, min: 0 },
 { id: 'agree', label: '동의', type: 'toggle', required: true },
 { id: 'day', label: '날짜', type: 'date', required: true },
 { id: 'at', label: '시간', type: 'time', required: true },
];
const ap = { id: 201, status: 'pending', title: '8종 구조 폼', summary: '필수 항목 검증', requester_id: 'bot', fields };
const card = $A.renderApprovalCard(ap, 'chat');
const log = $id('ktmLog');
log.append(card);
const form = approvalForm(log, 201);
form.querySelector('.ap-form-submit').click();
await sleep(40);
const invalid = [];
for (const field of fields) {
 const wrap = form.querySelector('.ap-form-field[data-field-id="' + field.id + '"]');
 const err = wrap.querySelector('.ap-form-err');
 const controls = [...wrap.querySelectorAll('input,textarea')];
 const described = controls.map(c => c.getAttribute('aria-describedby')).filter(Boolean);
 invalid.push({
  id: field.id,
  errHidden: err.hidden,
  errText: err.textContent,
  errId: err.id,
  invalidControlCount: controls.filter(c => c.getAttribute('aria-invalid') === 'true').length,
  describedByHasErr: described.every(v => v.split(/\s+/).includes(err.id)),
  describedCount: described.length,
 });
}
const summary = form.querySelector('.ap-form-err-summary');
const summaryBefore = { hidden: summary.hidden, text: summary.textContent };
form.querySelector('.ap-form-field[data-field-id="choice"] input[value="x"]').click();
form.querySelector('.ap-form-field[data-field-id="tags"] input[value="a"]').click();
form.querySelector('.ap-form-field[data-field-id="tags"] input[value="b"]').click();
setValue(form.querySelector('.ap-form-field[data-field-id="name"] input'), '홍길동');
setValue(form.querySelector('.ap-form-field[data-field-id="notes"] textarea'), '첫 줄\n둘째 줄');
setValue(form.querySelector('.ap-form-field[data-field-id="count"] input'), '0');
setValue(form.querySelector('.ap-form-field[data-field-id="day"] input'), '2026-11-24');
setValue(form.querySelector('.ap-form-field[data-field-id="at"] input'), '09:30');
const agreeInput = form.querySelector('.ap-form-field[data-field-id="agree"] .ap-toggle-input');
const fillState = {
 agreeChecked: agreeInput.checked,
 countValue: form.querySelector('.ap-form-field[data-field-id="count"] input').value,
 invalidRemaining: form.querySelectorAll('[aria-invalid="true"]').length,
 summaryHidden: summary.hidden,
};
form.querySelector('.ap-form-submit').click();
const state = await waitForPayloads(1);
return { invalid, summaryBefore, fillState, payload: state.payloads[0] };
"""

_SCENARIO_ISOLATION = _PREAMBLE_JS + r"""
const ap = $A.displayed.approvals.find(a => Number(a.id) === 103);
const chatCard = $A.renderApprovalCard(ap, 'chat');
const inboxCard = $A.renderApprovalCard(ap, 'inbox');
const log = $id('ktmLog');
const list = $id('ceoInboxList');
log.append(chatCard);
list.append(inboxCard);
const chatForm = approvalForm(log, 103);
const inboxForm = approvalForm(list, 103);
const forms = [chatForm, inboxForm];
const ids = forms.flatMap(f => [...f.querySelectorAll('[id]')].map(e => e.id));
const counts = {};
for (const id of ids) counts[id] = (counts[id] || 0) + 1;
const duplicateIds = Object.entries(counts).filter(([, n]) => n > 1);
const radioNames = forms.flatMap(f => [...f.querySelectorAll('input[type="radio"]')].map(i => i.name));
return {
 chatSurface: chatForm.dataset.surface,
 inboxSurface: inboxForm.dataset.surface,
 totalIds: ids.length,
 uniqueIds: new Set(ids).size,
 duplicateIds,
 radioNames,
 uniqueRadioNames: [...new Set(radioNames)].sort(),
 chatIds: ids.filter(i => i.startsWith('chat-ap-103')).length,
 inboxIds: ids.filter(i => i.startsWith('inbox-ap-103')).length,
};
"""

_SCENARIO_BANNER_GUARD = _PREAMBLE_JS + r"""
const requiresInput = $A.displayed.approvals.find(a => Number(a.id) === 102);
const classic = { id: 301, status: 'pending', title: '클래식 승인', summary: '입력 없음', requester_id: 'bot' };
const guardFlags = {
 requiresInput: $A.approvalRequiresInput(requiresInput),
 classic: $A.approvalRequiresInput(classic),
};
$A.displayed = { ...$A.displayed, approvals: [requiresInput, classic] };
$A.renderKtmApprovalBanner();
const banner = $id('ktmApprovalBanner');
const bannerInput = {
 hidden: banner.hidden,
 approveHidden: banner.querySelector('.ktm-approval-quick-approve').hidden,
 openText: banner.querySelector('.ktm-approval-open').textContent.trim(),
 openDisabled: banner.querySelector('.ktm-approval-open').disabled,
};
const pop = $id('ktmApprovalsPopover');
pop.hidden = false;
$A.renderApprovalsPopover();
const popItems = [...$id('ktmApprovalsPopList').querySelectorAll('.ktm-ap-pop-item')];
const popInput = popItems[0];
const popButtonsInput = [...popInput.querySelectorAll('button')].map(b => ({ text: b.textContent.trim(), hidden: b.hidden, disabled: b.disabled }));
const popoverInput = {
 count: popItems.length,
 approveHidden: popInput.querySelector('.ktm-approval-quick-approve').hidden,
 buttons: popButtonsInput,
};

$A.displayed = { ...$A.displayed, approvals: [classic] };
$A.renderKtmApprovalBanner();
const bannerClassic = {
 hidden: banner.hidden,
 approveHidden: banner.querySelector('.ktm-approval-quick-approve').hidden,
 openText: banner.querySelector('.ktm-approval-open').textContent.trim(),
};
$A.renderApprovalsPopover();
const classicItem = $id('ktmApprovalsPopList').querySelector('.ktm-ap-pop-item');
const popoverClassic = {
 count: $id('ktmApprovalsPopList').querySelectorAll('.ktm-ap-pop-item').length,
 approveHidden: classicItem.querySelector('.ktm-approval-quick-approve').hidden,
 buttons: [...classicItem.querySelectorAll('button')].map(b => ({ text: b.textContent.trim(), hidden: b.hidden, disabled: b.disabled })),
};
return { guardFlags, bannerInput, popoverInput, bannerClassic, popoverClassic };
"""

_SCENARIO_FOCUS = _PREAMBLE_JS + r"""
const log = await openChat();
const chatInput = log.querySelector('#chat-ap-101-f0');
setValue(chatInput, '한글 입력 중');
chatInput.focus();
chatInput.setSelectionRange(2, 2);
const markerMessage = {
 id: 9999, from_id: 'bot', to_id: 'me', text: 'deferred-flush-marker',
 sent_at: new Date().toISOString(), delivered: true, room_id: 'direct:bot',
};
$A.displayed = { ...$A.displayed, recent_messages: [markerMessage, ...$A.displayed.recent_messages.filter(m => Number(m.id) !== 9999)] };
$A.renderMessengerMain(false);
await sleep(60);
const chatGuarded = {
 isFocused: $A.isApprovalFormFocused(log),
 sameNode: document.activeElement === chatInput && log.contains(chatInput),
 activeId: document.activeElement ? document.activeElement.id : null,
 value: chatInput.value,
 selectionStart: chatInput.selectionStart,
 selectionEnd: chatInput.selectionEnd,
 markerPresent: log.textContent.includes('deferred-flush-marker'),
 deferredCount: $A.deferredSelectionRenders.size,
};
chatInput.blur();
await waitUntil('chat deferred flush marker', () => log.textContent.includes('deferred-flush-marker'));
const chatRestoredInput = log.querySelector('#chat-ap-101-f0');
const chatAfterFlush = {
 markerPresent: log.textContent.includes('deferred-flush-marker'),
 restoredValue: chatRestoredInput ? chatRestoredInput.value : null,
 restoredIsNewNode: chatRestoredInput !== chatInput,
 focusedAfterBlur: $A.isApprovalFormFocused(log),
 deferredCount: $A.deferredSelectionRenders.size,
};

const messengerDlg = $id('messengerDialog');
if (messengerDlg && messengerDlg.open) messengerDlg.close();
await sleep(20);
const list = await openInbox();
const inboxInput = list.querySelector('#inbox-ap-101-f0');
setValue(inboxInput, '한글 인박스 입력');
inboxInput.focus();
inboxInput.setSelectionRange(3, 3);
const markerApproval = { id: 401, status: 'pending', title: 'flush-marker-approval', summary: 'marker', requester_id: 'bot' };
$A.ceoInboxState.data.decide = [...$A.ceoInboxState.data.decide, markerApproval];
$A.renderCeoInboxItems();
await sleep(60);
const inboxGuarded = {
 isFocused: $A.isApprovalFormFocused(list),
 sameNode: document.activeElement === inboxInput && list.contains(inboxInput),
 activeId: document.activeElement ? document.activeElement.id : null,
 value: inboxInput.value,
 selectionStart: inboxInput.selectionStart,
 selectionEnd: inboxInput.selectionEnd,
 markerPresent: list.textContent.includes('flush-marker-approval'),
 renderDeferred: Boolean($A.ceoInboxState.renderDeferred),
};
inboxInput.blur();
await waitUntil('inbox deferred flush marker', () => list.textContent.includes('flush-marker-approval'));
const inboxRestoredInput = list.querySelector('#inbox-ap-101-f0');
const inboxAfterFlush = {
 markerPresent: list.textContent.includes('flush-marker-approval'),
 restoredValue: inboxRestoredInput ? inboxRestoredInput.value : null,
 restoredIsNewNode: inboxRestoredInput !== inboxInput,
 renderDeferred: Boolean($A.ceoInboxState.renderDeferred),
 focusedAfterBlur: $A.isApprovalFormFocused(list),
};

setValue(inboxRestoredInput, '제출 후 값');
inboxRestoredInput.blur();
await sleep(20);
const restoreCard = approvalCard(list, 101);
restoreCard.querySelector('.ap-form-submit').click();
const state = await waitForPayloads(1);
await waitUntil('inbox approved summary after submit', () => {
 const card = approvalCard(list, 101);
 return !!(card && card.querySelector('.ap-answers-summary'));
});
const summaryNode = approvalCard(list, 101).querySelector('.ap-answers-summary');
const inboxAfterSubmit = {
 summaryPresent: !!summaryNode,
 summaryText: summaryNode ? summaryNode.textContent : '',
 formStillPresentFor101: !!approvalForm(list, 101),
 renderDeferred: Boolean($A.ceoInboxState.renderDeferred),
};

return {
 chatGuarded, chatAfterFlush, inboxGuarded, inboxAfterFlush, inboxAfterSubmit,
 payload: state.payloads[0],
};
"""

_SCENARIO_DECIDED_SUMMARY = _PREAMBLE_JS + r"""
const ap = $A.displayed.approvals.find(a => Number(a.id) === 104);
const card = $A.renderApprovalCard(ap, 'chat');
$id('ktmLog').append(card);
const dl = card.querySelector('.ap-answers-summary');
const rows = dl ? [...dl.querySelectorAll('.ap-answers-row')].map(row => ({
 label: row.querySelector('dt') ? row.querySelector('dt').textContent : '',
 value: row.querySelector('dd') ? row.querySelector('dd').textContent : '',
})) : [];
return {
 hasSummary: !!dl,
 rows,
 hasForm: !!card.querySelector('.approval-form-card'),
 hasSubmit: !!card.querySelector('.ap-form-submit'),
 buttons: [...card.querySelectorAll('button')].map(b => b.textContent.trim()),
 noteText: card.querySelector('.kt-approval-resolution') ? card.querySelector('.kt-approval-resolution').textContent : '',
};
"""

_SCENARIO_DECIDED_MULTI_OTHER_ONLY = _PREAMBLE_JS + r"""
const ap = {
 id: 901,
 status: 'approved',
 title: '기타만 선택',
 summary: 'multi-select + other_text only',
 requester_id: 'bot',
 multi_select: true,
 allow_other: true,
 options: [{ value: 'alpha', label: '알파' }, { value: 'beta', label: '베타' }],
 selected_option: '추가 메모',
 answers: { selected_options: [], other_text: '추가 메모' },
 decision_note: '추가 메모',
};
const card = $A.renderApprovalCard(ap, 'chat');
$id('ktmLog').append(card);
const summary = card.querySelector('.ap-answers-summary');
const rows = summary ? [...summary.querySelectorAll('.ap-answers-row')].map(row => ({
 label: row.querySelector('dt') ? row.querySelector('dt').textContent : '',
 value: row.querySelector('dd') ? row.querySelector('dd').textContent : '',
})) : [];
return {
 hasSummary: !!summary,
 rows,
 noteText: card.querySelector('.kt-approval-resolution') ? card.querySelector('.kt-approval-resolution').textContent : '',
};
"""

_SCENARIO_DECIDED_MULTI_OPTIONS_AND_OTHER = _PREAMBLE_JS + r"""
const ap = {
 id: 902,
 status: 'approved',
 title: '복수 선택과 기타',
 summary: 'multi-select + options + other_text',
 requester_id: 'bot',
 multi_select: true,
 allow_other: true,
 options: [{ value: 'alpha', label: '알파' }, { value: 'beta', label: '베타' }],
 selected_options: ['alpha', 'beta'],
 other_text: '추가 메모',
 answers: { selected_options: ['alpha', 'beta'], other_text: '추가 메모' },
 decision_note: 'alpha, beta',
};
const card = $A.renderApprovalCard(ap, 'chat');
$id('ktmLog').append(card);
const summary = card.querySelector('.ap-answers-summary');
const rows = summary ? [...summary.querySelectorAll('.ap-answers-row')].map(row => ({
 label: row.querySelector('dt') ? row.querySelector('dt').textContent : '',
 value: row.querySelector('dd') ? row.querySelector('dd').textContent : '',
})) : [];
return {
 hasSummary: !!summary,
 rows,
 noteText: card.querySelector('.kt-approval-resolution') ? card.querySelector('.kt-approval-resolution').textContent : '',
};
"""

_SCENARIO_BLANK_OPTIONAL = _PREAMBLE_JS + r"""
const log = await openChat();
const form = approvalForm(log, 105);
const memo = form.querySelector('.ap-form-field[data-field-id="memo"] input');
setValue(memo, '확인');
form.querySelector('.ap-form-submit').click();
const state = await waitForPayloads(1);
return { payload: state.payloads[0], formExists: !!approvalForm(log, 105) };
"""

_SCENARIO_DECIDED_NOTE_PREFIX = _PREAMBLE_JS + r"""
const cases = [
 {
  id: 911,
  selectedOption: '배포, 알림',
  selectedOptions: ['배포', '알림'],
  note: '배포, 알림 — 알림은 금요일 이후에만',
 },
 {
  id: 912,
  selectedOption: '배포',
  selectedOptions: ['배포'],
  note: '배포 — 배포는 내일',
 },
 {
  id: 913,
  selectedOption: '조정',
  selectedOptions: ['조정'],
  note: '조정 — -5% 반영',
 },
];
const notes = cases.map(entry => {
 const ap = {
  id: entry.id,
  status: 'approved',
  title: '메모 접두사',
  summary: 'decision_note 접두사 검증',
  requester_id: 'bot',
  multi_select: true,
  options: entry.selectedOptions.map(value => ({ value, label: value })),
  selected_option: entry.selectedOption,
  selected_options: entry.selectedOptions,
  answers: { selected_options: entry.selectedOptions },
  decision_note: entry.note,
 };
 const card = document.createElement('div');
 $A.renderApprovalAnswersSummary(ap, card);
 const noteNode = card.querySelector('.kt-approval-resolution');
 return noteNode ? noteNode.textContent : '';
});
return { notes };
"""

_SCENARIO_MODE_C_RESERVED_FIELD_IDS = _PREAMBLE_JS + r"""
const ap = {
 id: 905,
 status: 'approved',
 title: '예약 필드 ID',
 summary: 'Mode C 필드 ID 충돌 검증',
 requester_id: 'bot',
 fields: [
  { id: 'selected_option', label: '단일 선택 필드', type: 'text' },
  { id: 'selected_options', label: '복수 선택 필드', type: 'text' },
  { id: 'other_text', label: '기타 입력 필드', type: 'text' },
 ],
 answers: { selected_option: 'A', selected_options: 'B', other_text: 'C' },
};
const card = $A.renderApprovalCard(ap, 'chat');
$id('ktmLog').append(card);
const summary = card.querySelector('.ap-answers-summary');
const rows = summary ? [...summary.querySelectorAll('.ap-answers-row')].map(row => ({
 label: row.querySelector('dt') ? row.querySelector('dt').textContent : '',
 value: row.querySelector('dd') ? row.querySelector('dd').textContent : '',
})) : [];
return { hasSummary: !!summary, rows };
"""

_SCENARIO_APPROVAL_ROOM_NAV = _PREAMBLE_JS + r"""
const relayTarget = { id: 701, status: 'pending', title: 'task approval', summary: 's', relay_room_id: 'task:182', source_room_id: 'task:999', requester_id: 'bot' };
const peerRelayTarget = { id: 702, status: 'pending', title: 'peer approval', summary: 's', relay_room_id: 'peer:a:b', source_room_id: 'task:182', requester_id: 'bot' };
const fallback = { id: 703, status: 'pending', title: 'fallback', summary: 's', relay_room_id: null, source_room_id: null, requester_id: 'bot' };
const rooms = {
 relayWins: $A.resolveCanonicalApprovalRoomId(relayTarget),
 peerRelaySkipped: $A.resolveCanonicalApprovalRoomId(peerRelayTarget),
 fallbackDirect: $A.resolveCanonicalApprovalRoomId(fallback),
 hubbotKept: $A.resolveCanonicalApprovalRoomId({ requester_id: 'hubbot' }),
};
$A.displayed = { ...$A.displayed, approvals: [relayTarget] };
$A.renderKtmApprovalBanner();
const banner = $id('ktmApprovalBanner');
const btn = banner.querySelector('.ktm-approval-open');
const disabled = btn.disabled;
btn.click();
await waitUntil('approval jump task:182', () => $A.activeRoomId === 'task:182');
return { rooms, disabled, activeRoomId: $A.activeRoomId };
"""

_SCENARIOS = [
    {"name": "mode_c_blank_optional_fields", "expr": _SCENARIO_BLANK_OPTIONAL},
    {"name": "mode_b_multi_select_other", "expr": _SCENARIO_MULTI},
    {"name": "mode_b_single_other_exclusion", "expr": _SCENARIO_SINGLE_OTHER},
    {"name": "mode_c_eight_field_types", "expr": _SCENARIO_FIELDS_8},
    {"name": "surface_id_name_isolation", "expr": _SCENARIO_ISOLATION},
    {"name": "banner_popover_guard", "expr": _SCENARIO_BANNER_GUARD},
    {"name": "approval_room_nav", "expr": _SCENARIO_APPROVAL_ROOM_NAV},
    {"name": "ime_focus_chat_and_inbox", "expr": _SCENARIO_FOCUS},
    {"name": "decided_readonly_summary", "expr": _SCENARIO_DECIDED_SUMMARY},
    {"name": "decided_multi_other_only", "expr": _SCENARIO_DECIDED_MULTI_OTHER_ONLY},
    {"name": "decided_multi_options_and_other", "expr": _SCENARIO_DECIDED_MULTI_OPTIONS_AND_OTHER},
    {"name": "decided_note_prefix", "expr": _SCENARIO_DECIDED_NOTE_PREFIX},
    {"name": "mode_c_reserved_field_ids", "expr": _SCENARIO_MODE_C_RESERVED_FIELD_IDS},
]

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

const BOOT_EXPR = `document.readyState === 'complete' && !!window.__apTest && (() => { try { const d = window.__apTest.displayed; return !!d && Array.isArray(d.peers) && d.peers.length >= 2 && Array.isArray(d.approvals) && d.approvals.length >= 4; } catch (e) { return false; } })()`;

(async () => {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'approval-forms-cdp-'));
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
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: "try { localStorage.setItem('peers_bridge.lang', 'ko'); } catch (e) {}" }, sessionId);
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: 1440, height: 900, deviceScaleFactor: 1, mobile: false,
    }, sessionId);

    const results = {};
    for (const sc of scenarios) {
      await cdp.send('Page.navigate', { url: baseUrl + '/' }, sessionId);
      let booted = false;
      for (let i = 0; i < 400; i++) {
        const ready = await cdp.send('Runtime.evaluate', { expression: BOOT_EXPR, returnByValue: true }, sessionId);
        if (ready.result && ready.result.value) { booted = true; break; }
        await new Promise(r => setTimeout(r, 50));
      }
      if (!booted) {
        const probe = await cdp.send('Runtime.evaluate', {
          expression: 'JSON.stringify({ ready: document.readyState, hasBridge: !!window.__apTest, peers: window.__apTest && window.__apTest.displayed ? (window.__apTest.displayed.peers || []).length : null, approvals: window.__apTest && window.__apTest.displayed ? (window.__apTest.displayed.approvals || []).length : null, status: (document.getElementById("globalError") || {}).textContent || "" })',
          returnByValue: true,
        }, sessionId);
        throw new Error('Scenario ' + sc.name + ': dashboard never booted ' + ((probe.result && probe.result.value) || ''));
      }
      const evalRes = await cdp.send('Runtime.evaluate', {
        expression: '(async () => {\n' + sc.expr + '\n})()',
        awaitPromise: true,
        returnByValue: true,
      }, sessionId);
      if (evalRes.exceptionDetails) {
        const desc = evalRes.exceptionDetails.exception && evalRes.exceptionDetails.exception.description;
        throw new Error('Scenario ' + sc.name + ' failed: ' + (desc || JSON.stringify(evalRes.exceptionDetails)));
      }
      const stateRes = await fetch(baseUrl + '/__test_state').then(r => r.json());
      results[sc.name] = { value: evalRes.result ? evalRes.result.value : null, state: stateRes };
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


# ---------------------------------------------------------------------------
# Static UI Gate hygiene
# ---------------------------------------------------------------------------


class ApprovalFormsStaticGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.forms_js = APPROVAL_FORMS_JS.read_text(encoding="utf-8")
        cls.css = HYBRID_CSS.read_text(encoding="utf-8")
        marker = cls.css.find("/* --- Track 3:")
        if marker == -1:
            raise AssertionError("36-hybrid-bot-ui.css is missing the Track 3 approval forms section")
        cls.track3_css = cls.css[marker:]

    def test_all_authored_dashboard_files_stay_under_2500_lines(self) -> None:
        authored = sorted(p for p in DASHBOARD_DIR.rglob("*") if p.is_file())
        self.assertTrue(authored, "no authored dashboard files found")
        for path in authored:
            text = path.read_text(encoding="utf-8")
            line_count = text.count("\n") + (0 if text.endswith("\n") else 1)
            with self.subTest(file=str(path.relative_to(DASHBOARD_DIR))):
                self.assertLess(line_count, 2500, f"{path.name} is {line_count} lines (>= 2500)")
                self.assertTrue(text.endswith("\n"), f"{path.name} does not end with a trailing newline")
        room_controls_lines = ROOM_CONTROLS_JS.read_text(encoding="utf-8").count("\n")
        self.assertLessEqual(room_controls_lines, 2497, "32-messenger-room-controls.js must stay <= 2497 lines")

    def test_zero_innerhtml_and_zero_em_dashes_in_approval_forms_section(self) -> None:
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
            self.assertNotIn(forbidden, self.forms_js, f"12-approval-forms.js must not use {forbidden}")
        self.assertNotIn(EM_DASH, self.forms_js, "12-approval-forms.js must not contain U+2014 em dashes")
        self.assertNotIn(EM_DASH, self.track3_css, "Track 3 CSS section must not contain U+2014 em dashes")
        self.assertNotIn("innerHTML", self.track3_css, "Track 3 CSS section must not use innerHTML")
        for symbol in (
            "approvalRequiresInput",
            "isApprovalFormFocused",
            "renderApprovalOptionsForm",
            "renderApprovalFieldsForm",
            "renderApprovalAnswersSummary",
            "flushApprovalFormDeferredRefreshes",
        ):
            self.assertIn(symbol, self.forms_js, f"12-approval-forms.js missing {symbol}")
        for symbol in (
            ".approval-form-card{",
            ".ap-chip-opt:has(input:checked)",
            ".ap-toggle-input:checked + .ap-toggle-track",
            ".ap-answers-summary{",
            "prefers-reduced-motion:reduce",
        ):
            self.assertIn(symbol, self.track3_css, f"Track 3 CSS missing {symbol}")

    def test_dashboard_html_is_built_from_track3_sources(self) -> None:
        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        for symbol in (
            "// Track 3: Interactive approval forms",
            ".approval-form-card{",
            ".ap-answers-summary{",
            ".ap-toggle-input:checked + .ap-toggle-track",
            "renderDelegatedApprovalCardForm",
            "isApprovalFormFocused",
        ):
            self.assertIn(symbol, html, f"dashboard.html missing Track 3 symbol {symbol!r}")

    def test_dashboard_build_parity_with_node_and_bun(self) -> None:
        script = ROOT / "scripts" / "build_dashboard.mjs"
        for runtime in ("node", "bun"):
            binary = shutil.which(runtime)
            if binary is None:
                self.fail(f"{runtime} is required for dashboard build parity checks")
            proc = subprocess.run(
                [binary, str(script), "--check"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            with self.subTest(runtime=runtime):
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"{runtime} build_dashboard --check failed (rc={proc.returncode}):\n"
                    f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
                )


# ---------------------------------------------------------------------------
# Real headless Chrome CDP behavior
# ---------------------------------------------------------------------------


class ApprovalFormsBrowserTests(unittest.TestCase):
    results: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        chrome = _find_chrome_binary()
        node = shutil.which("node")
        if chrome is None or node is None:
            raise AssertionError(
                f"Headless Chrome tests require chrome and node (chrome={chrome!r}, node={node!r})"
            )
        fixture = _make_base_fixture()
        cls.stop_event = threading.Event()
        handler = _make_handler(fixture, cls.stop_event)
        cls.server = _QuietThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.server_thread = threading.Thread(
            target=cls.server.serve_forever, name="approval-forms-http", daemon=True
        )
        cls.server_thread.start()
        base_url = "http://127.0.0.1:%d" % cls.server.server_address[1]

        with tempfile.TemporaryDirectory(prefix="approval_forms_cdp_") as tmp:
            js_path = Path(tmp) / "run_cdp.js"
            js_path.write_text(_HARNESS_JS, encoding="utf-8")
            proc = subprocess.run(
                [node, str(js_path), chrome, base_url, json.dumps(_SCENARIOS, ensure_ascii=False)],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
        if proc.returncode != 0:
            raise AssertionError(
                f"Headless Chrome CDP approval forms harness failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
        cls.results = json.loads(lines[-1])

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "server", None):
            cls.stop_event.set()
            cls.server.shutdown()
            cls.server.server_close()

    def test_mode_c_blank_optional_fields_are_omitted_from_answers(self) -> None:
        result = self.results["mode_c_blank_optional_fields"]
        value = result["value"]
        payload = value["payload"]["payload"]
        self.assertEqual(value["payload"]["approval_id"], 105)
        self.assertEqual(payload["decision"], "approved")
        self.assertEqual(payload["answers"], {"memo": "확인"})
        for omitted in ("qty", "day", "at", "extra", "env"):
            self.assertNotIn(omitted, payload["answers"])

    def test_mode_b_multi_select_and_allow_other_payload(self) -> None:
        result = self.results["mode_b_multi_select_other"]
        value = result["value"]
        self.assertEqual(value["surface"], "chat")
        self.assertEqual(value["before"]["selected"], ["alpha", "beta"])
        self.assertTrue(value["before"]["otherChecked"])
        self.assertFalse(value["before"]["otherHidden"])
        self.assertFalse(value["before"]["submitDisabled"])
        payload = value["payload"]["payload"]
        self.assertEqual(value["payload"]["approval_id"], 102)
        self.assertEqual(payload["decision"], "approved")
        self.assertEqual(payload["selected_options"], ["alpha", "beta"])
        self.assertEqual(payload["other_text"], "직접 입력값")
        self.assertEqual(result["state"]["payloads"][0]["payload"]["selected_options"], ["alpha", "beta"])

    def test_mode_b_single_select_and_other_are_mutually_exclusive(self) -> None:
        result = self.results["mode_b_single_other_exclusion"]
        value = result["value"]
        self.assertEqual(value["surface"], "chat")
        self.assertTrue(value["afterPreset"]["presetChecked"])
        self.assertFalse(value["afterPreset"]["submitDisabled"])
        self.assertFalse(value["before"]["presetChecked"])
        self.assertTrue(value["before"]["otherChecked"])
        self.assertFalse(value["before"]["otherHidden"])
        self.assertFalse(value["before"]["submitDisabled"])
        payload = value["payload"]["payload"]
        self.assertEqual(payload["decision"], "approved")
        self.assertEqual(payload["other_text"], "기타만 전송")
        self.assertNotIn("selected_option", payload)
        self.assertNotIn("selected_options", payload)
        self.assertNotIn("answers", payload)
        self.assertEqual(result["state"]["payloads"][0]["approval_id"], 103)

    def test_mode_c_eight_structured_field_types_validation_and_payload(self) -> None:
        result = self.results["mode_c_eight_field_types"]
        value = result["value"]
        invalid_by_id = {item["id"]: item for item in value["invalid"]}
        self.assertEqual(
            set(invalid_by_id),
            {"choice", "tags", "name", "notes", "count", "day", "at", "agree"},
        )
        for fid in ("choice", "tags", "name", "notes", "count", "day", "at"):
            with self.subTest(field=fid):
                item = invalid_by_id[fid]
                self.assertFalse(item["errHidden"], f"{fid} inline error should be visible")
                self.assertTrue(item["errText"].strip(), f"{fid} inline error should have text")
                self.assertGreater(item["invalidControlCount"], 0, f"{fid} needs aria-invalid=true")
                self.assertTrue(item["describedByHasErr"], f"{fid} aria-describedby must reference error id")
                self.assertGreater(item["describedCount"], 0, f"{fid} needs aria-describedby")
        self.assertFalse(value["summaryBefore"]["hidden"])
        self.assertTrue(value["summaryBefore"]["text"].strip())
        self.assertFalse(value["fillState"]["agreeChecked"], "toggle false must remain valid")
        self.assertEqual(value["fillState"]["countValue"], "0")
        self.assertEqual(value["fillState"]["invalidRemaining"], 0)
        self.assertTrue(value["fillState"]["summaryHidden"])
        payload = value["payload"]["payload"]
        self.assertEqual(value["payload"]["approval_id"], 201)
        self.assertEqual(payload["decision"], "approved")
        self.assertEqual(
            payload["answers"],
            {
                "choice": "x",
                "tags": ["a", "b"],
                "name": "홍길동",
                "notes": "첫 줄\n둘째 줄",
                "count": 0,
                "agree": False,
                "day": "2026-11-24",
                "at": "09:30",
            },
        )

    def test_per_surface_dom_id_and_radio_name_isolation(self) -> None:
        value = self.results["surface_id_name_isolation"]["value"]
        self.assertEqual(value["chatSurface"], "chat")
        self.assertEqual(value["inboxSurface"], "inbox")
        self.assertEqual(value["duplicateIds"], [])
        self.assertEqual(value["totalIds"], value["uniqueIds"])
        self.assertEqual(value["uniqueRadioNames"], ["chat-ap-103-opt", "inbox-ap-103-opt"])
        self.assertEqual(value["chatIds"], value["inboxIds"])
        self.assertGreater(value["chatIds"], 0)
        self.assertEqual(len(value["radioNames"]), 6)

    def test_banner_and_popover_hide_quick_approve_when_input_required(self) -> None:
        value = self.results["banner_popover_guard"]["value"]
        self.assertTrue(value["guardFlags"]["requiresInput"])
        self.assertFalse(value["guardFlags"]["classic"])
        banner = value["bannerInput"]
        self.assertFalse(banner["hidden"])
        self.assertTrue(banner["approveHidden"], "banner quick-approve must be hidden")
        self.assertIn(banner["openText"], ("입력하기", "Fill in"))
        self.assertFalse(banner["openDisabled"])
        popover = value["popoverInput"]
        self.assertEqual(popover["count"], 2)
        self.assertTrue(popover["approveHidden"], "popover quick-approve must be hidden")
        open_buttons = [b for b in popover["buttons"] if b["text"] in ("입력하기", "Fill in")]
        self.assertEqual(len(open_buttons), 1, f"popover open button missing in {popover['buttons']}")
        self.assertFalse(open_buttons[0]["disabled"])
        classic_banner = value["bannerClassic"]
        self.assertFalse(classic_banner["approveHidden"], "classic banner quick-approve should be visible")
        self.assertIn(classic_banner["openText"], ("열기", "Open"))
        classic_popover = value["popoverClassic"]
        self.assertEqual(classic_popover["count"], 1)
        self.assertFalse(classic_popover["approveHidden"], "classic popover quick-approve should be visible")

    def test_approval_banner_open_uses_canonical_task_room(self) -> None:
        value = self.results["approval_room_nav"]["value"]
        self.assertEqual(value["rooms"], {
            "relayWins": "task:182",
            "peerRelaySkipped": "task:182",
            "fallbackDirect": "direct:bot",
            "hubbotKept": "direct:hubbot",
        })
        self.assertFalse(value["disabled"])
        self.assertEqual(value["activeRoomId"], "task:182")

    def test_korean_ime_focus_survives_redraw_and_deferred_flush_completes(self) -> None:
        result = self.results["ime_focus_chat_and_inbox"]
        value = result["value"]
        chat_guarded = value["chatGuarded"]
        self.assertTrue(chat_guarded["isFocused"])
        self.assertTrue(chat_guarded["sameNode"])
        self.assertEqual(chat_guarded["activeId"], "chat-ap-101-f0")
        self.assertEqual(chat_guarded["value"], "한글 입력 중")
        self.assertEqual((chat_guarded["selectionStart"], chat_guarded["selectionEnd"]), (2, 2))
        self.assertFalse(chat_guarded["markerPresent"], "chat redraw must be deferred while form is focused")
        self.assertGreaterEqual(chat_guarded["deferredCount"], 1)
        chat_after = value["chatAfterFlush"]
        self.assertTrue(chat_after["markerPresent"], "deferred chat render must flush after blur")
        self.assertTrue(chat_after["restoredIsNewNode"])
        self.assertEqual(chat_after["restoredValue"], "한글 입력 중")
        self.assertFalse(chat_after["focusedAfterBlur"])
        self.assertEqual(chat_after["deferredCount"], 0)

        inbox_guarded = value["inboxGuarded"]
        self.assertTrue(inbox_guarded["isFocused"])
        self.assertTrue(inbox_guarded["sameNode"])
        self.assertEqual(inbox_guarded["activeId"], "inbox-ap-101-f0")
        self.assertEqual(inbox_guarded["value"], "한글 인박스 입력")
        self.assertEqual((inbox_guarded["selectionStart"], inbox_guarded["selectionEnd"]), (3, 3))
        self.assertFalse(inbox_guarded["markerPresent"], "inbox redraw must be deferred while form is focused")
        self.assertTrue(inbox_guarded["renderDeferred"])
        inbox_after = value["inboxAfterFlush"]
        self.assertTrue(inbox_after["markerPresent"], "deferred inbox render must flush after blur")
        self.assertTrue(inbox_after["restoredIsNewNode"])
        self.assertEqual(inbox_after["restoredValue"], "한글 인박스 입력")
        self.assertFalse(inbox_after["renderDeferred"])
        self.assertFalse(inbox_after["focusedAfterBlur"])

        inbox_submit = value["inboxAfterSubmit"]
        self.assertTrue(inbox_submit["summaryPresent"])
        self.assertIn("제출 후 값", inbox_submit["summaryText"])
        self.assertFalse(inbox_submit["formStillPresentFor101"])
        self.assertFalse(inbox_submit["renderDeferred"])
        payload = value["payload"]["payload"]
        self.assertEqual(value["payload"]["approval_id"], 101)
        self.assertEqual(payload["decision"], "approved")
        self.assertEqual(payload["answers"], {"memo": "제출 후 값"})

    def test_decided_approval_renders_readonly_answers_summary(self) -> None:
        value = self.results["decided_readonly_summary"]["value"]
        self.assertTrue(value["hasSummary"])
        self.assertFalse(value["hasForm"])
        self.assertFalse(value["hasSubmit"])
        rows = {row["label"]: row["value"] for row in value["rows"]}
        self.assertEqual(rows.get("결정 메모"), "배포 승인")
        self.assertEqual(rows.get("배포 경로"), "staging")
        self.assertEqual(rows.get("체크리스트"), "a, b")
        self.assertIn(rows.get("진행"), ("아니요", "No"))
        self.assertIn("확인 완료", value["noteText"])

    def test_decided_multi_select_other_only_summary_skips_empty_selection(self) -> None:
        value = self.results["decided_multi_other_only"]["value"]
        self.assertTrue(value["hasSummary"])
        rows = value["rows"]
        self.assertEqual(len(rows), 1)
        self.assertIn(rows[0]["label"], ("직접 입력", "Direct input"))
        self.assertEqual(rows[0]["value"], "추가 메모")
        self.assertEqual(value["noteText"], "")

    def test_decided_multi_select_options_and_other_summary_renders_each_row_once(self) -> None:
        value = self.results["decided_multi_options_and_other"]["value"]
        self.assertTrue(value["hasSummary"])
        rows = value["rows"]
        self.assertEqual(len(rows), 2)
        self.assertIn(rows[0]["label"], ("선택 항목", "Selected options"))
        self.assertEqual(rows[0]["value"], "alpha, beta")
        self.assertIn(rows[1]["label"], ("직접 입력", "Direct input"))
        self.assertEqual(rows[1]["value"], "추가 메모")
        self.assertEqual(value["noteText"], "")

    def test_decided_note_strips_exact_selected_option_prefix_once(self) -> None:
        value = self.results["decided_note_prefix"]["value"]
        self.assertEqual(
            value["notes"],
            [
                "💬 알림은 금요일 이후에만",
                "💬 배포는 내일",
                "💬 -5% 반영",
            ],
        )

    def test_mode_c_reserved_field_ids_render_with_field_labels(self) -> None:
        value = self.results["mode_c_reserved_field_ids"]["value"]
        self.assertTrue(value["hasSummary"])
        self.assertEqual(
            value["rows"],
            [
                {"label": "단일 선택 필드", "value": "A"},
                {"label": "복수 선택 필드", "value": "B"},
                {"label": "기타 입력 필드", "value": "C"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
